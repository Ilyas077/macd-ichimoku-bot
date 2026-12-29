import os
import json
import time
import base64
import requests
from datetime import datetime, timezone, timedelta

# ================= НАСТРОЙКИ ТРЕНД-БОТА «EMA 13 PULLBACK (1H) | RR 1:5» =================
TELEGRAM_TOKEN = "".join((os.environ.get("TG_TOKEN") or "").split())
CHAT_ID = "".join((os.environ.get("TG_CHAT_ID") or "").split())

DEPOSIT_USDT = 10000.0          # Размер счёта Hash Hedge ($10 000)
RISK_PCT = 0.25                 # Безопасный риск $25 на сделку
RR_RATIO = 5.0                  # Победитель годового теста: тейк 1 к 5 (+$125 на сделку)

# 7 лидеров годового теста с тейком 1:5 (+87.1R / +$2 177.5 за год):
SYMBOLS = (
    "XRPUSDT", "UNIUSDT", "BTCUSDT", "LINKUSDT",
    "ETHUSDT", "SUIUSDT", "AAVEUSDT"
)

EMA_FAST = 13                   # Синяя линия EMA 13
EMA_TREND = 100                 # Старший фильтр тренда EMA 100
MIN_ADX = 20.0                  # Защита от боковика
WAIT_HOURS = 5                  # Сколько часов ждём откат к EMA 13 после импульса
HOLIDAYS = ((12, 25), (1, 1))

STATE_FILE = "pullback_state.json"
ALMATY_TZ = timezone(timedelta(hours=5))
# =====================================================================================

TG_API = base64.b64decode("aHR0cHM6Ly9hcGkudGVsZWdyYW0ub3JnL2JvdA==").decode()
BINANCE_URL = base64.b64decode("aHR0cHM6Ly9kYXRhLWFwaS5iaW5hbmNlLnZpc2lvbi9hcGkvdjMva2xpbmVz").decode()

def wait_for_1h_close():
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return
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

def get_1h_candles(symbol: str, limit: int = 160) -> list:
    now_ms = int(time.time() * 1000)
    try:
        resp = requests.get(
            BINANCE_URL,
            params={"symbol": symbol, "interval": "1h", "limit": limit},
            timeout=10
        ).json()
        if isinstance(resp, list) and len(resp) > 110:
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
                        "vol": float(next(it))
                    })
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

def calc_atr_adx(candles: list, period: int = 14):
    n = len(candles)
    trs, plus_dm, minus_dm = [], [], []
    for i in range(1, n):
        h, l = candles[i].get("high"), candles[i].get("low")
        ph, pl, pc = candles[i - 1].get("high"), candles[i - 1].get("low"), candles[i - 1].get("close")
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        up = h - ph
        dn = pl - l
        plus_dm.append(up if (up > dn and up > 0) else 0.0)
        minus_dm.append(dn if (dn > up and dn > 0) else 0.0)

    atr = sum(trs[:period]) / period
    pdm = sum(plus_dm[:period])
    mdm = sum(minus_dm[:period])
    dxs = []

    for i in range(period, len(trs)):
        atr = (atr * (period - 1) + trs[i]) / period
        pdm = pdm - (pdm / period) + plus_dm[i]
        mdm = mdm - (mdm / period) + minus_dm[i]
        tr_sum = atr * period
        pdi = 100.0 * (pdm / tr_sum) if tr_sum > 0 else 0.0
        mdi = 100.0 * (mdm / tr_sum) if tr_sum > 0 else 0.0
        dx = 100.0 * abs(pdi - mdi) / (pdi + mdi) if (pdi + mdi) > 0 else 0.0
        dxs.append(dx)

    adx = sum(dxs[:period]) / period if len(dxs) >= period else 0.0
    for dx in dxs[period:]:
        adx = (adx * (period - 1) + dx) / period
    return atr, round(adx, 1)

