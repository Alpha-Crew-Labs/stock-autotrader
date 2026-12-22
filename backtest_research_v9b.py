r"""v9 Phase 1.5 정밀 검증 — R3_SMA200Slope 민감도 고원 + 순수주식 알파 + 승자 조합(R3 · E3 · D1/D2 · RiskBudget)

실행: python -W ignore backtest_research_v9b.py
산출: results/v9b_plateau_combos.csv, results/v9b_walkforward.csv, results/v9b_stress_mc.csv
"""
from __future__ import annotations

import time
from pathlib import Path
import numpy as np
import pandas as pd

from backtest_research_v7 import _inv_vol_amt, monte_carlo_mdd
from backtest_research_v9 import (
    HERE,
    MAX_POS,
    PERIODS,
    RES,
    WF_WINDOWS,
    _annual_returns,
    _pick_dual_mom_asset,
    block_bootstrap_mdd,
    calc_metrics_v9,
    compute_market_v9,
    load_kr_v9,
    load_us_v9,
    slice_v9,
)


def compute_slope_series(idx_close: pd.Series, all_idx: pd.DatetimeIndex) -> dict[int, np.ndarray]:
    sma200 = idx_close.rolling(200).mean()
    out = {}
    for w in (10, 15, 20, 30, 40):
        out[w] = (sma200 > sma200.shift(w)).reindex(all_idx).fillna(False).values.astype(bool)
    return out


