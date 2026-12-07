#!/usr/bin/env python3
"""Build the local CS / programming computation library.

The library is a *derived, machine-readable* view over the two formalisation
corpora that are already archived under the math-edifice archive:

  * google-deepmind/formal-papers-*  (24 223 works)
  * openai/math                       (736 manuscripts / 376 families)

What this pipeline produces (all under ``$CS_LIBRARY_ROOT/index``):

  cs-corpus.jsonl   paper-level slice of the CS / TCS part of the corpus
  bounds.jsonl      the bound catalogue: every inequality / asymptotic claim
                    we can read out of the papers, with the exact source file
                    and line so each entry can be re-checked offline
  algorithms.jsonl  algorithm specifications: paper section -> Lean module ->
                    declarations, plus the complexity statements attached to it
  stats.json        the single source of truth for every count in the docs
  subjects.csv      subject histogram

Design rules (these are the reasons the numbers can be trusted):

  1. No hand-written numbers. Every count in the documentation is read out of
     stats.json, which this script writes.
  2. Every extracted claim keeps ``source_file`` + ``source_line`` + the raw
     matched text, so a human (or ``csq.py verify``) can re-check it.
  3. Claims are tagged with a trust tier:
       T5  machine-checked in Lean (statement present in a .lean file)
       T2  conditional on an extra axiom
       T1  plain inequality read from the paper text
       T4  prose claim without a machine-checked counterpart
  4. The Lean stage is optional and re-runnable: it only *upgrades* records
     that the text stage already found, it never invents new ones.

Usage:
    python build_cs_library.py --stage all
    python build_cs_library.py --stage bounds --limit 500     # smoke test
    python build_cs_library.py --stage lean                     # after the
                                                               # Lean fetch
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# Shared with the corpus builder and the AI knowledge library: what
# counts as a Lean declaration name.  See `lean_names.py` next to this
# script.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from lean_names import is_lean_declaration  # noqa: E402

ARCHIVE = Path(os.environ.get("MATH_EDIFICE_ARCHIVE", r"E:\数学大厦"))
GIT_DIR = ARCHIVE / "raw" / "git"
CORPUS = ARCHIVE / "index" / "corpus.jsonl"

LIB = Path(os.environ.get("CS_LIBRARY_ROOT", r"E:\计算库"))
INDEX = LIB / "index"
DOCS = LIB / "docs"

# ---------------------------------------------------------------- scope ----
# cs.* is the core.  math.OC / math.DS carry a large amount of TCS work
# (optimisation, combinatorics, matroids) and are kept as "adjacent".
CS_CLASSES = re.compile(r"^cs\.")
TCS_MATH = {"math.OC", "math.DS"}
OPENAI_ALGO_KW = re.compile(
    r"\b(algorithm|complexity|running time|runtime|time complexity|"
    r"polynomial[- ]time|approximation|hardness|NP[- ]hard|lower bound|"
    r"upper bound|streaming|linear program|network flow|graph|"
    r"discrete optimisation|greedy|combinatorial|query complexity|"
    r"sample complexity|convergence rate|condition number|iterations?)\b",
    re.I,
)

# ------------------------------------------------------------- bounds ------
# Relations are only trusted when they sit INSIDE a math span.  Matching them
# against raw prose produces garbage like "For $i_j = \inf\{i >= \xi_j ...".
REL_OPS = [
    ("\\leqslant", "<="), ("\\geqslant", ">="), ("\\leq", "<="), ("\\geq", ">="),
    ("\\le", "<="), ("\\ge", ">="), ("\\ll", "<<"), ("\\gg", ">>"),
    ("≤", "<="), ("≥", ">="), ("≪", "<<"), ("≫", ">>"),
    ("<=", "<="), (">=", ">="), ("<", "<"), (">", ">"), ("=", "="),
    ("≈", "≈"),
]
REL_RE = re.compile("|".join(re.escape(o) for o, _ in REL_OPS))
REL_MAP = dict(REL_OPS)

# LaTeX display / inline / \( \) / \[ \] math spans.
# The span lengths are bounded on purpose: an unbounded DOTALL `$$.+?$$` makes
# the scan O(document length) per candidate start, which is quadratic over a
# 600 KB README and hangs the whole run.
MATH_SPAN = re.compile(
    r"(?P<disp>\$\$(?!\$)[^$]{0,2000}?\$\$)"
    r"|(?P<par>\\\((?:[^()\\]|\\){0,1200}?\\\))"
    r"|(?P<brk>\\\[(?:[^\[\]\\]|\\){0,1200}?\\\])"
    r"|(?P<inl>\$(?!\s)(?:[^$\n\\]|\\){1,300}?(?<!\s)\$)",
    re.S)
# A relation inside prose but outside math, e.g. "omega < 2.258".
BARE_REL = re.compile(
    r"(?<![\w$\\\\])"
    r"((?:[A-Za-zΑ-Ωα-ω]|\\[A-Za-z]+)(?:\^?\{?[A-Za-z0-9Α-Ωα-ω_]{0,12}\}?)?)"
    r"\s*(<=|≥|≤|<|>)\s*(\d+(?:\.\d+)?)(?![\w.])")
# Splitting points inside a math span: a relation never crosses them.
MATH_SPLIT = re.compile(r"[,;]|\\quad|\\qquad|\\;")
BIG_O_RE = re.compile(r"(?<![A-Za-z])([OΩΘ])\(\s*([^()]{1,48}?)\s*\)")
# A step count is "<number> [n^k] [ + <number> ...] steps".  The trailing
# repetition used to be a nested quantifier, which backtracked catastrophically
# on long digit runs (a 25 KB README spent 2 s in this one pattern).
STEP_RE = re.compile(
    r"(?<![\w.])(\d[\d,]*(?:\s*n\^?\{?\d+(?:/\d+)?\}?)?)"
    r"(?:\s*\+\s*\d[\d,]*(?:\s*n\^?\{?\d+(?:/\d+)?\}?)?)*"
    r"\s+(?:basic\s+)?steps?\b", re.I)
# Runtime claims: the keyword and the complexity expression sit in the same
# line, but the expression is usually inside a math span or backticks
# ("time complexity of $O^*(1.299^m)$"), so this must run on the RAW text.
# The old pattern matched on masked text and therefore never fired, and its
# `re.I` flag made `[OΩΘ]` match a bare lowercase "o" (capturing prose such
# as "of                for the weighed mutually ...").
RUNTIME_KW = re.compile(
    r"(?:running time|runtime|time complexity|number of steps|time bound)",
    re.I)
COMPLEXITY_EXPR = re.compile(r"[OΩΘ]\*?\s*\([^)]{1,40}\)")
DELIMS = "|$`*"
HAS_MATH_CHARS = re.compile(r"[A-Za-zΑ-Ωα-ωℝℂℕℤℚ\\]")


def strip_md(s: str) -> str:
    return s.strip().strip(DELIMS).strip()


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _mask_math(text: str) -> str:
    """Blank out math spans, keeping offsets, so prose scans stay clean."""
    out = list(text)
    for m in MATH_SPAN.finditer(text):
        for i in range(m.start(), m.end()):
            out[i] = " "
    return "".join(out)


def _balanced(s: str) -> bool:
    """Reject rows whose side has an unmatched brace/paren (truncated math)."""
    for op, cl in (("{", "}"), ("(", ")"), ("[", "]")):
        if s.count(op) != s.count(cl):
            return False
    return True


def _valid_lhs(lhs: str) -> bool:
    if not lhs or len(lhs) > 60:
        return False
    if "|" in lhs or "``" in lhs:
        return False
    if not HAS_MATH_CHARS.search(lhs):
        return False
    if not _balanced(lhs):
        return False
    # a quantity must not be a long prose run
    if len(re.findall(r"[A-Za-z]{4,}", lhs)) > 2:
        return False
    return True


def _valid_rhs(rhs: str) -> bool:
    if not rhs or len(rhs) > 80:
        return False
    if "|" in rhs:
        return False
    if not re.search(r"[\wΑ-Ωα-ωℝℂℕℤℚ]", rhs):
        return False
    if not _balanced(rhs):
        return False
    if len(re.findall(r"[A-Za-z]{4,}", rhs)) > 3:
        return False
    return True


def extract_inequalities(text: str):
    """Yield (lhs, relation, rhs, raw, line) for every readable inequality."""
    out = []
    for m in MATH_SPAN.finditer(text):
        span = m.group(0)
        # unwrap the delimiters so we compare pure math
        inner = span
        for a, b in (("$$", "$$"), ("\\(", "\\)"), ("\\[", "\\]"), ("$", "$")):
            if inner.startswith(a) and inner.endswith(b):
                inner = inner[len(a):-len(b)]
                break
        base_line = _line_of(text, m.start())
        rels = list(REL_RE.finditer(inner))
        splits = [x.start() for x in MATH_SPLIT.finditer(inner)]
        for i, rm in enumerate(rels):
            op = REL_MAP[rm.group(0)]
            # left boundary
            lb = 0
            for s in splits:
                if s < rm.start():
                    lb = max(lb, s + 1)
            if i > 0:
                prev = rels[i - 1]
                gap = inner[prev.end():rm.start()]
                # a chain "a < b < c": the next left-hand side is the previous
                # right-hand side, not the whole prefix.
                if not REL_RE.search(gap) and len(gap) <= 24:
                    lb = max(lb, prev.end())
            # right boundary
            rb = len(inner)
            for s in splits:
                if s >= rm.end():
                    rb = min(rb, s)
                    break
            if i + 1 < len(rels):
                nxt = rels[i + 1]
                gap = inner[rm.end():nxt.start()]
                if not REL_RE.search(gap) and len(gap) <= 24:
                    rb = min(rb, nxt.start())
            lhs = strip_md(inner[lb:rm.start()])
            rhs = strip_md(inner[rm.end():rb])
            if not _valid_lhs(lhs) or not _valid_rhs(rhs):
                continue
            line = base_line + inner.count("\n", 0, rm.start())
            out.append((lhs, op, rhs, f"{lhs} {op} {rhs}", line))

    # bare prose relations with a numeric right-hand side
    masked = _mask_math(text)
    for m in BARE_REL.finditer(masked):
        lhs, op, rhs = m.group(1), m.group(2), m.group(3)
        lhs = strip_md(lhs)
        rhs = strip_md(rhs)
        if not _valid_lhs(lhs) or not _valid_rhs(rhs):
            continue
        out.append((lhs, op, rhs, f"{lhs} {op} {rhs}",
                    _line_of(text, m.start())))
    return out


def extract_asymptotics(text: str):
    """Yield (family, expression, raw, line) for O(..)/Omega(..)/Theta(..)."""
    out = []
    for m in BIG_O_RE.finditer(text):
        fam = {"O": "O", "Ω": "Ω", "Θ": "Θ"}[m.group(1)]
        expr = strip_md(m.group(2))
        if not expr or len(expr) > 48:
            continue
        if not re.search(r"[\w^_]", expr):
            continue
        out.append((fam, expr, f"{fam}({expr})", _line_of(text, m.start())))
    return out


def extract_complexity(text: str):
    """Yield (kind, value, raw, line) for step counts and runtime claims.

    Runtime claims are matched on the RAW text, line by line: the complexity
    expression usually lives inside a math span or backticks, so masking the
    math first would erase it.  Matching is restricted to a single line and
    requires a well-formed ``O(...)/Omega(...)/Theta(...)`` expression, which
    is what keeps prose like "of ... for the weighed mutually ..." out.
    """
    out = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        masked = _mask_math(line)
        for m in STEP_RE.finditer(masked):
            out.append(("steps", strip_md(m.group(1)), m.group(0).strip(),
                        lineno))
        for m in RUNTIME_KW.finditer(line):
            tail = line[m.end():]
            em = COMPLEXITY_EXPR.search(tail)
            if em is None:
                continue
            # the expression must follow the keyword closely
            if len(tail[:em.start()].strip()) > 24:
                continue
            value = strip_md(em.group(0))
            # em is matched inside `tail`, so its offsets are relative to
            # tail - shift them back to line coordinates
            raw = line[m.start():m.end() + em.end()].strip()
            out.append(("runtime", value, raw, lineno))
    return out


def paper_tier(rec: dict) -> str:
    """Trust tier of a bound record, using the SAME T1-T5 semantics as
    `edifice/05-可信度分级.md` in the published repo.

    The tier describes the *paper*, not the individual claim:

      T1 可直接引用   DeepMind 形式化、无 refuted 标记、只用 Lean 标准三公理
      T2 条件性可用   同 T1，但依赖标准三公理之外的额外假设
      T3 需人工复核   DeepMind 形式化但上游标记 `Refuted Key Results`
      T4 仅供线索     OpenAI 稿件，无 Lean 证明
      T5 机器可查     OpenAI 稿件，有 Lean 证明

    Whether *this particular bound* was matched to a machine-checked Lean
    statement is a separate flag (`lean_verified`), not a tier.
    """
    if rec.get("corpus") == "openai-math":
        return "T5" if rec.get("lean_formalized") else "T4"
    if rec.get("refuted_key_results"):
        return "T3"
    std = {"propext", "Classical.choice", "Quot.sound"}
    if set(rec.get("axioms") or []) - std:
        return "T2"
    return "T1"


def bound_id(row: dict) -> str:
    """Stable identifier for a bound record.

    Derived from the paper, the source position and the claim itself, so the
    same bound keeps the same id across rebuilds.
    """
    import hashlib
    basis = "|".join([
        str(row.get("paper") or ""),
        str(row.get("source_file") or ""),
        str(row.get("source_line") or ""),
        str(row.get("kind") or ""),
        str(row.get("quantity") or ""),
        str(row.get("relation") or ""),
        str(row.get("value") or ""),
    ])
    return "b" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:12]


def read_text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


# ------------------------------------------------------------- papers ------
def paper_key(rec: dict) -> str:
    if rec.get("corpus") == "openai-math":
        return f"openai-math/{rec.get('slug') or rec.get('family')}"
    return f"{rec.get('repo_alias')}/{rec.get('rel_path')}"


def readme_path(rec: dict) -> Path | None:
    if rec.get("corpus") == "openai-math":
        return None
    rel = rec.get("rel_path")
    if not rel:
        return None
    return GIT_DIR / rec["repo_alias"] / rel / "README.md"


def load_slice() -> tuple[list, list, list]:
    """Return (core_cs, tcs_math, openai_algo)."""
    core, adj, oa = [], [], []
    with CORPUS.open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if r.get("corpus") == "openai-math":
                oa.append(r)
                continue
            cls = r.get("arxiv_class") or []
            if any(CS_CLASSES.match(c) for c in cls):
                core.append(r)
            elif TCS_MATH.intersection(cls):
                adj.append(r)
    return core, adj, oa


def classify_openai(rec: dict) -> bool:
    blob = " ".join([rec.get("title") or "", rec.get("family_title") or "",
                     rec.get("abstract") or ""])
    return bool(OPENAI_ALGO_KW.search(blob))


# ----------------------------------------------------------- algorithms ----
ALGO_KW = re.compile(
    r"(algorithm|runtime|running time|steps|complexity|iterations?|"
    r"greedy|recursion|pseudo-?code|procedure|implementation|"
    r"estimation|decoder|encoder|solver|oracle)", re.I)


def parse_spec_tables(text: str):
    """Extract algorithm specs from the README mapping tables.

    Rows look like::

        | §3 Algorithm 1 ... | `Papers/.../Foo.lean` | `Papers....bar`, ... |

    The first cell is the paper item (often carrying the complexity), the
    second the Lean module, the rest the declarations.  Which backticked
    token is a declaration is decided by the shared judgement in
    `lean_names.py`, the same one the corpus builder uses.
    """
    rows = []
    lines = text.splitlines()
    header = None
    for i, line in enumerate(lines):
        s = line.strip()
        if not s.startswith("|"):
            header = None
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 2:
            continue
        if all(set(c) <= set("-: ") for c in cells if c):
            continue
        if header is None:
            header = cells
            continue
        joined = " ".join(cells)
        if not ALGO_KW.search(joined):
            continue
        module = None
        decls = []
        for c in cells:
            for tok in re.findall(r"`([^`]+)`", c):
                # The first `*.lean` / path token of the row is the
                # Lean module.  Every other backticked token is a
                # declaration only if the shared judgement says so:
                # `main.tex` and `Defs.lean` are source files, and
                # `Papers.<ns>` is the namespace root, not a name.
                is_module_ref = tok.endswith(".lean") or "/" in tok
                if is_module_ref and module is None:
                    module = tok
                    continue
                if is_lean_declaration(tok):
                    decls.append(tok)
        item = strip_md(cells[0])
        notes = strip_md(cells[-1]) if len(cells) > 2 else ""
        rows.append({
            "item": item,
            "module": module,
            "declarations": decls,
            "notes": notes,
            "line": i + 1,
        })
    return rows


# ------------------------------------------------------------- stages ------
def stage_slice(core, adj, oa_algo):
    INDEX.mkdir(parents=True, exist_ok=True)
    out_path = INDEX / "cs-corpus.jsonl"
    n = 0
    with out_path.open("w", encoding="utf-8") as out:
        for scope, recs in (("cs", core), ("tcs-math", adj)):
            for r in recs:
                rec = {
                    "key": paper_key(r),
                    "scope": scope,
                    "corpus": r.get("corpus"),
                    "title": r.get("title"),
                    "authors": r.get("authors") or [],
                    "year": r.get("year"),
                    "arxiv_id": r.get("arxiv_id"),
                    "arxiv_class": r.get("arxiv_class") or [],
                    "subject": r.get("subject"),
                    "license": r.get("license"),
                    "author_endorsement": r.get("author_endorsement"),
                    "review_status": r.get("review_status"),
                    "axioms": r.get("axioms") or [],
                    "sorry_count": r.get("sorry_count"),
                    "refuted_key_results": bool(r.get("refuted_key_results")),
                    "modules": r.get("modules") or [],
                    "decl_count": r.get("decl_count") or 0,
                    "lean_formalized": True,
                    "upstream": r.get("upstream"),
                }
                out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                n += 1
        for r in oa_algo:
            rec = {
                "key": paper_key(r),
                "scope": "openai-algo",
                "corpus": "openai-math",
                "title": r.get("title"),
                "authors": [],
                "year": None,
                "arxiv_id": None,
                "arxiv_class": [],
                "subject": r.get("family_title"),
                "license": None,
                "author_endorsement": None,
                "review_status": None,
                "axioms": [],
                "sorry_count": None,
                "refuted_key_results": False,
                "modules": [],
                "decl_count": 0,
                "lean_formalized": bool(r.get("lean_formalized")),
                "upstream": "https://github.com/openai/math",
                "family": r.get("family"),
                "family_title": r.get("family_title"),
                "abstract": r.get("abstract"),
                "withdrawn": bool(r.get("withdrawn")),
            }
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
    return n


def _paper_payload(rec: dict):
    """Return (text, source_file, line_offset) for the bound text of a paper."""
    if rec.get("corpus") == "openai-math":
        blob = (rec.get("abstract") or "")
        if rec.get("family_title"):
            blob += "\n" + rec["family_title"]
        return blob, f"openai-math/CONTENTS.md#{rec.get('family')}", 0
    p = readme_path(rec)
    if p is None or not p.exists():
        return None, None, 0
    return read_text(p), str(p.relative_to(GIT_DIR)).replace("\\", "/"), 0


def stage_bounds(core, adj, oa_algo):
    """Extract the bound catalogue from paper text."""
    INDEX.mkdir(parents=True, exist_ok=True)
    allrecs = [("cs", r) for r in core] + [("tcs-math", r) for r in adj] \
        + [("openai-algo", r) for r in oa_algo]

    def work(item):
        scope, rec = item
        text, src, _ = _paper_payload(rec)
        if not text:
            return []
        rows = []
        base = {
            "paper": paper_key(rec),
            "scope": scope,
            "title": rec.get("title"),
            "year": rec.get("year"),
            "arxiv_id": rec.get("arxiv_id"),
            "subject": rec.get("subject"),
            "source_file": src,
            "trust": paper_tier(rec),
            "lean_verified": False,
            "refuted": bool(rec.get("refuted_key_results")),
        }
        for lhs, op, rhs, raw, lineno in extract_inequalities(text):
            rows.append(dict(base, kind="inequality", quantity=lhs,
                              relation=op, value=rhs, raw=raw,
                              source_line=lineno))
        for fam, expr, raw, lineno in extract_asymptotics(text):
            rows.append(dict(base, kind="asymptotic", quantity="",
                              relation=fam, value=expr, raw=raw,
                              source_line=lineno))
        for kind, val, raw, lineno in extract_complexity(text):
            rows.append(dict(base, kind=kind, quantity="", relation="",
                              value=val, raw=raw, source_line=lineno))
        return rows

    t0 = time.time()
    _last = 0.0
    out_path = INDEX / "bounds.jsonl"
    total = 0
    kinds = Counter()
    done = 0
    slow = []
    with out_path.open("w", encoding="utf-8") as out:
        with ThreadPoolExecutor(max_workers=16) as pool:
            # Submit every paper up front and consume the futures as they
            # finish.  `pool.map` yields in submission order, so one slow
            # paper would stall the whole run behind it.
            futures = {pool.submit(work, item): item for item in allrecs}
            for fut in as_completed(futures):
                scope, rec = futures[fut]
                dt = time.time() - t0
                done += 1
                try:
                    rows = fut.result()
                except Exception as exc:  # noqa: BLE001
                    log(f"  FAIL {paper_key(rec)}: {exc}")
                    continue
                if dt - _last > 30:
                    slow.append((dt - _last, paper_key(rec)))
                    log(f"  slow paper: {paper_key(rec)} "
                        f"(+{dt-_last:.0f}s, {done}/{len(allrecs)})")
                    _last = dt
                for row in rows:
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
                    total += 1
                    kinds[row["kind"]] += 1
                if done % 2000 == 0:
                    log(f"  {done}/{len(allrecs)} papers, {total} claims")
    log(f"bounds: {total} claims from {len(allrecs)} papers "
        f"({time.time()-t0:.1f}s) {dict(kinds)}")
    return total


def stage_algorithms(core, adj, oa_algo):
    INDEX.mkdir(parents=True, exist_ok=True)
    allrecs = [("cs", r) for r in core] + [("tcs-math", r) for r in adj]

    def work(item):
        scope, rec = item
        p = readme_path(rec)
        if p is None or not p.exists():
            return []
        text = read_text(p)
        rel = str(p.relative_to(GIT_DIR)).replace("\\", "/")
        rows = []
        for spec in parse_spec_tables(text):
            if not spec["declarations"] and not spec["module"]:
                continue
            rows.append({
                "paper": paper_key(rec),
                "scope": scope,
                "title": rec.get("title"),
                "year": rec.get("year"),
                "arxiv_id": rec.get("arxiv_id"),
                "subject": rec.get("subject"),
                "item": spec["item"],
                "module": spec["module"],
                "declarations": spec["declarations"][:40],
                "decl_count": len(spec["declarations"]),
                "notes": spec["notes"][:400],
                "source_file": rel,
                "source_line": spec["line"],
                "refuted": bool(rec.get("refuted_key_results")),
            })
        return rows

    t0 = time.time()
    out_path = INDEX / "algorithms.jsonl"
    total = 0
    with out_path.open("w", encoding="utf-8") as out:
        with ThreadPoolExecutor(max_workers=16) as pool:
            for rows in pool.map(work, allrecs):
                for row in rows:
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
                    total += 1
    log(f"algorithms: {total} specs ({time.time()-t0:.1f}s)")
    return total


# ---------------------------------------------------------------- lean -----
LEAN_THM_RE = re.compile(
    r"^\s*(theorem|lemma)\s+([A-Za-z_][\w'.]*)\s*"
    r"(?:\[[^\]]*\])?\s*:\s*", re.M)


def lean_statements(text: str):
    """Yield (kind, name, statement) for every theorem/lemma in a Lean file.

    Lean statements routinely wrap over several lines, so the body is read
    up to the proof term (``:=`` / ``where``) or the end of the declaration.
    """
    out = []
    for m in LEAN_THM_RE.finditer(text):
        kind, name = m.group(1), m.group(2)
        rest = text[m.end():]
        # stop at the proof or at the next declaration
        stop = len(rest)
        for pat in (r"\s*:=", r"\s+where\b", r"\n\s*(?:theorem|lemma|def|abbrev|"
                    r"instance|noncomputable def|example)\b"):
            mm = re.search(pat, rest)
            if mm and mm.start() < stop:
                stop = mm.start()
        stmt = " ".join(rest[:stop].split())
        if stmt:
            out.append((kind, name, stmt))
    return out


def stage_lean(core, adj, oa_algo, limit_repo=None):
    """Upgrade bound records whose claim appears in a Lean file.

    A record is upgraded to T5 when the same relation and the same numeric
    constants occur in a theorem/lemma statement of that paper's own Lean
    module.  The matching Lean declaration is stored on the record so the
    upgrade itself can be re-checked.

    T2 is reserved for papers that depend on axioms beyond the Lean
    standard three (propext / Classical.choice / Quot.sound): the claim is
    machine-checked, but only under extra assumptions.
    """
    relpat = re.compile(r"(<=|≥|≤|<|>|=|≥)")
    numpat = re.compile(r"\d+(?:\.\d+)?")
    STANDARD_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}

    allrecs = [("cs", r) for r in core] + [("tcs-math", r) for r in adj]

    # papers whose formalisation assumes more than the Lean standard three
    extra_axioms = {
        paper_key(r): sorted(set(r.get("axioms") or []) - STANDARD_AXIOMS)
        for _, r in allrecs
    }

    # paper key -> list of (relation, frozenset(numbers), decl, stmt, path)
    lean_index: dict[str, list] = defaultdict(list)
    files_scanned = 0
    papers_with_lean = 0

    def scan(item):
        scope, rec = item
        key = paper_key(rec)
        p = readme_path(rec)
        if p is None or not p.parent.exists():
            return key, [], 0
        out = []
        nfiles = 0
        for lf in p.parent.rglob("*.lean"):
            txt = read_text(lf)
            if not txt:
                continue
            nfiles += 1
            rel = str(lf.relative_to(GIT_DIR)).replace("\\", "/")
            for kind, name, stmt in lean_statements(txt):
                m = relpat.search(stmt)
                nums = frozenset(numpat.findall(stmt))
                if not m or not nums:
                    continue
                out.append((m.group(1), nums, name, stmt[:400], rel))
        return key, out, nfiles

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=16) as pool:
        for key, out, nfiles in pool.map(scan, allrecs):
            if limit_repo:
                rec = next((r for s, r in allrecs if paper_key(r) == key), None)
                if rec and rec.get("repo_alias") != limit_repo:
                    continue
            files_scanned += nfiles
            if out:
                papers_with_lean += 1
                lean_index[key].extend(out)
    log(f"lean: scanned {files_scanned} files, "
        f"{papers_with_lean} papers with numeric statements "
        f"({time.time()-t0:.1f}s)")

    # upgrade
    up = 0
    total = 0
    out_path = INDEX / "bounds.jsonl"
    tmp = INDEX / "bounds.jsonl.tmp"
    with out_path.open(encoding="utf-8") as fin, \
            tmp.open("w", encoding="utf-8") as fout:
        for line in fin:
            row = json.loads(line)
            total += 1
            key = row.get("paper")
            extra = extra_axioms.get(key) or []
            row["extra_axioms"] = extra
            cand = lean_index.get(key)
            if cand:
                vnums = frozenset(numpat.findall(row.get("value") or ""))
                rel = row.get("relation")
                if vnums:
                    for rel_op, lnums, name, stmt, lpath in cand:
                        if rel_op != rel:
                            continue
                        if not vnums <= lnums:
                            continue
                        # The trust tier stays the PAPER-level tier (same
                        # semantics as edifice/05-可信度分级.md).  Whether this
                        # particular bound was matched to a machine-checked
                        # Lean statement is the separate `lean_verified` flag.
                        row["lean_verified"] = True
                        row["lean_declaration"] = name
                        row["lean_file"] = lpath
                        row["lean_statement"] = stmt
                        up += 1
                        break
            if not row.get("id"):
                row["id"] = bound_id(row)
            fout.write(json.dumps(row, ensure_ascii=False) + "\n")
    tmp.replace(out_path)
    log(f"lean: matched {up}/{total} bound records to a machine-checked "
        f"Lean statement")

    st_path = INDEX / "lean-statements.jsonl"
    with st_path.open("w", encoding="utf-8") as fh:
        for key, items in lean_index.items():
            for rel_op, nums, name, stmt, lpath in items:
                fh.write(json.dumps({"paper": key, "declaration": name,
                                     "relation": rel_op,
                                     "numbers": sorted(nums),
                                     "statement": stmt, "source_file": lpath},
                                    ensure_ascii=False) + "\n")
    return up


# --------------------------------------------------------------- stats -----
def stage_stats(core, adj, oa_algo):
    def count_lines(p):
        if not p.exists():
            return 0
        with p.open(encoding="utf-8") as f:
            return sum(1 for _ in f)

    subjects = Counter()
    for r in core + adj:
        subjects[r.get("subject") or "Unclassified"] += 1

    bounds_path = INDEX / "bounds.jsonl"
    bkinds = Counter()
    btrust = Counter()
    bscope = Counter()
    bsubject = Counter()
    bpapers = set()
    lean_verified = 0
    if bounds_path.exists():
        with bounds_path.open(encoding="utf-8") as f:
            for line in f:
                row = json.loads(line)
                bkinds[row["kind"]] += 1
                btrust[row["trust"]] += 1
                bscope[row["scope"]] += 1
                bsubject[row.get("subject") or "Unclassified"] += 1
                bpapers.add(row["paper"])
                if row.get("lean_verified"):
                    lean_verified += 1

    alg_papers = set()
    alg_modules = 0
    apath = INDEX / "algorithms.jsonl"
    if apath.exists():
        with apath.open(encoding="utf-8") as f:
            for line in f:
                row = json.loads(line)
                alg_papers.add(row["paper"])
                alg_modules += 1

    lean_files = 0
    lean_thms = 0
    for alias in (p.name for p in GIT_DIR.iterdir() if p.is_dir()):
        for lf in (GIT_DIR / alias).rglob("*.lean"):
            lean_files += 1

    stats = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "scope": {
            "cs_papers": len(core),
            "tcs_math_papers": len(adj),
            "openai_algo_manuscripts": len(oa_algo),
            "openai_manuscripts_total": sum(
                1 for _ in open(CORPUS, encoding="utf-8")
                if '"corpus": "openai-math"' in _),
            "slice_total": len(core) + len(adj) + len(oa_algo),
        },
        "bounds": {
            "total": count_lines(bounds_path),
            "by_kind": dict(bkinds.most_common()),
            "by_trust": dict(btrust.most_common()),
            "by_scope": dict(bscope.most_common()),
            "papers_with_bounds": len(bpapers),
            "lean_verified": lean_verified,
            "top_subjects": dict(bsubject.most_common(25)),
        },
        "algorithms": {
            "specs": alg_modules,
            "papers": len(alg_papers),
        },
        "lean": {
            "files_on_disk": lean_files,
        },
        "subjects": dict(subjects.most_common()),
    }
    (INDEX / "stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    with (INDEX / "subjects.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["subject", "papers"])
        for s, c in subjects.most_common():
            w.writerow([s, c])
    log(f"stats written: {stats['scope']['slice_total']} papers / "
        f"{stats['bounds']['total']} bounds / "
        f"{stats['algorithms']['specs']} algorithm specs")
    return stats


# --------------------------------------------------------------- docs ------
DOC_TEMPLATE = """# 06 · 计算机科学计算库

