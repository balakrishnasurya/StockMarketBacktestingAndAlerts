"""Offline tests for the Telegram transport (no network)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import telegram  # noqa: E402


class FakeResponse:
    def __init__(self, status_code: int = 200, body: dict | None = None):
        self.status_code = status_code
        self._body = body if body is not None else {}
        self.content = b"{}"

    def json(self):
        return self._body


def ok_body(message_id: int = 42) -> dict:
    return {"ok": True, "result": {"message_id": message_id}}


@pytest.fixture
def configured(monkeypatch, tmp_path):
    monkeypatch.setattr(telegram, "TELEGRAM_BOT_TOKEN", "123:ABC")
    monkeypatch.setattr(telegram, "TELEGRAM_CHAT_ID", "98765")
    monkeypatch.setattr(
        telegram, "env_status", lambda: {"configured": True, "missing": []}
    )
    monkeypatch.setattr(telegram, "LOG_FILE", tmp_path / "telegram_log.json")
    monkeypatch.setattr(telegram.time, "sleep", lambda _seconds: None)
    return tmp_path


def test_send_message_success(configured):
    calls = []

    def transport(url, json, timeout):
        calls.append({"url": url, "json": json, "timeout": timeout})
        return FakeResponse(200, ok_body(7))

    result = telegram.send_message("<b>hello</b>", transport=transport)

    assert result["ok"] is True
    assert result["message_id"] == 7
    assert len(calls) == 1
    assert calls[0]["json"]["chat_id"] == "98765"
    assert calls[0]["json"]["parse_mode"] == "HTML"
    assert calls[0]["json"]["text"] == "<b>hello</b>"
    assert calls[0]["url"].endswith("/sendMessage")
    log = telegram.recent_log(5)
    assert log and log[0]["ok"] is True and log[0]["message_id"] == 7


def test_missing_config_does_not_call_transport(monkeypatch):
    monkeypatch.setattr(
        telegram, "env_status", lambda: {"configured": False, "missing": ["TELEGRAM_BOT_TOKEN"]}
    )
    calls = []
    result = telegram.send_message("hi", transport=lambda *a, **k: calls.append(1))
    assert result["ok"] is False
    assert "not configured" in result["error"].lower()
    assert calls == []


def test_429_is_retried(configured):
    responses = [
        FakeResponse(429, {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 0}}),
        FakeResponse(200, ok_body(8)),
    ]
    calls = []

    def transport(*args, **kwargs):
        calls.append(1)
        return responses.pop(0)

    result = telegram.send_message("hi", transport=transport)
    assert result["ok"] is True
    assert result["message_id"] == 8
    assert len(calls) == 2


def test_401_is_not_retried(configured):
    calls = []

    def transport(*args, **kwargs):
        calls.append(1)
        return FakeResponse(401, {"ok": False, "description": "Unauthorized"})

    result = telegram.send_message("hi", transport=transport)
    assert result["ok"] is False
    assert "Unauthorized" in result["error"]
    assert len(calls) == 1


def test_network_error_is_scrubbed(configured):
    token = telegram.TELEGRAM_BOT_TOKEN

    def transport(*args, **kwargs):
        raise RuntimeError(f"connection failed for /bot{token}/sendMessage")

    result = telegram.send_message("hi", transport=transport)
    assert result["ok"] is False
    assert token not in result["error"]
    assert "***" in result["error"]


def test_bad_entity_falls_back_to_plain_text(configured):
    payloads = []

    def transport(url, json, timeout):
        payloads.append(dict(json))
        if len(payloads) == 1:
            return FakeResponse(400, {"ok": False, "description": "Bad Request: can't parse entities"})
        return FakeResponse(200, ok_body(9))

    result = telegram.send_message("<b>broken", transport=transport)
    assert result["ok"] is True
    assert "parse_mode" in payloads[0]
    assert "parse_mode" not in payloads[1]


def test_send_test_message_builds_text(monkeypatch):
    sent = []

    def fake_send(text, *, kind="alert", **kwargs):
        sent.append({"text": text, "kind": kind})
        return {"ok": True, "message_id": 11, "error": None}

    monkeypatch.setattr(telegram, "send_message", fake_send)
    result = telegram.send_test_message()
    assert result["ok"] is True
    assert sent and sent[0]["kind"] == "test"
    assert "Telegram is connected" in sent[0]["text"]
    assert "no order is ever placed" in sent[0]["text"]
