import time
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
def sim_day_dir(day_df: pd.DataFrame, cfg: tuple, base_s: int, base_e: int, tr_s: int, tr_e: int, allowed_side: str):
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
                if l <= sl:
                    return (entry_ts, -1.0)
                elif h >= tp:
                    return (entry_ts, rr)
            else:
                if h >= sl:
                    return (entry_ts, -1.0)
                elif l <= tp:
                    return (entry_ts, rr)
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

        if allowed_side in ("BOTH", "SHORT") and swept_h and c < b_high and c < o and dn_ok and vol_ok:
            sl = b_high * 1.002
            risk = sl - c
            sl_pct = (risk / c) * 100.0
            if risk > 0 and (MIN_SL_PCT <= sl_pct <= MAX_SL_PCT):
                trade = ("SHORT", c, sl, c - risk * rr)
                entry_ts = ts
        elif allowed_side in ("BOTH", "LONG") and swept_l and c > b_low and c > o and up_ok and vol_ok:
            sl = b_low * 0.998
            risk = c - sl
            sl_pct = (risk / c) * 100.0
            if risk > 0 and (MIN_SL_PCT <= sl_pct <= MAX_SL_PCT):
                trade = ("LONG", c, sl, c + risk * rr)
                entry_ts = ts

    return None

def run_alternating_test():
    risk_usd = DEPOSIT * (RISK_PCT / 100.0)
    print(f"=== ТЕСТ ЧЕРЕДОВАНИЯ ДНЕЙ (ШАХМАТНЫЙ ПОРЯДОК) ЗА 365 ДНЕЙ | HASH HEDGE ($10 000, РИСК ${risk_usd}) ===", flush=True)

    coin_days = {}
    all_dates = set()
    for sym in ALL_SYMBOLS:
        df = download_year_15m(sym)
        if not df.empty:
            by_d = {d: grp for d, grp in df.groupby("date")}
            coin_days[sym] = by_d
            all_dates.update(by_d.keys())

    sorted_dates = sorted(list(all_dates))
    scenarios = (
        ("BOTH", "1. Базовый лидер (бот сам смотрит по рынку: Long и Short)"),
        ("ALT_A", "2. Чередование Дней А (День 1: Утро Long/Вечер Short -> День 2: Утро Short/Вечер Long)"),
        ("ALT_B", "3. Чередование Дней Б (День 1: Утро Short/Вечер Long -> День 2: Утро Long/Вечер Short)"),
    )

    for mode, title in scenarios:
        equity, peak, max_dd, worst_day = 0.0, 0.0, 0.0, 0.0
        trades, wins = 0, 0
        work_day_idx = 0

        for d in sorted_dates:
            if d.weekday() >= 5 or (d.month, d.day) in HOLIDAYS:
                continue

            if mode == "BOTH":
                eu_side, us_side = "BOTH", "BOTH"
            elif mode == "ALT_A":
                eu_side = "LONG" if (work_day_idx % 2 == 0) else "SHORT"
                us_side = "SHORT" if (work_day_idx % 2 == 0) else "LONG"
            else:
                eu_side = "SHORT" if (work_day_idx % 2 == 0) else "LONG"
                us_side = "LONG" if (work_day_idx % 2 == 0) else "SHORT"

            work_day_idx += 1
            day_pnl = 0.0

            for cfg_map, bs, be, ts_h, te_h, side_rule in (
                (EU_CONFIG, 0, 7, 7, 11, eu_side),
                (US_CONFIG, 7, 13, 13, 17, us_side)
            ):
                sigs = []
                for sym, cfg in cfg_map.items():
                    day_df = coin_days.get(sym, {}).get(d)
                    if day_df is not None:
                        res = sim_day_dir(day_df, cfg, bs, be, ts_h, te_h, side_rule)
                        if res is not None:
                            sigs.append(res)
                sigs.sort(key=lambda x: x[0])

                for _, r_res in sigs[:MAX_SIGNALS_PER_SESSION]:
                    day_pnl += (r_res - 0.05) * risk_usd
                    trades += 1
                    if r_res > 0:
                        wins += 1

            equity += day_pnl
            if equity > peak:
                peak = equity
            if peak - equity > max_dd:
                max_dd = peak - equity
            if day_pnl < worst_day:
                worst_day = day_pnl

        wr = round((wins / trades) * 100.0, 1) if trades > 0 else 0.0
        print(f"\n{title}", flush=True)
        print(f"   Сделок: {trades} | WR: {wr}% | Прибыль: +${round(equity, 1)} | Худший день: ${round(worst_day, 1)} | Макс. просадка: -${round(max_dd, 1)}", flush=True)

if __name__ == "__main__":
    run_alternating_test()
