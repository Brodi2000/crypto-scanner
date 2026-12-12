from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
import pandas as pd
import numpy as np
import requests
import time
import json
import os
from datetime import datetime

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

HEADERS = {"User-Agent": "Mozilla/5.0"}
HISTORY_FILE = "history.json"

def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except: return []
    return []

def save_history(history):
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, indent=2)
    except: pass

def get_ai_advice():
    history = load_history()
    if len(history) < 5:
        return {"status": "collecting", "message": "🤖 Собираю статистику для анализа...", "blocked": []}
    
    stats = {}
    for h in history:
        try:
            key = f"{h['strategy']} ({h['interval']}) [{h['direction']}]"
            if key not in stats: stats[key] = {"win": 0, "lose": 0}
            if h['result'] == "TP": stats[key]["win"] += 1
            else: stats[key]["lose"] += 1
        except: continue
            
    advice = []
    blocked = [] # Список заблокированных стратегий
    for key, data in stats.items():
        total = data["win"] + data["lose"]
        win_rate = (data["win"] / total) * 100 if total > 0 else 0
        
        if total >= 3 and win_rate < 55:
            advice.append(f"⛔ {key}: {win_rate:.0f}% побед. Отключено.")
            blocked.append(key) # Блокируем!
        elif total >= 3 and win_rate >= 60:
            advice.append(f"🔥 {key}: {win_rate:.0f}% побед. Отлично!")
            
    if not advice:
        return {"status": "ok", "message": "🤖 Рынок стабилен, ждем идеальных точек.", "blocked": []}
    return {"status": "ok", "message": " | ".join(advice), "blocked": blocked}

def get_market_data():
    url = "https://open-api.bingx.com/openApi/swap/v2/quote/ticker"
    try:
        res = requests.get(url, headers=HEADERS, timeout=10).json()
        if res.get("code") != 0: return []
        tickers = res["data"]
        coins = []
        for t in tickers:
            if "USDT" not in t["symbol"]: continue
            try: change = float(t.get("priceChangePercent", 0))
            except: change = 0.0
            coins.append({"symbol": t["symbol"], "change": change})
        return sorted(coins, key=lambda x: abs(x["change"]), reverse=True)
    except: return []

def get_current_price(symbol):
    try:
        url = f"https://open-api.bingx.com/openApi/swap/v2/quote/ticker?symbol={symbol}"
        res = requests.get(url, headers=HEADERS, timeout=3).json()
        if res.get("code") == 0: return float(res["data"]["lastPrice"])
        return None
    except: return None

def get_global_trend(symbol):
    try:
        url = f"https://open-api.bingx.com/openApi/swap/v3/quote/klines?symbol={symbol}&interval=1h&limit=200"
        res = requests.get(url, headers=HEADERS, timeout=3).json()
        if res.get("code") != 0: return None
        df = pd.DataFrame(res["data"])
        df["close"] = pd.to_numeric(df["close"])
        df["ema_200"] = df["close"].ewm(span=200, adjust=False).mean()
        return "UP" if df.iloc[-1]["close"] > df.iloc[-1]["ema_200"] else "DOWN"
    except: return None

