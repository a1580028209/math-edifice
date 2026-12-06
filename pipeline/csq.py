#!/usr/bin/env python3
"""csq - query the local CS / programming computation library.

Everything runs offline against the JSONL indices under $CS_LIBRARY_ROOT/index.

    csq stats                          # corpus / catalogue overview
    csq bound "sample complexity"      # search the bound catalogue
    csq bound --subject "Computational Complexity" --trust T5
    csq algo "matrix multiplication"   # search algorithm specifications
    csq algo --paper fp-2024/arxiv/... # all specs of one paper
    csq paper 2401.00292               # one paper, with everything attached
    csq verify <bound-id>              # re-check a bound against its source
    csq subject                        # subject histogram

Design:
  * Every bound carries the source file and line it was read from, so
    ``csq verify`` re-opens the original file and prints the exact line.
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

LIB = Path(os.environ.get("CS_LIBRARY_ROOT", r"E:\计算库"))
GIT_DIR = Path(os.environ.get("MATH_EDIFICE_ARCHIVE", r"E:\数学大厦")) / "raw" / "git"


def _candidate_index_dirs():
    """Where the index files may live.

    Two layouts are supported:
      * local library   $CS_LIBRARY_ROOT/index/*.jsonl
      * published repo  <repo>/index/cs/*.jsonl.gz
    The published repo is a sibling of this script, so it is found relative
    to the script location as well.
    """
    cands = [LIB / "index", LIB / "index" / "cs",
             Path(__file__).resolve().parent.parent / "index" / "cs",
             Path(__file__).resolve().parent.parent / "index"]
    seen = []
    for c in cands:
        if c not in seen:
            seen.append(c)
    return seen


def _resolve_index_dir():
    """Pick the first candidate that actually holds the index."""
    probe = ("bounds.jsonl", "bounds.jsonl.gz")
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
              f"build_cs_library.py --stage stats first", file=sys.stderr)
        return {}
    try:
        return json.loads(fh.read())
    finally:
        fh.close()


def _hl(text: str, terms) -> str:
    """Highlight search terms."""
    if not terms:
        return text
    pat = "|".join(re.escape(t) for t in terms if t)
    if not pat:
        return text
    return re.sub(f"({pat})", r"\033[1;33m\1\033[0m", text)


def _match(row: dict, terms, fields) -> bool:
    if not terms:
        return True
    blob = " ".join(str(row.get(f) or "") for f in fields)
    return all(t.lower() in blob.lower() for t in terms)


def cmd_stats(args):
    s = _stats()
    if not s:
        return 1
    sc = s["scope"]
    b = s["bounds"]
    a = s["algorithms"]
    print("=" * 62)
    print("  CS / programming computation library")
    print("=" * 62)
    print(f"  corpus slice      {sc['slice_total']:>8,} papers")
    print(f"    cs.*            {sc['cs_papers']:>8,}")
    print(f"    TCS math        {sc['tcs_math_papers']:>8,}")
    print(f"    OpenAI algo     {sc['openai_algo_manuscripts']:>8,}"
          f"  (of {sc['openai_manuscripts_total']:,} manuscripts)")
    print(f"  bound catalogue   {b['total']:>8,} claims"
          f"  from {b['papers_with_bounds']:,} papers")
    for k, v in b["by_kind"].items():
        print(f"    {k:<16}{v:>8,}")
    print(f"  algorithm specs   {a['specs']:>8,}  from {a['papers']:,} papers")
    print(f"  Lean files local  {s['lean']['files_on_disk']:>8,}")
    print("-" * 62)
    print("  trust tiers: " + ", ".join(f"{k}={v:,}" for k, v in
                                       sorted(b["by_trust"].items())))
    print(f"  generated {s['generated_at']}")
    return 0


def cmd_bound(args):
    rows = _load("bounds.jsonl")
    fields = ["quantity", "value", "raw", "title", "subject", "notes"]
    terms = args.terms
    hits = []
    for r in rows:
        if args.subject and args.subject.lower() not in \
                (r.get("subject") or "").lower():
            continue
        if args.trust and r.get("trust") != args.trust:
            continue
        if args.kind and r.get("kind") != args.kind:
            continue
        if args.paper and args.paper.lower() not in (r.get("paper") or "").lower():
            continue
        if not _match(r, terms, fields):
            continue
        hits.append(r)
    print(f"{len(hits):,} matching bounds (of {len(rows):,})")
    for r in hits[:args.limit]:
        print("-" * 62)
        if r.get("kind") == "asymptotic":
            print(f"  {r.get('relation')}({r.get('value')})")
        elif r.get("kind") in ("steps", "runtime"):
            print(f"  {r.get('kind')}: {r.get('value')}")
        else:
            print(f"  {r.get('quantity') or ''} {r.get('relation') or ''} "
                  f"{r.get('value') or ''}".strip())
        print(f"  {r.get('title')}")
        print(f"  {r.get('paper')}  |  {r.get('source_file')}"
              f":{r.get('source_line')}  |  {r.get('trust')}"
              f"  |  {r.get('subject')}")
    return 0


def cmd_algo(args):
    rows = _load("algorithms.jsonl")
    fields = ["item", "module", "notes", "title", "subject"]
    terms = args.terms
    hits = [r for r in rows
            if (not args.paper or args.paper.lower() in (r.get("paper") or "").lower())
            and (not args.subject or args.subject.lower() in
                 (r.get("subject") or "").lower())
            and _match(r, terms, fields)]
    print(f"{len(hits):,} matching algorithm specs (of {len(rows):,})")
    for r in hits[:args.limit]:
        print("-" * 62)
        print(f"  {r.get('item')}")
        print(f"  module: {r.get('module')}")
        decls = r.get("declarations") or []
        if decls:
            shown = ", ".join(decls[:6])
            more = f"  (+{len(decls)-6} more)" if len(decls) > 6 else ""
            print(f"  decls:  {shown}{more}")
        if r.get("notes"):
            print(f"  notes:  {r['notes'][:200]}")
        print(f"  {r.get('title')}")
        print(f"  {r.get('paper')}  |  {r.get('source_file')}:"
              f"{r.get('source_line')}")
    return 0


def cmd_paper(args):
    key = args.key
    corpus = {r["key"]: r for r in _load("cs-corpus.jsonl")}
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
    print(f"  {rec.get('scope')}  |  {rec.get('subject')}  |  "
          f"{rec.get('year')}  |  {rec.get('arxiv_id')}")
    print(f"  upstream: {rec.get('upstream')}")
    if rec.get("axioms"):
        print(f"  axioms: {', '.join(rec['axioms'])}")
    print(f"  modules: {len(rec.get('modules') or [])}   "
          f"declarations: {rec.get('decl_count')}")
    bounds = [r for r in _load("bounds.jsonl") if r.get("paper") == key]
    algs = [r for r in _load("algorithms.jsonl") if r.get("paper") == key]
    print("-" * 62)
    print(f"  bounds: {len(bounds)}   algorithm specs: {len(algs)}")
    for r in bounds[:12]:
        print(f"    [{r.get('trust')}] {r.get('quantity')} {r.get('relation')} "
              f"{r.get('value')}")
        print(f"        {r.get('source_file')}:{r.get('source_line')}")
    for r in algs[:8]:
        print(f"    [spec] {r.get('item')}")
        print(f"        {r.get('module')}  "
              f"({r.get('decl_count')} decls)")
    return 0


def cmd_verify(args):
    """Re-check a bound against the file it claims to come from."""
    rows = _load("bounds.jsonl")
    if args.id:
        rows = [r for r in rows if r.get("id") == args.id]
        if not rows:
            print("no such id", file=sys.stderr)
            return 1
        r = rows[0]
    else:
        r = None
        for cand in rows:
            if cand.get("raw") == args.raw:
                r = cand
                break
        if r is None:
            print("no matching bound", file=sys.stderr)
            return 1
    src = r.get("source_file")
    print(f"bound : {r.get('raw')}")
    print(f"paper : {r.get('paper')}  {r.get('title')}")
    print(f"trust : {r.get('trust')}  lean_verified={r.get('lean_verified')}")
    if not src:
        print("no source file recorded")
        return 1
    if src.startswith("openai-math/"):
        print(f"source: {src} (OpenAI CONTENTS.md, family "
              f"{r.get('paper','').split('/')[-1]})")
        return 0
    path = GIT_DIR / src
    print(f"source: {path}")
    if not path.exists():
        print("  !! source file missing on disk")
        return 1
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    ln = r.get("source_line") or 0
    lo = max(0, ln - 3)
    hi = min(len(lines), ln + 2)
    print("-" * 62)
    for i in range(lo, hi):
        mark = ">>" if (i + 1) == ln else "  "
        print(f" {mark} {i+1:>5} | {lines[i][:300]}")
    return 0


def cmd_subject(args):
    s = _stats()
    if not s:
        return 1
    items = sorted(s["subjects"].items(), key=lambda x: -x[1])
    for name, n in items:
        print(f"{n:>7,}  {name}")
    print("-" * 40)
    print(f"{sum(n for _, n in items):>7,}  TOTAL")
    return 0


def main():
    ap = argparse.ArgumentParser(prog="csq")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("stats", help="corpus / catalogue overview")
    p.set_defaults(fn=cmd_stats)

    p = sub.add_parser("bound", help="search the bound catalogue")
    p.add_argument("terms", nargs="*")
    p.add_argument("--subject")
    p.add_argument("--trust", choices=["T1", "T2", "T3", "T4", "T5"])
    p.add_argument("--kind", choices=["inequality", "asymptotic", "steps",
                                     "runtime"])
    p.add_argument("--paper")
    p.add_argument("--limit", type=int, default=25)
    p.set_defaults(fn=cmd_bound)

    p = sub.add_parser("algo", help="search algorithm specifications")
    p.add_argument("terms", nargs="*")
    p.add_argument("--paper")
    p.add_argument("--subject")
    p.add_argument("--limit", type=int, default=25)
    p.set_defaults(fn=cmd_algo)

    p = sub.add_parser("paper", help="one paper and everything attached")
    p.add_argument("key")
    p.set_defaults(fn=cmd_paper)

    p = sub.add_parser("verify", help="re-check a bound against its source")
    p.add_argument("raw", nargs="?")
    p.add_argument("--id")
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("subject", help="subject histogram")
    p.set_defaults(fn=cmd_subject)

    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
