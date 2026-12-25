import os
import time
import base64
import requests
import pandas as pd

SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
    "LTCUSDT", "DASHUSDT", "AVAXUSDT", "UNIUSDT", "AAVEUSDT",
    "SUIUSDT", "TAOUSDT", "HYPEUSDT"
)

DEPOSIT = 10000.0           # Начальный депозит ($)
RISK_PCT = 1.0              # Риск на 1 сделку (1% = 100$)
RR_RATIO = 2.0              # Тейк-профит 1 к 2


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
            print(f"Ошибка загрузки {symbol}: {e}", flush=True)
            break

    if len(all_rows) < 1000:
        return pd.DataFrame()

    df = pd.DataFrame(all_rows, columns=("ts", "open", "high", "low", "close", "vol"))
    df = df.drop_duplicates(subset=["ts"]).sort_values("ts").reset_index(drop=True)

    df["ema50"] = df["close"].ewm(span=50, adjust=False).mean()
    df["vol_sma"] = df["vol"].rolling(15).mean()

    h, l, c = df["high"], df["low"], df["close"]
    tr = pd.concat((h - l, (h - c.shift()).abs(), (l - c.shift()).abs()), axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1/14, adjust=False).mean()

    return df.dropna().reset_index(drop=True)
def backtest_3_candles(df: pd.DataFrame, mode: str = "CONTINUATION"):
    """
    mode='CONTINUATION' -> Вход по тренду после 3 однонаправленных свечей на объёме (выше/ниже EMA 50).
    mode='REVERSAL' -> Вход в откат (разворот) после 3 свечей подряд.
    """
    results = []
    in_trade = False
    side, entry, sl, tp = None, 0.0, 0.0, 0.0

    for i in range(3, len(df)):
        row = df.iloc[i]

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

        c1, c2, c3 = df.iloc[i - 2], df.iloc[i - 1], df.iloc[i]
        o1, cl1 = float(c1["open"]), float(c1["close"])
        o2, cl2 = float(c2["open"]), float(c2["close"])
        o3, cl3 = float(c3["open"]), float(c3["close"])

        b1, b2, b3 = abs(cl1 - o1), abs(cl2 - o2), abs(cl3 - o3)
        atr3 = float(c3["atr"])
        vol_ok = float(c3["vol"]) >= float(c3["vol_sma"]) * 1.1
        ema50 = float(c3["ema50"])

        # 3 зелёные свечи подряд (каждая закрывается выше предыдущей, тело 3-й >= 0.6 ATR)
        three_green = (cl1 > o1) and (cl2 > o2) and (cl3 > o3) and (cl2 > cl1) and (cl3 > cl2) and (b3 >= atr3 * 0.6) and vol_ok
        # 3 красные свечи подряд
        three_red = (cl1 < o1) and (cl2 < o2) and (cl3 < o3) and (cl2 < cl1) and (cl3 < cl2) and (b3 >= atr3 * 0.6) and vol_ok

        risk = atr3 * 2.0
        if risk <= 0:
            continue

        if mode == "CONTINUATION":
            if three_green and cl3 > ema50:
                in_trade, side, entry = True, "LONG", cl3
                sl = entry - risk
                tp = entry + risk * RR_RATIO
            elif three_red and cl3 < ema50:
                in_trade, side, entry = True, "SHORT", cl3
                sl = entry + risk
                tp = entry - risk * RR_RATIO

        elif mode == "REVERSAL":
            if three_green:
                in_trade, side, entry = True, "SHORT", cl3
                sl = entry + risk
                tp = entry - risk * RR_RATIO
            elif three_red:
                in_trade, side, entry = True, "LONG", cl3
                sl = entry - risk
                tp = entry + risk * RR_RATIO

    total = len(results)
    if total == 0:
        return 0, 0.0, 0.0
    wins = sum(1 for r in results if r > 0)
    wr = round((wins / total) * 100.0, 1)
    net_r = round(sum(results) - total * 0.06, 1)
    return total, wr, net_r

def run_test():
    risk_usd = DEPOSIT * (RISK_PCT / 100.0)
    print(f"=== ТЕСТ «3 ИМПУЛЬСНЫЕ СВЕЧИ» (1H) ЗА 1 ГОД | RR 1:{RR_RATIO} | ДЕПОЗИТ {DEPOSIT}$ ===", flush=True)

    data_map = {}
    for sym in SYMBOLS:
        df = download_year_1h(sym)
        if not df.empty:
            data_map[sym] = df

    for mode, title in (("CONTINUATION", "1. ПРОДОЛЖЕНИЕ ТРЕНДА (вход по 3 свечам + EMA50)"), ("REVERSAL", "2. КОНТРТРЕНД / ОТКАТ (вход против 3 свечей)")):
        print(f"\n--- {title} ---", flush=True)
        total_r = 0.0
        total_trades = 0
        coin_stats = []

        for sym, df in data_map.items():
            cnt, wr, net_r = backtest_3_candles(df, mode=mode)
            total_r += net_r
            total_trades += cnt
            profit_usd = round(net_r * risk_usd, 1)
            coin_stats.append((net_r, sym, cnt, wr, profit_usd))

        coin_stats.sort(key=lambda x: x[0], reverse=True)
        for net_r, sym, cnt, wr, p_usd in coin_stats:
            mark = "+" if net_r > 0 else ""
            print(f"{sym:10s} | Сделок: {cnt:3d} | WR: {wr:4.1f}% | Итог: {mark}{net_r:5.1f}R ({mark}{p_usd}$)", flush=True)

        total_usd = round(total_r * risk_usd, 1)
        print(f"ИТОГО ПО ПОРТФЕЛЮ: {total_trades} сделок | {round(total_r, 1):+}R | Прибыль: {total_usd:+}$ (с 10 000$)", flush=True)

if __name__ == "__main__":
    run_test()
