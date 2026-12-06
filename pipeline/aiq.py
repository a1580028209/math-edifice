#!/usr/bin/env python3
"""aiq - query the local AI / machine-learning knowledge library.

Everything runs offline against the JSONL indices under $AI_LIBRARY_ROOT/index.

    aiq stats                            # corpus / knowledge overview
    aiq task learning-theory             # papers by AI task taxonomy
    aiq concept Convergence              # concept graph -> papers
    aiq cex "sample complexity"          # Lean counterexamples / formal errata
    aiq unit "interpolator"              # search knowledge units
    aiq decl varianceRiskContrib_le      # where is a Lean name cited?
    aiq paper fp-2026/arxiv/2603.00491   # one paper and everything attached
    aiq substrate Probability            # PaperLib AI mathematical substrate
    aiq trust T3                         # papers whose key results were refuted
    aiq verify <unit-id>                 # re-check a unit against its source line

Design:
  * Every knowledge unit carries the source file and line it was read from,
    so ``aiq verify`` re-opens the original README and prints the exact line.
  * A Lean name cited by a unit is only useful if it exists, so units carry
    a verified / external / unverified split (see ``aiq decl``).
  * Search is a plain substring / regex scan over the JSONL, no index server.
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

LIB = Path(os.environ.get("AI_LIBRARY_ROOT", r"E:\AI知识库"))
GIT_DIR = Path(os.environ.get("MATH_EDIFICE_ARCHIVE", r"E:\数学大厦")) / "raw" / "git"


def _candidate_index_dirs():
    """Where the index files may live.

    Two layouts are supported:
      * local library   $AI_LIBRARY_ROOT/index/*.jsonl
      * published repo  <repo>/index/ai/*.jsonl.gz
    The published repo is a sibling of this script, so it is also found
    relative to the script location.
    """
    cands = [LIB / "index", LIB / "index" / "ai",
             Path(__file__).resolve().parent.parent / "index" / "ai",
             Path(__file__).resolve().parent.parent / "index"]
    seen = []
    for c in cands:
        if c not in seen:
            seen.append(c)
    return seen


def _resolve_index_dir():
    probe = ("units.jsonl", "units.jsonl.gz", "ai-corpus.jsonl", "ai-corpus.jsonl.gz")
    for c in _candidate_index_dirs():
        if any((c / p).exists() for p in probe):
            return c
    return _candidate_index_dirs()[0]


INDEX = _resolve_index_dir()


def _open_index(name: str):
    """Open an index file, transparently handling the gzip variant."""
    for suffix in ("", ".gz"):
        p = INDEX / (name + suffix)
        if p.exists():
            if suffix == ".gz":
                return io.TextIOWrapper(gzip.open(p, "rb"), encoding="utf-8")
            return p.open(encoding="utf-8")
    return None


def _load(name: str):
    fh = _open_index(name)
    if fh is None:
        return []
    out = []
    try:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    finally:
        fh.close()
    return out


def _stats():
    fh = _open_index("stats.json")
    if fh is None:
        print(f"no stats.json under {INDEX} - run "
              f"build_ai_library.py --stage stats first", file=sys.stderr)
        return {}
    try:
        return json.loads(fh.read())
    finally:
        fh.close()


def _match(row: dict, terms, fields) -> bool:
    if not terms:
        return True
    blob = " ".join(str(row.get(f) or "") for f in fields)
    return all(t.lower() in blob.lower() for t in terms)


def _short(text, n=120):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:n] + ("..." if len(text) > n else "")


def cmd_stats(args):
    s = _stats()
    if not s:
        return 1
    sc = s["scope"]
    c = s["concepts"]
    u = s["units"]
    sub = s["substrate"]
    print("=" * 62)
    print("  AI / machine-learning knowledge library")
    print("=" * 62)
    print(f"  corpus slice      {sc['slice_total']:>8,} papers")
    print(f"    cs.LG etc.      {sc['ai_papers']:>8,}")
    print(f"    adjacent        {sc['ai_adjacent_papers']:>8,}")
    print(f"    OpenAI AI       {sc['openai_ai_manuscripts']:>8,}")
    print(f"  concepts          {c['total']:>8,}")
    print(f"    shared >=2      {c['shared_by_2plus_papers']:>8,}")
    print(f"  knowledge units   {u['total']:>8,}  from {u['papers']:,} papers")
    for k, v in u["by_type"].items():
        print(f"    {k:<16}{v:>8,}")
    print("-" * 62)
    print(f"  Lean names cited  {u['lean_decls_confirmed'] + u['lean_decls_external'] + u['lean_decls_unverified']:>8,}")
    print(f"    paper-local     {u['lean_decls_confirmed']:>8,}")
    print(f"    PaperLib        {u['lean_decls_external']:>8,}")
    print(f"    unverifiable    {u['lean_decls_unverified']:>8,}")
    print(f"  PaperLib substrate{sub['lean_files']:>8,} Lean files, "
          f"{sub['theorem_lemma_count']:,} theorem/lemma")
    print("-" * 62)
    print("  trust tiers: " + ", ".join(f"{k}={v:,}" for k, v in
                                       sorted(u["by_trust"].items())))
    print(f"  generated {s['generated_at']}")
    return 0


def cmd_task(args):
    rows = _load("ai-corpus.jsonl")
    hits = [r for r in rows if args.name in (r.get("tasks") or [])]
    if args.terms:
        hits = [r for r in hits if _match(r, args.terms, ["title", "concepts"])]
    print(f"{len(hits):,} papers in task '{args.name}' (of {len(rows):,} AI papers)")
    for r in hits[:args.limit]:
        print("-" * 62)
        print(f"  {r.get('title')}")
        print(f"  {r.get('key')}  |  {r.get('year')}  |  {r.get('trust')}  |  "
              f"{', '.join(r.get('arxiv_class') or [])}")
        if r.get("concepts"):
            print(f"  concepts: {', '.join(r['concepts'][:8])}")
    return 0


def cmd_concept(args):
    rows = _load("concepts.jsonl")
    exact = [r for r in rows if r["concept"].lower() == args.name.lower()]
    hits = exact or [r for r in rows if args.name.lower() in r["concept"].lower()]
    hits.sort(key=lambda r: -r["paper_count"])
    print(f"{len(hits):,} matching concepts")
    for r in hits[:args.limit]:
        print("-" * 62)
        print(f"  {r['concept']}  -  {r['paper_count']} papers, "
              f"{r['module_count']} modules")
        for p in r["papers"][:8]:
            print(f"    {p}")
        if len(r["papers"]) > 8:
            print(f"    ... +{len(r['papers'])-8} more")
    return 0


def cmd_unit(args):
    rows = _load("units.jsonl")
    fields = ["title", "note", "location", "source_text", "paper",
              "counterexample_decls", "formalization_decls", "amended_decls"]
    hits = [r for r in rows
            if (not args.type or r.get("unit_type") == args.type)
            and (not args.paper or args.paper.lower() in (r.get("paper") or "").lower())
            and (not args.trust or r.get("trust") == args.trust)
            and _match(r, args.terms, fields)]
    print(f"{len(hits):,} matching units (of {len(rows):,})")
    for r in hits[:args.limit]:
        print("-" * 62)
        print(f"  [{r.get('unit_type')}] {_short(r.get('title'), 110)}")
        print(f"  {r.get('paper')}  |  {r.get('source_file')}:{r.get('source_line')}"
              f"  |  {r.get('trust')}")
        if r.get("location"):
            print(f"  where: {_short(r.get('location'), 150)}")
        cex = r.get("counterexample_decls") or []
        if cex:
            print(f"  counterexample: {', '.join(cex[:3])}"
                  f"{'  (+%d more)' % (len(cex)-3) if len(cex) > 3 else ''}")
        if r.get("note"):
            print(f"  {_short(r.get('note'), 260)}")
    return 0


def cmd_cex(args):
    rows = _load("units.jsonl")
    fields = ["title", "note", "location", "paper",
              "counterexample_decls", "amended_decls"]
    hits = [r for r in rows
            if (r.get("counterexample_decls")
                or r.get("unit_type") in ("counterexample", "amended-statement"))
            and (not args.paper or args.paper.lower() in (r.get("paper") or "").lower())
            and _match(r, args.terms, fields)]
    print(f"{len(hits):,} counterexample / amendment units (of {len(rows):,})")
    for r in hits[:args.limit]:
        print("-" * 62)
        print(f"  [{r.get('unit_type')}] {_short(r.get('title'), 110)}")
        print(f"  {r.get('paper')}  |  {r.get('source_file')}:{r.get('source_line')}")
        if r.get("location"):
            print(f"  where: {_short(r.get('location'), 150)}")
        cex = r.get("counterexample_decls") or []
        if cex:
            print(f"  lean: {', '.join(cex[:3])}"
                  f"{'  (+%d more)' % (len(cex)-3) if len(cex) > 3 else ''}")
        conf = r.get("lean_decls_confirmed") or []
        if conf:
            print(f"  verified in paper's own .lean: {len(conf)} name(s)")
    return 0


def cmd_decl(args):
    rows = _load("units.jsonl")
    needle = args.name.lower()
    hits = []
    for r in rows:
        for field in ("lean_decls", "lean_decls_confirmed",
                      "lean_decls_external", "lean_decls_unverified"):
            for nm in r.get(field) or []:
                if nm.lower() == needle or nm.rsplit(".", 1)[-1].lower() == needle:
                    hits.append((r, field))
                    break
            else:
                continue
            break
    print(f"{len(hits):,} units cite '{args.name}'")
    for r, field in hits[:args.limit]:
        where = {
            "lean_decls": "candidate",
            "lean_decls_confirmed": "paper-local",
            "lean_decls_external": "PaperLib",
            "lean_decls_unverified": "unverifiable",
        }.get(field, field)
        print("-" * 62)
        print(f"  [{where}] {_short(r.get('title'), 100)}")
        print(f"  {r.get('paper')}  |  {r.get('source_file')}:{r.get('source_line')}")
    return 0


def cmd_paper(args):
    key = args.key
    corpus = {r["key"]: r for r in _load("ai-corpus.jsonl")}
    rec = corpus.get(key)
    if rec is None:
        cands = [k for k in corpus if key.lower() in k.lower()]
        if len(cands) == 1:
            key = cands[0]
            rec = corpus[key]
        elif cands:
            print(f"{len(cands)} candidates:")
            for c in cands[:20]:
                print(f"  {c}  {corpus[c].get('title')}")
            return 1
    if rec is None:
        print(f"paper not found: {key}", file=sys.stderr)
        return 1
    print("=" * 62)
    print(f"  {rec.get('title')}")
    print(f"  {rec.get('scope')}  |  {rec.get('year')}  |  {rec.get('arxiv_id')}")
    print(f"  upstream: {rec.get('upstream')}")
    print(f"  trust: {rec.get('trust')}  axioms: "
          f"{', '.join(rec.get('axioms') or []) or '(none extra)'}")
    print(f"  modules: {len(rec.get('modules') or [])}   "
          f"declarations: {rec.get('decl_count')}")
    print(f"  tasks: {', '.join(rec.get('tasks') or []) or '(none)'}")
    print(f"  concepts: {', '.join(rec.get('concepts') or []) or '(none)'}")
    units = [r for r in _load("units.jsonl") if r.get("paper") == key]
    print("-" * 62)
    print(f"  knowledge units: {len(units)}")
    for r in units[:15]:
        print(f"    [{r.get('unit_type')}] {_short(r.get('title'), 90)}")
        cex = r.get("counterexample_decls") or []
        if cex:
            print(f"        counterexample: {', '.join(cex[:2])}")
    return 0


def cmd_substrate(args):
    rows = _load("substrate.jsonl")
    if args.area:
        rows = [r for r in rows if args.area.lower() in r["area"].lower()]
    print(f"{len(rows)} PaperLib areas")
    for r in rows:
        print("-" * 62)
        print(f"  {r['area']}  -  {r['lean_files']:,} Lean files, "
              f"{r['theorem_lemma_count']:,} theorem/lemma")
        if r.get("role"):
            print(f"  role: {r['role']}")
        if r.get("examples"):
            print(f"  e.g. {', '.join(r['examples'][:5])}")
    return 0


def cmd_trust(args):
    rows = [r for r in _load("ai-corpus.jsonl") if r.get("trust") == args.tier]
    print(f"{len(rows):,} papers with trust {args.tier}")
    for r in rows[:args.limit]:
        print("-" * 62)
        print(f"  {r.get('title')}")
        print(f"  {r.get('key')}  |  {r.get('year')}  |  "
              f"{', '.join(r.get('arxiv_class') or [])}")
    return 0


def cmd_verify(args):
    """Re-check a knowledge unit against the README it claims to come from."""
    rows = _load("units.jsonl")
    hit = [r for r in rows if r.get("id") == args.unit_id]
    if not hit:
        hit = [r for r in rows if args.unit_id.lower() in (r.get("title") or "").lower()]
    if not hit:
        print("no such unit", file=sys.stderr)
        return 1
    r = hit[0]
    print(f"unit   : {r.get('id')}  [{r.get('unit_type')}]")
    print(f"title  : {_short(r.get('title'), 200)}")
    print(f"paper  : {r.get('paper')}  trust={r.get('trust')}")
    print(f"where  : {_short(r.get('location'), 200)}")
    src = r.get("source_file")
    if not src:
        print("no source file recorded")
        return 1
    path = GIT_DIR / src
    print(f"source : {path}")
    if not path.exists():
        print("  !! source file missing on disk")
        return 1
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    ln = r.get("source_line") or 0
    lo = max(0, ln - 3)
    hi = min(len(lines), ln + 3)
    print("-" * 62)
    for i in range(lo, hi):
        mark = ">>" if (i + 1) == ln else "  "
        print(f" {mark} {i+1:>5} | {lines[i][:280]}")
    return 0


def main():
    ap = argparse.ArgumentParser(prog="aiq")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("stats", help="corpus / knowledge overview")
    p.set_defaults(fn=cmd_stats)

    p = sub.add_parser("task", help="papers by AI task taxonomy")
    p.add_argument("name")
    p.add_argument("terms", nargs="*")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(fn=cmd_task)

    p = sub.add_parser("concept", help="cross-paper concept graph")
    p.add_argument("name")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(fn=cmd_concept)

    p = sub.add_parser("unit", help="search knowledge units")
    p.add_argument("terms", nargs="*")
    p.add_argument("--type", choices=["counterexample", "amended-statement",
                                     "discrepancy", "formalization", "note"])
    p.add_argument("--paper")
    p.add_argument("--trust", choices=["T1", "T2", "T3", "T4", "T5"])
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(fn=cmd_unit)

    p = sub.add_parser("cex", help="counterexamples and amended statements")
    p.add_argument("terms", nargs="*")
    p.add_argument("--paper")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(fn=cmd_cex)

    p = sub.add_parser("decl", help="where is a Lean name cited?")
    p.add_argument("name")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(fn=cmd_decl)

    p = sub.add_parser("paper", help="one paper and everything attached")
    p.add_argument("key")
    p.set_defaults(fn=cmd_paper)

    p = sub.add_parser("substrate", help="PaperLib AI mathematical substrate")
    p.add_argument("area", nargs="?")
    p.set_defaults(fn=cmd_substrate)

    p = sub.add_parser("trust", help="papers by trust tier")
    p.add_argument("tier", choices=["T1", "T2", "T3", "T4", "T5"])
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(fn=cmd_trust)

    p = sub.add_parser("verify", help="re-check a unit against its source line")
    p.add_argument("unit_id")
    p.set_defaults(fn=cmd_verify)

    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
