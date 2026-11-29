"""Strategies manager: source generation, study context and inspector wiring."""
from __future__ import annotations

import pytest

from services import strategies_service


def test_study_context_returns_source_and_parameters(client):
    payload = client.get("/api/strategies?strategy=vwap_bullish").get_json()
    assert payload["selected"] == "vwap_bullish"
    detail = payload["detail"]
    assert detail["ok"] is True
    assert "def signal" in detail["source"]
    assert detail["is_state_machine"] is True
    assert detail["stop_loss_pct"] is not None
    assert len(payload["strategies"]) >= 7
    assert any(row["id"] == "vwap_bullish" for row in payload["overview"])


def test_generate_source_validates_and_renders():
    sid, source = strategies_service.generate_source(
        {
            "name": "Test Momentum",
            "id": "test_momentum",
            "description": "A test strategy.",
            "stop_loss": 2.0,
            "take_profit": 5.0,
            "min_candles": 20,
            "imports": "from indicators import ema",
            "params": "FAST = 9",
            "logic": 'return "BUY" if close.iloc[-1] > close.iloc[-2] else None',
        }
    )
    assert sid == "test_momentum"
    assert "STOP_LOSS_PCT   = 0.0200" in source
    assert "MIN_CANDLES     = 20" in source
    assert "FAST = 9" in source
    assert "def signal(df):" in source


def test_generate_source_rejects_bad_input():
    with pytest.raises(ValueError):
        strategies_service.generate_source({"name": "", "id": "", "logic": ""})
    with pytest.raises(ValueError):
        strategies_service.generate_source(
            {"name": "X", "id": "123 bad", "logic": "return None"}
        )
    with pytest.raises(ValueError):
        strategies_service.generate_source(
            {"name": "X", "id": "x_strategy", "logic": "return None", "stop_loss": "abc"}
        )


def test_inspector_unknown_symbol_is_clean(client, monkeypatch):
    class FakeResolver:
        def resolve(self, symbol):
            return None

    monkeypatch.setattr(strategies_service, "get_resolver", lambda: FakeResolver())
    response = client.post(
        "/api/strategies/inspect",
        json={"strategy": "three_candle_bullish", "symbol": "NOPE", "unit": "minutes", "interval": 5},
    )
    payload = response.get_json()
    assert payload["ok"] is False
    assert "not found" in payload["error"].lower()


def test_create_api_validation_does_not_write(client):
    response = client.post(
        "/api/strategies",
        json={"name": "", "id": "", "logic": ""},
    )
    assert response.status_code == 400
    assert response.get_json()["ok"] is False
