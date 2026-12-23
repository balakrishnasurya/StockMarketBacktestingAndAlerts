"""Live ladders change only through explicit Save, independently of Auto/replay."""
import json

import pytest
import pandas as pd

from services import nifty_levels as lv
from nifty_three_phase import Anchors, Ladder, Level

SESSION = "2026-11-30"


def make_ladder(prices_tags, close=25_600):
    return Ladder(
        levels=[Level(price=price, tag=tag, depth=1, touches=5, major=False)
                for price, tag in prices_tags],
        aux=[], close=close, built_at=pd.Timestamp(SESSION, tz="Asia/Kolkata"),
        tree_count=0, anchors=Anchors(26_000, 25_000, 25_900, 25_200, 25_700, 25_400),
    )


def base_ladder():
    return make_ladder([(25_500, "W"), (25_650, "D"), (25_750, "M")])


def saved_state(session=SESSION, auto=None, spot=25_600):
    return lv.levels_state(session, auto or base_ladder(), spot, persistent=True)


def save(items, revision=0, **kwargs):
    return lv.save_curated(SESSION, items, expected_revision=revision,
                           auto_ladder=base_ladder(), spot=25_600, **kwargs)


def test_empty_live_reads_never_seed_or_write(isolated_state):
    assert saved_state()["curated"]["items"] == []
    assert not lv.LEVELS_STORE_FILE.exists()
    ladder = lv.curated_ladder(SESSION, base_ladder(), persistent=True)
    assert ladder.levels == []
    assert saved_state("2026-12-01")["curated"]["items"] == []
    assert not lv.LEVELS_STORE_FILE.exists()


def test_manual_and_selected_auto_persist_exactly_across_sessions(isolated_state):
    auto_row = saved_state()["auto"]["items"][0]
    assert save([auto_row, {"id": "m|mine", "price": 25_810, "tag": "MY"}])["ok"]
    before = lv.LEVELS_STORE_FILE.read_bytes()
    expected = saved_state()["curated"]["items"]
    # Neither a radically changed Auto ladder nor a new price band prunes them.
    changed = make_ladder([(30_000, "W"), (31_000, "D")], close=30_000)
    later = saved_state("2027-01-01", changed, spot=30_000)
    assert later["curated"]["items"] == expected
    assert lv.curated_ladder("2027-01-01", changed, persistent=True).prices() == [25_500, 25_810]
    assert lv.LEVELS_STORE_FILE.read_bytes() == before
    assert save(expected, revision=1)["ok"]  # unchanged retained prices remain valid
    assert lv.curated_ladder(SESSION, base_ladder()).prices() == [25_500, 25_810]


def test_saving_empty_stays_empty_after_reload_and_auto_refresh(isolated_state):
    assert save([{"id": "m|one", "price": 25_810}])["ok"]
    assert save([], revision=1)["ok"]
    assert saved_state("2026-12-03")["curated"]["items"] == []
    assert json.loads(lv.LEVELS_STORE_FILE.read_text())["saved_curated"]["levels"] == []


def test_legacy_migration_retains_chosen_rows_without_auto_seeds(isolated_state):
    lv.seed_session(SESSION, base_ladder())
    state = lv.levels_state(SESSION, base_ladder())
    lv.lock_level(SESSION, state["curated"]["items"][0]["id"], True)
    lv.update_level(SESSION, state["curated"]["items"][1]["id"], price=25_660)
    lv.add_level(SESSION, 25_810, tag="MY", spot=25_600)
    # Reproduce a file written by the previous release, before the v2 profile.
    legacy = json.loads(lv.LEVELS_STORE_FILE.read_text())
    legacy["version"] = 1
    legacy.pop("saved_curated", None)
    lv.LEVELS_STORE_FILE.write_text(json.dumps(legacy), encoding="utf-8")
    before = lv.LEVELS_STORE_FILE.read_bytes()
    current = saved_state("2026-12-01")
    assert [row["price"] for row in current["curated"]["items"]] == [25_500, 25_660, 25_810]
    assert current["note"]
    assert lv.LEVELS_STORE_FILE.read_bytes() == before
    assert save(current["curated"]["items"])["ok"]
    lv.add_level(SESSION, 25_900, spot=25_600)  # historical edit
    assert saved_state()["curated"]["items"] == current["curated"]["items"]