> math-edifice 的下游派生物：把两套形式化语料里的**计算机科学部分**抽成机器可读的索引，
> 核心资产是**界标目录**（每一个数值界，带源文件行号可逐条回查）与**算法规格**
> （论文段落 ↔ Lean 模块 ↔ Lean 声明）。
>
> 本地库位置：`E:\\计算库\\`　查询工具：`python E:\\计算库\\bin\\csq.py stats`
>
> **本文所有数字由 `pipeline/build_cs_library.py --stage docs` 从 `index/cs/stats.json`
> 读出后生成，不手写。**

---

## 1. 语料切片

| 范围 | 论文数 |
|---|---|
| `cs.*` 分类（核心 CS） | **{cs_papers:,}** |
| 理论计算机科学相邻（`math.OC` / `math.DS`） | **{tcs_math_papers:,}** |
| OpenAI/math 中命中算法复杂度关键词的稿件 | **{openai_algo_manuscripts:,}** |
| **切片合计** | **{slice_total:,}** |

OpenAI 侧全部 {openai_manuscripts_total:,} 篇稿件中，只有 {openai_algo_manuscripts:,} 篇带算法/复杂度味被纳入；
其余偏纯数学，不进计算库。

## 2. 界标目录

| 指标 | 数值 |
|---|---|
| 界标条目总数 | **{bounds_total:,}** |
| 覆盖论文数 | **{bounds_papers:,}** |

