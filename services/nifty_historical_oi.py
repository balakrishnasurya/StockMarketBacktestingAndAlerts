"""Read-only Upstox option-history backfill, separate from live recordings.

Docs: /get-expiries/, /get-expired-option-contracts/,
/get-expired-historical-candle-data/, /v3/get-historical-candle-data/.
OI is normalised to the same lakh units as nifty_oi. A candle becomes
available one minute AFTER its timestamp. Missing legs are never zero-filled.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import threading
import time
from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from urllib.parse import quote

import pandas as pd
import requests

import config
from api_tracker import tracker
from nifty_oi import NIFTY50_INSTRUMENT, OI_DIVISOR, at_money_strike

CACHE_FILE = config.DATA_DIR / "nifty_historical_options.sqlite3"
LABELS = {"recorded": "Recorded Live", "historical": "Historical Upstox", "synthetic": "Synthetic"}
_LOCK = threading.RLock()
_HTTP_LOCK = threading.Lock()
_LAST_REQUEST = 0.0
_FAILURES: dict[str, tuple[float, str]] = {}


class HistoryError(RuntimeError):
    """An actionable, credential-free history error for the replay UI."""


def _number(value):
    try:
        result = float(value) if value is not None and value != "" else None
        return result if result is not None and math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _stamp(value):
    try:
        stamp = pd.Timestamp(value)
        if pd.isna(stamp):
            return None
        return stamp.tz_localize(config.IST) if stamp.tzinfo is None else stamp.tz_convert(config.IST)
    except (TypeError, ValueError):
        return None


def _connect():
    connection = sqlite3.connect(CACHE_FILE, timeout=20)
    connection.execute("PRAGMA busy_timeout=20000")
    connection.execute("CREATE TABLE IF NOT EXISTS contracts (expiry TEXT, instrument_key TEXT, strike REAL, side TEXT, expired INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (expiry, instrument_key))")
    if "expired" not in {row[1] for row in connection.execute("PRAGMA table_info(contracts)")}:
        connection.execute("ALTER TABLE contracts ADD COLUMN expired INTEGER NOT NULL DEFAULT 0")
    connection.execute("CREATE TABLE IF NOT EXISTS history (session TEXT, expiry TEXT, instrument_key TEXT, fetched_at TEXT, candles TEXT, PRIMARY KEY (session, expiry, instrument_key))")
    connection.execute("CREATE TABLE IF NOT EXISTS selections (session TEXT PRIMARY KEY, expiry TEXT)")
    return connection


def _request(path: str, params: dict | None = None):
    """Bounded retries and pacing; never return/log response bodies or tokens."""
    global _LAST_REQUEST
    if not config.UPSTOX_ACCESS_TOKEN:
        raise HistoryError("Upstox access token is missing. Add a valid token to fetch Historical Upstox data.")
    for attempt in range(3):
        with _HTTP_LOCK:
            time.sleep(max(0.0, config.REQUEST_DELAY - (time.monotonic() - _LAST_REQUEST)))
            started = time.monotonic()
            try:
                response = requests.get(config.UPSTOX_BASE + path, params=params,
                    headers={"Accept": "application/json", "Authorization": f"Bearer {config.UPSTOX_ACCESS_TOKEN}"},
                    timeout=config.REQUEST_TIMEOUT)
            except requests.RequestException as exc:
                raise HistoryError("Upstox history request failed. Check connectivity and retry.") from exc
            finally:
                _LAST_REQUEST = time.monotonic()
        try:
            payload = response.json()
        except ValueError as exc:
            raise HistoryError("Upstox returned an invalid history response. Retry later.") from exc
        if not isinstance(payload, dict):
            raise HistoryError("Upstox returned an invalid history response. Retry later.")
        tracker.record_call(call_type="Historical Option OI", symbol="NIFTY50",
            instrument_key=NIFTY50_INSTRUMENT, endpoint=path, unit_interval="minutes/1",
            range_str=str((params or {}).get("expiry_date", "")), status_code=response.status_code,
            latency_ms=(time.monotonic() - started) * 1000, candles_count=0,
            status="SUCCESS" if response.status_code == 200 else "FAILED", details="Option history request")
        codes = {str(item.get("errorCode") or item.get("error_code") or "")
                 for item in (payload.get("errors") or []) if isinstance(item, dict)}
        if "UDAPI1149" in codes:
            raise HistoryError("Upstox Plus access is required for expired option history. No synthetic OI was substituted.")
        if response.status_code == 403:
            raise HistoryError("Upstox denied this history request (HTTP 403). Check your account's API permissions and expired-data access.")
        if response.status_code == 401:
            raise HistoryError("Upstox access token is expired or invalid. Refresh the token and retry.")
        if response.status_code == 429 or response.status_code >= 500:
            if attempt < 2:
                time.sleep(config.RETRY_DELAY * (attempt + 1))
                continue
            raise HistoryError("Upstox history is temporarily unavailable or rate limited. Retry later.")
        if response.status_code != 200 or payload.get("status") != "success":
            raise HistoryError(f"Upstox could not provide this option history (HTTP {response.status_code}).")
        return payload.get("data")
    raise HistoryError("Upstox history is unavailable.")


def _contracts(connection, day: date, expiry: str | None, *, allow_network=True):
    """Use provider metadata, never guess expired instrument keys/expiries."""
    if expiry:
        try:
            if date.fromisoformat(expiry) < day:
                raise ValueError
        except ValueError as exc:
            raise HistoryError("OI expiry must be YYYY-MM-DD and on or after the replay session.") from exc
    else:
        saved = connection.execute("SELECT expiry FROM selections WHERE session=?", (str(day),)).fetchone()
        expiry = saved[0] if saved else None
    if expiry:
        cached = connection.execute("SELECT instrument_key,strike,side,expired FROM contracts WHERE expiry=?", (expiry,)).fetchall()
        # Active instrument keys can change when the contract expires. Fetch
        # the expired metadata instead of synthesising a suffixed key.
        if cached and (not allow_network or date.fromisoformat(expiry) >= datetime.now(config.IST).date() or all(row[3] for row in cached)):
            return expiry, [{"key": key, "strike": strike, "side": side} for key, strike, side, _ in cached]
    active = None
    if not expiry:
        if day < (pd.Timestamp(datetime.now(config.IST)) - pd.DateOffset(months=6)).date():
            raise HistoryError("This session is outside Upstox's six-month expired-expiry discovery window. Specify an expiry explicitly to check whether its history is available.")
        # Without expired-expiry discovery, a current expiry must not silently
        # replace an older session's actual front expiry. Standard-plan users
        # can explicitly choose an active expiry to use the V3 candle route.
        try:
            expired = _request("/v2/expired-instruments/expiries", {"instrument_key": NIFTY50_INSTRUMENT}) or []
        except HistoryError as exc:
            if day < datetime.now(config.IST).date():
                raise HistoryError(str(exc) + " You can specify an active OI expiry explicitly to use its V3 history.") from exc
            expired = []
        candidates = []
        for value in expired:
            try:
                parsed = date.fromisoformat(str(value))
                if parsed >= day:
                    candidates.append(str(parsed))
            except ValueError:
                continue
        if candidates:
            expiry = min(candidates)
        else:
            active = _request("/v2/option/contract", {"instrument_key": NIFTY50_INSTRUMENT}) or []
            choices = sorted({str(item.get("expiry")) for item in active
                              if isinstance(item, dict) and str(item.get("expiry") or "") >= str(day)})
            if not choices:
                raise HistoryError("No suitable option expiry is available from Upstox for this session.")
            expiry = choices[0]
    expired_contract = date.fromisoformat(expiry) < datetime.now(config.IST).date()
    raw = active if active is not None else _request(
        "/v2/expired-instruments/option/contract" if expired_contract else "/v2/option/contract",
        {"instrument_key": NIFTY50_INSTRUMENT, "expiry_date": expiry})
    contracts = []
    for item in raw or []:
        if not isinstance(item, dict) or str(item.get("expiry")) != expiry:
            continue
        if item.get("underlying_key") and item["underlying_key"] != NIFTY50_INSTRUMENT:
            continue
        strike = _number(item.get("strike_price", item.get("strike")))
        side = str(item.get("instrument_type") or item.get("option_type") or "").upper()
        key = str(item.get("expired_instrument_key") or item.get("instrument_key") or "")
        if strike is None or strike <= 0 or side not in {"CE", "PE"} or not key.startswith("NSE_FO|"):
            continue
        contracts.append({"key": key, "strike": strike, "side": side})
    if not contracts:
        raise HistoryError("Upstox returned no usable CE/PE contracts for this expiry.")
    connection.execute("DELETE FROM contracts WHERE expiry=?", (expiry,))
    connection.executemany("INSERT INTO contracts VALUES (?,?,?,?,?)",
        [(expiry, item["key"], item["strike"], item["side"], int(expired_contract)) for item in contracts])
    connection.execute("INSERT OR REPLACE INTO selections VALUES (?,?)", (str(day), expiry))
    connection.commit()
    return expiry, contracts


def _parse_candles(raw, day: date):
    result = {}
    now = pd.Timestamp(datetime.now(config.IST))
    for candle in raw or []:
        if not isinstance(candle, (list, tuple)) or len(candle) < 5:
            continue
        start = _stamp(candle[0])
        if start is None or start.date() != day or not "09:15" <= start.strftime("%H:%M") < "15:30":
            continue
        if start.second or start.microsecond:
            continue
        available = start + pd.Timedelta(minutes=1)
        if available > now:
            continue
        oi = _number(candle[6]) if len(candle) >= 7 else None
        close = _number(candle[4])
        result[start.isoformat()] = {"start": start.isoformat(), "available_at": available.isoformat(),
            "oi": oi / OI_DIVISOR if oi is not None and oi >= 0 else None,
            "close": close if close is not None and close >= 0 else None}
    return list(result.values())


def load_history(day: date, session: pd.DataFrame, *, expiry: str | None = None,
                 refresh: bool = False, allow_network: bool = True) -> tuple[list[dict], str, str]:
    """Cache contract candles independently; never write the live archive."""
    with _LOCK, closing(_connect()) as connection:
        lower = math.floor(float(session["low"].min()) / 50) * 50 - 150
        upper = math.ceil(float(session["high"].max()) / 50) * 50 + 150
        saved = connection.execute("SELECT expiry FROM selections WHERE session=?", (str(day),)).fetchone()
        candidate = expiry or (saved[0] if saved else None)
        if not allow_network:
            if not candidate or not connection.execute("SELECT 1 FROM contracts WHERE expiry=?", (candidate,)).fetchone():
                raise HistoryError("No cached Historical Upstox data. A valid Upstox token is required to fetch it.")
            expiry = candidate
        # A fully cached past session remains usable even after its active
        # contracts expire or the account no longer has expired-data access.
        cached_keys = connection.execute("SELECT instrument_key FROM contracts WHERE expiry=? AND strike BETWEEN ? AND ?", (candidate, lower, upper)).fetchall() if candidate else []
        cache_complete = bool(cached_keys) and day < datetime.now(config.IST).date() and all(
            connection.execute("SELECT 1 FROM history WHERE session=? AND expiry=? AND instrument_key=?", (str(day), candidate, row[0])).fetchone()
            for row in cached_keys)
        warnings = []
        try:
            expiry, contracts = _contracts(connection, day, expiry, allow_network=allow_network and not (cache_complete and not refresh))
        except HistoryError as exc:
            if not cached_keys:
                raise
            expiry, contracts = _contracts(connection, day, candidate, allow_network=False)
            allow_network = False
            warnings.append(str(exc))
        selected = [item for item in contracts if lower <= item["strike"] <= upper]
        if not selected:
            raise HistoryError("No option contracts cover this session's NIFTY price range.")
        if len(selected) > 120:
            raise HistoryError("This session needs too many contracts for one backfill. Choose a narrower session.")
        minute_rows: dict[str, dict[float, dict]] = {}
        for contract in selected:
            key = contract["key"]
            cached = connection.execute("SELECT fetched_at,candles FROM history WHERE session=? AND expiry=? AND instrument_key=?", (str(day), expiry, key)).fetchone()
            fresh = cached is not None and (day < datetime.now(config.IST).date()
                or (datetime.now(config.IST) - datetime.fromisoformat(cached[0])).total_seconds() < 60)
            candles = json.loads(cached[1]) if cached else []
            if refresh or not fresh:
                if allow_network:
                    encoded = quote(key, safe="")
                    path = (f"/v2/expired-instruments/historical-candle/{encoded}/1minute/{day}/{day}"
                            if date.fromisoformat(expiry) < datetime.now(config.IST).date()
                            else f"/v3/historical-candle/{encoded}/minutes/1/{day}/{day}")
                    # V3's current-day candles live on the intraday endpoint.
                    if day == datetime.now(config.IST).date() and date.fromisoformat(expiry) >= day:
                        path = f"/v3/historical-candle/intraday/{encoded}/minutes/1"
                    try:
                        data = _request(path) or {}
                    except HistoryError as exc:
                        warnings.append(str(exc))
                        allow_network = False  # fail once, not once per strike
                    else:
                        candles = _parse_candles(data.get("candles"), day)
                        connection.execute("INSERT OR REPLACE INTO history VALUES (?,?,?,?,?)",
                            (str(day), expiry, key, datetime.now(config.IST).isoformat(), json.dumps(candles, allow_nan=False)))
                        connection.commit()
                else:
                    warnings.append("Some contracts have no cached history; their OI remains unavailable.")
            for candle in candles:
                strike = contract["strike"]
                row = minute_rows.setdefault(candle["start"], {}).setdefault(strike, {"strike": strike,
                    "call_oi": None, "put_oi": None, "call_oi_chg": None, "put_oi_chg": None,
                    "call_ltp": None, "put_ltp": None, "call_iv": None, "put_iv": None})
                leg = "call" if contract["side"] == "CE" else "put"
                row[leg + "_oi"] = candle["oi"]
                row[leg + "_ltp"] = candle["close"]
        snapshots = []
        previous: dict = {}
        previous_minute = None
        for minute in sorted(minute_rows):
            start = _stamp(minute)
            available = start + pd.Timedelta(minutes=1)
            closed = session[session["timestamp"] + pd.Timedelta(minutes=5) <= available]
            spot = _number(closed["close"].iloc[-1]) if len(closed) else None
            atm = at_money_strike(spot, 50) if spot is not None else None
            rows = []
            for strike, raw in sorted(minute_rows[minute].items()):
                row = dict(raw)
                row["atm"] = atm is not None and strike == atm
                row["max_pain"] = False
                for leg in ("call", "put"):
                    before = previous.get(strike, {}).get(leg + "_oi")
                    current = row[leg + "_oi"]
                    if previous_minute == start - pd.Timedelta(minutes=1) and before is not None and current is not None:
                        row[leg + "_oi_chg"] = current - before
                rows.append(row)
            call_values = [row["call_oi"] for row in rows if row["call_oi"] is not None]
            put_values = [row["put_oi"] for row in rows if row["put_oi"] is not None]
            total_call = sum(call_values) if call_values else None
            total_put = sum(put_values) if put_values else None
            complete = all(row["call_oi"] is not None and row["put_oi"] is not None for row in rows)
            chain = {"source": "historical", "source_label": LABELS["historical"], "expiry": expiry,
                "spot": spot, "atm": atm, "step": 50, "as_of": available.isoformat(),
                "rows": rows, "totals": {"call_oi": total_call, "put_oi": total_put},
                "pcr": total_put / total_call if complete and total_call is not None and total_call > 0 and total_put is not None else None,
                "max_pain": None, "totals_scope": "downloaded_strikes", "premium_basis": "one_minute_close",
                "note": "Historical Upstox · completed 1-minute candles · premiums are closes · OI changes vs previous minute · totals/PCR cover downloaded strikes"}
            snapshots.append({"time": start.strftime("%H:%M"), "captured_at": available.isoformat(),
                "available_at": available.isoformat(), "chain": chain})
            previous = minute_rows[minute]
            previous_minute = start
        if not snapshots:
            raise HistoryError(warnings[0] if warnings else "Upstox returned no option candles for this session. OI remains unavailable.")
        note = " ".join(dict.fromkeys(warnings))
        return snapshots, expiry, note


@dataclass
class ReplayOI:
    source: str
    snapshots: list[dict] = field(default_factory=list)
    message: str = ""
    expiry: str | None = None
    requested: str = "auto"

    @property
    def label(self):
        return LABELS[self.source]

    @property
    def signature(self):
        return hashlib.sha256(json.dumps([self.source, self.expiry, self.snapshots], sort_keys=True, allow_nan=False).encode()).hexdigest()

    def chain_for_bar(self, stamp):
        start = _stamp(stamp)
        end = start + pd.Timedelta(minutes=5)
        candidates = []
        for item in self.snapshots:
            available = _stamp(item.get("available_at") or item.get("captured_at"))
            # Historical minute closes may equal bar end; live captures must
            # precede it (a capture at 09:20 belongs to the 09:20 bar).
            inside = start < available <= end if self.source == "historical" and available is not None else available is not None and start <= available < end
            if inside:
                candidates.append((available, item))
        if candidates:
            available, item = max(candidates, key=lambda pair: pair[0])
            chain = deepcopy(item["chain"])
            chain.update(source=self.source, source_label=self.label, as_of=available.isoformat())
            return chain
        return {"source": self.source, "source_label": self.label, "expiry": self.expiry,
            "spot": None, "atm": None, "rows": [], "totals": {"call_oi": None, "put_oi": None},
            "pcr": None, "max_pain": None, "as_of": None,
            "note": f"{self.label} · no snapshot available within this five-minute bar; Phase 3 is unavailable"}


def resolve(day: date, session: pd.DataFrame, *, source="auto", expiry=None, refresh=False,
            recorded=None, allow_network=True, genuine_candles=True):
    source = str(source or "auto").strip().lower()
    if source not in {"auto", *LABELS}:
        raise HistoryError("OI source must be auto, recorded, historical or synthetic.")
    if expiry:
        try:
            if date.fromisoformat(str(expiry)) < day:
                raise ValueError
        except ValueError as exc:
            raise HistoryError("OI expiry must be YYYY-MM-DD and on or after the replay session.") from exc
    saved = []
    for item in recorded or []:
        stamp = _stamp(item.get("captured_at"))
        chain = item.get("chain") or {}
        # Compare with the replay day, not today: old sessions legitimately
        # use contracts that have since expired. Reject stale/test captures
        # before choosing the front expiry so they cannot hide valid data.
        try:
            if date.fromisoformat(str(chain.get("expiry") or "")) < day:
                continue
        except ValueError:
            continue
        if stamp is not None and stamp.date() == day and "09:15" <= stamp.strftime("%H:%M") < "15:30" and chain.get("rows") and chain.get("source") == "recorded":
            if not expiry or chain.get("expiry") == expiry:
                saved.append(item)
    if source == "synthetic":
        return ReplayOI("synthetic", message="Synthetic · simulated OI scenario; no real historical OI is used.", requested=source)
    if source == "recorded" or source == "auto" and saved:
        choices = sorted({item.get("chain", {}).get("expiry") for item in saved if item.get("chain", {}).get("expiry")})
        selected = expiry or (choices[0] if choices else None)
        saved = [item for item in saved if item.get("chain", {}).get("expiry") == selected]
        return ReplayOI("recorded", saved, "Recorded Live · original local captures; missing bars remain unavailable." if saved else "No Recorded Live snapshots for this session/expiry. Choose Historical Upstox to backfill, or Synthetic to practise.", selected, source)
    try:
        if not genuine_candles:
            raise HistoryError("Historical Upstox OI requires real NIFTY candles for the selected session.")
        key = f"{day}|{expiry or ''}"
        failure = _FAILURES.get(key)
        if failure and not refresh and time.monotonic() - failure[0] < 60:
            raise HistoryError(failure[1])
        snapshots, selected, note = load_history(day, session, expiry=expiry, refresh=refresh, allow_network=allow_network)
        _FAILURES.pop(key, None)
        return ReplayOI("historical", snapshots, "Historical Upstox · completed option candles. " + note, selected, source)
    except (HistoryError, sqlite3.Error, ValueError) as exc:
        message = str(exc) if isinstance(exc, HistoryError) else "Historical Upstox cache is unavailable. Retry fetching history."
        _FAILURES[f"{day}|{expiry or ''}"] = (time.monotonic(), message)
        if source == "historical":
            return ReplayOI("historical", message=message, expiry=expiry, requested=source)
        return ReplayOI("synthetic", message=f"Automatic selected Synthetic: {message}", requested=source)
