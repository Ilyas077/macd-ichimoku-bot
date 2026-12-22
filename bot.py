import os
import json
import time
import base64
import requests
from datetime import datetime, timezone, timedelta

# ================= НАСТРОЙКИ =================
TELEGRAM_TOKEN = "".join((os.environ.get("TG_TOKEN") or "").split())
CHAT_ID = "".join((os.environ.get("TG_CHAT_ID") or "").split())

SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
    "LTCUSDT", "DASHUSDT", "AVAXUSDT", "UNIUSDT", "AAVEUSDT",
    "SUIUSDT", "TAOUSDT"
)

INTERVAL = "15m"            # 15-минутный график
FAST_EMA_PERIOD = 9         # Зелёная линия (EMA 9)
SLOW_SMA_PERIOD = 13        # Синяя линия (SMA 13)
STATE_FILE = "state.json"
ALMATY_TZ = timezone(timedelta(hours=5))
# =============================================

TG_API = base64.b64decode("aHR0cHM6Ly9hcGkudGVsZWdyYW0ub3JnL2JvdA==").decode()
BYBIT_URL = base64.b64decode("aHR0cHM6Ly9hcGkuYnliaXQuY29tL3Y1L21hcmtldC9rbGluZQ==").decode()
BINANCE_URL = base64.b64decode("aHR0cHM6Ly9kYXRhLWFwaS5iaW5hbmNlLnZpc2lvbi9hcGkvdjMva2xpbmVz").decode()

def wait_for_exact_close():
    """Если запущено в :13, :28, :43 или :58, ждёт ровного закрытия 15m свечи (+3 сек)."""
    now = time.time()
    rem = 900 - (now % 900)
    if 0 < rem <= 180:
        print(f"Ждём закрытия 15m свечи: {round(rem + 3.0, 1)} сек...", flush=True)
        time.sleep(rem + 3.0)

def fmt_price(val: float) -> str:
    if val >= 100:
        return f"{val:.2f}"
    elif val >= 1:
        return f"{val:.4f}"
    return f"{val:.5f}"

def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}

def save_state(state: dict):
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"Ошибка сохранения state: {e}", flush=True)

def send_telegram(text: str):
    if not TELEGRAM_TOKEN or not CHAT_ID:
        print("Ошибка: не заданы TG_TOKEN или TG_CHAT_ID", flush=True)
        return
    url = f"{TG_API}{TELEGRAM_TOKEN}/sendMessage"
    payload = {"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML"}
    try:
        r = requests.post(url, json=payload, timeout=10)
        print(f"TG {r.status_code}: {r.text[:80]}", flush=True)
    except Exception as e:
        print(f"Ошибка Telegram: {e}", flush=True)

def get_closed_candles(symbol: str, limit: int = 100) -> list:
    now_ms = int(time.time() * 1000)

    # 1. Основной источник: Bybit Spot (15m = '15')
    try:
        params = {
            "category": "spot",
            "symbol": symbol,
            "interval": "15",
            "limit": limit
        }
        resp = requests.get(BYBIT_URL, params=params, timeout=10).json()
        raw_list = resp.get("result", {}).get("list", [])
        if len(raw_list) > 30:
            candles = []
            for item in reversed(raw_list):
                it = iter(item)
                open_ms = int(next(it))
                # Берём строго полностью закрытые 15-минутные свечи (900 000 мс)
                if open_ms + 900_000 <= now_ms:
                    candles.append({
                        "time": open_ms,
                        "open": float(next(it)),
                        "high": float(next(it)),
                        "low": float(next(it)),
                        "close": float(next(it))
                    })
            if len(candles) > 30:
                return candles
    except Exception:
        pass

    # 2. Резервный источник: Binance Vision
    try:
        resp = requests.get(
            BINANCE_URL,
            params={"symbol": symbol, "interval": INTERVAL, "limit": limit},
            timeout=10
        ).json()
        if isinstance(resp, list) and len(resp) > 30:
            candles = []
            for item in resp:
                it = iter(item)
                open_ms = int(next(it))
                if open_ms + 900_000 <= now_ms:
                    candles.append({
                        "time": open_ms,
                        "open": float(next(it)),
                        "high": float(next(it)),
                        "low": float(next(it)),
                        "close": float(next(it))
                    })
            if len(candles) > 30:
                return candles
    except Exception as e:
        print(f"Ошибка загрузки {symbol}: {e}", flush=True)

    return []