@pytest.mark.parametrize("items", [None, [{}], [{"id": "x", "price": float("nan")}],
    [{"id": "x", "price": 10**400}], [{"id": "x", "price": 30_000}],
    [{"id": "x", "price": 25_600}, {"id": "y", "price": 25_600.5}],
    [{"id": "x", "price": 25_600}, {"id": "x", "price": 25_800}],
    [{"id": str(i), "price": 25_000 + i * 10} for i in range(41)]])
def test_invalid_save_is_atomic(isolated_state, items):
    assert save([{"id": "m|old", "price": 25_810}])["ok"]
    before = lv.LEVELS_STORE_FILE.read_bytes()
    assert not save(items, revision=1)["ok"]
    assert lv.LEVELS_STORE_FILE.read_bytes() == before


def test_stale_save_and_locked_deletion_cannot_overwrite_saved_rows(isolated_state):
    assert save([{"id": "m|locked", "price": 25_810, "locked": True}])["ok"]
    assert save([], revision=0)["conflict"]
    assert not save([], revision=1)["ok"]
    assert save([], revision=1, unlocked_ids=["m|locked"])["ok"]


def test_replay_cannot_populate_an_unsaved_new_live_ladder(isolated_state):
    lv.seed_session(SESSION, base_ladder())
    lv.add_level(SESSION, 25_810, tag="REPLAY", spot=25_600)
    assert saved_state()["curated"]["items"] == []


def test_failed_write_preserves_the_last_saved_ladder(isolated_state, monkeypatch):
    assert save([{"id": "m|old", "price": 25_810}])["ok"]
    before = lv.LEVELS_STORE_FILE.read_bytes()
    monkeypatch.setattr(lv, "write_json", lambda *args: False)
    assert not save([], revision=1)["ok"]
    assert lv.LEVELS_STORE_FILE.read_bytes() == before


def test_corrupt_saved_rows_are_not_silently_dropped(isolated_state):
    from services.common import StateReadError
    assert save([{"id": "m|old", "price": 25_810}])["ok"]
    data = json.loads(lv.LEVELS_STORE_FILE.read_text())
    data["saved_curated"]["levels"][0]["price"] = None
    lv.LEVELS_STORE_FILE.write_text(json.dumps(data), encoding="utf-8")
    before = lv.LEVELS_STORE_FILE.read_bytes()
    with pytest.raises(StateReadError):
        save([], revision=1)
    assert lv.LEVELS_STORE_FILE.read_bytes() == before


def test_live_and_replay_share_explicit_saves(client, isolated_state, monkeypatch):
    from services import nifty_desk
    monkeypatch.setattr(nifty_desk, "levels_context", lambda **kwargs: {
        "ok": True, "session": SESSION, "ladder": base_ladder(), "spot": 25_600, "source": "cache",
    })
    state = client.get("/api/nifty/levels").get_json()
    assert state["curated"]["items"] == []
    assert client.post("/api/nifty/levels/sync", json={}).status_code == 400
    result = client.post("/api/nifty/levels/save", json={"saved_revision": 0,
        "items": [state["auto"]["items"][1]]})
    assert result.status_code == 200
    assert result.get_json()["levels_state"]["curated"]["count"] == 1
    assert client.post("/api/nifty/levels/save", json={"saved_revision": 0, "items": []}).status_code == 409
    replay = client.get("/api/nifty/levels?source=replay").get_json()
    assert replay["curated"]["count"] == 1
    assert client.post("/api/nifty/levels/save", json={"source": "replay", "saved_revision": 1, "items": []}).status_code == 200
    assert client.get("/api/nifty/levels").get_json()["curated"]["count"] == 0
    assert client.get("/api/nifty/levels?source=replay").get_json()["curated"]["count"] == 0
