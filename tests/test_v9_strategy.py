from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

import dashboard
import settings
import strategy


def _steady_bench(n_days: int = 240, daily_ret: float = 0.001, tail_rets: np.ndarray | None = None) -> pd.Series:
    n_tail = len(tail_rets) if tail_rets is not None else 0
    idx = pd.bdate_range("2020-01-01", periods=n_days + n_tail)
    r = np.full(n_days - 1, daily_ret, dtype=float)
    if tail_rets is not None:
        r = np.concatenate([r, tail_rets])
    close = np.empty(len(idx), dtype=float)
    close[0] = 100.0
    close[1:] = 100.0 * np.cumprod(1.0 + r)
    return pd.Series(close, index=idx)


def _slope_down_above_sma200_series(recover_above_50: bool) -> pd.Series:
    # 초기 100일(130) -> 120일(95) -> 최근 45일 반등(112) 후 마감가 조정
    # 200일선에는 과거 130 구간이 빠지며 하락 중(sma200[-1] < sma200[-21])이고 종가는 200일선 위 유지
    tail = np.full(10, 114.0 if recover_above_50 else 107.0)
    arr = np.concatenate([
        np.full(100, 130.0),
        np.full(120, 95.0),
        np.full(35, 112.0),
        tail,
    ])
    return pd.Series(arr, index=pd.bdate_range("2020-01-01", periods=len(arr)))


def test_market_regime_v9_six_states():
    # 1. ON: 200일선 위 + 50일선 위 + SMA200 상승 + VolRatio <= 1.50
    up = _steady_bench(240, daily_ret=0.001)
    r_on = strategy.market_regime(up)
    assert r_on["mkt_on"] is True
    assert r_on["above50"] is True
    assert r_on["sma200_rising"] is True
    assert r_on["sma200_slope_down"] is False
    assert r_on["label"] == "ON"
    assert r_on["regime_scale"] == pytest.approx(r_on["vol_scale"])

    # 2. SLOPE(x0.25): 200일선·50일선 위지만 SMA200이 20일 전보다 하락
    s_sl = _slope_down_above_sma200_series(recover_above_50=True)
    r_sl = strategy.market_regime(s_sl, vol_ratio_max=None)
    assert r_sl["mkt_on"] is True
    assert r_sl["above50"] is True
    assert r_sl["sma200_rising"] is False
    assert r_sl["sma200_slope_down"] is True
    assert r_sl["label"] == "SLOPE(x0.25)"
    assert r_sl["regime_scale"] == pytest.approx(r_sl["vol_scale"] * 0.25)

    # 3. YELLOW+SLOPE(x0.12): 200일선 위지만 50일선 아래 + SMA200 20일 기울기 하락
    s_ys = _slope_down_above_sma200_series(recover_above_50=False)
    r_ys = strategy.market_regime(s_ys, vol_ratio_max=None)
    assert r_ys["mkt_on"] is True
    assert r_ys["above50"] is False
    assert r_ys["sma200_rising"] is False
    assert r_ys["sma200_slope_down"] is True
    assert r_ys["yellow_light"] is True
    assert r_ys["label"] == "YELLOW+SLOPE(x0.12)"
    assert r_ys["regime_scale"] == pytest.approx(r_ys["vol_scale"] * 0.50 * 0.25)

    # 4. YELLOW(x0.50): 200일선 위 & 상승, 50일선 아래
    mild_pull = np.array([-0.0022] * 35)
    yellow_s = _steady_bench(220, daily_ret=0.0012, tail_rets=mild_pull)
    r_yel = strategy.market_regime(yellow_s)
    assert r_yel["mkt_on"] is True
    assert r_yel["above50"] is False
    assert r_yel["sma200_rising"] is True
    assert r_yel["sma200_slope_down"] is False
    assert r_yel["label"] == "YELLOW(x0.50)"
    assert r_yel["regime_scale"] == pytest.approx(r_yel["vol_scale"] * 0.50)

    # 5. v8 호환 모드(sma200_slope_window=None): SLOPE 비활성 시 ON 복원
    r_v8 = strategy.market_regime(s_sl, vol_ratio_max=None, sma200_slope_window=None)
    assert r_v8["sma200_slope_down"] is False
    assert r_v8["label"] == "ON"
    assert r_v8["regime_scale"] == pytest.approx(r_v8["vol_scale"])

    # 6. OFF: 200일선 아래
    bear = _steady_bench(240, daily_ret=-0.0015)
    r_off = strategy.market_regime(bear)
    assert r_off["mkt_on"] is False
    assert r_off["label"] == "OFF"
    assert r_off["regime_scale"] == 0.0


