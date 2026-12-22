r"""v9 Profit-Maximization 연구 — MDD -15% 이내에서 실제 복리 수익을 극대화하는 구조적 5개 축 검증

실행: python -W ignore backtest_research_v9_profit.py
산출: results/v9p_kr.csv, results/v9p_us.csv, results/v9p_walkforward.csv, results/v9p_stress_mc.csv
"""
from __future__ import annotations

import time
from pathlib import Path
import numpy as np
import pandas as pd

from backtest_research_v7 import _inv_vol_amt, monte_carlo_mdd
from backtest_research_v9 import (
    DATA_KR,
    DATA_US,
    HERE,
    PERIODS,
    RES,
    WF_WINDOWS,
    _annual_returns,
    _pick_dual_mom_asset,
    _read_ohlcv,
    block_bootstrap_mdd,
    calc_metrics_v9,
    compute_market_v9,
    load_kr_v9,
    load_us_v9,
    slice_v9,
)
from backtest_research_v9b import compute_slope_series


def add_ma_arrays(frames: dict[str, pd.DataFrame]) -> None:
    """각 종목 DataFrame에 MA25, MA30, MA40, MA50 컬럼을 순수 과거 이동평균으로 추가."""
    for df in frames.values():
        if "MA25" not in df.columns:
            c = df["Close"]
            df["MA25"] = c.rolling(25).mean()
            df["MA30"] = c.rolling(30).mean()
            df["MA40"] = c.rolling(40).mean()
            df["MA50"] = df["SMA50"] if "SMA50" in df.columns else c.rolling(50).mean()


def slice_v9p(frames: dict, mkt: dict, idx_df: pd.DataFrame, start: str, end: str | None):
    idx, pm, arrays = slice_v9(frames, mkt, start, end)
    # Add MA25/30/40/50 arrays cleanly
    for code, a in arrays.items():
        df = frames[code]
        for ma in ("MA25", "MA30", "MA40", "MA50"):
            a[ma] = df[ma].reindex(idx).values.astype(float)
    # Add index ETF Open/Close for Bull-Only Core-Satellite overlay
    ic = idx_df["Close"].reindex(idx, method="ffill")
    io = idx_df["Open"].reindex(idx).fillna(ic)
    pm["idx_o"] = io.values.astype(float)
    pm["idx_c"] = ic.values.astype(float)
    return idx, pm, arrays


