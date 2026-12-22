r"""v9 매매전략 시각 설명서 생성기

생성 파일:
  - docs/img/v9_strategy_blueprint.png (5단계 매매 루프 + 6-State 레짐 + 3가지 리스크 프로필)
  - docs/img/v9_trade_anatomy.png (실제 종목 가격·SMA5/50/200·StochRSI·IBS·VOL_SPIKE_DN·매수/매도 해부도)
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.font_manager as fm
import matplotlib.patches as mpatches
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import strategy

HERE = Path(__file__).parent
IMG = HERE / "docs" / "img"
IMG.mkdir(parents=True, exist_ok=True)


def _pick_font() -> str:
    avail = {f.name for f in fm.fontManager.ttflist}
    for name in ("Malgun Gothic", "Apple SD Gothic Neo", "AppleGothic", "Nanum Gothic", "NanumGothic"):
        if name in avail:
            return name
    return "DejaVu Sans"


FONT = _pick_font()
plt.rcParams.update({
    "font.family": FONT,
    "axes.unicode_minus": False,
})

BG = "#fcfcfb"
CARD = "#f4f5f7"
BORDER = "#d8dce3"
INK = "#111827"
INK2 = "#4b5563"
MUTED = "#6b7280"
BLUE = "#2a78d6"
BLUE_LT = "#e8f1fc"
GREEN = "#15803d"
GREEN_LT = "#e8f7ee"
AMBER = "#b45309"
AMBER_LT = "#fef3c7"
ORANGE = "#d95f24"
ORANGE_LT = "#fdeee6"
RED = "#b91c1c"
RED_LT = "#fee2e2"


def _box(ax, x, y, w, h, fc, ec, title, lines, title_color=INK, lw=1.4, header_h=0.055, badge=None, badge_fc=BLUE):
    patch = FancyBboxPatch(
        (x, y), w, h,
        boxstyle="round,pad=0.008,rounding_size=0.016",
        facecolor=fc, edgecolor=ec, linewidth=lw, zorder=2,
    )
    ax.add_patch(patch)
    if badge:
        bp = FancyBboxPatch(
            (x + 0.012, y + h - 0.042), 0.072, 0.030,
            boxstyle="round,pad=0.002,rounding_size=0.008",
            facecolor=badge_fc, edgecolor="none", zorder=3,
        )
        ax.add_patch(bp)
        ax.text(x + 0.048, y + h - 0.027, badge, ha="center", va="center", fontsize=8.3, color="#ffffff", fontweight="bold", zorder=4)
        ax.text(x + 0.095, y + h - 0.027, title, ha="left", va="center", fontsize=11.0, color=title_color, fontweight="bold", zorder=4)
    else:
        ax.text(x + 0.016, y + h - 0.028, title, ha="left", va="center", fontsize=11.0, color=title_color, fontweight="bold", zorder=4)
    ax.plot([x + 0.012, x + w - 0.012], [y + h - header_h, y + h - header_h], color=ec, lw=0.9, zorder=3)
    top_y = y + h - header_h - 0.022
    step = (h - header_h - 0.030) / max(len(lines), 1)
    for k, line in enumerate(lines):
        ax.text(x + 0.016, top_y - k * step, line, ha="left", va="center", fontsize=8.9, color=INK2, zorder=4)


def _arrow(ax, x1, y1, x2, y2, color=MUTED, lw=1.6):
    arr = FancyArrowPatch(
        (x1, y1), (x2, y2),
        arrowstyle="-|>,head_length=7,head_width=4.5",
        color=color, linewidth=lw, zorder=5,
    )
    ax.add_patch(arr)


def make_blueprint():
    fig, ax = plt.subplots(figsize=(15.0, 9.2), facecolor=BG)
    ax.set_facecolor(BG)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    # Header
    ax.text(0.025, 0.955, "v9 최종 완성본 매매전략 설계도 — 매일 장 마감 후 1회 실행 루프", fontsize=18.5, fontweight="bold", color=INK, va="center")
    ax.text(0.025, 0.916, "정배열 우량주의 단기 눌림목만 저점 매수 · 시장 6-State 레짐으로 비중 자동 조절 · 수익은 길게, 손실은 짧게 · 유휴현금은 단기채 파킹", fontsize=10.5, color=INK2, va="center")

    # Top Row: Steps 1 -> 2 -> 3
    _box(
        ax, 0.025, 0.59, 0.285, 0.275, "#ffffff", BORDER, "유니버스 · 추세 필터",
        [
            "• KR: 시총 상위 200 (1년 CB 발행사 제외)",
            "• US: 11개 섹터 대형 우량주 65종목",
            "• 장기 정배열 필수:",
            "    Close > SMA200  AND  SMA50 > SMA200",
            "• 투매 폭탄 제외 (~VOL_SPIKE_DN):",
            "    하락 + 거래량 > 2.5 × 20일 평균 시 스킵",
        ],
        badge="STEP 1", badge_fc=BLUE,
    )
    _arrow(ax, 0.318, 0.728, 0.352, 0.728, BLUE, 2.0)

    _box(
        ax, 0.358, 0.59, 0.285, 0.275, BLUE_LT, "#9bc1ee", "매수 신호 · 추세 순위",
        [
            "• 단기 과매도 눌림목 (OR 조건):",
            "    ① StochRSI(14,14,3,3) < 15",
            "    ② IBS < 0.20  AND  Close < SMA5",
            "• 매수 후보가 빈 슬롯보다 많으면:",
            "    Clenow90(90일 회귀기울기 × R²) 높은 순",
            "• 미래 데이터 0%: T일 종가 판정 → T+1 시가 체결",
        ],
        title_color="#174c8f", badge="STEP 2", badge_fc=BLUE,
    )
    _arrow(ax, 0.651, 0.728, 0.685, 0.728, BLUE, 2.0)

    _box(
        ax, 0.691, 0.59, 0.284, 0.275, "#ffffff", BORDER, "역변동성 사이징 · 현금파킹",
        [
            "• 주문금액 = 자산 × 목표리스크 × 레짐배율",
            "                 ÷ max(종목 VOL20, 0.10)",
            "• 단건 상한: 기본 15% (최대 10종목 보유)",
            "• 남는 유휴현금 자동 파킹 (2% 버퍼·5% 데드밴드):",
            "    KR: 153130 (단기채)  /  US: BIL (초단기국채)",
            "• 주식 매수 시 단기채 필요분만 시가 선매도",
        ],
        badge="STEP 4", badge_fc=GREEN,
    )

    # Middle Band: STEP 3 — 6-State Market Regime Engine
    reg_bg = FancyBboxPatch((0.025, 0.315), 0.95, 0.215, boxstyle="round,pad=0.008,rounding_size=0.016", facecolor=CARD, edgecolor=BORDER, lw=1.4, zorder=1)
    ax.add_patch(reg_bg)
    bp3 = FancyBboxPatch((0.037, 0.486), 0.072, 0.030, boxstyle="round,pad=0.002,rounding_size=0.008", facecolor=ORANGE, edgecolor="none", zorder=3)
    ax.add_patch(bp3)
    ax.text(0.073, 0.501, "STEP 3", ha="center", va="center", fontsize=8.3, color="#ffffff", fontweight="bold", zorder=4)
    ax.text(0.120, 0.501, "6-State 시장 레짐 판정기 (벤치마크: KR KODEX 200 / US SPY) × 변동성 타게팅(0.16 / VOL20, 범위 0.35~1.25x)", ha="left", va="center", fontsize=11.0, color=INK, fontweight="bold", zorder=4)

    states = [
        ("ON", "1.00x", "200일선 위\n50일선 위\nSMA200 상승", GREEN_LT, "#86efac", GREEN),
        ("YELLOW", "0.50x", "200일선 위\n50일선 아래\n중기 조정장", AMBER_LT, "#fcd34d", AMBER),
        ("SLOPE", "0.25x", "200일선 위\nSMA200 20일\n기울기 하락", ORANGE_LT, "#fdba74", ORANGE),
        ("YELLOW+SLOPE", "0.125x", "50일선 아래\n+ SMA200 하락\n이중 감속", "#ffedd5", "#fb923c", "#c2410c"),
        ("BRAKE", "0.00x", "Vol20/Vol60\n> 1.50 급등\n신규매수 정지", RED_LT, "#fca5a5", RED),
        ("OFF", "0.00x", "종가 ≤ 200일선\n하락장 전환\n100% 단기채", "#f3f4f6", "#d1d5db", "#374151"),
    ]
    sw = 0.145
    gap = 0.011
    sx0 = 0.037
    for k, (st_lbl, mult, desc, sfc, sec, stc) in enumerate(states):
        sx = sx0 + k * (sw + gap)
        p = FancyBboxPatch((sx, 0.335), sw, 0.132, boxstyle="round,pad=0.004,rounding_size=0.012", facecolor=sfc, edgecolor=sec, lw=1.3, zorder=3)
        ax.add_patch(p)
        ax.text(sx + sw / 2, 0.440, st_lbl, ha="center", va="center", fontsize=8.8 if len(st_lbl) > 8 else 9.8, fontweight="bold", color=stc, zorder=4)
        ax.text(sx + sw / 2, 0.408, mult, ha="center", va="center", fontsize=12.0, fontweight="bold", color=INK, zorder=4)
        ax.text(sx + sw / 2, 0.365, desc, ha="center", va="center", fontsize=7.9, color=INK2, linespacing=1.28, zorder=4)

    # Arrows connecting middle band
    _arrow(ax, 0.50, 0.585, 0.50, 0.538, ORANGE, 1.8)
    _arrow(ax, 0.833, 0.538, 0.833, 0.585, GREEN, 1.8)

    # Bottom Row: STEP 5 Exit Rules + Risk Profiles Table
    _box(
        ax, 0.025, 0.045, 0.460, 0.220, "#ffffff", BORDER, "비대칭 청산 규칙 (E3_atr) — 손실은 짧게, 수익은 길게",
        [
            "• [이익 중] 종가가 MA20 위에 안착한 뒤 → MA20 종가 이탈 시 익절 (추세 끝까지 보유)",
            "• [손실 중] 다음 중 하나라도 먼저 닿으면 다음 날 시가 즉시 손절:",
            "      ① 종가 < 진입가 - 2.5 × ATR(14)   (변동성 기반 하단 차단)",
            "      ② 종가 < SMA200   (장기 추세 훼손 즉시 탈출)",
            "• 안전장치: 일 손실 -3% / 고점 대비 -15% 도달 시 KILL_SWITCH 자동 생성 (mock/live)",
        ],
        badge="STEP 5", badge_fc="#374151",
    )

    # Risk Profiles Card
    prof_bg = FancyBboxPatch((0.515, 0.045), 0.460, 0.220, boxstyle="round,pad=0.008,rounding_size=0.016", facecolor="#ffffff", edgecolor=BLUE, lw=1.6, zorder=2)
    ax.add_patch(prof_bg)
    ax.text(0.533, 0.236, "v9 리스크 예산 3단계 프로필 (config.json 2줄로 즉시 전환)", ha="left", va="center", fontsize=11.0, fontweight="bold", color=INK, zorder=4)
    ax.plot([0.527, 0.963], [0.212, 0.212], color=BORDER, lw=0.9, zorder=3)

    headers = ["프로필 (위험/상한)", "KR CAGR / MDD", "US CAGR / MDD", "핵심 특징"]
    cols_x = [0.530, 0.663, 0.772, 0.878]
    for cx, h in zip(cols_x, headers):
        ax.text(cx, 0.194, h, ha="left", va="center", fontsize=8.3, fontweight="bold", color=MUTED, zorder=4)

    rows = [
        ("보수형 (1.8% / 11%)", "9.24% / -7.7%", "11.95% / -11.8%", "BB5d95 -14.4%", False),
        ("기본 균형 (2.4% / 15%)", "11.68% / -10.2%", "14.42% / -13.4%", "★ SPY 초과·안정", True),
        ("공격수익 (2.8% / 18%)", "13.15% / -11.9%", "15.62% / -13.2%", "고수익·MDD<15%", False),
    ]
    for r_idx, (p_lbl, kr_s, us_s, note, is_def) in enumerate(rows):
        ry = 0.160 - r_idx * 0.036
        if is_def:
            hl = FancyBboxPatch((0.523, ry - 0.015), 0.444, 0.030, boxstyle="round,pad=0.002,rounding_size=0.006", facecolor=BLUE_LT, edgecolor="#9bc1ee", lw=0.9, zorder=2.5)
            ax.add_patch(hl)
        for cx, txt in zip(cols_x, (p_lbl, kr_s, us_s, note)):
            ax.text(cx, ry, txt, ha="left", va="center", fontsize=8.2, fontweight="bold" if is_def else "normal", color="#174c8f" if is_def else INK, zorder=4)

    ax.text(0.530, 0.056, "※ 참고: mock/live 모드는 config.json limits.max_order_krw(100만 원) 한도로 별도 보호됨", ha="left", va="center", fontsize=7.6, color=MUTED, zorder=4)

    fig.tight_layout(pad=0.4)
    fig.savefig(IMG / "v9_strategy_blueprint.png", dpi=150, facecolor=BG)
    plt.close(fig)


def make_trade_anatomy():
    """실제 대표 종목(삼성전자 005930 또는 SK하이닉스 000660 2023~2024 / MSFT)에 v9 매수·청산 해부."""
    # Prefer NVDA or MSFT or 005930 — pick a crystal-clear chart with both wins & a stop-out
    candidates = [
        ("US", "MSFT", "Microsoft (MSFT)", "2023-01-01", "2024-06-30", 0.0005, 0.0005, "$"),
        ("KR", "005930", "삼성전자 (005930)", "2023-01-01", "2024-06-30", 0.00065, 0.00265, "원"),
    ]
    chosen = None
    for mkt, code, label, s, e, bc, sc, cur in candidates:
        p = HERE / ("data_us" if mkt == "US" else "data") / f"{code}.csv"
        if not p.exists():
            continue
        df = pd.read_csv(p, index_col=0, parse_dates=True)[["Open", "High", "Low", "Close", "Volume"]].sort_index()
        f = strategy.prep(df)
        sub = f[(f.index >= s) & (f.index <= e)].copy()
        if len(sub) < 200:
            continue
        # Simulate exact single-stock v9 entries & E3_atr exits
        pos = None
        trades = []
        for i in range(1, len(sub)):
            j = i - 1
            row_j = sub.iloc[j]
            row_i = sub.iloc[i]
            dt_i = sub.index[i]
            if pos is not None:
                c_prev = float(row_j["Close"])
                ma20_p = float(row_j["MA20"]) if pd.notna(row_j["MA20"]) else np.nan
                sma200_p = float(row_j["SMA200"]) if pd.notna(row_j["SMA200"]) else np.nan
                pos["above20"] = pos["above20"] or (np.isfinite(ma20_p) and c_prev > ma20_p)
                in_profit = c_prev * (1.0 - sc) > pos["entry_px"] * (1.0 + bc)
                reason = ""
                if in_profit:
                    if pos["above20"] and np.isfinite(ma20_p) and c_prev < ma20_p:
                        reason = "이익: MA20 이탈"
                else:
                    if pos["entry_atr"] > 0 and c_prev < pos["entry_px"] - 2.5 * pos["entry_atr"]:
                        reason = "손절: -2.5ATR"
                    elif np.isfinite(sma200_p) and c_prev < sma200_p:
                        reason = "손절: SMA200"
                if reason:
                    exit_px = float(row_i["Open"])
                    ret = (exit_px * (1.0 - sc)) / (pos["entry_px"] * (1.0 + bc)) - 1.0
                    trades.append({**pos, "exit_dt": dt_i, "exit_px": exit_px, "ret": ret, "reason": reason})
                    pos = None
                    continue
            if pos is None and bool(row_j["PULLBACK_V7"]):
                entry_px = float(row_i["Open"])
                trig = "StochRSI<15" if (pd.notna(row_j["STOCH_RSI"]) and float(row_j["STOCH_RSI"]) < 15.0) else "IBS<0.20"
                pos = {
                    "entry_dt": dt_i,
                    "entry_px": entry_px,
                    "entry_atr": float(row_j["ATR14"]) if pd.notna(row_j["ATR14"]) else 0.0,
                    "above20": False,
                    "trig": trig,
                }
        if len(trades) >= 3:
            chosen = (label, cur, sub, trades)
            break

    label, cur, sub, trades = chosen
    fig, (a1, a2, a3) = plt.subplots(3, 1, figsize=(13.6, 8.8), sharex=True, gridspec_kw={"height_ratios": [2.4, 1.0, 0.9]}, facecolor=BG)
    for ax in (a1, a2, a3):
        ax.set_facecolor(BG)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_color(BORDER)
        ax.spines["bottom"].set_color(BORDER)
        ax.grid(True, color="#e6e9ef", lw=0.7)

    # Panel 1: Price + SMAs + Trades + -2.5ATR Stop Line
    a1.plot(sub.index, sub["Close"], color=INK, lw=1.6, label="종가", zorder=3)
    a1.plot(sub.index, sub["MA20"], color=BLUE, lw=1.1, ls="--", alpha=0.85, label="MA20 (익절 추적선)")
    a1.plot(sub.index, sub["SMA50"], color=ORANGE, lw=1.2, alpha=0.85, label="SMA50 (중기 추세)")
    a1.plot(sub.index, sub["SMA200"], color="#6b7280", lw=1.4, label="SMA200 (장기 추세선)")

    last_annot_dt = None
    cluster_idx = 0
    for idx_t, t in enumerate(trades):
        is_win = t["ret"] >= 0
        span_c = GREEN if is_win else RED
        a1.axvspan(t["entry_dt"], t["exit_dt"], color=span_c, alpha=0.08, lw=0, zorder=1)
        # Draw entry -2.5ATR stop floor
        if t["entry_atr"] > 0:
            stop_px = t["entry_px"] - 2.5 * t["entry_atr"]
            a1.plot([t["entry_dt"], t["exit_dt"]], [stop_px, stop_px], color=RED, lw=1.1, ls=":", alpha=0.8, zorder=2)
        a1.scatter([t["entry_dt"]], [t["entry_px"]], marker="^", s=95, color=BLUE, edgecolor="#ffffff", lw=1.2, zorder=5)
        a1.scatter([t["exit_dt"]], [t["exit_px"]], marker="v", s=95, color=GREEN if is_win else RED, edgecolor="#ffffff", lw=1.2, zorder=5)
        if last_annot_dt is not None and (t["exit_dt"] - last_annot_dt).days < 28:
            cluster_idx += 1
        else:
            cluster_idx = 0
        last_annot_dt = t["exit_dt"]
        if cluster_idx >= 1 and abs(t["ret"]) < 0.03:
            continue
        dy = (16 if is_win else -28) if cluster_idx == 0 else (-36 if is_win else -46)
        dx = 0 if cluster_idx == 0 else (24 if cluster_idx % 2 == 1 else -24)
        a1.annotate(
            f"{t['ret']*100:+.1f}%\n({t['reason']})",
            xy=(t["exit_dt"], t["exit_px"]),
            xytext=(dx, dy),
            textcoords="offset points",
            ha="center", fontsize=7.6, fontweight="bold",
            color=GREEN if is_win else RED,
            bbox=dict(boxstyle="round,pad=0.22", fc="#ffffff", ec=span_c, lw=0.8, alpha=0.94),
            arrowprops=dict(arrowstyle="-", color=span_c, lw=0.7, alpha=0.6) if cluster_idx > 0 else None,
            zorder=6,
        )

    # VOL_SPIKE_DN warning markers on price chart
    dn_spikes = sub[sub["VOL_SPIKE_DN"]]
    if len(dn_spikes):
        a1.scatter(dn_spikes.index, dn_spikes["High"] * 1.018, marker="x", s=45, color=RED, lw=1.4, label="VOL_SPIKE_DN (매수 회피)", zorder=5)

    a1.scatter([], [], marker="^", color=BLUE, s=70, label="진입 (T+1 시가)")
    a1.scatter([], [], marker="v", color=GREEN, s=70, label="익절 청산")
    a1.scatter([], [], marker="v", color=RED, s=70, label="손절 청산")
    a1.plot([], [], color=RED, lw=1.1, ls=":", label="진입가 -2.5×ATR 손절선")
    a1.set_ylabel(f"주가 ({cur})", fontsize=9.8, color=INK2)
    a1.legend(loc="upper left", ncol=3, frameon=True, facecolor="#ffffff", edgecolor=BORDER, fontsize=8.0)
    win_cnt = sum(1 for t in trades if t["ret"] > 0)
    avg_ret = 100.0 * float(np.mean([t["ret"] for t in trades]))
    a1.set_title(
        f"v9 실제 매매 해부도 — {label} ({sub.index[0]:%Y-%m} ~ {sub.index[-1]:%Y-%m})",
        loc="left", fontsize=14.2, fontweight="bold", color=INK, pad=18,
    )
    a1.text(0, 1.02, f"단일 종목 v9 신호 재현: 청산 {len(trades)}건 · 승률 {100*win_cnt/len(trades):.0f}% · 거래당 평균 {avg_ret:+.2f}%  (실전은 65~200종목 중 Clenow90 상위만 매수)", transform=a1.transAxes, fontsize=9.3, color=INK2, va="bottom")

    # Panel 2: StochRSI
    a2.plot(sub.index, sub["STOCH_RSI"], color=BLUE, lw=1.3, label="StochRSI (14,14,3,3)")
    a2.axhspan(0, 15, color=BLUE, alpha=0.12, lw=0)
    a2.axhline(15, color=BLUE, lw=1.0, ls="--")
    a2.text(sub.index[4], 7.5, "과매도 매수 구간 (< 15)", fontsize=8.2, color=BLUE, va="center", fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.16", fc="#ffffff", ec="none", alpha=0.85))
    for t in trades:
        a2.axvline(t["entry_dt"], color=BLUE, lw=0.7, ls=":", alpha=0.5)
    a2.set_ylim(-2, 105)
    a2.set_yticks([0, 15, 50, 80, 100])
    a2.set_ylabel("StochRSI", fontsize=9.6, color=INK2)
    a2.legend(loc="upper right", frameon=False, fontsize=8.5)

    # Panel 3: IBS
    a3.plot(sub.index, sub["IBS"], color=ORANGE, lw=1.1, label="IBS = (종가 - 저가) / (고가 - 저가)")
    a3.axhspan(0, 0.20, color=ORANGE, alpha=0.14, lw=0)
    a3.axhline(0.20, color=ORANGE, lw=1.0, ls="--")
    a3.text(sub.index[4], 0.10, "장중 투매 매수 구간 (< 0.20 & 종가 < SMA5)", fontsize=8.2, color=AMBER, va="center", fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.16", fc="#ffffff", ec="none", alpha=0.85))
    for t in trades:
        a3.axvline(t["entry_dt"], color=BLUE, lw=0.7, ls=":", alpha=0.5)
    a3.set_ylim(-0.04, 1.04)
    a3.set_yticks([0.0, 0.2, 0.5, 0.8, 1.0])
    a3.set_ylabel("IBS", fontsize=9.6, color=INK2)
    a3.legend(loc="upper right", frameon=False, fontsize=8.5)
    a3.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))

    fig.tight_layout(h_pad=0.9)
    fig.savefig(IMG / "v9_trade_anatomy.png", dpi=150, facecolor=BG)
    plt.close(fig)


def main():
    make_blueprint()
    make_trade_anatomy()
    print("Saved strategy visuals:", ["v9_strategy_blueprint.png", "v9_trade_anatomy.png"])


if __name__ == "__main__":
    main()
