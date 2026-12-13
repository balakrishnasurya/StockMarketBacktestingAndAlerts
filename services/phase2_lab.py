"""Controlled, reviewable Phase-2 cases. No market fetch or order placement."""
from __future__ import annotations

import ast
import copy
import hashlib
import html
import io
import json
import re
import subprocess
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from config import BASE_DIR, IST, STATE_DIR
from nifty_three_phase import (
    Anchors, Ladder, Level, Nifty3PConfig, OI_MODE_OFF, in_session,
    simulate_patterns,
)
from services import nifty_notifier, telegram
from services.common import StateReadError, iso, ist_now, json_safe, read_json, to_float, write_json
from services.store import load_settings

STORE_FILE = STATE_DIR / "phase2_lab.json"
SCHEMA_VERSION = 2
_LOCK = threading.RLock()
MAX_BARS = 100
MAX_RUNS = 250
MAX_SNAPSHOTS = 240
MAX_FIX_RECORDS = 1000
# Files whose exact bytes can influence a Lab run. A run is only trustworthy
# if the module the process loaded still matches the bytes on disk.
ALLOWLIST = ("nifty_three_phase.py", "services/nifty_notifier.py")
CASE_FIXTURE_FIELDS = ("id", "revision", "rule", "side", "levels", "settings", "bars")
EVENTS = {"breakout", "armed", "trigger", "wick", "invalidated", "expired", "blocked"}
VERDICTS = {"correct", "change_requested", "needs_evidence"}
RULES = {
    "breakout": ("Breakout across a manual level", "_find_break_up / _find_break_down"),
    "pullback": ("Pullback shape and close side", "simulate_patterns · state 1"),
    "trigger": ("Break of the pullback candle", "simulate_patterns · trigger blocks"),
    "invalidation": ("Setup invalidation and expiry", "simulate_patterns · state transitions"),
    "cooldown": ("Per-level cooldown after a signal", "_eligible_levels / simulate_patterns"),
    "session": ("Trading session boundary", "in_session / simulate_patterns"),
    "multi_level": ("Selection among crossed levels", "_find_break_up / _find_break_down"),
}
CODE_CHECK_LABELS = {
    "breakout": {"direction": "Check candle direction and body", "cross": "Close must cross the buffered level", "select": "Choose the eligible crossed level"},
    "pullback": {"shape": "Check the pullback candle color", "tolerance": "Keep the pullback close on the correct side of the level", "rearm": "Replace the armed pullback with a lower or higher one"},
    "trigger": {"wick": "Check whether the wick crossed the line", "entry": "Enter at the crossing price", "stop": "Fixed 30-point stop", "target": "Fixed 45-point target (1.5R)", "color": "Apply the trigger candle color filter", "session": "Allow a call only inside the session", "risk": "Require the minimum risk distance", "oi": "Evaluate the OI gate"},
    "invalidation": {"wait_pullback": "Expire after the pullback wait", "before_arm": "Invalidate before a pullback arms", "after_arm": "Invalidate an armed setup", "wait_trigger": "Expire after the trigger wait"},
    "cooldown": {"eligible": "Exclude a level still on cooldown", "mark": "Start cooldown after a confirmed call", "scan": "Scan only eligible levels"},
    "session": {"window": "Check the trading session end boundary", "guard": "Gate the trigger by session"},
    "multi_level": {"select": "Select one crossed level"},
}
PARAMETERS = {
    "brk_buf", "max_break_dist", "min_break_body",
    "require_green_trig", "require_red_trig",
    "max_wait_pb", "max_wait_trig", "inval_buf",
    "cooldown_bars", "min_risk_pts",
    "trade_session",
}
# Phase 2 Lab case #6 (ce_retest): a tight pullback retest is not required, so
# these older settings no longer gate arming. They stay accepted (and are kept
# in a saved case's settings) so revision-1 fixtures still validate and pair
# with their baseline runs; they are no longer offered in the Lab settings UI.
# Phase 2 Lab cases #5 (pe_reclaim) and #9 (ce_invalidated), both revised
# 2026-12-11: pullback depth is no longer capped and a close through the broken
# level invalidates before arming (#9 accepted the close-through invalidation),
# so pb_tol and pre_arm_inval_buf are no longer rule inputs either. They stay
# accepted for the same revision-1 compatibility reason.
LEGACY_PARAMETERS = {"require_retest", "retest_dist", "pb_tol", "pre_arm_inval_buf"}
BOOL_PARAMETERS = {"require_retest", "require_green_trig", "require_red_trig"}
INT_PARAMETERS = {"max_wait_pb", "max_wait_trig", "cooldown_bars"}
FIX_STATUSES = {
    "change_requested": (
        "not_started", "prompt_ready", "change_detected", "retest_passed",
        "verified_fixed", "reopened",
    ),
    "correct": ("reviewed_correct", "documentation_verified"),
}
FIX_STATUS_LABELS = {
    "not_started": "Not started",
    "prompt_ready": "Prompt ready",
    "change_detected": "Change detected",
    "retest_passed": "Retest passed",
    "verified_fixed": "Verified fixed",
    "reopened": "Reopened",
    "reviewed_correct": "Reviewed correct",
    "documentation_verified": "Documentation verified",
    "needs_evidence": "Need more data — no fix status",
}
FIX_PAIR_REQUIRED = {"change_detected", "retest_passed", "verified_fixed", "documentation_verified"}
FIX_VERIFIED = {"verified_fixed", "documentation_verified"}


class LabError(ValueError):
    """A case, revision, or review cannot be accepted."""


class RestartRequired(LabError):
    """The imported engine no longer matches the source files on disk."""


def _eol_kind(raw: bytes) -> str:
    crlf = raw.count(b"\r\n")
    lf = raw.count(b"\n") - crlf
    if crlf and lf:
        return "mixed"
    return "crlf" if crlf else "lf"


def _file_entry(name: str) -> dict:
    """Read one allowlisted file and describe its exact bytes."""
    path = BASE_DIR / name
    raw = path.read_bytes()
    text = raw.decode("utf-8", "replace")
    return {
        "file": name,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
        "lines": len(text.splitlines()),
        "encoding": "utf-8",
        "eol": _eol_kind(raw),
        "content": text,
    }


def _current_files() -> list[dict]:
    return [_file_entry(name) for name in ALLOWLIST]


def _fingerprint_of(files: list[dict]) -> str:
    digest = hashlib.sha256()
    for item in sorted(files, key=lambda value: value["file"]):
        digest.update(str(item["file"]).encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(item["sha256"]).encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()[:12]


# Captured once, when Python imported this module (and therefore the strategy
# module). Any later disk edit cannot change what this process executes.
_LOADED_AT = iso(ist_now())
try:
    _LOADED_FILES = tuple((item["file"], item["sha256"]) for item in _current_files())
except OSError:
    # A missing source file makes the app unimportable; let the normal import
    # error surface rather than hiding a broken checkout.
    raise
_GIT_CACHE: dict[str, Any] = {"at": 0.0, "value": None}


def _git_identity(max_age: float = 4.0) -> dict:
    """Commit and dirty-worktree state, when this is a Git checkout."""
    now = time.monotonic()
    cached = _GIT_CACHE["value"]
    if cached is not None and now - float(_GIT_CACHE["at"]) < max_age:
        return dict(cached)
    repo = BASE_DIR / ".git"
    if not repo.exists():
        value = {"available": False, "reason": "not a Git checkout"}
        _GIT_CACHE.update(at=now, value=value)
        return dict(value)
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=str(BASE_DIR), capture_output=True,
            text=True, timeout=4, check=False,
        )
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=str(BASE_DIR), capture_output=True,
            text=True, timeout=6, check=False,
        )
        if commit.returncode != 0:
            value = {"available": False, "reason": (commit.stderr or "git rev-parse failed").strip()[:200]}
        else:
            revision = commit.stdout.strip()
            value = {
                "available": True,
                "commit": revision,
                "short": revision[:12],
                "dirty": bool(status.stdout.strip()) if status.returncode == 0 else None,
                "worktree_checked": status.returncode == 0,
            }
    except (OSError, subprocess.SubprocessError) as exc:
        value = {"available": False, "reason": str(exc)[:200]}
    _GIT_CACHE.update(at=now, value=value)
    return dict(value)


def _loaded_hashes() -> dict[str, str]:
    return {name: sha for name, sha in _LOADED_FILES}


def _source_status(loaded: dict[str, str] | None = None, disk: list[dict] | None = None) -> dict:
    """Compare the imported engine with the current bytes on disk."""
    loaded = loaded or _loaded_hashes()
    disk = disk if disk is not None else _current_files()
    disk_map = {item["file"]: item["sha256"] for item in disk}
    changed = []
    for name in ALLOWLIST:
        old = loaded.get(name)
        new = disk_map.get(name)
        if old != new:
            changed.append({
                "file": name,
                "loaded": old,
                "disk": new,
                "state": "missing" if new is None else ("added" if old is None else "changed"),
            })
    return {
        "match": not changed,
        "restart_required": bool(changed),
        "changed_files": changed,
        "loaded": [{"file": name, "sha256": sha} for name, sha in sorted(loaded.items())],
        "disk": [{"file": item["file"], "sha256": item["sha256"], "bytes": item["bytes"], "lines": item["lines"], "eol": item["eol"]} for item in disk],
        "loaded_fingerprint": _fingerprint_of([{"file": name, "sha256": sha} for name, sha in loaded.items()]),
        "disk_fingerprint": _fingerprint_of(disk),
        "loaded_at": _LOADED_AT,
        "checked_at": iso(ist_now()),
    }


def engine_status() -> dict:
    status = _source_status()
    status["ok"] = True
    status["git"] = _git_identity()
    return status


def _snapshot_ref(entry: dict) -> dict:
    return {key: entry[key] for key in ("file", "sha256", "bytes", "lines", "encoding", "eol")}


def _put_snapshot(data: dict, entry: dict) -> str:
    """Store exact file content once, keyed by its SHA-256."""
    sha = entry["sha256"]
    snapshots = data["source_snapshots"]
    existing = snapshots.get(sha)
    if existing is None:
        snapshots[sha] = {
            **_snapshot_ref(entry),
            "content": entry["content"],
            "files": [entry["file"]],
            "captured_at": iso(ist_now()),
        }
    else:
        files = list(existing.get("files") or [existing.get("file")])
        if entry["file"] not in files:
            files.append(entry["file"])
        existing["files"] = sorted(files)
    return sha


def _capture_source(data: dict) -> dict:
    """Save immutable snapshots for every allowlisted file and describe them."""
    files = _current_files()
    for entry in files:
        _put_snapshot(data, entry)
    return {
        "status": "captured",
        "fingerprint": _fingerprint_of(files),
        "files": [_snapshot_ref(entry) for entry in files],
        "git": _git_identity(),
        "captured_at": iso(ist_now()),
    }


def _snapshot_content(data: dict, sha: str | None) -> str | None:
    entry = data.get("source_snapshots", {}).get(str(sha or ""))
    return entry.get("content") if isinstance(entry, dict) else None


def _run_files(run: dict) -> list[dict]:
    source = run.get("source") if isinstance(run.get("source"), dict) else {}
    return [item for item in source.get("files") or [] if isinstance(item, dict)]


def _run_hashes(run: dict) -> dict[str, str]:
    return {item["file"]: item["sha256"] for item in _run_files(run) if item.get("file") and item.get("sha256")}


def _prune_snapshots(data: dict) -> None:
    referenced = {item.get("sha256") for run in data["runs"] for item in _run_files(run)}
    referenced.update(
        sha for record in data["fix_records"]
        for sha in (record.get("source_hashes") or {}).values()
    )
    snapshots = data["source_snapshots"]
    if len(snapshots) <= MAX_SNAPSHOTS:
        return
    removable = [
        (entry.get("captured_at") or "", sha)
        for sha, entry in snapshots.items()
        if sha not in referenced
    ]
    removable.sort()
    for _, sha in removable[: max(0, len(snapshots) - MAX_SNAPSHOTS)]:
        snapshots.pop(sha, None)


def _trim_runs(data: dict) -> None:
    """Keep the recent run list bounded without losing verified evidence."""
    protected: set[str] = set()
    for record in data["fix_records"]:
        for key in ("baseline_run_id", "comparison_run_id"):
            if record.get(key):
                protected.add(str(record[key]))
        verification = record.get("verification") or {}
        for key in ("baseline_run_id", "comparison_run_id"):
            if verification.get(key):
                protected.add(str(verification[key]))
    runs = data["runs"]
    keep: list[dict] = []
    for run in runs[-MAX_RUNS:]:
        keep.append(run)
    kept_ids = {run["id"] for run in keep}
    if protected:
        older = [run for run in runs[:-MAX_RUNS] if run.get("id") in protected and run.get("id") not in kept_ids]
        if older:
            keep = older + keep
    data["runs"] = keep


def _rows(values: list[tuple[float, float, float, float]], *, start: str = "2026-11-16 09:15", ce=None, pe=None) -> list[dict]:
    first = datetime.fromisoformat(start)
    ce = ce or {}
    pe = pe or {}
    return [
        {
            "time": (first + timedelta(minutes=5 * i)).strftime("%Y-%m-%d %H:%M"),
            "open": o, "high": h, "low": l, "close": c,
            "expected_ce": ce.get(i, ""), "expected_pe": pe.get(i, ""),
        }
        for i, (o, h, l, c) in enumerate(values)
    ]


def _starter(key: str, title: str, question: str, rule: str, side: str, values, *, levels=None, ce=None, pe=None, settings=None, start="2026-11-16 09:15") -> dict:
    return {
        "id": key, "revision": 1, "title": title, "question": question,
        "rule": rule, "side": side, "levels": levels or [100.0],
        "settings": settings or {},
        "bars": _rows(values, start=start, ce=ce, pe=pe),
        "review_status": "unreviewed", "origin": "starter",
    }


BASE_CE = [(99, 100, 98, 99.5), (99.5, 104, 99, 103.5), (103.5, 104, 101, 101.5), (101.5, 105.6, 101.2, 105.5)]
BASE_PE = [(101, 102, 100, 100.5), (100.5, 101, 96, 96.5), (96.5, 99, 96.2, 98.5), (98.5, 98.8, 94.6, 94.8)]
PE_PER_LEVEL_COOLDOWN = [
    (25779.85, 25820.00, 25754.65, 25776.55),
    (25778.75, 25791.95, 25723.10, 25727.05),
    (25729.65, 25764.95, 25726.50, 25764.40),
    (25766.65, 25785.10, 25751.60, 25753.90),
    (25756.00, 25760.45, 25711.95, 25717.40),
    (25720.05, 25726.85, 25676.65, 25687.75),
    (25690.70, 25706.40, 25646.20, 25655.15),
    (25656.15, 25656.20, 25622.25, 25624.15),
    (25627.15, 25661.30, 25622.20, 25653.30),   # 09:55 close above 25,646 (revision-1 fixture)
    (25654.75, 25654.75, 25606.85, 25611.20),
]
STARTERS = [
    _starter("ce_clean", "CE: clean breakout to trigger", "Should a green breakout, red pullback and green break above the pullback high produce one CE call?", "trigger", "CE", BASE_CE, ce={1: "breakout", 2: "armed", 3: "trigger"}),
    _starter("pe_clean", "PE: clean breakdown to trigger", "Should the matching bearish sequence produce one PE call?", "trigger", "PE", BASE_PE, pe={1: "breakout", 2: "armed", 3: "trigger"}),
    _starter("ce_wick", "CE: wick without close", "If the wick breaks the pullback high but the close returns below it, should a bar-close call wait?", "trigger", "CE", BASE_CE[:3] + [(101.5, 105.6, 101.2, 104.0)], ce={1: "breakout", 2: "armed", 3: "trigger"}),
    _starter("pe_wick", "PE: wick without close", "If the wick breaks the pullback low but the close returns above it, should a bar-close call wait?", "trigger", "PE", BASE_PE[:3] + [(98.5, 98.8, 94.6, 96.0)], pe={1: "breakout", 2: "armed", 3: "trigger"}),
    _starter("pe_reclaim", "PE: pullback closes above the broken level",
             "The 09:25 green pullback closes at 108.50, back above the broken 100.00 level. "
             "Should the PE setup still arm, or does the close invalidate the idea?",
             "pullback", "PE",
             BASE_PE[:2] + [(96.5, 109, 96.2, 108.5), (108.5, 108.8, 92.5, 93.0)],
             pe={1: "breakout", 2: "invalidated", 3: "breakout"}),
    _starter("ce_retest", "CE: required retest is missed", "A red pullback stays above the level (low 102 against 100). Should it still arm the CE setup?", "pullback", "CE", BASE_CE[:2] + [(103.5, 105, 102.0, 102.5)], ce={1: "breakout", 2: "armed"}, settings={"require_retest": True, "retest_dist": 1.0}),
    _starter("ce_rearm", "CE: lower pullback high", "Should a second lower-high red pullback update the trigger line before the green trigger?", "pullback", "CE", BASE_CE[:3] + [(101.5, 102.5, 100.8, 101.2), (101.2, 104.6, 101, 104.2)], ce={1: "breakout", 2: "armed", 3: "armed", 4: "trigger"}),
    _starter("ce_expiry", "CE: pullback never arrives", "Should a breakout expire after the configured pullback wait?", "invalidation", "CE", BASE_CE[:2] + [(103.5, 105, 103, 104), (104, 106, 103.5, 105)], ce={1: "breakout", 3: "expired"}, settings={"max_wait_pb": 1}),
    _starter("ce_invalidated", "CE: failed breakout", "The 09:25 candle closes 50 points below the broken level. Does the close invalidate the CE idea?", "invalidation", "CE", BASE_CE[:2] + [(103.5, 104, 49, 50)], ce={1: "breakout", 2: "invalidated"}),
    _starter("ce_exact_buffer", "CE: break above the pullback high", "Should the CE call be valid as soon as price breaks above the pullback candle's high?", "trigger", "CE", BASE_CE[:3] + [(101.5, 105.0, 101.2, 105.0)], ce={1: "breakout", 2: "armed", 3: "trigger"}),
    _starter("ce_outside_session", "CE: late-session trigger", "Should a 15:05 IST trigger fire inside the extended 09:20–15:15 session?", "session", "CE", BASE_CE, ce={1: "breakout", 2: "armed", 3: "trigger"}, start="2026-11-16 14:50"),
    _starter("ce_two_levels", "CE: two crossed levels", "When one candle closes beyond two levels, should the higher eligible level be selected?", "multi_level", "CE", [(99, 100, 98, 99.5), (99.5, 110, 99, 109), (109, 109.5, 104, 105), (105, 111.6, 104.5, 111.5)], levels=[100, 105], ce={1: "breakout", 2: "armed", 3: "trigger"}),
    _starter("ce_cooldown", "CE: same-level cooldown", "Should the same level ignore a new breakout immediately after a confirmed call?", "cooldown", "CE", BASE_CE + [(105.5, 106, 98, 99), (99, 105, 99, 104)], ce={1: "breakout", 2: "armed", 3: "trigger"}),
    _starter("pe_other_level_cooldown", "PE: other level stays eligible", "After the 25,776.55 PE call at 09:35, should a new breakdown of 25,646 at 09:50 still open a separate PE setup while the first level is cooling?", "cooldown", "PE", PE_PER_LEVEL_COOLDOWN, levels=[25646.0, 25776.55], start="2026-12-03 09:15", pe={1: "breakout", 2: "armed", 4: "trigger", 7: "breakout", 8: "invalidated", 9: "breakout"}),
]
STARTER_BY_ID = {case["id"]: case for case in STARTERS}