def sim_v9p(
    idx: pd.DatetimeIndex,
    pm: dict,
    slope_arr: np.ndarray | None,
    all_idx_pos: np.ndarray,
    arrays: dict,
    buy_cost: float,
    sell_cost: float,
    etf_cost: float = 0.0005,
    *,
    # Base v9 (SL_w20_m25)
    base_risk: float = 0.018,
    max_w: float = 0.11,
    max_pos: int = 10,
    vt_cap: float = 1.25,
    vol_ratio_brake: float | None = 1.50,
    slope_mult: float = 0.25,
    use_yellow: bool = True,
    use_cash_park: bool = True,
    # P1: Bull-Only Core-Satellite Index ETF overlay (only in full green-light ON regime!)
    cs_mode: str = "none",  # "none" | "idle" | "target"
    cs_param: float = 0.0,
    # P3: Winner trailing exit
    win_ma: str = "MA20",   # "MA20" | "MA25" | "MA30" | "MA40" | "SPLIT20_50"
    # P4: Bull-only signal expansion / Clenow momentum core
    sig_sr_on: float = 15.0,
    sig_ibs_on: float = 0.20,
    clenow_fill_max: int = 0,
    clenow_min_score: float = 0.20,
    # Optional DualMom risk-off sleeve
    dm_riskoff_w: float = 0.0,
):
    mkt_ok = pm["mkt_ok"]
    above50 = pm["above50"]
    vol_scale = pm["vol_scale"]
    vol_ratio = pm["vol_ratio"]
    cash_o = pm["cash_o"]
    cash_c = pm["cash_c"]
    idx_o = pm["idx_o"]
    idx_c = pm["idx_c"]
    def_data = pm["def_data"]

    cash = 1.0
    pb_pos: dict[str, dict] = {}
    cash_sh = 0.0
    core_sh = 0.0
    dm_pos_tk: str | None = None
    dm_sh = 0.0
    etf_trades = 0
    core_days = 0

    eq = [1.0]
    inv = [0.0]
    core_inv = [0.0]
    def_inv = [0.0]
    trades, weights, hold_days = [], [], []

    for i in range(1, len(idx)):
        j = i - 1
        c_oi, c_pc, c_ci = cash_o[i], cash_c[j], cash_c[i]
        ix_oi, ix_pc, ix_ci = idx_o[i], idx_c[j], idx_c[i]
        is_month_start = (i == 1) or (idx[i].month != idx[i - 1].month)
        mkt_changed = (i == 1) or (mkt_ok[j] != mkt_ok[j - 1])

        # 1. Stock Exits (strictly day j close -> day i open)
        for code in list(pb_pos):
            a, p = arrays[code], pb_pos[code]
            op = a["O"][i]
            c_prev = a["RAW_C"][j]
            if np.isnan(op) or np.isnan(c_prev):
                continue

            if win_ma == "SPLIT20_50":
                ma20_p, ma50_p, sma200_p = a["MA20"][j], a["MA50"][j], a["SMA200"][j]
                p["above20"] = p["above20"] or (not np.isnan(ma20_p) and c_prev > ma20_p)
                in_profit = c_prev * p["sh"] * (1.0 - sell_cost) > p["basis"]
                if in_profit:
                    if not p.get("split_done", False):
                        if p["above20"] and not np.isnan(ma20_p) and c_prev < ma20_p:
                            # Sell 50% at MA20 break, trail remaining 50% on MA50
                            half_sh = p["sh"] * 0.5
                            half_basis = p["basis"] * 0.5
                            pr = half_sh * op * (1.0 - sell_cost)
                            cash += pr
                            trades.append(pr / half_basis - 1.0)
                            weights.append(p["w"] * 0.5)
                            hold_days.append(i - p["t0"])
                            p["sh"] -= half_sh
                            p["basis"] -= half_basis
                            p["w"] *= 0.5
                            p["split_done"] = True
                            continue
                    else:
                        if (not np.isnan(ma50_p) and c_prev < ma50_p) or (not np.isnan(sma200_p) and c_prev < sma200_p):
                            pr = p["sh"] * op * (1.0 - sell_cost)
                            cash += pr
                            trades.append(pr / p["basis"] - 1.0)
                            weights.append(p["w"])
                            hold_days.append(i - p["t0"])
                            del pb_pos[code]
                            continue
                else:
                    atr_stop = c_prev < (p["entry_px"] - 2.5 * p["entry_atr"]) if p["entry_atr"] > 0 else False
                    sma_stop = not np.isnan(sma200_p) and c_prev < sma200_p
                    if atr_stop or sma_stop:
                        pr = p["sh"] * op * (1.0 - sell_cost)
                        cash += pr
                        trades.append(pr / p["basis"] - 1.0)
                        weights.append(p["w"])
                        hold_days.append(i - p["t0"])
                        del pb_pos[code]
                        continue
            else:
                ma_prev, sma200_prev = a[win_ma][j], a["SMA200"][j]
                p["above_ma"] = p.get("above_ma", False) or (not np.isnan(ma_prev) and c_prev > ma_prev)
                in_profit = c_prev * p["sh"] * (1.0 - sell_cost) > p["basis"]
                if in_profit:
                    should_sell = bool(p["above_ma"] and not np.isnan(ma_prev) and c_prev < ma_prev)
                else:
                    atr_stop = c_prev < (p["entry_px"] - 2.5 * p["entry_atr"]) if p["entry_atr"] > 0 else False
                    sma_stop = not np.isnan(sma200_prev) and c_prev < sma200_prev
                    should_sell = bool(atr_stop or sma_stop)
                if should_sell:
                    pr = p["sh"] * op * (1.0 - sell_cost)
                    cash += pr
                    trades.append(pr / p["basis"] - 1.0)
                    weights.append(p["w"])
                    hold_days.append(i - p["t0"])
                    del pb_pos[code]

        # 2. Regime (strictly day j)
        vs = min(float(vol_scale[j]), vt_cap)
        vr_ok = True if vol_ratio_brake is None else bool(vol_ratio[j] <= vol_ratio_brake)
        is_rising = True if (slope_arr is None or slope_mult >= 1.0) else bool(slope_arr[all_idx_pos[j]])
        full_on = bool(mkt_ok[j] and above50[j] and vr_ok and is_rising)

        if not mkt_ok[j]:
            reg_mult = 0.0
        elif not vr_ok:
            reg_mult = 0.0
        else:
            reg_mult = 1.0 if (above50[j] or not use_yellow) else 0.5
            if not is_rising:
                reg_mult *= slope_mult

        eff_risk = base_risk * vs * reg_mult

        # If NOT full green-light ON, liquidate Core-Satellite Index ETF immediately at open
        if cs_mode != "none" and (not full_on) and core_sh > 0 and not np.isnan(ix_oi) and ix_oi > 0:
            cash += core_sh * ix_oi * (1.0 - etf_cost)
            core_sh = 0.0
            etf_trades += 1

        dm_pc = def_data[dm_pos_tk]["C"][j] if dm_pos_tk is not None else 0.0
        equity_j = (
            cash
            + sum(p["sh"] * arrays[c]["C"][j] for c, p in pb_pos.items())
            + cash_sh * (c_pc if not np.isnan(c_pc) else c_oi)
            + core_sh * (ix_pc if not np.isnan(ix_pc) else ix_oi)
            + dm_sh * (dm_pc if not np.isnan(dm_pc) else 0.0)
        )

        # Available liquidity for stock entries (cash + cash_park + core_etf)
        avail_liq = cash
        if use_cash_park and cash_sh > 0 and not np.isnan(c_oi) and c_oi > 0:
            avail_liq += cash_sh * c_oi * (1.0 - etf_cost)
        if cs_mode != "none" and core_sh > 0 and not np.isnan(ix_oi) and ix_oi > 0:
            avail_liq += core_sh * ix_oi * (1.0 - etf_cost)

        # 3. Stock Entries
        if mkt_ok[j] and vr_ok and eff_risk > 0.0 and len(pb_pos) < max_pos:
            sr_thr = sig_sr_on if full_on else 15.0
            ibs_thr = sig_ibs_on if full_on else 0.20
            cands = []
            for code, a in arrays.items():
                if code in pb_pos:
                    continue
                op, c_prev = a["O"][i], a["RAW_C"][j]
                if np.isnan(op) or np.isnan(c_prev) or a["VOL_SPIKE_DN"][j]:
                    continue
                if np.isnan(a["SMA200"][j]) or np.isnan(a["SMA50"][j]):
                    continue
                if not (c_prev > a["SMA200"][j] and a["SMA50"][j] > a["SMA200"][j]):
                    continue
                sr, ibs, sma5 = a["STOCH_RSI"][j], a["IBS"][j], a["SMA5"][j]
                if (not np.isnan(sr) and sr < sr_thr) or (not np.isnan(ibs) and ibs < ibs_thr and not np.isnan(sma5) and c_prev < sma5):
                    cands.append(code)
            cands.sort(key=lambda c: -(arrays[c]["CLENOW90"][j] if not np.isnan(arrays[c]["CLENOW90"][j]) else -1e9))

            # Optional Bull-Only Clenow Momentum leader fill
            chosen = list(cands[: max_pos - len(pb_pos)])
            if clenow_fill_max > 0 and full_on:
                cur_clenow = sum(1 for p in pb_pos.values() if p.get("src") == "clenow")
                fill_slots = min(clenow_fill_max - cur_clenow, max_pos - len(pb_pos) - len(chosen))
                if fill_slots > 0:
                    chosen_set = set(chosen)
                    mom_cands = []
                    for code, a in arrays.items():
                        if code in pb_pos or code in chosen_set:
                            continue
                        op, c_prev = a["O"][i], a["RAW_C"][j]
                        if np.isnan(op) or np.isnan(c_prev) or a["VOL_SPIKE_DN"][j]:
                            continue
                        if np.isnan(a["SMA200"][j]) or np.isnan(a["SMA50"][j]) or np.isnan(a["MA20"][j]):
                            continue
                        cl = a["CLENOW90"][j]
                        if not np.isnan(cl) and cl >= clenow_min_score and c_prev > a["SMA50"][j] > a["SMA200"][j] and c_prev > a["MA20"][j]:
                            mom_cands.append((cl, code))
                    mom_cands.sort(reverse=True)
                    for _, code in mom_cands[:fill_slots]:
                        chosen.append(code)
                    mom_set = {code for _, code in mom_cands[:fill_slots]}
                else:
                    mom_set = set()
            else:
                mom_set = set()

            planned = []
            rem = avail_liq
            for c in chosen:
                amt = min(_inv_vol_amt(equity_j, arrays[c]["VOL20"][j], max_w=max_w, target_risk=eff_risk), rem)
                if amt <= 1e-9:
                    break
                planned.append((c, amt))
                rem -= amt

            need = sum(a for _, a in planned)
            # Sell cash_park first, then core_etf only if needed
            if need > cash and use_cash_park and cash_sh > 0 and not np.isnan(c_oi) and c_oi > 0:
                sh = min(cash_sh, (need - cash) / (c_oi * (1.0 - etf_cost)))
                if sh > 1e-12:
                    cash += sh * c_oi * (1.0 - etf_cost)
                    cash_sh -= sh
                    etf_trades += 1
            if need > cash and cs_mode != "none" and core_sh > 0 and not np.isnan(ix_oi) and ix_oi > 0:
                sh = min(core_sh, (need - cash) / (ix_oi * (1.0 - etf_cost)))
                if sh > 1e-12:
                    cash += sh * ix_oi * (1.0 - etf_cost)
                    core_sh -= sh
                    etf_trades += 1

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
                    "above_ma": False,
                    "split_done": False,
                    "entry_px": op,
                    "entry_atr": float(atr_j) if not np.isnan(atr_j) else 0.0,
                    "src": "clenow" if c in mom_set else "pb",
                }
                cash -= amt

        # 4. Defensive DualMom (optional risk-off only)
        stock_est = sum(p["sh"] * (arrays[c]["O"][i] if p["t0"] == i else arrays[c]["C"][j]) for c, p in pb_pos.items())
        c_val = cash_sh * c_oi if not np.isnan(c_oi) else 0.0
        ix_val = core_sh * ix_oi if not np.isnan(ix_oi) else 0.0
        dm_val = dm_sh * def_data[dm_pos_tk]["O"][i] if (dm_pos_tk is not None and not np.isnan(def_data[dm_pos_tk]["O"][i])) else 0.0
        eq_est = cash + stock_est + c_val + ix_val + dm_val

        if dm_riskoff_w > 0.0 and (is_month_start or mkt_changed):
            tgt_w = dm_riskoff_w if (not mkt_ok[j]) else 0.0
            pick = _pick_dual_mom_asset(pm, j) if tgt_w > 0.0 else None
            if dm_pos_tk is not None and dm_sh > 0 and (pick != dm_pos_tk or tgt_w == 0.0):
                d_oi = def_data[dm_pos_tk]["O"][i]
                if not np.isnan(d_oi) and d_oi > 0:
                    cash += dm_sh * d_oi * (1.0 - etf_cost)
                    dm_sh = 0.0
                    dm_pos_tk = None
                    etf_trades += 1
            if pick is not None and tgt_w > 0.0:
                d_oi = def_data[pick]["O"][i]
                if not np.isnan(d_oi) and d_oi > 0:
                    cur_dm = dm_sh * d_oi if dm_pos_tk == pick else 0.0
                    tgt_amt = tgt_w * eq_est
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

        # 5. Bull-Only Core-Satellite Index ETF Rebalance (strictly during full_on!)
        if cs_mode != "none" and full_on and not np.isnan(ix_oi) and ix_oi > 0:
            core_days += 1
            cur_ix = core_sh * ix_oi
            idle_pool = max(0.0, eq_est - stock_est - dm_val - 0.02 * eq_est)
            if cs_mode == "idle":
                tgt_ix = cs_param * idle_pool
            else:  # "target"
                eff_tgt_eq = min(cs_param * vs, cs_param + 0.10)
                tgt_ix = max(0.0, min(idle_pool, eff_tgt_eq * eq_est - stock_est))
            if abs(tgt_ix - cur_ix) > 0.05 * eq_est:
                if cur_ix > tgt_ix:
                    sh_s = min(core_sh, (cur_ix - tgt_ix) / (ix_oi * (1.0 - etf_cost)))
                    if sh_s > 1e-12:
                        cash += sh_s * ix_oi * (1.0 - etf_cost)
                        core_sh -= sh_s
                        etf_trades += 1
                else:
                    need_ix = tgt_ix - cur_ix
                    avail_ix = max(0.0, cash - 0.02 * eq_est)
                    if need_ix > avail_ix and use_cash_park and cash_sh > 0 and not np.isnan(c_oi) and c_oi > 0:
                        sh_s = min(cash_sh, (need_ix - avail_ix) / (c_oi * (1.0 - etf_cost)))
                        if sh_s > 1e-12:
                            cash += sh_s * c_oi * (1.0 - etf_cost)
                            cash_sh -= sh_s
                            etf_trades += 1
                    buy_ix = min(need_ix, max(0.0, cash - 0.02 * eq_est))
                    if buy_ix > 1e-9:
                        core_sh += buy_ix / (ix_oi * (1.0 + etf_cost))
                        cash -= buy_ix
                        etf_trades += 1

        # 6. CashPark excess idle cash (2% buffer, 5% deadband)
        if use_cash_park and not np.isnan(c_oi) and c_oi > 0:
            excess = cash - 0.02 * eq_est
            if excess > 0.05 * eq_est:
                buy_amt = min(excess, cash)
                if buy_amt > 1e-9:
                    cash_sh += buy_amt / (c_oi * (1.0 + etf_cost))
                    cash -= buy_amt
                    etf_trades += 1

        hold_eq = sum(p["sh"] * arrays[c]["C"][i] for c, p in pb_pos.items())
        hold_core = core_sh * ix_ci if not np.isnan(ix_ci) else 0.0
        hold_def = (cash_sh * c_ci if not np.isnan(c_ci) else 0.0) + (
            dm_sh * def_data[dm_pos_tk]["C"][i] if (dm_pos_tk is not None and not np.isnan(def_data[dm_pos_tk]["C"][i])) else 0.0
        )
        tot = cash + hold_eq + hold_core + hold_def
        eq.append(tot)
        inv.append(hold_eq / tot if tot > 0 else 0.0)
        core_inv.append(hold_core / tot if tot > 0 else 0.0)
        def_inv.append(hold_def / tot if tot > 0 else 0.0)

    eq_s = pd.Series(eq, index=idx)
    m = calc_metrics_v9(eq_s, inv, def_inv, cash_c, trades, hold_days, etf_trades=etf_trades)
    m["Core비중%"] = round(100.0 * float(np.mean(core_inv)), 1) if core_inv else 0.0
    m["총주식%"] = round(m["투자비중%"] + m["Core비중%"], 1)
    m["CoreDays"] = core_days
    return eq_s, m, trades, weights


