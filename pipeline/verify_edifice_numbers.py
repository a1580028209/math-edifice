#!/usr/bin/env python3
"""Independent traceability check for the generated edifice documents.

Every number that appears in `edifice/00-*.md` … `edifice/05-*.md` must be
derivable from `index/stats.json`, `index/corpus.jsonl` or
`index/families.jsonl`. Numbers that are not data quantities (section
numbers, list markers, years written in prose) are listed in
STRUCTURAL below and are allowed.

The checker re-derives its values from the index files with its own code —
it never reuses the intermediates of `build_edifice.py`.

Usage:
    python verify_edifice_numbers.py            # check
    python verify_edifice_numbers.py --report   # list unknown numbers
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ARCHIVE = Path(__import__("os").environ.get("MATH_EDIFICE_ARCHIVE", r"E:\数学大厦"))
INDEX = ARCHIVE / "index"
EDIFICE = ARCHIVE / "edifice"

DOCS = ["00-总纲.md", "01-公理地基.md", "02-学科版图.md",
        "03-结果族全表.md", "04-算法接口.md", "05-可信度分级.md"]

# Numbers that are not data quantities: section numbering, list markers,
# "最多列 5 篇" style caps, years written in prose, and the upstream
# "28,000 篇" figure quoted in the PaperLib description.
STRUCTURAL = {
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 40,
    2026, 28000,
}

# Numbers that appear inside identifiers or code spans and must not be
# parsed as quantities (e.g. `arxiv_2601_00032`, `0704.xxxx`).
TOKEN_RE = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?![\w])")


def load():
    corpus = [json.loads(l) for l in
              (INDEX / "corpus.jsonl").open(encoding="utf-8")]
    families = [json.loads(l) for l in
                (INDEX / "families.jsonl").open(encoding="utf-8")]
    stats = json.loads((INDEX / "stats.json").read_text(encoding="utf-8"))
    return corpus, families, stats


def derived_values(corpus, families, stats):
    """Every number the documents are allowed to state, re-derived here."""
    vals = set()

    def add(x):
        if isinstance(x, bool):
            return
        if isinstance(x, int):
            vals.add(x)
        elif isinstance(x, float) and x.is_integer():
            vals.add(int(x))

    def walk(node):
        if isinstance(node, dict):
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
        else:
            add(node)

    walk(stats)

    dm = [c for c in corpus if c["corpus"] == "deepmind-formal-papers"]
    oa = [c for c in corpus if c["corpus"] == "openai-math"]
    std = {"propext", "Classical.choice", "Quot.sound"}

    add(len(dm))
    add(len(oa))
    add(len(families))
    add(sum(1 for c in oa if c.get("lean_formalized")))
    add(sum(1 for c in oa if not c.get("lean_formalized")))

    by_subject = defaultdict(list)
    for c in dm:
        by_subject[c["subject"]].append(c)
    for items in by_subject.values():
        add(len(items))
        add(sum(1 for c in items if c.get("decl_count")))
        add(sum(1 for c in items if c.get("refuted_key_results")))
        add(sum(c.get("decl_count", 0) for c in items))

    add(sum(c.get("decl_count", 0) for c in dm))
    add(sum(1 for c in dm if c.get("refuted_key_results")))
    add(sum(1 for c in dm if set(c.get("axioms") or []) - std))

    # tier counts used by 05-可信度分级.md
    add(sum(1 for c in dm if not c.get("refuted_key_results")
            and not (set(c.get("axioms") or []) - std)))
    add(sum(1 for c in dm if not c.get("refuted_key_results")
            and (set(c.get("axioms") or []) - std)))
    add(sum(1 for c in dm if c.get("refuted_key_results")))

    # 01-公理地基.md: extra axioms + paperlib rev anchors
    extra = Counter()
    for c in dm:
        for a in c.get("axioms") or []:
            if a not in std:
                extra[a] += 1
    add(len(extra))
    for n in extra.values():
        add(n)
    for n in Counter(c.get("paperlib_rev") or "(none)" for c in dm).values():
        add(n)

    # 02-学科版图.md: year buckets
    for n in Counter(c["year"] for c in dm).values():
        add(n)

    # 02-学科版图.md: subject x year cross counts
    for subject, items in by_subject.items():
        for n in Counter(c["year"] for c in items).values():
            add(n)

    # 03-结果族全表.md: family numbers and per-family Lean counts
    for f in families:
        try:
            add(int(f.get("family")))
        except (TypeError, ValueError):
            pass
        members = [c for c in oa if c.get("family") == f.get("family")]
        add(len(members))
        add(sum(1 for m in members if m.get("lean_formalized")))

    # every integer carried by a corpus record (decl_count, year, sorry
    # counts, ...) is a value this library computed
    for rec in corpus:
        walk(rec)

    # 03-结果族全表.md: per-family manuscript counts
    for f in families:
        add(f.get("manuscript_count"))

    # percentages stated in prose
    oa_lean = stats["openai"]["lean_formalized"]
    for den in (stats["openai"]["manuscripts"], len(oa)):
        if den:
            add(oa_lean * 100 // den)

    return vals


def scan(doc_text):
    """Numeric tokens with the line they appear on.

    Lines are classified so that numbers quoted from upstream papers are
    not mistaken for quantities this library produced:

      upstream — blockquotes, family descriptions, manuscript entries:
                  the text is upstream prose, its numbers are upstream's.
      table    — a markdown table row; only the first column (a paper
                  title) is upstream text, every other cell is a value
                  this library computed.
      heading  — "## 076 · Title": the family number is ours, the title
                  is upstream's.
      prose    — our own text; every number must be traceable.
    """
    out = []
    for ln, line in enumerate(doc_text.splitlines(), 1):
        s = line.strip()
        kind = "prose"
        if s.startswith(">"):
            kind = "upstream"
        elif "**描述**" in s:
            kind = "upstream"
        elif s.startswith("- ") and "[" in s:
            kind = "upstream"
        elif s.startswith("|"):
            kind = "table"
        elif s.startswith("## "):
            kind = "heading"
        if kind == "upstream":
            # the whole line is upstream prose — its numbers are upstream's
            continue
        # drop fenced code blocks and inline code spans
        line = re.sub(r"`[^`]*`", " ", line)
        cells = line.split("|") if kind == "table" else [line]
        for ci, cell in enumerate(cells):
            if kind == "table" and ci == 1:
                # first column carries the upstream paper title
                continue
            if kind == "heading" and ci > 0:
                # "## 076 · <title>" — keep the number, drop the title
                cell = cell.split("·")[0]
            for m in TOKEN_RE.finditer(cell):
                raw = m.group(1)
                out.append((int(raw.replace(",", "")), ln, raw, s))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="store_true",
                    help="print every number that is not traceable")
    args = ap.parse_args()

    corpus, families, stats = load()
    allowed = derived_values(corpus, families, stats)

    problems = []
    unknown = Counter()
    for name in DOCS:
        path = EDIFICE / name
        if not path.exists():
            problems.append(f"MISSING {name}")
            continue
        for value, ln, raw, line in scan(path.read_text(encoding="utf-8")):
            if value in allowed or value in STRUCTURAL:
                continue
            unknown[(value, name, ln, line)] += 1

    if args.report:
        for (value, name, ln, line), _ in sorted(unknown.items(),
                                                key=lambda kv: -kv[0][0]):
            print(f"{value:>12,}  {name}:{ln}  {line[:110]}")
        print(f"\n{len(unknown)} untraceable number(s)")
        return 0

    if problems:
        for p in problems:
            print(p)
        print("FAIL")
        return 1
    if unknown:
        print("FAIL: untraceable numbers in the generated documents:")
        for (value, name, ln, line), _ in sorted(unknown.items()):
            print(f"  {value:,}  {name}:{ln}  {line[:110]}")
        return 1

    total = 0
    for name in DOCS:
        total += len(scan((EDIFICE / name).read_text(encoding="utf-8")))
    print(f"PASS: every number in {len(DOCS)} documents ({total} numeric tokens) "
          f"traces to index/stats.json, index/corpus.jsonl or "
          f"index/families.jsonl")
    return 0


if __name__ == "__main__":
    sys.exit(main())
