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
    "SUIUSDT", "TAOUSDT", "HYPEUSDT"
)

INTERVAL = "1h"             # Часовой график (как на твоих скриншотах)
FAST_EMA_PERIOD = 9         # Зелёная линия (EMA 9)
SLOW_SMA_PERIOD = 13        # Синяя линия (SMA 13)

# --- Главный фильтр: наклон синей линии MA 13 (независимо от зазора) ---
CHECK_MA_SLOPE = True       # True = синяя MA 13 должна смотреть вверх для лонга и вниз для шорта
MIN_ADX = 14.0              # Лёгкая защита от полного штиля (можно поставить 0, чтобы отключить)
VOL_MULT = 0.85             # Отсекает только совсем «мёртвые» свечи без объёма

STATE_FILE = "state.json"
ALMATY_TZ = timezone(timedelta(hours=5))
# =============================================

TG_API = base64.b64decode("aHR0cHM6Ly9hcGkudGVsZWdyYW0ub3JnL2JvdA==").decode()
BYBIT_URL = base64.b64decode("aHR0cHM6Ly9hcGkuYnliaXQuY29tL3Y1L21hcmtldC9rbGluZQ==").decode()
BINANCE_URL = base64.b64decode("aHR0cHM6Ly9kYXRhLWFwaS5iaW5hbmNlLnZpc2lvbi9hcGkvdjMva2xpbmVz").decode()

def wait_for_exact_close():
    """Ждёт ровного закрытия часовой свечи (+3 сек), если запуск пришёл в :58."""
    now = time.time()
    rem = 3600 - (now % 3600)
    if 0 < rem <= 240:
        print(f"Ждём закрытия 1H свечи: {round(rem + 3.0, 1)} сек...", flush=True)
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

    # 1. Bybit Linear Perpetual (.P)
    try:
        params = {
            "category": "linear",
            "symbol": symbol,
            "interval": "60",
            "limit": limit
        }
        resp = requests.get(BYBIT_URL, params=params, timeout=10).json()
        raw_list = resp.get("result", {}).get("list", [])
        if len(raw_list) > 40:
            candles = []
            for item in reversed(raw_list):
                it = iter(item)
                open_ms = int(next(it))
                if open_ms + 3600_000 <= now_ms:
                    candles.append({
                        "time": open_ms,
                        "open": float(next(it)),
                        "high": float(next(it)),
                        "low": float(next(it)),
                        "close": float(next(it)),
                        "volume": float(next(it))
                    })
            if len(candles) > 40:
                return candles
    except Exception:
        pass

    # 2. Резерв: Binance Vision
    try:
        resp = requests.get(
            BINANCE_URL,
            params={"symbol": symbol, "interval": INTERVAL, "limit": limit},
            timeout=10
        ).json()
        if isinstance(resp, list) and len(resp) > 40:
            candles = []
            for item in resp:
                it = iter(item)
                open_ms = int(next(it))
                if open_ms + 3600_000 <= now_ms:
                    candles.append({
                        "time": open_ms,
                        "open": float(next(it)),
                        "high": float(next(it)),
                        "low": float(next(it)),
                        "close": float(next(it)),
                        "volume": float(next(it))
                    })
            if len(candles) > 40:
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

def calc_adx(candles: list, period: int = 14) -> float:
    n = len(candles)
    if n < period * 2:
        return 0.0
    trs, plus_dm, minus_dm = [], [], []
    for i in range(1, n):
        h, l = candles[i].get("high"), candles[i].get("low")
        ph, pl, pc = candles[i - 1].get("high"), candles[i - 1].get("low"), candles[i - 1].get("close")
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        up = h - ph
        dn = pl - l
        plus_dm.append(up if (up > dn and up > 0) else 0.0)
        minus_dm.append(dn if (dn > up and dn > 0) else 0.0)

    atr = sum(trs[:period])
    pdm = sum(plus_dm[:period])
    mdm = sum(minus_dm[:period])
    dxs = []

    for i in range(period, len(trs)):
        atr = atr - (atr / period) + trs[i]
        pdm = pdm - (pdm / period) + plus_dm[i]
        mdm = mdm - (mdm / period) + minus_dm[i]
        pdi = 100.0 * (pdm / atr) if atr > 0 else 0.0
        mdi = 100.0 * (mdm / atr) if atr > 0 else 0.0
        dx = 100.0 * abs(pdi - mdi) / (pdi + mdi) if (pdi + mdi) > 0 else 0.0
        dxs.append(dx)

    if len(dxs) < period:
        return 0.0
    adx = sum(dxs[:period]) / period
    for dx in dxs[period:]:
        adx = (adx * (period - 1) + dx) / period
    return round(adx, 1)