def base_specs() -> list[tuple[str, dict]]:
    return [
        # Baselines
        ("B3_v8", dict(slope_mult=1.0)),
        ("B4_v9_SL_w20_m25", dict(slope_mult=0.25)),
        # P1: Bull-Only Core-Satellite Index Overlay (strictly full_on)
        ("P1_CS_Idle25", dict(cs_mode="idle", cs_param=0.25)),
        ("P1_CS_Idle40", dict(cs_mode="idle", cs_param=0.40)),
        ("P1_CS_Idle50", dict(cs_mode="idle", cs_param=0.50)),
        ("P1_CS_Idle65", dict(cs_mode="idle", cs_param=0.65)),
        ("P1_CS_Target55", dict(cs_mode="target", cs_param=0.55)),
        ("P1_CS_Target70", dict(cs_mode="target", cs_param=0.70)),
        ("P1_CS_Target85", dict(cs_mode="target", cs_param=0.85)),
        # P2: Scaled Pure-Alpha Risk Budget
        ("P2_Risk024_Cap15", dict(base_risk=0.024, max_w=0.15)),
        ("P2_Risk028_Cap18", dict(base_risk=0.028, max_w=0.18)),
        ("P2_Risk032_Cap20", dict(base_risk=0.032, max_w=0.20)),
        ("P2_MaxPos15_Risk024", dict(base_risk=0.024, max_w=0.15, max_pos=15)),
        # P3: Winner Trailing Extension
        ("P3_W_MA25", dict(win_ma="MA25")),
        ("P3_W_MA30", dict(win_ma="MA30")),
        ("P3_W_MA40", dict(win_ma="MA40")),
        ("P3_W_Split20_50", dict(win_ma="SPLIT20_50")),
        # P4: Bull-only Signal Expansion / Clenow Momentum Core
        ("P4_Sig_SR20_IBS25", dict(sig_sr_on=20.0, sig_ibs_on=0.25)),
        ("P4_Sig_SR25_IBS25", dict(sig_sr_on=25.0, sig_ibs_on=0.25)),
        ("P4_ClenowFill3", dict(clenow_fill_max=3, clenow_min_score=0.20)),
        ("P4_ClenowFill5", dict(clenow_fill_max=5, clenow_min_score=0.20)),
    ]


