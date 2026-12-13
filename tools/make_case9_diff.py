"""Generate ce_invalidated_review_fix.diff from the pre-edit snapshots."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

TS = "20261211-1516"
SNAPSHOT = Path(".backups") / f"case9-before-{TS}"
OUTPUT = Path("ce_invalidated_review_fix.diff")

FILES = [
    "nifty_three_phase.py",
    "services/phase2_lab.py",
    "static/phase2_lab.js",
    "tests/test_nifty_three_phase.py",
    "tests/test_phase2_lab.py",
    "README.md",
    "docs/NIFTY_3PHASE_TESTING_PLAN.md",
    "docs/LAB_CASE_TRACEABILITY.md",
]

sections: list[str] = []
for name in FILES:
    old = (SNAPSHOT / name).as_posix()
    new = Path(name)
    if not Path(old).exists():
        raise SystemExit(f"missing snapshot for {name}")
    proc = subprocess.run(
        ["git", "diff", "--no-index", "--no-color", "--text", "--", old, name],
        capture_output=True, check=False,
    )
    text = proc.stdout.decode("utf-8", "replace")
    if not text.strip():
        print(f"unchanged: {name}")
        continue
    # Normalise the snapshot prefix so the artifact pairs a/<file> with b/<file>.
    text = text.replace(f"a/{old}", f"a/{name}")
    text = text.replace(old, name)
    sections.append(text.rstrip("\n"))
    print(f"changed: {name} ({text.count(chr(10) + '@@')} hunk(s))")

artifact = "\n\n".join(sections) + "\n"
OUTPUT.write_text(artifact, encoding="utf-8", newline="\n")
print(f"\nwrote {OUTPUT} ({len(artifact.splitlines())} lines)")
