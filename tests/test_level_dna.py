"""Numerical and timing contracts for the Level DNA research pipeline."""
import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from config import IST, LEVELS
from src.market_data import normalize
from src.level_dna import prepare_features, profile_levels, _setup_result
from src.control_comparison import generate_controls, rank_features, reaction_signatures
from src.detectors import benchmark, detect
from src import pipeline


def candles(count=75, start="2026-11-20 09:15", center=100):
    t = pd.date_range(start, periods=count, freq="5min", tz=IST)
    c = center + np.sin(np.arange(count) / 3) * 12
    return pd.DataFrame({"timestamp": t, "open": c - 1, "high": c + 3, "low": c - 3, "close": c})


def daily():
    t = pd.date_range("2026-10-01", "2026-11-20", freq="B", tz=IST)
    return pd.DataFrame({"timestamp": t, "open": 100., "high": 120., "low": 80., "close": 105.})


def test_closed_bars_and_ist_naive_input():
    raw = candles(4)
    actual = normalize(raw, as_of="2026-11-20 09:27")
    assert len(actual) == 2  # 09:25 candle still forming
    raw.timestamp = raw.timestamp.dt.tz_localize(None)
    pd.testing.assert_frame_equal(actual, normalize(raw, as_of="2026-11-20 09:27"))
    assert normalize(daily(), daily=True, as_of="2026-11-20 12:00").timestamp.iloc[-1].date() == date(2026, 11, 19)


def test_future_perturbation_cannot_change_past_features_or_detectors():
    raw = candles()
    modified = raw.copy()
    modified.loc[45:, ["open", "high", "low", "close"]] += 1000
    a = prepare_features(raw, daily())
    b = prepare_features(modified, daily())
    pd.testing.assert_frame_equal(a.iloc[:45], b.iloc[:45])
    prefix = prepare_features(raw.iloc[:45], daily())
    pd.testing.assert_frame_equal(prefix, a.iloc[:45])
    assert detect(prefix) == detect(b.iloc[:45])


def test_fractal_is_released_at_confirmation_not_pivot():
    raw = candles(20)
    raw.loc[6, "high"] = 150
    f = prepare_features(raw, daily())
    assert pd.isna(f.swing_high_3.iloc[6])
    assert f.swing_high_3.iloc[9] == 150
    assert f.swing_origin_high_3.iloc[9] == 6
    truncated = prepare_features(raw.iloc[:9], daily())
    assert 150 not in truncated.swing_high_3.dropna().tolist()


def test_daily_and_opening_range_release_times_and_stale_daily():
    raw = candles(10)
    d = daily()
    d.loc[d.index[-1], ["high", "low", "close"]] = [999, 1, 888]
    f = prepare_features(raw, d)
    assert (f.pdh == 120).all()  # today's daily bar never joined
    assert f.or15_high.iloc[:2].isna().all()
    assert f.or15_high.iloc[2] == raw.high.iloc[:3].max()
    assert f.or5_high.iloc[0] == raw.high.iloc[0]
    stale = prepare_features(candles(10, start="2026-12-22 09:15"), d)
    assert stale.pdh.isna().all()
    partial = prepare_features(raw.iloc[1:], d)
    assert partial.or5_high.isna().all()


def test_reactions_censored_at_missing_bars_and_session_end():
    raw = candles(30)
    f = prepare_features(raw, daily(), {"zone_mode": "fixed", "fixed_tolerance": 2})
    _, events = profile_levels(f, [{"price": 100, "tag": "yellow"}])
    assert not events.empty
    assert events.loc[events.bar_index + 12 >= len(f), "return_pts_12"].isna().all()
    gap_raw = pd.concat([raw.iloc[:15], raw.iloc[16:]], ignore_index=True)
    gap = prepare_features(gap_raw, daily(), {"zone_mode": "fixed", "fixed_tolerance": 2})
    _, ge = profile_levels(gap, [{"price": 100}])
    crossing = ge.loc[(ge.bar_index < 15) & (ge.bar_index + 12 >= 15)]
    assert not crossing.empty
    assert crossing.return_pts_12.isna().all()


