r"""v9 대규모 퀀트 리서치 & 어블레이션 — v8 대비 6개 구조적 축 전면 검증 (KR_Top200 + US_BlueChip65, 2016~2026)

검증 축:
  - 기준선 (5): Bench_Index_BH, B1_v7_현행, B2_v8_순수주식, B3_v8_최종본, Sanity_Random20
  - Group A 청산 정밀화 (2): A1_FailedTrendExit, A2_BreakevenLock
  - Group B 3-State 시장 건강도 (3): R1_MHS_3State, R2_GoldenCrossSoft, R3_SMA200Slope
  - Group C 익일 시가 갭 가드 (3): E1_NoGapUp2, E2_GapBand_m4_p2, E3_NoGapDown3
  - Group D 듀얼엔진 단일 10슬롯 (3): M1_PB7_Breakout3_E3, M2_PB6_Breakout4_SMA50, M3_PB7_MonthlyMom3
  - Group E 듀얼모멘텀 다자산 방어 (2): D1_DualMom_RiskOff25, D2_DualMom_AllWeather_15_30
  - Group F 리스크 예산 정규화 (2): S1_Risk022_Cap12, S2_MHS_Risk022
  - 핵심 조합 K1~K6 (+ K1~K4 Pure 현금 0% 페어 = 10)

산출:
  - results/v9_research_kr.csv, results/v9_research_us.csv
  - results/v9_walkforward.csv
  - results/v9_annual_kr.csv, results/v9_annual_us.csv
  - results/v9_stress_mc.csv
"""
from __future__ import annotations

import time
from pathlib import Path
import numpy as np
import pandas as pd

from backtest_research_v7 import _inv_vol_amt, add_v7_indicators, monte_carlo_mdd

HERE = Path(__file__).parent
DATA_KR = HERE / "data"
DATA_US = HERE / "data_us"
RES = HERE / "results"
MAX_POS = 10

PERIODS = [
    ("전체(2016~2026)", "2016-01-01", None),
    ("IS(2016~2021)", "2016-01-01", "2021-12-31"),
    ("OOS(2022~2026)", "2022-01-01", None),
]

WF_WINDOWS = [(f"{y}-{str(y+2)[2:]}", f"{y}-01-01", f"{y+2}-12-31") for y in range(2016, 2025)]


def _read_ohlcv(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, index_col=0, parse_dates=True).sort_index()


def add_v9_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """v7 지표 + 엄격한 인과 55일 신고가 돌파(직전 55봉 고가 대비) 및 252일 고가."""
    out = add_v7_indicators(df)
    out["PREV_HIGH55"] = out["High"].shift(1).rolling(55).max()
    out["HIGH252"] = out["High"].rolling(252).max()
    out["BREAKOUT55"] = (out["Close"] >= out["PREV_HIGH55"]).fillna(False).astype(bool)
    out["NEAR_HIGH252"] = (out["Close"] >= 0.95 * out["HIGH252"]).fillna(False).astype(bool)
    return out


def load_kr_v9():
    u = pd.read_csv(DATA_KR / "universe200.csv", dtype={"Code": str})
    idx_df = _read_ohlcv(DATA_KR / "069500.csv")
    frames = {}
    for code in u["Code"]:
        f = DATA_KR / f"{code}.csv"
        if not f.exists():
            continue
        p = _read_ohlcv(f)
        if len(p) >= 300:
            frames[code] = add_v9_indicators(p)
    cash_etf = _read_ohlcv(DATA_KR / "153130.csv")
    def_etfs = {
        "148070": _read_ohlcv(DATA_KR / "148070.csv"),
        "132030": _read_ohlcv(DATA_KR / "132030.csv"),
        "138230": _read_ohlcv(DATA_KR / "138230.csv"),
    }
    return frames, idx_df["Close"], cash_etf, def_etfs


def load_us_v9():
    u = pd.read_csv(HERE / "us_bluechips.csv", dtype={"Code": str})
    idx_df = _read_ohlcv(DATA_US / "SPY.csv")
    frames = {}
    for tk in u["Code"].str.strip():
        f = DATA_US / f"{tk}.csv"
        if not f.exists():
            continue
        p = _read_ohlcv(f)
        if len(p) >= 300:
            frames[tk] = add_v9_indicators(p)
    cash_etf = _read_ohlcv(DATA_US / "BIL.csv")
    def_etfs = {
        "IEF": _read_ohlcv(DATA_US / "IEF.csv"),
        "GLD": _read_ohlcv(DATA_US / "GLD.csv"),
        "UUP": _read_ohlcv(DATA_US / "UUP.csv"),
    }
    return frames, idx_df["Close"], cash_etf, def_etfs


def compute_market_v9(frames: dict[str, pd.DataFrame], idx_close: pd.Series, cash_etf: pd.DataFrame, def_etfs: dict[str, pd.DataFrame]):
    all_idx = pd.DatetimeIndex(sorted(set().union(*[d.index for d in frames.values()])))
    sma50 = idx_close.rolling(50).mean()
    sma200 = idx_close.rolling(200).mean()
    mkt_ok = (idx_close > sma200).reindex(all_idx).fillna(False)
    above50 = (idx_close > sma50).reindex(all_idx).fillna(False)
    golden = (sma50 > sma200).reindex(all_idx).fillna(False)
    sma200_rising = (sma200 > sma200.shift(20)).reindex(all_idx).fillna(False)

    idx_ret = idx_close.pct_change()
    vol20 = (idx_ret.rolling(20).std() * np.sqrt(252.0)).reindex(all_idx)
    vol60 = (idx_ret.rolling(60).std() * np.sqrt(252.0)).reindex(all_idx)
    vol_scale = (0.16 / vol20.clip(lower=0.08)).clip(lower=0.35, upper=1.35).fillna(1.0)
    vol_ratio = (vol20 / vol60.replace(0, np.nan)).fillna(1.0)

    cash_c = cash_etf["Close"].reindex(all_idx, method="ffill")
    cash_o = cash_etf["Open"].reindex(all_idx).fillna(cash_c)
    rf_r63 = cash_etf["Close"].pct_change(63).reindex(all_idx, method="ffill").fillna(0.0)
    rf_r126 = cash_etf["Close"].pct_change(126).reindex(all_idx, method="ffill").fillna(0.0)

    def_data = {}
    for tk, edf in def_etfs.items():
        ec_raw = edf["Close"]
        r63 = ec_raw.pct_change(63).reindex(all_idx, method="ffill").fillna(-999.0)
        r126 = ec_raw.pct_change(126).reindex(all_idx, method="ffill").fillna(-999.0)
        ok200 = (ec_raw > ec_raw.rolling(200).mean()).reindex(all_idx, method="ffill").fillna(False)
        ec = ec_raw.reindex(all_idx, method="ffill")
        eo = edf["Open"].reindex(all_idx).fillna(ec)
        def_data[tk] = {"O": eo, "C": ec, "R63": r63, "R126": r126, "OK200": ok200}

    return {
        "all_idx": all_idx,
        "mkt_ok": mkt_ok,
        "above50": above50,
        "golden": golden,
        "sma200_rising": sma200_rising,
        "vol_scale": vol_scale,
        "vol_ratio": vol_ratio,
        "cash_o": cash_o,
        "cash_c": cash_c,
        "rf_r63": rf_r63,
        "rf_r126": rf_r126,
        "def_data": def_data,
    }