def sim_v9b(
    idx: pd.DatetimeIndex,
    pm: dict,
    slope_arr: np.ndarray | None,
    arrays: dict,
    buy_cost: float,
    sell_cost: float,
    etf_cost: float = 0.0005,
    *,
    base_risk: float = 0.018,
    max_w: float = 0.11,
    vt_cap: float = 1.25,
    vol_ratio_brake: float | None = 1.50,
    slope_mult: float = 1.0,
    use_mhs3: bool = False,
    use_cash_park: bool = True,
    max_gap_down: float | None = None,
    dm_mode: str = "none",  # "none" | "riskoff25" | "allweather_15_30" | "allweather_10_25"
    dm_all_idx_pos: np.ndarray | None = None,
    # Track exact slope trigger days
):
    mkt_ok = pm["mkt_ok"]
    above50 = pm["above50"]
    golden = pm["golden"]
    vol_scale = pm["vol_scale"]
    vol_ratio = pm["vol_ratio"]
    cash_o = pm["cash_o"]
    cash_c = pm["cash_c"]
    def_data = pm["def_data"]

    cash = 1.0
    pb_pos: dict[str, dict] = {}
    cash_sh = 0.0
    dm_pos_tk: str | None = None
    dm_sh = 0.0
    etf_trades = 0
    slope_days = 0

    eq = [1.0]
    inv = [0.0]
    def_inv = [0.0]
    trades, weights, hold_days = [], [], []

    for i in range(1, len(idx)):
        j = i - 1
        c_oi, c_pc, c_ci = cash_o[i], cash_c[j], cash_c[i]
        is_month_start = (i == 1) or (idx[i].month != idx[i - 1].month)
        mkt_changed = (i == 1) or (mkt_ok[j] != mkt_ok[j - 1])

        # Exits (E3_atr identically)
        for code in list(pb_pos):
            a, p = arrays[code], pb_pos[code]
            op = a["O"][i]
            if np.isnan(op) or np.isnan(a["RAW_C"][j]):
                continue
            c_prev = a["RAW_C"][j]
            ma20_prev, sma200_prev = a["MA20"][j], a["SMA200"][j]
            p["above20"] = p["above20"] or (not np.isnan(ma20_prev) and c_prev > ma20_prev)
            in_profit = c_prev * p["sh"] * (1.0 - sell_cost) > p["basis"]
            if in_profit:
                should_sell = bool(p["above20"] and not np.isnan(ma20_prev) and c_prev < ma20_prev)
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

        # Regime multiplier (strictly <= day j)
        vs = min(float(vol_scale[j]), vt_cap)
        vr_ok = True if vol_ratio_brake is None else bool(vol_ratio[j] <= vol_ratio_brake)
        if not mkt_ok[j]:
            reg_mult = 0.0
        elif use_mhs3:
            sc = int(mkt_ok[j]) + int(above50[j]) + int(golden[j])
            reg_mult = 1.0 if sc == 3 else (0.5 if sc == 2 else 0.0)
        else:
            reg_mult = 1.0 if above50[j] else 0.5

        if reg_mult > 0.0 and slope_arr is not None and slope_mult < 1.0:
            is_rising = bool(slope_arr[dm_all_idx_pos[j]])
            if not is_rising:
                reg_mult *= slope_mult
                slope_days += 1

        eff_risk = base_risk * vs * reg_mult

        dm_pc = def_data[dm_pos_tk]["C"][j] if dm_pos_tk is not None else 0.0
        equity_j = (
            cash
            + sum(p["sh"] * arrays[c]["C"][j] for c, p in pb_pos.items())
            + cash_sh * (c_pc if not np.isnan(c_pc) else c_oi)
            + dm_sh * (dm_pc if not np.isnan(dm_pc) else 0.0)
        )
        avail_liq = cash + (cash_sh * c_oi * (1.0 - etf_cost) if (use_cash_park and not np.isnan(c_oi) and c_oi > 0) else 0.0)
        if dm_mode.startswith("allweather") and dm_pos_tk is not None and dm_sh > 0:
            d_oi = def_data[dm_pos_tk]["O"][i]
            if not np.isnan(d_oi) and d_oi > 0:
                avail_liq += dm_sh * d_oi * (1.0 - etf_cost)

        # Entries
        if mkt_ok[j] and vr_ok and eff_risk > 0.0 and len(pb_pos) < MAX_POS:
            cands = []
            for code, a in arrays.items():
                if code in pb_pos:
                    continue
                op, c_prev = a["O"][i], a["RAW_C"][j]
                if np.isnan(op) or np.isnan(c_prev) or a["VOL_SPIKE_DN"][j]:
                    continue
                if max_gap_down is not None and c_prev > 0 and (op / c_prev - 1.0) < max_gap_down:
                    continue
                if np.isnan(a["SMA200"][j]) or np.isnan(a["SMA50"][j]):
                    continue
                if not (c_prev > a["SMA200"][j] and a["SMA50"][j] > a["SMA200"][j]):
                    continue
                sr, ibs, sma5 = a["STOCH_RSI"][j], a["IBS"][j], a["SMA5"][j]
                if (not np.isnan(sr) and sr < 15.0) or (not np.isnan(ibs) and ibs < 0.20 and not np.isnan(sma5) and c_prev < sma5):
                    cands.append(code)
            cands.sort(key=lambda c: -(arrays[c]["CLENOW90"][j] if not np.isnan(arrays[c]["CLENOW90"][j]) else -1e9))

            planned = []
            rem = avail_liq
            for c in cands[: MAX_POS - len(pb_pos)]:
                amt = min(_inv_vol_amt(equity_j, arrays[c]["VOL20"][j], max_w=max_w, target_risk=eff_risk), rem)
                if amt <= 1e-9:
                    break
                planned.append((c, amt))
                rem -= amt
            need = sum(a for _, a in planned)
            if need > cash and use_cash_park:
                if cash_sh > 0 and not np.isnan(c_oi) and c_oi > 0:
                    sh = min(cash_sh, (need - cash) / (c_oi * (1.0 - etf_cost)))
                    if sh > 1e-12:
                        cash += sh * c_oi * (1.0 - etf_cost)
                        cash_sh -= sh
                        etf_trades += 1
                if need > cash and dm_mode.startswith("allweather") and dm_pos_tk is not None and dm_sh > 0:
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
                    "entry_atr": float(atr_j) if not np.isnan(atr_j) else 0.0,
                }
                cash -= amt

        # Defensive Overlay
        if use_cash_park or dm_mode != "none":
            stock_est = sum(p["sh"] * (arrays[c]["O"][i] if p["t0"] == i else arrays[c]["C"][j]) for c, p in pb_pos.items())
            c_val = cash_sh * c_oi if not np.isnan(c_oi) else 0.0
            dm_val = dm_sh * def_data[dm_pos_tk]["O"][i] if (dm_pos_tk is not None and not np.isnan(def_data[dm_pos_tk]["O"][i])) else 0.0
            eq_est = cash + stock_est + c_val + dm_val

            if dm_mode != "none" and (is_month_start or mkt_changed):
                if dm_mode == "riskoff25":
                    target_w = 0.25 if (not mkt_ok[j]) else 0.0
                elif dm_mode == "allweather_10_25":
                    target_w = 0.25 if (not mkt_ok[j]) else 0.10
                else:
                    target_w = 0.30 if (not mkt_ok[j]) else 0.15
                pick = _pick_dual_mom_asset(pm, j) if target_w > 0.0 else None

                if dm_pos_tk is not None and dm_sh > 0 and (pick != dm_pos_tk or target_w == 0.0):
                    d_oi = def_data[dm_pos_tk]["O"][i]
                    if not np.isnan(d_oi) and d_oi > 0:
                        cash += dm_sh * d_oi * (1.0 - etf_cost)
                        dm_sh = 0.0
                        dm_pos_tk = None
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

            if use_cash_park and not np.isnan(c_oi) and c_oi > 0:
                excess = cash - 0.02 * eq_est
                if excess > 0.05 * eq_est:
                    buy_amt = min(excess, cash)
                    if buy_amt > 1e-9:
                        cash_sh += buy_amt / (c_oi * (1.0 + etf_cost))
                        cash -= buy_amt
                        etf_trades += 1

        hold_eq = sum(p["sh"] * arrays[c]["C"][i] for c, p in pb_pos.items())
        hold_def = (cash_sh * c_ci if not np.isnan(c_ci) else 0.0) + (
            dm_sh * def_data[dm_pos_tk]["C"][i] if (dm_pos_tk is not None and not np.isnan(def_data[dm_pos_tk]["C"][i])) else 0.0
        )
        tot = cash + hold_eq + hold_def
        eq.append(tot)
        inv.append(hold_eq / tot if tot > 0 else 0.0)
        def_inv.append(hold_def / tot if tot > 0 else 0.0)

    eq_s = pd.Series(eq, index=idx)
    m = calc_metrics_v9(eq_s, inv, def_inv, cash_c, trades, hold_days, etf_trades=etf_trades)
    m["SlopeDays"] = slope_days
    return eq_s, m, trades, weights


