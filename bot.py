import os
import time
import base64
import requests
import pandas as pd

SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
    "LTCUSDT", "DASHUSDT", "AVAXUSDT", "UNIUSDT", "AAVEUSDT",
    "SUIUSDT", "TAOUSDT", "HYPEUSDT", "DOGEUSDT", "LINKUSDT"
)

DEPOSIT = 10000.0
RISK_PCT = 1.0

BINANCE_URL = base64.b64decode("aHR0cHM6Ly9kYXRhLWFwaS5iaW5hbmNlLnZpc2lvbi9hcGkvdjMva2xpbmVz").decode()

def download_year_tf(symbol: str, interval: str) -> pd.DataFrame:
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - 365 * 24 * 3600 * 1000
    step_ms = 3600_000 if interval == "1h" else 14400_000
    all_rows = []
    cur_start = start_ms

    while cur_start < end_ms:
        try:
            r = requests.get(
                BINANCE_URL,
                params={"symbol": symbol, "interval": interval, "startTime": cur_start, "limit": 1000},
                timeout=15
            ).json()
            if not isinstance(r, list) or len(r) == 0:
                break
            for item in r:
                it = iter(item)
                all_rows.append((
                    int(next(it)),
                    float(next(it)),
                    float(next(it)),
                    float(next(it)),
                    float(next(it)),
                    float(next(it))
                ))
            cur_start = all_rows[-1][0] + step_ms
            time.sleep(0.05)
        except Exception as e:
            print(f"Ошибка загрузки {symbol} ({interval}): {e}", flush=True)
            break

    if len(all_rows) < 500:
        return pd.DataFrame()

    df = pd.DataFrame(all_rows, columns=("ts", "open", "high", "low", "close", "vol"))
    df = df.drop_duplicates(subset=["ts"]).sort_values("ts").reset_index(drop=True)
    df["vol_sma"] = df["vol"].rolling(20).mean()

    h, l, c = df["high"], df["low"], df["close"]
    tr = pd.concat((h - l, (h - c.shift()).abs(), (l - c.shift()).abs()), axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1/14, adjust=False).mean()
    return df.dropna().reset_index(drop=True)