def slice_v9(frames: dict[str, pd.DataFrame], mkt: dict, start: str, end: str | None):
    idx = mkt["all_idx"]
    idx = idx[idx >= start]
    if end is not None:
        idx = idx[idx <= end]

    arrays = {}
    for code, df in frames.items():
        d = df.reindex(idx)
        arrays[code] = {
            "O": d["Open"].values,
            "H": d["High"].values,
            "C": d["Close"].ffill().values,
            "RAW_C": d["Close"].values,
            "MA20": d["MA20"].values,
            "SMA5": d["SMA5"].values,
            "SMA50": d["SMA50"].values,
            "SMA100": d["SMA100"].values,
            "SMA200": d["SMA200"].values,
            "ATR14": d["ATR14"].values,
            "IBS": d["IBS"].values,
            "VOL20": d["VOL20"].values,
            "CLENOW90": d["CLENOW90"].values,
            "STOCH_RSI": d["STOCH_RSI"].values,
            "VOL_SPIKE_DN": d["VOL_SPIKE_DN"].fillna(False).values.astype(bool),
            "BREAKOUT55": d["BREAKOUT55"].fillna(False).values.astype(bool),
            "NEAR_HIGH252": d["NEAR_HIGH252"].fillna(False).values.astype(bool),
        }

    def_sliced = {}
    for tk, dd in mkt["def_data"].items():
        def_sliced[tk] = {
            "O": dd["O"].reindex(idx).values.astype(float),
            "C": dd["C"].reindex(idx).values.astype(float),
            "R63": dd["R63"].reindex(idx).values.astype(float),
            "R126": dd["R126"].reindex(idx).values.astype(float),
            "OK200": dd["OK200"].reindex(idx).fillna(False).values.astype(bool),
        }

    pm = {
        "mkt_ok": mkt["mkt_ok"].reindex(idx).fillna(False).values.astype(bool),
        "above50": mkt["above50"].reindex(idx).fillna(False).values.astype(bool),
        "golden": mkt["golden"].reindex(idx).fillna(False).values.astype(bool),
        "sma200_rising": mkt["sma200_rising"].reindex(idx).fillna(False).values.astype(bool),
        "vol_scale": mkt["vol_scale"].reindex(idx).fillna(1.0).values.astype(float),
        "vol_ratio": mkt["vol_ratio"].reindex(idx).fillna(1.0).values.astype(float),
        "cash_o": mkt["cash_o"].reindex(idx).values.astype(float),
        "cash_c": mkt["cash_c"].reindex(idx).values.astype(float),
        "rf_r63": mkt["rf_r63"].reindex(idx).values.astype(float),
        "rf_r126": mkt["rf_r126"].reindex(idx).values.astype(float),
        "def_data": def_sliced,
    }
    return idx, pm, arrays


def block_bootstrap_mdd(eq: pd.Series, block_len: int = 5, n_trials: int = 1000, seed: int = 42) -> float:
    """일간 수익률 5일 블록 부트스트랩 1,000회 -> 95th percentile MDD%."""
    rets = eq.pct_change().dropna().values
    n = len(rets)
    if n < block_len * 3:
        return 0.0
    rng = np.random.default_rng(seed)
    n_blocks = int(np.ceil(n / block_len))
    max_start = n - block_len + 1
    mdds = np.empty(n_trials, dtype=float)
    for k in range(n_trials):
        starts = rng.integers(0, max_start, size=n_blocks)
        idx_arr = (starts[:, None] + np.arange(block_len)[None, :]).ravel()[:n]
        step = 1.0 + rets[idx_arr]
        path = np.cumprod(step)
        peaks = np.maximum.accumulate(path)
        mdds[k] = abs(float((path / peaks - 1.0).min())) * 100.0
    return round(float(np.percentile(mdds, 95)), 1)


def calc_metrics_v9(
    eq: pd.Series,
    inv: list[float],
    def_inv: list[float],
    rf_close: np.ndarray,
    trades: list[float],
    hold_days: list[int],
    etf_trades: int = 0,
) -> dict:
    yrs = max((eq.index[-1] - eq.index[0]).days / 365.25, 1e-6)
    cagr = 100.0 * (eq.iloc[-1] ** (1.0 / yrs) - 1.0)
    mdd = 100.0 * (eq / eq.cummax() - 1.0).min()
    rets = eq.pct_change().dropna().values
    std = float(np.std(rets))
    sharpe = float(np.mean(rets) / std * np.sqrt(252.0)) if std > 1e-12 else 0.0
    dn = float(np.sqrt(np.mean(np.minimum(rets, 0.0) ** 2)))
    sortino = float(np.mean(rets) / dn * np.sqrt(252.0)) if dn > 1e-12 else 0.0
    calmar = round(cagr / abs(mdd), 3) if mdd < -1e-6 else np.nan

    rf_s = pd.Series(rf_close, index=eq.index).ffill()
    rf_rets = rf_s.pct_change().dropna().values
    if len(rf_rets) == len(rets) and len(rets) > 0:
        ex_rets = rets - rf_rets
        ex_std = float(np.std(ex_rets))
        ex_sharpe = float(np.mean(ex_rets) / ex_std * np.sqrt(252.0)) if ex_std > 1e-12 else 0.0
    else:
        ex_sharpe = sharpe

    r = np.array(trades, dtype=float)
    pf = round(float(r[r > 0].sum() / max(-r[r < 0].sum(), 1e-9)), 2) if len(r) else 0.0
    return {
        "CAGR%": round(cagr, 2),
        "MDD%": round(mdd, 1),
        "Sharpe": round(sharpe, 2),
        "Sortino": round(sortino, 2),
        "Calmar": calmar,
        "ExSharpe": round(ex_sharpe, 2),
        "투자비중%": round(100.0 * float(np.mean(inv)), 1) if inv else 0.0,
        "방어비중%": round(100.0 * float(np.mean(def_inv)), 1) if def_inv else 0.0,
        "거래수": int(len(r)),
        "승률%": round(100.0 * float((r > 0).mean()), 1) if len(r) else 0.0,
        "거래당%": round(100.0 * float(r.mean()), 2) if len(r) else 0.0,
        "PF": pf,
        "평균보유일": round(float(np.mean(hold_days)), 1) if hold_days else 0.0,
        "ETF거래수": int(etf_trades),
    }


