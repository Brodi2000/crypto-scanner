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
ACTIVE_FILE = "active_trades.json"

TELEGRAM_TOKEN = "9156066453:AAFXuWNWwnl_rZkMgDXYgvw9r8BbZ15C19E"
TELEGRAM_CHAT_ID = "1133563108"
sent_tg_signals = set()

def load_json(filename):
    if os.path.exists(filename):
        try:
            with open(filename, "r", encoding="utf-8") as f: return json.load(f)
        except: return []
    return []

def save_json(filename, data):
    try:
        with open(filename, "w", encoding="utf-8") as f: json.dump(data, f, ensure_ascii=False, indent=2)
    except: pass

def get_ai_advice():
    history = load_json(HISTORY_FILE)
    if len(history) < 5:
        return {"status": "collecting", "message": "🤖 Собираю статистику для анализа...", "blocked": []}
    
    stats = {}
    for h in history:
        key = f"{h['strategy']} ({h['interval']}) [{h['direction']}]"
        if key not in stats: stats[key] = {"win": 0, "lose": 0}
        if h['result'] == "TP": stats[key]["win"] += 1
        else: stats[key]["lose"] += 1
            
    advice = []
    blocked = []
    for key, data in stats.items():
        total = data["win"] + data["lose"]
        win_rate = (data["win"] / total) * 100 if total > 0 else 0
        
        if total >= 3 and win_rate < 50: # Подняли планку с 55 до 50
            advice.append(f"⛔ {key}: {win_rate:.0f}% побед. Отключено.")
            blocked.append(key)
        elif total >= 3 and win_rate >= 60:
            advice.append(f"🔥 {key}: {win_rate:.0f}% побед. Отлично!")
            
    if not advice:
        return {"status": "ok", "message": "🤖 Рынок стабилен, ждем идеальных точек.", "blocked": []}
    return {"status": "ok", "message": " | ".join(advice), "blocked": blocked}

def get_market_data():
    try:
        res = requests.get("https://open-api.bingx.com/openApi/swap/v2/quote/ticker", headers=HEADERS, timeout=5).json()
        if res.get("code") != 0: return []
        return sorted([{"symbol": t["symbol"], "change": float(t.get("priceChangePercent", 0))} for t in res["data"] if "USDT" in t["symbol"]], key=lambda x: abs(x["change"]), reverse=True)
    except: return []

def get_current_price(symbol):
    try:
        res = requests.get(f"https://open-api.bingx.com/openApi/swap/v2/quote/ticker?symbol={symbol}", headers=HEADERS, timeout=3).json()
        if res.get("code") == 0: return float(res["data"]["lastPrice"])
        return None
    except: return None

def get_global_trend(symbol):
    try:
        res = requests.get(f"https://open-api.bingx.com/openApi/swap/v3/quote/klines?symbol={symbol}&interval=1h&limit=200", headers=HEADERS, timeout=3).json()
        if res.get("code") != 0: return None
        df = pd.DataFrame(res["data"])
        df["close"] = pd.to_numeric(df["close"])
        df["ema_200"] = df["close"].ewm(span=200, adjust=False).mean()
        return "UP" if df.iloc[-1]["close"] > df.iloc[-1]["ema_200"] else "DOWN"
    except: return None