def backtest_smart_liquidity(df: pd.DataFrame, rr: float, swing_len: int = 4, max_age: int = 120):
    """
    Отбирает только ЖИРНЫЕ пулы ликвидности (Smart Liquidity):
    1. Двойные/ровные полки (Equal Highs / Equal Lows в пределах 0.25%)
    2. Пики с аномальным объёмом (Volume >= 1.4x от среднего)
    Торгует снятие (Sweep) с возвратом внутрь уровня.
    """
    highs = list(df["high"])
    lows = list(df["low"])
    opens = list(df["open"])
    closes = list(df["close"])
    vols = list(df["vol"])
    vol_smas = list(df["vol_sma"])
    atrs = list(df["atr"])

    raw_highs = []    # Все подтверждённые пики (price, idx)
    raw_lows = []     # Все подтверждённые впадины (price, idx)
    smart_highs = []  # Только жирные пулы сверху (price, idx, tag)
    smart_lows = []   # Только жирные пулы снизу (price, idx, tag)

    results = []
    in_trade = False
    side, entry, sl, tp = None, 0.0, 0.0, 0.0

    for i in range(swing_len * 2 + 1, len(df)):
        cand_idx = i - swing_len
        cand_h = highs[cand_idx]
        cand_l = lows[cand_idx]
        cand_vol = vols[cand_idx]
        cand_vsma = vol_smas[cand_idx]

        # 1. Проверяем новый локальный максимум
        if cand_h == max(highs[cand_idx - swing_len : cand_idx + swing_len + 1]):
            is_vol_spike = (cand_vol >= cand_vsma * 1.4)
            is_eqh = any(abs(cand_h - prev_p) / prev_p <= 0.0025 for prev_p, prev_i in raw_highs if cand_idx - prev_i <= max_age)
            if is_eqh or is_vol_spike:
                tag = "EQH" if is_eqh else "VOL"
                smart_highs.append((cand_h, cand_idx, tag))
            raw_highs.append((cand_h, cand_idx))

        # 2. Проверяем новый локальный минимум
        if cand_l == min(lows[cand_idx - swing_len : cand_idx + swing_len + 1]):
            is_vol_spike = (cand_vol >= cand_vsma * 1.4)
            is_eql = any(abs(cand_l - prev_p) / prev_p <= 0.0025 for prev_p, prev_i in raw_lows if cand_idx - prev_i <= max_age)
            if is_eql or is_vol_spike:
                tag = "EQL" if is_eql else "VOL"
                smart_lows.append((cand_l, cand_idx, tag))
            raw_lows.append((cand_l, cand_idx))

        # Очистка устаревших уровней
        raw_highs = [(p, idx) for p, idx in raw_highs if i - idx <= max_age]
        raw_lows = [(p, idx) for p, idx in raw_lows if i - idx <= max_age]
        smart_highs = [(p, idx, t) for p, idx, t in smart_highs if i - idx <= max_age]
        smart_lows = [(p, idx, t) for p, idx, t in smart_lows if i - idx <= max_age]

        h, l, o, c = highs[i], lows[i], opens[i], closes[i]
        atr = atrs[i]

        # 3. Сопровождение сделки
        if in_trade:
            if side == "LONG":
                if l <= sl:
                    results.append(-1.0)
                    in_trade = False
                elif h >= tp:
                    results.append(rr)
                    in_trade = False
            else:
                if h >= sl:
                    results.append(-1.0)
                    in_trade = False
                elif l <= tp:
                    results.append(rr)
                    in_trade = False

        # 4. Снятие жирной верхней полки -> SHORT
        new_sh = []
        for lvl, idx, tag in smart_highs:
            if h > lvl:
                if not in_trade and atr > 0 and c < lvl and c < o:
                    in_trade, side, entry = True, "SHORT", c
                    sl = max(h * 1.002, entry + atr * 1.5)
                    tp = entry - (sl - entry) * rr
            else:
                new_sh.append((lvl, idx, tag))
        smart_highs = new_sh

        # 5. Снятие жирной нижней полки -> LONG
        new_sl = []
        for lvl, idx, tag in smart_lows:
            if l < lvl:
                if not in_trade and atr > 0 and c > lvl and c > o:
                    in_trade, side, entry = True, "LONG", c
                    sl = min(l * 0.998, entry - atr * 1.5)
                    tp = entry + (entry - sl) * rr
            else:
                new_sl.append((lvl, idx, tag))
        smart_lows = new_sl

    total = len(results)
    if total < 8:
        return 0, 0.0, -999.0
    wins = sum(1 for r in results if r > 0)
    wr = round((wins / total) * 100.0, 1)
    net_r = round(sum(results) - total * 0.06, 1)
    return total, wr, net_r

def run_smart_test():
    risk_usd = DEPOSIT * (RISK_PCT / 100.0)
    print("=== ТЕСТ «УМНОЙ ЛИКВИДНОСТИ» (EQH/EQL + ОБЪЁМНЫЕ ПОЛКИ) ЗА 365 ДНЕЙ ===", flush=True)

    for tf, max_age in (("4h", 90), ("1h", 240)):
        print(f"\n==================== ТАЙМФРЕЙМ: {tf.upper()} ====================", flush=True)
        data_map = {}
        for sym in SYMBOLS:
            df = download_year_tf(sym, tf)
            if not df.empty:
                data_map[sym] = df

        for rr in (2.0, 2.5, 3.0):
            total_r = 0.0
            total_tr = 0
            plus_coins = []
            for sym, df in data_map.items():
                cnt, wr, net_r = backtest_smart_liquidity(df, rr=rr, swing_len=4, max_age=max_age)
                if cnt >= 8:
                    total_r += net_r
                    total_tr += cnt
                    if net_r > 0:
                        plus_coins.append((net_r, sym, cnt, wr))
            plus_coins.sort(reverse=True)
            top_str = ", ".join(f"{s} ({r:+}R, WR {w}%, {c} сд.)" for r, s, c, w in plus_coins[:6])
            print(f"\nСнятие жирной ликвидности ({tf.upper()}) | Тейк 1:{rr}", flush=True)
            print(f"Портфель: {total_tr} сд. | Итог: {round(total_r, 1):+}R ({round(total_r * risk_usd, 0):+}$)", flush=True)
            print(f"Лидеры: {top_str or 'нет'}", flush=True)

if __name__ == "__main__":
    run_smart_test()
