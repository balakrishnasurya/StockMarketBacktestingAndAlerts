"""Offline tests for the shared JSON persistence primitives (``services.common``).

The level/trace/notifier stores all sit on ``read_json``/``write_json``; these
tests pin the failure semantics that keep a transient Windows file-lock from
being mistaken for "no state" (S1) and that make a lost write visible (S2).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

import pytest

from services import common
from services.common import StateReadError, read_json, write_json


def write_raw(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


# ─────────────────────────────────────────────────────────────────────────────
# read_json
# ─────────────────────────────────────────────────────────────────────────────


def test_read_json_missing_file_returns_default(tmp_path):
    path = tmp_path / "missing.json"
    assert read_json(path, {"default": True}) == {"default": True}
    assert read_json(path, None) is None


def test_read_json_missing_file_strict_still_returns_default(tmp_path):
    path = tmp_path / "missing.json"
    assert read_json(path, {}, strict=True) == {}
    assert not path.exists()


def test_read_json_reads_utf8_bom(tmp_path):
    path = tmp_path / "state.json"
    write_raw(path, '\ufeff{"a": 1}')
    assert read_json(path, None) == {"a": 1}


def test_read_json_corrupt_file_returns_default(tmp_path):
    path = tmp_path / "state.json"
    write_raw(path, "{not json")
    assert read_json(path, {"fallback": 1}) == {"fallback": 1}


def test_read_json_strict_raises_for_corrupt_file(tmp_path):
    path = tmp_path / "state.json"
    write_raw(path, "{not json")
    with pytest.raises(StateReadError):
        read_json(path, {}, strict=True)


def test_read_json_strict_raises_for_non_json_text(tmp_path):
    path = tmp_path / "state.json"
    write_raw(path, "")
    assert read_json(path, 0) == 0
    with pytest.raises(StateReadError):
        read_json(path, 0, strict=True)


def test_read_json_retries_transient_oserror(tmp_path, monkeypatch):
    """A reader racing an atomic replace must not be reported as "no state"."""
    path = tmp_path / "state.json"
    write_raw(path, '{"revision": 7}')
    real_read_text = Path.read_text
    calls = {"count": 0}

    def flaky_read_text(self, *args, **kwargs):
        if self == path and calls["count"] < 2:
            calls["count"] += 1
            raise PermissionError("[WinError 5] Access is denied")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", flaky_read_text)
    assert read_json(path, None, strict=True) == {"revision": 7}
    assert calls["count"] == 2


def test_read_json_persistent_oserror_defaults_or_raises(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    write_raw(path, '{"revision": 7}')

    def busy_read_text(self, *args, **kwargs):
        raise PermissionError("[WinError 32] The process cannot access the file")

    monkeypatch.setattr(Path, "read_text", busy_read_text)
    assert read_json(path, {"fallback": 1}) == {"fallback": 1}
    with pytest.raises(StateReadError):
        read_json(path, {}, strict=True)


# ─────────────────────────────────────────────────────────────────────────────
# write_json
# ─────────────────────────────────────────────────────────────────────────────


def test_write_json_writes_and_returns_true(tmp_path):
    path = tmp_path / "state.json"
    assert write_json(path, {"b": [1, 2], "a": None}) is True
    assert json.loads(path.read_text(encoding="utf-8")) == {"b": [1, 2], "a": None}
    assert not list(tmp_path.glob("*.tmp"))


def test_write_json_uses_a_unique_tmp_name_per_write(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    sources: list[str] = []
    real_replace = os.replace

    def recording_replace(src, dst, *args, **kwargs):
        sources.append(Path(src).name)
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", recording_replace)
    assert write_json(path, {"n": 1}) is True
    assert write_json(path, {"n": 2}) is True
    assert len(sources) == 2
    # The old implementation reused one fixed "<name>.tmp" for every writer.
    assert sources[0] != sources[1]
    assert all(name != "state.json.tmp" for name in sources)


def test_write_json_retries_replace_on_permission_error(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    real_replace = os.replace
    calls = {"count": 0}

    def flaky_replace(src, dst, *args, **kwargs):
        if calls["count"] == 0:
            calls["count"] += 1
            raise PermissionError("[WinError 5] Access is denied")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", flaky_replace)
    assert write_json(path, {"revision": 2}) is True
    assert json.loads(path.read_text(encoding="utf-8")) == {"revision": 2}
    assert not list(tmp_path.glob("*.tmp"))


def test_write_json_reports_failure_and_keeps_the_old_file(
    tmp_path, monkeypatch, caplog
):
    path = tmp_path / "state.json"
    assert write_json(path, {"revision": 1}) is True

    def denied_replace(src, dst, *args, **kwargs):
        raise PermissionError("[WinError 5] Access is denied")

    monkeypatch.setattr(os, "replace", denied_replace)
    with caplog.at_level(logging.WARNING, logger="services.common"):
        assert write_json(path, {"revision": 2}) is False

    assert json.loads(path.read_text(encoding="utf-8")) == {"revision": 1}
    assert not list(tmp_path.glob("*.tmp")), "failed writes must clean up their tmp file"
    assert any("Could not persist" in record.message for record in caplog.records)


def test_write_json_never_raises_on_an_unwritable_parent(tmp_path, monkeypatch):
    path = tmp_path / "state.json"

    def failing_mkdir(self, *args, **kwargs):
        raise OSError("disk is read-only")

    monkeypatch.setattr(Path, "mkdir", failing_mkdir)
    assert write_json(path, {"revision": 1}) is False


def test_concurrent_writers_produce_a_complete_file(tmp_path):
    path = tmp_path / "state.json"
    payloads = [{"writer": f"w{index}", "pad": "x" * 200} for index in range(2)]
    results: list[bool] = []
    errors: list[BaseException] = []

    def writer(tag: str) -> None:
        try:
            for _ in range(20):
                results.append(write_json(path, {"writer": tag, "pad": "x" * 200}))
        except BaseException as exc:  # noqa: BLE001 - surfaced through `errors`
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(item["writer"],)) for item in payloads]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors
    assert all(results), results
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["writer"] in {"w0", "w1"}
    assert not list(tmp_path.glob("*.tmp"))


def test_concurrent_reader_never_sees_a_broken_store(tmp_path):
    """S1: a polling reader racing an atomic write must never see "no state"."""
    path = tmp_path / "state.json"
    assert write_json(path, {"revision": 1}) is True
    errors: list[BaseException] = []
    reads: list[dict] = []
    stop = threading.Event()

    def writer() -> None:
        for revision in range(2, 30):
            if not write_json(path, {"revision": revision}):
                errors.append(AssertionError(f"write {revision} failed"))
                return

    def reader() -> None:
        # A poller (the desk/editor) reads every ~10s; keep a small gap so the
        # writer gets a window instead of simulating file-lock starvation.
        while not stop.is_set():
            try:
                reads.append(read_json(path, None, strict=True))
            except BaseException as exc:  # noqa: BLE001 - surfaced through `errors`
                errors.append(exc)
                return
            time.sleep(0.001)

    writer_thread = threading.Thread(target=writer)
    reader_thread = threading.Thread(target=reader)
    reader_thread.start()
    writer_thread.start()
    writer_thread.join()
    stop.set()
    reader_thread.join()

    assert not errors, errors
    assert reads and all(isinstance(item, dict) for item in reads)
    assert not list(tmp_path.glob("*.tmp"))


def test_write_json_backward_compatible_callers_can_ignore_the_result(tmp_path):
    """Existing callers do `write_json(path, data)` and ignore the return value."""
    path = tmp_path / "state.json"
    common.write_json(path, {"ok": True})
    assert common.read_json(path, None) == {"ok": True}
