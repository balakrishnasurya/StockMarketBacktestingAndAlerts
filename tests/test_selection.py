"""
test_selection.py — Offline tests for the read-time setup books.

Proves:
  (a) BOOK_ALL keeps every journal row
  (b) BOOK_CANDLE collapses engines that fire on the same trigger candle
  (c) BOOK_STOCK keeps only the first trigger per stock per day, flags the rest
      as duplicate / confirmation, and never mutates the journal rows
  (d) "first" is decided by entry time, not by input order, with a stable tie-break
  (e) undated rows and unknown books are handled safely
"""
import sys
from pathlib import Path

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

sys.path.insert(0, str(Path(__file__).parent.parent))

import selection

DAY = "2026-11-16"


def row(symbol, strategy, hhmm, date=DAY, pnl=0.0, row_id=None, side="BUY"):
    ts = f"{date}T{hhmm}:00+05:30"
    return {
        "id": row_id or f"{date}|{symbol}|{strategy}|{side}|{date}T{hhmm}",
        "date": date,
        "symbol": symbol,
        "strategy": strategy,
        "side": side,
        "entry_time": ts,
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "net_pnl": pnl,
    }


def roles(pairs):
    return {entry["id"]: role for entry, role in pairs}


def test_all_book_keeps_every_row():
    entries = [
        row("ABC", "three_candle_bullish", "09:50"),
        row("ABC", "h5_adaptive_master", "09:50"),
        row("ABC", "vwap_bullish", "12:10"),
    ]
    assert selection.select_entries(entries, selection.BOOK_ALL) == entries
    pairs = selection.classify(entries, selection.BOOK_ALL)
    assert all(role == selection.ROLE_ACTIVE for _, role in pairs)
    print("✅ all-engines book keeps every row")


def test_candle_book_collapses_same_candle_engines():
    entries = [
        row("ABC", "three_candle_bullish", "09:50"),
        row("ABC", "h5_adaptive_master", "09:50"),
        row("ABC", "h1_pyramid", "09:50"),
        row("ABC", "vwap_bullish", "12:10"),
    ]
    picked = selection.select_entries(entries, selection.BOOK_CANDLE)
    assert len(picked) == 2
    assert [e["entry_time"][11:16] for e in picked] == ["09:50", "12:10"]
    assert roles(selection.classify(entries, selection.BOOK_CANDLE)) == {
        entries[0]["id"]: selection.ROLE_ACTIVE,
        entries[1]["id"]: selection.ROLE_DUPLICATE,
        entries[2]["id"]: selection.ROLE_DUPLICATE,
        entries[3]["id"]: selection.ROLE_ACTIVE,
    }
    print("✅ one-per-candle book collapses duplicate engines")


def test_stock_book_keeps_first_trigger_only():
    entries = [
        row("ABC", "three_candle_bullish", "09:50", pnl=-194.0),
        row("ABC", "h5_adaptive_master", "09:50", pnl=-194.0),
        row("ABC", "vwap_bullish", "12:10", pnl=26.0),
        row("ABC", "h1_pyramid", "12:10", pnl=26.0),
        row("XYZ", "h2_confirm_extend", "09:35", pnl=-130.0),
    ]
    picked = selection.select_entries(entries, selection.BOOK_STOCK)
    assert len(picked) == 2
    assert {e["symbol"] for e in picked} == {"ABC", "XYZ"}
    assert {e["entry_time"][11:16] for e in picked} == {"09:50", "09:35"}
    got = roles(selection.classify(entries, selection.BOOK_STOCK))
    assert got[entries[0]["id"]] == selection.ROLE_ACTIVE
    assert got[entries[1]["id"]] == selection.ROLE_DUPLICATE
    assert got[entries[2]["id"]] == selection.ROLE_CONFIRMATION
    assert got[entries[3]["id"]] == selection.ROLE_CONFIRMATION
    assert got[entries[4]["id"]] == selection.ROLE_ACTIVE
    print("✅ one-per-stock book keeps only the first trigger")