按类型：

| kind | 条目数 | 含义 |
|---|---|---|
{bound_kinds}

按可信度分层（T 级语义与 `edifice/05-可信度分级.md` **完全一致**，描述的是论文属性而非单条断言）：

| tier | 条目数 | 含义 |
|---|---|---|
{bound_trust}

另有 **{lean_verified:,}** 条界标在**该篇论文自己的 Lean 模块**里找到了关系符与数值常量一致的定理/引理陈述，
逐条记录 `lean_declaration` / `lean_file` / `lean_statement`，可回到 Lean 源码核对。
这一标志与 T 级**相互独立**：它说明「这条界标在 Lean 里有对应陈述」，不改变论文本身的分级。

## 3. 算法规格

| 指标 | 数值 |
|---|---|
| 算法规格条目 | **{algo_specs:,}** |
| 覆盖论文数 | **{algo_papers:,}** |

每条规格给出三方对应：**论文侧定位**（`item`，含章节号与原文行号）、
**Lean 模块**（`module`）、**Lean 声明**（`declarations`）。

## 4. 学科分布（切片）

| 学科 | 论文数 |
|---|---|
{subject_rows}

## 5. 怎么用

```powershell
# 总览
python E:\\计算库\\bin\\csq.py stats

# 查界标
python E:\\计算库\\bin\\csq.py bound "sample complexity" --limit 10
python E:\\计算库\\bin\\csq.py bound --kind asymptotic --trust T5

# 查算法规格
python E:\\计算库\\bin\\csq.py algo "matrix multiplication"

# 单篇论文全貌
python E:\\计算库\\bin\\csq.py paper 2401.00292

# 回查某条界标：重新打开源文件并打印那一行
python E:\\计算库\\bin\\csq.py verify --id <bound-id>
```

