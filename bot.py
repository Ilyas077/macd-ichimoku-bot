import time
import random
import base64
import requests
import pandas as pd

DEPOSIT = 10000.0
RISK_PCT = 0.25                 # $25 риск на сделку
MAX_SIGNALS_PER_SESSION = 3     # До 3 сделок на Европу и 3 на Америку
MIN_SL_PCT = 0.45
MAX_SL_PCT = 1.60
HOLIDAYS = ((12, 25), (1, 1))

EU_CONFIG = {
    "ENAUSDT":  (0.8, 4.5, 2.5, False, False),
    "BNBUSDT":  (0.4, 2.5, 2.5, False, False),
    "SUIUSDT":  (0.6, 3.5, 1.5, False, False),
    "UNIUSDT":  (0.6, 3.5, 2.0, False, True),
    "AAVEUSDT": (0.8, 4.5, 1.5, False, False),
    "ETHUSDT":  (0.8, 4.5, 2.5, True,  False),
    "LDOUSDT":  (0.6, 3.5, 2.0, False, True),
    "ICPUSDT":  (0.6, 3.5, 2.5, True,  False),
    "INJUSDT":  (0.6, 3.5, 2.5, False, True),
    "SOLUSDT":  (0.8, 4.5, 1.5, True,  False),
    "BTCUSDT":  (0.8, 4.5, 1.5, True,  False),
    "JTOUSDT":  (0.6, 3.5, 1.5, False, True),
}

US_CONFIG = {
    "LDOUSDT":  (0.4, 2.5, 2.5, False, True),
    "ZECUSDT":  (0.8, 4.5, 2.5, False, True),
    "JTOUSDT":  (0.6, 3.5, 2.0, True,  False),
    "SOLUSDT":  (0.4, 2.5, 1.5, True,  True),
    "LTCUSDT":  (0.4, 2.5, 2.5, True,  True),
    "TIAUSDT":  (0.6, 3.5, 2.0, False, True),
    "DASHUSDT": (0.8, 4.5, 1.5, True,  False),
    "JUPUSDT":  (0.8, 4.5, 2.0, True,  True),
    "SUIUSDT":  (0.4, 2.5, 2.5, True,  True),
    "TAOUSDT":  (0.8, 4.5, 2.5, True,  True),
    "ICPUSDT":  (0.4, 2.5, 2.0, True,  False),
}

