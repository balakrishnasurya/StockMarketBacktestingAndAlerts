"""Offline tests for the curated Phase-1 level store and the ladder override."""
from __future__ import annotations

import json
from datetime import date

import pandas as pd
import pytest

import nifty_three_phase as n3
from config import IST
from services import nifty_levels as lv
from services import store
from services.common import StateReadError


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


# ─────────────────────────────────────────────────────────────────────────────
# Store integrity: unreadable state must never be overwritten (S1/S14)
# ─────────────────────────────────────────────────────────────────────────────


def write_raw_store(payload: dict) -> None:
    lv.LEVELS_STORE_FILE.write_text(json.dumps(payload), encoding="utf-8")


@pytest.mark.parametrize("corrupt", ["{not json", "[]", "null", ""])
def test_unreadable_store_aborts_every_mutation(isolated_state, corrupt):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    lv.LEVELS_STORE_FILE.write_text(corrupt, encoding="utf-8")

    with pytest.raises(StateReadError):
        lv.levels_state(SESSION, auto)
    with pytest.raises(StateReadError):
        lv.seed_session(SESSION, auto, force=True)
    with pytest.raises(StateReadError):
        lv.lock_level(SESSION, "a|W|25500.00|1", True)
    with pytest.raises(StateReadError):
        lv.sync_session(SESSION, auto)

    # The unreadable store must not have been replaced by an empty/new one.
    assert lv.LEVELS_STORE_FILE.read_text(encoding="utf-8") == corrupt