def calc_ema(closes: list, period: int) -> list:
    n = len(closes)
    res = list(0.0 for _ in range(n))
    k = 2.0 / (period + 1)
    ema = sum(closes[:period]) / period
    res[period - 1] = ema
    for i in range(period, n):
        ema = closes[i] * k + ema * (1.0 - k)
        res[i] = ema
    return res

def calc_sma(closes: list, period: int) -> list:
    n = len(closes)
    res = list(0.0 for _ in range(n))
    for i in range(period - 1, n):
        res[i] = sum(closes[i - period + 1 : i + 1]) / period
    return res

def main():
    wait_for_exact_close()
    now_str = datetime.now(ALMATY_TZ).strftime("%d.%m %H:%M")
    state = load_state()

    now_ts = int(time.time())
    state = {k: v for k, v in state.items() if isinstance(v, int) and now_ts - v < 86400}

    signals = []

    for sym in SYMBOLS:
        candles = get_closed_candles(sym, limit=100)
        if len(candles) < 30:
            continue

        closes = list(c.get("close") for c in candles)
        ema9 = calc_ema(closes, FAST_EMA_PERIOD)
        sma13 = calc_sma(closes, SLOW_SMA_PERIOD)

        prev_ema, last_ema = ema9[-2], ema9[-1]
        prev_sma, last_sma = sma13[-2], sma13[-1]
        last_c = candles[-1]
        last_close = last_c.get("close")

        candle_time_str = datetime.fromtimestamp((last_c.get("time") + 900_000) / 1000, tz=ALMATY_TZ).strftime("%H:%M")

        cross_up = (prev_ema <= prev_sma) and (last_ema > last_sma)
        cross_down = (prev_ema >= prev_sma) and (last_ema < last_sma)

        candle_key = f"{sym}_15M_CROSS_{last_c.get('time')}"

        if cross_up and candle_key not in state:
            state.update({candle_key: now_ts})
            card = (
                f"🟢➕ <b>{sym} (15M) — ПЛЮСИК ВВЕРХ!</b>\n"
                f"📈 EMA {FAST_EMA_PERIOD} (<code>{fmt_price(last_ema)}</code>) > MA {SLOW_SMA_PERIOD} (<code>{fmt_price(last_sma)}</code>)\n"
                f"💰 Закрытие свечи ({candle_time_str}): <code>{fmt_price(last_close)}</code>"
            )
            signals.append(card)
            print(f"[{now_str}] {sym}: ПЛЮС ВВЕРХ (свеча {candle_time_str})", flush=True)

        elif cross_down and candle_key not in state:
            state.update({candle_key: now_ts})
            card = (
                f"🔴➕ <b>{sym} (15M) — ПЛЮСИК ВНИЗ!</b>\n"
                f"📉 EMA {FAST_EMA_PERIOD} (<code>{fmt_price(last_ema)}</code>) < MA {SLOW_SMA_PERIOD} (<code>{fmt_price(last_sma)}</code>)\n"
                f"💰 Закрытие свечи ({candle_time_str}): <code>{fmt_price(last_close)}</code>"
            )
            signals.append(card)
            print(f"[{now_str}] {sym}: ПЛЮС ВНИЗ (свеча {candle_time_str})", flush=True)
        else:
            pos = "EMA9 > MA13" if last_ema > last_sma else "EMA9 < MA13"
            print(f"[{now_str}] {sym}: свеча {candle_time_str}, нет пересечения ({pos})", flush=True)

        time.sleep(0.15)

    save_state(state)

    if signals:
        header = f"➕ <b>ПЕРЕСЕЧЕНИЕ MA/EMA 13/9 (15M) | {now_str}</b>\n\n"
        send_telegram(header + "\n\n".join(signals))
    else:
        print(f"[{now_str}] Новых плюсиков по 12 монетам нет.", flush=True)

if __name__ == "__main__":
    main()
