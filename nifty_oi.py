"""
NIFTY 50 option-chain helpers.
==============================

Read-only access to Upstox's public market-data endpoints:

* ``GET /v2/option/contract`` — active NIFTY option contracts / expiries
* ``GET /v2/option/chain``    — strike-wise call & put OI, premiums and greeks

Everything is normalised into **lakh contracts** because that is the unit the
Pine indicator's manual OI ladder expects. Upstox returns OI in contracts, so
the parser divides by 100,000.

The module also contains the small analytics the Nifty page needs: ATM strike,
PCR, max-pain, and conversion of a live chain into the Pine ladder string.

Option quotes carry more than OI. The adapter also retains each leg's
instrument key, displayed bid/ask prices and quantities, and it records where
the underlying spot came from: the payload itself or the median-strike
fallback. ``iter_quote_records`` turns one expiry and side into the flat quote
list a strike selector consumes, and ``fetch_option_contracts`` /
``contract_tick_map`` normalise contract metadata such as the premium tick
size (Upstox reports the NSE tick in paise) so later arithmetic can round to a
real tradeable tick. Unknown prices and quantities stay NaN — never 0 — so
"missing" and "zero" remain distinguishable downstream.

No order endpoints are imported or called. Alert / research only.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Iterable, Sequence

import numpy as np
import pandas as pd
import requests

from api_tracker import tracker
from config import (
    IST,
    REQUEST_TIMEOUT,
    UPSTOX_ACCESS_TOKEN,
)

NIFTY50_INSTRUMENT = "NSE_INDEX|Nifty 50"
NIFTY50_SYMBOL = "NIFTY50"
OPTION_CONTRACT_URL = "https://api.upstox.com/v2/option/contract"
OPTION_CHAIN_URL = "https://api.upstox.com/v2/option/chain"
OI_DIVISOR = 100_000.0  # contracts → lakh contracts

CHAIN_COLUMNS = [
    "strike",
    "call_oi",
    "put_oi",
    "call_oi_change",
    "put_oi_change",
    "call_ltp",
    "put_ltp",
    "call_iv",
    "put_iv",
    "call_volume",
    "put_volume",
    "call_delta",
    "put_delta",
    "call_oi_contracts",
    "put_oi_contracts",
    "pcr",
    # Execution-relevant quote fields. Appended so every existing column keeps
    # its position: dashboard code and saved CSVs read the earlier names only.
    # Instrument keys are strings ("" when absent); prices and quantities are
    # floats and NaN when absent/non-finite, never 0.
    "call_instrument_key",
    "put_instrument_key",
    "call_bid",
    "put_bid",
    "call_ask",
    "put_ask",
    "call_bid_qty",
    "put_bid_qty",
    "call_ask_qty",
    "put_ask_qty",
]

# Payload keys that may carry the exchange's quote timestamp. Upstox does not
# guarantee these, so they are parsed only when present as real ISO-8601 text.
_QUOTE_TIMESTAMP_KEYS = ("exchange_timestamp", "last_trade_time")


class NiftyOIError(RuntimeError):
    """Raised when the Upstox option-chain request or payload is unusable."""


@dataclass
class OptionChain:
    """Normalised snapshot of one expiry's option chain.

    The new fields all carry defaults and follow the original ones, so existing
    construction such as ``OptionChain(expiry=..., spot=..., rows=...,
    fetched_at=...)`` keeps working. ``spot_is_genuine`` distinguishes the
    payload's underlying spot from the historical median-strike fallback,
    ``quote_at`` is the exchange timestamp when the payload supplied a real one
    (else ``None``), and ``tick_size`` is the contract premium tick in price
    units (e.g. 0.05), normally filled from :func:`contract_tick_map`.
    """

    expiry: str
    spot: float
    rows: pd.DataFrame
    fetched_at: datetime
    underlying_key: str = NIFTY50_INSTRUMENT
    spot_is_genuine: bool = True
    quote_at: datetime | None = None
    tick_size: float | None = None
    source: str = "upstox_option_chain"

    @property
    def atm_strike(self) -> float:
        return at_money_strike(self.spot, infer_strike_step(self.rows["strike"]))

    @property
    def total_call_oi(self) -> float:
        return float(self.rows["call_oi"].sum()) if len(self.rows) else 0.0

    @property
    def total_put_oi(self) -> float:
        return float(self.rows["put_oi"].sum()) if len(self.rows) else 0.0

    @property
    def pcr(self) -> float | None:
        call = self.total_call_oi
        return (self.total_put_oi / call) if call > 0 else None

    @property
    def max_pain(self) -> float | None:
        return compute_max_pain(self.rows)

    def near_strikes(self, count: int = 10) -> pd.DataFrame:
        """Return the ``count`` strikes on each side of the ATM strike."""
        if self.rows.empty:
            return self.rows.copy()
        atm = self.atm_strike
        ordered = self.rows.assign(
            _distance=(self.rows["strike"] - atm).abs()
        ).sort_values(["_distance", "strike"])
        selected = ordered.head(max(1, count * 2 + 1)).drop(columns=["_distance"])
        return selected.sort_values("strike").reset_index(drop=True)


def _headers() -> dict[str, str]:
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": f"Bearer {UPSTOX_ACCESS_TOKEN}",
    }


def _safe_get(url: str, params: dict[str, Any], *, label: str) -> dict:
    """GET an Upstox market-data URL and return the decoded JSON body."""
    if not UPSTOX_ACCESS_TOKEN:
        raise NiftyOIError("UPSTOX_ACCESS_TOKEN is missing from .env")
    t0 = time.time()
    try:
        response = requests.get(
            url, params=params, headers=_headers(), timeout=REQUEST_TIMEOUT
        )
        latency = (time.time() - t0) * 1000.0
        if response.status_code != 200:
            detail = response.text[:300].replace("\n", " ")
            tracker.record_call(
                call_type=label,
                symbol=NIFTY50_SYMBOL,
                instrument_key=str(params.get("instrument_key", NIFTY50_INSTRUMENT)),
                endpoint=url.replace("https://api.upstox.com", ""),
                unit_interval="Option Chain",
                range_str=str(params.get("expiry_date", "all expiries")),
                status_code=response.status_code,
                latency_ms=latency,
                candles_count=0,
                status="FAILED",
                details=detail,
            )
            raise NiftyOIError(
                f"Upstox {label} returned HTTP {response.status_code}: {detail}"
            )
        payload = response.json()
        count = len(payload.get("data") or [])
        tracker.record_call(
            call_type=label,
            symbol=NIFTY50_SYMBOL,
            instrument_key=str(params.get("instrument_key", NIFTY50_INSTRUMENT)),
            endpoint=url.replace("https://api.upstox.com", ""),
            unit_interval="Option Chain",
            range_str=str(params.get("expiry_date", "all expiries")),
            status_code=response.status_code,
            latency_ms=latency,
            candles_count=count,
            status="SUCCESS",
            details=f"Received {count} rows",
        )
        if str(payload.get("status", "success")).lower() != "success":
            raise NiftyOIError(f"Upstox {label} returned status={payload.get('status')}")
        return payload
    except requests.exceptions.RequestException as exc:
        latency = (time.time() - t0) * 1000.0
        status = getattr(getattr(exc, "response", None), "status_code", 0) or 0
        tracker.record_call(
            call_type=label,
            symbol=NIFTY50_SYMBOL,
            instrument_key=str(params.get("instrument_key", NIFTY50_INSTRUMENT)),
            endpoint=url.replace("https://api.upstox.com", ""),
            unit_interval="Option Chain",
            range_str=str(params.get("expiry_date", "all expiries")),
            status_code=status,
            latency_ms=latency,
            candles_count=0,
            status="FAILED",
            details=str(exc),
        )
        raise NiftyOIError(f"Upstox {label} request failed: {exc}") from exc


def fetch_expiries(
    instrument_key: str = NIFTY50_INSTRUMENT,
    *,
    expiry_filter: str | None = None,
) -> list[str]:
    """Return active expiry dates (``YYYY-MM-DD``), nearest first."""
    params: dict[str, Any] = {"instrument_key": instrument_key}
    if expiry_filter:
        params["expiry_date"] = expiry_filter
    payload = _safe_get(OPTION_CONTRACT_URL, params, label="Option Contracts")
    expiries = {
        str(item.get("expiry"))
        for item in (payload.get("data") or [])
        if item.get("expiry")
    }
    return sorted(expiries)


def parse_option_chain(payload: dict) -> OptionChain:
    """Normalise an Upstox option-chain response into a DataFrame.

    Beside OI, premium, IV and delta, each strike keeps the CE/PE instrument
    keys and the displayed bid/ask prices and quantities. Prices and quantities
    use NaN for missing/non-finite values (``_to_float``), never 0, so a later
    selector can tell an unusable quote from a genuine zero.

    The payload's ``underlying_spot_price`` is used unchanged when it is finite
    and positive. Otherwise the historical median-strike fallback is kept —
    existing callers still need a usable spot for the ATM/Pine ladder — but
    ``spot_is_genuine`` becomes ``False`` so contract selection can refuse a
    substituted spot. ``quote_at`` is populated only from a real ISO-8601
    exchange timestamp on the first row or the payload; no time is invented.
    """
    data = payload.get("data") or []
    if not isinstance(data, list) or not data:
        raise NiftyOIError("Option chain payload has no data rows")

    first = data[0] or {}
    spot = _to_float(first.get("underlying_spot_price"))
    spot_is_genuine = math.isfinite(spot) and spot > 0
    expiry = str(first.get("expiry") or "")
    underlying = str(first.get("underlying_key") or NIFTY50_INSTRUMENT)
    quote_at = _first_quote_timestamp(payload, first)

    rows: list[dict] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        strike = _to_float(item.get("strike_price"))
        if not math.isfinite(strike) or strike <= 0:
            continue
        call = item.get("call_options") or {}
        put = item.get("put_options") or {}
        call_md = call.get("market_data") or {}
        put_md = put.get("market_data") or {}
        call_gk = call.get("option_greeks") or {}
        put_gk = put.get("option_greeks") or {}

        call_oi_raw = _to_float(call_md.get("oi"))
        put_oi_raw = _to_float(put_md.get("oi"))
        call_prev = _to_float(call_md.get("prev_oi"))
        put_prev = _to_float(put_md.get("prev_oi"))
        call_oi = call_oi_raw / OI_DIVISOR
        put_oi = put_oi_raw / OI_DIVISOR
        call_change = (call_oi_raw - call_prev) / OI_DIVISOR if call_prev >= 0 else np.nan
        put_change = (put_oi_raw - put_prev) / OI_DIVISOR if put_prev >= 0 else np.nan

        rows.append(
            {
                "strike": strike,
                "call_oi": call_oi,
                "put_oi": put_oi,
                "call_oi_change": call_change,
                "put_oi_change": put_change,
                "call_ltp": _to_float(call_md.get("ltp")),
                "put_ltp": _to_float(put_md.get("ltp")),
                "call_iv": _to_float(call_gk.get("iv")),
                "put_iv": _to_float(put_gk.get("iv")),
                "call_volume": _to_float(call_md.get("volume")),
                "put_volume": _to_float(put_md.get("volume")),
                "call_delta": _to_float(call_gk.get("delta")),
                "put_delta": _to_float(put_gk.get("delta")),
                "call_oi_contracts": call_oi_raw,
                "put_oi_contracts": put_oi_raw,
                "pcr": (
                    put_oi / call_oi
                    if math.isfinite(put_oi) and call_oi > 0
                    else np.nan
                ),
                "call_instrument_key": _to_text(call.get("instrument_key")),
                "put_instrument_key": _to_text(put.get("instrument_key")),
                "call_bid": _to_float(call_md.get("bid_price")),
                "put_bid": _to_float(put_md.get("bid_price")),
                "call_ask": _to_float(call_md.get("ask_price")),
                "put_ask": _to_float(put_md.get("ask_price")),
                "call_bid_qty": _to_float(call_md.get("bid_qty")),
                "put_bid_qty": _to_float(put_md.get("bid_qty")),
                "call_ask_qty": _to_float(call_md.get("ask_qty")),
                "put_ask_qty": _to_float(put_md.get("ask_qty")),
            }
        )

    if not rows:
        raise NiftyOIError("Option chain payload had no valid strikes")

    frame = pd.DataFrame(rows, columns=CHAIN_COLUMNS)
    frame = frame.sort_values("strike").drop_duplicates("strike").reset_index(drop=True)
    if not math.isfinite(spot) or spot <= 0:
        # Historical fallback retained for existing ATM/ladder callers. The
        # flag makes the substitution visible to the strike selector, which
        # must not price intrinsic value from a median strike.
        spot = float(frame["strike"].median())
    return OptionChain(
        expiry=expiry,
        spot=float(spot),
        rows=frame,
        fetched_at=datetime.now(IST),
        underlying_key=underlying,
        spot_is_genuine=spot_is_genuine,
        quote_at=quote_at,
    )


def fetch_option_chain(
    expiry: str = "current_month",
    instrument_key: str = NIFTY50_INSTRUMENT,
) -> OptionChain:
    """Fetch and parse one expiry's NIFTY option chain."""
    payload = _safe_get(
        OPTION_CHAIN_URL,
        {"instrument_key": instrument_key, "expiry_date": expiry},
        label="Option Chain",
    )
    return parse_option_chain(payload)


