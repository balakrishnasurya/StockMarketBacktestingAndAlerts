"""Actual option history: units, availability, missing legs, cache and access."""
from datetime import date, datetime

import pandas as pd
import pytest

from config import IST
from services import nifty_historical_oi as history


DAY = date(2026, 11, 18)
EXPIRY = "2026-11-19"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(history, "CACHE_FILE", tmp_path / "history.sqlite3")
    history._FAILURES.clear()
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 22, 12, 0, tzinfo=IST)
    monkeypatch.setattr(history, "datetime", Clock)
    monkeypatch.setattr(history.time, "sleep", lambda _: None)


def session(day=DAY):
    return pd.DataFrame({"timestamp": pd.date_range(f"{day} 09:15", periods=3, freq="5min", tz=IST),
        "open": [25800.] * 3, "high": [25810.] * 3, "low": [25790.] * 3,
        "close": [25800., 25805., 25810.]})


def provider(monkeypatch, *, expiry=EXPIRY, missing_put=False):
    calls = []
    expired = expiry < "2026-12-22"
    def request(path, params=None):
        calls.append((path, params))
        if path.endswith("/expiries"):
            return [expiry]
        if path.endswith("/contract"):
            return [{"expiry": expiry, "instrument_key": f"NSE_FO|{side}" + ("|19-11-2026" if expired else ""),
                     "strike_price": 25800, "instrument_type": side} for side in ("CE", "PE")]
        put = "%7CPE" in path
        rows = []
        for minute, call_oi, put_oi in [(18, 10, 30), (19, 11, 31), (20, 999, 1000)]:
            row = [f"{DAY}T09:{minute}:00+05:30", 80, 90, 70, 85, 123, (put_oi if put else call_oi) * 100000]
            if put and missing_put and minute == 19:
                row = row[:6]
            rows.append(row)
        return {"candles": rows}
    monkeypatch.setattr(history, "_request", request)
    return calls


def test_expired_candles_are_encoded_normalised_and_available_only_after_close(monkeypatch):
    calls = provider(monkeypatch)
    snapshots, expiry, warning = history.load_history(DAY, session())
    assert expiry == EXPIRY and not warning
    assert any("/expired-instruments/historical-candle/NSE_FO%7CCE%7C" in path for path, _ in calls)
    assert all("/1minute/2026-11-18/2026-11-18" in path for path, _ in calls if "historical-candle" in path)
    replay = history.ReplayOI("historical", snapshots, expiry=expiry)
    first = replay.chain_for_bar(session().timestamp.iloc[0])
    assert first["source_label"] == "Historical Upstox"
    assert first["as_of"] == "2026-11-18T09:20:00+05:30"
    assert first["rows"][0]["call_oi"] == 11
    assert first["rows"][0]["put_oi"] == 31
    assert first["rows"][0]["call_oi_chg"] == 1
    assert first["rows"][0]["call_ltp"] == 85
    assert first["premium_basis"] == "one_minute_close"
    assert first["totals_scope"] == "downloaded_strikes"
    assert first["spot"] == 25800  # only the completed 09:15 NIFTY candle
    second = replay.chain_for_bar(session().timestamp.iloc[1])
    assert second["rows"][0]["call_oi"] == 999
    assert second["spot"] == 25800  # never borrows the future 09:20 candle close
    assert replay.chain_for_bar(session().timestamp.iloc[2])["rows"] == []


def test_cache_is_reused_offline_and_never_writes_recording_archive(monkeypatch, tmp_path):
    calls = provider(monkeypatch)
    first = history.load_history(DAY, session())
    assert calls
    monkeypatch.setattr(history, "_request", lambda *a, **k: pytest.fail("cached history must not fetch"))
    assert history.load_history(DAY, session(), allow_network=False) == first
    assert list(tmp_path.iterdir()) == [history.CACHE_FILE]


def test_missing_oi_leg_is_unknown_and_not_zero_or_forward_filled(monkeypatch):
    provider(monkeypatch, missing_put=True)
    snapshots, expiry, _ = history.load_history(DAY, session())
    chain = history.ReplayOI("historical", snapshots).chain_for_bar(session().timestamp.iloc[0])
    row = chain["rows"][0]
    assert row["call_oi"] == 11 and row["put_oi"] is None
    assert row["put_oi_chg"] is None
    assert chain["pcr"] is None


def test_active_contract_uses_v3_with_explicit_expiry(monkeypatch):
    calls = provider(monkeypatch, expiry="2026-12-24")
    history.load_history(DAY, session(), expiry="2026-12-24")
    assert not any("expired-instruments" in path for path, _ in calls)
    assert any("/v3/historical-candle/NSE_FO%7CCE/minutes/1/" in path for path, _ in calls)


def test_expired_metadata_is_refetched_after_active_contract_expires(monkeypatch):
    with history._connect() as connection:
        connection.execute("INSERT INTO contracts VALUES (?,?,?,?,?)", (EXPIRY, "NSE_FO|old", 25800, "CE", 0))
    calls = provider(monkeypatch)
    history.load_history(DAY, session(), expiry=EXPIRY)
    assert any("expired-instruments/option/contract" in path for path, _ in calls)
    with history._connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM contracts WHERE expired=0").fetchone()[0] == 0


