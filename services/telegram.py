"""Telegram delivery for NIFTY Live Desk CE/PE trigger alerts.

One small transport module: format-free message sending, retries, secret
scrubbing and a capped send log.  It imports no Flask and never raises — the
caller is a background scheduler, and a Telegram outage must not affect the
desk.

Secrets come from ``.env`` only (``TELEGRAM_BOT_TOKEN`` / ``TELEGRAM_CHAT_ID``)
and never enter state files, logs or API responses.
"""
from __future__ import annotations

import threading
import time

import requests

from config import (
    IST,
    STATE_DIR,
    TELEGRAM_API_BASE,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    TELEGRAM_DASHBOARD_URL,
    TELEGRAM_TIMEOUT,
    telegram_status as env_status,
)
from services.common import iso, ist_now, read_json, write_json
from services.store import load_settings

LOG_FILE = STATE_DIR / "telegram_log.json"
LOG_LIMIT = 200
MAX_TEXT = 4096

_LOG_LOCK = threading.Lock()


# ── Status / helpers ─────────────────────────────────────────────────────


def telegram_status() -> dict:
    """Environment readiness plus the NIFTY notification switch (no secrets)."""
    status = dict(env_status())
    try:
        status["enabled"] = bool(load_settings().get("nifty_telegram_enabled"))
    except Exception:  # noqa: BLE001 - settings must never break a status call
        status["enabled"] = False
    return status


def _scrub(text: object) -> str:
    """Remove the bot token and chat id from anything user-visible."""
    cleaned = str(text or "")
    for secret in (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID):
        if secret:
            cleaned = cleaned.replace(secret, "***")
    return cleaned


def _response_json(response) -> dict:
    try:
        body = response.json()
    except Exception:  # noqa: BLE001 - non-JSON error page
        return {}
    return body if isinstance(body, dict) else {}


def _log(kind: str, ok: bool, *, message_id=None, error=None, preview: str = "") -> None:
    """Append one send result to the capped Telegram log (atomic write)."""
    entry = {
        "at": iso(ist_now()),
        "kind": str(kind or "alert"),
        "ok": bool(ok),
        "message_id": message_id,
        "error": _scrub(error) if error else None,
        "preview": _scrub(preview)[:160],
    }
    with _LOG_LOCK:
        rows = read_json(LOG_FILE, [])
        if not isinstance(rows, list):
            rows = []
        rows.append(entry)
        write_json(LOG_FILE, rows[-LOG_LIMIT:])


def recent_log(limit: int = 20) -> list[dict]:
    """Newest-first send log rows (already scrubbed)."""
    rows = read_json(LOG_FILE, [])
    if not isinstance(rows, list):
        return []
    return [row for row in rows[-max(1, int(limit)):] if isinstance(row, dict)][::-1]


# ── Send ─────────────────────────────────────────────────────────────────


def send_message(
    text: str,
    *,
    transport=None,
    kind: str = "alert",
    parse_mode: str = "HTML",
) -> dict:
    """POST one message to Telegram. Never raises.

    Returns ``{"ok": bool, "message_id": int|None, "error": str|None}``.
    Retries network failures, 5xx and 429 (honouring ``retry_after``); does not
    retry 400/401/403 because those mean a real configuration or content error.
    """
    status = env_status()
    if not status["configured"]:
        return {
            "ok": False,
            "error": "Telegram is not configured. Set TELEGRAM_BOT_TOKEN and "
            "TELEGRAM_CHAT_ID in .env.",
        }

    body_text = str(text or "").strip()
    if not body_text:
        return {"ok": False, "error": "Message text is empty."}
    body_text = body_text[:MAX_TEXT]
    preview = body_text.replace("\n", " ")[:160]

    url = f"{TELEGRAM_API_BASE}/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": body_text,
        "disable_web_page_preview": True,
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode
    if TELEGRAM_DASHBOARD_URL:
        payload["reply_markup"] = {
            "inline_keyboard": [
                [{"text": "Open NIFTY Live Desk", "url": TELEGRAM_DASHBOARD_URL}]
            ]
        }

    transport = transport or requests.post
    last_error = None
    parse_retry_done = False

    for attempt in range(1, 4):
        try:
            response = transport(url, json=payload, timeout=TELEGRAM_TIMEOUT)
            body = _response_json(response)
            code = int(getattr(response, "status_code", 0) or 0)
        except Exception as exc:  # noqa: BLE001 - network / timeout / DNS
            last_error = _scrub(f"{type(exc).__name__}: {exc}")
            if attempt < 3:
                time.sleep(min(2 ** attempt, 8))
            continue

        if 200 <= code < 300 and body.get("ok"):
            message_id = (body.get("result") or {}).get("message_id")
            _log(kind, True, message_id=message_id, preview=preview)
            return {"ok": True, "message_id": message_id, "error": None}

        description = _scrub(body.get("description") or f"HTTP {code}")
        last_error = description

        # A bad entity is usually a formatting bug; retry once as plain text.
        if (
            code == 400
            and not parse_retry_done
            and "parse" in str(description).lower()
        ):
            parse_retry_done = True
            payload.pop("parse_mode", None)
            continue

        if code == 429:
            retry_after = int(
                (body.get("parameters") or {}).get("retry_after")
                or (2 ** attempt)
            )
            if attempt < 3:
                time.sleep(max(1, min(retry_after, 30)))
            continue

        if 400 <= code < 500:
            break
        if attempt < 3:
            time.sleep(min(2 ** attempt, 8))

    _log(kind, False, error=last_error, preview=preview)
    return {"ok": False, "message_id": None, "error": last_error}


def send_test_message() -> dict:
    """Send a clearly-labelled test message; only needs the secrets, not the switch."""
    stamp = ist_now().astimezone(IST).strftime("%d %b %Y · %H:%M:%S IST")
    text = (
        "✅ <b>NSE Strategy Desk</b> — Telegram is connected.\n"
        f"<code>{stamp}</code>\n\n"
        "NIFTY Live Desk CE/PE trigger alerts will arrive here when the "
        "notification switch is on and the market is open.\n\n"
        "<i>Alert only — no order is ever placed.</i>"
    )
    return send_message(text, kind="test")


__all__ = [
    "LOG_FILE",
    "LOG_LIMIT",
    "MAX_TEXT",
    "recent_log",
    "send_message",
    "send_test_message",
    "telegram_status",
]