def _to_float(value: Any, default: float = np.nan) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _to_text(value: Any) -> str:
    """Provider string field as stripped text; ``""`` when absent/NaN."""
    if value is None:
        return ""
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"", "nan", "none", "<na>", "nat"} else text


def _parse_iso_timestamp(value: Any) -> datetime | None:
    """Parse a real ISO-8601 timestamp string, else return ``None``.

    Only strings with an explicit time component are accepted: numeric epochs
    and bare dates would force a guess about the moment, and an invented quote
    time is worse than an honest unknown. Offset-aware values are converted to
    IST (same instant) so they compare with ``fetched_at``; a naive value stays
    naive because the provider did not state a zone and none is assumed here.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or ("T" not in text and " " not in text):
        return None
    if text[-1] in {"Z", "z"}:
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.astimezone(IST) if parsed.tzinfo is not None else parsed


def _first_quote_timestamp(payload: dict, first_row: Any) -> datetime | None:
    """First real exchange timestamp on the first data row or the payload."""
    for container in (first_row, payload):
        if not isinstance(container, dict):
            continue
        for key in _QUOTE_TIMESTAMP_KEYS:
            parsed = _parse_iso_timestamp(container.get(key))
            if parsed is not None:
                return parsed
    return None


def normalise_tick_size(value: Any) -> float | None:
    """Normalise a provider tick size to premium-price units (e.g. 0.05).

    Upstox reports the NSE option tick size in **paise**, so a response value
    of ``5`` means Rs 0.05. Values ``>= 1.0`` are therefore treated as paise
    and divided by 100; values ``< 1.0`` are already premium-price units and
    pass through unchanged. Missing, non-finite and non-positive values have no
    usable tick and return ``None`` — never 0.

    The provider unit is an assumption taken from the documented NSE tick of
    Rs 0.05, not inferred per response. A caller that has confirmed the unit
    for another provider, or wants a different convention, may bypass this
    helper and pass an explicit already-normalised tick (for example into
    ``OptionChain.tick_size`` or an item's ``tick_size``).
    """
    number = _to_float(value)
    if not math.isfinite(number) or number <= 0.0:
        return None
    return number / 100.0 if number >= 1.0 else number


def _normalise_option_type(value: Any) -> str:
    """Map a contract ``instrument_type`` to ``"CE"`` / ``"PE"`` ("" if other)."""
    text = _to_text(value).upper()
    if text in {"CE", "CALL"}:
        return "CE"
    if text in {"PE", "PUT"}:
        return "PE"
    return ""


def _normalise_contracts(items: Iterable[Any]) -> list[dict]:
    """Normalise ``/option/contract`` rows for expiry/tick/underlying lookups."""
    contracts: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        strike = _to_float(item.get("strike_price"))
        if not math.isfinite(strike) or strike <= 0:
            continue
        contracts.append(
            {
                "instrument_key": _to_text(item.get("instrument_key")),
                "expiry": _to_text(item.get("expiry")),
                "strike": strike,
                "option_type": _normalise_option_type(item.get("instrument_type")),
                "tick_size": normalise_tick_size(item.get("tick_size")),
                "raw_tick_size": _to_float(item.get("tick_size")),
                "lot_size": _to_float(item.get("lot_size")),
                "trading_symbol": _to_text(item.get("trading_symbol")),
                "underlying_key": _to_text(item.get("underlying_key")),
            }
        )
    return contracts


def fetch_option_contracts(
    expiry: str | None = None,
    instrument_key: str = NIFTY50_INSTRUMENT,
) -> list[dict]:
    """Fetch contract metadata for one expiry (or all active expiries).

    Each item is normalised to ``instrument_key``, ``expiry``, ``strike``,
    ``option_type`` (``"CE"``/``"PE"``), ``tick_size`` and ``raw_tick_size``,
    ``lot_size``, ``trading_symbol`` and ``underlying_key``. Missing numeric
    fields become NaN (tick size becomes ``None`` when unusable) and missing
    strings become ``""``; rows without a positive strike are skipped. An empty
    provider list is normal and returns ``[]`` — the caller decides whether
    that means "no contracts" rather than treating it as an error.
    """
    params: dict[str, Any] = {"instrument_key": instrument_key}
    if expiry:
        params["expiry_date"] = expiry
    payload = _safe_get(OPTION_CONTRACT_URL, params, label="Option Contracts")
    return _normalise_contracts(payload.get("data") or [])


def contract_tick_map(contracts: Iterable[dict]) -> dict[str, float]:
    """Map ``instrument_key`` -> premium tick size, skipping unusable entries.

    Accepts the already-normalised output of :func:`fetch_option_contracts`
    (re-normalising a premium-unit tick is a no-op) so hand-built contract
    fixtures work too. Entries without a key or a positive tick are omitted
    rather than mapped to 0, leaving the caller to reject the contract.
    """
    mapping: dict[str, float] = {}
    for contract in contracts or ():
        if not isinstance(contract, dict):
            continue
        key = _to_text(contract.get("instrument_key"))
        tick = normalise_tick_size(contract.get("tick_size"))
        if key and tick is not None:
            mapping[key] = tick
    return mapping


def iter_quote_records(chain: OptionChain, option_type: str) -> list[dict]:
    """One side of one expiry as the flat quote list the selector consumes.

    Every field the strike selector needs travels explicitly: identity
    (``instrument_key``, ``expiry``, ``option_type``, ``strike``), genuine-spot
    provenance (``spot``, ``spot_is_genuine``), the displayed quote (``ltp``,
    ``bid``, ``ask``, ``bid_qty``, ``ask_qty``), signed and absolute delta,
    contract tick, timestamps and ``source``. Unknown values stay NaN — a
    missing quote must never read as 0 — and the whole chain is returned; no
    ATM window trim happens here.

    ``option_type`` is case-insensitive ``CE``/``PE``; anything else raises
    ``ValueError`` because silently picking a side would be a wrong trade.
    ``tick_size`` is copied from ``chain.tick_size`` (``None`` until a caller
    joins contract metadata) and must already be in premium-price units.
    """
    side = _to_text(option_type).upper()
    if side not in {"CE", "PE"}:
        raise ValueError(
            f"option_type must be 'CE' or 'PE', got {option_type!r}"
        )
    prefix = "call" if side == "CE" else "put"
    records: list[dict] = []
    for _, row in chain.rows.iterrows():
        delta_signed = _to_float(row.get(f"{prefix}_delta"))
        records.append(
            {
                "instrument_key": _to_text(row.get(f"{prefix}_instrument_key")),
                "expiry": chain.expiry,
                "option_type": side,
                "strike": _to_float(row.get("strike")),
                "spot": _to_float(chain.spot),
                "spot_is_genuine": bool(chain.spot_is_genuine),
                "ltp": _to_float(row.get(f"{prefix}_ltp")),
                "bid": _to_float(row.get(f"{prefix}_bid")),
                "ask": _to_float(row.get(f"{prefix}_ask")),
                "bid_qty": _to_float(row.get(f"{prefix}_bid_qty")),
                "ask_qty": _to_float(row.get(f"{prefix}_ask_qty")),
                "delta_signed": delta_signed,
                "delta_abs": (
                    abs(delta_signed) if math.isfinite(delta_signed) else np.nan
                ),
                "tick_size": chain.tick_size,
                "fetched_at": chain.fetched_at,
                "quote_at": chain.quote_at,
                "source": chain.source,
            }
        )
    return records


def infer_strike_step(strikes: Iterable[float] | pd.Series) -> int:
    """Infer the NIFTY strike interval (usually 50) from a strike list."""
    values = sorted(
        {
            float(strike)
            for strike in list(strikes)
            if math.isfinite(float(strike)) and float(strike) > 0
        }
    )
    if len(values) < 2:
        return 50
    diffs = [b - a for a, b in zip(values, values[1:]) if b > a]
    if not diffs:
        return 50
    step = int(round(min(diffs)))
    # Ignore accidental 1-point gaps in a malformed payload.
    if step < 5:
        step = int(round(float(np.median(diffs))))
    return max(5, step)


def at_money_strike(spot: float, step: int = 50) -> float:
    """Nearest strike to ``spot`` for a given strike interval."""
    if step <= 0:
        return float(spot)
    return round(float(spot) / step) * step


def _oi_value(value: Any) -> float:
    """Non-negative finite OI; NaN / Inf / negative legs read as 0."""
    number = _to_float(value, default=0.0)
    return number if number > 0.0 else 0.0


def compute_max_pain(rows: pd.DataFrame) -> float | None:
    """Classic max-pain strike: minimises option writers' aggregate loss.

    For each candidate strike ``K``::

        loss(K) = Σ callOI_i * max(0, K - strike_i)
                + Σ putOI_i  * max(0, strike_i - K)

    Uses OI in lakh or contracts — the scale does not affect the argmin.
    Missing (NaN / non-finite) or non-positive OI legs are ignored instead of
    poisoning every candidate total; ``None`` is returned when no strike has
    any usable OI at all.
    """
    if rows is None or len(rows) == 0:
        return None
    if "strike" not in rows.columns:
        return None
    frame = rows.dropna(subset=["strike"]).sort_values("strike")
    if frame.empty:
        return None
    strikes = frame["strike"].to_numpy(dtype=float)
    call_oi = pd.to_numeric(frame["call_oi"], errors="coerce").to_numpy(dtype=float)
    put_oi = pd.to_numeric(frame["put_oi"], errors="coerce").to_numpy(dtype=float)
    call_oi = np.where(np.isfinite(call_oi) & (call_oi > 0.0), call_oi, 0.0)
    put_oi = np.where(np.isfinite(put_oi) & (put_oi > 0.0), put_oi, 0.0)
    if not np.any(call_oi) and not np.any(put_oi):
        # Every candidate would score 0: there is no defensible argmin.
        return None
    best_strike = float(strikes[0])
    best_loss = float("inf")
    for candidate in strikes:
        call_loss = float(np.sum(call_oi * np.maximum(0.0, candidate - strikes)))
        put_loss = float(np.sum(put_oi * np.maximum(0.0, strikes - candidate)))
        total = call_loss + put_loss
        if total < best_loss:
            best_loss = total
            best_strike = float(candidate)
    return best_strike


def chain_to_pine_ladder(
    rows: pd.DataFrame,
    centre: float,
    strikes_each_side: int = 10,
    *,
    min_oi: float = 0.0,
) -> str:
    """Build ``strike:putOI:callOI,...`` (lakh) for the Pine Phase-3 input."""
    if rows is None or len(rows) == 0:
        return ""
    step = infer_strike_step(rows["strike"])
    atm = at_money_strike(float(centre), step)
    selected = rows.assign(_distance=(rows["strike"] - atm).abs()).sort_values(
        ["_distance", "strike"]
    )
    selected = selected.head(max(1, int(strikes_each_side) * 2 + 1)).sort_values("strike")
    parts: list[str] = []
    for _, row in selected.iterrows():
        # A missing leg must not render as ``nan``: the ladder parser would
        # drop the whole strike and the Phase-3 gate would block with
        # "nearest strike not found" instead of evaluating the available OI.
        put_oi = _oi_value(row.get("put_oi", 0.0))
        call_oi = _oi_value(row.get("call_oi", 0.0))
        if put_oi + call_oi < float(min_oi):
            continue
        parts.append(
            f"{int(round(float(row['strike'])))}:{put_oi:.2f}:{call_oi:.2f}"
        )
    return ",".join(parts)


def chain_summary(chain: OptionChain) -> dict:
    """KPI-ready summary of one chain snapshot."""
    rows = chain.rows
    return {
        "spot": float(chain.spot),
        "expiry": chain.expiry,
        "atm": chain.atm_strike,
        "pcr": chain.pcr,
        "call_oi": chain.total_call_oi,
        "put_oi": chain.total_put_oi,
        "max_pain": chain.max_pain,
        "strikes": int(len(rows)),
        "fetched_at": chain.fetched_at,
        "step": infer_strike_step(rows["strike"]),
    }


def nearest_expiry(expiries: Sequence[str], today: date | None = None) -> str | None:
    """Return the first expiry on or after ``today`` (or the first available)."""
    if not expiries:
        return None
    today = today or datetime.now(IST).date()
    parsed: list[tuple[date, str]] = []
    for expiry in expiries:
        try:
            parsed.append((datetime.strptime(str(expiry), "%Y-%m-%d").date(), str(expiry)))
        except ValueError:
            continue
    if not parsed:
        return str(expiries[0])
    future = [item for item in parsed if item[0] >= today]
    return (future or parsed)[0][1]


def save_chain_csv(chain: OptionChain, path) -> None:
    """Persist a snapshot for offline tests / later review."""
    from pathlib import Path

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    chain.rows.to_csv(target, index=False)


__all__ = [
    "NIFTY50_INSTRUMENT",
    "NIFTY50_SYMBOL",
    "CHAIN_COLUMNS",
    "NiftyOIError",
    "OptionChain",
    "fetch_expiries",
    "fetch_option_chain",
    "fetch_option_contracts",
    "parse_option_chain",
    "normalise_tick_size",
    "contract_tick_map",
    "iter_quote_records",
    "infer_strike_step",
    "at_money_strike",
    "compute_max_pain",
    "chain_to_pine_ladder",
    "chain_summary",
    "nearest_expiry",
    "save_chain_csv",
]