def _pick_dual_mom_asset(pm: dict, j: int) -> str | None:
    """Keller/Antonacci 듀얼모멘텀: 0.5*R63 + 0.5*R126 1위가 R63>rf & R126>rf & >SMA200 충족 시 반환."""
    rf63 = pm["rf_r63"][j]
    rf126 = pm["rf_r126"][j]
    best_tk, best_sc = None, -1e9
    for tk, dd in pm["def_data"].items():
        r63, r126 = dd["R63"][j], dd["R126"][j]
        if np.isnan(r63) or np.isnan(r126) or r63 <= -900:
            continue
        sc = 0.5 * r63 + 0.5 * r126
        if sc > best_sc:
            best_sc = sc
            best_tk = tk
    if best_tk is None:
        return None
    d = pm["def_data"][best_tk]
    if d["R63"][j] > rf63 and d["R126"][j] > rf126 and bool(d["OK200"][j]):
        return best_tk
    return None


def sim_v9(
    idx: pd.DatetimeIndex,
    pm: dict,
    arrays: dict,
    buy_cost: float,
    sell_cost: float,
    etf_cost: float = 0.0005,
    *,
    # Base sizing / regime
    base_risk: float = 0.018,
    max_w: float = 0.11,
    vt_cap: float = 1.25,
    vol_ratio_brake: float | None = 1.50,
    regime_mode: str = "v8",          # "v7" | "v8" | "mhs3" | "golden_soft" | "sma200_slope"
    # Group A: Exits
    failed_trend_exit: bool = False,
    breakeven_lock: bool = False,
    # Group C: Gap guards
    max_gap_up: float | None = None,
    max_gap_down: float | None = None,
    # Group D: Dual-engine sleeve
    sleeve_mode: str = "none",        # "none" | "M1_bo3_e3" | "M2_bo4_sma50" | "M3_mom3_monthly"
    # Group E: Cash park / Dual Momentum defensive overlay
    use_cash_park: bool = True,
    dm_mode: str = "none",            # "none" | "riskoff25" | "allweather_15_30"
    rand_rng: np.random.Generator | None = None,
):
    mkt_ok = pm["mkt_ok"]
    above50 = pm["above50"]
    golden = pm["golden"]
    sma200_rising = pm["sma200_rising"]
    vol_scale = pm["vol_scale"]
    vol_ratio = pm["vol_ratio"]
    cash_o = pm["cash_o"]
    cash_c = pm["cash_c"]
    def_data = pm["def_data"]

    if sleeve_mode == "M1_bo3_e3":
        pb_cap, sl_cap = 7, 3
    elif sleeve_mode == "M2_bo4_sma50":
        pb_cap, sl_cap = 6, 4
    elif sleeve_mode == "M3_mom3_monthly":
        pb_cap, sl_cap = 7, 3
    else:
        pb_cap, sl_cap = MAX_POS, 0

    cash = 1.0
    pb_pos: dict[str, dict] = {}
    sl_pos: dict[str, dict] = {}
    cash_sh = 0.0
    dm_pos_tk: str | None = None
    dm_sh = 0.0
    etf_trades = 0

    eq = [1.0]
    inv = [0.0]
    def_inv = [0.0]
    trades, weights, hold_days = [], [], []

    def _sell_eq_pos(pos_dict: dict, code: str, op: float, i: int):
        nonlocal cash
        p = pos_dict.pop(code)
        pr = p["sh"] * op * (1.0 - sell_cost)
        cash += pr
        trades.append(pr / p["basis"] - 1.0)
        weights.append(p["w"])
        hold_days.append(i - p["t0"])

    def _raise_liquidity(need: float, c_oi: float):
        """주식 매수 자금 부족 시 단기채 ETF 먼저, 필요하면 DM 방어자산 순으로 인출."""
        nonlocal cash, cash_sh, dm_sh, dm_pos_tk, etf_trades
        if need > cash and cash_sh > 0 and not np.isnan(c_oi) and c_oi > 0:
            sh = min(cash_sh, (need - cash) / (c_oi * (1.0 - etf_cost)))
            if sh > 1e-12:
                cash += sh * c_oi * (1.0 - etf_cost)
                cash_sh -= sh
                etf_trades += 1
        if need > cash and dm_mode == "allweather_15_30" and dm_pos_tk is not None and dm_sh > 0:
            d_oi = def_data[dm_pos_tk]["O"][i]
            if not np.isnan(d_oi) and d_oi > 0:
                sh = min(dm_sh, (need - cash) / (d_oi * (1.0 - etf_cost)))
                if sh > 1e-12:
                    cash += sh * d_oi * (1.0 - etf_cost)
                    dm_sh -= sh
                    if dm_sh <= 1e-12:
                        dm_sh = 0.0
                        dm_pos_tk = None
                    etf_trades += 1

    def _gap_ok(op: float, c_prev: float) -> bool:
        if c_prev <= 0:
            return False
        g = op / c_prev - 1.0
        if max_gap_up is not None and g > max_gap_up:
            return False
        if max_gap_down is not None and g < max_gap_down:
            return False
        return True

    for i in range(1, len(idx)):
        j = i - 1
        c_oi, c_pc, c_ci = cash_o[i], cash_c[j], cash_c[i]
        is_month_start = (i == 1) or (idx[i].month != idx[i - 1].month)
        mkt_changed = (i == 1) or (mkt_ok[j] != mkt_ok[j - 1])

        # 1. Pullback Exits (E3_atr + optional A1 / A2)
        for code in list(pb_pos):
            a, p = arrays[code], pb_pos[code]
            op = a["O"][i]
            if np.isnan(op) or np.isnan(a["RAW_C"][j]):
                continue
            c_prev = a["RAW_C"][j]
            h_prev = a["H"][j]
            if not np.isnan(h_prev):
                p["max_high"] = max(p["max_high"], float(h_prev))
            ma20_prev, sma200_prev = a["MA20"][j], a["SMA200"][j]
            p["above20"] = p["above20"] or (not np.isnan(ma20_prev) and c_prev > ma20_prev)
            in_profit = c_prev * p["sh"] * (1.0 - sell_cost) > p["basis"]

            if failed_trend_exit and p["above20"] and not np.isnan(ma20_prev) and c_prev < ma20_prev:
                should_sell = True
            elif in_profit:
                should_sell = bool(p["above20"] and not np.isnan(ma20_prev) and c_prev < ma20_prev)
            else:
                if p["entry_atr"] > 0:
                    stop_px = p["entry_px"] - 2.5 * p["entry_atr"]
                    if breakeven_lock and p["max_high"] >= p["entry_px"] + 2.0 * p["entry_atr"]:
                        stop_px = max(stop_px, p["entry_px"])
                    atr_stop = c_prev < stop_px
                else:
                    atr_stop = False
                sma_stop = not np.isnan(sma200_prev) and c_prev < sma200_prev
                should_sell = bool(atr_stop or sma_stop)

            if should_sell:
                _sell_eq_pos(pb_pos, code, op, i)

        # 2. Dual-engine Sleeve Daily Exits
        for code in list(sl_pos):
            a, p = arrays[code], sl_pos[code]
            op = a["O"][i]
            if np.isnan(op) or np.isnan(a["RAW_C"][j]):
                continue
            c_prev = a["RAW_C"][j]
            h_prev = a["H"][j]
            if not np.isnan(h_prev):
                p["max_high"] = max(p["max_high"], float(h_prev))
            in_profit = c_prev * p["sh"] * (1.0 - sell_cost) > p["basis"]
            atr_stop = c_prev < (p["entry_px"] - 2.5 * p["entry_atr"]) if p["entry_atr"] > 0 else False

            if sleeve_mode == "M1_bo3_e3":
                ma20_prev, sma200_prev = a["MA20"][j], a["SMA200"][j]
                p["above20"] = p["above20"] or (not np.isnan(ma20_prev) and c_prev > ma20_prev)
                if failed_trend_exit and p["above20"] and not np.isnan(ma20_prev) and c_prev < ma20_prev:
                    should_sell = True
                elif in_profit:
                    should_sell = bool(p["above20"] and not np.isnan(ma20_prev) and c_prev < ma20_prev)
                else:
                    should_sell = bool(atr_stop or (not np.isnan(sma200_prev) and c_prev < sma200_prev))
            elif sleeve_mode == "M2_bo4_sma50":
                sma50_prev, sma200_prev = a["SMA50"][j], a["SMA200"][j]
                if in_profit:
                    should_sell = bool(not np.isnan(sma50_prev) and c_prev < sma50_prev)
                else:
                    should_sell = bool(atr_stop or (not np.isnan(sma200_prev) and c_prev < sma200_prev))
            elif sleeve_mode == "M3_mom3_monthly":
                sma100_prev = a["SMA100"][j]
                below100 = not np.isnan(sma100_prev) and c_prev < sma100_prev
                should_sell = bool((not mkt_ok[j]) or below100 or atr_stop)
            else:
                should_sell = False

            if should_sell:
                _sell_eq_pos(sl_pos, code, op, i)

        # 3. Regime multiplier (strictly <= day j)
        vs = min(float(vol_scale[j]), vt_cap)
        vr_ok = True if vol_ratio_brake is None else bool(vol_ratio[j] <= vol_ratio_brake)
        if regime_mode == "v7":
            reg_mult = 1.0 if mkt_ok[j] else 0.0
        elif regime_mode == "v8":
            reg_mult = (1.0 if above50[j] else 0.5) if mkt_ok[j] else 0.0
        elif regime_mode == "mhs3":
            score = int(mkt_ok[j]) + int(above50[j]) + int(golden[j])
            reg_mult = 1.0 if score == 3 else (0.5 if score == 2 else 0.0)
        elif regime_mode == "golden_soft":
            if not mkt_ok[j]:
                reg_mult = 0.0
            else:
                reg_mult = (1.0 if above50[j] else 0.5) * (1.0 if golden[j] else 0.5)
        elif regime_mode == "sma200_slope":
            if not mkt_ok[j]:
                reg_mult = 0.0
            else:
                reg_mult = (1.0 if above50[j] else 0.5) * (1.0 if sma200_rising[j] else 0.5)
        else:
            raise ValueError(regime_mode)

        eff_risk = base_risk * vs * reg_mult

        dm_pc = def_data[dm_pos_tk]["C"][j] if dm_pos_tk is not None else 0.0
        equity_j = (
            cash
            + sum(p["sh"] * arrays[c]["C"][j] for c, p in pb_pos.items())
            + sum(p["sh"] * arrays[c]["C"][j] for c, p in sl_pos.items())
            + cash_sh * (c_pc if not np.isnan(c_pc) else c_oi)
            + dm_sh * (dm_pc if not np.isnan(dm_pc) else 0.0)
        )
        avail_liq = cash + (cash_sh * c_oi * (1.0 - etf_cost) if (use_cash_park and not np.isnan(c_oi) and c_oi > 0) else 0.0)
        if dm_mode == "allweather_15_30" and dm_pos_tk is not None and dm_sh > 0:
            d_oi = def_data[dm_pos_tk]["O"][i]
            if not np.isnan(d_oi) and d_oi > 0:
                avail_liq += dm_sh * d_oi * (1.0 - etf_cost)

        # 4. Pullback Entries (v7 signal)
        if mkt_ok[j] and vr_ok and eff_risk > 0.0:
            avail_pb = min(pb_cap - len(pb_pos), MAX_POS - len(pb_pos) - len(sl_pos))
            if avail_pb > 0:
                cands = []
                for code, a in arrays.items():
                    if code in pb_pos or code in sl_pos:
                        continue
                    op, c_prev = a["O"][i], a["RAW_C"][j]
                    if np.isnan(op) or np.isnan(c_prev) or a["VOL_SPIKE_DN"][j]:
                        continue
                    if not _gap_ok(op, c_prev):
                        continue
                    if np.isnan(a["SMA200"][j]) or np.isnan(a["SMA50"][j]):
                        continue
                    if not (c_prev > a["SMA200"][j] and a["SMA50"][j] > a["SMA200"][j]):
                        continue
                    if rand_rng is not None:
                        sig = bool(rand_rng.random() < 0.025)
                    else:
                        sr, ibs, sma5 = a["STOCH_RSI"][j], a["IBS"][j], a["SMA5"][j]
                        sig = bool(
                            (not np.isnan(sr) and sr < 15.0)
                            or (not np.isnan(ibs) and ibs < 0.20 and not np.isnan(sma5) and c_prev < sma5)
                        )
                    if sig:
                        cands.append(code)
                if rand_rng is not None:
                    rand_rng.shuffle(cands)
                else:
                    cands.sort(key=lambda c: -(arrays[c]["CLENOW90"][j] if not np.isnan(arrays[c]["CLENOW90"][j]) else -1e9))
                planned = []
                rem = avail_liq
                for c in cands[:avail_pb]:
                    amt = min(_inv_vol_amt(equity_j, arrays[c]["VOL20"][j], max_w=max_w, target_risk=eff_risk), rem)
                    if amt <= 1e-9:
                        break
                    planned.append((c, amt))
                    rem -= amt
                need = sum(a for _, a in planned)
                if need > cash and use_cash_park:
                    _raise_liquidity(need, c_oi)
                eq_b = equity_j if equity_j > 0 else 1.0
                for c, amt_req in planned:
                    amt = min(amt_req, cash)
                    if amt <= 1e-9:
                        break
                    op = arrays[c]["O"][i]
                    atr_j = arrays[c]["ATR14"][j]
                    pb_pos[c] = {
                        "sh": amt / (op * (1.0 + buy_cost)),
                        "basis": amt,
                        "w": amt / eq_b,
                        "t0": i,
                        "above20": False,
                        "entry_px": op,
                        "max_high": float(op),
                        "entry_atr": float(atr_j) if not np.isnan(atr_j) else 0.0,
                    }
                    cash -= amt

        # 5. Dual-Engine Sleeve Entries / Monthly Rebalance
        if sl_cap > 0 and mkt_ok[j] and vr_ok and eff_risk > 0.0:
            if sleeve_mode in ("M1_bo3_e3", "M2_bo4_sma50"):
                avail_sl = min(sl_cap - len(sl_pos), MAX_POS - len(pb_pos) - len(sl_pos))
                if avail_sl > 0:
                    cands_sl = []
                    for code, a in arrays.items():
                        if code in pb_pos or code in sl_pos:
                            continue
                        op, c_prev = a["O"][i], a["RAW_C"][j]
                        if np.isnan(op) or np.isnan(c_prev) or a["VOL_SPIKE_DN"][j] or not a["BREAKOUT55"][j]:
                            continue
                        if sleeve_mode == "M2_bo4_sma50" and not a["NEAR_HIGH252"][j]:
                            continue
                        if not _gap_ok(op, c_prev):
                            continue
                        if np.isnan(a["SMA200"][j]) or np.isnan(a["SMA50"][j]):
                            continue
                        if c_prev > a["SMA200"][j] and a["SMA50"][j] > a["SMA200"][j]:
                            cands_sl.append(code)
                    cands_sl.sort(key=lambda c: -(arrays[c]["CLENOW90"][j] if not np.isnan(arrays[c]["CLENOW90"][j]) else -1e9))
                    avail_liq2 = cash + (cash_sh * c_oi * (1.0 - etf_cost) if (use_cash_park and not np.isnan(c_oi) and c_oi > 0) else 0.0)
                    planned_sl = []
                    rem2 = avail_liq2
                    for c in cands_sl[:avail_sl]:
                        amt = min(_inv_vol_amt(equity_j, arrays[c]["VOL20"][j], max_w=max_w, target_risk=eff_risk), rem2)
                        if amt <= 1e-9:
                            break
                        planned_sl.append((c, amt))
                        rem2 -= amt
                    need2 = sum(a for _, a in planned_sl)
                    if need2 > cash and use_cash_park:
                        _raise_liquidity(need2, c_oi)
                    eq_b = equity_j if equity_j > 0 else 1.0
                    for c, amt_req in planned_sl:
                        amt = min(amt_req, cash)
                        if amt <= 1e-9:
                            break
                        op = arrays[c]["O"][i]
                        atr_j = arrays[c]["ATR14"][j]
                        sl_pos[c] = {
                            "sh": amt / (op * (1.0 + buy_cost)),
                            "basis": amt,
                            "w": amt / eq_b,
                            "t0": i,
                            "above20": False,
                            "entry_px": op,
                            "max_high": float(op),
                            "entry_atr": float(atr_j) if not np.isnan(atr_j) else 0.0,
                        }
                        cash -= amt

            elif sleeve_mode == "M3_mom3_monthly" and is_month_start:
                ranked = []
                for code, a in arrays.items():
                    op, c_prev = a["O"][i], a["RAW_C"][j]
                    if np.isnan(op) or np.isnan(c_prev) or np.isnan(a["CLENOW90"][j]):
                        continue
                    if (
                        not np.isnan(a["SMA50"][j]) and not np.isnan(a["SMA200"][j])
                        and c_prev > a["SMA50"][j] and a["SMA50"][j] > a["SMA200"][j]
                        and a["CLENOW90"][j] > 0
                    ):
                        ranked.append((a["CLENOW90"][j], code))
                ranked.sort(reverse=True)
                top10 = {c for _, c in ranked[:10]}
                for c in list(sl_pos):
                    if c not in top10 and not np.isnan(arrays[c]["O"][i]):
                        _sell_eq_pos(sl_pos, c, arrays[c]["O"][i], i)
                avail_sl = min(sl_cap - len(sl_pos), MAX_POS - len(pb_pos) - len(sl_pos))
                if avail_sl > 0:
                    buy_cands = [c for _, c in ranked if c not in pb_pos and c not in sl_pos][:avail_sl]
                    avail_liq2 = cash + (cash_sh * c_oi * (1.0 - etf_cost) if (use_cash_park and not np.isnan(c_oi) and c_oi > 0) else 0.0)
                    planned_sl = []
                    rem2 = avail_liq2
                    for c in buy_cands:
                        amt = min(_inv_vol_amt(equity_j, arrays[c]["VOL20"][j], max_w=max_w, target_risk=eff_risk), rem2)
                        if amt <= 1e-9:
                            break
                        planned_sl.append((c, amt))
                        rem2 -= amt
                    need2 = sum(a for _, a in planned_sl)
                    if need2 > cash and use_cash_park:
                        _raise_liquidity(need2, c_oi)
                    eq_b = equity_j if equity_j > 0 else 1.0
                    for c, amt_req in planned_sl:
                        amt = min(amt_req, cash)
                        if amt <= 1e-9:
                            break
                        op = arrays[c]["O"][i]
                        atr_j = arrays[c]["ATR14"][j]
                        sl_pos[c] = {
                            "sh": amt / (op * (1.0 + buy_cost)),
                            "basis": amt,
                            "w": amt / eq_b,
                            "t0": i,
                            "above20": False,
                            "entry_px": op,
                            "max_high": float(op),
                            "entry_atr": float(atr_j) if not np.isnan(atr_j) else 0.0,
                        }
                        cash -= amt

        # 6. Defensive Overlay: Dual Momentum (month-start / regime flip) + CashPark (5% deadband)
        if use_cash_park or dm_mode != "none":
            stock_est = (
                sum(p["sh"] * (arrays[c]["O"][i] if p["t0"] == i else arrays[c]["C"][j]) for c, p in pb_pos.items())
                + sum(p["sh"] * (arrays[c]["O"][i] if p["t0"] == i else arrays[c]["C"][j]) for c, p in sl_pos.items())
            )
            c_val = cash_sh * c_oi if not np.isnan(c_oi) else 0.0
            dm_val = dm_sh * def_data[dm_pos_tk]["O"][i] if (dm_pos_tk is not None and not np.isnan(def_data[dm_pos_tk]["O"][i])) else 0.0
            eq_est = cash + stock_est + c_val + dm_val

            if dm_mode != "none" and (is_month_start or mkt_changed):
                if dm_mode == "riskoff25":
                    target_w = 0.25 if (not mkt_ok[j]) else 0.0
                else:
                    target_w = 0.30 if (not mkt_ok[j]) else 0.15
                pick = _pick_dual_mom_asset(pm, j) if target_w > 0.0 else None

                # Sell old DM asset if switching or target becomes 0
                if dm_pos_tk is not None and dm_sh > 0 and (pick != dm_pos_tk or target_w == 0.0):
                    d_oi = def_data[dm_pos_tk]["O"][i]
                    if not np.isnan(d_oi) and d_oi > 0:
                        cash += dm_sh * d_oi * (1.0 - etf_cost)
                        dm_sh = 0.0
                        dm_pos_tk = None
                        dm_val = 0.0
                        etf_trades += 1

                if pick is not None and target_w > 0.0:
                    d_oi = def_data[pick]["O"][i]
                    if not np.isnan(d_oi) and d_oi > 0:
                        cur_dm = dm_sh * d_oi if dm_pos_tk == pick else 0.0
                        tgt_amt = target_w * eq_est
                        if abs(tgt_amt - cur_dm) > 0.05 * eq_est:
                            if cur_dm > tgt_amt:
                                sh_s = min(dm_sh, (cur_dm - tgt_amt) / (d_oi * (1.0 - etf_cost)))
                                if sh_s > 1e-12:
                                    cash += sh_s * d_oi * (1.0 - etf_cost)
                                    dm_sh -= sh_s
                                    etf_trades += 1
                            else:
                                need_b = tgt_amt - cur_dm
                                avail_b = max(0.0, cash - 0.02 * eq_est)
                                if need_b > avail_b and cash_sh > 0 and not np.isnan(c_oi) and c_oi > 0:
                                    sh_s = min(cash_sh, (need_b - avail_b) / (c_oi * (1.0 - etf_cost)))
                                    if sh_s > 1e-12:
                                        cash += sh_s * c_oi * (1.0 - etf_cost)
                                        cash_sh -= sh_s
                                        etf_trades += 1
                                buy_amt = min(need_b, max(0.0, cash - 0.02 * eq_est))
                                if buy_amt > 1e-9:
                                    dm_sh += buy_amt / (d_oi * (1.0 + etf_cost))
                                    dm_pos_tk = pick
                                    cash -= buy_amt
                                    etf_trades += 1

            # CashPark excess cash above 2% buffer with 5% deadband
            if use_cash_park and not np.isnan(c_oi) and c_oi > 0:
                excess = cash - 0.02 * eq_est
                if excess > 0.05 * eq_est:
                    buy_amt = min(excess, cash)
                    if buy_amt > 1e-9:
                        cash_sh += buy_amt / (c_oi * (1.0 + etf_cost))
                        cash -= buy_amt
                        etf_trades += 1

        hold_eq = (
            sum(p["sh"] * arrays[c]["C"][i] for c, p in pb_pos.items())
            + sum(p["sh"] * arrays[c]["C"][i] for c, p in sl_pos.items())
        )
        hold_def = (cash_sh * c_ci if not np.isnan(c_ci) else 0.0) + (
            dm_sh * def_data[dm_pos_tk]["C"][i] if (dm_pos_tk is not None and not np.isnan(def_data[dm_pos_tk]["C"][i])) else 0.0
        )
        tot = cash + hold_eq + hold_def
        eq.append(tot)
        inv.append(hold_eq / tot if tot > 0 else 0.0)
        def_inv.append(hold_def / tot if tot > 0 else 0.0)

    eq_s = pd.Series(eq, index=idx)
    return eq_s, calc_metrics_v9(eq_s, inv, def_inv, cash_c, trades, hold_days, etf_trades=etf_trades), trades, weights