def main():
    wait_for_1h_close()
    now_alm = datetime.now(ALMATY_TZ)
    time_str = now_alm.strftime("%d.%m %H:%M")
    now_ts = int(time.time())

    if now_alm.weekday() >= 5 or (now_alm.month, now_alm.day) in HOLIDAYS:
        print(f"[{time_str}] Выходной или праздник. Трендовый бот спит.", flush=True)
        return

    state = load_state()
    pending_map = state.get("pending", {})
    sent_map = state.get("sent", {})
    sent_map = {k: v for k, v in sent_map.items() if isinstance(v, int) and now_ts - v < 86400}

    risk_usdt = DEPOSIT_USDT * (RISK_PCT / 100.0)
    signals = []
    radar_notes = []

    for sym in SYMBOLS:
        candles = get_1h_candles(sym, limit=160)
        if len(candles) < 115:
            continue

        closes = list(c.get("close") for c in candles)
        opens = list(c.get("open") for c in candles)
        highs = list(c.get("high") for c in candles)
        lows = list(c.get("low") for c in candles)

        ema13 = calc_ema(closes, EMA_FAST)
        ema100 = calc_ema(closes, EMA_TREND)
        atr_val, adx_val = calc_atr_adx(candles, 14)

        c, o, h, l = closes[-1], opens[-1], highs[-1], lows[-1]
        e13, e100 = ema13[-1], ema100[-1]

        # 1. Проверяем откат к EMA 13 по активному ожиданию
        pend = pending_map.get(sym)
        if isinstance(pend, dict):
            exp_ts = pend.get("expire", 0)
            p_side = pend.get("side")
            if now_ts > exp_ts:
                pending_map.pop(sym, None)
            elif p_side == "LONG" and l <= e13 * 1.002 and c > e13 and c > o and atr_val > 0:
                pending_map.pop(sym, None)
                sent_map.update({f"{sym}_L": now_ts})
                entry = c
                risk_per_coin = atr_val * 2.0
                sl = entry - risk_per_coin
                tp = entry + risk_per_coin * RR_RATIO
                sl_pct = round((risk_per_coin / entry) * 100.0, 2)
                pos_coins = round(risk_usdt / risk_per_coin, 3)
                profit_usdt = round(risk_usdt * RR_RATIO, 1)
                signals.append(
                    f"🟢🌊 <b>TREND PULLBACK LONG — {sym}.P (1H)</b>\n\n"
                    f"📐 Откат к растущей EMA 13 (<code>{fmt_price(e13)}</code>) выше EMA 100\n"
                    f"💰 Вход: <code>{fmt_price(entry)}</code>\n"
                    f"🛑 Стоп-лосс (2 ATR): <code>{fmt_price(sl)}</code> (-{risk_usdt}$ | {sl_pct}%)\n"
                    f"🎯 Тейк-профит (1:{RR_RATIO}): <code>{fmt_price(tp)}</code> (+{profit_usdt}$)\n"
                    f"⚖️ Объём: <b>{pos_coins} {sym.replace('USDT', '')}</b>"
                )
            elif p_side == "SHORT" and h >= e13 * 0.998 and c < e13 and c < o and atr_val > 0:
                pending_map.pop(sym, None)
                sent_map.update({f"{sym}_S": now_ts})
                entry = c
                risk_per_coin = atr_val * 2.0
                sl = entry + risk_per_coin
                tp = entry - risk_per_coin * RR_RATIO
                sl_pct = round((risk_per_coin / entry) * 100.0, 2)
                pos_coins = round(risk_usdt / risk_per_coin, 3)
                profit_usdt = round(risk_usdt * RR_RATIO, 1)
                signals.append(
                    f"🔴🌊 <b>TREND PULLBACK SHORT — {sym}.P (1H)</b>\n\n"
                    f"📐 Откат к падающей EMA 13 (<code>{fmt_price(e13)}</code>) ниже EMA 100\n"
                    f"💰 Вход: <code>{fmt_price(entry)}</code>\n"
                    f"🛑 Стоп-лосс (2 ATR): <code>{fmt_price(sl)}</code> (-{risk_usdt}$ | {sl_pct}%)\n"
                    f"🎯 Тейк-профит (1:{RR_RATIO}): <code>{fmt_price(tp)}</code> (+{profit_usdt}$)\n"
                    f"⚖️ Объём: <b>{pos_coins} {sym.replace('USDT', '')}</b>"
                )

        # 2. Ищем новый 3-свечной импульс по тренду EMA 100
        if adx_val >= MIN_ADX:
            bull_run = (
                (closes[-1] > ema13[-1]) and (closes[-2] > ema13[-2]) and (closes[-3] > ema13[-3])
                and (closes[-1] > opens[-1]) and (closes[-2] > opens[-2])
                and (closes[-4] <= ema13[-4])
                and (ema13[-1] > ema13[-2] > ema13[-3])
                and (c > e100)
            )
            bear_run = (
                (closes[-1] < ema13[-1]) and (closes[-2] < ema13[-2]) and (closes[-3] < ema13[-3])
                and (closes[-1] < opens[-1]) and (closes[-2] < opens[-2])
                and (closes[-4] >= ema13[-4])
                and (ema13[-1] < ema13[-2] < ema13[-3])
                and (c < e100)
            )

            if bull_run and now_ts - sent_map.get(f"{sym}_L", 0) >= 28800:
                pending_map.update({sym: {"side": "LONG", "expire": now_ts + WAIT_HOURS * 3600}})
                radar_notes.append(f"🚀 <b>{sym}</b>: тренд ВВЕРХ (ADX {adx_val}) — ждём откат к EMA 13 (<code>{fmt_price(e13)}</code>)")
            elif bear_run and now_ts - sent_map.get(f"{sym}_S", 0) >= 28800:
                pending_map.update({sym: {"side": "SHORT", "expire": now_ts + WAIT_HOURS * 3600}})
                radar_notes.append(f"☄️ <b>{sym}</b>: тренд ВНИЗ (ADX {adx_val}) — ждём откат к EMA 13 (<code>{fmt_price(e13)}</code>)")

        time.sleep(0.12)

    save_state({"pending": pending_map, "sent": sent_map})

    if signals or radar_notes:
        parts = [f"🌊 <b>БОТ №2: ОТКАТ ПО ТРЕНДУ EMA 13 (1:5) | {time_str}</b>\n👉 <i>Действие: если «Вход» — открывай по рынку; если «Наблюдение» — ждём откат</i>"]

        if signals:
            parts.append("\n\n".join(signals))
        if radar_notes:
            parts.append("👀 <b>Наблюдение (ждём откат):</b>\n" + "\n".join(radar_notes))
        send_telegram("\n\n".join(parts))
    else:
        print(f"[{time_str}] Новых трендовых откатов по 7 лидерам нет.", flush=True)

if __name__ == "__main__":
    main()