def run_market(name: str, frames: dict, idx_df: pd.DataFrame, cash_etf: pd.DataFrame, def_etfs: dict, bc: float, sc: float):
    add_ma_arrays(frames)
    mkt = compute_market_v9(frames, idx_df["Close"], cash_etf, def_etfs)
    slopes = compute_slope_series(idx_df["Close"], mkt["all_idx"])
    sa20 = slopes[20]

    specs = base_specs()
    # First pass: evaluate P1-P4 across Full / IS / OOS
    rows = []
    full_map = {}
    for pname, s, e in PERIODS:
        idx, pm, arr = slice_v9p(frames, mkt, idx_df, s, e)
        pos = mkt["all_idx"].get_indexer(idx)
        for lbl, kw in specs:
            eq_s, m, tr, wt = sim_v9p(idx, pm, sa20, pos, arr, bc, sc, **kw)
            rows.append({"시장": name, "구간": pname, "전략": lbl, **m})
            if pname == "전체(2016~2026)":
                full_map[lbl] = (eq_s, m, tr, wt)

    # P5: Clean principled combinations (fixed grid, no peeking per market)
    combo_specs = [
        ("P5_MA30_Risk024", dict(win_ma="MA30", base_risk=0.024, max_w=0.15)),
        ("P5_MA30_Idle40", dict(win_ma="MA30", cs_mode="idle", cs_param=0.40)),
        ("P5_MA30_Idle50", dict(win_ma="MA30", cs_mode="idle", cs_param=0.50)),
        ("P5_MA30_Tgt70", dict(win_ma="MA30", cs_mode="target", cs_param=0.70)),
        ("P5_Split_Idle40", dict(win_ma="SPLIT20_50", cs_mode="idle", cs_param=0.40)),
        ("P5_Split_Risk024", dict(win_ma="SPLIT20_50", base_risk=0.024, max_w=0.15)),
        ("P5_Risk024_Idle40", dict(base_risk=0.024, max_w=0.15, cs_mode="idle", cs_param=0.40)),
        ("P5_Risk024_Tgt70", dict(base_risk=0.024, max_w=0.15, cs_mode="target", cs_param=0.70)),
        ("P5_MA30_R024_Idle40", dict(win_ma="MA30", base_risk=0.024, max_w=0.15, cs_mode="idle", cs_param=0.40)),
        ("P5_MA30_R024_Tgt70", dict(win_ma="MA30", base_risk=0.024, max_w=0.15, cs_mode="target", cs_param=0.70)),
        ("P5_CL3_MA30_Idle40", dict(clenow_fill_max=3, win_ma="MA30", cs_mode="idle", cs_param=0.40)),
        ("P5_MA30_Idle40_RO25", dict(win_ma="MA30", cs_mode="idle", cs_param=0.40, dm_riskoff_w=0.25)),
        ("P5_Idle50_RO25", dict(cs_mode="idle", cs_param=0.50, dm_riskoff_w=0.25)),
        ("P5_Tgt70_RO25", dict(cs_mode="target", cs_param=0.70, dm_riskoff_w=0.25)),
        ("P5_Risk024_CL3_Tgt70", dict(base_risk=0.024, max_w=0.15, clenow_fill_max=3, cs_mode="target", cs_param=0.70)),
    ]
    for pname, s, e in PERIODS:
        idx, pm, arr = slice_v9p(frames, mkt, idx_df, s, e)
        pos = mkt["all_idx"].get_indexer(idx)
        for lbl, kw in combo_specs:
            eq_s, m, tr, wt = sim_v9p(idx, pm, sa20, pos, arr, bc, sc, **kw)
            rows.append({"시장": name, "구간": pname, "전략": lbl, **m})
            if pname == "전체(2016~2026)":
                full_map[lbl] = (eq_s, m, tr, wt)

    all_specs = dict(specs + combo_specs)
    eval_keys = [
        "B3_v8", "B4_v9_SL_w20_m25",
        "P1_CS_Idle25", "P1_CS_Idle40", "P1_CS_Idle50", "P1_CS_Idle65",
        "P1_CS_Target55", "P1_CS_Target70", "P1_CS_Target85",
        "P2_Risk024_Cap15", "P2_Risk028_Cap18", "P2_MaxPos15_Risk024",
        "P3_W_MA25", "P3_W_MA30", "P3_W_MA40", "P3_W_Split20_50",
        "P4_Sig_SR20_IBS25", "P4_ClenowFill3", "P4_ClenowFill5",
        "P5_MA30_Risk024", "P5_MA30_Idle40", "P5_MA30_Idle50", "P5_MA30_Tgt70",
        "P5_Split_Idle40", "P5_Split_Risk024", "P5_Risk024_Idle40", "P5_Risk024_Tgt70",
        "P5_MA30_R024_Idle40", "P5_MA30_R024_Tgt70", "P5_CL3_MA30_Idle40",
        "P5_MA30_Idle40_RO25", "P5_Idle50_RO25", "P5_Tgt70_RO25", "P5_Risk024_CL3_Tgt70",
    ]
    idx_f, pm_f, arr_f = slice_v9p(frames, mkt, idx_df, "2016-01-01", None)
    pos_f = mkt["all_idx"].get_indexer(idx_f)
    idx_o, pm_o, arr_o = slice_v9p(frames, mkt, idx_df, "2022-01-01", None)
    pos_o = mkt["all_idx"].get_indexer(idx_o)

    wf_rows, st_rows, ann_map = [], [], {}
    for lbl in eval_keys:
        kw = all_specs[lbl]
        shs, cags, mdds = [], [], []
        for _, ws, we in WF_WINDOWS:
            iw, pw, aw = slice_v9p(frames, mkt, idx_df, ws, we)
            if len(iw) < 100:
                continue
            posw = mkt["all_idx"].get_indexer(iw)
            _, mw, _, _ = sim_v9p(iw, pw, sa20, posw, aw, bc, sc, **kw)
            shs.append(mw["Sharpe"])
            cags.append(mw["CAGR%"])
            mdds.append(mw["MDD%"])
        wf_rows.append({
            "시장": name, "전략": lbl,
            "Med_Sh": round(float(np.median(shs)), 2),
            "Mean_Sh": round(float(np.mean(shs)), 2),
            "Min_Sh": round(float(np.min(shs)), 2),
            "Pos": f"{sum(x > 0 for x in cags)}/{len(cags)}",
            "Mean_CAGR%": round(float(np.mean(cags)), 2),
            "Worst_MDD%": round(float(np.min(mdds)), 1),
        })
        eq1, m1, tr1, wt1 = full_map[lbl]
        mc95 = monte_carlo_mdd(tr1, wt1, n_trials=1000, seed=42)
        bb95 = block_bootstrap_mdd(eq1, block_len=5, n_trials=1000, seed=42)
        _, m2f, _, _ = sim_v9p(idx_f, pm_f, sa20, pos_f, arr_f, bc * 2, sc * 2, 0.001, **kw)
        _, m2o, _, _ = sim_v9p(idx_o, pm_o, sa20, pos_o, arr_o, bc * 2, sc * 2, 0.001, **kw)
        ar = _annual_returns(eq1)
        ann_map[lbl] = ar
        st_rows.append({
            "시장": name, "전략": lbl,
            "WinYrs": f"{sum(v > 0 for v in ar.values())}/{len(ar)}",
            "1x_C%": m1["CAGR%"], "1x_MDD%": m1["MDD%"], "1x_Sh": m1["Sharpe"], "1x_Cal": m1["Calmar"], "1x_ExSh": m1["ExSharpe"],
            "MC95%": -mc95, "BB5d95%": -bb95,
            "2xF_C%": m2f["CAGR%"], "2xF_MDD%": m2f["MDD%"], "2xF_Sh": m2f["Sharpe"],
            "2xO_C%": m2o["CAGR%"], "2xO_MDD%": m2o["MDD%"], "2xO_Sh": m2o["Sharpe"],
        })

    live_oos = {}
    if name == "US_BlueChip65":
        for lbl in eval_keys:
            e = full_map[lbl][0]
            sub = e[e.index >= "2026-11-20"]
            live_oos[lbl] = round((float(sub.iloc[-1]) / float(sub.iloc[0]) - 1.0) * 100.0, 2)

    return pd.DataFrame(rows), pd.DataFrame(wf_rows), pd.DataFrame(st_rows), ann_map, live_oos