def _specs_v9b() -> list[tuple[str, dict]]:
    return [
        # Baselines
        ("B2_v8_Pure", dict(use_cash_park=False, slope_w=None, slope_mult=1.0)),
        ("B3_v8_CashPark", dict(use_cash_park=True, slope_w=None, slope_mult=1.0)),
        # Pure-equity alpha proof of SMA200Slope
        ("P_Slope20_050_Pure", dict(use_cash_park=False, slope_w=20, slope_mult=0.50)),
        # Sensitivity Plateau: window (10, 15, 20, 30, 40) at mult=0.50
        ("SL_w10_m50", dict(use_cash_park=True, slope_w=10, slope_mult=0.50)),
        ("SL_w15_m50", dict(use_cash_park=True, slope_w=15, slope_mult=0.50)),
        ("SL_w20_m50", dict(use_cash_park=True, slope_w=20, slope_mult=0.50)),
        ("SL_w30_m50", dict(use_cash_park=True, slope_w=30, slope_mult=0.50)),
        ("SL_w40_m50", dict(use_cash_park=True, slope_w=40, slope_mult=0.50)),
        # Sensitivity Plateau: multiplier (0.00, 0.25, 0.50, 0.70) at w=20
        ("SL_w20_m00", dict(use_cash_park=True, slope_w=20, slope_mult=0.00)),
        ("SL_w20_m25", dict(use_cash_park=True, slope_w=20, slope_mult=0.25)),
        ("SL_w20_m70", dict(use_cash_park=True, slope_w=20, slope_mult=0.70)),
        # Combinations with clean winners (NO overfitting, 1-2 orthogonal layers max)
        ("V9a_Slope20_CashPark", dict(use_cash_park=True, slope_w=20, slope_mult=0.50)),
        ("V9b_Slope20_MHS3", dict(use_cash_park=True, slope_w=20, slope_mult=0.50, use_mhs3=True)),
        ("V9c_Slope20_GapDn3", dict(use_cash_park=True, slope_w=20, slope_mult=0.50, max_gap_down=-0.03)),
        ("V9d_Slope20_DualMom_AW15_30", dict(use_cash_park=True, slope_w=20, slope_mult=0.50, dm_mode="allweather_15_30")),
        ("V9e_Slope20_DualMom_RO25", dict(use_cash_park=True, slope_w=20, slope_mult=0.50, dm_mode="riskoff25")),
        ("V9f_Slope20_Risk020_Cap115", dict(use_cash_park=True, slope_w=20, slope_mult=0.50, base_risk=0.020, max_w=0.115)),
        ("V9g_Slope20_Risk022_Cap12", dict(use_cash_park=True, slope_w=20, slope_mult=0.50, base_risk=0.022, max_w=0.12)),
        ("V9h_Slope20_GapDn3_AW15_30", dict(use_cash_park=True, slope_w=20, slope_mult=0.50, max_gap_down=-0.03, dm_mode="allweather_15_30")),
        ("V9i_Slope20_Risk020_AW15_30", dict(use_cash_park=True, slope_w=20, slope_mult=0.50, base_risk=0.020, max_w=0.115, dm_mode="allweather_15_30")),
        ("V9j_Slope20_Risk022_AW15_30", dict(use_cash_park=True, slope_w=20, slope_mult=0.50, base_risk=0.022, max_w=0.12, dm_mode="allweather_15_30")),
        ("V9k_Slope20_GapDn3_Risk020_AW15_30", dict(use_cash_park=True, slope_w=20, slope_mult=0.50, max_gap_down=-0.03, base_risk=0.020, max_w=0.115, dm_mode="allweather_15_30")),
        # Pure equity check for Risk022 + Slope20
        ("P_Slope20_Risk022_Pure", dict(use_cash_park=False, slope_w=20, slope_mult=0.50, base_risk=0.022, max_w=0.12)),
        ("P_Slope20_GapDn3_Pure", dict(use_cash_park=False, slope_w=20, slope_mult=0.50, max_gap_down=-0.03)),
    ]