def _build_specs_v9() -> list[tuple[str, dict]]:
    v8_pure = dict(regime_mode="v8", use_cash_park=False)
    v8_cp = dict(regime_mode="v8", use_cash_park=True)
    return [
        # Baselines
        ("B1_v7_현행", dict(regime_mode="v7", vol_ratio_brake=None, use_cash_park=False)),
        ("B2_v8_순수주식", dict(v8_pure)),
        ("B3_v8_최종본", dict(v8_cp)),
        # Group A: Exits
        ("A1_FailedTrendExit", {**v8_cp, "failed_trend_exit": True}),
        ("A2_BreakevenLock", {**v8_cp, "breakeven_lock": True}),
        # Group B: 3-State Market Health
        ("R1_MHS_3State", {**v8_cp, "regime_mode": "mhs3"}),
        ("R2_GoldenCrossSoft", {**v8_cp, "regime_mode": "golden_soft"}),
        ("R3_SMA200Slope", {**v8_cp, "regime_mode": "sma200_slope"}),
        # Group C: Gap Guards
        ("E1_NoGapUp2", {**v8_cp, "max_gap_up": 0.02}),
        ("E2_GapBand_m4_p2", {**v8_cp, "max_gap_up": 0.02, "max_gap_down": -0.04}),
        ("E3_NoGapDown3", {**v8_cp, "max_gap_down": -0.03}),
        # Group D: Dual-Engine Sleeves
        ("M1_PB7_Breakout3_E3", {**v8_cp, "sleeve_mode": "M1_bo3_e3"}),
        ("M2_PB6_Breakout4_SMA50", {**v8_cp, "sleeve_mode": "M2_bo4_sma50"}),
        ("M3_PB7_MonthlyMom3", {**v8_cp, "sleeve_mode": "M3_mom3_monthly"}),
        # Group E: Dual Momentum Defensive Overlay
        ("D1_DualMom_RiskOff25", {**v8_cp, "dm_mode": "riskoff25"}),
        ("D2_DualMom_AllWeather_15_30", {**v8_cp, "dm_mode": "allweather_15_30"}),
        # Group F: Risk Budget
        ("S1_Risk022_Cap12", {**v8_cp, "base_risk": 0.022, "max_w": 0.12}),
        ("S2_MHS_Risk022", {**v8_cp, "regime_mode": "mhs3", "base_risk": 0.022, "max_w": 0.12}),
        # Combinations (Pure + CashPark pairs)
        ("K1_Pure", dict(regime_mode="mhs3", failed_trend_exit=True, use_cash_park=False)),
        ("K1_MHS_FailedExit", dict(regime_mode="mhs3", failed_trend_exit=True, use_cash_park=True)),
        ("K2_Pure", dict(regime_mode="mhs3", failed_trend_exit=True, max_gap_up=0.02, use_cash_park=False)),
        ("K2_MHS_FailedExit_Gap", dict(regime_mode="mhs3", failed_trend_exit=True, max_gap_up=0.02, use_cash_park=True)),
        ("K3_Pure", dict(regime_mode="mhs3", failed_trend_exit=True, sleeve_mode="M2_bo4_sma50", use_cash_park=False)),
        ("K3_MHS_DualEngine_M2", dict(regime_mode="mhs3", failed_trend_exit=True, sleeve_mode="M2_bo4_sma50", use_cash_park=True)),
        ("K4_Pure", dict(regime_mode="mhs3", failed_trend_exit=True, sleeve_mode="M3_mom3_monthly", use_cash_park=False)),
        ("K4_MHS_DualEngine_M3", dict(regime_mode="mhs3", failed_trend_exit=True, sleeve_mode="M3_mom3_monthly", use_cash_park=True)),
        ("K5_MHS_FailedExit_DualMomD1", dict(regime_mode="mhs3", failed_trend_exit=True, dm_mode="riskoff25", use_cash_park=True)),
        ("K6_Full_M3_DualMomD1", dict(regime_mode="mhs3", failed_trend_exit=True, sleeve_mode="M3_mom3_monthly", dm_mode="riskoff25", use_cash_park=True)),
    ]


