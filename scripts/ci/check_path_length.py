#!/usr/bin/env python3
"""path-length -- no tracked path longer than MAX_PATH_CHARS characters.

Gates this adds or changes: one CI guard, which fails on any tracked path longer than 200 chars.
Operator grant, 2026-11-28 ~18:43Z (relayed by Manager Session 2026-11-28e): "Yeah, let's do that as well. And
figure out how to get this pushed through."

WHY: two pipeline export files reached 260 chars under the laptop clone's prefix and Windows refused the checkout
("Filename too long"); Windows checkouts are part of the compute-node plan (COMPUTE-TOPOLOGY-REVIEW). The export
writer now caps its slug (scripts/ops/work.py `_export_slug`); this guard stops any other writer or hand-made file
from re-creating the problem. 200 leaves room for a ~60-char clone prefix under the 260-char limit.
MEASURED over `git ls-files` on main at the time of writing (population: every tracked path): longest path 200.

`--self-test` plants one over-length and one in-limit path and requires exactly one verdict of each.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAX_PATH_CHARS = 200


def too_long(paths: list[str], limit: int = MAX_PATH_CHARS) -> list[str]:
    return [p for p in paths if len(p) > limit]


def tracked_paths() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    return [p.decode("utf-8", "surrogateescape") for p in out.split(b"\0") if p]


def self_test() -> int:
    bad = "a/" + "x" * (MAX_PATH_CHARS + 1)
    ok = "a/" + "x" * (MAX_PATH_CHARS - 2)
    got = too_long([bad, ok])
    if got != [bad]:
        print(f"FAIL self-test: expected exactly the over-length path, got {got!r}")
        return 1
    print("self-test ok: one over-length path caught, one in-limit path passed")
    return 0


def main(argv: list[str]) -> int:
    if "--self-test" in argv:
        return self_test()
    paths = tracked_paths()
    bad = too_long(paths)
    for p in bad:
        print(f"FAIL {len(p)} chars (limit {MAX_PATH_CHARS}): {p}")
    print(f"path-length: {len(paths)} tracked paths checked, {len(bad)} over {MAX_PATH_CHARS} chars")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