def test_newer_store_version_is_refused_and_not_downgraded(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    original = json.loads(lv.LEVELS_STORE_FILE.read_text(encoding="utf-8"))
    newer = dict(original, version=lv.STORE_VERSION + 1)
    write_raw_store(newer)

    with pytest.raises(StateReadError):
        lv.levels_state(SESSION, auto)
    with pytest.raises(StateReadError):
        lv.seed_session(SESSION, auto, force=True)
    assert json.loads(lv.LEVELS_STORE_FILE.read_text(encoding="utf-8")) == newer

    # Older/absent versions keep loading as before.
    write_raw_store(dict(original, version=0))
    assert lv.levels_state(SESSION, auto)["counts"]["curated"] == 3
    unversioned = dict(original)
    unversioned.pop("version")
    write_raw_store(unversioned)
    assert lv.levels_state(SESSION, auto)["counts"]["curated"] == 3


# ─────────────────────────────────────────────────────────────────────────────
# Lost writes are reported instead of claiming success (S2)
# ─────────────────────────────────────────────────────────────────────────────


def test_persist_failures_are_reported(isolated_state, monkeypatch):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    state = lv.levels_state(SESSION, auto)
    locked = row_by_price(state, 25_500.0)["id"]
    edited = row_by_price(state, 25_650.0)["id"]
    lv.remove_level(SESSION, row_by_price(state, 25_750.0)["id"])
    removed_id = lv.levels_state(SESSION, auto)["curated"]["removed"][0]["id"]

    monkeypatch.setattr(lv, "write_json", lambda path, data: False)
    results = {
        "lock": lv.lock_level(SESSION, locked, True),
        "update": lv.update_level(SESSION, edited, price=25_660.0),
        "add": lv.add_level(SESSION, 25_600.0),
        "remove": lv.remove_level(SESSION, edited),
        "restore": lv.restore_level(SESSION, removed_id, auto),
        "seed": lv.seed_session(SESSION, auto, force=True),
        "sync": lv.sync_session(
            SESSION,
            make_ladder([(25_500.0, "W"), (25_650.0, "D"), (25_750.0, "M"), (25_900.0, "P")]),
        ),
        "reset": lv.reset_session(SESSION),
    }
    for name, result in results.items():
        assert result["ok"] is False, name
        assert "save" in result["error"].lower(), (name, result)

    # Nothing was persisted: the store still matches what was on disk before.
    state = lv.levels_state(SESSION, auto)
    assert state["counts"]["locked"] == 0
    assert state["counts"]["edited"] == 0
    assert state["counts"]["removed"] == 1


def test_failed_seed_save_is_not_reported_as_seeded(isolated_state, monkeypatch):
    """D3: unsaved auto-seed rows must not be presented as a seeded ladder."""
    auto = base_ladder()
    other_session = "2026-11-28"
    lv.seed_session(other_session, make_ladder([(25_000.0, "W")]))
    revision_before = lv.current_revision()
    real_write_json = lv.write_json
    calls = {"fail": True}

    def flaky_write_json(path, data):
        if calls["fail"]:
            return False
        return real_write_json(path, data)

    monkeypatch.setattr(lv, "write_json", flaky_write_json)

    state = lv.levels_state(SESSION, auto)
    assert state["seeded"] is False
    assert state["curated"]["seeded"] is False
    assert state["curated"]["count"] == 0
    # The in-memory revision bump must not leak out with unsaved rows.
    assert state["revision"] == revision_before
    assert "save" in state["note"].lower()
    saved = json.loads(lv.LEVELS_STORE_FILE.read_text(encoding="utf-8"))
    assert SESSION not in saved["sessions"]

    # The live-desk read path degrades to an empty ladder instead of raising.
    ladder = lv.curated_ladder(SESSION, auto)
    assert ladder is not None
    assert ladder.levels == []

    # The API told the user "not seeded", so add_level's refusal is consistent...
    denied = lv.add_level(SESSION, 25_600.0)
    assert denied["ok"] is False
    assert "not seeded" in denied["error"].lower()

    # ...and once the write path recovers the session really seeds and is editable.
    calls["fail"] = False
    state = lv.levels_state(SESSION, auto)
    assert state["seeded"] is True
    assert state["note"] is None
    assert state["counts"]["curated"] == 3
    assert state["revision"] > revision_before
    assert lv.add_level(SESSION, 25_600.0)["ok"] is True


# ─────────────────────────────────────────────────────────────────────────────
# Lock protection: reset / force-seed / remove (S3/S4)
# ─────────────────────────────────────────────────────────────────────────────


def test_reset_preserves_locked_levels(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    target = row_by_price(lv.levels_state(SESSION, auto), 25_650.0)
    lv.update_level(SESSION, target["id"], note="hand verified")
    lv.lock_level(SESSION, target["id"], True)

    reset = lv.reset_session(SESSION)
    assert reset["ok"] is True
    assert reset["kept_locked"] == 1

    state = lv.levels_state(SESSION, auto)
    assert state["counts"]["curated"] == 3  # the rest was re-seeded
    assert state["counts"]["locked"] == 1
    kept = row_by_price(state, 25_650.0)
    assert kept["locked"] is True
    assert kept["note"] == "hand verified"


def test_force_seed_preserves_locked_levels(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    target = row_by_price(lv.levels_state(SESSION, auto), 25_500.0)
    lv.update_level(SESSION, target["id"], tag="key", note="keep me")
    lv.lock_level(SESSION, target["id"], True)

    # The auto counterpart moved to 25,510 — the locked row must not move.
    changed = make_ladder([(25_510.0, "W"), (25_650.0, "D"), (25_750.0, "M")])
    result = lv.seed_session(SESSION, changed, force=True)
    assert result["ok"] is True
    assert result["kept_locked"] == 1

    state = lv.levels_state(SESSION, changed)
    kept = row_by_price(state, 25_500.0)
    assert kept["locked"] is True
    assert kept["note"] == "keep me"
    assert kept["tag"] == "KEY"
    assert state["counts"]["curated"] == 4  # 3 re-seeded + the preserved lock


def test_locked_level_cannot_be_removed(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    target = row_by_price(lv.levels_state(SESSION, auto), 25_650.0)
    lv.lock_level(SESSION, target["id"], True)

    denied = lv.remove_level(SESSION, target["id"])
    assert denied["ok"] is False
    assert "unlock" in denied["error"].lower()

    state = lv.levels_state(SESSION, auto)
    assert state["counts"]["curated"] == 3
    assert state["counts"]["locked"] == 1
    assert state["counts"]["removed"] == 0


# ─────────────────────────────────────────────────────────────────────────────
# Unique ids / one-row deletes (S5)
# ─────────────────────────────────────────────────────────────────────────────


def test_duplicate_ids_are_deduplicated_and_remove_deletes_one_row(isolated_state):
    duplicate_id = "a|W|25500.00|1"
    write_raw_store(
        {
            "version": lv.STORE_VERSION,
            "revision": 6,
            "sessions": {
                SESSION: {
                    "seeded": True,
                    "seeded_at": "2026-11-30T09:20:00+05:30",
                    "updated_at": "2026-11-30T09:20:00+05:30",
                    "levels": [
                        {
                            "id": duplicate_id,
                            "price": 25_500.0,
                            "tag": "W",
                            "depth": 1,
                            "touches": 5,
                            "major": True,
                            "origin": "auto",
                            "origin_id": "W|25510.00|1",
                            "origin_price": 25_500.0,
                            "locked": False,
                            "note": "",
                        },
                        {
                            "id": duplicate_id,
                            "price": 25_510.0,
                            "tag": "W",
                            "depth": 1,
                            "touches": 5,
                            "major": True,
                            "origin": "auto",
                            "origin_id": "W|25510.00|1",
                            "origin_price": 25_510.0,
                            "locked": False,
                            "note": "",
                        },
                    ],
                    "removed": [],
                }
            },
        }
    )
    auto = make_ladder([(25_500.0, "W"), (25_510.0, "W")])
    state = lv.levels_state(SESSION, auto)
    ids = [item["id"] for item in state["curated"]["items"]]
    assert len(ids) == len(set(ids)) == 2

    target = row_by_price(state, 25_510.0)
    assert target["id"] != ids[0]
    removed = lv.remove_level(SESSION, target["id"])
    assert removed["ok"] is True

    state = lv.levels_state(SESSION, auto)
    assert state["counts"]["curated"] == 1
    assert state["counts"]["removed"] == 1
    assert row_by_price(state, 25_500.0)["origin"] == "auto"
    saved = json.loads(lv.LEVELS_STORE_FILE.read_text(encoding="utf-8"))
    saved_ids = [row["id"] for row in saved["sessions"][SESSION]["levels"]]
    assert len(saved_ids) == len(set(saved_ids)) == 1


# ─────────────────────────────────────────────────────────────────────────────
# Restore: exact origin only, tombstone survives a failed restore (S7)
# ─────────────────────────────────────────────────────────────────────────────


def test_restore_requires_exact_origin_and_keeps_tombstone(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    target = row_by_price(lv.levels_state(SESSION, auto), 25_650.0)
    lv.remove_level(SESSION, target["id"])
    removed_id = lv.levels_state(SESSION, auto)["curated"]["removed"][0]["id"]
    revision = lv.current_revision()

    # Nearest auto level is 25 pts away: no substitution, no tombstone loss.
    drifted = make_ladder([(25_500.0, "W"), (25_675.0, "D"), (25_750.0, "M")])
    restored = lv.restore_level(SESSION, removed_id, drifted)
    assert restored["ok"] is False
    assert "no longer available" in restored["error"].lower()
    state = lv.levels_state(SESSION, drifted)
    assert state["counts"]["curated"] == 2
    assert state["counts"]["removed"] == 1
    assert lv.current_revision() == revision

    # No auto ladder at all: same refusal.
    assert lv.restore_level(SESSION, removed_id, None)["ok"] is False
    assert lv.levels_state(SESSION, auto)["counts"]["removed"] == 1

    # The exact origin restores the level at its own price.
    restored = lv.restore_level(SESSION, removed_id, auto)
    assert restored["ok"] is True
    assert restored["level"]["price"] == 25_650.0
    state = lv.levels_state(SESSION, auto)
    assert state["counts"]["curated"] == 3
    assert state["counts"]["removed"] == 0


# ─────────────────────────────────────────────────────────────────────────────
# Cap consistency (S13)
# ─────────────────────────────────────────────────────────────────────────────


def test_seed_and_sync_respect_max_levels(isolated_state, monkeypatch):
    monkeypatch.setattr(lv, "MAX_LEVELS", 4)
    wide = make_ladder([(25_000.0 + 20.0 * index, "W") for index in range(8)])
    lv.seed_session(SESSION, wide)
    state = lv.levels_state(SESSION, wide)
    assert state["counts"]["curated"] == 4
    assert lv.add_level(SESSION, 26_000.0)["ok"] is False  # same cap everywhere

    other = make_ladder([(24_000.0 + 20.0 * index, "D") for index in range(8)])
    lv.sync_session(SESSION, other)
    state = lv.levels_state(SESSION, other)
    assert state["counts"]["curated"] == 4


# ─────────────────────────────────────────────────────────────────────────────
# Idempotent mutations (A12)
# ─────────────────────────────────────────────────────────────────────────────


def test_noop_lock_and_update_do_not_bump_revision(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    target = row_by_price(lv.levels_state(SESSION, auto), 25_650.0)
    revision = lv.current_revision()
    before_bytes = lv.LEVELS_STORE_FILE.read_bytes()

    noop_lock = lv.lock_level(SESSION, target["id"], False)  # already unlocked
    assert noop_lock["ok"] is True
    assert noop_lock["revision"] == revision
    noop_update = lv.update_level(
        SESSION, target["id"], price=25_650.0, tag="D", note=""
    )
    assert noop_update["ok"] is True
    assert noop_update["revision"] == revision
    assert lv.current_revision() == revision
    assert lv.LEVELS_STORE_FILE.read_bytes() == before_bytes
    assert lv.levels_state(SESSION, auto)["counts"]["edited"] == 0

    # A real change still bumps once, and repeating it is a no-op again.
    locked = lv.lock_level(SESSION, target["id"], True)
    locked_revision = locked["revision"]
    assert locked_revision > revision
    again = lv.lock_level(SESSION, target["id"], True)
    assert again["revision"] == locked_revision
    assert lv.current_revision() == locked_revision


# ─────────────────────────────────────────────────────────────────────────────
# Stored tags/notes (A15)
# ─────────────────────────────────────────────────────────────────────────────


def test_tags_and_notes_are_sanitised_for_csv(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)

    added = lv.add_level(
        SESSION, 25_600.0, tag="=cmd", note="=1+1\t@SUM(A1)"
    )
    assert added["ok"] is True
    level = added["level"]
    assert level["tag"] == "'=CMD"
    assert level["note"] == "'=1+1@SUM(A1)"
    assert "\t" not in level["note"]

    target = row_by_price(lv.levels_state(SESSION, auto), 25_650.0)
    updated = lv.update_level(SESSION, target["id"], tag="@bad", note="-2+3\n")
    assert updated["level"]["tag"] == "'@BAD"
    assert updated["level"]["note"] == "'-2+3"

    # Control characters are stripped, ordinary text is untouched.
    plain = lv.add_level(SESSION, 25_900.0, tag="sup", note="line\x00one")
    assert plain["level"]["tag"] == "SUP"
    assert plain["level"]["note"] == "lineone"


# ─────────────────────────────────────────────────────────────────────────────
# Huge JSON numbers answer 400 instead of raising (A3 service side)
# ─────────────────────────────────────────────────────────────────────────────


def test_huge_json_numbers_are_rejected_not_raised(isolated_state):
    auto = base_ladder()
    lv.seed_session(SESSION, auto)
    target = row_by_price(lv.levels_state(SESSION, auto), 25_650.0)
    huge = 10**400  # legal JSON integer, not convertible to float

    added = lv.add_level(SESSION, huge)
    assert added["ok"] is False
    assert "number" in added["error"].lower()

    updated = lv.update_level(SESSION, target["id"], price=huge, spot=huge)
    assert updated["ok"] is False
    assert "number" in updated["error"].lower()

    # An unusable spot must not break an otherwise valid edit.
    allowed = lv.update_level(SESSION, target["id"], price=25_660.0, spot=huge)
    assert allowed["ok"] is True
    assert allowed["level"]["price"] == 25_660.0


