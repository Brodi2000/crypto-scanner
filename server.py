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

# ========== НАСТРОЙКИ TELEGRAM ==========
TELEGRAM_TOKEN = "9156066453:AAFXuWNWwnl_rZkMgDXYgvw9r8BbZ15C19E"
TELEGRAM_CHAT_ID = "1133563108"
sent_tg_signals = set()

# ========== ИИ И ИСТОРИЯ ==========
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
    blocked = []
    for key, data in stats.items():
        total = data["win"] + data["lose"]
        win_rate = (data["win"] / total) * 100 if total > 0 else 0
        
        if total >= 3 and win_rate < 55:
            advice.append(f"⛔ {key}: {win_rate:.0f}% побед. Отключено.")
            blocked.append(key)
        elif total >= 3 and win_rate >= 60:
            advice.append(f"🔥 {key}: {win_rate:.0f}% побед. Отлично!")
            
    if not advice:
        return {"status": "ok", "message": "🤖 Рынок стабилен, ждем идеальных точек.", "blocked": []}
    return {"status": "ok", "message": " | ".join(advice), "blocked": blocked}

# ========== БИРЖА ==========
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

# ========== АНАЛИЗ (ПРОФЕССИОНАЛЬНЫЙ) ==========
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
        
        # RSI
        delta = df["close"].diff()
        gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
        df["rsi"] = 100 - (100 / (1 + (gain / loss)))
        
        # ATR (Динамический расчет волатильности)
        df["tr"] = np.maximum(df["high"] - df["low"], np.maximum(abs(df["high"] - df["close"].shift(1)), abs(df["low"] - df["close"].shift(1))))
        df["atr"] = df["tr"].rolling(14).mean()
        
        last = df.iloc[-1]
        prev = df.iloc[-2]
        
        recent_high = df["high"].iloc[-10:].max()
        recent_low = df["low"].iloc[-10:].min()
        consolidation_width = (recent_high - recent_low) / recent_low
        
        if consolidation_width < 0.045:
            current_price = get_current_price(symbol)
            if current_price is None: current_price = last["close"]
            
            atr_value = last["atr"]
            if atr_value == 0 or pd.isna(atr_value): return None
            
            # ===== ЛОГИКА "УМНОГО ТРЕЙДЕРА" =====
            confidence = 50 # Базовый уровень уверенности
            
            # 1. Проверка тренда (дает +20% к уверенности)
            trend = get_global_trend(symbol)
            
            # 2. Проверка объема (дает +15% к уверенности)
            volume_boost = last["volume"] > last["vol_ma"] * 2.0
            
            # --- СЦЕНАРИЙ LONG ---
            # Пробой вверх ИЛИ Отскок от пола
            is_long_breakout = last["close"] > recent_high
            is_long_bounce = prev["low"] <= recent_low * 1.005 and last["close"] > last["open"]
            
            if (is_long_breakout or is_long_bounce):
                if trend == "UP" and 45 <= last["rsi"] <= 65:
                    if is_long_breakout: confidence += 20
                    if is_long_bounce: confidence += 15
                    if volume_boost: confidence += 15
                    
                    # SMC фильтр: если у свечи длинный хвост снизу (отвержение цены) - это плюс
                    lower_wick = min(last["open"], last["close"]) - last["low"]
                    body = abs(last["close"] - last["open"])
                    if lower_wick > body: confidence += 10

                    # Если уверенность высокая - выдаем сигнал
                    if confidence >= 70:
                        # Умный Stop Loss и Take Profit на основе ATR!
                        sl = current_price - (atr_value * 1.5) # Стоп на 1.5 ATR
                        tp = current_price + (atr_value * 3.0) # Тейк на 3 ATR (Риск/Прибыль 1:2)
                        
                        strat_name = f"Пробой Флага ({interval}) [LONG]" if is_long_breakout else f"Отскок от пола ({interval}) [LONG]"
                        if strat_name not in blocked_list:
                            return {"symbol": symbol, "price": current_price, "direction": "LONG", "strength": f"{confidence}%", "time": str(last["time"]), "strategy": "Профи-вход (LONG)", "reasons": [f"RSI {last['rsi']:.0f}", f"Тренд UP"], "stop_loss": round(sl, 6), "take_profit": round(tp, 6), "interval": interval}

            # --- СЦЕНАРИЙ SHORT ---
            # Пробой вниз ИЛИ Отскок от потолка
            is_short_breakout = last["close"] < recent_low
            is_short_bounce = prev["high"] >= recent_high * 0.995 and last["close"] < last["open"]
            
            if (is_short_breakout or is_short_bounce):
                if trend == "DOWN" and 35 <= last["rsi"] <= 55:
                    if is_short_breakout: confidence += 20
                    if is_short_bounce: confidence += 15
                    if volume_boost: confidence += 15
                    
                    # SMC фильтр: если у свечи длинный хвост сверху (отвержение цены) - это плюс
                    upper_wick = last["high"] - max(last["open"], last["close"])
                    body = abs(last["close"] - last["open"])
                    if upper_wick > body: confidence += 10

                    if confidence >= 70:
                        sl = current_price + (atr_value * 1.5) 
                        tp = current_price - (atr_value * 3.0) 
                        
                        strat_name = f"Пробой Флага ({interval}) [SHORT]" if is_short_breakout else f"Отскок от потолка ({interval}) [SHORT]"
                        if strat_name not in blocked_list:
                            return {"symbol": symbol, "price": current_price, "direction": "SHORT", "strength": f"{confidence}%", "time": str(last["time"]), "strategy": "Профи-вход (SHORT)", "reasons": [f"RSI {last['rsi']:.0f}", f"Тренд DOWN"], "stop_loss": round(sl, 6), "take_profit": round(tp, 6), "interval": interval}

        return None
    except Exception as e:
        return None

# ========== СКАНИРОВАНИЕ ==========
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
            
            # ===== ОТПРАВКА В TELEGRAM (только для профи-сигналов) =====
            signal_id = f"{res['symbol']}_{res['direction']}_{res['time']}"
            if signal_id not in sent_tg_signals:
                sent_tg_signals.add(signal_id)
                try:
                    msg = (
                        f"🏆 <b>ПРОФИ-СИГНАЛ! ({res['strength']})</b>\n\n"
                        f"💰 Монета: <b>{res['symbol']}</b>\n"
                        f"📈 Направление: <b>{res['direction']}</b>\n"
                        f"💵 Цена входа: {res['price']} USDT\n"
                        f"🎯 TP: {res['take_profit']} | 🛑 SL: {res['stop_loss']}\n"
                        f"📊 Причина: {', '.join(res['reasons'])}"
                    )
                    requests.post(
                        f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                        json={"chat_id": TELEGRAM_CHAT_ID, "text": msg, "parse_mode": "HTML"},
                        timeout=5
                    )
                except Exception as e:
                    print("Ошибка Telegram:", e)
                    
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