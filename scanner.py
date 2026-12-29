import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

API_KEY = os.environ["TWELVEDATA_API_KEY"]
NTFY_TOPIC = os.environ["NTFY_TOPIC"]
STATE_FILE = Path(".state/sent_signals.json")

PAIRS = [
    "EUR/USD", "GBP/USD", "USD/JPY", "AUD/USD", "USD/CHF", "USD/CAD",
    "BTC/USD", "ETH/USD", "SOL/USD", "XRP/USD",
]
INTERVALS = ["5min", "15min", "1h", "4h"]


def fetch_candles(symbol: str, interval: str, outputsize: int = 220):
    params = urllib.parse.urlencode({
        "symbol": symbol,
        "interval": interval,
        "outputsize": outputsize,
        "apikey": API_KEY,
    })
    url = f"https://api.twelvedata.com/time_series?{params}"
    with urllib.request.urlopen(url, timeout=20) as resp:
        data = json.loads(resp.read().decode())
    values = data.get("values")
    if not values:
        return []
    candles = [
        {
            "datetime": v["datetime"],
            "open": float(v["open"]),
            "high": float(v["high"]),
            "low": float(v["low"]),
            "close": float(v["close"]),
        }
        for v in reversed(values)
    ]
    return candles


def ema(closes, period: int):
    k = 2 / (period + 1)
    val = closes[0]
    out = [val]
    for c in closes[1:]:
        val = c * k + val * (1 - k)
        out.append(val)
    return out


def opening_wick_bull(c):
    return max(0.0, c["open"] - c["low"])


def opening_wick_bear(c):
    return max(0.0, c["high"] - c["open"])


def check_signal(candles, use_ema_filter: bool = True):
    if len(candles) < 205:
        return None
    closes = [c["close"] for c in candles]
    ema200 = ema(closes, 200)

    # Evaluate the latest closed candle as the trigger candidate
    trig = candles[-1]
    prev = candles[-2]
    ema_now = ema200[-1]

    # Bullish setup
    if trig["close"] > trig["open"] and prev["close"] < prev["open"]:
        if (not use_ema_filter) or (trig["close"] > ema_now):
            wick_ok = opening_wick_bull(trig) > opening_wick_bull(prev)
            # Scenario A: 1-candle pullback with no overlap against candle [-3]
            c3 = candles[-3]
            gap_ok = (c3["close"] > c3["open"]) and (prev["low"] > c3["low"])
            # Scenario B: 2+ pullback candles crossing into origin body
            body_cross = False
            for i in range(3, min(7, len(candles) - 1)):
                origin = candles[-i]
                if origin["close"] > origin["open"]:
                    body_low = min(origin["open"], origin["close"])
                    body_high = max(origin["open"], origin["close"])
                    if body_low <= prev["close"] <= body_high:
                        body_cross = True
                        break
            if wick_ok and (gap_ok or body_cross):
                kind = "GAP_PULLBACK" if gap_ok else "BODY_CROSS"
                return ("BUY", kind, trig)

    # Bearish setup
    if trig["close"] < trig["open"] and prev["close"] > prev["open"]:
        if (not use_ema_filter) or (trig["close"] < ema_now):
            wick_ok = opening_wick_bear(trig) > opening_wick_bear(prev)
            c3 = candles[-3]
            gap_ok = (c3["close"] < c3["open"]) and (prev["high"] < c3["high"])
            body_cross = False
            for i in range(3, min(7, len(candles) - 1)):
                origin = candles[-i]
                if origin["close"] < origin["open"]:
                    body_low = min(origin["open"], origin["close"])
                    body_high = max(origin["open"], origin["close"])
                    if body_low <= prev["close"] <= body_high:
                        body_cross = True
                        break
            if wick_ok and (gap_ok or body_cross):
                kind = "GAP_PULLBACK" if gap_ok else "BODY_CROSS"
                return ("SELL", kind, trig)

    return None


def send_ntfy(title: str, message: str, priority: str = "high"):
    url = NTFY_TOPIC if NTFY_TOPIC.startswith("http") else f"https://ntfy.sh/{NTFY_TOPIC}"
    req = urllib.request.Request(
        url,
        data=message.encode("utf-8"),
        headers={
            "Title": title,
            "Priority": priority,
            "Tags": "chart_with_upwards_trend,rotating_light",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15):
        pass


def main():
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    sent = set(json.loads(STATE_FILE.read_text())) if STATE_FILE.exists() else set()

    for symbol in PAIRS:
        for interval in INTERVALS:
            candles = fetch_candles(symbol, interval)
            sig = check_signal(candles, use_ema_filter=True)
            if sig:
                side, kind, trig = sig
                key = f"{symbol}|{interval}|{side}|{trig['datetime']}"
                if key not in sent:
                    msg = (
                        f"{side} {symbol} ({interval})\n"
                        f"Pattern: {kind}\n"
                        f"Close: {trig['close']} | Candle: {trig['datetime']}"
                    )
                    send_ntfy(f"Signal: {side} {symbol} {interval}", msg)
                    sent.add(key)
            time.sleep(8.5)  # Respect tight free-tier per-minute limits

    STATE_FILE.write_text(json.dumps(sorted(sent)[-2000:]))


if __name__ == "__main__":
    main()
