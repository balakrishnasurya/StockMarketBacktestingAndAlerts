"""
test_nifty_oi.py — offline tests for the NIFTY 50 option-chain helpers.

The parser is tested against a faithful Upstox payload fixture, so no token or
network is needed. Set ``NIFTY_OI_LIVE=1`` to additionally smoke-test the real
read-only endpoint.
"""
from __future__ import annotations

import math
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd

import nifty_oi as oi


def _leg(oi_value: float, prev_oi: float, ltp: float, iv: float) -> dict:
    return {
        "instrument_key": "NSE_FO|TEST",
        "market_data": {
            "ltp": ltp,
            "close_price": ltp,
            "volume": 100000,
            "oi": oi_value,
            "bid_price": ltp - 0.5,
            "bid_qty": 75,
            "ask_price": ltp + 0.5,
            "ask_qty": 75,
            "prev_oi": prev_oi,
        },
        "option_greeks": {"delta": 0.5, "iv": iv, "theta": -1.0},
    }


def fixture_payload() -> dict:
    return {
        "status": "success",
        "data": [
            {
                "expiry": "2026-11-26",
                "pcr": 1.1,
                "strike_price": 25500,
                "underlying_key": "NSE_INDEX|Nifty 50",
                "underlying_spot_price": 25620.0,
                "call_options": _leg(5_000_000, 4_000_000, 180.0, 12.0),
                "put_options": _leg(4_000_000, 4_500_000, 70.0, 13.0),
            },
            {
                "expiry": "2026-11-26",
                "pcr": 1.1,
                "strike_price": 25600,
                "underlying_key": "NSE_INDEX|Nifty 50",
                "underlying_spot_price": 25620.0,
                "call_options": _leg(8_000_000, 7_000_000, 120.0, 12.5),
                "put_options": _leg(6_000_000, 5_000_000, 95.0, 13.5),
            },
            {
                "expiry": "2026-11-26",
                "pcr": 1.1,
                "strike_price": 25700,
                "underlying_key": "NSE_INDEX|Nifty 50",
                "underlying_spot_price": 25620.0,
                "call_options": _leg(2_000_000, 2_200_000, 60.0, 13.0),
                "put_options": _leg(9_000_000, 8_000_000, 140.0, 14.0),
            },
        ],
    }


def test_parse_option_chain():
    chain = oi.parse_option_chain(fixture_payload())
    assert chain.expiry == "2026-11-26"
    assert math.isclose(chain.spot, 25620.0)
    assert len(chain.rows) == 3
    first = chain.rows.iloc[0]
    assert math.isclose(first["call_oi"], 50.0)
    assert math.isclose(first["put_oi"], 40.0)
    assert math.isclose(first["call_oi_change"], 10.0)
    assert math.isclose(first["put_oi_change"], -5.0)
    assert math.isclose(first["pcr"], 40.0 / 50.0)
    assert math.isclose(chain.total_call_oi, 150.0)
    assert math.isclose(chain.total_put_oi, 190.0)
    assert math.isclose(chain.pcr, 190.0 / 150.0)
    assert chain.atm_strike == 25600.0
    print("✅ test_parse_option_chain PASSED")


