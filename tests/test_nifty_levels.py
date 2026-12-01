"""Offline tests for the curated Phase-1 level store and the ladder override."""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

import nifty_three_phase as n3
from config import IST
from services import nifty_levels as lv
from services import store


SESSION = "2026-11-30"


def make_ladder(
    prices_tags: list[tuple[float, str]],
    *,
    close: float = 25_600.0,
    built_at: str = "2026-11-30 09:20:00",
) -> n3.Ladder:
    levels = [
        n3.Level(
            price=float(price),
            tag=tag,
            depth=1,
            touches=5,
            major=("W" in tag),
        )
        for price, tag in prices_tags
    ]
    return n3.Ladder(
        levels=levels,
        aux=[],
        close=float(close),
        built_at=pd.Timestamp(built_at, tz=IST),
        tree_count=0,
        anchors=n3.Anchors(
            weekly_high=26_000.0,
            weekly_low=25_000.0,
            daily_high=25_900.0,
            daily_low=25_200.0,
            micro_high=25_700.0,
            micro_low=25_400.0,
        ),
    )


def base_ladder() -> n3.Ladder:
    return make_ladder([(25_500.0, "W"), (25_650.0, "D"), (25_750.0, "M")])


def row_by_price(state: dict, price: float) -> dict:
    return next(
        item
        for item in state["curated"]["items"]
        if abs(float(item["price"]) - price) < 0.01
    )


# ─────────────────────────────────────────────────────────────────────────────
# Seeding and reading
# ─────────────────────────────────────────────────────────────────────────────


def test_seed_copies_auto_levels(isolated_state):
    auto = base_ladder()
    result = lv.seed_session(SESSION, auto)
    assert result["ok"] is True
    assert result["seeded"] is True

    state = lv.levels_state(SESSION, auto)
    assert state["counts"]["auto"] == 3
    assert state["counts"]["curated"] == 3
    assert [item["price"] for item in state["curated"]["items"]] == [
        25_500.0,
        25_650.0,
        25_750.0,
    ]
    assert all(item["origin"] == "auto" for item in state["curated"]["items"])

    curated = lv.curated_ladder(SESSION, auto)
    assert curated is not None
    assert curated.prices() == [25_500.0, 25_650.0, 25_750.0]
    assert all(level.source == "curated" for level in curated.levels)