def analyze_symbol(symbol, interval, blocked_list):
    try:
        url = f"https://open-api.bingx.com/openApi/swap/v3/quote/klines?symbol={symbol}&interval={interval}&limit=100"
        res = requests.get(url, headers=HEADERS, timeout=3).json()
        if res.get("code") != 0: return None
        
        df = pd.DataFrame(res["data"])
        df = df[["time", "open", "high", "low", "close", "volume"]]
        for col in ["open", "high", "low", "close", "volume"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        
        df["vol_ma"] = df["volume"].shift(1).rolling(20).mean()
        delta = df["close"].diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
        df["rsi"] = 100 - (100 / (1 + (gain / loss)))
        
        last = df.iloc[-1]
        prev = df.iloc[-2]
        
        recent_high = df["high"].iloc[-10:].max()
        recent_low = df["low"].iloc[-10:].min()
        consolidation_width = (recent_high - recent_low) / recent_low
        impulse_high = df["high"].iloc[-30:-10].max()
        
        if consolidation_width < 0.045:
            current_price = get_current_price(symbol)
            if current_price is None: current_price = last["close"]
            flag_height = recent_high - recent_low
            
            # ===== СТРАТЕГИЯ 1: ПРОБОЙ (Очень строгая) =====
            # Ищем SHORT
            if last["close"] < recent_low and last["volume"] > last["vol_ma"] * 2.0: # Объем x2.0!
                trend = get_global_trend(symbol)
                strat_name = f"Пробой Флага ({interval}) [SHORT]"
                if strat_name not in blocked_list and trend == "DOWN" and 40 <= last["rsi"] <= 65:
                    return {"symbol": symbol, "price": current_price, "direction": "SHORT", "strength": "HIGH", "time": str(last["time"]), "strategy": "Пробой Флага", "reasons": ["Пробой вниз", "Объем x2", "Тренд вниз"], "stop_loss": round(recent_high * 1.005, 6), "take_profit": round(current_price - flag_height, 6), "interval": interval}
                
            # Ищем LONG
            if impulse_high > recent_high and last["close"] > recent_high and last["volume"] > last["vol_ma"] * 2.0: # Объем x2.0!
                trend = get_global_trend(symbol)
                strat_name = f"Пробой Флага ({interval}) [LONG]"
                if strat_name not in blocked_list and trend == "UP" and 45 <= last["rsi"] <= 65: # RSI строго 45-65
                    return {"symbol": symbol, "price": current_price, "direction": "LONG", "strength": "HIGH", "time": str(last["time"]), "strategy": "Пробой Флага", "reasons": ["Пробой вверх", "Объем x2", "Тренд вверх"], "stop_loss": round(recent_low * 0.995, 6), "take_profit": round(current_price + flag_height, 6), "interval": interval}

            # ===== СТРАТЕГИЯ 2: ОТСКОК (Строгая) =====
            # LONG
            if prev["low"] <= recent_low * 1.005 and last["close"] > last["open"] and last["close"] > prev["high"]:
                trend = get_global_trend(symbol)
                strat_name = f"Отскок от пола ({interval}) [LONG]"
                if strat_name not in blocked_list and trend == "UP" and 45 <= last["rsi"] <= 65:
                    return {"symbol": symbol, "price": current_price, "direction": "LONG", "strength": "MEDIUM", "time": str(last["time"]), "strategy": "Отскок от пола", "reasons": [f"RSI {last['rsi']:.0f}", "Тренд вверх"], "stop_loss": round(recent_low * 0.995, 6), "take_profit": round(recent_high * 0.995, 6), "interval": interval}
            
            # SHORT
            if prev["high"] >= recent_high * 0.995 and last["close"] < last["open"] and last["close"] < prev["low"]:
                trend = get_global_trend(symbol)
                strat_name = f"Отскок от потолка ({interval}) [SHORT]"
                if strat_name not in blocked_list and trend == "DOWN" and 35 <= last["rsi"] <= 55:
                    return {"symbol": symbol, "price": current_price, "direction": "SHORT", "strength": "MEDIUM", "time": str(last["time"]), "strategy": "Отскок от потолка", "reasons": [f"RSI {last['rsi']:.0f}", "Тренд вниз"], "stop_loss": round(recent_high * 1.005, 6), "take_profit": round(recent_low * 1.005, 6), "interval": interval}

        return None
    except Exception:
        return None

@app.get("/api/scan")
def scan_market(interval: str = "1h", filter_24h: str = "all"):
    signals = []
    market_data = get_market_data()
    top_5_scanned = market_data[:5] 
    to_analyze = [c for c in market_data if abs(c["change"]) >= 5.0][:40]
    
    ai_data = get_ai_advice()
    blocked_list = ai_data.get("blocked", [])
    
    if not to_analyze:
        return {"status": "ok", "signals": [], "scanned": top_5_scanned, "ai_advice": ai_data}
        
    for item in to_analyze:
        symbol = item["symbol"]
        res = analyze_symbol(symbol, interval, blocked_list)
        if res:
            res["change_24h"] = round(item["change"], 2)
            signals.append(res)
        time.sleep(0.1)
        
    return {"status": "ok", "signals": signals, "scanned": top_5_scanned, "ai_advice": ai_data}

@app.post("/api/record_trade")
def record_trade(trade: dict):
    history = load_history()
    trade["date"] = datetime.now().strftime("%d.%m.%Y")
    history.append(trade)
    save_history(history)
    return {"status": "ok"}

app.mount("/", StaticFiles(directory=".", html=True), name="static")