def run_v9b(name: str, frames: dict, idx_close: pd.Series, cash_etf: pd.DataFrame, def_etfs: dict, buy_cost: float, sell_cost: float, etf_cost: float = 0.0005):
    mkt = compute_market_v9(frames, idx_close, cash_etf, def_etfs)
    slopes = compute_slope_series(idx_close, mkt["all_idx"])
    specs = _specs_v9b()
    rows, wf_rows, st_rows = [], [], []
    full_bundles = {}

    for pname, start, end in PERIODS:
        idx, pm, arrays = slice_v9(frames, mkt, start, end)
        pos_all = mkt["all_idx"].get_indexer(idx)
        for lbl, kw in specs:
            kw2 = dict(kw)
            sw = kw2.pop("slope_w")
            sa = slopes[sw] if sw is not None else None
            eq_s, m, tr, wt = sim_v9b(idx, pm, sa, arrays, buy_cost, sell_cost, etf_cost, dm_all_idx_pos=pos_all, **kw2)
            rows.append({"시장": name, "구간": pname, "전략": lbl, **m})
            if pname == "전체(2016~2026)":
                full_bundles[lbl] = (eq_s, m, tr, wt)

    key_list = [
        "B3_v8_CashPark", "SL_w20_m50", "SL_w20_m00", "SL_w20_m25",
        "V9b_Slope20_MHS3", "V9c_Slope20_GapDn3", "V9d_Slope20_DualMom_AW15_30",
        "V9e_Slope20_DualMom_RO25", "V9f_Slope20_Risk020_Cap115", "V9g_Slope20_Risk022_Cap12",
        "V9h_Slope20_GapDn3_AW15_30", "V9i_Slope20_Risk020_AW15_30", "V9j_Slope20_Risk022_AW15_30",
        "V9k_Slope20_GapDn3_Risk020_AW15_30",
    ]
    spec_dict = dict(specs)
    idx_f, pm_f, arr_f = slice_v9(frames, mkt, "2016-01-01", None)
    pos_f = mkt["all_idx"].get_indexer(idx_f)
    idx_o, pm_o, arr_o = slice_v9(frames, mkt, "2022-01-01", None)
    pos_o = mkt["all_idx"].get_indexer(idx_o)

    for lbl in key_list:
        kw = dict(spec_dict[lbl])
        sw = kw.pop("slope_w")
        sa = slopes[sw] if sw is not None else None
        # WF 9 windows
        shs, cags, mdds = [], [], []
        for _, ws, we in WF_WINDOWS:
            idx_w, pm_w, arr_w = slice_v9(frames, mkt, ws, we)
            if len(idx_w) < 100:
                continue
            pos_w = mkt["all_idx"].get_indexer(idx_w)
            _, mw, _, _ = sim_v9b(idx_w, pm_w, sa, arr_w, buy_cost, sell_cost, etf_cost, dm_all_idx_pos=pos_w, **kw)
            shs.append(mw["Sharpe"])
            cags.append(mw["CAGR%"])
            mdds.append(mw["MDD%"])
        wf_rows.append({
            "시장": name, "전략": lbl,
            "Med_Sh": round(float(np.median(shs)), 2),
            "Mean_Sh": round(float(np.mean(shs)), 2),
            "Min_Sh": round(float(np.min(shs)), 2),
            "Pos_Win": f"{sum(1 for x in cags if x > 0)}/{len(cags)}",
            "Mean_CAGR%": round(float(np.mean(cags)), 2),
            "Worst_MDD%": round(float(np.min(mdds)), 1),
        })
        # Stress + MC
        eq_1x, m_1x, tr_1x, wt_1x = full_bundles[lbl]
        mc95 = monte_carlo_mdd(tr_1x, wt_1x, n_trials=1000, seed=42)
        bb95 = block_bootstrap_mdd(eq_1x, block_len=5, n_trials=1000, seed=42)
        _, m_2f, _, _ = sim_v9b(idx_f, pm_f, sa, arr_f, buy_cost * 2, sell_cost * 2, etf_cost * 2, dm_all_idx_pos=pos_f, **kw)
        _, m_2o, _, _ = sim_v9b(idx_o, pm_o, sa, arr_o, buy_cost * 2, sell_cost * 2, etf_cost * 2, dm_all_idx_pos=pos_o, **kw)
        ar = _annual_returns(eq_1x)
        st_rows.append({
            "시장": name, "전략": lbl,
            "WinYrs": f"{sum(1 for v in ar.values() if v > 0)}/{len(ar)}",
            "1x_CAGR%": m_1x["CAGR%"], "1x_MDD%": m_1x["MDD%"], "1x_Sh": m_1x["Sharpe"], "1x_ExSh": m_1x["ExSharpe"],
            "MC95%": -mc95, "BB5d95%": -bb95,
            "2xFull_CAGR%": m_2f["CAGR%"], "2xFull_MDD%": m_2f["MDD%"], "2xFull_Sh": m_2f["Sharpe"],
            "2xOOS_CAGR%": m_2o["CAGR%"], "2xOOS_MDD%": m_2o["MDD%"], "2xOOS_Sh": m_2o["Sharpe"],
        })
    return pd.DataFrame(rows), pd.DataFrame(wf_rows), pd.DataFrame(st_rows)


