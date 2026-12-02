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
from datetime import date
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
        test_parse_rejects_empty_payload,
        test_infer_strike_step_and_atm,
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