def test_chain_columns_are_append_only():
    """Existing columns keep their positions; new quote fields are appended."""
    assert oi.CHAIN_COLUMNS[:16] == [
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
    ]
    assert oi.CHAIN_COLUMNS[16:] == [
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
    assert oi.CHAIN_COLUMNS == list(dict.fromkeys(oi.CHAIN_COLUMNS))
    print("✅ test_chain_columns_are_append_only PASSED")


def test_parse_option_chain_retains_quotes():
    chain = oi.parse_option_chain(fixture_payload())
    first = chain.rows.iloc[0]
    assert first["call_instrument_key"] == "NSE_FO|TEST"
    assert first["put_instrument_key"] == "NSE_FO|TEST"
    assert math.isclose(first["call_bid"], 179.5)
    assert math.isclose(first["call_ask"], 180.5)
    assert math.isclose(first["put_bid"], 69.5)
    assert math.isclose(first["put_ask"], 70.5)
    assert math.isclose(first["call_bid_qty"], 75.0)
    assert math.isclose(first["call_ask_qty"], 75.0)
    assert math.isclose(first["put_bid_qty"], 75.0)
    assert math.isclose(first["put_ask_qty"], 75.0)
    # Existing parsing must be untouched.
    assert math.isclose(first["call_ltp"], 180.0)
    assert math.isclose(first["call_delta"], 0.5)
    assert math.isclose(first["call_iv"], 12.0)
    print("✅ test_parse_option_chain_retains_quotes PASSED")


def test_parse_option_chain_missing_quotes_are_nan_and_empty():
    """A missing price/qty must stay NaN and a missing key ``""`` — never 0."""
    payload = fixture_payload()
    call_md = payload["data"][0]["call_options"]["market_data"]
    for key in ("bid_price", "ask_price", "bid_qty", "ask_qty"):
        call_md.pop(key)
    payload["data"][0]["call_options"].pop("instrument_key")
    payload["data"][0]["put_options"]["market_data"]["bid_qty"] = None
    chain = oi.parse_option_chain(payload)
    row = chain.rows.iloc[0]
    for column in (
        "call_bid",
        "call_ask",
        "call_bid_qty",
        "call_ask_qty",
        "put_bid_qty",
    ):
        assert math.isnan(float(row[column])), column
    assert row["call_instrument_key"] == ""
    assert row["put_instrument_key"] == "NSE_FO|TEST"
    # 0.0 would be indistinguishable from a real zero quote.
    assert float(row["call_bid"]) != 0.0
    assert math.isclose(row["call_ltp"], 180.0)
    print("✅ test_parse_option_chain_missing_quotes_are_nan_and_empty PASSED")


def test_parse_option_chain_spot_provenance():
    genuine = oi.parse_option_chain(fixture_payload())
    assert genuine.spot_is_genuine is True
    assert math.isclose(genuine.spot, 25620.0)
    assert genuine.quote_at is None
    assert genuine.tick_size is None
    assert genuine.source == "upstox_option_chain"

    for bad_spot in (None, 0, 0.0, -5, float("nan"), float("inf"), "abc"):
        payload = fixture_payload()
        payload["data"][0]["underlying_spot_price"] = bad_spot
        fallback = oi.parse_option_chain(payload)
        assert fallback.spot_is_genuine is False, bad_spot
        assert math.isfinite(fallback.spot) and fallback.spot > 0, bad_spot
        assert math.isclose(fallback.spot, 25600.0), bad_spot
    print("✅ test_parse_option_chain_spot_provenance PASSED")


def test_parse_option_chain_reads_exchange_quote_timestamp():
    payload = fixture_payload()
    payload["data"][0]["exchange_timestamp"] = "2026-12-12T09:15:00+05:30"
    chain = oi.parse_option_chain(payload)
    assert chain.quote_at == datetime(2026, 12, 12, 3, 45, tzinfo=timezone.utc)

    payload = fixture_payload()
    payload["last_trade_time"] = "2026-12-12T09:16:00+05:30"
    chain = oi.parse_option_chain(payload)
    assert chain.quote_at == datetime(2026, 12, 12, 3, 46, tzinfo=timezone.utc)

    # Free-form text, numeric epochs and bare dates are not quote timestamps:
    # an invented observation time is worse than an honest unknown.
    for junk in ("not-a-timestamp", 1765521900, "2026-12-12", None, float("nan")):
        payload = fixture_payload()
        payload["data"][0]["last_trade_time"] = junk
        payload["exchange_timestamp"] = junk
        assert oi.parse_option_chain(payload).quote_at is None, junk
    print("✅ test_parse_option_chain_reads_exchange_quote_timestamp PASSED")


def test_parse_rejects_empty_payload():
    try:
        oi.parse_option_chain({"status": "success", "data": []})
    except oi.NiftyOIError:
        pass
    else:
        raise AssertionError("empty payload must raise NiftyOIError")
    print("✅ test_parse_rejects_empty_payload PASSED")


def test_infer_strike_step_and_atm():
    assert oi.infer_strike_step([25500, 25550, 25600]) == 50
    assert oi.infer_strike_step([25500, 25600, 25700]) == 100
    assert oi.infer_strike_step([25500]) == 50
    assert oi.at_money_strike(25624.0, 50) == 25600.0
    assert oi.at_money_strike(25626.0, 50) == 25650.0
    assert oi.at_money_strike(25624.0, 0) == 25624.0
    print("✅ test_infer_strike_step_and_atm PASSED")


def test_normalise_tick_size():
    assert math.isclose(oi.normalise_tick_size(5), 0.05)
    assert math.isclose(oi.normalise_tick_size(5.0), 0.05)
    assert math.isclose(oi.normalise_tick_size(1), 0.01)
    assert math.isclose(oi.normalise_tick_size(0.05), 0.05)
    assert math.isclose(oi.normalise_tick_size("5"), 0.05)
    for unusable in (None, 0, 0.0, -1, -0.05, float("nan"), float("inf"), "abc", ""):
        assert oi.normalise_tick_size(unusable) is None, unusable
    print("✅ test_normalise_tick_size PASSED")


def _contract_payload() -> dict:
    return {
        "status": "success",
        "data": [
            {
                "instrument_key": "NSE_FO|NIFTY26DEC25600CE",
                "expiry": "2026-12-15",
                "strike_price": 25600,
                "instrument_type": "CE",
                "tick_size": 5,
                "lot_size": 75,
                "trading_symbol": "NIFTY 15 DEC 25600 CE",
                "underlying_key": "NSE_INDEX|Nifty 50",
            },
            {
                "instrument_key": "NSE_FO|NIFTY26DEC25600PE",
                "expiry": "2026-12-15",
                "strike_price": 25600,
                "instrument_type": "PE",
                "tick_size": 5,
                "lot_size": 75,
                "trading_symbol": "NIFTY 15 DEC 25600 PE",
                "underlying_key": "NSE_INDEX|Nifty 50",
            },
            {
                "instrument_key": "NSE_FO|NIFTY26DEC25500CE",
                "expiry": "2026-12-15",
                "strike_price": 25500,
                "instrument_type": "ce",
                "lot_size": 75,
                "trading_symbol": "NIFTY 15 DEC 25500 CE",
                "underlying_key": "NSE_INDEX|Nifty 50",
            },
            {
                "instrument_key": "NSE_FO|NIFTY26DECBAD",
                "expiry": "2026-12-15",
                "strike_price": 0,
                "instrument_type": "CE",
                "tick_size": 5,
                "lot_size": 75,
            },
        ],
    }


def test_fetch_option_contracts_normalises_metadata():
    calls: list[tuple] = []
    responses = [_contract_payload(), {"status": "success", "data": []}]

    def fake_safe_get(url, params, *, label):
        calls.append((url, dict(params), label))
        return responses.pop(0)

    original = oi._safe_get
    oi._safe_get = fake_safe_get
    try:
        contracts = oi.fetch_option_contracts(expiry="2026-12-15")
        empty = oi.fetch_option_contracts()
    finally:
        oi._safe_get = original

    assert calls[0][0] == oi.OPTION_CONTRACT_URL
    assert calls[0][1]["expiry_date"] == "2026-12-15"
    assert calls[0][2] == "Option Contracts"
    assert "expiry_date" not in calls[1][1]
    assert empty == []

    assert len(contracts) == 3, contracts  # non-positive strike skipped
    ce = contracts[0]
    assert ce == {
        "instrument_key": "NSE_FO|NIFTY26DEC25600CE",
        "expiry": "2026-12-15",
        "strike": 25600.0,
        "option_type": "CE",
        "tick_size": 0.05,
        "raw_tick_size": 5.0,
        "lot_size": 75.0,
        "trading_symbol": "NIFTY 15 DEC 25600 CE",
        "underlying_key": "NSE_INDEX|Nifty 50",
    }
    assert contracts[1]["option_type"] == "PE"
    assert contracts[2]["option_type"] == "CE"  # lowercase input normalised
    assert contracts[2]["tick_size"] is None
    assert math.isnan(contracts[2]["raw_tick_size"])

    tick_map = oi.contract_tick_map(contracts)
    assert tick_map == {
        "NSE_FO|NIFTY26DEC25600CE": 0.05,
        "NSE_FO|NIFTY26DEC25600PE": 0.05,
    }
    assert oi.contract_tick_map([]) == {}
    assert oi.contract_tick_map(
        [
            {"instrument_key": "", "tick_size": 5},
            {"instrument_key": "NSE_FO|NO_TICK", "tick_size": None},
            {"instrument_key": "NSE_FO|ZERO", "tick_size": 0},
        ]
    ) == {}
    print("✅ test_fetch_option_contracts_normalises_metadata PASSED")


def test_iter_quote_records_ce_and_pe():
    payload = fixture_payload()
    payload["data"][0]["put_options"]["option_greeks"]["delta"] = -0.4
    payload["data"][0]["put_options"]["market_data"].pop("bid_price")
    payload["data"][2]["call_options"]["option_greeks"]["delta"] = None
    chain = oi.parse_option_chain(payload)

    ce = oi.iter_quote_records(chain, "ce")  # case-insensitive
    assert len(ce) == len(chain.rows) == 3, "the full chain must be preserved"
    assert [record["strike"] for record in ce] == [25500.0, 25600.0, 25700.0]
    first = ce[0]
    assert first["option_type"] == "CE"
    assert first["instrument_key"] == "NSE_FO|TEST"
    assert first["expiry"] == "2026-11-26"
    assert first["spot"] == 25620.0
    assert first["spot_is_genuine"] is True
    assert first["ltp"] == 180.0
    assert first["bid"] == 179.5
    assert first["ask"] == 180.5
    assert first["bid_qty"] == 75.0
    assert first["ask_qty"] == 75.0
    assert first["delta_signed"] == 0.5
    assert first["delta_abs"] == 0.5
    assert first["tick_size"] is None
    assert first["fetched_at"] is chain.fetched_at
    assert first["quote_at"] is None
    assert first["source"] == "upstox_option_chain"
    assert math.isnan(ce[2]["delta_signed"])
    assert math.isnan(ce[2]["delta_abs"])

    pe = oi.iter_quote_records(chain, "PE")
    assert [record["strike"] for record in pe] == [25500.0, 25600.0, 25700.0]
    assert pe[0]["option_type"] == "PE"
    assert pe[0]["delta_signed"] == -0.4
    assert math.isclose(pe[0]["delta_abs"], 0.4)
    assert math.isnan(pe[0]["bid"]), "missing bid must stay NaN, never 0"
    assert pe[0]["ask"] == 70.5

    chain.tick_size = 0.05
    assert oi.iter_quote_records(chain, "CE")[0]["tick_size"] == 0.05
    print("✅ test_iter_quote_records_ce_and_pe PASSED")


def test_iter_quote_records_rejects_unknown_side():
    chain = oi.parse_option_chain(fixture_payload())
    for bad in ("BOTH", "", None, "XX", "CALL"):
        try:
            oi.iter_quote_records(chain, bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} must raise ValueError")
    print("✅ test_iter_quote_records_rejects_unknown_side PASSED")


def test_max_pain():
    rows = oi.parse_option_chain(fixture_payload()).rows
    # OI in lakh: calls 50/80/20, puts 40/60/90 at 25500/25600/25700.
    # Candidate 25600: calls 50*100 + 20*100 = 7,000; puts 40*100 = 4,000 → 11,000
    # Candidate 25500: calls 80*100 + 20*200 = 12,000; puts 0       → 12,000
    # Candidate 25700: calls 50*200 + 80*100 = 18,000; puts 14,000 → 32,000
    assert oi.compute_max_pain(rows) == 25600.0
    assert oi.compute_max_pain(rows.iloc[0:0]) is None
    print("✅ test_max_pain PASSED")


def test_max_pain_ignores_nan_and_zero_oi():
    """A NaN or all-zero OI surface must not collapse max pain to the lowest strike."""
    rows = pd.DataFrame(
        {
            "strike": [25000.0, 25050.0, 25100.0],
            "call_oi": [50.0, 0.0, 30.0],
            "put_oi": [40.0, float("nan"), 90.0],
        }
    )
    # With the NaN leg read as 0 the losses are 9000 / 7000 / 5000.
    assert oi.compute_max_pain(rows) == 25100.0
    filled = rows.assign(put_oi=rows["put_oi"].fillna(0.0))
    assert oi.compute_max_pain(filled) == 25100.0
    assert oi.compute_max_pain(rows.assign(call_oi=0.0, put_oi=0.0)) is None
    all_nan = rows.assign(call_oi=float("nan"), put_oi=float("nan"))
    assert oi.compute_max_pain(all_nan) is None
    print("✅ test_max_pain_ignores_nan_and_zero_oi PASSED")


def test_chain_to_pine_ladder():
    chain = oi.parse_option_chain(fixture_payload())
    text = oi.chain_to_pine_ladder(chain.rows, chain.spot, strikes_each_side=1)
    parts = text.split(",")
    assert parts == [
        "25500:40.00:50.00",
        "25600:60.00:80.00",
        "25700:90.00:20.00",
    ], parts
    assert oi.chain_to_pine_ladder(chain.rows.iloc[0:0], 25600) == ""
    print("✅ test_chain_to_pine_ladder PASSED")


def test_chain_to_pine_ladder_sanitises_missing_oi():
    """A missing leg must become 0, not a ``nan`` token that drops the strike."""
    payload = fixture_payload()
    payload["data"][1]["call_options"]["market_data"]["oi"] = None
    chain = oi.parse_option_chain(payload)
    assert math.isnan(float(chain.rows.loc[1, "call_oi"]))
    text = oi.chain_to_pine_ladder(chain.rows, chain.spot, strikes_each_side=1)
    assert "nan" not in text.lower(), text
    assert text.split(",") == [
        "25500:40.00:50.00",
        "25600:60.00:0.00",
        "25700:90.00:20.00",
    ], text
    print("✅ test_chain_to_pine_ladder_sanitises_missing_oi PASSED")


def test_nearest_expiry():
    expiries = ["2026-11-26", "2026-12-03", "2026-12-10"]
    assert oi.nearest_expiry(expiries, date(2026, 11, 21)) == "2026-11-26"
    assert oi.nearest_expiry(expiries, date(2026, 11, 27)) == "2026-12-03"
    assert oi.nearest_expiry([], date(2026, 11, 21)) is None
    print("✅ test_nearest_expiry PASSED")


def test_chain_summary():
    chain = oi.parse_option_chain(fixture_payload())
    summary = oi.chain_summary(chain)
    assert summary["spot"] == 25620.0
    assert summary["atm"] == 25600.0
    assert math.isclose(summary["pcr"], 190.0 / 150.0)
    assert summary["max_pain"] == 25600.0
    assert summary["strikes"] == 3
    print("✅ test_chain_summary PASSED")


def test_live_chain_smoke():
    """Opt-in read-only smoke test against the real Upstox endpoint."""
    if os.getenv("NIFTY_OI_LIVE") != "1":
        print("⏭️  test_live_chain_smoke skipped (set NIFTY_OI_LIVE=1)")
        return
    expiries = oi.fetch_expiries()
    assert expiries, "no active NIFTY expiries returned"
    expiry = oi.nearest_expiry(expiries)
    chain = oi.fetch_option_chain(expiry)
    assert len(chain.rows) > 20
    assert chain.spot > 0
    assert chain.pcr is not None and chain.pcr > 0
    assert chain.max_pain is not None
    print(
        f"  live chain: {chain.expiry} spot {chain.spot:.2f} "
        f"ATM {chain.atm_strike:.0f} PCR {chain.pcr:.2f} max-pain {chain.max_pain:.0f}"
    )
    print("✅ test_live_chain_smoke PASSED")


if __name__ == "__main__":
    failures = 0
    tests = [
        test_parse_option_chain,
        test_chain_columns_are_append_only,
        test_parse_option_chain_retains_quotes,
        test_parse_option_chain_missing_quotes_are_nan_and_empty,
        test_parse_option_chain_spot_provenance,
        test_parse_option_chain_reads_exchange_quote_timestamp,
        test_parse_rejects_empty_payload,
        test_infer_strike_step_and_atm,
        test_normalise_tick_size,
        test_fetch_option_contracts_normalises_metadata,
        test_iter_quote_records_ce_and_pe,
        test_iter_quote_records_rejects_unknown_side,
        test_max_pain,
        test_max_pain_ignores_nan_and_zero_oi,
        test_chain_to_pine_ladder,
        test_chain_to_pine_ladder_sanitises_missing_oi,
        test_nearest_expiry,
        test_chain_summary,
        test_live_chain_smoke,
    ]
    for test in tests:
        try:
            test()
        except Exception as exc:  # noqa: BLE001
            failures += 1
            import traceback

            traceback.print_exc()
            print(f"❌ {test.__name__}: {type(exc).__name__}: {exc}")
    print("\n" + ("ALL OI TESTS PASSED ✅" if not failures else f"{failures} FAILED ❌"))
    raise SystemExit(1 if failures else 0)