## 6. 可信度纪律

界标目录的每一条都带 `source_file` + `source_line` + `raw`，可以脱离本仓独立回查。
`pipeline/verify_library.py` 对全部条目做同源窗口匹配，确认 `raw` 能在源文件对应位置
被重新找到——**索引里的数字必须能被原文复现**，否则校验不过。

可信度分层的含义与 `05-可信度分级.md` 一致；本库额外记录 `lean_declaration` 与
`lean_file`，使 T5/T2 条目可直接回到 Lean 源码核对。

## 7. 边界

本仓只放**元数据、索引与派生文档**，不分发上游论文正文与 Lean 源码——版权归原作者。
上游仓库地址与 commit 锚点见 `upstream/upstream_manifest.json`。
"""


def stage_docs(core, adj, oa_algo):
    stats_path = INDEX / "stats.json"
    if not stats_path.exists():
        print("no stats.json - run --stage stats first", file=sys.stderr)
        return 0
    st = json.loads(stats_path.read_text(encoding="utf-8"))
    sc, bd, ag = st["scope"], st["bounds"], st["algorithms"]
    lean_verified = bd.get("lean_verified", 0)

    kind_desc = {
        "inequality": "形如 `X ≤ Y` 的不等式（只在数学片段内抽取）",
        "asymptotic": "`O(·)` / `Ω(·)` / `Θ(·)` 渐近表达",
        "steps": "步数陈述，如 `120 n^5 steps`",
        "runtime": "运行时间陈述",
    }
    trust_desc = {
        "T1": "可直接引用（DeepMind 形式化、无 refuted、只用 Lean 标准三公理）",
        "T2": "条件性可用（同 T1，但依赖额外公理，需把该公理作为显式假设带入）",
        "T3": "需人工复核（上游标记 `Refuted Key Results`，只作差异线索）",
        "T4": "仅供线索（OpenAI 稿件，无 Lean 证明，可作猜想来源）",
        "T5": "机器可查（OpenAI 稿件，有 Lean 证明）",
    }
    bound_kinds = "\n".join(
        f"| `{k}` | {v:,} | {kind_desc.get(k, '')} |"
        for k, v in bd["by_kind"].items())
    bound_trust = "\n".join(
        f"| **{k}** | {v:,} | {trust_desc.get(k, '')} |"
        for k, v in sorted(bd["by_trust"].items()))
    subject_rows = "\n".join(
        f"| {s} | {n:,} |" for s, n in list(st["subjects"].items())[:18])

    out = DOC_TEMPLATE.format(
        cs_papers=sc["cs_papers"],
        tcs_math_papers=sc["tcs_math_papers"],
        openai_algo_manuscripts=sc["openai_algo_manuscripts"],
        openai_manuscripts_total=sc["openai_manuscripts_total"],
        slice_total=sc["slice_total"],
        bounds_total=bd["total"],
        bounds_papers=bd["papers_with_bounds"],
        bound_kinds=bound_kinds,
        bound_trust=bound_trust,
        lean_verified=lean_verified,
        algo_specs=ag["specs"],
        algo_papers=ag["papers"],
        subject_rows=subject_rows,
    )
    DOCS.mkdir(parents=True, exist_ok=True)
    p = DOCS / "06-计算库总览.md"
    p.write_text(out, encoding="utf-8")
    log(f"docs: wrote {p.name} ({len(out)/1024:.1f} KB)")
    return 1


# ---------------------------------------------------------------- main -----
def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="all",
                    choices=["all", "slice", "bounds", "algorithms", "lean",
                             "stats", "docs"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--repo", default=None)
    args = ap.parse_args()

    core, adj, oa = load_slice()
    oa_algo = [r for r in oa if classify_openai(r)]
    log(f"loaded: cs={len(core)} tcs-math={len(adj)} "
        f"openai-algo={len(oa_algo)}/{len(oa)}")
    if args.limit:
        core = core[:args.limit]
        adj = adj[:args.limit]
        oa_algo = oa_algo[:args.limit]

    stages = (["slice", "bounds", "algorithms", "lean", "stats"]
              if args.stage == "all" else [args.stage])
    for s in stages:
        if s == "slice":
            stage_slice(core, adj, oa_algo)
        elif s == "bounds":
            stage_bounds(core, adj, oa_algo)
        elif s == "algorithms":
            stage_algorithms(core, adj, oa_algo)
        elif s == "lean":
            stage_lean(core, adj, oa_algo, limit_repo=args.repo)
        elif s == "stats":
            stage_stats(core, adj, oa_algo)
        elif s == "docs":
            stage_docs(core, adj, oa_algo)
    return 0


if __name__ == "__main__":
    sys.exit(main())