def test_directional_excursions_and_no_signal_bar_high_low_leak():
    raw = candles(20)
    raw.loc[:, ["open", "high", "low", "close"]] = [110., 111., 109., 110.]
    raw.loc[2, ["open", "high", "low", "close"]] = [105., 130., 99., 105.]
    raw.loc[3:5, ["open", "high", "low", "close"]] = [106., 112., 103., 108.]
    f = prepare_features(raw, daily(), {"zone_mode": "fixed", "fixed_tolerance": 2})
    _, events = profile_levels(f, [{"price": 100}])
    e = events.loc[events.bar_index == 2].iloc[0]
    assert e.approach_side == 1
    assert e.mfe_3 == 7  # excludes signal high 130
    assert e.mae_3 == 2
    assert e.return_pts_3 == 3
    assert e.bounce_3 == 1 and e.breakout_3 == 0


def test_setups_enter_next_open_and_ambiguous_bar_loses():
    stamps = np.arange(14, dtype=np.int64) * 300_000_000_000
    arrays = [np.full(14, 100.) for _ in range(4)] + [stamps]
    arrays[1][0] = 1000  # signal-bar high cannot win a trade
    arrays[1][1] = 105
    arrays[2][1] = 97
    assert _setup_result(0, 1, arrays, 2) == 0  # target and stop both touched
    arrays[2][1] = 99
    assert _setup_result(0, 1, arrays, 2) == 1
    assert np.isnan(_setup_result(3, 1, arrays, 2))


def test_controls_are_reproducible_disjoint_and_inside_range():
    a = generate_controls(LEVELS)
    assert a == generate_controls(LEVELS)
    assert len(set(x["price"] for x in a)) == 30
    for x in a:
        assert 25057 <= x["price"] <= 25876
        assert min(abs(x["price"] - m["price"]) for m in LEVELS) >= 15


def test_one_to_one_scoring_cannot_match_two_predictions_to_same_label():
    score = benchmark({"a": [100, 101]}, [{"price": 100}, {"price": 200}])["a"]
    assert score["precision"] == score["recall"] == 0.5
    assert len(score["matched"]) == 1 and score["missed"] == [200.]
    empty = benchmark({"empty": []}, [{"price": 100}])["empty"]
    assert empty["f1"] == 0 and empty["mae_to_nearest_manual"] is None


def test_ranking_has_effect_sizes_bh_and_zero_ratio_handling():
    a = pd.DataFrame({"price": [1, 2, 3], "score": [10, 11, 12], "bounce_rate_12": [1, 1, 1]})
    b = pd.DataFrame({"price": [4, 5, 6], "score": [0, 0, 0], "bounce_rate_12": [0, 0, 0]})
    r = rank_features(a, b)
    assert set(r.feature) == {"score", "bounce_rate_12"}
    assert r.discrimination.eq(1).all() and r.mean_ratio.isna().all()
    assert (r.q_value_bh >= r.p_value).all()
    assert r.set_index("feature").loc["bounce_rate_12", "feature_role"] == "future_outcome"


def test_reaction_comparison_excludes_forward_labels_censored_and_unresolved():
    events = pd.DataFrame({"independent": [True] * 9, "complete_12": [True] * 8 + [False],
        "bounce_12": [1, 1, 1, 0, 0, 0, 0, 0, 1], "breakout_12": [0, 0, 0, 1, 1, 1, 0, 0, 0],
        "atr_prior": range(9), "tolerance": range(9), "approach_side": [1] * 9,
        "upper_wick_body": range(9), "lower_wick_body": range(9), "time_bucket": ["opening"] * 9,
        "return_pts_12": range(9)})
    ranking = reaction_signatures(events)
    assert set(ranking.bounce_n) == {3} and set(ranking.breakout_n) == {3}
    assert "return_pts_12" not in ranking.feature.tolist()


