from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
import pandas as pd
import numpy as np
import requests
import time

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

HEADERS = {"User-Agent": "Mozilla/5.0"}

# 1. СБОР СТАТИСТИКИ ПО ВСЕМ МОНЕТАМ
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
            
        coins = sorted(coins, key=lambda x: abs(x["change"]), reverse=True)
        return coins
    except: return []

# 2. АНАЛИЗ МОНЕТЫ (Ищем "Флаг")
def analyze_symbol(symbol, interval):
    try:
        url = f"https://open-api.bingx.com/openApi/swap/v3/quote/klines?symbol={symbol}&interval={interval}&limit=100"
        res = requests.get(url, headers=HEADERS, timeout=5).json()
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
        
        recent_high = df["high"].iloc[-10:].max()
        recent_low = df["low"].iloc[-10:].min()
        consolidation_width = (recent_high - recent_low) / recent_low
        impulse_high = df["high"].iloc[-30:-10].max()
        
        if impulse_high > recent_high and consolidation_width < 0.03:
            if last["close"] < recent_low and last["volume"] > last["vol_ma"] * 1.2:
                return {"symbol": symbol, "price": round(last["close"], 4), "direction": "SHORT", "strength": "HIGH", "time": str(last["time"]), "reasons": ["Флаг", "Пробой вниз"]}
        return None
    except Exception:
        return None

# 3. ГЛАВНЫЙ ЦИКЛ СКАНИРОВАНИЯ
@app.get("/api/scan")
def scan_market(interval: str = "1h", filter_24h: str = "all"):
    signals = []
    market_data = get_market_data()
    
    top_5_scanned = market_data[:5] 
    to_analyze = [c for c in market_data if abs(c["change"]) >= 5.0][:40]
    
    if not to_analyze:
        return {"status": "ok", "signals": [], "scanned": top_5_scanned}
        
    for item in to_analyze:
        symbol = item["symbol"]
        res = analyze_symbol(symbol, interval)
        if res:
            res["change_24h"] = round(item["change"], 2)
            signals.append(res)
        time.sleep(0.1)
        
    return {"status": "ok", "signals": signals, "scanned": top_5_scanned}

# 4. ПОДКЛЮЧАЕМ САЙТ НАПРЯМУЮ (чтобы не открывать файл)
app.mount("/", StaticFiles(directory=".", html=True), name="static")