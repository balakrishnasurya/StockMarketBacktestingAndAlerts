"""Tiny in-process background job registry.

The old single-process UI could block while it worked. Flask requests
should return immediately, so scans, journal syncs and backtests run in a
thread and the page polls ``/api/jobs/<id>``.
"""
from __future__ import annotations

import threading
import traceback
import uuid
from datetime import datetime
from typing import Any, Callable

from services.common import iso, json_safe

_LOCK = threading.Lock()
_JOBS: dict[str, dict] = {}
_MAX_JOBS = 40


def start_job(kind: str, title: str, runner: Callable[[Callable[[float, str], None]], Any]) -> dict:
    """Start ``runner(progress)`` on a daemon thread and return the job state.

    ``progress(percent, message)`` is thread-safe and updates the job payload
    the browser polls.
    """
    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id,
        "kind": kind,
        "title": title,
        "status": "running",
        "progress": 0.0,
        "message": title,
        "logs": [],
        "result": None,
        "error": None,
        "started_at": iso(datetime.now()),
        "finished_at": None,
    }
    with _LOCK:
        _JOBS[job_id] = job
        _prune_locked()

    def progress(percent: float, message: str) -> None:
        with _LOCK:
            live = _JOBS.get(job_id)
            if not live:
                return
            try:
                live["progress"] = max(0.0, min(100.0, float(percent)))
            except (TypeError, ValueError):
                pass
            if message:
                live["message"] = str(message)
                live["logs"].append(
                    {"at": datetime.now().strftime("%H:%M:%S"), "text": str(message)}
                )
                if len(live["logs"]) > 250:
                    live["logs"] = live["logs"][-250:]

    def run() -> None:
        try:
            result = runner(progress)
            with _LOCK:
                job = _JOBS.get(job_id)
                if job is not None:
                    job["status"] = "done"
                    job["progress"] = 100.0
                    job["result"] = json_safe(result)
                    job["finished_at"] = iso(datetime.now())
        except Exception as exc:  # noqa: BLE001 — surface the message in the UI
            with _LOCK:
                job = _JOBS.get(job_id)
                if job is not None:
                    job["status"] = "error"
                    job["error"] = f"{type(exc).__name__}: {exc}"
                    job["message"] = job["error"]
                    job["finished_at"] = iso(datetime.now())
            if not isinstance(exc, (ValueError, RuntimeError)):
                traceback.print_exc()

    threading.Thread(target=run, name=f"dsh-job-{kind}-{job_id}", daemon=True).start()
    return get_job(job_id) or job


def _prune_locked() -> None:
    """Keep memory bounded: drop the oldest finished jobs."""
    if len(_JOBS) <= _MAX_JOBS:
        return
    finished = [j for j in _JOBS.values() if j.get("status") != "running"]
    finished.sort(key=lambda j: j.get("started_at") or "")
    for stale in finished[: max(0, len(_JOBS) - _MAX_JOBS)]:
        _JOBS.pop(stale["id"], None)


def get_job(job_id: str) -> dict | None:
    with _LOCK:
        job = _JOBS.get(job_id)
        return json_safe(dict(job)) if job else None


def snapshot() -> list[dict]:
    with _LOCK:
        jobs = sorted(_JOBS.values(), key=lambda j: j.get("started_at") or "", reverse=True)
        return json_safe(jobs)


__all__ = ["start_job", "get_job", "snapshot"]
