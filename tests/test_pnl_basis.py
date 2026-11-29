"""
test_pnl_basis.py — unit tests for the gross / net P&L switch.

The Today's P&L page defaults to **gross** P&L and only deducts the estimated
charges when the "Apply charges" toggle is on. All of that arithmetic lives in
``pnl_basis.position_metrics``; these tests pin the rupee-level behaviour so
the dashboard, ledgers and CSV export cannot drift apart.
"""
import sys
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pnl_basis import estimate_charges, position_metrics


def _settled(**overrides):
    entry = {
        "side": "BUY",
        "entry_price": 100.0,
        "exit_price": 110.0,
        "qty": 100,
        "notional": 10000.0,
        "costs": 20.0,
        "gross_pnl": 1000.0,
        "net_pnl": 980.0,
        "settled": True,
    }
    entry.update(overrides)
    return entry


def _open(**overrides):
    entry = {
        "side": "BUY",
        "entry_price": 100.0,
        "qty": 10,
        "notional": 1000.0,
        "settled": False,
    }
    entry.update(overrides)
    return entry


def test_estimate_charges_both_legs():
    assert estimate_charges(10, 100.0, cost_per_side=0.001) == 2.0
    assert estimate_charges(100, 250.0, cost_per_side=0.001) == 50.0
    assert estimate_charges(0, 100.0) == 0.0
    assert estimate_charges(10, None) == 0.0


def test_settled_gross_is_default():
    view = position_metrics(_settled())
    assert view["basis"] == "gross"
    assert view["gross"] == 1000.0
    assert view["charges"] == 20.0
    assert view["net"] == 980.0
    assert view["total"] == 1000.0
    assert view["realised"] == 1000.0
    assert view["unrealised"] is None
    assert view["return_pct"] == 10.0


def test_settled_net_when_charges_applied():
    view = position_metrics(_settled(), include_charges=True)
    assert view["basis"] == "net"
    assert view["gross"] == 1000.0
    assert view["net"] == 980.0
    assert view["total"] == 980.0
    assert view["realised"] == 980.0
    assert view["return_pct"] == 9.8


def test_open_long_derives_gross_then_net():
    gross = position_metrics(_open(), mark_price=105.0)
    assert gross["mark"] == 105.0
    assert gross["gross_unrealised"] == 50.0
    assert gross["charges"] == 2.0
    assert gross["total"] == 50.0
    assert gross["unrealised"] == 50.0
    assert gross["return_pct"] == 5.0

    net = position_metrics(_open(), mark_price=105.0, include_charges=True)
    assert net["gross_unrealised"] == 50.0
    assert net["net_unrealised"] == 48.0
    assert net["total"] == 48.0
    assert net["unrealised"] == 48.0
    assert net["return_pct"] == 4.8


def test_open_short_is_direction_aware():
    view = position_metrics(_open(side="SELL"), mark_price=95.0)
    assert view["gross_unrealised"] == 50.0
    assert view["total"] == 50.0


def test_legacy_settled_row_backfills_gross():
    entry = _settled(gross_pnl=None, net_pnl=980.0, costs=20.0)
    view = position_metrics(entry)
    assert view["gross"] == 1000.0
    assert view["net"] == 980.0
    assert view["total"] == 1000.0

    applied = position_metrics(entry, include_charges=True)
    assert applied["total"] == 980.0


def test_charges_can_be_inferred_from_gross_and_net():
    view = position_metrics(_settled(costs=None))
    assert view["charges"] == 20.0
    assert view["net"] == 980.0


def test_negative_pnl_stays_negative_after_charges():
    entry = _settled(
        exit_price=95.0, gross_pnl=-500.0, net_pnl=-520.0,
        side="BUY",
    )
    view = position_metrics(entry)
    assert view["total"] == -500.0
    applied = position_metrics(entry, include_charges=True)
    assert applied["total"] == -520.0


def test_open_without_mark_has_no_pnl_and_no_fake_charges():
    view = position_metrics(_open(), mark_price=None)
    assert view["mark"] is None
    assert view["gross"] == 0.0
    assert view["charges"] == 0.0
    assert view["net"] == 0.0
    assert view["total"] == 0.0
    assert view["unrealised"] is None


def test_empty_pnl_row_does_not_invent_charges():
    entry = {
        "side": "BUY",
        "entry_price": 100.0,
        "qty": 10,
        "notional": 1000.0,
        "costs": 2.0,
        "settled": True,
    }
    view = position_metrics(entry, include_charges=True)
    assert view["gross"] == 0.0
    assert view["charges"] == 0.0
    assert view["total"] == 0.0


if __name__ == "__main__":
    failures = 0
    tests = (
        test_estimate_charges_both_legs,
        test_settled_gross_is_default,
        test_settled_net_when_charges_applied,
        test_open_long_derives_gross_then_net,
        test_open_short_is_direction_aware,
        test_legacy_settled_row_backfills_gross,
        test_charges_can_be_inferred_from_gross_and_net,
        test_negative_pnl_stays_negative_after_charges,
        test_open_without_mark_has_no_pnl_and_no_fake_charges,
        test_empty_pnl_row_does_not_invent_charges,
    )
    for test in tests:
        try:
            test()
            print(f"✅ {test.__name__}")
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"❌ {test.__name__}: {type(exc).__name__}: {exc}")
    raise SystemExit(1 if failures else 0)
