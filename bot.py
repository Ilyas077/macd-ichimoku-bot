import time
import base64
import requests
import pandas as pd

NEW_SYMBOLS = (
    "ICPUSDT", "SEIUSDT", "LDOUSDT", "ENAUSDT", "INJUSDT",
    "JTOUSDT", "JUPUSDT", "TIAUSDT", "ZECUSDT"
)

BINANCE_URL = base64.b64decode("aHR0cHM6Ly9kYXRhLWFwaS5iaW5hbmNlLnZpc2lvbi9hcGkvdjMva2xpbmVz").decode()

def download_year(symbol: str, interval: str) -> pd.DataFrame:
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - 365 * 24 * 3600 * 1000
    step_ms = 900_000 if interval == "15m" else 14400_000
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
            print(f"Ошибка {symbol} ({interval}): {e}", flush=True)
            break

    if len(all_rows) < 500:
        return pd.DataFrame()

    df = pd.DataFrame(all_rows, columns=("ts", "open", "high", "low", "close", "vol"))
    df = df.drop_duplicates(subset=["ts"]).sort_values("ts").reset_index(drop=True)
    df["dt"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    df["date"] = df["dt"].dt.date
    df["hour"] = df["dt"].dt.hour
    df["ema200"] = df["close"].ewm(span=200, adjust=False).mean()
    df["vol_sma"] = df["vol"].rolling(20).mean()

    h, l, c = df["high"], df["low"], df["close"]
    tr = pd.concat((h - l, (h - c.shift()).abs(), (l - c.shift()).abs()), axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1/14, adjust=False).mean()
    return df.dropna().reset_index(drop=True)
def test_session_sweep(df: pd.DataFrame, base_s: int, base_e: int, tr_s: int, tr_e: int, min_r: float, max_r: float, rr: float, use_ema: bool, use_vol: bool):
    results = []
    for _, day_df in df.groupby("date"):
        base_box = day_df[(day_df["hour"] >= base_s) & (day_df["hour"] < base_e)]
        tr_box = day_df[(day_df["hour"] >= tr_s) & (day_df["hour"] < tr_e + 4)]
        if len(base_box) < 20 or len(tr_box) < 12:
            continue

        b_high, b_low = float(base_box["high"].max()), float(base_box["low"].min())
        rng_pct = ((b_high - b_low) / b_low) * 100.0
        if not (min_r <= rng_pct <= max_r):
            continue

        trade = None
        swept_h, swept_l = False, False

        for _, row in tr_box.iterrows():
            h, l, c, o = float(row["high"]), float(row["low"]), float(row["close"]), float(row["open"])
            hr = int(row["hour"])

            if trade is not None:
                side, entry, sl, tp = trade
                if side == "LONG":
                    if l <= sl:
                        results.append(-1.0); break
                    elif h >= tp:
                        results.append(rr); break
                else:
                    if h >= sl:
                        results.append(-1.0); break
                    elif l <= tp:
                        results.append(rr); break
                continue

            if hr >= tr_e:
                break

            vol_ok = (float(row["vol"]) >= float(row["vol_sma"]) * 1.1) if use_vol else True
            up_ok = (c > float(row["ema200"])) if use_ema else True
            dn_ok = (c < float(row["ema200"])) if use_ema else True

            if h > b_high: swept_h = True
            if l < b_low: swept_l = True

            if swept_h and c < b_high and c < o and dn_ok and vol_ok:
                sl = b_high * 1.002
                if sl - c > 0:
                    trade = ("SHORT", c, sl, c - (sl - c) * rr)
            elif swept_l and c > b_low and c > o and up_ok and vol_ok:
                sl = b_low * 0.998
                if c - sl > 0:
                    trade = ("LONG", c, sl, c + (c - sl) * rr)

    total = len(results)
    if total < 25:
        return 0, 0.0, -999.0
    wr = round(sum(1 for r in results if r > 0) / total * 100.0, 1)
    net_r = round(sum(results) - total * 0.05, 1)
    return total, wr, net_r

def test_4h_smart(df: pd.DataFrame, rr: float = 3.0):
    highs, lows, opens, closes = list(df["high"]), list(df["low"]), list(df["open"]), list(df["close"])
    vols, vol_smas, atrs = list(df["vol"]), list(df["vol_sma"]), list(df["atr"])
    raw_h, raw_l, smart_h, smart_l = [], [], [], []
    results = []
    in_trade = False
    side, entry, sl, tp = None, 0.0, 0.0, 0.0

    for i in range(9, len(df)):
        ci = i - 4
        ch, cl, cv, cvs = highs[ci], lows[ci], vols[ci], vol_smas[ci]
        if ch == max(highs[ci - 4 : ci + 5]):
            if any(abs(ch - p) / p <= 0.0025 for p, pi in raw_h if ci - pi <= 90) or (cv >= cvs * 1.4):
                smart_h.append((ch, ci))
            raw_h.append((ch, ci))
        if cl == min(lows[ci - 4 : ci + 5]):
            if any(abs(cl - p) / p <= 0.0025 for p, pi in raw_l if ci - pi <= 90) or (cv >= cvs * 1.4):
                smart_l.append((cl, ci))
            raw_l.append((cl, ci))

        raw_h = [(p, idx) for p, idx in raw_h if i - idx <= 90]
        raw_l = [(p, idx) for p, idx in raw_l if i - idx <= 90]
        smart_h = [(p, idx) for p, idx in smart_h if i - idx <= 90]
        smart_l = [(p, idx) for p, idx in smart_l if i - idx <= 90]

        h, l, o, c, atr = highs[i], lows[i], opens[i], closes[i], atrs[i]
        if in_trade:
            if side == "LONG":
                if l <= sl: results.append(-1.0); in_trade = False
                elif h >= tp: results.append(rr); in_trade = False
            else:
                if h >= sl: results.append(-1.0); in_trade = False
                elif l <= tp: results.append(rr); in_trade = False

        new_sh = []
        for lvl, idx in smart_h:
            if h > lvl:
                if not in_trade and atr > 0 and c < lvl and c < o:
                    in_trade, side, entry = True, "SHORT", c
                    sl = max(h * 1.002, entry + atr * 1.5)
                    tp = entry - (sl - entry) * rr
            else:
                new_sh.append((lvl, idx))
        smart_h = new_sh

        new_sl = []
        for lvl, idx in smart_l:
            if l < lvl:
                if not in_trade and atr > 0 and c > lvl and c > o:
                    in_trade, side, entry = True, "LONG", c
                    sl = min(l * 0.998, entry - atr * 1.5)
                    tp = entry + (entry - sl) * rr
            else:
                new_sl.append((lvl, idx))
        smart_l = new_sl

    total = len(results)
    if total < 8:
        return 0, 0.0, -999.0
    wr = round(sum(1 for r in results if r > 0) / total * 100.0, 1)
    net_r = round(sum(results) - total * 0.06, 1)
    return total, wr, net_r

def run_new_coins_audit():
    print("=== ОТБОР 9 НОВЫХ МОНЕТ ЗА 365 ДНЕЙ (ЕВРОПА, АМЕРИКА И 4H ЛИКВИДНОСТЬ) ===", flush=True)
    for sym in NEW_SYMBOLS:
        df15 = download_year(sym, "15m")
        df4 = download_year(sym, "4h")
        if df15.empty or df4.empty:
            print(f"{sym}: недостаточно истории, пропускаем.", flush=True)
            continue

        best_eu, best_us = None, None
        for min_r, max_r in ((0.4, 2.5), (0.6, 3.5), (0.8, 4.5)):
            for rr in (1.5, 2.0, 2.5, 3.0):
                for tr in (True, False):
                    for vl in (True, False):
                        c_eu, w_eu, r_eu = test_session_sweep(df15, 0, 7, 7, 11, min_r, max_r, rr, tr, vl)
                        if c_eu >= 25 and (best_eu is None or r_eu > best_eu[0]):
                            best_eu = (r_eu, w_eu, c_eu, f"({min_r}, {max_r}, {rr}, {tr}, {vl})")

                        c_us, w_us, r_us = test_session_sweep(df15, 7, 13, 13, 17, min_r, max_r, rr, tr, vl)
                        if c_us >= 25 and (best_us is None or r_us > best_us[0]):
                            best_us = (r_us, w_us, c_us, f"({min_r}, {max_r}, {rr}, {tr}, {vl})")

        c_4h, w_4h, r_4h = test_4h_smart(df4, rr=3.0)

        eu_s = f"{best_eu[0]:+}R (WR {best_eu[1]}%, {best_eu[2]} сд.) cfg={best_eu[3]}" if best_eu else "нет"
        us_s = f"{best_us[0]:+}R (WR {best_us[1]}%, {best_us[2]} сд.) cfg={best_us[3]}" if best_us else "нет"
        h4_s = f"{r_4h:+}R (WR {w_4h}%, {c_4h} сд.)" if c_4h >= 8 else "нет"

        print(f"\n🪙 {sym}:", flush=True)
        print(f"   • Европа (12-16):  {eu_s}", flush=True)
        print(f"   • Америка (18-22): {us_s}", flush=True)
        print(f"   • Ликвидность 4H:  {h4_s}", flush=True)

if __name__ == "__main__":
    run_new_coins_audit()
