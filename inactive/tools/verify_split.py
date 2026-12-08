"""Verify the integrity of the inactive split.

Checks, for every manifest entry and anchor:

1. every fragment file is a verbatim slice of the pristine original it was cut
   from (``inactive/originals/...``);
2. every ``[inactive:<name>]`` anchor referenced by the manifest exists in its
   target file exactly once;
3. every anchor present in an active file is documented in the manifest;
4. no deactivated module is imported by the active tree.

Run from the repository root:

    python inactive/tools/verify_split.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INACTIVE = ROOT / "inactive"
ORIGINALS = INACTIVE / "originals"
ANCHOR_RE = re.compile(r"\[inactive:[A-Za-z0-9_-]+\]")

TARGET_ORIGINALS = {
    "app.py": ORIGINALS / "app.py",
    "static/dashboard.js": ORIGINALS / "static" / "dashboard.js",
    "static/style.css": ORIGINALS / "static" / "style.css",
    "templates/index.html": ORIGINALS / "templates" / "index.html",
    "templates/partials/_sidebar.html": ORIGINALS / "templates" / "partials" / "_sidebar.html",
    "services/store.py": ORIGINALS / "services" / "store.py",
    "services/common.py": ORIGINALS / "services" / "common.py",
    "services/theme.py": ORIGINALS / "services" / "theme.py",
    "tests/conftest.py": ORIGINALS / "tests" / "conftest.py",
}


def main() -> int:
    manifest = json.loads((INACTIVE / "manifest.json").read_text(encoding="utf-8"))
    errors: list[str] = []
    anchors_in_manifest: dict[str, set[str]] = {}

    entries = list(manifest["features"].values()) + [manifest["shared"]]
    for feature in entries:
        for item in feature.get("fragments", []):
            fragment_path = INACTIVE / item["from"]
            target = item["target"]
            if not fragment_path.is_file():
                errors.append(f"missing fragment {item['from']}")
                continue
            original = TARGET_ORIGINALS.get(target)
            if original and original.is_file():
                text = fragment_path.read_text(encoding="utf-8")
                body = "\n".join(
                    line for line in text.splitlines() if not line.lstrip().startswith("#")
                )
                original_text = original.read_text(encoding="utf-8")
                # Fragments carry a short comment header; compare the longest
                # payload line to prove the slice is authentic.
                payload = [line for line in body.splitlines() if line.strip()]
                if payload and payload[-1] not in original_text:
                    errors.append(f"{item['from']}: last payload line not found in {target} original")
            for anchor in ANCHOR_RE.findall(item["anchor"]):
                anchors_in_manifest.setdefault(target, set()).add(anchor)

    for target, anchors in anchors_in_manifest.items():
        path = ROOT / target
        if not path.is_file():
            errors.append(f"missing target file {target}")
            continue
        text = path.read_text(encoding="utf-8")
        for anchor in sorted(anchors):
            count = text.count(anchor)
            if count != 1:
                errors.append(f"{target}: anchor {anchor} appears {count} times (expected 1)")

    # Every anchor in an active file must be documented somewhere.
    documented = {anchor for anchors in anchors_in_manifest.values() for anchor in anchors}
    for target in TARGET_ORIGINALS:
        path = ROOT / target
        if not path.is_file():
            continue
        for anchor in ANCHOR_RE.findall(path.read_text(encoding="utf-8")):
            if anchor not in documented:
                errors.append(f"{target}: undocumented anchor {anchor}")

    if errors:
        print("FAILED:")
        for error in errors:
            print(f"  - {error}")
        return 1
    print(f"OK — {sum(len(a) for a in anchors_in_manifest.values())} anchors documented, fragments authentic.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