def main():
    t0 = time.perf_counter()
    kr_f, kr_i, kr_c, kr_d = load_kr_v9()
    df_kr, wf_kr, st_kr = run_v9b("KR_Top200", kr_f, kr_i, kr_c, kr_d, 0.00065, 0.00265, 0.0005)
    us_f, us_i, us_c, us_d = load_us_v9()
    df_us, wf_us, st_us = run_v9b("US_BlueChip65", us_f, us_i, us_c, us_d, 0.0005, 0.0005, 0.0005)

    df_all = pd.concat([df_kr, df_us], ignore_index=True)
    df_wf = pd.concat([wf_kr, wf_us], ignore_index=True)
    df_st = pd.concat([st_kr, st_us], ignore_index=True)
    df_all.to_csv(RES / "v9b_plateau_combos.csv", index=False, encoding="utf-8-sig")
    df_wf.to_csv(RES / "v9b_walkforward.csv", index=False, encoding="utf-8-sig")
    df_st.to_csv(RES / "v9b_stress_mc.csv", index=False, encoding="utf-8-sig")

    print(f"Elapsed: {time.perf_counter() - t0:.1f}s")
    for title, df in (("KR_Top200", df_kr), ("US_BlueChip65", df_us)):
        print(f"\n==================== {title} ====================")
        for p in ("전체(2016~2026)", "IS(2016~2021)", "OOS(2022~2026)"):
            print(f"\n--- {p} ---")
            print(df[df["구간"] == p].drop(columns=["시장", "구간"]).to_string(index=False))
    print("\n==================== Rolling 3-Year Walk-Forward ====================")
    print(df_wf.to_string(index=False))
    print("\n==================== 2x Cost Stress + MC95 + 5d Block Bootstrap 95 ====================")
    print(df_st.to_string(index=False))


if __name__ == "__main__":
    main()