def main():
    t0 = time.perf_counter()
    kr_f, kr_i, kr_c, kr_d = load_kr_v9()
    kr_idx_df = _read_ohlcv(DATA_KR / "069500.csv")
    df_kr, wf_kr, st_kr, ann_kr, _ = run_market("KR_Top200", kr_f, kr_idx_df, kr_c, kr_d, 0.00065, 0.00265)

    us_f, us_i, us_c, us_d = load_us_v9()
    us_idx_df = _read_ohlcv(DATA_US / "SPY.csv")
    df_us, wf_us, st_us, ann_us, live_us = run_market("US_BlueChip65", us_f, us_idx_df, us_c, us_d, 0.0005, 0.0005)

    df_kr.to_csv(RES / "v9p_kr.csv", index=False, encoding="utf-8-sig")
    df_us.to_csv(RES / "v9p_us.csv", index=False, encoding="utf-8-sig")
    wf_all = pd.concat([wf_kr, wf_us], ignore_index=True)
    st_all = pd.concat([st_kr, st_us], ignore_index=True)
    wf_all.to_csv(RES / "v9p_walkforward.csv", index=False, encoding="utf-8-sig")
    st_all.to_csv(RES / "v9p_stress_mc.csv", index=False, encoding="utf-8-sig")

    print(f"Elapsed: {time.perf_counter() - t0:.1f}s")
    for title, df in (("KR_Top200", df_kr), ("US_BlueChip65", df_us)):
        print(f"\n==================== {title} ====================")
        for p in ("전체(2016~2026)", "IS(2016~2021)", "OOS(2022~2026)"):
            print(f"\n--- {p} ---")
            print(df[df["구간"] == p].drop(columns=["시장", "구간"]).to_string(index=False))

    print("\n==================== Rolling 3-Year Walk-Forward ====================")
    print(wf_all.to_string(index=False))
    print("\n==================== 2x Cost Stress + MC95 + 5d Block Bootstrap 95 ====================")
    print(st_all.to_string(index=False))

    # Print annual returns for top candidates + baselines
    top_ann = [
        "B3_v8", "B4_v9_SL_w20_m25", "P1_CS_Idle40", "P1_CS_Idle50", "P1_CS_Target70",
        "P2_Risk024_Cap15", "P3_W_MA30", "P3_W_Split20_50", "P4_ClenowFill3",
        "P5_MA30_Idle40", "P5_MA30_Idle50", "P5_MA30_Tgt70", "P5_Risk024_Idle40", "P5_MA30_R024_Idle40",
    ]
    print("\n--- KR Annual Returns (%) ---")
    print(pd.DataFrame({k: ann_kr[k] for k in top_ann}).T.to_string())
    print("\n--- US Annual Returns (%) ---")
    print(pd.DataFrame({k: ann_us[k] for k in top_ann}).T.to_string())
    print("\n--- US Untouched Live OOS (2026-11-21 ~ 2026-12-21) ---")
    for k in top_ann:
        print(f"  {k:24s}: {live_us[k]:+.2f}%")


if __name__ == "__main__":
    main()
