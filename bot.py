import os
import json
import base64
import requests
from datetime import datetime, timezone, timedelta

# ================= НАСТРОЙКИ =================
TELEGRAM_TOKEN = "".join((os.environ.get("TG_TOKEN") or "").split())
CHAT_ID = "".join((os.environ.get("TG_CHAT_ID") or "").split())

SYMBOL = "BTCUSDT"
INTERVAL = "1h"
MA_PERIOD = 13
MA_TYPE = "SMA"             # Точное совпадение с синей линией MA 13 на твоём TradingView
STATE_FILE = "state.json"
ALMATY_TZ = timezone(timedelta(hours=5))
# =============================================

TG_API = base64.b64decode("aHR0cHM6Ly9hcGkudGVsZWdyYW0ub3JnL2JvdA==").decode()
BYBIT_URL = base64.b64decode("aHR0cHM6Ly9hcGkuYnliaXQuY29tL3Y1L21hcmtldC9rbGluZQ==").decode()
BINANCE_URL = base64.b64decode("aHR0cHM6Ly9kYXRhLWFwaS5iaW5hbmNlLnZpc2lvbi9hcGkvdjMva2xpbmVz").decode()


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


def get_closed_candles(limit: int = 100) -> list:
    # 1. Основной источник: Bybit Spot (как на твоём скриншоте)
    try:
        params = {
            "category": "spot",
            "symbol": SYMBOL,
            "interval": "60",
            "limit": limit
        }
        resp = requests.get(BYBIT_URL, params=params, timeout=10).json()
        raw_list = resp.get("result", {}).get("list", [])
        if len(raw_list) > 30:
            candles = []
            for item in reversed(raw_list[1:]):
                it = iter(item)
                candles.append({
                    "time": int(next(it)),
                    "open": float(next(it)),
                    "high": float(next(it)),
                    "low": float(next(it)),
                    "close": float(next(it))
                })
            return candles
    except Exception as e:
        print(f"Bybit err: {e}", flush=True)

    # 2. Резервный источник: Binance Vision (если Bybit ограничен на сервере США)
    try:
        resp = requests.get(
            BINANCE_URL,
            params={"symbol": SYMBOL, "interval": INTERVAL, "limit": limit},
            timeout=10
        ).json()
        if isinstance(resp, list) and len(resp) > 30:
            candles = []
            for item in resp[:-1]:
                it = iter(item)
                candles.append({
                    "time": int(next(it)),
                    "open": float(next(it)),
                    "high": float(next(it)),
                    "low": float(next(it)),
                    "close": float(next(it))
                })
            return candles
    except Exception as e:
        print(f"Binance err: {e}", flush=True)

    return []


def calc_ma_series(closes: list, period: int, ma_type: str) -> list:
    n = len(closes)
    res = list(0.0 for _ in range(n))
    if ma_type.upper() == "SMA":
        for i in range(period - 1, n):
            res[i] = sum(closes[i - period + 1 : i + 1]) / period
    else:
        k = 2.0 / (period + 1)
        ema = sum(closes[:period]) / period
        res[period - 1] = ema
        for i in range(period, n):
            ema = closes[i] * k + ema * (1.0 - k)
            res[i] = ema
    return res


def main():
    now_str = datetime.now(ALMATY_TZ).strftime("%d.%m %H:%M")
    is_manual = (os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch")

    candles = get_closed_candles(limit=100)
    if len(candles) < MA_PERIOD + 5:
        print("Не удалось получить свечи BTCUSDT", flush=True)
        return

    closes = list(c.get("close") for c in candles)
    ma_vals = calc_ma_series(closes, MA_PERIOD, MA_TYPE)

    prev_c, last_c = candles[-2], candles[-1]
    prev_close, last_close = prev_c.get("close"), last_c.get("close")
    prev_ma, last_ma = ma_vals[-2], ma_vals[-1]

    candle_key = f"BTC_{last_c.get('time')}"
    state = load_state()

    cross_up = (prev_close <= prev_ma) and (last_close > last_ma)
    cross_down = (prev_close >= prev_ma) and (last_close < last_ma)

    diff_pct = round(((last_close - last_ma) / last_ma) * 100, 2)
    sign = "+" if diff_pct > 0 else ""

    if cross_up:
        if candle_key not in state or is_manual:
            state.update({candle_key: "UP"})
            save_state(state)
            msg = (
                f"🟢 <b>BTCUSDT (1H) — ЗАКРЫТИЕ ВЫШЕ MA {MA_PERIOD}!</b>\n\n"
                f"💰 Закрытие свечи: <code>{last_close:.1f}</code>\n"
                f"📈 MA {MA_PERIOD}: <code>{last_ma:.1f}</code> ({sign}{diff_pct}%)\n"
                f"🕒 Время (Алматы): {now_str}\n\n"
                f"👀 <i>BTC закрепился выше скользящей — можно искать лонги по рынку.</i>"
            )
            send_telegram(msg)
    elif cross_down:
        if candle_key not in state or is_manual:
            state.update({candle_key: "DOWN"})
            save_state(state)
            msg = (
                f"🔴 <b>BTCUSDT (1H) — ЗАКРЫТИЕ НИЖЕ MA {MA_PERIOD}!</b>\n\n"
                f"💰 Закрытие свечи: <code>{last_close:.1f}</code>\n"
                f"📉 MA {MA_PERIOD}: <code>{last_ma:.1f}</code> ({sign}{diff_pct}%)\n"
                f"🕒 Время (Алматы): {now_str}\n\n"
                f"👀 <i>BTC ушёл под скользящую — приоритет шорт или осторожность с лонгами.</i>"
            )
            send_telegram(msg)
    else:
        pos_txt = "ВЫШЕ 🟢" if last_close > last_ma else "НИЖЕ 🔴"
        print(f"[{now_str}] Пересечения нет. BTC {pos_txt} MA {MA_PERIOD} ({last_close:.1f} / {last_ma:.1f})", flush=True)
        if is_manual:
            msg = (
                f"ℹ️ <b>Тест BTCUSDT (1H) | {now_str}</b>\n"
                f"Нового пробоя на закрытой свече не было.\n\n"
                f"• Позиция: <b>{pos_txt} MA {MA_PERIOD}</b>\n"
                f"• Закрытие 1H: <code>{last_close:.1f}</code>\n"
                f"• MA {MA_PERIOD}: <code>{last_ma:.1f}</code> ({sign}{diff_pct}%)"
            )
            send_telegram(msg)


if __name__ == "__main__":
    main()
