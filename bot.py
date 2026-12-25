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

def download_year_4h(symbol: str) -> pd.DataFrame:
    """Скачивает ~2 190 свечей (4H) за последние 365 дней."""
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - 365 * 24 * 3600 * 1000
    all_rows = []
    cur_start = start_ms

    while cur_start < end_ms:
        try:
            r = requests.get(
                BINANCE_URL,
                params={"symbol": symbol, "interval": "4h", "startTime": cur_start, "limit": 1000},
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
            cur_start = all_rows[-1][0] + 14400_000
            time.sleep(0.05)
        except Exception as e:
            print(f"Ошибка загрузки {symbol}: {e}", flush=True)
            break

    if len(all_rows) < 500:
        return pd.DataFrame()

    df = pd.DataFrame(all_rows, columns=("ts", "open", "high", "low", "close", "vol"))
    df = df.drop_duplicates(subset=["ts"]).sort_values("ts").reset_index(drop=True)
    df["ema50"] = df["close"].ewm(span=50, adjust=False).mean()

    h, l, c = df["high"], df["low"], df["close"]
    tr = pd.concat((h - l, (h - c.shift()).abs(), (l - c.shift()).abs()), axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1/14, adjust=False).mean()
    return df.dropna().reset_index(drop=True)
def backtest_4h_liquidity(df: pd.DataFrame, mode: str, rr: float, swing_len: int = 4, use_ema: bool = False):
    """
    Находит неснятые полки ликвидности (Swing High / Swing Low) на 4H.
    mode='SWEEP' -> цена снимает полку тенью и закрывается обратно (разворот).
    mode='BREAKOUT' -> цена пробивает полку телом свечи (импульс).
    """
    highs = list(df["high"])
    lows = list(df["low"])
    opens = list(df["open"])
    closes = list(df["close"])
    ema50s = list(df["ema50"])
    atrs = list(df["atr"])

    active_highs = []  # Список неснятых верхних полок (price, bar_idx)
    active_lows = []   # Список неснятых нижних полок (price, bar_idx)

    results = []
    in_trade = False
    side, entry, sl, tp = None, 0.0, 0.0, 0.0

    for i in range(swing_len * 2 + 1, len(df)):
        # 1. Регистрируем новую подтверждённую полку ликвидности (swing_len баров назад)
        cand_idx = i - swing_len
        cand_h = highs[cand_idx]
        cand_l = lows[cand_idx]

        if cand_h == max(highs[cand_idx - swing_len : cand_idx + swing_len + 1]):
            active_highs.append((cand_h, cand_idx))
        if cand_l == min(lows[cand_idx - swing_len : cand_idx + swing_len + 1]):
            active_lows.append((cand_l, cand_idx))

        # Оставляем только свежие неснятые уровни (не старше 90 свечей = 15 дней)
        active_highs = [(p, idx) for p, idx in active_highs if i - idx <= 90]
        active_lows = [(p, idx) for p, idx in active_lows if i - idx <= 90]

        h, l, o, c = highs[i], lows[i], opens[i], closes[i]
        atr = atrs[i]
        ema50 = ema50s[i]

        # 2. Сопровождение открытой сделки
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

        # 3. Проверяем снятие / пробой верхних полок ликвидности
        new_highs = []
        for lvl, idx in active_highs:
            if h > lvl:
                # Ликвидность сверху снята! Удаляем полку из списка неснятых
                if not in_trade and atr > 0:
                    if mode == "SWEEP" and c < lvl and c < o:
                        if not use_ema or c < ema50:
                            in_trade, side, entry = True, "SHORT", c
                            sl = max(h * 1.002, entry + atr * 1.5)
                            tp = entry - (sl - entry) * rr
                    elif mode == "BREAKOUT" and c > lvl and c > o:
                        if not use_ema or c > ema50:
                            in_trade, side, entry = True, "LONG", c
                            sl = entry - atr * 2.0
                            tp = entry + (entry - sl) * rr
            else:
                new_highs.append((lvl, idx))
        active_highs = new_highs

        # 4. Проверяем снятие / пробой нижних полок ликвидности
        new_lows = []
        for lvl, idx in active_lows:
            if l < lvl:
                # Ликвидность снизу снята! Удаляем полку из списка неснятых
                if not in_trade and atr > 0:
                    if mode == "SWEEP" and c > lvl and c > o:
                        if not use_ema or c > ema50:
                            in_trade, side, entry = True, "LONG", c
                            sl = min(l * 0.998, entry - atr * 1.5)
                            tp = entry + (entry - sl) * rr
                    elif mode == "BREAKOUT" and c < lvl and c < o:
                        if not use_ema or c < ema50:
                            in_trade, side, entry = True, "SHORT", c
                            sl = entry + atr * 2.0
                            tp = entry - (sl - entry) * rr
            else:
                new_lows.append((lvl, idx))
        active_lows = new_lows

    total = len(results)
    if total < 10:
        return 0, 0.0, -999.0
    wins = sum(1 for r in results if r > 0)
    wr = round((wins / total) * 100.0, 1)
    net_r = round(sum(results) - total * 0.06, 1)
    return total, wr, net_r

def run_4h_test():
    risk_usd = DEPOSIT * (RISK_PCT / 100.0)
    print("=== ГОДОВОЙ ТЕСТ ПОЛОК ЛИКВИДНОСТИ (4H SWING LIQUIDITY) ПО 15 МОНЕТАМ ===", flush=True)

    data_map = {}
    for sym in SYMBOLS:
        df = download_year_4h(sym)
        if not df.empty:
            data_map[sym] = df

    for mode, label in (("SWEEP", "1. СНЯТИЕ ПОЛКИ ЛИКВИДНОСТИ (Ложный вынос -> Разворот)"), ("BREAKOUT", "2. ПРОБОЙ ПОЛКИ ЛИКВИДНОСТИ (Импульс по тренду)")):
        for rr in (2.5, 3.5):
            for use_ema in (False, True):
                total_r = 0.0
                total_tr = 0
                plus_coins = []
                for sym, df in data_map.items():
                    cnt, wr, net_r = backtest_4h_liquidity(df, mode=mode, rr=rr, swing_len=4, use_ema=use_ema)
                    if cnt >= 10:
                        total_r += net_r
                        total_tr += cnt
                        if net_r > 0:
                            plus_coins.append((net_r, sym, cnt, wr))
                plus_coins.sort(reverse=True)
                ema_txt = "+EMA50" if use_ema else "без EMA"
                top_str = ", ".join(f"{s} ({r:+}R, WR {w}%)" for r, s, _, w in plus_coins[:5])
                print(f"\n{label} | RR 1:{rr} ({ema_txt})", flush=True)
                print(f"Итого: {total_tr} сд. | {round(total_r, 1):+}R ({round(total_r * risk_usd, 0):+}$) | Топ: {top_str or 'нет'}", flush=True)

if __name__ == "__main__":
    run_4h_test()