ALL_SYMBOLS = sorted(list(set(list(EU_CONFIG.keys()) + list(US_CONFIG.keys()))))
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
            print(f"Ошибка {symbol}: {e}", flush=True)
            break

    if len(all_rows) < 2000:
        return pd.DataFrame()

    df = pd.DataFrame(all_rows, columns=("ts", "open", "high", "low", "close", "vol"))
    df = df.drop_duplicates(subset=["ts"]).sort_values("ts").reset_index(drop=True)
    df["dt"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    df["date"] = df["dt"].dt.date
    df["hour"] = df["dt"].dt.hour
    df["ema200"] = df["close"].ewm(span=200, adjust=False).mean()
    df["vol_sma"] = df["vol"].rolling(20).mean()
    return df.dropna().reset_index(drop=True)
def sim_algo_day(day_df: pd.DataFrame, cfg: tuple, base_s: int, base_e: int, tr_s: int, tr_e: int):
    min_r, max_r, rr, use_ema, use_vol = cfg
    base_box = day_df[(day_df["hour"] >= base_s) & (day_df["hour"] < base_e)]
    tr_box = day_df[(day_df["hour"] >= tr_s) & (day_df["hour"] < tr_e + 6)]
    if len(base_box) < 20 or len(tr_box) < 10:
        return None

    b_high, b_low = float(base_box["high"].max()), float(base_box["low"].min())
    rng_pct = ((b_high - b_low) / b_low) * 100.0
    if not (min_r <= rng_pct <= max_r):
        return None

    trade = None
    swept_h, swept_l = False, False
    entry_ts = 0

    for _, row in tr_box.iterrows():
        h, l, c, o = float(row["high"]), float(row["low"]), float(row["close"]), float(row["open"])
        hr = int(row["hour"])
        ts = int(row["ts"])

        if trade is not None:
            side, entry, sl, tp = trade
            if side == "LONG":
                if l <= sl: return (entry_ts, -1.0)
                elif h >= tp: return (entry_ts, rr)
            else:
                if h >= sl: return (entry_ts, -1.0)
                elif l <= tp: return (entry_ts, rr)
            continue

        if hr >= tr_e:
            break

        v_sma = float(row["vol_sma"])
        v_ratio = (float(row["vol"]) / v_sma) if v_sma > 0 else 1.0
        vol_ok = (v_ratio >= 1.1) if use_vol else True
        up_ok = (c > float(row["ema200"])) if use_ema else True
        dn_ok = (c < float(row["ema200"])) if use_ema else True

        if h > b_high: swept_h = True
        if l < b_low: swept_l = True

        if swept_h and c < b_high and c < o and dn_ok and vol_ok:
            sl = b_high * 1.002
            risk = sl - c
            sl_pct = (risk / c) * 100.0
            if risk > 0 and (MIN_SL_PCT <= sl_pct <= MAX_SL_PCT):
                trade = ("SHORT", c, sl, c - risk * rr)
                entry_ts = ts
        elif swept_l and c > b_low and c > o and up_ok and vol_ok:
            sl = b_low * 0.998
            risk = c - sl
            sl_pct = (risk / c) * 100.0
            if risk > 0 and (MIN_SL_PCT <= sl_pct <= MAX_SL_PCT):
                trade = ("LONG", c, sl, c + risk * rr)
                entry_ts = ts
    return None

def sim_random_day(day_df: pd.DataFrame, tr_s: int, tr_e: int, rr: float):
    """Случайный вход вслепую в разнобой внутри торгового окна со стопом 0.9%."""
    tr_box = day_df[(day_df["hour"] >= tr_s) & (day_df["hour"] < tr_e + 6)]
    in_window = tr_box[(tr_box["hour"] >= tr_s) & (tr_box["hour"] < tr_e)]
    if len(in_window) < 4:
        return None

    # Выбираем случайную свечу и случайное направление (LONG или SHORT)
    pick_idx = random.choice(list(in_window.index))
    side = random.choice(("LONG", "SHORT"))
    entry = float(day_df.loc[pick_idx, "close"])
    risk = entry * 0.009  # Средний стоп 0.9%
    sl = entry - risk if side == "LONG" else entry + risk
    tp = entry + risk * rr if side == "LONG" else entry - risk * rr

    after = tr_box[tr_box.index > pick_idx]
    for _, row in after.iterrows():
        h, l = float(row["high"]), float(row["low"])
        if side == "LONG":
            if l <= sl: return -1.0
            elif h >= tp: return rr
        else:
            if h >= sl: return -1.0
            elif l <= tp: return rr
    return None

def run_monkey_test():
    random.seed(42)
    risk_usd = DEPOSIT * (RISK_PCT / 100.0)
    print(f"=== АЛГОРИТМ SESSION SWEEP ПРОТИВ СЛУЧАЙНЫХ ВХОДОВ В РАЗНОБОЙ (365 ДНЕЙ) ===", flush=True)

    coin_days = {}
    all_dates = set()
    for sym in ALL_SYMBOLS:
        df = download_year_15m(sym)
        if not df.empty:
            by_d = {d: grp for d, grp in df.groupby("date")}
            coin_days[sym] = by_d
            all_dates.update(by_d.keys())

    sorted_dates = sorted(list(all_dates))

    # 1. Наш алгоритм
    eq_a, pk_a, dd_a, wd_a, tr_a, w_a = 0.0, 0.0, 0.0, 0.0, 0, 0
    # 2. Полный рандом в разнобой (без привязки к алгоритму)
    eq_r, pk_r, dd_r, wd_r, tr_r, w_r = 0.0, 0.0, 0.0, 0.0, 0, 0

    for d in sorted_dates:
        if d.weekday() >= 5 or (d.month, d.day) in HOLIDAYS:
            continue

        # Алгоритм
        dp_a = 0.0
        for cfg_map, bs, be, ts_h, te_h in ((EU_CONFIG, 0, 7, 7, 11), (US_CONFIG, 7, 13, 13, 17)):
            sigs = []
            for sym, cfg in cfg_map.items():
                day_df = coin_days.get(sym, {}).get(d)
                if day_df is not None:
                    res = sim_algo_day(day_df, cfg, bs, be, ts_h, te_h)
                    if res is not None: sigs.append(res)
            sigs.sort(key=lambda x: x[0])
            for _, r_res in sigs[:MAX_SIGNALS_PER_SESSION]:
                dp_a += (r_res - 0.05) * risk_usd
                tr_a += 1
                if r_res > 0: w_a += 1
        eq_a += dp_a
        pk_a = max(pk_a, eq_a)
        dd_a = max(dd_a, pk_a - eq_a)
        wd_a = min(wd_a, dp_a)

        # Случайные входы в разнобой (по 3 случайные монеты в Европу и 3 в Америку)
        dp_r = 0.0
        for cfg_map, ts_h, te_h in ((EU_CONFIG, 7, 11), (US_CONFIG, 13, 17)):
            rand_syms = random.sample(list(cfg_map.keys()), MAX_SIGNALS_PER_SESSION)
            for sym in rand_syms:
                day_df = coin_days.get(sym, {}).get(d)
                if day_df is not None:
                    rr_val = cfg_map[sym][2]
                    res = sim_random_day(day_df, ts_h, te_h, rr_val)
                    if res is not None:
                        dp_r += (res - 0.05) * risk_usd
                        tr_r += 1
                        if res > 0: w_r += 1
        eq_r += dp_r
        pk_r = max(pk_r, eq_r)
        dd_r = max(dd_r, pk_r - eq_r)
        wd_r = min(wd_r, dp_r)

    print(f"\n1. НАШ АЛГОРИТМ (Session Sweep + фильтр стопа 0.45-1.60%):", flush=True)
    print(f"   Сделок: {tr_a} | WR: {round(w_a/tr_a*100, 1)}% | Итог: {round(eq_a, 1):+}$ | Худший день: ${round(wd_a, 1)} | Макс. просадка: -${round(dd_a, 1)}", flush=True)

    print(f"\n2. СЛУЧАЙНЫЕ ВХОДЫ В РАЗНОБОЙ (без привязки к алгоритму):", flush=True)
    print(f"   Сделок: {tr_r} | WR: {round(w_r/tr_r*100, 1)}% | Итог: {round(eq_r, 1):+}$ | Худший день: ${round(wd_r, 1)} | Макс. просадка: -${round(dd_r, 1)}", flush=True)

if __name__ == "__main__":
    run_monkey_test()
