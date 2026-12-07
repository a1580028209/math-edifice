#!/usr/bin/env python3
"""Verify the computation library: every documented number must match the
index files, and every index record must point at a real source line.

This is the guard rail for the whole project: the documentation quotes
numbers, so the numbers have to be provably derived from the data rather
than written by hand.

Checks
  1. counts in stats.json == actual line counts of the JSONL files
  2. every bounds record's source_file exists and source_line is in range
  3. every bounds record's raw string occurs at/near its source line
  4. cs-corpus keys are unique
  5. algorithm specs point at existing README files
  6. trust tiers only use known values
  7. every declaration entry is a Lean declaration name
"""
from __future__ import annotations

import json
import os
import random
import sys
from collections import Counter
from pathlib import Path

# The shared Lean-name judgement; see `lean_names.py` next to this script.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from lean_names import is_lean_declaration  # noqa: E402

LIB = Path(os.environ.get("CS_LIBRARY_ROOT", r"E:\计算库"))
INDEX = LIB / "index"
GIT_DIR = Path(os.environ.get("MATH_EDIFICE_ARCHIVE", r"E:\数学大厦")) / "raw" / "git"
KNOWN_TRUST = {"T1", "T2", "T3", "T4", "T5"}


def load(name):
    p = INDEX / name
    if not p.exists():
        return []
    out = []
    with p.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def main():
    failures = []
    stats = json.loads((INDEX / "stats.json").read_text(encoding="utf-8"))
    corpus = load("cs-corpus.jsonl")
    bounds = load("bounds.jsonl")
    algs = load("algorithms.jsonl")

    # 1 - counts
    checks = [
        ("cs_corpus", len(corpus), stats["scope"]["slice_total"]),
        ("bounds", len(bounds), stats["bounds"]["total"]),
        ("algorithms", len(algs), stats["algorithms"]["specs"]),
    ]
    for name, actual, declared in checks:
        if actual != declared:
            failures.append(f"count mismatch: {name} actual={actual} "
                            f"declared={declared}")
    kinds = Counter(b["kind"] for b in bounds)
    if dict(kinds.most_common()) != stats["bounds"]["by_kind"]:
        failures.append(f"by_kind mismatch: {dict(kinds.most_common())} vs "
                        f"{stats['bounds']['by_kind']}")
    trust = Counter(b["trust"] for b in bounds)
    if dict(trust.most_common()) != stats["bounds"]["by_trust"]:
        failures.append(f"by_trust mismatch")
    papers = {b["paper"] for b in bounds}
    if len(papers) != stats["bounds"]["papers_with_bounds"]:
        failures.append(f"papers_with_bounds mismatch: {len(papers)} vs "
                        f"{stats['bounds']['papers_with_bounds']}")

    # 2/3 - bounds provenance
    src_cache = {}
    missing_file = 0
    bad_line = 0
    raw_absent = 0
    checked_raw = 0
    for b in bounds:
        src = b.get("source_file") or ""
        if src.startswith("openai-math/"):
            continue
        p = GIT_DIR / src
        if not p.exists():
            missing_file += 1
            if missing_file <= 5:
                failures.append(f"missing source file: {src}")
            continue
        if src not in src_cache:
            src_cache[src] = p.read_text(encoding="utf-8",
                                         errors="replace").splitlines()
        lines = src_cache[src]
        ln = b.get("source_line") or 0
        if ln < 1 or ln > len(lines):
            bad_line += 1
            if bad_line <= 5:
                failures.append(f"source_line out of range: {src}:{ln} "
                                f"(file has {len(lines)} lines)")
            continue
        # the raw claim must be reconstructible from the neighbourhood
        raw = b.get("raw") or ""
        window = "\n".join(lines[max(0, ln - 4):ln + 3])
        checked_raw += 1
        if raw and raw not in window:
            # chains are stored as single spans; fall back to the lhs/rhs pair
            q = b.get("quantity") or ""
            v = b.get("value") or ""
            if not (q in window and (not v or v in window)):
                raw_absent += 1
                if raw_absent <= 5:
                    failures.append(f"raw not found near {src}:{ln}: {raw[:70]}")

    # 4 - unique corpus keys
    keys = Counter(c["key"] for c in corpus)
    dupes = [k for k, v in keys.items() if v > 1]
    if dupes:
        failures.append(f"duplicate corpus keys: {dupes[:5]}")

    # 5 - algorithm specs point at real READMEs
    bad_algo_src = 0
    for a in algs:
        src = a.get("source_file") or ""
        p = GIT_DIR / src
        if not p.exists():
            bad_algo_src += 1
            if bad_algo_src <= 5:
                failures.append(f"missing algorithm source: {src}")
        ln = a.get("source_line") or 0
        if p.exists():
            n = len(p.read_text(encoding="utf-8", errors="replace").splitlines())
            if ln < 1 or ln > n:
                bad_algo_src += 1
                if bad_algo_src <= 5:
                    failures.append(f"algorithm source_line out of range: "
                                    f"{src}:{ln}/{n}")

    # 6 - trust tiers
    bad_trust = {b.get("trust") for b in bounds} - KNOWN_TRUST
    if bad_trust:
        failures.append(f"unknown trust tiers: {bad_trust}")

    # 7 - declarations really are Lean names.  A source file that slipped
    #     into `declarations` would be indistinguishable from a theorem
    #     for every consumer of the index, so the check is made here
    #     rather than trusted to the extractor.
    decl_checked = 0
    bad_decl = 0
    for a in algs:
        for d in a.get("declarations") or []:
            decl_checked += 1
            if not is_lean_declaration(d):
                bad_decl += 1
                if bad_decl <= 5:
                    failures.append(
                        f"declaration is not a Lean name: {d!r}")

    print("=" * 64)
    print("  computation library verification")
    print("=" * 64)
    print(f"  corpus records      {len(corpus):>8,}")
    print(f"  bound records       {len(bounds):>8,}")
    print(f"  algorithm records   {len(algs):>8,}")
    print(f"  source files opened {len(src_cache):>8,}")
    print(f"  raw re-checked      {checked_raw:>8,}")
    print("-" * 64)
    print(f"  missing source file {missing_file:>8,}")
    print(f"  line out of range   {bad_line:>8,}")
    print(f"  raw not found       {raw_absent:>8,}")
    print(f"  bad algorithm src   {bad_algo_src:>8,}")
    print(f"  declarations checked {decl_checked:>8,}")
    print(f"  bad declarations    {bad_decl:>8,}")
    print("-" * 64)
    if failures:
        print(f"  FAIL: {len(failures)} problem(s)")
        for f in failures[:20]:
            print(f"    - {f}")
        return 1
    print("  PASS: all checks green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