def test_recorded_live_priority_and_explicit_synthetic_do_not_fetch(monkeypatch):
    monkeypatch.setattr(history, "load_history", lambda *a, **k: pytest.fail("must not fetch"))
    saved = [{"time": "09:19", "captured_at": f"{DAY}T09:19:30+05:30", "chain": {"source": "recorded", "expiry": EXPIRY, "rows": [{"strike": 25800}]}}]
    recorded = history.resolve(DAY, session(), recorded=saved)
    assert recorded.source == "recorded" and recorded.label == "Recorded Live"
    assert recorded.chain_for_bar(session().timestamp.iloc[0])["rows"]
    assert not recorded.chain_for_bar(session().timestamp.iloc[1])["rows"]
    assert history.resolve(DAY, session(), source="synthetic", recorded=saved).label == "Synthetic"


def test_plus_failure_stays_real_unavailable_when_explicit_and_is_labelled_in_auto(monkeypatch):
    def denied(*a, **k):
        raise history.HistoryError("Upstox Plus access is required.")
    monkeypatch.setattr(history, "load_history", denied)
    explicit = history.resolve(DAY, session(), source="historical")
    assert explicit.source == "historical" and not explicit.snapshots
    assert "Plus" in explicit.message
    automatic = history.resolve(DAY, session(), source="auto")
    assert automatic.source == "synthetic"
    assert "Automatic selected Synthetic" in automatic.message
    assert "Plus" in automatic.message


def test_recorded_capture_at_next_bar_start_is_not_seen_early():
    recording = history.ReplayOI("recorded", [{"captured_at": f"{DAY}T09:20:00+05:30", "chain": {"rows": [{"strike": 25800}]}}])
    assert recording.chain_for_bar(session().timestamp.iloc[0])["rows"] == []
    assert recording.chain_for_bar(session().timestamp.iloc[1])["rows"]


@pytest.mark.parametrize("status,code,expected", [(401, "", "token"), (403, "UDAPI1149", "Plus")])
def test_http_errors_are_actionable_without_exposing_response_details(monkeypatch, status, code, expected):
    monkeypatch.setattr(history.config, "UPSTOX_ACCESS_TOKEN", "test-token")
    class Response:
        status_code = status
        def json(self):
            return {"status": "error", "errors": [{"errorCode": code, "message": "private-server-detail test-token"}]}
    monkeypatch.setattr(history.requests, "get", lambda *a, **k: Response())
    with pytest.raises(history.HistoryError) as caught:
        history._request("/v2/expired-instruments/expiries")
    assert expected in str(caught.value)
    assert "test-token" not in str(caught.value) and "private-server-detail" not in str(caught.value)


def test_candle_parser_preserves_genuine_zero_and_ignores_wrong_day_and_nonfinite():
    raw = [[f"{DAY}T09:15:00+05:30", 1, 1, 1, 0, 0, 0],
           [f"{DAY}T09:16:00+05:30", 1, 1, 1, 2, 0, float("nan")],
           ["2026-11-17T09:16:00+05:30", 1, 1, 1, 2, 0, 100000]]
    parsed = history._parse_candles(raw, DAY)
    assert len(parsed) == 2
    assert parsed[0]["oi"] == 0 and parsed[0]["close"] == 0
    assert parsed[1]["oi"] is None


def test_invalid_expiry_or_source_fails_before_api(monkeypatch):
    monkeypatch.setattr(history, "_request", lambda *a, **k: pytest.fail("no request"))
    for kwargs in ({"source": "bad"}, {"expiry": "2026-11-01"}, {"expiry": "oops"}):
        with pytest.raises(history.HistoryError):
            history.resolve(DAY, session(), **kwargs)


@pytest.mark.parametrize("source", ["auto", "recorded"])
def test_recorded_replay_ignores_expired_and_invalid_expiries(monkeypatch, source):
    monkeypatch.setattr(history, "load_history", lambda *a, **k: pytest.fail("must use recordings"))
    day = date(2026, 12, 22)
    valid = [{"captured_at": stamp.isoformat(), "chain": {"source": "recorded",
              "expiry": str(day), "rows": [{"strike": 25800, "call_oi": 10, "put_oi": 30}]}}
             for stamp in session(day).timestamp + pd.Timedelta(minutes=4)]
    invalid = [{"captured_at": valid[0]["captured_at"], "chain": {"source": "recorded",
                "expiry": expiry, "rows": [{"strike": 25600, "call_oi": 80, "put_oi": 60}]}}
               for expiry in ("2026-11-26", "invalid", "", None)]
    replay = history.resolve(day, session(day), source=source, recorded=invalid + valid)
    assert replay.source == "recorded"
    assert replay.expiry == str(day)  # same-day expiry is still valid
    assert replay.snapshots == valid
    assert all(replay.chain_for_bar(stamp)["rows"][0]["strike"] == 25800
               for stamp in session(day).timestamp)


def test_invalid_recordings_do_not_prevent_auto_historical_backfill(monkeypatch):
    saved = [{"captured_at": f"{DAY}T09:19:00+05:30", "chain": {
        "source": "recorded", "expiry": "2026-11-01", "rows": [{"strike": 25800}]}}]
    monkeypatch.setattr(history, "load_history", lambda *a, **k: ([], EXPIRY, ""))
    assert history.resolve(DAY, session(), recorded=saved).source == "historical"
    replay = history.resolve(DAY, session(), source="recorded", recorded=saved)
    assert replay.source == "recorded" and not replay.snapshots
