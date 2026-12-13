"""Generate pe_other_level_cooldown_review_fix_rev2.diff from the Phase-0 snapshots.

Case #14 revision 2 (2026-12-11): revision 1's starter fixture is restored to
25,653.30 (the reviewed revision-1 close), and the Lab case is re-created as
revision 2 with the rebuilt 09:55 close 25,640.00 and the accepted two-call
timeline.  This artifact pairs the pre-plan snapshots with the current source,
tests and traceability; the Lab state change is evidence, not a code diff.
The superseded revision-1 review-fix diff is archived under .backups/.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

TS = "20261211-1541"
SNAPSHOT = Path(".backups") / f"case14-before-{TS}"
OUTPUT = Path("pe_other_level_cooldown_review_fix_rev2.diff")
OLD = Path("pe_other_level_cooldown_review_fix.diff")
ARCHIVE = Path(".backups") / "pe_other_level_cooldown_review_fix.superseded-20261210.diff"

FILES = [
    "services/phase2_lab.py",
    "static/phase2_lab.js",
    "tests/test_phase2_lab.py",
    "tests/test_nifty_three_phase.py",
    "tests/test_phase2_lab_review.py",
    "docs/LAB_CASE_TRACEABILITY.md",
]

if OLD.exists():
    shutil.move(str(OLD), str(ARCHIVE))
    print(f"archived: {OLD} -> {ARCHIVE}")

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