def test_seed_is_idempotent_and_does_not_overwrite_edits(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    state = lv.levels_state(SESSION, auto)
    target = row_by_price(state, 25_650.0)
    lv.update_level(SESSION, target["id"], price=25_660.0)

    again = lv.seed_session(SESSION, auto)
    assert again["created"] is False
    state = lv.levels_state(SESSION, auto)
    assert row_by_price(state, 25_660.0)["edited"] is True


# ─────────────────────────────────────────────────────────────────────────────
# Lock / edit / add / remove / restore
# ─────────────────────────────────────────────────────────────────────────────


def test_locked_level_cannot_be_edited(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    target = row_by_price(lv.levels_state(SESSION, auto), 25_650.0)

    assert lv.lock_level(SESSION, target["id"], True)["ok"] is True
    denied = lv.update_level(SESSION, target["id"], price=25_660.0)
    assert denied["ok"] is False
    assert "unlock" in denied["error"].lower()

    assert lv.lock_level(SESSION, target["id"], False)["ok"] is True
    allowed = lv.update_level(SESSION, target["id"], price=25_660.0)
    assert allowed["ok"] is True
    assert allowed["level"]["price"] == 25_660.0
    assert allowed["level"]["edited"] is True


def test_update_rejects_duplicate_and_out_of_band(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    target = row_by_price(lv.levels_state(SESSION, auto), 25_650.0)

    duplicate = lv.update_level(SESSION, target["id"], price=25_500.5)
    assert duplicate["ok"] is False
    assert "already" in duplicate["error"].lower()

    far = lv.update_level(SESSION, target["id"], price=22_000.0, spot=25_600.0)
    assert far["ok"] is False
    assert "within" in far["error"].lower()


def test_add_level_and_manual_counts(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    added = lv.add_level(SESSION, 25_600.0, tag="sup", note="my level")
    assert added["ok"] is True
    assert added["level"]["origin"] == "manual"
    assert added["level"]["tag"] == "SUP"
    assert added["level"]["note"] == "my level"

    state = lv.levels_state(SESSION, auto)
    assert state["counts"]["curated"] == 4
    assert state["counts"]["manual"] == 1
    assert state["counts"]["edited"] == 0


def test_remove_and_restore_auto_level(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    target = row_by_price(lv.levels_state(SESSION, auto), 25_650.0)
    deleted = lv.remove_level(SESSION, target["id"])
    assert deleted["ok"] is True

    state = lv.levels_state(SESSION, auto)
    assert state["counts"]["curated"] == 2
    assert state["counts"]["removed"] == 1
    removed = state["curated"]["removed"][0]
    assert removed["price"] == 25_650.0

    restored = lv.restore_level(SESSION, removed["id"], auto)
    assert restored["ok"] is True
    state = lv.levels_state(SESSION, auto)
    assert state["counts"]["curated"] == 3
    assert state["counts"]["removed"] == 0
    assert row_by_price(state, 25_650.0)["origin"] == "auto"


def test_reset_reseeds_from_auto(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    state = lv.levels_state(SESSION, auto)
    target = row_by_price(state, 25_650.0)
    lv.update_level(SESSION, target["id"], price=25_660.0)

    reset = lv.reset_session(SESSION)
    assert reset["ok"] is True
    state = lv.levels_state(SESSION, auto)
    assert state["counts"]["curated"] == 3
    assert state["counts"]["edited"] == 0
    assert row_by_price(state, 25_650.0)["price"] == 25_650.0


# ─────────────────────────────────────────────────────────────────────────────
# Sync
# ─────────────────────────────────────────────────────────────────────────────


def test_sync_adds_new_levels_and_follows_untouched(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)

    changed = make_ladder([(25_505.0, "W"), (25_650.0, "D"), (25_750.0, "M"), (25_900.0, "P")])
    result = lv.sync_session(SESSION, changed)
    assert result["ok"] is True
    assert result["added"] == 1

    state = lv.levels_state(SESSION, changed)
    assert state["counts"]["curated"] == 4
    assert any(abs(item["price"] - 25_505.0) < 0.01 for item in state["curated"]["items"])
    assert any(abs(item["price"] - 25_900.0) < 0.01 for item in state["curated"]["items"])


def test_sync_keeps_locked_and_edited_levels(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    state = lv.levels_state(SESSION, auto)
    locked = row_by_price(state, 25_500.0)
    edited = row_by_price(state, 25_650.0)
    lv.lock_level(SESSION, locked["id"], True)
    lv.update_level(SESSION, edited["id"], price=25_660.0)

    changed = make_ladder([(25_510.0, "W"), (25_680.0, "D"), (25_750.0, "M")])
    lv.sync_session(SESSION, changed)

    state = lv.levels_state(SESSION, changed)
    assert row_by_price(state, 25_500.0)["locked"] is True
    assert row_by_price(state, 25_500.0)["price"] == 25_500.0
    assert row_by_price(state, 25_660.0)["edited"] is True


def test_sync_does_not_resurrect_removed_level(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    target = row_by_price(lv.levels_state(SESSION, auto), 25_650.0)
    lv.remove_level(SESSION, target["id"])

    lv.sync_session(SESSION, auto)
    state = lv.levels_state(SESSION, auto)
    assert state["counts"]["removed"] == 1
    assert all(
        abs(float(item["price"]) - 25_650.0) > 0.01
        for item in state["curated"]["items"]
    )


# ─────────────────────────────────────────────────────────────────────────────
# Settings
# ─────────────────────────────────────────────────────────────────────────────


def test_clean_level_tracks():
    assert store.clean_level_tracks(["curated", "bogus", "auto"]) == [
        "curated",
        "auto",
    ]
    assert store.clean_level_tracks([]) == ["auto"]
    assert store.clean_level_tracks("curated,auto") == ["curated", "auto"]
    assert store.clean_level_tracks(None) == ["auto"]


# ─────────────────────────────────────────────────────────────────────────────
# Ladder override in the Phase-2 simulation
# ─────────────────────────────────────────────────────────────────────────────


def make_candles(rows: list[tuple[float, float, float, float]]) -> pd.DataFrame:
    t0 = pd.Timestamp("2026-11-30 09:15:00", tz=IST)
    return pd.DataFrame(
        [
            {
                "timestamp": t0 + pd.Timedelta(minutes=5 * i),
                "open": open_,
                "high": high,
                "low": low,
                "close": close,
                "volume": 0.0,
            }
            for i, (open_, high, low, close) in enumerate(rows)
        ]
    )


def pattern_config() -> n3.Nifty3PConfig:
    return n3.Nifty3PConfig(
        macro_mode="Manual",
        macro_high=300.0,
        macro_low=200.0,
        daily_depth=2,
        micro_mode="Manual",
        micro_high=60.0,
        micro_low=50.0,
        micro_depth=2,
        pins="B=100",
        min_gap=100.0,
        merge_tol=30.0,
        view_range=800.0,
        show_aux=False,
        enable_snap=False,
        oi_mode=n3.OI_MODE_OFF,
        entry_timing="Bar close",
    )


def breakout_candles() -> pd.DataFrame:
    # 88 → 89 → green break above a 90 level (close 94) → red pullback
    # holding the level → close through the pullback high (95).
    return make_candles(
        [
            (88.0, 88.5, 87.5, 88.0),
            (88.0, 89.5, 87.8, 89.0),
            (89.0, 94.5, 88.9, 94.0),
            (94.0, 94.2, 91.5, 92.0),
            (92.0, 96.5, 91.8, 96.0),
        ]
    )


def test_ladder_override_drives_curated_signals():
    frame = breakout_candles()
    cfg = pattern_config()

    # The auto ladder's pinned level is at 100; the price path never reaches it.
    plain = n3.simulate_patterns(frame, cfg, variant="auto")
    assert not any(signal.side == n3.CE for signal in plain.signals)

    override = make_ladder([(90.0, "C")])
    curated = n3.simulate_patterns(
        frame,
        cfg,
        variant="curated",
        ladder_overrides={date(2026, 11, 30): override},
    )
    ce = [signal for signal in curated.signals if signal.side == n3.CE]
    assert ce, "the curated 90 level should produce a CE signal"
    assert ce[0].level == pytest.approx(90.0)
    assert ce[0].variant == "curated"
    assert ce[0].entry > 94.0


def test_auto_run_still_tags_signals_auto():
    frame = breakout_candles()
    cfg = pattern_config()
    result = n3.simulate_patterns(frame, cfg)
    assert all(signal.variant == "auto" for signal in result.signals)
