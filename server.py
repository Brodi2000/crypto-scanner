from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
import pandas as pd
import requests
import time

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

HEADERS = {"User-Agent": "Mozilla/5.0"}

def get_hot_symbols(filter_24h: str):
    url = "https://open-api.bingx.com/openApi/swap/v2/quote/ticker"
    try:
        res = requests.get(url, headers=HEADERS, timeout=10).json()
        if res.get("code") != 0:
            return []
        
        tickers = res["data"]
        hot_coins = []
        
        for t in tickers:
            if "USDT" not in t["symbol"]:
                continue
            try:
                change = float(t.get("priceChangePercent", 0))
            except:
                change = 0.0
                
            symbol = t["symbol"]
            
            if filter_24h == "up" and change >= 4.0:
                hot_coins.append({"symbol": symbol, "change": change})
            elif filter_24h == "down" and change <= -4.0:
                hot_coins.append({"symbol": symbol, "change": change})
            elif filter_24h == "all":
                if abs(change) >= 4.0: 
                    hot_coins.append({"symbol": symbol, "change": change})
        
        hot_coins = sorted(hot_coins, key=lambda x: abs(x["change"]), reverse=True)
        return hot_coins[:15]
        
    except Exception as e:
        print("Ошибка получения тикеров:", e)
        return []

def analyze_symbol(symbol, interval):
    try:
        url = f"https://open-api.bingx.com/openApi/swap/v3/quote/klines?symbol={symbol}&interval={interval}&limit=100"
        res = requests.get(url, headers=HEADERS, timeout=5).json()
        if res.get("code") != 0: return None
        
        df = pd.DataFrame(res["data"])
        df = df[["time", "open", "high", "low", "close", "volume"]]
        for col in ["open", "high", "low", "close", "volume"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
            
        df["prev_high"] = df["high"].shift(1).rolling(20).max()
        df["prev_low"] = df["low"].shift(1).rolling(20).min()
        df["vol_ma"] = df["volume"].shift(1).rolling(20).mean()
        df["ema_50"] = df["close"].ewm(span=50, adjust=False).mean()
        
        last = df.iloc[-1]
        
        if last["close"] > last["prev_high"] and last["volume"] > last["vol_ma"] * 1.8 and last["close"] > last["ema_50"]:
            return {"symbol": symbol, "price": round(last["close"], 4), "direction": "LONG", "strength": "HIGH", "time": str(last["time"])}
        
        if last["close"] < last["prev_low"] and last["volume"] > last["vol_ma"] * 1.8 and last["close"] < last["ema_50"]:
            return {"symbol": symbol, "price": round(last["close"], 4), "direction": "SHORT", "strength": "HIGH", "time": str(last["time"])}
            
        return None
    except Exception:
        return None

@app.get("/api/scan")
def scan_market(interval: str = "1h", filter_24h: str = "all"):
    signals = []
    hot_coins_data = get_hot_symbols(filter_24h)
    
    if not hot_coins_data:
        return {"status": "ok", "signals": []}
        
    for item in hot_coins_data:
        symbol = item["symbol"]
        res = analyze_symbol(symbol, interval)
        if res:
            res["change_24h"] = round(item["change"], 2)
            signals.append(res)
        time.sleep(0.1)
        
    return {"status": "ok", "signals": signals}