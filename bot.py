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

def download_year_15m(symbol: str) -> pd.DataFrame:
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - 365 * 24 * 3600 * 1000
    all_rows = []
    cur_start = start_ms

    while cur_start < end_ms:
        try:
            r = requests.get(
                BINANCE_URL,
                params={"symbol": symbol, "interval": "15m", "startTime": cur_start, "limit": 1000},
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
            cur_start = all_rows[-1][0] + 900_000
            time.sleep(0.05)
        except Exception as e:
            print(f"Ошибка загрузки {symbol}: {e}", flush=True)
            break

    if len(all_rows) < 2000:
        return pd.DataFrame()

    df = pd.DataFrame(all_rows, columns=("ts", "open", "high", "low", "close", "vol"))
    df = df.drop_duplicates(subset=["ts"]).sort_values("ts").reset_index(drop=True)
    df["dt"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    df["date"] = df["dt"].dt.date
    df["hour"] = df["dt"].dt.hour
    df["ema21"] = df["close"].ewm(span=21, adjust=False).mean()
    df["ema200"] = df["close"].ewm(span=200, adjust=False).mean()
    df["vol_sma"] = df["vol"].rolling(20).mean()

    h, l, c = df["high"], df["low"], df["close"]
    tr = pd.concat((h - l, (h - c.shift()).abs(), (l - c.shift()).abs()), axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1/14, adjust=False).mean()
    return df.dropna().reset_index(drop=True)
def test_morning_strategies(df: pd.DataFrame, strat: str, rr: float):
    """
    Окно 05:00 - 09:00 Алматы = 00:00 - 03:59 UTC.
    Предшествующее окно поздней Америки = 20:00 - 23:59 UTC (01:00 - 04:59 Алматы).
    """
    results = []
    dates = sorted(df["date"].unique())

    for idx in range(1, len(dates)):
        prev_day = df[df["date"] == dates[idx - 1]]
        cur_day = df[df["date"] == dates[idx]]

        late_us = prev_day[prev_day["hour"] >= 20]
        asia_open = cur_day[(cur_day["hour"] >= 0) & (cur_day["hour"] < 8)]
        if len(late_us) < 12 or len(asia_open) < 16:
            continue

        us_high = float(late_us["high"].max())
        us_low = float(late_us["low"].min())
        rng_pct = ((us_high - us_low) / us_low) * 100.0
        if rng_pct < 0.3 or rng_pct > 4.0:
            continue

        trade = None
        swept_h, swept_l = False, False

        for _, row in asia_open.iterrows():
            h, l, c, o = float(row["high"]), float(row["low"]), float(row["close"]), float(row["open"])
            hr = int(row["hour"])
            atr = float(row["atr"])
            ema21, ema200 = float(row["ema21"]), float(row["ema200"])
            vol_ok = float(row["vol"]) >= float(row["vol_sma"]) * 1.15

            if trade is not None:
                side, entry, sl, tp = trade
                if side == "LONG":
                    if l <= sl:
                        results.append(-1.0)
                        break
                    elif h >= tp:
                        results.append(rr)
                        break
                else:
                    if h >= sl:
                        results.append(-1.0)
                        break
                    elif l <= tp:
                        results.append(rr)
                        break
                continue

            # Ищем вход только в первые 3.5 часа после 05:00 Алматы (00:00 - 03:29 UTC)
            if hr >= 4:
                break

            if strat == "US_BREAKOUT":
                if c > us_high and c > ema200 and vol_ok:
                    sl = max(us_low, c - atr * 2.0)
                    if c - sl > 0:
                        trade = ("LONG", c, sl, c + (c - sl) * rr)
                elif c < us_low and c < ema200 and vol_ok:
                    sl = min(us_high, c + atr * 2.0)
                    if sl - c > 0:
                        trade = ("SHORT", c, sl, c - (sl - c) * rr)

            elif strat == "US_SWEEP":
                if h > us_high:
                    swept_h = True
                if l < us_low:
                    swept_l = True
                if swept_h and c < us_high and c < o and c < ema200:
                    sl = us_high * 1.002
                    if sl - c > 0:
                        trade = ("SHORT", c, sl, c - (sl - c) * rr)
                elif swept_l and c > us_low and c > o and c > ema200:
                    sl = us_low * 0.998
                    if c - sl > 0:
                        trade = ("LONG", c, sl, c + (c - sl) * rr)

            elif strat == "OPEN_DRIVE":
                if hr == 0 and abs(c - o) >= atr * 1.1 and vol_ok:
                    if c > o and c > ema200:
                        sl = l - atr * 0.5
                        trade = ("LONG", c, sl, c + (c - sl) * rr)
                    elif c < o and c < ema200:
                        sl = h + atr * 0.5
                        trade = ("SHORT", c, sl, c - (sl - c) * rr)

            elif strat == "PULLBACK":
                if c > ema200 and l <= ema21 * 1.002 and c > ema21 and c > o and vol_ok:
                    sl = c - atr * 1.8
                    trade = ("LONG", c, sl, c + (c - sl) * rr)
                elif c < ema200 and h >= ema21 * 0.998 and c < ema21 and c < o and vol_ok:
                    sl = c + atr * 1.8
                    trade = ("SHORT", c, sl, c - (sl - c) * rr)

    total = len(results)
    if total < 20:
        return 0, 0.0, -999.0
    wins = sum(1 for r in results if r > 0)
    wr = round((wins / total) * 100.0, 1)
    net_r = round(sum(results) - total * 0.05, 1)
    return total, wr, net_r

def run_morning_tournament():
    risk_usd = DEPOSIT * (RISK_PCT / 100.0)
    print("=== ТУРНИР УТРЕННИХ СТРАТЕГИЙ (05:00 - 09:00 АЛМАТЫ) ЗА 365 ДНЕЙ ===", flush=True)

    data_map = {}
    for sym in SYMBOLS:
        df = download_year_15m(sym)
        if not df.empty:
            data_map[sym] = df

    names = {
        "US_BREAKOUT": "1. ПРОБОЙ КОРИДОРА АМЕРИКИ (05:00+)",
        "US_SWEEP": "2. ЛОЖНЫЙ ВЫНОС АМЕРИКИ (Sweep 05:00+)",
        "OPEN_DRIVE": "3. ИМПУЛЬС ОТКРЫТИЯ ДНЯ (05:00-06:00)",
        "PULLBACK": "4. УТРЕННИЙ ОТКАТ К EMA 21 (05:00-09:00)"
    }

    for strat, title in names.items():
        for rr in (2.0, 3.0):
            total_r = 0.0
            total_tr = 0
            plus_coins = []
            for sym, df in data_map.items():
                cnt, wr, net_r = test_morning_strategies(df, strat, rr)
                if cnt >= 20:
                    total_r += net_r
                    total_tr += cnt
                    if net_r > 0:
                        plus_coins.append((net_r, sym, cnt, wr))
            plus_coins.sort(reverse=True)
            top_str = ", ".join(f"{s} ({r:+}R, WR {w}%)" for r, s, _, w in plus_coins[:5])
            print(f"\n{title} | RR 1:{rr}", flush=True)
            print(f"Итого: {total_tr} сд. | {round(total_r, 1):+}R ({round(total_r * risk_usd, 0):+}$) | Топ монеты: {top_str or 'нет'}", flush=True)

if __name__ == "__main__":
    run_morning_tournament()