@pytest.mark.parametrize("t", [60, 180, 220, 350, 500])
def test_market_regime_v9_no_lookahead_future_shock(random_walk, t):
    close = random_walk["Close"].copy()
    base = strategy.market_regime(close.iloc[: t + 1], sma200_slope_window=20, sma200_slope_mult=0.25)

    shocked = close.copy()
    if t + 1 < len(shocked):
        shocked.iloc[t + 1 :] *= 0.2
    alt = strategy.market_regime(shocked.iloc[: t + 1], sma200_slope_window=20, sma200_slope_mult=0.25)
    assert base == alt


def test_check_entry_pullback_v9_alias():
    row = pd.Series({"PULLBACK_V7": True, "PULLBACK_V6": True, "BUY": True, "TREND": True, "WOK": True})
    assert strategy.check_entry(row, mkt_on=True, entry_mode="pullback_v9", vol_brake=False) == (True, "신규매수")
    assert strategy.check_entry(row, mkt_on=True, entry_mode="pullback_v9", vol_brake=True) == (False, "매수신호(변동성 브레이크)")
    assert strategy.check_entry(row, mkt_on=False, entry_mode="pullback_v9", vol_brake=False) == (False, "매수신호(시장필터 OFF)")


def test_v9_settings_defaults_invariants_and_validation(tmp_path):
    cfg = settings.load()
    # 절대 불변 운영 안전장치
    assert cfg["mode"] == "paper"
    assert cfg["live"]["enabled"] is False
    assert cfg["limits"] == {
        "max_order_krw": 1_000_000,
        "max_daily_buy_krw": 3_000_000,
        "daily_loss_stop_pct": 3.0,
        "max_drawdown_stop_pct": 15.0,
        "buy_price_buffer_pct": 0.003,
    }
    st = cfg["strategy"]
    assert st["target_risk"] == pytest.approx(0.024)
    assert st["max_pos_weight"] == pytest.approx(0.15)
    assert st["sma200_slope_window"] == 20
    assert st["sma200_slope_mult"] == pytest.approx(0.25)
    assert st["vol_ratio_brake"] == pytest.approx(1.50)
    assert st["yellow_light_mult"] == pytest.approx(0.50)

    for bad_st in (
        {"sma200_slope_window": 0},
        {"sma200_slope_window": -5},
        {"sma200_slope_mult": -0.1},
        {"sma200_slope_mult": 1.2},
    ):
        p = tmp_path / "bad_v9.json"
        p.write_text(json.dumps({"mode": "paper", "strategy": bad_st}), encoding="utf-8")
        with pytest.raises(ValueError):
            settings.load(p)


def test_dashboard_renders_v9_slope_labels(tmp_path):
    idx = pd.to_datetime(["2026-11-10", "2026-11-11"])
    k200 = pd.Series([35000.0, 35200.0], index=idx)
    state = {
        "capital0": 10_000_000,
        "cash": 200_000,
        "cash_park": {"code": "153130", "qty": 60, "cost": 6_000_000.0, "last_price": 100_000.0, "trades": 1},
        "equity_log": [{"date": "2026-11-10", "equity": 10_000_000}, {"date": "2026-11-11", "equity": 10_100_000}],
        "positions": {},
        "pending": [],
        "history": [],
    }
    for lbl in ("SLOPE(x0.25)", "YELLOW+SLOPE(x0.12)"):
        snap = {
            "asof": "2026-11-11",
            "mkt_on": True,
            "regime_label": lbl,
            "cash_park_code": "153130",
            "cash_park_qty": 60,
            "cash_park_val": 6_000_000,
            "last_run": "2026-11-11 16:10",
            "rows": [],
        }
        out = dashboard.build(state, snap, k200, tmp_path)
        page = out.read_text(encoding="utf-8")
        assert lbl in page
        assert "v9 (" in page
        assert "ON · 매수 가능" in page
