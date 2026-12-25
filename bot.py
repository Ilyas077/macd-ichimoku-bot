import time
import base64
import requests
import pandas as pd

DEPOSIT = 10000.0
RISK_PCT = 0.3                  # $30 риск на сделку
FORCE_RR = 2.0                  # Единый тейк 1:2 (+$60 прибыль с тейка)
MAX_SIGNALS_PER_SESSION = 5     # Не больше 5 сделок на Европу и 5 на Америку

HOLIDAYS = ((12, 25), (1, 1))

EU_CONFIG = {
    "ENAUSDT":  (0.8, 4.5, 3.0, False, False),
    "BNBUSDT":  (0.4, 2.5, 3.0, False, False),
    "SUIUSDT":  (0.6, 3.5, 1.5, False, False),
    "UNIUSDT":  (0.6, 3.5, 2.0, False, True),
    "AAVEUSDT": (0.8, 4.5, 1.5, False, False),
    "ETHUSDT":  (0.8, 4.5, 3.0, True,  False),
    "LDOUSDT":  (0.6, 3.5, 2.0, False, True),
    "ICPUSDT":  (0.6, 3.5, 2.5, True,  False),
    "INJUSDT":  (0.6, 3.5, 2.5, False, True),
    "SOLUSDT":  (0.8, 4.5, 1.5, True,  False),
    "BTCUSDT":  (0.8, 4.5, 1.5, True,  False),
    "JTOUSDT":  (0.6, 3.5, 1.5, False, True),
}

