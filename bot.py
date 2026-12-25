import os
import time
import base64
import requests
import pandas as pd
import numpy as np

TG_TOKEN = "".join((os.environ.get("TG_TOKEN") or "").split())
CHAT_ID = "".join((os.environ.get("TG_CHAT_ID") or "").split())

SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
    "LTCUSDT", "DASHUSDT", "AVAXUSDT", "UNIUSDT", "AAVEUSDT",
    "SUIUSDT", "TAOUSDT", "HYPEUSDT"
)

DEPOSIT = 10000.0           # Начальный депозит ($)
RISK_PCT = 1.0              # Риск на 1 сделку (1% = 100$)
RR_RATIO = 3.0              # Тейк-профит 1 к 3

TG_API = base64.b64decode("aHR0cHM6Ly9hcGkudGVsZWdyYW0ub3JnL2JvdA==").decode()
BINANCE_URL = base64.b64decode("aHR0cHM6Ly9kYXRhLWFwaS5iaW5hbmNlLnZpc2lvbi9hcGkvdjMva2xpbmVz").decode()

def send_tg(text: str):
    if not TG_TOKEN or not CHAT_ID:
        return
    try:
        requests.post(
            f"{TG_API}{TG_TOKEN}/sendMessage",
            json={"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML"},
            timeout=15
        )
    except Exception as e:
        print(f"TG err: {e}", flush=True)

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
            print(f"Ошибка загрузки {symbol}: {e}", flush=True)
            break

    if len(all_rows) < 1000:
        print(f"{symbol}: мало данных ({len(all_rows)} свечей)", flush=True)
        return pd.DataFrame()

    df = pd.DataFrame(all_rows, columns=("ts", "open", "high", "low", "close", "vol"))
    df = df.drop_duplicates(subset=["ts"]).sort_values("ts").reset_index(drop=True)

    # Индикаторы: EMA 9, SMA 13, ATR 14, ADX 14
    df["ema9"] = df["close"].ewm(span=9, adjust=False).mean()
    df["sma13"] = df["close"].rolling(13).mean()

    h, l, c = df["high"], df["low"], df["close"]
    tr = pd.concat((h - l, (h - c.shift()).abs(), (l - c.shift()).abs()), axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1/14, adjust=False).mean()

    up, dn = h.diff(), -l.diff()
    pdi = 100 * pd.Series(np.where((up > dn) & (up > 0), up, 0.0)).ewm(alpha=1/14, adjust=False).mean() / df["atr"].replace(0, 1e-9)
    mdi = 100 * pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0)).ewm(alpha=1/14, adjust=False).mean() / df["atr"].replace(0, 1e-9)
    df["adx"] = (100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, 1e-9)).ewm(alpha=1/14, adjust=False).mean()
    df["vol_sma"] = df["vol"].rolling(10).mean()

    return df.dropna().reset_index(drop=True)
def backtest_cross_1h(df: pd.DataFrame, min_adx: float, sl_atr_mult: float = 2.0):
    results = []
    in_trade = False
    side, entry, sl, tp = None, 0.0, 0.0, 0.0

    for i in range(1, len(df)):
        row = df.iloc[i]
        prev = df.iloc[i - 1]

        if in_trade:
            h, l = float(row["high"]), float(row["low"])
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

        p_ema, l_ema = float(prev["ema9"]), float(row["ema9"])
        p_sma, l_sma = float(prev["sma13"]), float(row["sma13"])
        adx_val = float(row["adx"])
        vol_ok = float(row["vol"]) >= float(row["vol_sma"]) * 0.85

        cross_up = (p_ema <= p_sma) and (l_ema > l_sma) and (l_sma > p_sma)
        cross_dn = (p_ema >= p_sma) and (l_ema < l_sma) and (l_sma < p_sma)

        if adx_val >= min_adx and vol_ok:
            atr_val = float(row["atr"])
            risk = atr_val * sl_atr_mult
            if risk <= 0:
                continue

            if cross_up:
                in_trade = True
                side = "LONG"
                entry = float(row["close"])
                sl = entry - risk
                tp = entry + risk * RR_RATIO
            elif cross_dn:
                in_trade = True
                side = "SHORT"
                entry = float(row["close"])
                sl = entry + risk
                tp = entry - risk * RR_RATIO

    total = len(results)
    if total == 0:
        return 0, 0.0, 0.0
    wins = sum(1 for r in results if r > 0)
    wr = round((wins / total) * 100.0, 1)
    # Вычитаем 0.06R на комиссию биржи за вход и выход
    net_r = round(sum(results) - total * 0.06, 1)
    return total, wr, net_r

def run_test():
    risk_usd = DEPOSIT * (RISK_PCT / 100.0)
    print(f"=== ТЕСТ ПЕРЕСЕЧЕНИЯ EMA 9 / MA 13 (1H) ЗА 1 ГОД | RR 1:{RR_RATIO} | ДЕПОЗИТ {DEPOSIT}$ ===", flush=True)

    data_map = {}
    for sym in SYMBOLS:
        df = download_year_1h(sym)
        if not df.empty:
            data_map[sym] = df

    for min_adx in (0.0, 14.0, 20.0):
        print(f"\n--- РЕЖИМ ФИЛЬТРА: ADX >= {min_adx} + НАКЛОН MA 13 ---", flush=True)
        total_r = 0.0
        total_trades = 0
        coin_stats = []

        for sym, df in data_map.items():
            cnt, wr, net_r = backtest_cross_1h(df, min_adx=min_adx, sl_atr_mult=2.0)
            total_r += net_r
            total_trades += cnt
            profit_usd = round(net_r * risk_usd, 1)
            coin_stats.append((net_r, sym, cnt, wr, profit_usd))

        coin_stats.sort(key=lambda x: x[0], reverse=True)
        for net_r, sym, cnt, wr, p_usd in coin_stats:
            mark = "+" if net_r > 0 else ""
            print(f"{sym:10s} | Сделок: {cnt:3d} | WR: {wr:4.1f}% | Итог: {mark}{net_r:5.1f}R ({mark}{p_usd}$)", flush=True)

        total_usd = round(total_r * risk_usd, 1)
        print(f"ИТОГО ПО ПОРТФЕЛЮ (ADX >= {min_adx}): {total_trades} сделок | {round(total_r, 1):+}R | Прибыль: {total_usd:+}$ (с 10 000$)", flush=True)

if __name__ == "__main__":
    run_test()