def _annual_returns(eq_s: pd.Series) -> dict[str, float]:
    out = {}
    prev_end = None
    for yr, grp in eq_s.groupby(eq_s.index.year):
        base = prev_end if prev_end is not None else grp.iloc[0]
        out[str(yr)] = round(100.0 * (grp.iloc[-1] / base - 1.0), 2)
        prev_end = grp.iloc[-1]
    return out


def run_market_v9(name: str, frames: dict, idx_close: pd.Series, cash_etf: pd.DataFrame, def_etfs: dict, buy_cost: float, sell_cost: float, etf_cost: float = 0.0005):
    mkt = compute_market_v9(frames, idx_close, cash_etf, def_etfs)
    specs = _build_specs_v9()
    spec_dict = dict(specs)

    rows = []
    full_curves, full_bundles = {}, {}
    for pname, start, end in PERIODS:
        idx, pm, arrays = slice_v9(frames, mkt, start, end)
        bench = idx_close.reindex(idx).ffill().bfill()
        b_eq = bench / bench.iloc[0]
        rows.append({"시장": name, "구간": pname, "전략": "Bench_Index_BH", **calc_metrics_v9(b_eq, [1.0], [0.0], pm["cash_c"], [], [])})
        if pname == "전체(2016~2026)":
            full_curves["Bench_Index_BH"] = b_eq

        for lbl, kw in specs:
            eq_s, m, tr, wt = sim_v9(idx, pm, arrays, buy_cost, sell_cost, etf_cost, **kw)
            rows.append({"시장": name, "구간": pname, "전략": lbl, **m})
            if pname == "전체(2016~2026)":
                full_curves[lbl] = eq_s
                full_bundles[lbl] = (eq_s, m, tr, wt)

        # Sanity_Random20 on B2 structure
        rm = []
        for seed in range(20):
            _, mr, _, _ = sim_v9(
                idx, pm, arrays, buy_cost, sell_cost, etf_cost,
                regime_mode="v8", use_cash_park=False, rand_rng=np.random.default_rng(seed),
            )
            rm.append(mr)
        rows.append({"시장": name, "구간": pname, "전략": "Sanity_Random20", **{k: round(float(np.mean([x[k] for x in rm if pd.notna(x[k])])), 2) for k in rm[0]}})

    df = pd.DataFrame(rows)

    # Top 4 single ablations by Full Sharpe
    single_lbls = [lbl for lbl, _ in specs if lbl[0] in ("A", "R", "E", "M", "D", "S")]
    top4_single = sorted(single_lbls, key=lambda k: (full_bundles[k][1]["Sharpe"], full_bundles[k][1]["ExSharpe"]), reverse=True)[:4]

    eval_keys = [
        "B1_v7_현행", "B2_v8_순수주식", "B3_v8_최종본",
        *top4_single,
        "K1_MHS_FailedExit", "K2_MHS_FailedExit_Gap", "K3_MHS_DualEngine_M2",
        "K4_MHS_DualEngine_M3", "K5_MHS_FailedExit_DualMomD1", "K6_Full_M3_DualMomD1",
    ]
    eval_keys = list(dict.fromkeys(eval_keys))

    # Rolling 3-year Walk-Forward (9 windows)
    wf_rows = []
    for lbl in eval_keys:
        kw = spec_dict[lbl]
        shs, cags, mdds = [], [], []
        for wname, ws, we in WF_WINDOWS:
            idx_w, pm_w, arr_w = slice_v9(frames, mkt, ws, we)
            if len(idx_w) < 100:
                continue
            _, mw, _, _ = sim_v9(idx_w, pm_w, arr_w, buy_cost, sell_cost, etf_cost, **kw)
            shs.append(mw["Sharpe"])
            cags.append(mw["CAGR%"])
            mdds.append(mw["MDD%"])
        wf_rows.append({
            "시장": name,
            "전략": lbl,
            "Med_Sh": round(float(np.median(shs)), 2),
            "Mean_Sh": round(float(np.mean(shs)), 2),
            "Min_Sh": round(float(np.min(shs)), 2),
            "Pos_Win": f"{sum(1 for x in cags if x > 0)}/{len(cags)}",
            "Mean_CAGR%": round(float(np.mean(cags)), 2),
            "Worst_MDD%": round(float(np.min(mdds)), 1),
        })

    # Annual returns (+ US untouched 2026-11-21 ~ 2026-12-21 1M OOS)
    ann_rows = []
    dec_oos = {}
    for k in ["Bench_Index_BH", *eval_keys]:
        eq_s = full_curves[k]
        ar = _annual_returns(eq_s)
        ann_rows.append({"시장": name, "전략": k, **ar})
        if name.startswith("US"):
            base_nov = eq_s[eq_s.index <= "2026-11-20"]
            if len(base_nov):
                dec_oos[k] = round(100.0 * (eq_s.iloc[-1] / base_nov.iloc[-1] - 1.0), 2)

    # 2x cost stress + MC95 (trade shuffle) + 5d Block Bootstrap MC95
    idx_full, pm_full, arr_full = slice_v9(frames, mkt, "2016-01-01", None)
    idx_oos, pm_oos, arr_oos = slice_v9(frames, mkt, "2022-01-01", None)
    stress_rows = []
    for lbl in eval_keys:
        kw = spec_dict[lbl]
        eq_1x, m_1x, tr_1x, wt_1x = full_bundles[lbl]
        mc95 = monte_carlo_mdd(tr_1x, wt_1x, n_trials=1000, seed=42)
        bb95 = block_bootstrap_mdd(eq_1x, block_len=5, n_trials=1000, seed=42)
        _, m_2f, _, _ = sim_v9(idx_full, pm_full, arr_full, buy_cost * 2.0, sell_cost * 2.0, etf_cost * 2.0, **kw)
        _, m_2o, _, _ = sim_v9(idx_oos, pm_oos, arr_oos, buy_cost * 2.0, sell_cost * 2.0, etf_cost * 2.0, **kw)
        ar = _annual_returns(eq_1x)
        stress_rows.append({
            "시장": name,
            "전략": lbl,
            "WinYrs": f"{sum(1 for v in ar.values() if v > 0)}/{len(ar)}",
            "1x_CAGR%": m_1x["CAGR%"],
            "1x_MDD%": m_1x["MDD%"],
            "1x_Sh": m_1x["Sharpe"],
            "1x_ExSh": m_1x["ExSharpe"],
            "MC95%": -mc95,
            "BB5d95%": -bb95,
            "2xFull_CAGR%": m_2f["CAGR%"],
            "2xFull_MDD%": m_2f["MDD%"],
            "2xFull_Sh": m_2f["Sharpe"],
            "2xOOS_CAGR%": m_2o["CAGR%"],
            "2xOOS_MDD%": m_2o["MDD%"],
            "2xOOS_Sh": m_2o["Sharpe"],
        })

    return df, pd.DataFrame(wf_rows), pd.DataFrame(ann_rows), pd.DataFrame(stress_rows), top4_single, dec_oos