def _empty() -> dict:
    return {
        "version": SCHEMA_VERSION,
        "cases": {},
        "runs": [],
        "reviews": [],
        "deliveries": [],
        "source_snapshots": {},
        "fix_records": [],
        "reviewed_expectations": {},
        "coverage_reviews": [],
    }


def _migrate_v1(data: dict) -> dict:
    """Lift a version-1 log into version 2 without discarding evidence."""
    migrated = copy.deepcopy(data)
    migrated["version"] = SCHEMA_VERSION
    migrated.setdefault("source_snapshots", {})
    migrated.setdefault("fix_records", [])
    migrated.setdefault("reviewed_expectations", {})
    migrated.setdefault("coverage_reviews", [])
    for run in migrated.get("runs", []):
        if not isinstance(run, dict):
            continue
        if not isinstance(run.get("source"), dict):
            # Old runs only recorded line snippets and a disk fingerprint. Do
            # not pretend we can reconstruct the source they executed.
            run["source"] = {
                "status": "missing",
                "fingerprint": run.get("code_fingerprint"),
                "files": [],
                "git": {"available": False, "reason": "not captured by schema v1"},
                "captured_at": None,
            }
    return migrated


def _load() -> dict:
    data = read_json(STORE_FILE, _empty(), strict=True)
    if not isinstance(data, dict):
        raise StateReadError("Phase 2 Lab state has an unsupported format.")
    version = data.get("version")
    if version == 1:
        data = _migrate_v1(data)
        # Best-effort persist. A read-only or locked store must still be
        # readable in its migrated form instead of taking the Lab down.
        try:
            _write(data)
        except OSError:
            pass
    elif version != SCHEMA_VERSION:
        raise StateReadError("Phase 2 Lab state has an unsupported format.")
    required = (
        ("cases", dict), ("runs", list), ("reviews", list), ("deliveries", list),
        ("source_snapshots", dict), ("fix_records", list),
        ("reviewed_expectations", dict), ("coverage_reviews", list),
    )
    if not all(isinstance(data.get(key), kind) for key, kind in required):
        raise StateReadError("Phase 2 Lab state is incomplete.")
    return data


def _write(data: dict) -> None:
    if not write_json(STORE_FILE, data):
        raise OSError("Could not save the Phase 2 Lab log.")


def _catalog(data: dict) -> dict[str, dict]:
    return {**STARTER_BY_ID, **data["cases"]}


def _review_view(review: dict) -> str:
    """Present old and new decisions in the single review field."""
    if review.get("view"):
        return review["view"]
    if review.get("legacy"):
        notes = review.get("notes") or ""
    else:
        notes = review.get("notes") or review.get("reason") or review.get("observed") or ""
    desired = review.get("desired") or ""
    if notes and desired and notes != desired:
        return f"{notes}\n\nWhat should happen: {desired}"
    return notes or desired


def _present_review(review: dict | None) -> dict | None:
    if not review:
        return None
    verdict = review.get("verdict")
    structured = any(review.get(key) for key in ("observed", "reason", "comment_intent"))
    view = _review_view(review)
    return {
        **review,
        "view": view,
        "observed": review.get("observed") or review.get("notes") or "",
        "reason": review.get("reason") or review.get("notes") or "",
        "desired": review.get("desired") or (view if verdict == "change_requested" else ""),
        "comment_intent": review.get("comment_intent") or "",
        "legacy": bool(review.get("legacy")) if "legacy" in review else bool(not structured),
    }


def _summary(case: dict, data: dict, source: dict | None = None) -> dict:
    all_runs = [run for run in data["runs"] if run["case_id"] == case["id"]]
    runs = [run for run in all_runs if run["case_revision"] == case["revision"]]
    reviews = [review for review in data["reviews"] if review["case_id"] == case["id"] and review["case_revision"] == case["revision"]]
    latest = runs[-1] if runs else None
    decision = reviews[-1] if reviews else None
    review_by_run = {item["run_id"]: item for item in data["reviews"] if item["case_id"] == case["id"]}
    deliveries_by_run: dict[str, list[dict]] = {}
    for item in data["deliveries"]:
        if item["case_id"] == case["id"]:
            deliveries_by_run.setdefault(item["run_id"], []).append(item)
    delivery_by_run = {key: items[-1] for key, items in deliveries_by_run.items()}
    if source is None:
        source = source_view()
    history = [
        {
            "id": run["id"], "revision": run["case_revision"], "at": run["at"],
            "actual_summary": run["actual_summary"],
            "suggestion_matches": run["suggestion_matches"],
            "code_fingerprint": run["code_fingerprint"],
            "code_checks": run.get("code_checks", []),
            "code_checks_origin": "run",
            "code_checks_fingerprint": run.get("code_checks_fingerprint", run["code_fingerprint"]),
            "current_code_fingerprint": source["code_fingerprint"],
            "source_status": (run.get("source") or {}).get("status", "missing"),
            "source_fingerprint": (run.get("source") or {}).get("fingerprint"),
            "source_files": _run_files(run),
            "git": (run.get("source") or {}).get("git"),
            "verdict": review_by_run.get(run["id"], {}).get("verdict", "unreviewed"),
            "delivery": delivery_by_run.get(run["id"]),
            "deliveries": deliveries_by_run.get(run["id"], [])[-10:],
        }
        for run in all_runs[-20:]
    ]
    recorded = latest.get("code_checks") if latest else None
    checks = recorded if recorded is not None else _case_code_checks(case, source)
    checks_fingerprint = latest.get("code_checks_fingerprint", latest["code_fingerprint"]) if recorded is not None else source["code_fingerprint"]
    case_number = list(_catalog(data)).index(case["id"]) + 1
    recorded_source = (latest.get("source") or {}) if latest else {}
    return {
        **case,
        "case_number": case_number,
        "content_hash": _case_content_hash(case),
        "review_status": decision["verdict"] if decision else "unreviewed",
        "last_run": latest,
        "last_review": _present_review(decision),
        "last_delivery": delivery_by_run.get(latest["id"]) if latest else None,
        "run_count": len(all_runs),
        "history": history,
        "code_checks": checks,
        "code_checks_fingerprint": checks_fingerprint,
        "code_checks_origin": "run" if recorded is not None else "current",
        "code_checks_snapshot": recorded_source.get("status", "missing") if latest else "none",
        "current_code_fingerprint": source["code_fingerprint"],
        "fix": _fix_view(data, case),
        "reviewed_expectation": _expectation_entry(data, case),
    }


def catalog() -> dict:
    with _LOCK:
        data = _load()
        source = source_view()
        cases = [_summary(case, data, source) for case in _catalog(data).values()]
        return {
            "ok": True,
            "cases": cases,
            "rules": {key: {"description": value[0], "code": value[1]} for key, value in RULES.items()},
            "settings_defaults": {key: getattr(Nifty3PConfig(), key) for key in sorted(PARAMETERS)},
            "deliveries": data["deliveries"][-20:],
            "replay_alerts": replay_settings(),
            "engine": engine_status(),
            "fix_status_labels": FIX_STATUS_LABELS,
        }


def replay_settings() -> dict:
    settings = load_settings()
    return {
        "ok": True,
        "armed": bool(settings.get("nifty_lab_armed_test_enabled")),
        "trigger": bool(settings.get("nifty_lab_trigger_test_enabled")),
        "configured": bool(telegram.telegram_status().get("configured")),
        "window_start": settings["nifty_notify_window_start"],
        "window_end": settings["nifty_notify_window_end"],
    }


def source_view() -> dict:
    """Read the strategy source, degrading honestly if anchors no longer resolve."""
    try:
        return _source_view_impl()
    except (StopIteration, KeyError, TypeError, IndexError, AttributeError) as exc:
        path = BASE_DIR / "nifty_three_phase.py"
        lines = path.read_text(encoding="utf-8").splitlines()
        files = _current_files()
        engine = engine_status()
        return {
            "ok": True,
            "file": path.name,
            "lines": lines,
            "ranges": {},
            "anchors": {},
            "anchor_labels": CODE_CHECK_LABELS,
            "outline": [],
            "mapping_error": f"The current source no longer matches the Lab's line anchors ({exc}). Inspect this file manually and map the case again.",
            "code_fingerprint": _fingerprint(),
            "disk_code_fingerprint": engine["disk_fingerprint"],
            "engine": engine,
            "files": [_snapshot_ref(entry) for entry in files],
            "other_sources": [
                {"file": entry["file"], "sha256": entry["sha256"], "bytes": entry["bytes"], "lines": entry["content"].splitlines()}
                for entry in files
                if entry["file"] != path.name
            ],
        }


def _source_view_impl() -> dict:
    """Read the complete, fixed strategy source for the Lab's code drawer."""
    path = BASE_DIR / "nifty_three_phase.py"
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        files = _current_files()
        engine = engine_status()
        return {
            "ok": True,
            "file": path.name,
            "lines": lines,
            "ranges": {},
            "anchors": {},
            "anchor_labels": CODE_CHECK_LABELS,
            "outline": [],
            "parse_error": f"line {exc.lineno}: {exc.msg}",
            "code_fingerprint": _fingerprint(),
            "disk_code_fingerprint": engine["disk_fingerprint"],
            "engine": engine,
            "files": [_snapshot_ref(entry) for entry in files],
            "other_sources": [
                {"file": entry["file"], "sha256": entry["sha256"], "bytes": entry["bytes"], "lines": entry["content"].splitlines()}
                for entry in files
                if entry["file"] != path.name
            ],
        }
    definitions = {
        node.name: [node.lineno, node.end_lineno]
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.ClassDef))
    }

    def line_of(fragment: str) -> int:
        return next(index for index, line in enumerate(lines, 1) if fragment in line)

    def section(start: str, end: str) -> list[int]:
        return [line_of(start), line_of(end) - 1]

    ce_trigger = section("# ── CE trigger", "# ── PE trigger")
    pe_trigger = section("# ── PE trigger", "# ── CE state transitions")
    ce_states = section("# ── CE state transitions", "# ── PE state transitions")
    pe_states = [line_of("# ── PE state transitions"), definitions["simulate_patterns"][1]]
    ce_breakout = [line_of("if ce_state == 0:"), line_of("elif ce_state == 1:") - 1]
    pe_breakout = [line_of("if pe_state == 0:"), line_of("elif pe_state == 1:") - 1]
    ce_pullback = [line_of("elif ce_state == 1:"), line_of("elif ce_state == 2:") - 1]
    pe_pullback = [line_of("elif pe_state == 1:"), line_of("elif pe_state == 2:") - 1]
    ce_armed = [line_of("elif ce_state == 2:"), ce_states[1]]
    pe_armed = [line_of("elif pe_state == 2:"), pe_states[1]]
    ranges = {
        "breakout": {"CE": [definitions["_find_break_up"], ce_breakout], "PE": [definitions["_find_break_down"], pe_breakout]},
        "pullback": {"CE": [ce_pullback, ce_armed], "PE": [pe_pullback, pe_armed]},
        "trigger": {"CE": [ce_trigger], "PE": [pe_trigger]},
        "invalidation": {"CE": [ce_pullback, ce_armed], "PE": [pe_pullback, pe_armed]},
        "cooldown": {"CE": [definitions["_eligible_levels"], ce_trigger, ce_breakout], "PE": [definitions["_eligible_levels"], pe_trigger, pe_breakout]},
        "session": {"CE": [definitions["in_session"], ce_trigger], "PE": [definitions["in_session"], pe_trigger]},
        "multi_level": {"CE": [definitions["_find_break_up"], ce_breakout], "PE": [definitions["_find_break_down"], pe_breakout]},
    }
    def anchor(bounds: list[int], fragment: str) -> int | None:
        return next((number for number in range(bounds[0], bounds[1] + 1) if fragment in lines[number - 1]), None)

    # Resolve source anchors from the actual file, so a line inserted above a
    # rule does not point the Lab at a different statement.
    anchors = {
        "breakout": {
            "CE": {"direction": anchor(definitions["_find_break_up"], "if close <= open_"), "cross": anchor(definitions["_find_break_up"], "and close > level + float(cfg.brk_buf)"), "select": anchor(definitions["_find_break_up"], "if best is None or level > best:")},
            "PE": {"direction": anchor(definitions["_find_break_down"], "if close >= open_"), "cross": anchor(definitions["_find_break_down"], "and close < level - float(cfg.brk_buf)"), "select": anchor(definitions["_find_break_down"], "if best is None or level < best:")},
        },
        "pullback": {
            "CE": {"shape": anchor(ce_pullback, "bar_close < bar_open"), "tolerance": anchor(ce_pullback, "and bar_close >= ce_level"), "rearm": anchor(ce_armed, "and bar_high <= ce_pb_high")},
            "PE": {"shape": anchor(pe_pullback, "bar_close > bar_open"), "tolerance": anchor(pe_pullback, "and bar_close <= pe_level"), "rearm": anchor(pe_armed, "and bar_low >= pe_pb_low")},
        },
        "trigger": {
            "CE": {"wick": anchor(ce_trigger, "wick_break = bar_high > trigger_level"), "entry": anchor(ce_trigger, "entry = trigger_level"), "stop": anchor(ce_trigger, "stop = entry - risk"), "target": anchor(ce_trigger, "target=float(entry + float(cfg.rr_target) * risk)"), "color": anchor(ce_trigger, "trig = trig and bar_close > bar_open"), "session": anchor(ce_trigger, "if trig and session_ok and cfg.enable_ce:"), "risk": anchor(ce_trigger, "if risk >= float(cfg.min_risk_pts):"), "oi": anchor(ce_trigger, "oi = evaluate_oi_gate(CE,")},
            "PE": {"wick": anchor(pe_trigger, "wick_break = bar_low < trigger_level"), "entry": anchor(pe_trigger, "entry = trigger_level"), "stop": anchor(pe_trigger, "stop = entry + risk"), "target": anchor(pe_trigger, "target=float(entry - float(cfg.rr_target) * risk)"), "color": anchor(pe_trigger, "trig = trig and bar_close < bar_open"), "session": anchor(pe_trigger, "if trig and session_ok and cfg.enable_pe:"), "risk": anchor(pe_trigger, "if risk >= float(cfg.min_risk_pts):"), "oi": anchor(pe_trigger, "oi = evaluate_oi_gate(PE,")},
        },
        "invalidation": {
            "CE": {"wait_pullback": anchor(ce_pullback, "(i - ce_brk_bar) > int(cfg.max_wait_pb)"), "before_arm": anchor(ce_pullback, "elif bar_close < ce_level:"), "after_arm": anchor(ce_armed, "if bar_close < ce_pb_low - float(cfg.inval_buf):"), "wait_trigger": anchor(ce_armed, "and (i - ce_pb_bar) >= int(cfg.max_wait_trig)")},
            "PE": {"wait_pullback": anchor(pe_pullback, "(i - pe_brk_bar) > int(cfg.max_wait_pb)"), "before_arm": anchor(pe_pullback, "elif bar_close > pe_level:"), "after_arm": anchor(pe_armed, "if bar_close > pe_pb_high + float(cfg.inval_buf):"), "wait_trigger": anchor(pe_armed, "and (i - pe_pb_bar) >= int(cfg.max_wait_trig)")},
        },
        "cooldown": {
            "CE": {"eligible": anchor(definitions["_eligible_levels"], "if idx >= int(cooldowns.get(_level_key(price), 0))"), "mark": anchor(ce_trigger, "ce_cool[_level_key(ce_level)] ="), "scan": anchor(ce_breakout, "_eligible_levels(ladder.prices(), ce_cool, i)")},
            "PE": {"eligible": anchor(definitions["_eligible_levels"], "if idx >= int(cooldowns.get(_level_key(price), 0))"), "mark": anchor(pe_trigger, "pe_cool[_level_key(pe_level)] ="), "scan": anchor(pe_breakout, "_eligible_levels(ladder.prices(), pe_cool, i)")},
        },
        "session": {side: {"window": anchor(definitions["in_session"], "return start <= t < end"), "guard": anchor(trigger, "if trig and session_ok") } for side, trigger in (("CE", ce_trigger), ("PE", pe_trigger))},
        "multi_level": {
            "CE": {"select": anchor(definitions["_find_break_up"], "if best is None or level > best:")},
            "PE": {"select": anchor(definitions["_find_break_down"], "if best is None or level < best:")},
        },
    }
    outline = [
        {"label": "Configuration", "line": definitions["Nifty3PConfig"][0]},
        {"label": "Phase 1 · levels", "line": definitions["LadderBuilder"][0]},
        {"label": "Phase 3 · OI gate", "line": definitions["evaluate_oi_gate"][0]},
        {"label": "Phase 2 · state machine", "line": line_of("# Phase 2 — breakout")},
        {"label": "CE trigger", "line": ce_trigger[0]},
        {"label": "PE trigger", "line": pe_trigger[0]},
        {"label": "CE transitions", "line": ce_states[0]},
        {"label": "PE transitions", "line": pe_states[0]},
        {"label": "Backtest", "line": definitions["Trade"][0]},
    ]
    files = _current_files()
    others = [
        {
            "file": entry["file"],
            "sha256": entry["sha256"],
            "bytes": entry["bytes"],
            "lines": entry["content"].splitlines(),
        }
        for entry in files
        if entry["file"] != path.name
    ]
    engine = engine_status()
    return {
        "ok": True,
        "file": path.name,
        "lines": lines,
        "ranges": ranges,
        "anchors": anchors,
        "anchor_labels": CODE_CHECK_LABELS,
        "outline": outline,
        "code_fingerprint": _fingerprint(),
        "disk_code_fingerprint": engine["disk_fingerprint"],
        "engine": engine,
        "files": [_snapshot_ref(entry) for entry in files],
        "other_sources": others,
    }


