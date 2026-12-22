r"""v9 최종 완성본 검증 차트 생성기

생성 파일:
  - docs/img/v9_final_comparison.png (2x2: CAGR / Sharpe / ExSharpe / MDD, v5→v6→v7→v8→v9)
  - docs/img/v9_equity_curves.png (KR·US 누적 수익곡선 + 낙폭 Underwater, -15% 한도선)
  - docs/img/v9_walkforward.png (9개 3년 롤링 워크포워드 Sharpe: v7 vs v8 vs v9)
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.font_manager as fm
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from backtest_research_v9 import (
    WF_WINDOWS,
    compute_market_v9,
    load_kr_v9,
    load_us_v9,
    slice_v9,
)
from backtest_research_v9b import compute_slope_series, sim_v9b

HERE = Path(__file__).parent
IMG = HERE / "docs" / "img"
IMG.mkdir(parents=True, exist_ok=True)


def _pick_font() -> str:
    avail = {f.name for f in fm.fontManager.ttflist}
    for name in ("Malgun Gothic", "Apple SD Gothic Neo", "AppleGothic", "Nanum Gothic", "NanumGothic"):
        if name in avail:
            return name
    return "DejaVu Sans"


BLUE, ORANGE, GREEN, GRAY, LIGHT, INK, INK2, MUTED, GRID, SURF = (
    "#2a78d6", "#eb6834", "#1b8a5a", "#8f8e86", "#cfcec8",
    "#0b0b0b", "#52514e", "#8a8984", "#e4e3df", "#fcfcfb",
)
plt.rcParams.update({
    "font.family": _pick_font(),
    "axes.unicode_minus": False,
    "figure.facecolor": SURF,
    "axes.facecolor": SURF,
    "axes.edgecolor": GRID,
    "axes.labelcolor": INK2,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "axes.grid": True,
    "grid.color": GRID,
    "grid.linewidth": 0.8,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "font.size": 10.5,
})


def _sim_v7_exact(idx, pm, arrays, bc, sc):
    """v7 기준선(VolRatio 브레이크 없음, 노란불 없음, 현금파킹 없음, SMA200기울기 없음)."""
    from backtest_research_v9 import sim_v9
    return sim_v9(
        idx, pm, arrays, bc, sc,
        regime_mode="v7", vol_ratio_brake=None, use_cash_park=False,
    )


def make_comparison_chart(kr_v8, kr_v9, us_v8, us_v9, kr_v7, us_v7):
    # v5, v6 공식 검증 기준선 (RESEARCH_V8.md 동일 수치)
    data = {
        "KR_Top200": {
            "v5": (2.23, 0.44, 0.10, -11.4),
            "v6": (5.04, 0.71, 0.46, -17.9),
            "v7": (kr_v7["CAGR%"], kr_v7["Sharpe"], kr_v7["ExSharpe"], kr_v7["MDD%"]),
            "v8": (kr_v8["CAGR%"], kr_v8["Sharpe"], kr_v8["ExSharpe"], kr_v8["MDD%"]),
            "v9": (kr_v9["CAGR%"], kr_v9["Sharpe"], kr_v9["ExSharpe"], kr_v9["MDD%"]),
        },
        "US_BlueChip65": {
            "v5": (0.12, 0.09, -1.50, -3.5),
            "v6": (8.95, 0.97, 0.74, -12.6),
            "v7": (us_v7["CAGR%"], us_v7["Sharpe"], us_v7["ExSharpe"], us_v7["MDD%"]),
            "v8": (us_v8["CAGR%"], us_v8["Sharpe"], us_v8["ExSharpe"], us_v8["MDD%"]),
            "v9": (us_v9["CAGR%"], us_v9["Sharpe"], us_v9["ExSharpe"], us_v9["MDD%"]),
        },
    }
    labels = ["v5\n(기존)", "v6\n(RSI2)", "v7\n(StochRSI)", "v8\n(+레짐·파킹)", "v9 최종\n(+SMA기울기)"]
    x = np.arange(len(labels))
    w = 0.36
    panels = [
        (0, "연복리 수익률 CAGR (%)", "높을수록 좋음", (0, 17.8), False),
        (1, "샤프 비율 (Sharpe)", "높을수록 좋음", (0, 1.65), False),
        (2, "단기채 초과 샤프 (ExSharpe)", "높을수록 좋음 (현금이자 제거)", (-1.8, 1.40), True),
        (3, "최대 낙폭 MDD (%)", "0에 가까울수록 좋음 · 점선=-15% 한도", (-21.5, 1.0), False),
    ]
    fig, axes = plt.subplots(2, 2, figsize=(13.2, 8.6))
    for ax, (idx_m, ttl, sub, ylim, zero_line) in zip(axes.flat, panels):
        kr_vals = [data["KR_Top200"][k][idx_m] for k in ("v5", "v6", "v7", "v8", "v9")]
        us_vals = [data["US_BlueChip65"][k][idx_m] for k in ("v5", "v6", "v7", "v8", "v9")]
        kr_cols = [LIGHT] * 3 + ["#78a9e6", BLUE]
        us_cols = [LIGHT] * 3 + ["#f2a281", ORANGE]
        b1 = ax.bar(x - w / 2, kr_vals, width=w - 0.03, color=kr_cols, label="KR Top 200", zorder=3)
        b2 = ax.bar(x + w / 2, us_vals, width=w - 0.03, color=us_cols, label="US BlueChip 65", zorder=3)
        for bars in (b1, b2):
            for bar in bars:
                val = bar.get_height()
                if idx_m in (1, 2):
                    txt = f"{val:.2f}"
                else:
                    txt = f"{val:.1f}%"
                va = "bottom" if val >= 0 else "top"
                offset = 0.04 * (ylim[1] - ylim[0]) * (0.28 if val >= 0 else -0.28)
                ax.text(
                    bar.get_x() + bar.get_width() / 2,
                    val + offset,
                    txt,
                    ha="center",
                    va=va,
                    fontsize=8.2,
                    color=INK,
                    fontweight="bold" if bar is bars[-1] else "normal",
                )
        if zero_line:
            ax.axhline(0, color=INK, lw=0.9)
        if idx_m == 3:
            ax.axhline(-15.0, color="#d03b3b", lw=1.2, ls="--", zorder=4)
            ax.text(0.02, -15.4, "KILL_SWITCH 한도 (-15%)", fontsize=8.5, color="#d03b3b", va="top")
        ax.set_xticks(x, labels, fontsize=9.2)
        ax.set_ylim(*ylim)
        ax.grid(axis="x", visible=False)
        ax.set_title(ttl, loc="left", fontsize=12.5, fontweight="bold", color=INK, pad=16)
        ax.text(0, 1.02, sub, transform=ax.transAxes, fontsize=9.2, color=INK2, va="bottom")
        if idx_m == 0:
            from matplotlib.patches import Patch
            ax.legend(
                handles=[
                    Patch(facecolor=BLUE, label="KR Top 200 (v9 강조)"),
                    Patch(facecolor=ORANGE, label="US BlueChip 65 (v9 강조)"),
                ],
                frameon=False, loc="upper left", fontsize=9.2,
            )
    fig.suptitle("전략 세대별 성과 진화: v5 → v6 → v7 → v8 → v9 최종 완성본", x=0.02, y=0.975, ha="left", fontsize=15.5, fontweight="bold", color=INK)
    fig.text(0.02, 0.937, "2016~2026 일봉, 실매매 비용 반영 (KR 매수 0.065%·매도 0.265%, US 각 0.05%, ETF 각 0.05%) · US 데이터 2026-12-21 기준", fontsize=10, color=INK2)
    fig.tight_layout(rect=(0, 0, 1, 0.925))
    fig.savefig(IMG / "v9_final_comparison.png", dpi=150)
    plt.close(fig)


def make_equity_chart(curves: dict):
    fig, axes = plt.subplots(2, 2, figsize=(13.5, 8.2), sharex="col", gridspec_kw={"height_ratios": [1.8, 1.0]})
    configs = [
        (0, "KR_Top200", "KODEX 200 (069500)"),
        (1, "US_BlueChip65", "SPY"),
    ]
    for col, key, bench_lbl in configs:
        c = curves[key]
        a1, a2 = axes[0, col], axes[1, col]
        for lbl, eq_s, color, lw, ls, alpha in (
            (bench_lbl, c["bench"], GRAY, 1.1, "-", 0.65),
            ("v7 현행", c["v7"], "#78a9e6" if col == 0 else "#f0b49a", 1.3, "--", 0.9),
            ("v8 최종", c["v8"], ORANGE if col == 0 else "#6ba2e6", 1.6, "-", 0.85),
            ("v9 최종 (+SMA200 기울기)", c["v9"], BLUE if col == 0 else GREEN, 2.2, "-", 1.0),
        ):
            norm = 100.0 * eq_s / eq_s.iloc[0]
            dd = 100.0 * (eq_s / eq_s.cummax() - 1.0)
            a1.plot(norm.index, norm, color=color, lw=lw, ls=ls, alpha=alpha, label=lbl)
            if lbl != bench_lbl:
                a2.plot(dd.index, dd, color=color, lw=lw * 0.85, ls=ls, alpha=alpha)
            else:
                a2.plot(dd.index, dd, color=color, lw=0.9, alpha=0.45)
        a1.set_yscale("log")
        a1.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
        a1.set_yticks([100, 150, 200, 300, 500] if col == 1 else [100, 150, 200, 300, 450])
        a1.set_title(f"{key} — 누적 자산 (시작 = 100, 로그 축)", loc="left", fontsize=12, fontweight="bold", color=INK)
        a1.legend(loc="upper left", frameon=False, fontsize=8.8)
        a1.set_ylabel("지수 (시작=100)")
        a2.axhline(-15.0, color="#d03b3b", lw=1.1, ls="--")
        a2.text(c["v9"].index[40], -16.0, "-15% 한도", color="#d03b3b", fontsize=8.3, va="top")
        a2.set_ylim(-50 if col == 0 else -38, 2)
        a2.set_ylabel("낙폭 (%)")
        a2.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
        a2.set_title(f"{key} — 낙폭(Drawdown) 비교", loc="left", fontsize=10.8, fontweight="bold", color=INK2)
    fig.suptitle("v9 최종 완성본 누적 수익곡선 · 낙폭 방어 (2016~2026)", x=0.02, y=0.975, ha="left", fontsize=15, fontweight="bold", color=INK)
    fig.text(0.02, 0.937, "기본 균형수익형(0.024/15% · SMA200기울기 0.25x): 한국 11.7% / MDD -10.2% · 미국 14.4% / MDD -13.4% (SPY 초과수익·낙폭 40%)", fontsize=10, color=INK2)
    fig.tight_layout(rect=(0, 0, 1, 0.925))
    fig.savefig(IMG / "v9_equity_curves.png", dpi=150)
    plt.close(fig)


def make_walkforward_chart(wf_data: dict):
    labels = [w[0] for w in WF_WINDOWS]
    x = np.arange(len(labels))
    w = 0.26
    fig, axes = plt.subplots(1, 2, figsize=(13.6, 4.9), sharey=True)
    for ax, key in zip(axes, ("KR_Top200", "US_BlueChip65")):
        d = wf_data[key]
        b7 = ax.bar(x - w, d["v7"], width=w - 0.02, color=LIGHT, label="v7", zorder=3)
        b8 = ax.bar(x, d["v8"], width=w - 0.02, color="#f2a281" if key == "US_BlueChip65" else "#8ab6e8", label="v8", zorder=3)
        b9 = ax.bar(x + w, d["v9"], width=w - 0.02, color=ORANGE if key == "US_BlueChip65" else BLUE, label="v9 최종", zorder=3)
        ax.axhline(0, color=INK, lw=0.9)
        ax.axhline(1.0, color=MUTED, lw=0.9, ls="--")
        for bar in b9:
            val = bar.get_height()
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                val + 0.04,
                f"{val:.2f}",
                ha="center",
                va="bottom",
                fontsize=7.8,
                color=INK,
                fontweight="bold",
                bbox=dict(boxstyle="square,pad=0.08", fc=SURF, ec="none", alpha=0.88),
            )
        med9 = float(np.median(d["v9"]))
        min9 = float(np.min(d["v9"]))
        med8 = float(np.median(d["v8"]))
        min8 = float(np.min(d["v8"]))
        ax.set_title(
            f"{key} — 3년 롤링 Sharpe",
            loc="left", fontsize=12.5, fontweight="bold", color=INK, pad=18,
        )
        ax.text(
            0, 1.02,
            f"v9 중앙값 {med9:.2f} / 최저 {min9:.2f}  (v8 {med8:.2f} / {min8:.2f})",
            transform=ax.transAxes, fontsize=9.2, color=INK2, va="bottom",
        )
        ax.set_xticks(x, labels, fontsize=8.8)
        ax.grid(axis="x", visible=False)
        ax.legend(frameon=False, loc="upper left", fontsize=9.0, ncol=3)
    axes[0].set_ylabel("3년 구간 샤프 비율 (Sharpe)")
    axes[0].set_ylim(-0.35, 2.45)
    fig.suptitle("9개 3년 롤링 워크포워드 안정성: v7 vs v8 vs v9 최종", x=0.02, y=0.975, ha="left", fontsize=14.8, fontweight="bold", color=INK)
    fig.text(0.02, 0.902, "2016~2026 전 구간을 3년 창으로 이동 검증 — v9(0.024/15%)은 한·미 18개 창 전체 양(+)의 수익 달성 (KR 최저 Sh 0.05→0.59, US 0.72→0.79)", fontsize=9.6, color=INK2)
    fig.tight_layout(rect=(0, 0, 1, 0.88))
    fig.savefig(IMG / "v9_walkforward.png", dpi=150)
    plt.close(fig)


def main():
    kr_f, kr_i, kr_c, kr_d = load_kr_v9()
    us_f, us_i, us_c, us_d = load_us_v9()
    curves, wf_data, stats = {}, {}, {}

    for key, frames, idx_c, cash_etf, def_etfs, bc, sc in (
        ("KR_Top200", kr_f, kr_i, kr_c, kr_d, 0.00065, 0.00265),
        ("US_BlueChip65", us_f, us_i, us_c, us_d, 0.0005, 0.0005),
    ):
        mkt = compute_market_v9(frames, idx_c, cash_etf, def_etfs)
        slopes = compute_slope_series(idx_c, mkt["all_idx"])
        idx, pm, arr = slice_v9(frames, mkt, "2016-01-01", None)
        pos = mkt["all_idx"].get_indexer(idx)

        eq7, m7, _, _ = _sim_v7_exact(idx, pm, arr, bc, sc)
        eq8, m8, _, _ = sim_v9b(idx, pm, None, arr, bc, sc, 0.0005, dm_all_idx_pos=pos, use_cash_park=True, slope_mult=1.0)
        eq9, m9, _, _ = sim_v9b(
            idx, pm, slopes[20], arr, bc, sc, 0.0005,
            dm_all_idx_pos=pos, use_cash_park=True, slope_mult=0.25,
            base_risk=0.024, max_w=0.15,
        )
        bench = idx_c.reindex(idx, method="ffill").dropna()
        curves[key] = {"bench": bench, "v7": eq7, "v8": eq8, "v9": eq9}
        stats[key] = (m7, m8, m9)

        sh7, sh8, sh9 = [], [], []
        for _, ws, we in WF_WINDOWS:
            iw, pw, aw = slice_v9(frames, mkt, ws, we)
            if len(iw) < 100:
                continue
            posw = mkt["all_idx"].get_indexer(iw)
            _, mw7, _, _ = _sim_v7_exact(iw, pw, aw, bc, sc)
            _, mw8, _, _ = sim_v9b(iw, pw, None, aw, bc, sc, 0.0005, dm_all_idx_pos=posw, use_cash_park=True, slope_mult=1.0)
            _, mw9, _, _ = sim_v9b(
                iw, pw, slopes[20], aw, bc, sc, 0.0005,
                dm_all_idx_pos=posw, use_cash_park=True, slope_mult=0.25,
                base_risk=0.024, max_w=0.15,
            )
            sh7.append(mw7["Sharpe"])
            sh8.append(mw8["Sharpe"])
            sh9.append(mw9["Sharpe"])
        wf_data[key] = {"v7": sh7, "v8": sh8, "v9": sh9}

    make_comparison_chart(stats["KR_Top200"][1], stats["KR_Top200"][2], stats["US_BlueChip65"][1], stats["US_BlueChip65"][2], stats["KR_Top200"][0], stats["US_BlueChip65"][0])
    make_equity_chart(curves)
    make_walkforward_chart(wf_data)
    print("Saved v9 charts:", sorted(p.name for p in IMG.glob("v9_*.png")))


if __name__ == "__main__":
    main()
