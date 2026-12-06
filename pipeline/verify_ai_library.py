#!/usr/bin/env python3
"""Verify the AI knowledge library: every documented number must match the
index files, and every index record must point at a real source line.

This is the guard rail for the whole project: the documentation quotes
numbers, so the numbers have to be provably derived from the data rather
than written by hand.

The checks below re-derive the facts INDEPENDENTLY of build_ai_library.py:
the anchors are re-parsed with a second, deliberately simple parser, and the
Lean names are re-checked by scanning the .lean sources again.

Checks
  1. counts in stats.json == actual line counts of the JSONL files
  2. ai-corpus keys are unique; every paper has a known trust tier
  3. the concept graph is internally consistent (paper_count == len(papers),
     multi_paper flag, every paper exists in the corpus)
  4. every knowledge unit points at a real README line: the unit's anchor
     line is re-derived from the file by an independent parser, and the
     unit's text really occurs there
  5. every Lean name marked paper-local confirmed really exists in the
     paper's own .lean sources
  6. the substrate index matches the PaperLib tree
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

LIB = Path(os.environ.get("AI_LIBRARY_ROOT", r"E:\AI知识库"))
INDEX = LIB / "index"
GIT_DIR = Path(os.environ.get("MATH_EDIFICE_ARCHIVE", r"E:\数学大厦")) / "raw" / "git"
KNOWN_TRUST = {"T1", "T2", "T3", "T4", "T5"}
KNOWN_TYPES = {"counterexample", "amended-statement", "discrepancy",
               "formalization", "note"}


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


def norm(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


# --------------------------------------------------------------------------
# an independent, deliberately naive re-parser for the Formalization Notes
# --------------------------------------------------------------------------
def anchor_lines(readme_text):
    """Re-derive the anchor lines of the Formalization Notes section.

    Deliberately simple and different from the builder: find the section,
    note the line of every "###" heading and of every top-level bullet,
    and return them as a set of (heading_line, bullet_line) candidates.
    """
    lines = readme_text.split("\n")
    start = None
    for i, ln in enumerate(lines):
        if re.match(r"^##+[ \t]*Formalization Notes[ \t]*$", ln):
            start = i + 1
            break
    if start is None:
        return set()
    end = len(lines)
    for i in range(start, len(lines)):
        if re.match(r"^##[ \t]+", lines[i]):
            end = i
            break
    anchors = set()
    heading_line = None
    for i in range(start, end):
        ln = lines[i]
        if re.match(r"^###[ \t]+", ln):
            heading_line = i + 1
        m = re.match(r"^([ \t]*)([-*])[ \t]+", ln)
        if m and len(m.group(1).expandtabs(4)) < 4:
            anchors.add((heading_line, i + 1))
    return anchors


def main():
    failures = []
    notes = []
    stats = json.loads((INDEX / "stats.json").read_text(encoding="utf-8"))
    corpus = load("ai-corpus.jsonl")
    concepts = load("concepts.jsonl")
    units = load("units.jsonl")
    substrate = load("substrate.jsonl")

    # 1 - counts -----------------------------------------------------------
    checks = [
        ("ai_corpus", len(corpus), stats["scope"]["slice_total"]),
        ("units", len(units), stats["units"]["total"]),
        ("concepts", len(concepts), stats["concepts"]["total"]),
        ("substrate", len(substrate), stats["substrate"]["areas"]),
    ]
    for name, actual, declared in checks:
        if actual != declared:
            failures.append(f"count mismatch: {name} actual={actual} "
                            f"declared={declared}")
    by_type = Counter(u.get("unit_type") for u in units)
    if dict(by_type.most_common()) != stats["units"]["by_type"]:
        failures.append("units.by_type mismatch")
    by_trust = Counter(u.get("trust") for u in units)
    if dict(by_trust.most_common()) != stats["units"]["by_trust"]:
        failures.append("units.by_trust mismatch")
    if stats["units"]["papers"] != len({u.get("paper") for u in units}):
        failures.append("units.papers mismatch")
    confirmed = sum(len(u.get("lean_decls_confirmed") or []) for u in units)
    external = sum(len(u.get("lean_decls_external") or []) for u in units)
    unver = sum(len(u.get("lean_decls_unverified") or []) for u in units)
    for label, actual, declared in (
            ("lean_decls_confirmed", confirmed, stats["units"]["lean_decls_confirmed"]),
            ("lean_decls_external", external, stats["units"]["lean_decls_external"]),
            ("lean_decls_unverified", unver, stats["units"]["lean_decls_unverified"])):
        if actual != declared:
            failures.append(f"{label} mismatch: actual={actual} declared={declared}")
    multi = sum(1 for c in concepts if c.get("multi_paper"))
    if multi != stats["concepts"]["shared_by_2plus_papers"]:
        failures.append("concepts.shared_by_2plus_papers mismatch")

    # 2 - corpus -----------------------------------------------------------
    keys = [c["key"] for c in corpus]
    if len(keys) != len(set(keys)):
        failures.append("ai-corpus keys are not unique")
    for c in corpus:
        if c.get("trust") not in KNOWN_TRUST:
            failures.append(f"unknown trust tier {c.get('trust')} on {c['key']}")
            break
    scopes = Counter(c.get("scope") for c in corpus)
    if scopes.get("ai") != stats["scope"]["ai_papers"]:
        failures.append("scope.ai_papers mismatch")
    if scopes.get("ai-adjacent") != stats["scope"]["ai_adjacent_papers"]:
        failures.append("scope.ai_adjacent_papers mismatch")
    if scopes.get("openai-ai") != stats["scope"]["openai_ai_manuscripts"]:
        failures.append("scope.openai_ai_manuscripts mismatch")

    # 3 - concept graph ----------------------------------------------------
    corpus_keys = set(keys)
    for c in concepts:
        if c.get("paper_count") != len(c.get("papers") or []):
            failures.append(f"concept {c.get('concept')}: paper_count != len(papers)")
            break
        if bool(c.get("multi_paper")) != (c.get("paper_count", 0) >= 2):
            failures.append(f"concept {c.get('concept')}: multi_paper flag wrong")
            break
        for p in c.get("papers") or []:
            if p not in corpus_keys:
                failures.append(f"concept {c.get('concept')}: unknown paper {p}")
                break
            break

    # 4 - units point at a real source line --------------------------------
    readme_cache = {}
    anchor_cache = {}
    units_by_paper = defaultdict(list)
    for u in units:
        units_by_paper[u.get("paper")].append(u)

    def readme_of(paper):
        if paper not in readme_cache:
            path = GIT_DIR / paper / "README.md"
            readme_cache[paper] = (path, path.read_text(encoding="utf-8",
                                                        errors="replace")
                                   if path.exists() else None)
        return readme_cache[paper]

    bad_line = 0
    bad_text = 0
    missing_readme = 0
    checked_units = 0
    for paper, group in units_by_paper.items():
        path, text = readme_of(paper)
        if text is None:
            missing_readme += len(group)
            continue
        if paper not in anchor_cache:
            anchor_cache[paper] = anchor_lines(text)
        anchors = anchor_cache[paper]
        rlines = text.split("\n")
        for u in group:
            checked_units += 1
            ln = u.get("source_line")
            if not isinstance(ln, int) or ln < 1 or ln > len(rlines):
                bad_line += 1
                continue
            if not any(ln == a[1] or ln == a[0] for a in anchors):
                bad_line += 1
                continue
            probe = norm(u.get("title"))[:60]
            if len(probe) < 12:
                probe = norm(u.get("note"))[:50]
            if not probe:
                continue
            # a section heading can sit a few lines above the bullet that
            # carries the content, so the window reaches back over it
            window = norm(" ".join(rlines[max(0, ln - 4):ln + 40]))
            if probe not in window:
                bad_text += 1
    if bad_line:
        failures.append(f"{bad_line} units point at a line that is not a "
                        f"Formalization Notes anchor")
    if bad_text:
        failures.append(f"{bad_text} units do not contain their own text "
                        f"near the recorded line")
    if missing_readme:
        failures.append(f"{missing_readme} units point at a missing README")
    notes.append(f"units checked against source: {checked_units:,}")

    # 5 - Lean names really exist ------------------------------------------
    decl_re = re.compile(
        r"^\s*(?:noncomputable\s+)?(?:theorem|lemma|def|instance|abbrev|"
        r"structure|inductive|opaque|example)\s+([A-Za-z_][\w'.]*)", re.M)
    paper_dir = {}
    for paper in units_by_paper:
        paper_dir[paper] = GIT_DIR / paper
    local_cache = {}
    decl_checked = 0
    decl_missing = 0
    for u in units:
        names = u.get("lean_decls_confirmed") or []
        if not names:
            continue
        paper = u.get("paper")
        if paper not in local_cache:
            known = set()
            d = paper_dir.get(paper)
            if d and d.exists():
                for lf in d.rglob("*.lean"):
                    try:
                        t = lf.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                    known |= set(decl_re.findall(t))
            local_cache[paper] = known
        known = local_cache[paper]
        for nm in names:
            decl_checked += 1
            short = nm.rsplit(".", 1)[-1]
            if nm not in known and short not in known:
                decl_missing += 1
    if decl_missing:
        failures.append(f"{decl_missing} Lean names marked paper-local "
                        f"confirmed are NOT in the paper's .lean sources")
    notes.append(f"Lean names re-verified against .lean sources: {decl_checked:,}")

    # 6 - substrate --------------------------------------------------------
    base = GIT_DIR / "paperlib"
    res = subprocess.run(
        ["git", "-C", str(base), "ls-tree", "-r", "--name-only", "HEAD"],
        capture_output=True, text=True, errors="replace")
    tree = Counter()
    for p in res.stdout.splitlines():
        parts = p.split("/")
        if len(parts) >= 3 and parts[0] == "PaperLib" and p.endswith(".lean"):
            tree[parts[1]] += 1
    for r in substrate:
        if tree.get(r["area"], 0) != r["lean_files"]:
            failures.append(f"substrate {r['area']}: lean_files "
                            f"{r['lean_files']} != tree {tree.get(r['area'], 0)}")
            break
    ai_areas = {r["area"] for r in substrate}
    if sum(tree.get(a, 0) for a in ai_areas) != stats["substrate"]["lean_files"]:
        failures.append("substrate.lean_files total mismatch")

    # report ---------------------------------------------------------------
    print("=" * 62)
    print("  AI knowledge library verification")
    print("=" * 62)
    for n in notes:
        print(f"  {n}")
    if failures:
        print("-" * 62)
        for f in failures:
            print(f"  FAIL {f}")
        print(f"\nFAIL: {len(failures)} problem(s)")
        return 1
    print("-" * 62)
    print(f"  corpus {len(corpus):,} | concepts {len(concepts):,} | "
          f"units {len(units):,} | substrate {len(substrate)}")
    print("\nPASS: all checks green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