def _case_code_checks(case: dict, source: dict) -> list[dict]:
    """Line map for the conditions this scenario asks the reviewer to judge."""
    bars = case["bars"]
    checks: list[dict] = []
    sides = ("CE", "PE") if case["side"] == "BOTH" else (case["side"],)
    for side in sides:
        expected_key = f"expected_{side.lower()}"

        def at(event: str, *, last: bool = False) -> str:
            matches = [bar["time"] for bar in bars if event in str(bar.get(expected_key) or "").split(",")]
            return (matches[-1] if last else matches[0]) if matches else bars[-1]["time"]

        plan: list[tuple[str, str, str]] = []
        rule = case["rule"]
        if rule in {"breakout", "trigger", "pullback", "invalidation"}:
            plan.append(("breakout", "cross", at("breakout")))
        if rule == "breakout":
            plan.insert(0, ("breakout", "direction", at("breakout")))
        elif rule == "trigger":
            plan.append(("pullback", "tolerance", at("armed")))
            has_trigger = any("trigger" in str(bar.get(expected_key) or "").split(",") for bar in bars)
            trigger_time = at("trigger") if has_trigger else bars[-1]["time"]
            wick_expected = any("wick" in str(bar.get(expected_key) or "").split(",") for bar in bars)
            plan.append(("trigger", "wick", at("wick") if wick_expected else trigger_time))
            plan.append(("trigger", "entry", trigger_time))
            plan.append(("trigger", "stop", trigger_time))
            plan.append(("trigger", "target", trigger_time))
        elif rule == "pullback":
            has_armed = any("armed" in str(bar.get(expected_key) or "").split(",") for bar in bars)
            if has_armed:
                plan.append(("pullback", "tolerance", at("armed")))
                if sum("armed" in str(bar.get(expected_key) or "").split(",") for bar in bars) > 1:
                    plan.append(("pullback", "rearm", at("armed", last=True)))
            elif any("invalidated" in str(bar.get(expected_key) or "").split(",") for bar in bars):
                # Case #5 revision: the reviewed pullback did not arm; it closed
                # through the level and invalidated. Show both reviewed conditions.
                plan.append(("pullback", "tolerance", at("invalidated")))
                plan.append(("invalidation", "before_arm", at("invalidated")))
        elif rule == "invalidation":
            has_armed = any("armed" in str(bar.get(expected_key) or "").split(",") for bar in bars)
            if any("expired" in str(bar.get(expected_key) or "").split(",") for bar in bars):
                plan.append(("invalidation", "wait_trigger" if has_armed else "wait_pullback", at("expired")))
            else:
                plan.append(("invalidation", "after_arm" if has_armed else "before_arm", at("invalidated")))
        elif rule == "session":
            plan.extend([("trigger", "entry", bars[-1]["time"]), ("session", "window", bars[-1]["time"]), ("trigger", "session", bars[-1]["time"])])
        elif rule == "cooldown":
            breakouts = [bar for bar in bars if "breakout" in str(bar.get(expected_key) or "").split(",")]
            later_breakout = breakouts[-1]["time"] if len(breakouts) > 1 else bars[-1]["time"]
            plan.extend([("trigger", "entry", at("trigger")), ("cooldown", "mark", at("trigger")), ("cooldown", "eligible", later_breakout), ("cooldown", "scan", later_breakout)])
        elif rule == "multi_level":
            plan.extend([("breakout", "cross", at("breakout")), ("multi_level", "select", at("breakout"))])

        for area, key, candle_time in plan:
            line = source["anchors"].get(area, {}).get(side, {}).get(key)
            exact = isinstance(line, int)
            if not exact:
                line = source["ranges"].get(area, {}).get(side, [[None]])[0][0]
            if not isinstance(line, int):
                continue
            checks.append({"file": source["file"], "line": line, "side": side, "rule": area, "key": key, "description": CODE_CHECK_LABELS.get(area, {}).get(key, RULES[area][0]), "source": source["lines"][line - 1].strip(), "candle_time": candle_time, "exact": exact})
    return checks


def _text(value: Any, name: str, limit: int, *, required=True) -> str:
    result = str(value or "").strip()
    if (required and not result) or len(result) > limit:
        raise LabError(f"{name} must be {'1–' if required else 'at most '}{limit} characters.")
    return result


def _revision_number(value: Any, name: str = "Revision") -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise LabError(f"{name} must be an integer.") from None
    if number < 0:
        raise LabError(f"{name} cannot be negative.")
    return number


def _finite(value: Any, name: str, *, minimum: float = 0.0) -> float:
    number = to_float(value)
    if number is None or number < minimum or number > 1_000_000:
        raise LabError(f"{name} must be a finite number between {minimum:g} and 1,000,000.")
    return number


def _events(value: Any) -> str:
    parts = [piece.strip().lower() for piece in str(value or "").split(",") if piece.strip()]
    if any(piece not in EVENTS for piece in parts) or len(parts) > 2:
        raise LabError("Expected events must be empty or comma-separated Phase 2 event names.")
    return ",".join(parts)


def validate_case(raw: dict, *, case_id: str, revision: int, origin: str) -> dict:
    if not isinstance(raw, dict):
        raise LabError("Case data must be an object.")
    title = _text(raw.get("title"), "Title", 120)
    question = _text(raw.get("question"), "Question", 500)
    rule = str(raw.get("rule") or "").strip()
    if rule not in RULES:
        raise LabError("Choose a known Phase 2 rule.")
    side = str(raw.get("side") or "").upper()
    if side not in {"CE", "PE", "BOTH"}:
        raise LabError("Side must be CE, PE, or BOTH.")
    raw_levels = raw.get("levels")
    if not isinstance(raw_levels, list) or not 1 <= len(raw_levels) <= 12:
        raise LabError("Enter 1–12 manual levels.")
    levels = sorted({_finite(value, "Level", minimum=0.01) for value in raw_levels})
    if len(levels) != len(raw_levels):
        raise LabError("Manual levels must be distinct.")
    raw_settings = raw.get("settings") or {}
    if not isinstance(raw_settings, dict) or set(raw_settings) - (PARAMETERS | LEGACY_PARAMETERS):
        raise LabError("One or more Phase 2 settings are unknown.")
    settings = {}
    for key, value in raw_settings.items():
        if key in BOOL_PARAMETERS:
            if not isinstance(value, bool):
                raise LabError(f"{key} must be true or false.")
            settings[key] = value
        elif key == "trade_session":
            if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{4}", value) or int(value[:2]) > 23 or int(value[2:4]) > 59 or int(value[5:7]) > 23 or int(value[7:]) > 59:
                raise LabError("trade_session must use HHMM-HHMM.")
            settings[key] = value
        else:
            number = _finite(value, key)
            if key in INT_PARAMETERS:
                if not number.is_integer() or number > 100:
                    raise LabError(f"{key} must be an integer from 0 to 100.")
                settings[key] = int(number)
            else:
                settings[key] = number
    raw_bars = raw.get("bars")
    if not isinstance(raw_bars, list) or not 2 <= len(raw_bars) <= MAX_BARS:
        raise LabError(f"Enter 2–{MAX_BARS} candles.")
    bars = []
    prior = None
    for i, row in enumerate(raw_bars):
        if not isinstance(row, dict):
            raise LabError(f"Candle {i+1} must be an object.")
        try:
            stamp = pd.Timestamp(str(row.get("time") or ""))
            if pd.isna(stamp):
                raise ValueError("missing timestamp")
            if stamp.tzinfo is None:
                stamp = stamp.tz_localize(IST)
            else:
                stamp = stamp.tz_convert(IST)
        except (ValueError, TypeError, OverflowError):
            raise LabError(f"Candle {i+1} needs a valid IST date and time.") from None
        if prior is not None and stamp - prior != pd.Timedelta(minutes=5):
            raise LabError("Candles must be in consecutive 5-minute order.")
        prior = stamp
        o, h, l, c = (_finite(row.get(name), f"Candle {i+1} {name}", minimum=0.01) for name in ("open", "high", "low", "close"))
        if h < max(o, c, l) or l > min(o, c, h):
            raise LabError(f"Candle {i+1} high/low do not contain open and close.")
        bars.append({"time": stamp.strftime("%Y-%m-%d %H:%M"), "open": o, "high": h, "low": l, "close": c, "expected_ce": _events(row.get("expected_ce")), "expected_pe": _events(row.get("expected_pe"))})
    return {"id": case_id, "revision": revision, "title": title, "question": question, "rule": rule, "side": side, "levels": levels, "settings": settings, "bars": bars, "review_status": "unreviewed", "origin": origin}


def save_case(raw: dict) -> dict:
    with _LOCK:
        data = _load()
        existing_id = str(raw.get("id") or "").strip()
        existing = _catalog(data).get(existing_id) if existing_id else None
        if existing_id and existing is None:
            raise LabError("Case no longer exists.")
        if existing and int(raw.get("revision") or 0) != existing["revision"]:
            raise LabError("This case changed in another tab. Reload it before saving.")
        base_hash = str(raw.get("base_hash") or "").strip()
        if existing and base_hash and base_hash != _case_content_hash(existing):
            raise LabError(
                "This Lab page is out of date: the case changed since the page loaded. "
                "Reload it, then run the case again."
            )
        # Keep settings a client omitted when dropping them would not be a real
        # change: deprecated no-ops (no longer rendered) and explicit values
        # that match today's default. Otherwise a default-value change makes
        # those settings look removable, bumps the revision, and orphans the
        # review and baseline attached to the previous revision.
        raw_settings = raw.get("settings") or {}
        if existing and isinstance(raw_settings, dict):
            defaults = {key: getattr(Nifty3PConfig(), key) for key in PARAMETERS}
            carried = {
                key: value
                for key, value in (existing.get("settings") or {}).items()
                if key not in raw_settings
                and (key in LEGACY_PARAMETERS or (key in defaults and value == defaults[key]))
            }
            if carried:
                raw = {**raw, "settings": {**carried, **raw_settings}}
        case_id = existing_id or uuid.uuid4().hex[:12]
        proposed = validate_case(raw, case_id=case_id, revision=(existing["revision"] + 1 if existing else 1), origin=(existing["origin"] if existing else "custom"))
        if existing and all(proposed[key] == existing[key] for key in ("title", "question", "rule", "side", "levels", "settings", "bars")):
            return {"ok": True, "case": _summary(existing, data), "unchanged": True}
        data["cases"][case_id] = proposed
        _write(data)
        return {"ok": True, "case": _summary(proposed, data), "unchanged": False}


def _config(case: dict) -> Nifty3PConfig:
    values = {**case["settings"], "oi_mode": OI_MODE_OFF, "enable_ce": case["side"] in {"CE", "BOTH"}, "enable_pe": case["side"] in {"PE", "BOTH"}}
    return Nifty3PConfig(**values)


def _fingerprint() -> str:
    """Fingerprint of the engine this process imported, not of the disk.

    A disk edit must not make an old run look like it used the new code. The
    run guard rejects a new run until the process has been restarted.
    """
    return _fingerprint_of([{"file": name, "sha256": sha} for name, sha in _LOADED_FILES])


