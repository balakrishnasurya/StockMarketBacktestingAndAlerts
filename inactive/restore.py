#!/usr/bin/env python
"""Restore deactivated features from ``inactive/`` into the active project.

This helper copies whole files only. Code that was cut out of a file that is
still active (``app.py``, ``static/dashboard.js``, ``static/style.css``,
``services/store.py``, ...) is stored as a fragment and must be pasted at the
matching ``[inactive:...]`` anchor by hand — this script prints the exact
checklist, it never rewrites those files.

Usage (from the repository root):

    python inactive/restore.py --list
    python inactive/restore.py --feature alerts --with-deps            # dry run
    python inactive/restore.py --feature alerts --with-deps --apply    # copy files
    python inactive/restore.py --all --apply

Read ``inactive/RESTORE.md`` first.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INACTIVE = ROOT / "inactive"
MANIFEST_PATH = INACTIVE / "manifest.json"


def load_manifest() -> dict:
    if not MANIFEST_PATH.is_file():
        sys.exit(f"missing {MANIFEST_PATH}")
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def feature_entry(manifest: dict, name: str) -> dict:
    if name == "_shared":
        shared = manifest["shared"]
        return {
            "title": "Shared deactivated code",
            "dependencies": [],
            "files": shared["files"],
            "fragments": shared["fragments"],
            "verify": shared["verify"],
        }
    try:
        return manifest["features"][name]
    except KeyError:
        sys.exit(f"unknown feature '{name}' - try --list")


def resolve(manifest: dict, names: list[str], with_deps: bool) -> list[str]:
    ordered: list[str] = []

    def add(name: str) -> None:
        if name in ordered:
            return
        entry = feature_entry(manifest, name)
        if with_deps:
            for dep in entry.get("dependencies") or []:
                add(dep)
        ordered.append(name)

    for name in names:
        add(name)
    return ordered


def plan_files(entry: dict) -> list[tuple[Path, Path]]:
    pairs = []
    for item in entry.get("files", []) + entry.get("state", []):
        source = INACTIVE / item["from"]
        target = ROOT / item["to"]
        pairs.append((source, target))
    return pairs


def copy_pairs(pairs, apply: bool, force: bool) -> int:
    copied = 0
    for source, target in pairs:
        if not source.is_file():
            print(f"  MISSING  {source.relative_to(ROOT)}")
            continue
        exists = target.exists()
        if exists and not force:
            print(f"  exists   {target.relative_to(ROOT)} (left untouched; use --force to overwrite)")
            continue
        print(f"  {'copy' if apply else 'would copy'}  {source.relative_to(ROOT)} -> {target.relative_to(ROOT)}")
        if apply:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        copied += 1
    return copied


def print_fragments(entry: dict) -> None:
    fragments = entry.get("fragments") or []
    if not fragments:
        return
    print("\n  Manual code fragments (paste at the anchor):")
    for item in fragments:
        print(f"    - {item['target']}  at  {item['anchor']}")
        print(f"        from inactive/{item['from']}")
        if item.get("note"):
            print(f"        {item['note']}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--list", action="store_true", help="list the deactivated features")
    parser.add_argument("--feature", action="append", default=[], help="feature to restore (repeatable)")
    parser.add_argument("--all", action="store_true", help="restore every deactivated feature")
    parser.add_argument("--with-deps", action="store_true", help="also restore the feature's dependencies")
    parser.add_argument("--apply", action="store_true", help="actually copy files (default: dry run)")
    parser.add_argument("--force", action="store_true", help="overwrite files that already exist")
    args = parser.parse_args()

    manifest = load_manifest()

    if args.list or (not args.feature and not args.all):
        print(f"Active pages: {', '.join(manifest['active_pages'])}")
        print("\nDeactivated features:")
        for name, feature in manifest["features"].items():
            deps = ", ".join(feature.get("dependencies") or []) or "-"
            print(f"  {name:<16} {feature['title']:<38} page #{feature['page']:<12} deps: {deps}")
        print(f"  {'_shared':<16} {manifest['shared']['description'].split('.')[0]}")
        print("\nRead inactive/RESTORE.md for the full procedure.")
        return

    names = ["_shared", *manifest["features"]] if args.all else args.feature
    ordered = resolve(manifest, names, args.with_deps)

    print(f"{'APPLY' if args.apply else 'DRY RUN'} — restoring: {', '.join(ordered)}\n")
    for name in ordered:
        entry = feature_entry(manifest, name)
        print(f"[{name}] {entry.get('title', '')}")
        pairs = plan_files(entry)
        copy_pairs(pairs, apply=args.apply, force=args.force)
        print_fragments(entry)
        verify = entry.get("verify") or []
        if verify:
            print("  Verify afterwards:")
            for command in verify:
                print(f"    - {command}")
        print()

    if not args.apply:
        print("Dry run only. Re-run with --apply to copy the files.")
    print("Then paste the fragments listed above and run the verification commands.")


if __name__ == "__main__":
    main()