def main():
    t0 = time.perf_counter()
    RES.mkdir(exist_ok=True)

    print("Loading KR Top 200 + Defensive Basket (153130, 148070, 132030, 138230)...")
    kr_f, kr_i, kr_c, kr_d = load_kr_v9()
    print(f"Loaded KR stocks: {len(kr_f)}")
    df_kr, wf_kr, ann_kr, st_kr, top4_kr, _ = run_market_v9(
        "KR_Top200", kr_f, kr_i, kr_c, kr_d, buy_cost=0.00065, sell_cost=0.00265, etf_cost=0.0005
    )
    df_kr.to_csv(RES / "v9_research_kr.csv", index=False, encoding="utf-8-sig")
    ann_kr.to_csv(RES / "v9_annual_kr.csv", index=False, encoding="utf-8-sig")

    print("\nLoading US BlueChip 65 + Defensive Basket (BIL, IEF, GLD, UUP)...")
    us_f, us_i, us_c, us_d = load_us_v9()
    print(f"Loaded US stocks: {len(us_f)}")
    df_us, wf_us, ann_us, st_us, top4_us, dec_oos = run_market_v9(
        "US_BlueChip65", us_f, us_i, us_c, us_d, buy_cost=0.0005, sell_cost=0.0005, etf_cost=0.0005
    )
    df_us.to_csv(RES / "v9_research_us.csv", index=False, encoding="utf-8-sig")
    ann_us.to_csv(RES / "v9_annual_us.csv", index=False, encoding="utf-8-sig")

    df_wf = pd.concat([wf_kr, wf_us], ignore_index=True)
    df_wf.to_csv(RES / "v9_walkforward.csv", index=False, encoding="utf-8-sig")
    df_st = pd.concat([st_kr, st_us], ignore_index=True)
    df_st.to_csv(RES / "v9_stress_mc.csv", index=False, encoding="utf-8-sig")

    print(f"\nElapsed: {time.perf_counter() - t0:.1f}s | KR top4={top4_kr} | US top4={top4_us}")
    for title, df, ann in (("KR_Top200", df_kr, ann_kr), ("US_BlueChip65", df_us, ann_us)):
        print(f"\n==================== {title} ====================")
        for p in ("전체(2016~2026)", "IS(2016~2021)", "OOS(2022~2026)"):
            print(f"\n--- {p} ---")
            print(df[df["구간"] == p].drop(columns=["시장", "구간"]).to_string(index=False))
        print(f"\n--- {title} Annual Returns (%) ---")
        print(ann.drop(columns=["시장"]).to_string(index=False))

    print("\n==================== Rolling 3-Year Walk-Forward (9 Windows) ====================")
    print(df_wf.to_string(index=False))
    print("\n==================== 2x Cost Stress + Trade-Shuffle MC95 + 5d Block Bootstrap 95 ====================")
    print(df_st.to_string(index=False))
    print("\n==================== US Untouched Live OOS (2026-11-21 ~ 2026-12-21) ====================")
    for k, v in dec_oos.items():
        print(f"  {k:32s}: {v:+.2f}%")


if __name__ == "__main__":
    main()