def _explain(side: str, previous: Any, state: Any, bar: dict, previous_close: float | None, cfg: Nifty3PConfig, levels: list[float], cooling: list[float]) -> dict:
    if (side == "CE" and not cfg.enable_ce) or (side == "PE" and not cfg.enable_pe):
        return {"text": "This side is disabled for this case.", "measured": "—", "code": "Nifty3PConfig.enable_ce / enable_pe", "state": 0}
    events = list(state.ce_events if side == "CE" else state.pe_events)
    current = state.ce_state if side == "CE" else state.pe_state
    prior = (previous.ce_state if side == "CE" else previous.pe_state) if previous else 0
    level = (previous.ce_level if side == "CE" else previous.pe_level) if previous else None
    pb = (previous.ce_pb_high if side == "CE" else previous.pe_pb_low) if previous else None
    if events:
        last = events[-1]
        kind = last["kind"]
        if kind == "breakout":
            measured = f"close {bar['close']:.2f}; level {last['level']:.2f} ± buffer {cfg.brk_buf:g}"
            code = RULES["breakout"][1]
        elif kind == "armed":
            measured = f"close {bar['close']:.2f}; level {last['level']:.2f}"
            code = RULES["pullback"][1]
        elif kind in {"trigger", "blocked", "wick"}:
            threshold = (pb + cfg.trig_buf) if side == "CE" and pb is not None else ((pb - cfg.trig_buf) if pb is not None else None)
            measured = f"{'high' if side == 'CE' else 'low'} {bar['high' if side == 'CE' else 'low']:.2f}; close {bar['close']:.2f}; trigger line {threshold:.2f}" if threshold is not None else f"close {bar['close']:.2f}"
            code = RULES["trigger"][1]
        else:
            measured = f"close {bar['close']:.2f}; level {level:.2f}" if level is not None else f"close {bar['close']:.2f}"
            code = RULES["invalidation"][1]
        detail = last.get("reason") or {"breakout": f"Price crossed the {'highest' if side == 'CE' else 'lowest'} eligible configured level with the required candle direction.", "armed": "The pullback met its shape and close-side checks.", "trigger": "The wick crossed the pullback level; entry is the crossing price with the fixed stop/target.", "wick": "The wick crossed, but the candle-colour filter rejected it."}.get(kind, kind.title())
        return {"text": detail, "measured": measured, "code": code, "state": current}
    if prior == 1 and level is not None:
        color = "red" if side == "CE" else "green"
        measured = f"open {bar['open']:.2f}, close {bar['close']:.2f}; level {level:.2f}"
        correct_color = bar["close"] < bar["open"] if side == "CE" else bar["close"] > bar["open"]
        close_side_ok = bar["close"] >= level if side == "CE" else bar["close"] <= level
        if not correct_color:
            reason = f"This is not a {color} pullback candle."
        elif not close_side_ok:
            reason = "The pullback closed on the wrong side of the level."
        else:
            reason = "Waiting for a qualifying pullback."
        return {"text": reason, "measured": measured, "code": RULES["pullback"][1], "state": current}
    if prior == 2 and pb is not None:
        threshold = pb + cfg.trig_buf if side == "CE" else pb - cfg.trig_buf
        # The wick is the trigger; entry is the crossing price.
        crossed = bar["high"] > threshold if side == "CE" else bar["low"] < threshold
        color_required = cfg.require_green_trig if side == "CE" else cfg.require_red_trig
        color_ok = bar["close"] > bar["open"] if side == "CE" else bar["close"] < bar["open"]
        session_ok = in_session(pd.Timestamp(bar["time"], tz=IST), cfg.trade_session)
        if crossed and color_required and not color_ok:
            reason = "The trigger price was reached, but the candle-color filter rejected it."
        elif crossed and not session_ok:
            reason = f"The trigger price was reached outside the {cfg.trade_session} trading session; no call was emitted."
        else:
            reason = f"Still armed. Waiting for the wick to {'rise above' if side == 'CE' else 'fall below'} {threshold:.2f} and satisfy the candle-color filter."
        return {"text": reason, "measured": f"high {bar['high']:.2f}, low {bar['low']:.2f}, close {bar['close']:.2f}; trigger line {threshold:.2f}", "code": RULES["trigger"][1], "state": current}
    for held in cooling:
        crossing = previous_close is not None and ((bar["close"] > bar["open"] and previous_close <= held + cfg.brk_buf and bar["close"] > held + cfg.brk_buf and bar["close"] - held <= cfg.max_break_dist) if side == "CE" else (bar["close"] < bar["open"] and previous_close >= held - cfg.brk_buf and bar["close"] < held - cfg.brk_buf and held - bar["close"] <= cfg.max_break_dist))
        if crossing:
            return {"text": f"A fresh breakout crossed {held:.2f}, but that level is still in its {cfg.cooldown_bars}-bar cooldown after a signal.", "measured": f"previous close {previous_close:.2f}; current close {bar['close']:.2f}; cooling level {held:.2f}", "code": RULES["cooldown"][1], "state": current}
    return {"text": "No eligible breakout across the configured levels; a directional close must cross a level plus its breakout buffer.", "measured": f"previous close {previous_close:.2f}, current close {bar['close']:.2f}; levels {', '.join(f'{x:.2f}' for x in levels)}; buffer {cfg.brk_buf:g}" if previous_close is not None else "First candle establishes the prior close.", "code": RULES["breakout"][1], "state": current}


def _execute(case: dict) -> dict:
    bars = case["bars"]
    frame = pd.DataFrame({"timestamp": [pd.Timestamp(row["time"], tz=IST) for row in bars], "open": [row["open"] for row in bars], "high": [row["high"] for row in bars], "low": [row["low"] for row in bars], "close": [row["close"] for row in bars], "volume": [0] * len(bars)})
    levels = [Level(price, "MAN", 0, 0, True, source="manual", origin="manual") for price in case["levels"]]
    anchors = Anchors(max(case["levels"]), min(case["levels"]), max(case["levels"]), min(case["levels"]), max(case["levels"]), min(case["levels"]))
    overrides = {stamp.date(): Ladder(levels, [], float(frame.iloc[0]["close"]), stamp, 0, anchors) for stamp in frame["timestamp"]}
    cfg = _config(case)
    pattern = simulate_patterns(frame, cfg, track_states=True, variant="lab", ladder_overrides=overrides)
    steps = []
    matches = []
    for i, (row, state) in enumerate(zip(bars, pattern.states)):
        prev = pattern.states[i-1] if i else None
        cooling = {side: [signal.level for signal in pattern.signals if signal.side == side and signal.signal_idx < i < signal.signal_idx + cfg.cooldown_bars] for side in ("CE", "PE")}
        actual_ce = [event["kind"] for event in state.ce_events]
        actual_pe = [event["kind"] for event in state.pe_events]
        expected_ce = [part for part in row["expected_ce"].split(",") if part]
        expected_pe = [part for part in row["expected_pe"].split(",") if part]
        selected_sides = ["CE", "PE"] if case["side"] == "BOTH" else [case["side"]]
        match = all((actual_ce == expected_ce if side == "CE" else actual_pe == expected_pe) for side in selected_sides)
        matches.append(match)
        steps.append({"index": i, "bar": row, "state": {"ce": state.ce_state, "pe": state.pe_state, "ce_level": state.ce_level, "pe_level": state.pe_level, "ce_pb_high": state.ce_pb_high, "ce_pb_low": state.ce_pb_low, "pe_pb_high": state.pe_pb_high, "pe_pb_low": state.pe_pb_low}, "events": {"ce": json_safe(state.ce_events), "pe": json_safe(state.pe_events)}, "explain": {"ce": _explain("CE", prev, state, row, bars[i-1]["close"] if i else None, cfg, case["levels"], cooling["CE"]), "pe": _explain("PE", prev, state, row, bars[i-1]["close"] if i else None, cfg, case["levels"], cooling["PE"])}, "matches_suggestion": match})
    signals = []
    for signal in pattern.signals:
        item = json_safe(signal.to_dict())
        item["time"] = signal.signal_time.strftime("%H:%M")
        signals.append(item)
    summary = ", ".join(f"{item['side']} trigger at {item['time']}" for item in signals) if signals else "No call"
    return {"steps": steps, "signals": signals, "actual_summary": summary, "suggestion_matches": all(matches), "code_fingerprint": _fingerprint()}


def run_case(case_id: str) -> dict:
    with _LOCK:
        status = _source_status()
        if status["restart_required"]:
            changed = ", ".join(
                f"{item['file']} ({str(item['loaded'] or 'missing')[:8]} loaded → {str(item['disk'] or 'missing')[:8]} on disk)"
                for item in status["changed_files"]
            )
            raise RestartRequired(
                "Restart required: the Flask process is still running code loaded before the "
                f"source edit ({changed}). Restart the server, refresh this page, then run the case again."
            )
        data = _load()
        case = _catalog(data).get(case_id)
        if not case:
            raise LabError("Case not found.")
        validated = validate_case(case, case_id=case["id"], revision=case["revision"], origin=case["origin"])
        result = _execute(validated)
        source = source_view()
        captured = _capture_source(data)
        run = {
            "id": uuid.uuid4().hex[:16],
            "case_id": case_id,
            "case_revision": case["revision"],
            "at": iso(ist_now()),
            "case_snapshot": validated,
            "code_checks": _case_code_checks(validated, source),
            "code_checks_fingerprint": captured["fingerprint"],
            "code_fingerprint": captured["fingerprint"],
            "source": captured,
            **result,
        }
        run["code_fingerprint"] = captured["fingerprint"]
        data["runs"].append(run)
        _trim_runs(data)
        _prune_snapshots(data)
        _write(data)
        return {"ok": True, "run": run, "engine": engine_status()}


def _find_run(data: dict, run_id: str) -> dict:
    run = next((item for item in data["runs"] if item.get("id") == run_id), None)
    if not run:
        raise LabError("Run not found. Run the case again.")
    return run


def get_run(run_id: str) -> dict:
    with _LOCK:
        data = _load()
        run = _find_run(data, run_id)
        reviews = [item for item in data["reviews"] if item["run_id"] == run_id]
        deliveries = [item for item in data["deliveries"] if item["run_id"] == run_id]
        return {
            "ok": True,
            "run": run,
            "review": _present_review(reviews[-1]) if reviews else None,
            "deliveries": deliveries,
            "engine": engine_status(),
            "fix": _fix_view(data, run["case_snapshot"]),
            "expectation": _expectation_entry(data, run["case_snapshot"]),
        }


def _fixture_signature(case: dict) -> dict:
    """Identity of the replayed market scenario, not of its suggested answer.

    Suggested/reviewed events are evidence, not fixture data: they live in
    ``reviewed_expectations`` and may be edited without invalidating a saved
    before/after pair. Pairing therefore compares the case revision, candles,
    levels, rule, side, and settings.
    """
    signature = {key: case.get(key) for key in CASE_FIXTURE_FIELDS if key != "bars"}
    signature["bars"] = [
        {key: bar.get(key) for key in ("time", "open", "high", "low", "close")}
        for bar in case.get("bars") or []
    ]
    return signature