def main():
    wait_for_exact_close()
    now_str = datetime.now(ALMATY_TZ).strftime("%d.%m %H:%M")
    state = load_state()

    now_ts = int(time.time())
    state = {k: v for k, v in state.items() if isinstance(v, int) and now_ts - v < 86400}

    signals = []

    for sym in SYMBOLS:
        candles = get_closed_candles(sym, limit=100)
        if len(candles) < 40:
            continue

        closes = list(c.get("close") for c in candles)
        ema9 = calc_ema(closes, FAST_EMA_PERIOD)
        sma13 = calc_sma(closes, SLOW_SMA_PERIOD)
        adx_val = calc_adx(candles, 14)

        prev_ema, last_ema = ema9[-2], ema9[-1]
        prev_sma, last_sma = sma13[-2], sma13[-1]
        last_c = candles[-1]
        last_close = last_c.get("close")

        avg_vol = sum(c.get("volume") for c in candles[-11:-1]) / 10.0
        vol_ratio = round(last_c.get("volume") / avg_vol, 2) if avg_vol > 0 else 0.0

        candle_time_str = datetime.fromtimestamp((last_c.get("time") + 3600_000) / 1000, tz=ALMATY_TZ).strftime("%H:%M")

        # 1. Факт пересечения (белый плюсик +)
        cross_up = (prev_ema <= prev_sma) and (last_ema > last_sma)
        cross_down = (prev_ema >= prev_sma) and (last_ema < last_sma)

        # 2. Наклон самой синей линии MA 13 (главный фильтр от горизонтальной пилы)
        ma_slope_up = (last_sma > prev_sma) if CHECK_MA_SLOPE else True
        ma_slope_down = (last_sma < prev_sma) if CHECK_MA_SLOPE else True

        base_ok = (adx_val >= MIN_ADX) and (vol_ratio >= VOL_MULT)
        candle_key = f"{sym}_1H_CROSS_{last_c.get('time')}"

        if cross_up and ma_slope_up and base_ok and candle_key not in state:
            state.update({candle_key: now_ts})
            card = (
                f"🟢➕ <b>{sym}.P (1H) — ПЛЮСИК ВВЕРХ + НАКЛОН MA13!</b>\n"
                f"📈 EMA {FAST_EMA_PERIOD} (<code>{fmt_price(last_ema)}</code>) > MA {SLOW_SMA_PERIOD} (<code>{fmt_price(last_sma)}</code> ↗️)\n"
                f"💰 Закрытие ({candle_time_str}): <code>{fmt_price(last_close)}</code>\n"
                f"📊 ADX: <b>{adx_val}</b> | Объём: <b>{vol_ratio}x</b>"
            )
            signals.append(card)
            print(f"[{now_str}] {sym}: ПЛЮС ВВЕРХ + наклон MA13 (ADX {adx_val})", flush=True)

        elif cross_down and ma_slope_down and base_ok and candle_key not in state:
            state.update({candle_key: now_ts})
            card = (
                f"🔴➕ <b>{sym}.P (1H) — ПЛЮСИК ВНИЗ + НАКЛОН MA13!</b>\n"
                f"📉 EMA {FAST_EMA_PERIOD} (<code>{fmt_price(last_ema)}</code>) < MA {SLOW_SMA_PERIOD} (<code>{fmt_price(last_sma)}</code> ↘️)\n"
                f"💰 Закрытие ({candle_time_str}): <code>{fmt_price(last_close)}</code>\n"
                f"📊 ADX: <b>{adx_val}</b> | Объём: <b>{vol_ratio}x</b>"
            )
            signals.append(card)
            print(f"[{now_str}] {sym}: ПЛЮС ВНИЗ + наклон MA13 (ADX {adx_val})", flush=True)
        else:
            if cross_up or cross_down:
                reason = f"MA13 без наклона ({fmt_price(prev_sma)} -> {fmt_price(last_sma)})" if not (ma_slope_up or ma_slope_down) else f"ADX={adx_val}/vol={vol_ratio}"
                print(f"[{now_str}] {sym}: плюсик отфильтрован ({reason})", flush=True)
            else:
                print(f"[{now_str}] {sym}: свеча {candle_time_str}, нет пересечения", flush=True)

        time.sleep(0.15)

    save_state(state)

    if signals:
        header = f"➕ <b>СИГНАЛЫ MA/EMA 13/9 (1H) | {now_str}</b>\n\n"
        send_telegram(header + "\n\n".join(signals))
    else:
        print(f"[{now_str}] Чистых сигналов по 13 монетам нет.", flush=True)

if __name__ == "__main__":
    main()