def analyze_symbol(symbol, interval, blocked_list):
    try:
        res = requests.get(f"https://open-api.bingx.com/openApi/swap/v3/quote/klines?symbol={symbol}&interval={interval}&limit=100", headers=HEADERS, timeout=3).json()
        if res.get("code") != 0: return None
        
        df = pd.DataFrame(res["data"])
        df = df[["time", "open", "high", "low", "close", "volume"]]
        for col in ["open", "high", "low", "close", "volume"]: df[col] = pd.to_numeric(df[col], errors="coerce")
        
        df["vol_ma"] = df["volume"].shift(1).rolling(20).mean()
        delta = df["close"].diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
        df["rsi"] = 100 - (100 / (1 + (gain / loss)))
        df["atr"] = np.maximum(df["high"] - df["low"], np.maximum(abs(df["high"] - df["close"].shift(1)), abs(df["low"] - df["close"].shift(1)))).rolling(14).mean()
        
        last, prev = df.iloc[-1], df.iloc[-2]
        recent_high, recent_low = df["high"].iloc[-10:].max(), df["low"].iloc[-10:].min()
        
        if (recent_high - recent_low) / recent_low < 0.045:
            current_price = get_current_price(symbol) or last["close"]
            atr, trend = last["atr"], get_global_trend(symbol)
            if pd.isna(atr) or atr == 0: return None
            
            conf = 50
            vol_boost = last["volume"] > last["vol_ma"] * 2.0
            
            # LONG
            if (last["close"] > recent_high or (prev["low"] <= recent_low * 1.005 and last["close"] > last["open"])):
                if trend == "UP" and 45 <= last["rsi"] <= 65:
                    conf += 20 if last["close"] > recent_high else 15
                    if vol_boost: conf += 15
                    if min(last["open"], last["close"]) - last["low"] > abs(last["close"] - last["open"]): conf += 10
                    
                    if conf >= 70 and f"Пробой Флага ({interval}) [LONG]" not in blocked_list and f"Отскок от пола ({interval}) [LONG]" not in blocked_list:
                        return {"symbol": symbol, "price": current_price, "direction": "LONG", "strength": f"{conf}%", "time": str(last["time"]), "strategy": "Профи-вход (LONG)", "reasons": [f"RSI {last['rsi']:.0f}"], "stop_loss": round(current_price - atr * 1.5, 6), "take_profit": round(current_price + atr * 3.0, 6), "interval": interval}
            
            # SHORT
            if (last["close"] < recent_low or (prev["high"] >= recent_high * 0.995 and last["close"] < last["open"])):
                if trend == "DOWN" and 35 <= last["rsi"] <= 55:
                    conf += 20 if last["close"] < recent_low else 15
                    if vol_boost: conf += 15
                    if last["high"] - max(last["open"], last["close"]) > abs(last["close"] - last["open"]): conf += 10
                    
                    if conf >= 70 and f"Пробой Флага ({interval}) [SHORT]" not in blocked_list and f"Отскок от потолка ({interval}) [SHORT]" not in blocked_list:
                        return {"symbol": symbol, "price": current_price, "direction": "SHORT", "strength": f"{conf}%", "time": str(last["time"]), "strategy": "Профи-вход (SHORT)", "reasons": [f"RSI {last['rsi']:.0f}"], "stop_loss": round(current_price + atr * 1.5, 6), "take_profit": round(current_price - atr * 3.0, 6), "interval": interval}
        return None
    except: return None

# ===== ПРОВЕРКА ОТКРЫТЫХ СДЕЛОК (СИМУЛЯЦИЯ РЕАЛЬНОГО РЫНКА) =====
def check_active_trades():
    active = load_json(ACTIVE_FILE)
    history = load_json(HISTORY_FILE)
    remaining = []
    
    for trade in active:
        current_price = get_current_price(trade["symbol"])
        if not current_price:
            remaining.append(trade)
            continue
            
        hit_tp, hit_sl = False, False
        if trade["direction"] == "LONG":
            if current_price >= trade["take_profit"]: hit_tp = True
            elif current_price <= trade["stop_loss"]: hit_sl = True
        else:
            if current_price <= trade["take_profit"]: hit_tp = True
            elif current_price >= trade["stop_loss"]: hit_sl = True
            
        if hit_tp or hit_sl:
            trade["result"] = "TP" if hit_tp else "SL"
            trade["date"] = datetime.now().strftime("%d.%m.%Y")
            history.append(trade)
        else:
            remaining.append(trade)
            
    save_json(ACTIVE_FILE, remaining)
    save_json(HISTORY_FILE, history[-100:]) # Храним последние 100

@app.get("/api/scan")
def scan_market(interval: str = "1h", filter_24h: str = "all"):
    check_active_trades() # Проверяем старые сделки
    
    signals = []
    active_trades = load_json(ACTIVE_FILE)
    ai_data = get_ai_advice()
    
    for item in [c for c in get_market_data() if abs(c["change"]) >= 5.0][:40]:
        res = analyze_symbol(item["symbol"], interval, ai_data.get("blocked", []))
        if res:
            res["change_24h"] = round(item["change"], 2)
            signals.append(res)
            
            # Сохраняем в активные, если еще нет
            if not any(t["symbol"] == res["symbol"] and t["direction"] == res["direction"] for t in active_trades):
                active_trades.append(res)
                save_json(ACTIVE_FILE, active_trades)
                
            signal_id = f"{res['symbol']}_{res['direction']}_{res['time']}"
            if signal_id not in sent_tg_signals:
                sent_tg_signals.add(signal_id)
                try:
                    msg = f"🏆 <b>ПРОФИ-СИГНАЛ! ({res['strength']})</b>\n\n💰 {res['symbol']}\n📈 {res['direction']}\n💵 Вход: {res['price']}\n🎯 TP: {res['take_profit']}\n🛑 SL: {res['stop_loss']}"
                    requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage", json={"chat_id": TELEGRAM_CHAT_ID, "text": msg, "parse_mode": "HTML"}, timeout=5)
                except: pass
        time.sleep(0.1)
        
    return {"status": "ok", "signals": signals, "scanned": get_market_data()[:5], "ai_advice": ai_data, "active_trades": active_trades, "history": load_json(HISTORY_FILE)}

app.mount("/", StaticFiles(directory=".", html=True), name="static")