US_CONFIG = {
    "LDOUSDT":  (0.4, 2.5, 3.0, False, True),
    "ZECUSDT":  (0.8, 4.5, 3.0, False, True),
    "JTOUSDT":  (0.6, 3.5, 2.0, True,  False),
    "SOLUSDT":  (0.4, 2.5, 1.5, True,  True),
    "LTCUSDT":  (0.4, 2.5, 3.0, True,  True),
    "TIAUSDT":  (0.6, 3.5, 2.0, False, True),
    "DASHUSDT": (0.8, 4.5, 1.5, True,  False),
    "JUPUSDT":  (0.8, 4.5, 2.0, True,  True),
    "SUIUSDT":  (0.4, 2.5, 2.5, True,  True),
    "TAOUSDT":  (0.8, 4.5, 3.0, True,  True),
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
            print(f"Ошибка загрузки {symbol}: {e}", flush=True)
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
def simulate_session_day(day_df: pd.DataFrame, cfg: tuple, base_s: int, base_e: int, tr_s: int, tr_e: int):
    min_r, max_r, _, use_ema, use_vol = cfg
    base_box = day_df[(day_df["hour"] >= base_s) & (day_df["hour"] < base_e)]
    tr_box = day_df[(day_df["hour"] >= tr_s) & (day_df["hour"] < tr_e + 5)]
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
                    return (entry_ts, FORCE_RR)
            else:
                if h >= sl:
                    return (entry_ts, -1.0)
                elif l <= tp:
                    return (entry_ts, FORCE_RR)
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
                trade = ("SHORT", c, sl, c - (sl - c) * FORCE_RR)
                entry_ts = ts
        elif swept_l and c > b_low and c > o and up_ok and vol_ok:
            sl = b_low * 0.998
            if c - sl > 0:
                trade = ("LONG", c, sl, c + (c - sl) * FORCE_RR)
                entry_ts = ts

    return None

def run_prop_simulation():
    risk_usd = DEPOSIT * (RISK_PCT / 100.0)
    print(f"=== СИМУЛЯЦИЯ HASH HEDGE ($10 000 | РИСК {RISK_PCT}% = ${risk_usd} | ЕДИНЫЙ RR 1:{FORCE_RR}) ===", flush=True)

    coin_days = {}
    all_dates = set()

    for sym in ALL_SYMBOLS:
        df = download_year_15m(sym)
        if df.empty:
            continue
        by_d = {d: grp for d, grp in df.groupby("date")}
        coin_days[sym] = by_d
        all_dates.update(by_d.keys())

    sorted_dates = sorted(list(all_dates))
    equity = 0.0
    peak_equity = 0.0
    max_total_dd = 0.0
    worst_day_usd = 0.0
    worst_day_date = None

    total_trades = 0
    total_wins = 0
    stage1_passed_days = []
    cur_stage_pnl = 0.0
    days_in_stage = 0

    for d in sorted_dates:
        # Фильтр выходных и праздников
        if d.weekday() >= 5 or (d.month, d.day) in HOLIDAYS:
            continue

        days_in_stage += 1
        day_pnl = 0.0

        # 1. Европа (12:00 - 16:00 Алматы = 07..11 UTC)
        eu_signals = []
        for sym, cfg in EU_CONFIG.items():
            day_df = coin_days.get(sym, {}).get(d)
            if day_df is not None:
                res = simulate_session_day(day_df, cfg, 0, 7, 7, 11)
                if res is not None:
                    eu_signals.append(res)
        eu_signals.sort(key=lambda x: x[0])
        for _, r_res in eu_signals[:MAX_SIGNALS_PER_SESSION]:
            pnl = (r_res - 0.05) * risk_usd
            day_pnl += pnl
            total_trades += 1
            if r_res > 0:
                total_wins += 1

        # 2. Америка (18:00 - 22:00 Алматы = 13..17 UTC)
        us_signals = []
        for sym, cfg in US_CONFIG.items():
            day_df = coin_days.get(sym, {}).get(d)
            if day_df is not None:
                res = simulate_session_day(day_df, cfg, 7, 13, 13, 17)
                if res is not None:
                    us_signals.append(res)
        us_signals.sort(key=lambda x: x[0])
        for _, r_res in us_signals[:MAX_SIGNALS_PER_SESSION]:
            pnl = (r_res - 0.05) * risk_usd
            day_pnl += pnl
            total_trades += 1
            if r_res > 0:
                total_wins += 1

        equity += day_pnl
        cur_stage_pnl += day_pnl

        if equity > peak_equity:
            peak_equity = equity
        dd = peak_equity - equity
        if dd > max_total_dd:
            max_total_dd = dd

        if day_pnl < worst_day_usd:
            worst_day_usd = day_pnl
            worst_day_date = d

        # Проверка прохождения Стадии 1 (+$500)
        if cur_stage_pnl >= 500.0:
            stage1_passed_days.append(days_in_stage)
            cur_stage_pnl = 0.0
            days_in_stage = 0

    wr = round((total_wins / total_trades) * 100.0, 1) if total_trades > 0 else 0.0
    avg_days = round(sum(stage1_passed_days) / len(stage1_passed_days), 1) if stage1_passed_days else 0

    print("\n================ ИТОГИ СИМУЛЯЦИИ ЗА 365 ДНЕЙ ================", flush=True)
    print(f"• Всего сделок за год: {total_trades} (только будни, без праздников)", flush=True)
    print(f"• Общий Win Rate (при RR 1:{FORCE_RR}): {wr}%", flush=True)
    print(f"• Чистая прибыль за год (после комиссий): +${round(equity, 2)} (+{round(equity/100, 1)}% к счёту)", flush=True)
    print(f"• Худший день за весь год: ${round(worst_day_usd, 2)} ({worst_day_date}) [Лимит Hash Hedge: -$500]", flush=True)
    print(f"• Максимальная просадка за год: -${round(max_total_dd, 2)} [Лимит Hash Hedge: -$1000]", flush=True)
    print(f"• Сколько раз за год заработано по +$500 (Стадия 1): {len(stage1_passed_days)} раз (в среднем за {avg_days} раб. дн.)", flush=True)

if __name__ == "__main__":
    run_prop_simulation()