def test_pipeline_produces_all_reports_and_preserves_previous_on_failure(tmp_path, monkeypatch):
    bars = candles(center=25400)
    d = daily()
    d.loc[:, ["open", "high", "low", "close"]] += 25300
    provenance = {key: {"rows": len(frame), "first": str(frame.timestamp.iloc[0]), "last": str(frame.timestamp.iloc[-1]), "source": "test"}
                  for key, frame in (("minutes", bars), ("days", d))}
    monkeypatch.setattr(pipeline, "load_data", lambda *a, **k: (bars, d, provenance))
    result = pipeline.run_research("2026-11-20", "2026-11-20", offline=True, output_dir=tmp_path)
    assert len(result["levels"]) == 13
    assert all((tmp_path / f).is_file() for f in pipeline.ARTIFACTS)
    assert len(pd.read_csv(tmp_path / "level_dna.csv")) == 13
    assert json.loads((tmp_path / "summary.json").read_text())["touch_events"] == result["touch_events"]
    original = (tmp_path / "summary.json").read_bytes()
    monkeypatch.setattr(pipeline, "write_charts", lambda *a: (_ for _ in ()).throw(RuntimeError("render failed")))
    with pytest.raises(RuntimeError, match="render failed"):
        pipeline.run_research("2026-11-20", "2026-11-20", offline=True, output_dir=tmp_path)
    assert (tmp_path / "summary.json").read_bytes() == original
    assert not pipeline.RUN_LOCK.locked()


def test_no_touch_range_still_has_csv_schema(tmp_path, monkeypatch):
    bars = candles(center=100)
    d = daily()
    provenance = {key: {"source": "test", "rows": len(frame), "first": str(frame.timestamp.iloc[0]), "last": str(frame.timestamp.iloc[-1])}
                  for key, frame in (("minutes", bars), ("days", d))}
    monkeypatch.setattr(pipeline, "load_data", lambda *a, **k: (bars, d, provenance))
    result = pipeline.run_research("2026-11-20", "2026-11-20", offline=True, output_dir=tmp_path)
    assert result["touch_events"] == 0
    assert "return_pts_12" in pd.read_csv(tmp_path / "touch_events.csv").columns


def test_page_and_report_routes_validate_inputs_and_allowlist(client, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "REPORTS_DIR", tmp_path)
    response = client.get("/?page=level_dna")
    assert response.status_code == 200 and b'id="page-level_dna"' in response.data
    assert client.get("/api/level-dna").json["result"] is None
    assert client.get("/api/level-dna/files/config.py").status_code == 404
    assert client.get("/api/level-dna/files/level_dna.csv").status_code == 404
    (tmp_path / "level_dna.csv").write_text("price,tag\n25274,yellow\n")
    download = client.get("/api/level-dna/files/level_dna.csv?download=1")
    assert download.status_code == 200 and "attachment" in download.headers["Content-Disposition"]
    for data in ({"start": "bad"}, {"options": {"fixed_tolerance": "NaN"}}, {"offline": "false"}, {"options": {"seed": 5}}):
        assert client.post("/api/level-dna/run", json=data).status_code == 400


def test_background_run_route_publishes_downloadable_reports(client, tmp_path, monkeypatch):
    import time
    bars, d = candles(35, center=25400), daily()
    provenance = {key: {"source": "test", "rows": len(frame), "first": str(frame.timestamp.iloc[0]), "last": str(frame.timestamp.iloc[-1])}
                  for key, frame in (("minutes", bars), ("days", d))}
    monkeypatch.setattr(pipeline, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(pipeline, "load_data", lambda *a, **k: (bars, d, provenance))
    started = client.post("/api/level-dna/run", json={"start": "2026-11-20", "end": "2026-11-20", "offline": True})
    assert started.status_code == 202
    job_id = started.json["job"]["id"]
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json["job"]
        if job["status"] != "running":
            break
        time.sleep(0.05)
    assert job["status"] == "done", job.get("error")
    assert client.get("/api/level-dna").json["result"]["metadata"]["instrument"] == "NSE_INDEX|Nifty 50"
    for name in pipeline.ARTIFACTS[:-1]:
        assert client.get(f"/api/level-dna/files/{name}").status_code == 200
    html = client.get("/api/level-dna/files/chart_levels_overlay.html")
    assert "sandbox allow-scripts" in html.headers["Content-Security-Policy"]