def _canonical(value: Any) -> Any:
    """Canonical JSON shape.

    Starter cases store integers while a validated case stores floats; Python
    treats 99 and 99.0 as equal but JSON does not. Normalise numbers so a case
    hash is stable across those representations.
    """
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict):
        return {str(key): _canonical(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    return value


def _fixture_hash(case: dict) -> str:
    payload = json.dumps(_canonical(_fixture_signature(case)), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _case_content_hash(case: dict) -> str:
    """Hash of the editable case content a browser loaded.

    Starter content can change without a revision bump, so an old tab could
    otherwise overwrite it and create a misleading new revision. The catalog
    hands this value to the browser; a save must echo the value it loaded.
    """
    payload = _canonical({
        key: case.get(key)
        for key in ("title", "question", "rule", "side", "levels", "settings", "bars")
    })
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _expectation_key(case_id: str, revision: int) -> str:
    return f"{case_id}:{int(revision)}"


def _expectation_entry(data: dict, case: dict) -> dict | None:
    entry = data.get("reviewed_expectations", {}).get(_expectation_key(case["id"], case["revision"]))
    if not isinstance(entry, dict):
        return None
    if entry.get("fixture_hash") != _fixture_hash(case):
        # The case fixture changed after this approval; keep it addressable but
        # never treat it as current approval for the edited case.
        return {**entry, "stale": True, "stale_reason": "The case fixture changed after this expectation was saved."}
    return {**entry, "stale": False, "stale_reason": None}


def _expectation_timeline(entry: dict | None) -> list[dict]:
    return list((entry or {}).get("expectations") or [])


def _expectation_mismatches(run: dict, entry: dict | None) -> list[dict]:
    if not entry:
        return [{"time": None, "side": None, "message": "No reviewer-approved expectation is saved."}]
    if entry.get("stale"):
        return [{"time": None, "side": None, "message": entry.get("stale_reason") or "The expectation is stale."}]
    expectations = _expectation_timeline(entry)
    steps = run.get("steps") or []
    if len(expectations) != len(steps):
        return [{"time": None, "side": None, "message": "The saved expectation has a different number of candles."}]
    signals = {(item.get("side"), int(item.get("signal_idx", -1))) for item in run.get("signals") or []}
    problems: list[dict] = []
    for index, (step, expected) in enumerate(zip(steps, expectations)):
        for side in ("ce", "pe"):
            actual = [event.get("kind") for event in (step.get("events") or {}).get(side) or []]
            wanted = [part for part in str(expected.get(side) or "").split(",") if part]
            if actual != wanted:
                problems.append({
                    "time": step["bar"]["time"], "side": side.upper(), "kind": "events",
                    "message": f"Engine events {', '.join(actual) or 'none'}; reviewed expectation {', '.join(wanted) or 'none'}.",
                })
            wanted_signal = bool(expected.get(f"signal_{side}"))
            actual_signal = (side.upper(), index) in signals
            if wanted_signal != actual_signal:
                problems.append({
                    "time": step["bar"]["time"], "side": side.upper(), "kind": "signal",
                    "message": f"Engine {'emitted' if actual_signal else 'emitted no'} signal; reviewed expectation {'signal' if wanted_signal else 'no signal'}.",
                })
    return problems


def save_expectations(raw: dict) -> dict:
    """Save the reviewer-approved timeline separately from starter suggestions."""
    case_id = str(raw.get("case_id") or "").strip()
    revision = raw.get("revision")
    with _LOCK:
        data = _load()
        case = _catalog(data).get(case_id)
        if not case:
            raise LabError("Case not found.")
        if revision is not None and _revision_number(revision) != int(case["revision"]):
            raise LabError("This case changed in another tab. Reload it before saving expectations.")
        items = raw.get("expectations")
        bars = case["bars"]
        if not isinstance(items, list) or len(items) != len(bars):
            raise LabError(f"Reviewed expectations need exactly {len(bars)} candle rows.")
        expectations: list[dict] = []
        for index, (item, bar) in enumerate(zip(items, bars)):
            if not isinstance(item, dict):
                raise LabError(f"Expectation {index + 1} must be an object.")
            time_value = str(item.get("time") or bar["time"]).strip()
            if time_value != bar["time"]:
                raise LabError(f"Expectation {index + 1} must use the case candle time {bar['time']}.")
            signal_ce = item.get("signal_ce", "trigger" in str(item.get("ce") or "").split(","))
            signal_pe = item.get("signal_pe", "trigger" in str(item.get("pe") or "").split(","))
            if not isinstance(signal_ce, bool) or not isinstance(signal_pe, bool):
                raise LabError("Expected signal fields must be true or false.")
            expectations.append({
                "time": bar["time"],
                "ce": _events(item.get("ce")),
                "pe": _events(item.get("pe")),
                "signal_ce": signal_ce,
                "signal_pe": signal_pe,
            })
        run = None
        if raw.get("run_id"):
            run = _find_run(data, str(raw["run_id"]))
            if run["case_id"] != case["id"] or int(run["case_revision"]) != int(case["revision"]):
                raise LabError("That run does not belong to this case revision.")
        entry = {
            "case_id": case["id"],
            "case_revision": case["revision"],
            "fixture_hash": _fixture_hash(case),
            "expectations": expectations,
            "note": _text(raw.get("note"), "Expectation note", 1000, required=False),
            "run_id": run["id"] if run else None,
            "saved_at": iso(ist_now()),
        }
        data["reviewed_expectations"][_expectation_key(case["id"], case["revision"])] = entry
        _write(data)
        return {"ok": True, "expectation": entry}


def _case_fix_records(data: dict, case_id: str, revision: int) -> list[dict]:
    return [
        record for record in data["fix_records"]
        if record.get("case_id") == case_id and int(record.get("case_revision") or 0) == int(revision)
    ]


def _expectation_hash(entry: dict | None) -> str | None:
    if not entry:
        return None
    payload = json.dumps(entry.get("expectations") or [], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _disk_hashes() -> dict[str, str]:
    return {item["file"]: item["sha256"] for item in _current_files()}


def _fix_view(data: dict, case: dict) -> dict:
    records = _case_fix_records(data, case["id"], case["revision"])
    latest = records[-1] if records else None
    verdict = _latest_review_verdict(data, case["id"], case["revision"])
    allowed = FIX_STATUSES.get(verdict, ())
    if verdict == "needs_evidence":
        return {
            "status": "needs_evidence",
            "status_label": "Need more data — no fix status",
            "allowed": [],
            "record": latest,
            "stale": False,
            "stale_reason": None,
            "history": records[-20:],
        }
    if not latest:
        return {
            "status": "not_started",
            "status_label": FIX_STATUS_LABELS["not_started"],
            "allowed": list(allowed),
            "record": None,
            "stale": False,
            "stale_reason": None,
            "history": [],
        }
    stale_reason = None
    verification = latest.get("verification") or {}
    if latest.get("status") in FIX_VERIFIED:
        current = _catalog(data).get(case["id"])
        if not current or int(current["revision"]) != int(latest.get("case_revision") or 0):
            stale_reason = "The case revision changed after verification."
        elif verification.get("source_hashes") != _disk_hashes():
            stale_reason = "The strategy or notifier source changed after verification."
        elif verification.get("baseline_run_id") and not any(run.get("id") == verification["baseline_run_id"] for run in data["runs"]):
            stale_reason = "The verified baseline run is no longer in the run store."
        elif verification.get("comparison_run_id") and not any(run.get("id") == verification["comparison_run_id"] for run in data["runs"]):
            stale_reason = "The verified comparison run is no longer in the run store."
        elif verification.get("expectation_hash") != _expectation_hash(_expectation_entry(data, case)):
            stale_reason = "The reviewer-approved expectation changed after verification."
    return {
        "status": latest["status"],
        "status_label": FIX_STATUS_LABELS.get(latest["status"], latest["status"]),
        "allowed": list(allowed),
        "record": latest,
        "stale": bool(stale_reason),
        "stale_reason": stale_reason,
        "history": records[-20:],
    }


def _latest_review_verdict(data: dict, case_id: str, revision: int) -> str | None:
    reviews = [
        review for review in data["reviews"]
        if review.get("case_id") == case_id and int(review.get("case_revision") or 0) == int(revision)
    ]
    return reviews[-1]["verdict"] if reviews else None


def _validate_pair(data: dict, baseline_id: str, comparison_id: str) -> tuple[dict, dict]:
    baseline = _find_run(data, baseline_id)
    current = _find_run(data, comparison_id)
    if baseline["id"] == current["id"]:
        raise LabError("Choose two different runs to compare.")
    if baseline["case_id"] != current["case_id"]:
        raise LabError("The two runs belong to different cases; choose a matching baseline.")
    left = _canonical(_fixture_signature(baseline["case_snapshot"]))
    right = _canonical(_fixture_signature(current["case_snapshot"]))
    if left != right:
        raise LabError(
            "The two runs do not share the same case revision and fixture. "
            "Choose a baseline from the same revision, or rerun the current case before comparing."
        )
    return baseline, current


def _reviewed_lines(raw: dict, hashes: dict[str, str], contents: dict[str, str]) -> tuple[list[dict], list[dict]]:
    raw_lines = raw.get("reviewed_lines") or []
    if not isinstance(raw_lines, list) or len(raw_lines) > 800:
        raise LabError("Reviewed lines must be a list of at most 800 items.")
    lines: list[dict] = []
    for item in raw_lines:
        if not isinstance(item, dict):
            continue
        name = str(item.get("file") or "").strip()
        if name not in hashes:
            raise LabError(f"Reviewed line file is not part of this run: {name or '(missing)'}.")
        try:
            number = int(item.get("line"))
        except (TypeError, ValueError):
            raise LabError("Reviewed line numbers must be integers.") from None
        if not 1 <= number <= len(contents[name].splitlines()):
            raise LabError(f"Reviewed line {number} is outside {name}.")
        lines.append({
            "file": name,
            "line": number,
            "sha256": hashes[name],
            "source": contents[name].splitlines()[number - 1].strip()[:300],
        })
    raw_hunks = raw.get("reviewed_hunks") or []
    if not isinstance(raw_hunks, list) or len(raw_hunks) > 200:
        raise LabError("Reviewed hunks must be a list of at most 200 items.")
    hunks: list[dict] = []
    for item in raw_hunks:
        if not isinstance(item, dict):
            continue
        name = str(item.get("file") or "").strip()
        if name not in hashes:
            raise LabError(f"Reviewed hunk file is not part of this run: {name or '(missing)'}.")
        try:
            old_start = int(item.get("old_start") or 0)
            new_start = int(item.get("new_start") or 0)
            old_end = int(item.get("old_end") or old_start)
            new_end = int(item.get("new_end") or new_start)
        except (TypeError, ValueError):
            raise LabError("Reviewed hunk positions must be integers.") from None
        line_count = len(contents[name].splitlines())
        if old_start < 0 or new_start < 0 or old_end < old_start or new_end < new_start:
            raise LabError("Reviewed hunk positions are invalid.")
        if new_start > line_count or new_end > line_count:
            raise LabError("Reviewed hunk is outside the current source file.")
        hunks.append({
            "file": name,
            "old_start": old_start,
            "old_end": old_end,
            "new_start": new_start,
            "new_end": new_end,
            "sha256": hashes[name],
            "id": str(item.get("id") or f"{name}:{old_start}:{new_start}")[:160],
        })
    return lines, hunks


def _behavior_signature(run: dict) -> str:
    payload = {
        "events": [[step.get("events") for step in run.get("steps") or []]],
        "signals": sorted(
            (item.get("side"), int(item.get("signal_idx", -1)))
            for item in run.get("signals") or []
        ),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _append_fix_record(data: dict, **fields: Any) -> dict:
    record = {
        "id": uuid.uuid4().hex[:16],
        "at": iso(ist_now()),
        "actor": "reviewer",
        **fields,
    }
    data["fix_records"].append(record)
    if len(data["fix_records"]) > MAX_FIX_RECORDS:
        protected = {"verified_fixed", "documentation_verified"}
        trim = len(data["fix_records"]) - MAX_FIX_RECORDS
        kept: list[dict] = []
        for item in data["fix_records"]:
            if trim and item.get("status") not in protected:
                trim -= 1
                continue
            kept.append(item)
        data["fix_records"] = kept
    return record


def set_fix_status(raw: dict) -> dict:
    """Move a case's fix status, with pair and final-review checks for verify."""
    status = str(raw.get("status") or "").strip()
    case_id = str(raw.get("case_id") or "").strip()
    actor = _text(raw.get("actor"), "Reviewer label", 80, required=False) or "reviewer"
    note = _text(raw.get("note"), "Reviewer note", 2000, required=False)
    regressions = _text(raw.get("regressions"), "Regression results", 2000, required=False)
    with _LOCK:
        data = _load()
        case = _catalog(data).get(case_id)
        if not case:
            raise LabError("Case not found.")
        if raw.get("case_revision") is not None and _revision_number(raw["case_revision"]) != int(case["revision"]):
            raise LabError("The case changed in another tab. Reload it before changing the fix status.")
        reviews = [
            review for review in data["reviews"]
            if review.get("case_id") == case["id"] and int(review.get("case_revision") or 0) == int(case["revision"])
        ]
        review = reviews[-1] if reviews else None
        if not review:
            raise LabError("Save your verdict before changing the fix status.")
        verdict = review["verdict"]
        allowed = FIX_STATUSES.get(verdict)
        if allowed is None:
            raise LabError("A Need more data review cannot have a fix status. Save an evidence note instead.")
        if status not in allowed:
            labels = ", ".join(FIX_STATUS_LABELS[item] for item in allowed)
            raise LabError(f"Fix status for this case must be one of: {labels}.")
        if status in {"retest_passed", "verified_fixed"} and verdict != "change_requested":
            raise LabError("Only a Wrong verdict can reach retest and verified-fixed status.")
        if status in {"reviewed_correct", "documentation_verified"} and verdict != "correct":
            raise LabError("Documentation statuses belong to a Correct verdict.")
        baseline_id = str(raw.get("baseline_run_id") or review.get("run_id") or "")
        comparison_id = str(raw.get("comparison_run_id") or "")
        baseline = current = None
        if baseline_id:
            baseline = _find_run(data, baseline_id)
            if baseline["case_id"] != case["id"] or int(baseline["case_revision"]) != int(case["revision"]):
                raise LabError("The baseline run does not belong to this case revision.")
        if comparison_id:
            current = _find_run(data, comparison_id)
        if status in FIX_PAIR_REQUIRED:
            if not comparison_id:
                raise LabError("Choose the comparison run for this status.")
            if not baseline_id:
                raise LabError("Choose a baseline run for this status.")
            if baseline_id != review["run_id"]:
                raise LabError("The baseline must be the run you actually reviewed. Select that run as the baseline.")
            baseline, current = _validate_pair(data, baseline_id, comparison_id)
        if status in {"retest_passed", "verified_fixed"}:
            expectation = _expectation_entry(data, case)
            if not expectation:
                raise LabError("Save your reviewed expected timeline before marking a retest passed.")
            if expectation.get("stale"):
                raise LabError(expectation.get("stale_reason") or "The reviewed expectation is stale.")
            problems = _expectation_mismatches(current, expectation)
            if problems:
                first = problems[0]
                raise LabError(
                    "The comparison run does not match your reviewed expectation"
                    + (f" at {first['time']} {first['side']}: " if first.get("time") else ": ")
                    + first["message"]
                )
        engine = _source_status()
        if status in FIX_VERIFIED and engine["restart_required"]:
            raise RestartRequired(
                "Restart required before verification: source files on disk no longer match the running engine."
            )
        hashes = _disk_hashes()
        contents = {item["file"]: item["content"] for item in _current_files()}
        reviewed_lines, reviewed_hunks = _reviewed_lines(raw, hashes, contents)
        if status == "verified_fixed":
            if raw.get("final_review") is not True:
                raise LabError("Verification needs an explicit final review action.")
            if not reviewed_lines and not reviewed_hunks:
                raise LabError("Tick at least one reviewed line or hunk before marking verified fixed.")
            if _run_hashes(current) != hashes:
                raise LabError("The comparison run did not execute the current source hashes. Run the case again.")
        if status == "documentation_verified":
            if raw.get("final_review") is not True:
                raise LabError("Documentation verification needs an explicit final review action.")
            if _run_hashes(current) != hashes:
                raise LabError("The comparison run did not execute the current source hashes. Run the case again.")
            if _behavior_signature(baseline) != _behavior_signature(current):
                raise LabError("Documentation verification expects behavior to stay unchanged; the two runs differ.")
        expectation = _expectation_entry(data, case)
        verification = None
        if status in FIX_VERIFIED:
            verification = {
                "at": iso(ist_now()),
                "baseline_run_id": baseline_id,
                "comparison_run_id": comparison_id,
                "source_hashes": hashes,
                "source_fingerprint": engine["disk_fingerprint"],
                "expectation_hash": _expectation_hash(expectation),
                "reviewed_lines": reviewed_lines,
                "reviewed_hunks": reviewed_hunks,
                "reviewer_note": note,
                "regressions": regressions,
                "actor": actor,
            }
        record = _append_fix_record(
            data,
            case_id=case["id"],
            case_revision=case["revision"],
            review_id=review["id"],
            verdict=verdict,
            status=status,
            note=note,
            regressions=regressions,
            baseline_run_id=baseline_id or None,
            comparison_run_id=comparison_id or None,
            source_hashes=hashes,
            source_fingerprint=engine["disk_fingerprint"],
            expectation_key=_expectation_key(case["id"], case["revision"]) if expectation else None,
            reviewed_lines=reviewed_lines,
            reviewed_hunks=reviewed_hunks,
            verification=verification,
        )
        _write(data)
        return {"ok": True, "fix": _fix_view(data, case), "record": record}


def _change_request(run: dict, verdict: str, notes: str, desired: str) -> str:
    case = run["case_snapshot"]
    candles = "\n".join(f"- {bar['time']}  O {bar['open']:.2f}  H {bar['high']:.2f}  L {bar['low']:.2f}  C {bar['close']:.2f}  expected CE={bar['expected_ce'] or 'none'} PE={bar['expected_pe'] or 'none'}" for bar in case["bars"])
    checks = run.get("code_checks")
    if checks is None:
        checks = _case_code_checks(case, source_view())
    code_lines = "\n".join(f"- {item['candle_time']} IST · {item['side']} · {item['file']}:{item['line']} · {item['description']} — {item['source']}" for item in checks)
    line_origin = "run snapshot" if run.get("code_checks") is not None else "current source mapping for an older run"
    expected_signals = [side for bar in case["bars"] for side in ("CE", "PE") if "trigger" in bar[f"expected_{side.lower()}"].split(",")]
    fixture = json.dumps({"case": case, "expected_signals": expected_signals}, indent=2)
    review_text = f"My view: {notes}" if notes and notes == desired else f"My reasoning: {notes or '—'}\nDesired behavior: {desired or '—'}"
    return f"# Phase 2 change request: {case['title']}\n\nCase: {case['id']} revision {case['revision']} · run {run['id']} · code {run['code_fingerprint']}\nRule: {RULES[case['rule']][0]} ({RULES[case['rule']][1]} in nifty_three_phase.py)\nQuestion: {case['question']}\nLevels: {', '.join(str(level) for level in case['levels'])} · settings: {case['settings']}\nActual: {run['actual_summary']} · suggested event timeline matches: {run['suggestion_matches']}\nVerdict: {verdict}\n{review_text}\n\nCode checks ({line_origin}):\n{code_lines}\n\nCandles and expected events:\n{candles}\n\nReproducible case data:\n```json\n{fixture}\n```\n\nAcceptance: reproduce this case with the production Phase 2 engine; assert the reviewed events and signal/no-signal outcome, then run the existing Phase 2 regression suite.\n"


def review_run(run_id: str, raw: dict) -> dict:
    verdict = str(raw.get("verdict") or "").strip()
    if verdict not in VERDICTS:
        raise LabError("Choose Correct, Wrong, or Need more data.")
    legacy_view = "view" in raw
    legacy_notes = "notes" in raw and not any(key in raw for key in ("observed", "reason"))
    legacy = legacy_view or legacy_notes
    if legacy_view:
        view = _text(raw.get("view"), "My view", 8000, required=False)
        observed = reason = view
        desired = _text(raw.get("desired"), "Desired behavior", 2000, required=False) if "desired" in raw else ""
        if verdict == "change_requested" and not desired:
            desired = view
        comment_intent = ""
        if verdict == "change_requested" and not view:
            raise LabError("Describe the desired behavior for a change request in My view.")
    elif legacy_notes:
        view = _text(raw.get("notes"), "My view", 2000, required=False)
        observed = reason = view
        desired = _text(raw.get("desired"), "Desired behavior", 2000, required=False)
        comment_intent = ""
        if verdict == "change_requested" and not desired:
            raise LabError("Describe the desired behavior for a change request in My view.")
    else:
        observed = _text(raw.get("observed"), "Observed behavior", 2000, required=False)
        reason = _text(raw.get("reason"), "Reasoning", 2000, required=False)
        desired = _text(raw.get("desired"), "Desired behavior", 2000, required=False)
        comment_intent = _text(raw.get("comment_intent"), "Comment intent", 1000, required=False)
        view = _review_view({"observed": observed, "reason": reason, "desired": desired})
        if verdict == "change_requested" and not desired:
            raise LabError("Describe the desired behavior for this change request.")
        if verdict == "correct" and not (observed or reason):
            raise LabError("Describe what you observed or why this condition is correct.")
        if verdict == "needs_evidence" and not (observed or reason):
            raise LabError("Describe what evidence is still needed.")
    notes = reason or observed or view
    with _LOCK:
        data = _load()
        run = _find_run(data, run_id)
        expectation = _expectation_entry(data, run["case_snapshot"])
        if verdict == "correct":
            if expectation and not expectation.get("stale"):
                problems = _expectation_mismatches(run, expectation)
                if problems:
                    first = problems[0]
                    raise LabError(
                        "The run does not match your saved reviewed expectations"
                        + (f" at {first['time']} {first['side']}: " if first.get("time") else ": ")
                        + first["message"]
                        + " Edit the case or expectations and rerun before approving."
                    )
            elif not run["suggestion_matches"]:
                raise LabError("Expected events differ from the engine. Edit the expected events and rerun before approving.")
        review = {
            "id": uuid.uuid4().hex[:16],
            "run_id": run_id,
            "case_id": run["case_id"],
            "case_revision": run["case_revision"],
            "at": iso(ist_now()),
            "verdict": verdict,
            "observed": observed,
            "desired": desired,
            "reason": reason,
            "comment_intent": comment_intent,
            "notes": notes,
            "view": view,
            "legacy": legacy,
            "source": run.get("source") or {"status": "missing", "files": []},
            "change_request": _change_request(run, verdict, notes, desired),
        }
        data["reviews"].append(review)
        status = {"change_requested": "not_started", "correct": "reviewed_correct"}.get(verdict)
        if status:
            _append_fix_record(
                data,
                case_id=run["case_id"],
                case_revision=run["case_revision"],
                review_id=review["id"],
                verdict=verdict,
                status=status,
                note="",
                baseline_run_id=run_id,
                comparison_run_id=None,
                source_hashes={item["file"]: item["sha256"] for item in _run_files(run)},
                source_fingerprint=(run.get("source") or {}).get("fingerprint"),
                expectation_key=_expectation_key(run["case_id"], run["case_revision"]) if expectation else None,
                reviewed_lines=[],
                reviewed_hunks=[],
                verification=None,
            )
        _write(data)
        case = _catalog(data).get(run["case_id"])
        return {
            "ok": True,
            "review": _present_review(review),
            "fix": _fix_view(data, case) if case else None,
            "expectation": expectation,
        }


def _signal_map(run: dict) -> dict[tuple[str, int], dict]:
    return {(item["side"], int(item.get("signal_idx", -1))): item for item in run.get("signals") or []}


def _signal_presence(signals: dict, index: int) -> dict[str, bool]:
    return {side: (side, index) in signals for side in ("CE", "PE")}


def _diff_hunks(old_lines: list[str], new_lines: list[str], context: int = 3) -> list[dict]:
    import difflib
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    groups = list(matcher.get_grouped_opcodes(context))
    hunks: list[dict] = []
    for group in groups:
        lines: list[dict] = []
        old_numbers: list[int] = []
        new_numbers: list[int] = []
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for offset in range(i2 - i1):
                    old_no, new_no = i1 + offset + 1, j1 + offset + 1
                    old_numbers.append(old_no)
                    new_numbers.append(new_no)
                    lines.append({"type": "context", "old": old_no, "new": new_no, "text": old_lines[i1 + offset]})
            else:
                if tag in {"replace", "delete"}:
                    for offset in range(i1, i2):
                        old_numbers.append(offset + 1)
                        lines.append({"type": "remove", "old": offset + 1, "new": None, "text": old_lines[offset]})
                if tag in {"replace", "insert"}:
                    for offset in range(j1, j2):
                        new_numbers.append(offset + 1)
                        lines.append({"type": "add", "old": None, "new": offset + 1, "text": new_lines[offset]})
        old_start = min(old_numbers) if old_numbers else 0
        new_start = min(new_numbers) if new_numbers else 0
        old_end = max(old_numbers) if old_numbers else 0
        new_end = max(new_numbers) if new_numbers else 0
        hunks.append({
            "old_start": old_start,
            "old_end": old_end,
            "new_start": new_start,
            "new_end": new_end,
            "header": f"@@ -{old_start},{old_end - old_start + 1 if old_start else 0} +{new_start},{new_end - new_start + 1 if new_start else 0} @@",
            "lines": lines,
        })
    return hunks


def _side_by_side(old_lines: list[str], new_lines: list[str]) -> list[dict]:
    import difflib
    rows: list[dict] = []
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                rows.append({"type": "context", "old": i1 + offset + 1, "new": j1 + offset + 1, "old_text": old_lines[i1 + offset], "new_text": new_lines[j1 + offset]})
        elif tag == "replace":
            length = max(i2 - i1, j2 - j1)
            for offset in range(length):
                old_no = i1 + offset + 1 if i1 + offset < i2 else None
                new_no = j1 + offset + 1 if j1 + offset < j2 else None
                rows.append({
                    "type": "replace",
                    "old": old_no,
                    "new": new_no,
                    "old_text": old_lines[old_no - 1] if old_no else "",
                    "new_text": new_lines[new_no - 1] if new_no else "",
                })
        elif tag == "delete":
            for offset in range(i1, i2):
                rows.append({"type": "remove", "old": offset + 1, "new": None, "old_text": old_lines[offset], "new_text": ""})
        elif tag == "insert":
            for offset in range(j1, j2):
                rows.append({"type": "add", "old": None, "new": offset + 1, "old_text": "", "new_text": new_lines[offset]})
    return rows


def _diff_file(data: dict, name: str, baseline: dict, current: dict) -> dict:
    old_ref = next((item for item in _run_files(baseline) if item.get("file") == name), None)
    new_ref = next((item for item in _run_files(current) if item.get("file") == name), None)
    old_content = _snapshot_content(data, (old_ref or {}).get("sha256"))
    new_content = _snapshot_content(data, (new_ref or {}).get("sha256"))
    old_sha = (old_ref or {}).get("sha256")
    new_sha = (new_ref or {}).get("sha256")
    if old_sha and new_sha and old_sha == new_sha:
        status = "unchanged"
    elif not old_sha and new_sha:
        status = "added"
    elif old_sha and not new_sha:
        status = "removed"
    elif old_sha and new_sha:
        status = "changed"
    else:
        status = "unknown"
    baseline_checks = [item for item in baseline.get("code_checks") or [] if item.get("file") == name]
    current_checks = [item for item in current.get("code_checks") or [] if item.get("file") == name]
    hunks = _diff_hunks(old_content.splitlines(), new_content.splitlines()) if old_content is not None and new_content is not None and status == "changed" else []
    for hunk in hunks:
        hunk["baseline_checks"] = [
            item for item in baseline_checks
            if hunk["old_start"] <= int(item.get("line") or 0) <= hunk["old_end"]
        ]
        hunk["current_checks"] = [
            item for item in current_checks
            if hunk["new_start"] <= int(item.get("line") or 0) <= hunk["new_end"]
        ]
        hunk["id"] = f"{name}:{hunk['old_start']}:{hunk['new_start']}"
    rows = _side_by_side(old_content.splitlines(), new_content.splitlines()) if old_content is not None and new_content is not None else []
    return {
        "file": name,
        "status": status,
        "old_sha256": old_sha,
        "new_sha256": new_sha,
        "old_lines": len(old_content.splitlines()) if old_content is not None else None,
        "new_lines": len(new_content.splitlines()) if new_content is not None else None,
        "snapshot_available": old_content is not None and new_content is not None,
        "snippet_only": old_content is None or new_content is None,
        "hunks": hunks,
        "rows": rows,
        "baseline_checks": baseline_checks,
        "current_checks": current_checks,
    }


def _event_kinds(step: dict, side: str) -> list[str]:
    return [str(item.get("kind")) for item in ((step.get("events") or {}).get(side) or [])]


def _reviewed_candle_expectation(expectation: dict | None, bar: dict, index: int) -> dict:
    items = _expectation_timeline(expectation)
    if expectation and not expectation.get("stale") and index < len(items):
        item = items[index]
        return {
            "source": "reviewed",
            "ce": item.get("ce") or "",
            "pe": item.get("pe") or "",
            "signal_ce": bool(item.get("signal_ce")),
            "signal_pe": bool(item.get("signal_pe")),
        }
    return {
        "source": "starter",
        "ce": bar.get("expected_ce") or "",
        "pe": bar.get("expected_pe") or "",
        "signal_ce": "trigger" in str(bar.get("expected_ce") or "").split(","),
        "signal_pe": "trigger" in str(bar.get("expected_pe") or "").split(","),
    }


def _event_timeline(run: dict) -> list[dict]:
    signals = _signal_map(run)
    rows = []
    for index, step in enumerate(run.get("steps") or []):
        presence = _signal_presence(signals, index)
        rows.append({
            "index": index,
            "time": step["bar"]["time"],
            "ce": _event_kinds(step, "ce"),
            "pe": _event_kinds(step, "pe"),
            "signal_ce": presence["CE"],
            "signal_pe": presence["PE"],
            "summary": " · ".join(
                [f"CE {', '.join(_event_kinds(step, 'ce'))}" if _event_kinds(step, "ce") else "",
                 f"PE {', '.join(_event_kinds(step, 'pe'))}" if _event_kinds(step, "pe") else ""]
            ).strip(" ·") or "no event",
        })
    return rows


def compare_runs(baseline_id: str, comparison_id: str) -> dict:
    """Pair two runs on the same fixture and explain every candle difference."""
    with _LOCK:
        data = _load()
        baseline, current = _validate_pair(data, baseline_id, comparison_id)
        case = baseline["case_snapshot"]
        expectation = _expectation_entry(data, case)
        old_signals = _signal_map(baseline)
        new_signals = _signal_map(current)
        old_steps = baseline.get("steps") or []
        new_steps = current.get("steps") or []
        if len(old_steps) != len(new_steps):
            raise LabError("The paired runs have different candle counts and cannot be compared.")
        candles = []
        added: list[dict] = []
        removed: list[dict] = []
        delayed: list[dict] = []
        signal_added: list[dict] = []
        signal_removed: list[dict] = []
        signal_delayed: list[dict] = []
        changed = 0
        unchanged = 0
        for index, (old_step, new_step) in enumerate(zip(old_steps, new_steps)):
            time_label = new_step["bar"]["time"]
            differences: list[str] = []
            for side, key in (("ce", "CE"), ("pe", "PE")):
                old_kinds = _event_kinds(old_step, side)
                new_kinds = _event_kinds(new_step, side)
                old_counts: dict[str, int] = {}
                for kind in old_kinds:
                    old_counts[kind] = old_counts.get(kind, 0) + 1
                for kind in new_kinds:
                    if old_counts.get(kind, 0):
                        old_counts[kind] -= 1
                    else:
                        differences.append(f"{key} {kind} added")
                        added.append({"time": time_label, "candle": index, "side": key, "kind": kind})
                for kind, count in old_counts.items():
                    for _ in range(count):
                        differences.append(f"{key} {kind} removed")
                        removed.append({"time": time_label, "candle": index, "side": key, "kind": kind})
                if old_kinds == new_kinds and old_kinds:
                    differences.append(f"{key} unchanged")
            for side in ("CE", "PE"):
                old_present = (side, index) in old_signals
                new_present = (side, index) in new_signals
                if new_present and not old_present:
                    differences.append(f"{side} call added")
                    signal_added.append({"time": time_label, "candle": index, "side": side})
                elif old_present and not new_present:
                    differences.append(f"{side} call removed")
                    signal_removed.append({"time": time_label, "candle": index, "side": side})
                elif old_present and new_present:
                    differences.append(f"{side} call unchanged")
            meaningful = [item for item in differences if "unchanged" not in item]
            if meaningful:
                changed += 1
            else:
                unchanged += 1
                if not differences:
                    differences.append("no change")
            candles.append({
                "index": index,
                "time": time_label,
                "bar": new_step["bar"],
                "baseline": {
                    "state": old_step.get("state"),
                    "events": old_step.get("events"),
                    "explain": old_step.get("explain"),
                    "signal_ce": (("CE", index) in old_signals),
                    "signal_pe": (("PE", index) in old_signals),
                },
                "current": {
                    "state": new_step.get("state"),
                    "events": new_step.get("events"),
                    "explain": new_step.get("explain"),
                    "signal_ce": (("CE", index) in new_signals),
                    "signal_pe": (("PE", index) in new_signals),
                },
                "reviewed": _reviewed_candle_expectation(expectation, new_step["bar"], index),
                "differences": differences,
            })
        for side in ("CE", "PE"):
            for kind in sorted(EVENTS):
                old_indices = [index for index, step in enumerate(old_steps) if kind in _event_kinds(step, side.lower())]
                new_indices = [index for index, step in enumerate(new_steps) if kind in _event_kinds(step, side.lower())]
                if not old_indices or not new_indices or len(old_indices) != len(new_indices):
                    continue
                if all(after >= before for before, after in zip(old_indices, new_indices)) and any(after > before for before, after in zip(old_indices, new_indices)):
                    delayed.append({
                        "side": side,
                        "kind": kind,
                        "baseline_time": old_steps[old_indices[0]]["bar"]["time"],
                        "current_time": new_steps[new_indices[0]]["bar"]["time"],
                        "candles_later": new_indices[0] - old_indices[0],
                    })
        for side in ("CE", "PE"):
            old_indices = [index for index in range(len(old_steps)) if (side, index) in old_signals]
            new_indices = [index for index in range(len(new_steps)) if (side, index) in new_signals]
            if not old_indices or not new_indices or len(old_indices) != len(new_indices):
                continue
            if all(after >= before for before, after in zip(old_indices, new_indices)) and any(after > before for before, after in zip(old_indices, new_indices)):
                signal_delayed.append({
                    "side": side,
                    "baseline_time": old_steps[old_indices[0]]["bar"]["time"],
                    "current_time": new_steps[new_indices[0]]["bar"]["time"],
                    "candles_later": new_indices[0] - old_indices[0],
                })
        mismatches = _expectation_mismatches(current, expectation) if expectation else []
        files = []
        for name in ALLOWLIST:
            files.append(_diff_file(data, name, baseline, current))
        changed_files = [item["file"] for item in files if item["status"] != "unchanged"]
        return {
            "ok": True,
            "pair": {
                "baseline": {
                    "id": baseline["id"], "at": baseline["at"],
                    "code_fingerprint": baseline.get("code_fingerprint"),
                    "source_status": (baseline.get("source") or {}).get("status", "missing"),
                    "source_files": _run_files(baseline),
                    "git": (baseline.get("source") or {}).get("git"),
                },
                "current": {
                    "id": current["id"], "at": current["at"],
                    "code_fingerprint": current.get("code_fingerprint"),
                    "source_status": (current.get("source") or {}).get("status", "missing"),
                    "source_files": _run_files(current),
                    "git": (current.get("source") or {}).get("git"),
                },
                "case_id": case["id"],
                "case_revision": case["revision"],
                "fixture_hash": _fixture_hash(case),
                "compatible": True,
            },
            "summary": {
                "baseline": baseline.get("actual_summary"),
                "current": current.get("actual_summary"),
                "added": added,
                "removed": removed,
                "delayed": delayed,
                "signal_added": signal_added,
                "signal_removed": signal_removed,
                "signal_delayed": signal_delayed,
                "changed_candles": changed,
                "unchanged_candles": unchanged,
                "outcome_changed": baseline.get("actual_summary") != current.get("actual_summary") or bool(added or removed or signal_added or signal_removed),
                "changed_files": changed_files,
            },
            "candles": candles,
            "diff": {
                "files": files,
                "available": all(item["hunks"] or item["status"] == "unchanged" for item in files) and any(item["status"] == "changed" for item in files),
                "snippet_only": any(item["snippet_only"] for item in files),
                "note": (
                    "A full source snapshot is unavailable for "
                    + ", ".join(item["file"] for item in files if item["snippet_only"])
                    + "; only captured line snippets can be compared for that file. "
                    "Other changed files still show full diffs."
                ) if any(item["snippet_only"] for item in files) else None,
            },
            "expectation": expectation,
            "expectation_mismatches": mismatches,
        }


def source_snapshot(sha256: str) -> dict:
    sha = str(sha256 or "").strip()
    if not re.fullmatch(r"[a-f0-9]{64}", sha):
        raise LabError("A source snapshot needs a SHA-256 hash.")
    with _LOCK:
        data = _load()
        entry = data["source_snapshots"].get(sha)
        if not entry:
            raise LabError("Source snapshot not found. It may belong to an older retained run.")
        return {"ok": True, "snapshot": {**entry, "lines": entry["content"].splitlines(), "content": entry["content"]}}


PROMPT_TEMPLATE = """Task: Address my Phase 2 Lab review for test case #{{CASE_NUMBER}} (ID {{CASE_ID}}, revision {{CASE_REVISION}}).

Review verdict: {{REVIEW_VERDICT}}                 # correct | change_requested
Case title: {{CASE_TITLE}}
Question being tested: {{CASE_QUESTION}}
Side / rule: {{SIDE}} / {{RULE}}
Manual levels: {{LEVELS}}
Case settings: {{CASE_SETTINGS_JSON}}
Baseline run: {{BASELINE_RUN_ID}} at {{BASELINE_RUN_TIME_IST}}
Baseline source files and SHA-256 hashes: {{BASELINE_FILE_HASHES}}
Current source files and SHA-256 hashes when prompt was generated: {{CURRENT_FILE_HASHES}}

My review and reasoning:
{{REVIEW_TEXT}}
Change goal: {{REVIEW_GOAL}}

Use this format for an in-code comment beside each reviewed condition you change or confirm:
# TestCase#{{CASE_NUMBER}} ({{CASE_ID}}): <my reason for this condition>
Replace the placeholder with a concise version of the reason from my review; never leave the placeholder in code. Keep the exact TestCase#<number> spelling and stable ID together so I can search for the comment. Repeat the full tag for every case in a grouped reference; never abbreviate a list or range.

Baseline engine result: {{BASELINE_ACTUAL_SUMMARY}}
Reviewed expected event timeline and signal/no-signal result:
{{REVIEWED_EXPECTED_TIMELINE}}
Baseline actual event timeline:
{{BASELINE_ACTUAL_TIMELINE}}

Relevant source checks captured with the baseline run (file, line, key, source text):
{{BASELINE_CODE_CHECKS}}
Current source checks (file, line, key, source text):
{{CURRENT_CODE_CHECKS}}

Exact reproducible case fixture:
```json
{{CASE_FIXTURE_JSON}}
```

Instructions:
1. Inspect the current repository and confirm the file hashes. If they differ from the prompt, identify the changed condition before editing. Treat line numbers as navigation hints; find the condition by function, rule key, and source text.
2. If verdict is change_requested: use my reasoning and any reviewer-approved expected timeline to make the smallest strategy change for this exact fixture. The starter timeline alone is only a suggestion. If my note does not specify the desired outcome clearly, ask before changing code. Add the case-numbered comment beside the changed condition using my stated reason. Check adjacent branches, CE/PE symmetry when applicable, session, cooldown, and notifier behavior touched by the edit.
3. If verdict is correct: preserve the condition and behavior. Add the case-numbered comment beside the accepted condition using my stated reason. Do not invent reasoning or claim that this single case proves all market behavior. If an existing comment already says this clearly, add the case number and ID there instead of duplicating it.
4. Add or update a focused regression test that exercises the reviewed condition and asserts the relevant event timeline and signal/no-signal outcome. Run the Phase 2 tests and any other affected tests. Do not send test alerts or modify live notification settings.
5. Return the exact files and conditions changed, a unified diff, tests and results, any behavior outside this fixture that changed, and any unresolved uncertainty. I will rerun the case and inspect the before/after comparison in the Lab before marking it verified.
"""

EVIDENCE_PROMPT_TEMPLATE = """Task: Gather evidence for my Phase 2 Lab case #{{CASE_NUMBER}} (ID {{CASE_ID}}, revision {{CASE_REVISION}}).

Review verdict: needs_evidence
Case title: {{CASE_TITLE}}
Question being tested: {{CASE_QUESTION}}
Side / rule: {{SIDE}} / {{RULE}}
Manual levels: {{LEVELS}}
Case settings: {{CASE_SETTINGS_JSON}}
Baseline run: {{BASELINE_RUN_ID}} at {{BASELINE_RUN_TIME_IST}}
Baseline source files and SHA-256 hashes: {{BASELINE_FILE_HASHES}}

My review and evidence question:
{{REVIEW_TEXT}}
Current source files and SHA-256 hashes: {{CURRENT_FILE_HASHES}}

Baseline engine result: {{BASELINE_ACTUAL_SUMMARY}}
Baseline actual event timeline:
{{BASELINE_ACTUAL_TIMELINE}}

Exact reproducible case fixture:
```json
{{CASE_FIXTURE_JSON}}
```

Instructions:
1. Do not change the strategy, notifier, case, or live notification settings for this request.
2. Identify the smallest additional evidence that would resolve this question (for example a replay window, a paper observation, a notifier-path trace, or an options/OI data source).
3. Explain what the current Lab fixture can and cannot prove. The Lab uses manual levels, bypasses live OI and spot filters, and does not recover real intrabar ordering.
4. Return the evidence plan, the exact data or commands needed, and any unresolved uncertainty. I will decide the verdict after reviewing the evidence.
"""


def _hash_lines(files: list[dict]) -> str:
    if not files:
        return "— (missing: this run was saved before source snapshots existed)"
    return "\n" + "\n".join(f"- {item.get('file')}: {item.get('sha256')}" for item in files)


def _render_expected_timeline(entry: dict | None, case: dict) -> str:
    if entry and not entry.get("stale"):
        rows = []
        for item in _expectation_timeline(entry):
            rows.append(
                f"- {item['time']} — CE: {item.get('ce') or 'none'}; PE: {item.get('pe') or 'none'}"
                f" · signal CE: {'yes' if item.get('signal_ce') else 'no'}; PE: {'yes' if item.get('signal_pe') else 'no'}"
            )
        return "\n".join(rows) or "— (missing: no candle rows saved)"
    starter = []
    for bar in case.get("bars") or []:
        starter.append(
            f"- {bar['time']} — CE: {bar.get('expected_ce') or 'none'}; PE: {bar.get('expected_pe') or 'none'}"
            " (starter suggestion only — not reviewer-approved)"
        )
    note = "— (no reviewer-approved expectation saved; starter suggestions are shown for context only)"
    return note + ("\n" + "\n".join(starter) if starter else "")


def _render_run_timeline(run: dict) -> str:
    rows = _event_timeline(run)
    if not rows:
        return "— (missing: this run has no candles)"
    return "\n".join(
        f"- {row['time']} — CE: {', '.join(row['ce']) or 'none'}; PE: {', '.join(row['pe']) or 'none'}"
        f" · signal CE: {'yes' if row['signal_ce'] else 'no'}; PE: {'yes' if row['signal_pe'] else 'no'}"
        for row in rows
    )


def _render_prompt_checks(checks: list[dict]) -> str:
    if not checks:
        return "— (missing: this run saved no source line checks)"
    return "\n" + "\n".join(
        f"- {item.get('side')} · {item.get('file')}:{item.get('line')} · {item.get('rule')}/{item.get('key')} — {item.get('source')}"
        for item in checks
    )


def _fixture_prompt(case: dict, expectation: dict | None) -> str:
    signals = []
    source = "starter"
    if expectation and not expectation.get("stale"):
        source = "reviewed"
        for item in _expectation_timeline(expectation):
            if item.get("signal_ce"):
                signals.append({"time": item["time"], "side": "CE"})
            if item.get("signal_pe"):
                signals.append({"time": item["time"], "side": "PE"})
    else:
        for bar in case.get("bars") or []:
            if "trigger" in str(bar.get("expected_ce") or "").split(","):
                signals.append({"time": bar["time"], "side": "CE"})
            if "trigger" in str(bar.get("expected_pe") or "").split(","):
                signals.append({"time": bar["time"], "side": "PE"})
    payload = {
        "case": case,
        "expected_signals": signals,
        "expected_signal_source": source,
        "reviewed_expectations": _expectation_timeline(expectation) if source == "reviewed" else [],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False, default=str)


def _render_prompt(template: str, values: dict[str, str]) -> str:
    return re.sub(r"\{\{([A-Z0-9_]+)\}\}", lambda match: values.get(match.group(1)) or "— (missing)", template)


def _prompt_review_text(review: dict) -> str:
    """Use one note for new reviews while preserving older structured detail."""
    if review.get("legacy") or not any(review.get(key) for key in ("observed", "reason", "comment_intent")):
        return _review_view(review)
    parts = [
        ("Observed", review.get("observed")),
        ("Reason", review.get("reason")),
        ("What should happen", review.get("desired")),
        ("Code comment", review.get("comment_intent")),
    ]
    return "\n".join(f"{label}: {value}" for label, value in parts if value)


def build_prompt(run_id: str, review_id: str | None = None) -> dict:
    """Render the coding-agent prompt from a saved review and its baseline run."""
    with _LOCK:
        data = _load()
        run = _find_run(data, run_id)
        reviews = [item for item in data["reviews"] if item.get("run_id") == run_id]
        review = next((item for item in reviews if item.get("id") == review_id), None) if review_id else (reviews[-1] if reviews else None)
        if not review:
            raise LabError("Save a verdict for this run before generating a coding-agent prompt.")
        if review.get("run_id") != run["id"]:
            raise LabError("The saved review does not belong to this baseline run.")
        case = run["case_snapshot"]
        expectation = _expectation_entry(data, case)
        current_files = _current_files()
        current_checks = _case_code_checks(case, source_view())
        verdict = review.get("verdict")
        baseline_files = _run_files(run)
        case_number = list(_catalog(data)).index(case["id"]) + 1
        values = {
            "CASE_NUMBER": str(case_number),
            "CASE_ID": case["id"],
            "CASE_REVISION": str(case["revision"]),
            "REVIEW_VERDICT": verdict,
            "CASE_TITLE": case["title"],
            "CASE_QUESTION": case["question"],
            "SIDE": case["side"],
            "RULE": case["rule"],
            "LEVELS": ", ".join(str(item) for item in case["levels"]),
            "CASE_SETTINGS_JSON": json.dumps(case.get("settings") or {}, ensure_ascii=False),
            "BASELINE_RUN_ID": run["id"],
            "BASELINE_RUN_TIME_IST": f"{str(run.get('at') or '').replace('T', ' ')[:19]} IST",
            "BASELINE_FILE_HASHES": _hash_lines(baseline_files),
            "CURRENT_FILE_HASHES": _hash_lines([_snapshot_ref(item) for item in current_files]),
            "REVIEW_TEXT": _prompt_review_text(review) or "— (missing)",
            "REVIEW_GOAL": "not applicable: preserve the accepted behavior" if verdict == "correct" else "Apply the desired rule in my reasoning and any reviewer-approved expected timeline.",
            "BASELINE_ACTUAL_SUMMARY": run.get("actual_summary") or "— (missing)",
            "REVIEWED_EXPECTED_TIMELINE": _render_expected_timeline(expectation, case),
            "BASELINE_ACTUAL_TIMELINE": _render_run_timeline(run),
            "BASELINE_CODE_CHECKS": _render_prompt_checks(run.get("code_checks") or []),
            "CURRENT_CODE_CHECKS": _render_prompt_checks(current_checks),
            "CASE_FIXTURE_JSON": _fixture_prompt(case, expectation),
        }
        template = EVIDENCE_PROMPT_TEMPLATE if verdict == "needs_evidence" else PROMPT_TEMPLATE
        prompt = _render_prompt(template, values)
        return {
            "ok": True,
            "prompt": prompt,
            "run_id": run_id,
            "review_id": review["id"],
            "verdict": verdict,
            "baseline_hashes": {item["file"]: item["sha256"] for item in baseline_files},
            "current_hashes": {item["file"]: item["sha256"] for item in current_files},
            "engine": engine_status(),
        }


def _executable_lines(source: str) -> tuple[list[dict], list[dict]]:
    tree = ast.parse(source)
    lines = source.splitlines()

    def is_docstring(node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        )

    executable = []
    seen = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.stmt) and not is_docstring(node) and node.lineno not in seen:
            seen.add(node.lineno)
            executable.append({"line": node.lineno, "text": lines[node.lineno - 1].strip()[:300], "kind": type(node).__name__})
    executable.sort(key=lambda item: item["line"])
    conditions = []
    seen_conditions = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.If, ast.While, ast.IfExp)):
            key = (node.lineno, "condition")
            if key not in seen_conditions:
                seen_conditions.add(key)
                conditions.append({"line": node.lineno, "text": lines[node.lineno - 1].strip()[:300], "kind": "branch"})
        if isinstance(node, ast.comprehension):
            for condition in node.ifs:
                line = getattr(condition, "lineno", None)
                key = (line, "comprehension")
                if line and key not in seen_conditions:
                    seen_conditions.add(key)
                    conditions.append({"line": line, "text": lines[line - 1].strip()[:300], "kind": "comprehension"})
    conditions.sort(key=lambda item: item["line"])
    return executable, conditions


def coverage_view(file: str = "nifty_three_phase.py") -> dict:
    name = str(file or "nifty_three_phase.py")
    if name not in ALLOWLIST:
        raise LabError("Coverage is only available for allowlisted strategy files.")
    with _LOCK:
        data = _load()
        entry = _file_entry(name)
        executable, conditions = _executable_lines(entry["content"])
        reviewed: dict[int, set[str]] = {}
        stale: dict[int, set[str]] = {}
        unresolved: list[dict] = []
        for record in data["fix_records"]:
            case_label = str(record.get("case_id") or "manual")
            for item in record.get("reviewed_lines") or []:
                if item.get("file") != name:
                    continue
                try:
                    number = int(item.get("line"))
                except (TypeError, ValueError):
                    continue
                if item.get("sha256") == entry["sha256"]:
                    reviewed.setdefault(number, set()).add(case_label)
                else:
                    stale.setdefault(number, set()).add(case_label)
            for hunk in record.get("reviewed_hunks") or []:
                if hunk.get("file") != name:
                    continue
                try:
                    start = int(hunk.get("new_start") or 0)
                    end = int(hunk.get("new_end") or start)
                except (TypeError, ValueError):
                    continue
                for number in range(start, end + 1):
                    if hunk.get("sha256") == entry["sha256"]:
                        reviewed.setdefault(number, set()).add(case_label)
                    else:
                        stale.setdefault(number, set()).add(case_label)
        for record in data.get("coverage_reviews") or []:
            if record.get("file") != name:
                continue
            for number in record.get("lines") or []:
                try:
                    number = int(number)
                except (TypeError, ValueError):
                    continue
                if record.get("sha256") == entry["sha256"]:
                    reviewed.setdefault(number, set()).add("manual")
                else:
                    stale.setdefault(number, set()).add("manual")
        lines = []
        for item in executable:
            number = item["line"]
            cases = sorted(reviewed.get(number) or [])
            stale_cases = sorted(stale.get(number) or [])
            if cases:
                status = "reviewed"
            elif stale_cases:
                status = "stale"
            else:
                status = "not_reviewed"
            lines.append({**item, "status": status, "cases": cases, "stale_cases": stale_cases})
            if status == "stale":
                unresolved.append({"line": number, "text": item["text"], "reason": "Reviewed source hash differs from the current file."})
        executable_numbers = {item["line"] for item in lines}
        for number in sorted(stale):
            if number not in executable_numbers:
                unresolved.append({
                    "line": number,
                    "text": "",
                    "reason": "This reviewed line is no longer an executable line in the current source.",
                })
        condition_rows = []
        for item in conditions:
            cases = sorted(reviewed.get(item["line"]) or [])
            condition_rows.append({**item, "status": "reviewed" if cases else "not_reviewed", "cases": cases})
        reviewed_count = sum(1 for item in lines if item["status"] == "reviewed")
        stale_count = sum(1 for item in lines if item["status"] == "stale")
        unreviewed_count = sum(1 for item in lines if item["status"] == "not_reviewed")
        unreviewed_conditions = sum(1 for item in condition_rows if item["status"] != "reviewed")
        return {
            "ok": True,
            "file": name,
            "sha256": entry["sha256"],
            "total_lines": len(lines),
            "reviewed_lines": reviewed_count,
            "unreviewed_lines": unreviewed_count,
            "stale_lines": stale_count,
            "conditions_total": len(condition_rows),
            "conditions_unreviewed": unreviewed_conditions,
            "unresolved": unresolved,
            "complete": unreviewed_count == 0 and stale_count == 0 and unreviewed_conditions == 0,
            "lines": lines,
            "conditions": condition_rows,
            "branch_coverage": {
                "measured": False,
                "note": "Branch exercise is not measured here. Manual review coverage must not be read as branch or test coverage.",
            },
            "test_coverage": {
                "measured": False,
                "note": "Run the project's tests with coverage to measure execution; the Lab records only human review.",
            },
        }


def review_coverage(raw: dict) -> dict:
    name = str(raw.get("file") or "nifty_three_phase.py")
    if name not in ALLOWLIST:
        raise LabError("Coverage review is only available for allowlisted strategy files.")
    actor = _text(raw.get("actor"), "Reviewer label", 80, required=False) or "reviewer"
    note = _text(raw.get("note"), "Coverage note", 1000, required=False)
    values = raw.get("lines")
    if not isinstance(values, list) or not values or len(values) > 2000:
        raise LabError("Select at least one line and at most 2000 lines.")
    with _LOCK:
        data = _load()
        entry = _file_entry(name)
        source_lines = entry["content"].splitlines()
        lines = []
        for value in values:
            try:
                number = int(value)
            except (TypeError, ValueError):
                raise LabError("Covered line numbers must be integers.") from None
            if not 1 <= number <= len(source_lines):
                raise LabError(f"Line {number} is outside {name}.")
            lines.append(number)
        record = {
            "id": uuid.uuid4().hex[:16],
            "file": name,
            "sha256": entry["sha256"],
            "lines": sorted(set(lines)),
            "texts": {str(number): source_lines[number - 1].strip()[:300] for number in sorted(set(lines))},
            "note": note,
            "actor": actor,
            "at": iso(ist_now()),
        }
        data["coverage_reviews"].append(record)
        _write(data)
        return {"ok": True, "record": record, "coverage": coverage_view(name)}


def export_workbook() -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    with _LOCK:
        data = _load()
        cases = _catalog(data)
    case_numbers = {case_id: number for number, case_id in enumerate(cases, start=1)}
    source = source_view()
    wb = Workbook()
    log = wb.active
    log.title = "Case Log"
    log.append(["Case ID", "Revision", "Title", "Rule", "Side", "Question", "Levels", "Last run", "Code fingerprint", "Actual outcome", "Suggested events match", "Verdict", "Reasoning", "Desired behavior", "Reviewed at", "Telegram result", "Telegram message ID", "Tested code lines", "Line map source", "Line map fingerprint", "My view", "Case #", "Fix status", "Fix state", "Baseline run", "Comparison run", "Source hashes", "Reviewer note", "Review checklist", "Fix updated"])
    code_sheet = wb.create_sheet("Code Checks")
    code_sheet.append(["Case ID", "Revision", "Run ID", "Side", "Chart candle IST", "Rule", "Line number", "What the line checks", "Source statement", "Source file", "Line map source", "Code fingerprint", "Case #"])
    events = wb.create_sheet("Bar Events")
    events.append(["Run ID", "Case ID", "Revision", "Bar", "IST time", "Open", "High", "Low", "Close", "Expected CE", "Actual CE", "Expected PE", "Actual PE", "Suggestion matches", "CE explanation", "PE explanation", "Case #"])
    history = wb.create_sheet("Run History")
    history.append(["Run ID", "Case ID", "Revision", "Run at", "Code fingerprint", "Actual outcome", "Suggested events match", "Signal count", "Captured code lines", "Source status", "Source fingerprint", "Git commit", "Git dirty", "Case #"])
    decisions = wb.create_sheet("Decisions")
    decisions.append(["Decision ID", "Run ID", "Case ID", "Revision", "Reviewed at", "Verdict", "Observed behavior", "My reasoning", "Desired behavior", "Comment intent", "My view", "Legacy review", "Case #"])
    deliveries_sheet = wb.create_sheet("Telegram Tests")
    deliveries_sheet.append(["Delivery ID", "Run ID", "Case ID", "Revision", "Signal index", "Attempted at", "Delivered", "Message ID", "Error", "Alert type", "Bar index", "Mode", "Playback ID", "Simulated at", "Case #"])
    source_sheet = wb.create_sheet("Source Files")
    source_sheet.append(["Run ID", "Case ID", "Revision", "File", "SHA-256", "Bytes", "Lines", "EOL", "Snapshot available", "Git commit", "Git dirty", "Captured at", "Case #"])
    fix_sheet = wb.create_sheet("Fix History")
    fix_sheet.append(["Fix ID", "Case ID", "Revision", "Status", "Verdict", "Recorded at", "Actor", "Baseline run", "Comparison run", "Reviewer note", "Reviewed lines", "Reviewed hunks", "Verification at", "Verified source hashes", "Verification note", "Regression results", "Evidence state", "Case #"])
    expectation_sheet = wb.create_sheet("Reviewed Expectations")
    expectation_sheet.append(["Case ID", "Revision", "Candle IST", "Expected CE", "Expected PE", "Signal CE", "Signal PE", "Note", "Saved at", "Fixture hash", "Case #"])
    coverage_sheet = wb.create_sheet("Coverage Summary")
    coverage_sheet.append(["File", "SHA-256", "Executable lines", "Reviewed", "Unreviewed", "Stale", "Conditions", "Conditions unreviewed", "Complete", "Branch coverage measured", "Test coverage measured", "Note"])
    exported_check_runs: set[str] = set()
    for case in cases.values():
        runs = [item for item in data["runs"] if item["case_id"] == case["id"] and item["case_revision"] == case["revision"]]
        run = runs[-1] if runs else None
        reviews = [item for item in data["reviews"] if item["case_id"] == case["id"] and item["case_revision"] == case["revision"]]
        review = reviews[-1] if reviews else None
        deliveries = [item for item in data["deliveries"] if run and item["run_id"] == run["id"]]
        delivery = deliveries[-1] if deliveries else None
        recorded = run.get("code_checks") if run else None
        checks = recorded if recorded is not None else _case_code_checks(case, source)
        source_status = (run.get("source") or {}).get("status", "missing") if run else "none"
        if recorded is None:
            origin = "current source"
        elif source_status == "captured":
            origin = "run snapshot"
        else:
            origin = "snippet only (source snapshot unavailable)"
        fingerprint = run.get("code_checks_fingerprint", run["code_fingerprint"]) if recorded is not None else source["code_fingerprint"]
        line_summary = ", ".join(f"{item['side']} L{item['line']}" for item in checks)
        fix = _fix_view(data, case)
        fix_record = fix.get("record") or {}
        verification = fix_record.get("verification") or {}
        reviewed_lines = fix_record.get("reviewed_lines") or []
        reviewed_hunks = fix_record.get("reviewed_hunks") or []
        checklist = ", ".join(
            [f"L{item.get('line')} {item.get('file')}" for item in reviewed_lines[:40]]
            + [f"hunk {item.get('id')}" for item in reviewed_hunks[:20]]
        )
        review_notes = (review.get("notes") or review.get("reason") or review.get("observed")) if review else ""
        log.append([
            case["id"], case["revision"], case["title"], case["rule"], case["side"], case["question"],
            ", ".join(str(x) for x in case["levels"]), run["at"] if run else "",
            run["code_fingerprint"] if run else "", run["actual_summary"] if run else "",
            run["suggestion_matches"] if run else "", review["verdict"] if review else "unreviewed",
            review_notes, review.get("desired") if review else "", review["at"] if review else "",
            "delivered" if delivery and delivery["ok"] else ("failed" if delivery else ""),
            delivery["message_id"] if delivery else "", line_summary, origin, fingerprint,
            _review_view(review) if review else "", case_numbers[case["id"]],
            fix.get("status_label"), "Stale" if fix.get("stale") else "",
            fix_record.get("baseline_run_id") or "", fix_record.get("comparison_run_id") or "",
            " ; ".join(f"{key}={value}" for key, value in sorted((fix_record.get("source_hashes") or {}).items())),
            fix_record.get("note") or verification.get("reviewer_note") or "", checklist, fix_record.get("at") or "",
        ])
        for check in checks:
            code_sheet.append([case["id"], case["revision"], run["id"] if run else "", check["side"], check["candle_time"], check["rule"], check["line"], check["description"], check["source"], check["file"], origin, fingerprint, case_numbers[case["id"]]])
        if run and recorded is not None:
            exported_check_runs.add(run["id"])
    for run in data["runs"]:
        if run["id"] not in exported_check_runs:
            run_source_status = (run.get("source") or {}).get("status", "missing")
            check_origin = "run snapshot" if run_source_status == "captured" else "snippet only (source snapshot unavailable)"
            for check in run.get("code_checks", []):
                code_sheet.append([run["case_id"], run["case_revision"], run["id"], check["side"], check["candle_time"], check["rule"], check["line"], check["description"], check["source"], check["file"], check_origin, run.get("code_checks_fingerprint", run["code_fingerprint"]), case_numbers.get(run["case_id"])])
        source_info = run.get("source") or {}
        git = source_info.get("git") or {}
        history.append([
            run["id"], run["case_id"], run["case_revision"], run["at"], run["code_fingerprint"],
            run["actual_summary"], run["suggestion_matches"], len(run["signals"]),
            ", ".join(f"{item['side']} L{item['line']}" for item in run.get("code_checks", [])),
            source_info.get("status", "missing"), source_info.get("fingerprint") or "",
            git.get("commit") or "", git.get("dirty") if git.get("available") else "",
            case_numbers.get(run["case_id"]),
        ])
        if not _run_files(run):
            source_sheet.append([
                run["id"], run["case_id"], run["case_revision"], "— (snapshot missing)",
                "", "", "", "", False, git.get("commit") or "",
                git.get("dirty") if git.get("available") else "", source_info.get("captured_at") or "",
                case_numbers.get(run["case_id"]),
            ])
        for ref in _run_files(run):
            source_sheet.append([
                run["id"], run["case_id"], run["case_revision"], ref.get("file"), ref.get("sha256"),
                ref.get("bytes"), ref.get("lines"), ref.get("eol"),
                ref.get("sha256") in data["source_snapshots"], git.get("commit") or "",
                git.get("dirty") if git.get("available") else "", source_info.get("captured_at") or "",
                case_numbers.get(run["case_id"]),
            ])
        for step in run["steps"]:
            bar = step["bar"]
            events.append([run["id"], run["case_id"], run["case_revision"], step["index"] + 1, bar["time"], bar["open"], bar["high"], bar["low"], bar["close"], bar["expected_ce"], ",".join(item["kind"] for item in step["events"]["ce"]), bar["expected_pe"], ",".join(item["kind"] for item in step["events"]["pe"]), step["matches_suggestion"], step["explain"]["ce"]["text"], step["explain"]["pe"]["text"], case_numbers.get(run["case_id"])])
    for review in data["reviews"]:
        decisions.append([review["id"], review["run_id"], review["case_id"], review["case_revision"], review["at"], review["verdict"], review.get("observed") or "", review.get("notes") or "", review.get("desired") or "", review.get("comment_intent") or "", _review_view(review), "yes" if review.get("legacy") else "no", case_numbers.get(review["case_id"])])
    for delivery in data["deliveries"]:
        deliveries_sheet.append([delivery["id"], delivery["run_id"], delivery["case_id"], delivery["case_revision"], delivery.get("signal_index"), delivery["at"], delivery["ok"], delivery["message_id"], delivery["error"], delivery.get("kind", "trigger"), delivery.get("bar_index"), delivery.get("mode", "manual"), delivery.get("playback_id"), delivery.get("simulated_at"), case_numbers.get(delivery["case_id"])])
    current_hashes = _disk_hashes()
    for record in data["fix_records"]:
        verification = record.get("verification") or {}
        fix_sheet.append([
            record["id"], record.get("case_id"), record.get("case_revision"), record.get("status"),
            record.get("verdict"), record.get("at"), record.get("actor"), record.get("baseline_run_id"),
            record.get("comparison_run_id"), record.get("note"),
            ", ".join(f"{item.get('file')}:{item.get('line')}" for item in record.get("reviewed_lines") or []),
            ", ".join(str(item.get("id")) for item in record.get("reviewed_hunks") or []),
            verification.get("at"), " ; ".join(f"{key}={value}" for key, value in sorted((verification.get("source_hashes") or {}).items())),
            verification.get("reviewer_note"),
            record.get("regressions") or verification.get("regressions") or "",
            (
                "Current"
                if record.get("status") in FIX_VERIFIED
                and int(record.get("case_revision") or 0) == int((cases.get(record.get("case_id")) or {}).get("revision") or 0)
                and (verification.get("source_hashes") or {}) == current_hashes
                else ("Stale" if record.get("status") in FIX_VERIFIED else "")
            ),
            case_numbers.get(record.get("case_id")),
        ])
    for entry in data["reviewed_expectations"].values():
        for item in entry.get("expectations") or []:
            expectation_sheet.append([
                entry.get("case_id"), entry.get("case_revision"), item.get("time"), item.get("ce"),
                item.get("pe"), item.get("signal_ce"), item.get("signal_pe"), entry.get("note"),
                entry.get("saved_at"), entry.get("fixture_hash"), case_numbers.get(entry.get("case_id")),
            ])
    for name in ALLOWLIST:
        view = coverage_view(name)
        coverage_sheet.append([
            view["file"], view["sha256"], view["total_lines"], view["reviewed_lines"],
            view["unreviewed_lines"], view["stale_lines"], view["conditions_total"],
            view["conditions_unreviewed"], view["complete"],
            view["branch_coverage"]["measured"], view["test_coverage"]["measured"],
            view["branch_coverage"]["note"],
        ])
    for sheet in (log, code_sheet, events, history, decisions, deliveries_sheet, source_sheet, fix_sheet, expectation_sheet, coverage_sheet):
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="17324D")
        for column in sheet.columns:
            letter = column[0].column_letter
            width = min(58, max(14, max(len(str(cell.value or "")) for cell in column[:150]) + 2))
            sheet.column_dimensions[letter].width = width
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                if isinstance(cell.value, str) and cell.value.startswith(("=", "+", "-", "@")):
                    cell.value = "'" + cell.value
    output = io.BytesIO()
    wb.save(output)
    return output.getvalue()


def send_test(run_id: str, signal_index: int) -> dict:
    with _LOCK:
        data = _load()
        run = _find_run(data, run_id)
        if not isinstance(signal_index, int) or signal_index < 0 or signal_index >= len(run["signals"]):
            raise LabError("Select a signal from this run.")
        signal = run["signals"][signal_index]
        case = run["case_snapshot"]
        trigger = {"side": signal["side"], "variant": "lab", "time": signal["time"], "session": case["bars"][0]["time"][:10], "price": signal["entry"], "level": signal["level"], "trace": {"paper": {"entry": signal["entry"], "stop": signal["stop"], "target": signal["target"]}}}
        ticket = nifty_notifier.format_trigger(trigger, {}, footer=True)
        message = f"<b>TEST — simulated setup · {html.escape(case['id'])} r{case['revision']} · {case['bars'][0]['time'][:10]}</b>\n" + ticket
        outcome = telegram.send_message(message, kind="lab")
        delivery = {"id": uuid.uuid4().hex[:16], "run_id": run_id, "case_id": case["id"], "case_revision": case["revision"], "signal_index": signal_index, "bar_index": signal["signal_idx"], "kind": "trigger", "mode": "manual", "at": iso(ist_now()), "ok": bool(outcome.get("ok")), "message_id": outcome.get("message_id"), "error": outcome.get("error")}
        data["deliveries"].append(delivery)
        _write(data)
        return {"ok": delivery["ok"], "error": delivery["error"], "delivery": delivery}


def send_replay_alert(run_id: str, bar_index: int, side: str, kind: str, playback_id: str) -> dict:
    """Send one verified run event as a test, apart from live notifier state."""
    side = str(side or "").upper()
    kind = str(kind or "").lower()
    if kind not in {"armed", "trigger"} or side not in {"CE", "PE"}:
        raise LabError("Choose an ARMED or TRIGGER event for CE or PE.")
    if type(bar_index) is not int or not re.fullmatch(r"[a-f0-9-]{8,64}", str(playback_id or "")):
        raise LabError("Invalid replay event or playback ID.")
    with _LOCK:
        data = _load()
        run = _find_run(data, str(run_id or ""))
        if not 0 <= bar_index < len(run["steps"]):
            raise LabError("Bar is outside this run.")
        step = run["steps"][bar_index]
        event = next((item for item in step["events"][side.lower()] if item["kind"] == kind), None)
        if event is None:
            raise LabError("That alert does not occur on this run's bar.")
        existing = next((item for item in data["deliveries"] if item.get("mode") == "replay" and item.get("playback_id") == playback_id and item.get("run_id") == run_id and item.get("bar_index") == bar_index and item.get("side") == side and item.get("kind") == kind), None)
        if existing:
            return {"ok": True, "duplicate": True, "delivery": existing}
        if kind == "armed":
            # A re-armed pullback updates the trigger line within one setup;
            # the live early notifier sends only one ARMED ticket per setup.
            for previous in reversed(run["steps"][:bar_index]):
                prior_kinds = {item["kind"] for item in previous["events"][side.lower()]}
                if "breakout" in prior_kinds:
                    break
                if "armed" in prior_kinds:
                    return {"ok": True, "skipped": True, "reason": "Re-armed same setup; one ARMED alert per breakout."}
        settings = load_settings()
        if not settings.get(f"nifty_lab_{kind}_test_enabled"):
            return {"ok": True, "skipped": True, "reason": f"TEST {kind.upper()} alerts are disabled on the Telegram page."}
        case = run["case_snapshot"]
        bar_start = pd.Timestamp(step["bar"]["time"], tz=IST)
        bar_close = bar_start + timedelta(minutes=5)
        close_clock = bar_close.strftime("%H:%M")
        session = case["settings"].get("trade_session", Nifty3PConfig().trade_session)
        if not in_session(bar_start, session):
            return {"ok": True, "skipped": True, "reason": "Outside this case's Phase 2 trading session."}
        if not settings["nifty_notify_window_start"] <= close_clock <= settings["nifty_notify_window_end"]:
            return {"ok": True, "skipped": True, "reason": "Outside the Telegram alert window at simulated bar close."}
        simulated_at = bar_close.strftime("%Y-%m-%d %H:%M")
        footer = bool(settings.get("nifty_notify_include_footer"))
        signal_index = None
        if kind == "armed":
            pullback = to_float(event.get("price"))
            if pullback is None:
                raise LabError("The ARMED event has no pullback price.")
            buffer = float(case["settings"].get("trig_buf", Nifty3PConfig().trig_buf))
            setup = {"side": side, "variant": "lab", "armed_time": bar_start.strftime("%H:%M"), "breakout_level": event.get("level"), "pullback": pullback, "trigger_level": pullback + (buffer if side == "CE" else -buffer)}
            ticket = nifty_notifier.format_early_setup(setup, {"ticker": {"spot": step["bar"]["close"]}}, footer=footer)
        else:
            signal_index = next((i for i, item in enumerate(run["signals"]) if item["signal_idx"] == bar_index and item["side"] == side), None)
            if signal_index is None:
                raise LabError("The TRIGGER event has no signal ticket.")
            signal = run["signals"][signal_index]
            trigger = {"side": side, "variant": "lab", "time": close_clock, "session": step["bar"]["time"][:10], "price": signal["entry"], "level": signal["level"], "trace": {"paper": {"entry": signal["entry"], "stop": signal["stop"], "target": signal["target"]}}}
            ticket = nifty_notifier.format_trigger(trigger, {}, style=settings.get("nifty_notify_style", "c1"), footer=footer)
        label = f"<b>TEST — PHASE 2 LAB · {kind.upper()} · {html.escape(case['title'])}</b>"
        timing = f"<i>Simulated {simulated_at} IST bar close · OI bypassed; live spot filters not simulated · exact intrabar timing unknown.</i>"
        outcome = telegram.send_message(f"{label}\n{ticket}\n{timing}", kind=f"lab_{kind}")
        delivery = {"id": uuid.uuid4().hex[:16], "run_id": run_id, "case_id": case["id"], "case_revision": case["revision"], "signal_index": signal_index, "bar_index": bar_index, "side": side, "kind": kind, "mode": "replay", "playback_id": playback_id, "simulated_at": simulated_at, "at": iso(ist_now()), "ok": bool(outcome.get("ok")), "message_id": outcome.get("message_id"), "error": outcome.get("error")}
        data["deliveries"].append(delivery)
        _write(data)
        return {"ok": True, "delivery": delivery}


__all__ = [
    "LabError", "RestartRequired", "STORE_FILE", "catalog", "replay_settings",
    "save_case", "run_case", "get_run", "review_run", "export_workbook",
    "send_test", "send_replay_alert", "validate_case", "engine_status",
    "source_snapshot", "compare_runs", "build_prompt", "save_expectations",
    "set_fix_status", "coverage_view", "review_coverage", "ALLOWLIST",
]
