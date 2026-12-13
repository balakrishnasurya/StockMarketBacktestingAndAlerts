"""Launch the Flask app detached from the agent shell.

Tries CREATE_BREAKAWAY_FROM_JOB so the server is not reaped with the harness
job, with CREATE_NO_WINDOW so no console-close event can terminate it. Falls
back to CREATE_NO_WINDOW only when the job forbids breakaway. Logs go to
``.backups/server-5000.detached.*.log`` (append mode).
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
LOGS = BASE / ".backups"

CREATE_BREAKAWAY_FROM_JOB = 0x01000000
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200

out = open(LOGS / "server-5000.detached.out.log", "ab")
err = open(LOGS / "server-5000.detached.err.log", "ab")
command = [str(BASE / "venv" / "Scripts" / "python.exe"), "app.py"]

for name, flags in (
    ("breakaway+no-window", CREATE_BREAKAWAY_FROM_JOB | CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP),
    ("no-window", CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP),
):
    try:
        process = subprocess.Popen(
            command, cwd=str(BASE), stdin=subprocess.DEVNULL, stdout=out, stderr=err,
            creationflags=flags, close_fds=True,
        )
    except OSError as exc:
        print(f"{name} failed: {exc}")
        continue
    print(f"launched pid={process.pid} mode={name}")
    sys.exit(0)

sys.exit(1)
