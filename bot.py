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
EMA_FAST = 13               # Синяя линия EMA 13
EMA_TREND = 100             # Старший тренд EMA 100
MIN_ADX = 20.0              # Защита от боковика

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
    df["ema13"] = df["close"].ewm(span=EMA_FAST, adjust=False).mean()
    df["ema100"] = df["close"].ewm(span=EMA_TREND, adjust=False).mean()

    h, l, c = df["high"], df["low"], df["close"]
    tr = pd.concat((h - l, (h - c.shift()).abs(), (l - c.shift()).abs()), axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1/14, adjust=False).mean()

    up, dn = h.diff(), -l.diff()
    pdi = 100 * pd.Series(np.where((up > dn) & (up > 0), up, 0.0)).ewm(alpha=1/14, adjust=False).mean() / df["atr"].replace(0, 1e-9)
    mdi = 100 * pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0)).ewm(alpha=1/14, adjust=False).mean() / df["atr"].replace(0, 1e-9)
    df["adx"] = (100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, 1e-9)).ewm(alpha=1/14, adjust=False).mean()

    return df.dropna().reset_index(drop=True)
def backtest_ema13_pullback(df: pd.DataFrame, rr: float):
    closes = list(df["close"])
    opens = list(df["open"])
    highs = list(df["high"])
    lows = list(df["low"])
    emas = list(df["ema13"])
    e100s = list(df["ema100"])
    adxs = list(df["adx"])
    atrs = list(df["atr"])

    results = []
    in_trade = False
    side, entry, sl, tp = None, 0.0, 0.0, 0.0

    # Ожидание отката после импульса: (side, expire_idx)
    pending_side = None
    pending_expire = -1

    for i in range(5, len(df)):
        h, l, c, o = highs[i], lows[i], closes[i], opens[i]
        ema = emas[i]
        atr = atrs[i]

        # 1. Сопровождение открытой позиции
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
            continue

        # 2. Проверяем, не наступил ли откат к EMA 13 по активному ожиданию
        if pending_side is not None:
            if i > pending_expire:
                pending_side = None
            elif pending_side == "LONG":
                # Цена коснулась зоны EMA 13 сверху и закрылась зелёной свечой выше EMA 13
                if l <= ema * 1.002 and c > ema and c > o and atr > 0:
                    in_trade, side, entry = True, "LONG", c
                    risk = atr * 2.0
                    sl = entry - risk
                    tp = entry + risk * rr
                    pending_side = None
                    continue
            elif pending_side == "SHORT":
                # Цена коснулась зоны EMA 13 снизу и закрылась красной свечой ниже EMA 13
                if h >= ema * 0.998 and c < ema and c < o and atr > 0:
                    in_trade, side, entry = True, "SHORT", c
                    risk = atr * 2.0
                    sl = entry + risk
                    tp = entry - risk * rr
                    pending_side = None
                    continue

        # 3. Ищем новый 3-свечной импульс по тренду EMA 100
        if adxs[i] < MIN_ADX:
            continue

        bull_run = (
            (closes[i] > emas[i]) and (closes[i-1] > emas[i-1]) and (closes[i-2] > emas[i-2])
            and (closes[i] > opens[i]) and (closes[i-1] > opens[i-1])
            and (closes[i-3] <= emas[i-3])
            and (emas[i] > emas[i-1] > emas[i-2])
            and (c > e100s[i])
        )

        bear_run = (
            (closes[i] < emas[i]) and (closes[i-1] < emas[i-1]) and (closes[i-2] < emas[i-2])
            and (closes[i] < opens[i]) and (closes[i-1] < opens[i-1])
            and (closes[i-3] >= emas[i-3])
            and (emas[i] < emas[i-1] < emas[i-2])
            and (c < e100s[i])
        )

        if bull_run:
            pending_side = "LONG"
            pending_expire = i + 5  # Ждём откат к EMA 13 в течение 5 часов
        elif bear_run:
            pending_side = "SHORT"
            pending_expire = i + 5

    total = len(results)
    if total == 0:
        return 0, 0.0, 0.0
    wins = sum(1 for r in results if r > 0)
    wr = round((wins / total) * 100.0, 1)
    net_r = round(sum(results) - total * 0.05, 1)
    return total, wr, net_r

def run_pullback_test():
    risk_usd = DEPOSIT * (RISK_PCT / 100.0)
    print(f"=== ТЕСТ: ОТКАТ К EMA 13 ПОСЛЕ 3 СВЕЧЕЙ + EMA 100 + СТОП 2 ATR | РИСК ${risk_usd} ===", flush=True)

    data_map = {}
    for sym in SYMBOLS:
        df = download_year_1h(sym)
        if not df.empty:
            data_map[sym] = df

    for rr in (2.5, 3.0):
        print(f"\n--- ВАРИАНТ С ТЕЙКОМ 1:{rr} ---", flush=True)
        total_tr = 0
        total_r = 0.0
        stats = []

        for sym, df in data_map.items():
            cnt, wr, net_r = backtest_ema13_pullback(df, rr=rr)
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
        print(f"ИТОГО ПО ПОРТФЕЛЮ (14 монет): {total_tr} сд./год (~{total_pm}/мес) | {round(total_r, 1):+}R ({total_usd:+}$)", flush=True)

if __name__ == "__main__":
    run_pullback_test()