def test_first_is_by_time_not_input_order():
    entries = [
        row("ABC", "vwap_bullish", "12:10"),
        row("ABC", "three_candle_bullish", "09:50"),
        row("ABC", "h1_pyramid", "13:05"),
    ]
    picked = selection.select_entries(entries, selection.BOOK_STOCK)
    assert len(picked) == 1
    assert picked[0]["entry_time"][11:16] == "09:50"
    print("✅ first setup is chosen by entry time, not input order")


def test_exact_tie_breaks_by_registry_order():
    entries = [
        row("ABC", "h5_adaptive_master", "09:50"),
        row("ABC", "three_candle_bullish", "09:50"),
        row("ABC", "vwap_bullish", "09:50"),
    ]
    picked = selection.select_entries(entries, selection.BOOK_STOCK)
    assert len(picked) == 1
    assert picked[0]["strategy"] == "three_candle_bullish"
    print("✅ exact entry-time ties break by registry order")


def test_rows_are_not_mutated():
    entries = [row("ABC", "three_candle_bullish", "09:50")]
    snapshot = [dict(entry) for entry in entries]
    order = list(entries)
    selection.classify(entries, selection.BOOK_STOCK)
    selection.select_entries(entries, selection.BOOK_CANDLE)
    assert entries == snapshot
    assert entries == order
    print("✅ selection never mutates the journal rows")


def test_undated_rows_sort_last():
    undated = {
        "id": "undated",
        "date": DAY,
        "symbol": "ABC",
        "strategy": "vwap_bullish",
        "side": "BUY",
        "entry_time": None,
        "net_pnl": 5.0,
    }
    entries = [undated, row("ABC", "three_candle_bullish", "10:00")]
    picked = selection.select_entries(entries, selection.BOOK_STOCK)
    assert [e["id"] for e in picked] == [entries[1]["id"]]
    got = roles(selection.classify(entries, selection.BOOK_STOCK))
    assert got["undated"] == selection.ROLE_CONFIRMATION
    print("✅ undated rows never win the first-setup rule")


def test_counts_and_unknown_book():
    entries = [
        row("ABC", "three_candle_bullish", "09:50"),
        row("ABC", "h5_adaptive_master", "09:50"),
        row("ABC", "vwap_bullish", "12:10"),
    ]
    assert selection.counts(entries) == {"rows": 3, "candles": 2, "stocks": 1}
    try:
        selection.select_entries(entries, "nope")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown book must raise ValueError")
    print("✅ counts are correct and unknown books raise")


def test_book_totals_are_sums_of_selected_rows():
    entries = [
        row("ABC", "three_candle_bullish", "09:50", pnl=-194.0),
        row("ABC", "h5_adaptive_master", "09:50", pnl=-194.0),
        row("ABC", "vwap_bullish", "12:10", pnl=26.0),
        row("XYZ", "h2_confirm_extend", "09:35", pnl=-130.0),
    ]
    def total(book):
        return round(sum(float(e.get("net_pnl") or 0) for e in selection.select_entries(entries, book)), 2)
    assert total(selection.BOOK_ALL) == -492.0
    assert total(selection.BOOK_CANDLE) == -298.0
    assert total(selection.BOOK_STOCK) == -324.0
    print("✅ book totals are sums of the selected rows")


if __name__ == "__main__":
    print("=" * 60)
    print("SETUP SELECTION TESTS")
    print("=" * 60)
    test_all_book_keeps_every_row()
    test_candle_book_collapses_same_candle_engines()
    test_stock_book_keeps_first_trigger_only()
    test_first_is_by_time_not_input_order()
    test_exact_tie_breaks_by_registry_order()
    test_rows_are_not_mutated()
    test_undated_rows_sort_last()
    test_counts_and_unknown_book()
    test_book_totals_are_sums_of_selected_rows()
    print("\nALL SETUP SELECTION TESTS PASSED ✅")
