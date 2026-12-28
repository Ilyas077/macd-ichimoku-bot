import time
import base64
import requests
import pandas as pd
import numpy as np

SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
    "LTCUSDT", "AVAXUSDT", "UNIUSDT", "AAVEUSDT", "SUIUSDT",
    "ENAUSDT", "LDOUSDT", "LINKUSDT", "DOGEUSDT"
)

DEPOSIT = 10000.0
RISK_PCT = 0.25             # $25 риск на сделку
EMA_PERIOD = 13             # Синяя линия EMA 13
MIN_ADX = 20.0              # Защита от боковика
RR_RATIO = 3.0              # Тейк-профит строго 1 к 3

BINANCE_URL = base64.b64decode("aHR0cHM6Ly9kYXRhLWFwaS5iaW5hbmNlLnZpc2lvbi9hcGkvdjMva2xpbmVz").decode()

def download_year_1h(symbol: str) -> pd.DataFrame:
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - 365 * 24 * 3600 * 1000
    all_rows = []
    cur_start = start_ms

    while cur_start < end_ms:
        try:
            r = requests.get(
                BINANCE_URL,
                params={"symbol": symbol, "interval": "1h", "startTime": cur_start, "limit": 1000},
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
            cur_start = all_rows[-1][0] + 3600_000
            time.sleep(0.05)
        except Exception as e:
            print(f"Ошибка {symbol}: {e}", flush=True)
            break

    if len(all_rows) < 1000:
        return pd.DataFrame()

    df = pd.DataFrame(all_rows, columns=("ts", "open", "high", "low", "close", "vol"))
    df = df.drop_duplicates(subset=["ts"]).sort_values("ts").reset_index(drop=True)
    df["ema13"] = df["close"].ewm(span=EMA_PERIOD, adjust=False).mean()

    h, l, c = df["high"], df["low"], df["close"]
    tr = pd.concat((h - l, (h - c.shift()).abs(), (l - c.shift()).abs()), axis=1).max(axis=1)
    atr = tr.ewm(alpha=1/14, adjust=False).mean()

    up, dn = h.diff(), -l.diff()
    pdi = 100 * pd.Series(np.where((up > dn) & (up > 0), up, 0.0)).ewm(alpha=1/14, adjust=False).mean() / atr.replace(0, 1e-9)
    mdi = 100 * pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0)).ewm(alpha=1/14, adjust=False).mean() / atr.replace(0, 1e-9)
    df["adx"] = (100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, 1e-9)).ewm(alpha=1/14, adjust=False).mean()

    return df.dropna().reset_index(drop=True)
def backtest_ema13_tight_sl(df: pd.DataFrame):
    closes = list(df["close"])
    opens = list(df["open"])
    highs = list(df["high"])
    lows = list(df["low"])
    emas = list(df["ema13"])
    adxs = list(df["adx"])

    results = []
    in_trade = False
    side, entry, sl, tp = None, 0.0, 0.0, 0.0
    last_bull_i = -999
    last_bear_i = -999

    for i in range(5, len(df)):
        h, l, c = highs[i], lows[i], closes[i]

        if in_trade:
            if side == "LONG":
                if l <= sl:
                    results.append(-1.0)
                    in_trade = False
                elif h >= tp:
                    results.append(RR_RATIO)
                    in_trade = False
            else:
                if h >= sl:
                    results.append(-1.0)
                    in_trade = False
                elif l <= tp:
                    results.append(RR_RATIO)
                    in_trade = False
            continue

        if adxs[i] < MIN_ADX:
            continue

        bull_run = (
            (closes[i] > emas[i]) and (closes[i-1] > emas[i-1]) and (closes[i-2] > emas[i-2])
            and (closes[i] > opens[i]) and (closes[i-1] > opens[i-1])
            and (closes[i-3] <= emas[i-3])
        )
        bull_slope = (emas[i] > emas[i-1] > emas[i-2])

        bear_run = (
            (closes[i] < emas[i]) and (closes[i-1] < emas[i-1]) and (closes[i-2] < emas[i-2])
            and (closes[i] < opens[i]) and (closes[i-1] < opens[i-1])
            and (closes[i-3] >= emas[i-3])
        )
        bear_slope = (emas[i] < emas[i-1] < emas[i-2])

        if bull_run and bull_slope and (i - last_bull_i >= 8):
            sl_cand = emas[i] * 0.9985
            risk = c - sl_cand
            sl_pct = (risk / c) * 100.0
            if 0.35 <= sl_pct <= 2.0:
                last_bull_i = i
                in_trade, side, entry, sl = True, "LONG", c, sl_cand
                tp = entry + risk * RR_RATIO

        elif bear_run and bear_slope and (i - last_bear_i >= 8):
            sl_cand = emas[i] * 1.0015
            risk = sl_cand - c
            sl_pct = (risk / c) * 100.0
            if 0.35 <= sl_pct <= 2.0:
                last_bear_i = i
                in_trade, side, entry, sl = True, "SHORT", c, sl_cand
                tp = entry - risk * RR_RATIO

    total = len(results)
    if total == 0:
        return 0, 0.0, 0.0
    wins = sum(1 for r in results if r > 0)
    wr = round((wins / total) * 100.0, 1)
    net_r = round(sum(results) - total * 0.06, 1)
    return total, wr, net_r

def run_test():
    risk_usd = DEPOSIT * (RISK_PCT / 100.0)
    print(f"=== ТЕСТ: 3 СВЕЧИ 1H + СТОП ЗА EMA 13 + ТЕЙК 1:3 | РИСК ${risk_usd} ===", flush=True)

    total_tr = 0
    total_r = 0.0
    stats = []

    for sym in SYMBOLS:
        df = download_year_1h(sym)
        if df.empty:
            continue
        cnt, wr, net_r = backtest_ema13_tight_sl(df)
        total_tr += cnt
        total_r += net_r
        pm = round(cnt / 12.0, 1)
        usd_val = round(net_r * risk_usd, 1)
        stats.append((net_r, sym, cnt, pm, wr, usd_val))

    stats.sort(key=lambda x: x[0], reverse=True)
    for net_r, sym, cnt, pm, wr, usd_val in stats:
        mark = "+" if net_r > 0 else ""
        print(f"{sym:9s} | За год: {cnt:3d} ({pm:4.1f}/мес) | WR: {wr:4.1f}% | Итог: {mark}{net_r:5.1f}R ({mark}{usd_val}$)", flush=True)

    total_pm = round(total_tr / 12.0, 1)
    total_usd = round(total_r * risk_usd, 1)
    print(f"\nИТОГО ПО ПОРТФЕЛЮ (14 монет): {total_tr} сд./год (~{total_pm}/мес) | {round(total_r, 1):+}R ({total_usd:+}$)", flush=True)

if __name__ == "__main__":
    run_test()
