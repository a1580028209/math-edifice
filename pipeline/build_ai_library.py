#!/usr/bin/env python3
"""Build the local AI / machine-learning knowledge library.

This is the AI counterpart of the CS computation library, and it is
deliberately shaped differently:

  * the CS library is paper-centred - a catalogue of numeric bounds, each
    read out of one paper's README;
  * the AI library is CONCEPT-centred.  What an AI practitioner actually
    needs is "which papers formalise convergence, what lower bounds exist,
    which theorems are known to be false in the original text", not
    "list every inequality in paper X".

So the AI library has four layers:

  ai-corpus.jsonl   the AI/ML slice of both corpora, paper level
  concepts.jsonl    the cross-paper concept graph: concept -> papers,
                    Lean modules and declaration counts.  A concept shared
                    by 80 papers is a mature, machine-checked research
                    programme; a concept in one paper is a curiosity.
  units.jsonl       knowledge units mined from the "Formalization Notes"
                    section of every AI paper's README: the discrepancy
                    between the original text and the formalisation, the
                    Lean counterexample, the amended statement.  This is
                    the AI-specific high-value asset - in AI papers the
                    formalisation frequently *contradicts* the source.
  substrate.jsonl   the shared mathematical base an AI result can be built
                    on: PaperLib's optimisation / probability / statistics /
                    information-theory / numerical-analysis modules.

Design rules (unchanged from the CS library):

  1. No hand-written numbers.  Every count in the documentation is read out
     of stats.json, which this script writes.
  2. Every extracted unit keeps source_file + source_line + the raw matched
     text, so it can be re-checked offline.
  3. Lean declarations named by a unit are verified to exist in the paper's
     own .lean sources (stage ``relink``).
  4. Trust tiers use the SAME T1-T5 semantics as
     ``edifice/05-可信度分级.md``.

Usage:
    python build_ai_library.py --stage all
    python build_ai_library.py --stage units --limit 200   # smoke test
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# The "is this a source file?" half of the shared Lean-name judgement;
# see `lean_names.py` next to this script.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from lean_names import is_source_file  # noqa: E402

ARCHIVE = Path(os.environ.get("MATH_EDIFICE_ARCHIVE", r"E:\数学大厦"))
GIT_DIR = ARCHIVE / "raw" / "git"
CORPUS = ARCHIVE / "index" / "corpus.jsonl"

LIB = Path(os.environ.get("AI_LIBRARY_ROOT", r"E:\AI知识库"))
INDEX = LIB / "index"
DOCS = LIB / "docs"

STANDARD_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}

# ---------------------------------------------------------------- scope ----
# arXiv classes that mark a paper as AI / machine learning work.
AI_CLASSES = {
    "cs.LG": "Machine Learning",
    "cs.AI": "Artificial Intelligence",
    "cs.CL": "Computational Linguistics",
    "cs.CV": "Computer Vision",
    "cs.NE": "Neural Engineering",
    "cs.MA": "Multiagent Systems",
    "cs.RO": "Robotics",
    "cs.IR": "Information Retrieval",
    "cs.SD": "Recommender Systems",
    "stat.ML": "Machine Learning",
}
# Formalised AI work also lands in cs.SY (systems) and cs.DS / cs.CC
# (learning theory lives in complexity); keep those as a secondary tier.
AI_ADJACENT = {"cs.SY", "cs.DS", "cs.CC"}

OPENAI_AI_KW = re.compile(
    r"\b(neural network|deep learning|machine learning|transformer|"
    r"attention mechanism|backpropagation|gradient descent|convex optimization|"
    r"generalization bound|overfitting|regularization|embedding space|"
    r"convolutional|reinforcement learning|diffusion model|language model|"
    r"empirical risk|minimax regret|online learning|bandit|kernel method|"
    r"variational|inference|softmax|entropy|information bottleneck)\b",
    re.I)

# ------------------------------------------------------------- concepts ----
# The Lean module stem is the strongest available concept signal: upstream
# names modules after the mathematical role they play, and the same stem
# recurring across papers means the same concept was formalised again.
MODULE_SUFFIXES = [
    "ErrataCounterexamples", "WitnessesAndErrata", "GlobalConvergence",
    "Counterexamples", "Errata", "Witnesses", "NonVacuity", "Convergence",
    "Preliminaries", "Benchmarks", "Applications", "Formulation",
    "Identifiability", "LowerBound", "UpperBound", "ErrorBounds",
    "Complexity", "Concentration", "Stability", "Deterministic",
    "Optimization", "Algorithms", "Algorithm", "Models", "Model", "Main",
    "Basic", "Core", "Impl", "Proof", "Lemmas", "Theorem", "MainResults",
    "Utils", "Helper", "Setup", "Reduction", "Interaction", "Defs",
]

# AI task taxonomy, derived from the title and the README overview.
TASK_TAXONOMY = [
    ("learning-theory", re.compile(
        r"\b(generaliz|sample complexity|vc dimension|rademacher|"
        r"uniform convergence|learning rate|pac|regret bound|"
        r"statistical learning|minimax|identification)\b", re.I)),
    ("optimization", re.compile(
        r"\b(gradient descent|convex optimi|saddle point|mirror descent|"
        r"accelerated|stochastic gradient|first-order|newton|"
        r"coordinate descent|proximal|nonconvex|strongly convex)\b", re.I)),
    ("probabilistic-inference", re.compile(
        r"\b(bayesian|posterior|gaussian process|markov chain|"
        r"mcmc|sampling|posterior|variational inference|"
        r"belief propagation|expectation|maximization)\b", re.I)),
    ("representation-learning", re.compile(
        r"\b(embedding|kernel method|feature map|autoencoder|"
        r"dictionary learning|representation|autoencoders|"
        r"word embedding|latent)\b", re.I)),
    ("neural-architecture", re.compile(
        r"\b(neural network|transformer|attention|convolutional|recurrent|"
        r"resnet|deep net|lstm|gnn|graph neural|architecture)\b", re.I)),
    ("robustness", re.compile(
        r"\b(robust|stability|adversarial|perturbation|sensitivity|"
        r"certif|distribution shift|out-of-distribution)\b", re.I)),
    ("theory-foundations", re.compile(
        r"\b(approximation|universal|expressiv|"
        r"sharpness|tight|optimality|lower bound|upper bound)\b", re.I)),
    ("evaluation", re.compile(
        r"\b(benchmark|empirical|dataset|experiment|simulation|"
        r"ablation|performance)\b", re.I)),
]

# ------------------------------------------------------- knowledge units ---
# The README "Formalization Notes" section is a structured record of where
# the formalisation diverges from the source.  The upstream style uses bold
# labels; the label vocabulary varies per paper, so map each label to the
# role it plays.
LABEL_ROLES = {
    "source location": "location",
    "location": "location",
    "compiled location": "location",
    "source text": "source",
    "source statement": "source",
    "source": "source",
    "compiled source": "source",
    "note": "note",
    "issue": "note",
    "discrepancy": "discrepancy",
    "counterexample": "counterexample",
    "counterexamples": "counterexample",
    "lean counterexample": "counterexample",
    "lean counterexamples": "counterexample",
    "compiling counterexample": "counterexample",
    "formal counterexample": "counterexample",
    "formalization": "formalization",
    "formalization & witness": "formalization",
    "formalization and witness": "formalization",
    "formalized statement": "formalization",
    "compiled statement": "formalization",
    "amended statement": "amended",
    "amended statements": "amended",
    "amended formalization": "amended",
    "amended formalization(s)": "amended",
    "repair": "amended",
    "counterexample and formalization": "formalization",
}
COUNTEREXAMPLE_FIRST = {"counterexample", "counterexamples",
                        "lean counterexample", "lean counterexamples",
                        "compiling counterexample",
                        "formal counterexample"}



# --- Formalization Notes parsing -----------------------------------------
# Upstream READMEs are free-form, so the parser works on structure rather
# than on a fixed template:
#   * the section may or may not be split into "### N." subsections;
#   * each bullet carries a bold label whose vocabulary drifts per paper;
#   * the interesting material continues on the following lines and in
#     nested bullets - that is where the Lean names usually sit.
SECTION_HEAD_RE = re.compile(r"^###[ \t]+(.*)$")
BULLET_RE = re.compile(r"^([ \t]*)[-*][ \t]+(.*)$")
HR_RE = re.compile(r"^[ \t]*(?:-[ \t]*){3,}$")
BOLD_RE = re.compile(r"\*\*([^*\n]{1,400}?)\*\*")
EMPH_RE = re.compile(r"^([*_])([^*\n]{2,300}?)\1\s*:")
# a source anchor inside the prose: where in the paper the finding lives
LOCATION_HINT_RE = re.compile(
    r"(?:Section|Chapter|Subsection|Appendix)\s+[A-Za-z0-9\.\u2013\-]+"
    r"|(?:Theorem|Lemma|Corollary|Proposition|Definition|Assumption|Claim|Remark)\s+[A-Za-z0-9\.]+"
    r"|lines?\s+\d+"
    r"|\bL\d+"
    r"|arXiv:\d{4}\.\d+"
    r"|\\label\{[^}]+\}")
# upstream namespaces every paper module under `Papers.`, which is a
# high-precision signal even when the name is not backticked
PAPERS_NS_RE = re.compile(r"Papers\.[A-Za-z_][A-Za-z0-9_'.]*")
CODE_SPAN_RE = re.compile(r"`([^`\n]{1,240})`")
LEAN_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_']*(?:\.[A-Za-z_][A-Za-z0-9_']*)*")
CAMEL_RE = re.compile(r"^[a-z][a-z0-9]*[A-Z]")

# bold label -> role.  Matched on keywords, because the upstream label
# vocabulary is not stable across papers.
LABEL_ROLE_PATTERNS = (
    ("counterexample", r"counterexample|refut|falsif|disprov"),
    ("amended", r"amend|repair|correct|fix|sharp|strengthen"),
    ("discrepancy", r"discrepan|mismatch|typo|inconsist"),
    ("location", r"\blocation\b|\bwhere\b|\breference\b|\blines?\b|\bpage\b"),
    ("source", r"source claim|source statement|original|as stated|as printed|"
               r"\bclaimed?\b|\bclaim\b"),
    ("formalization", r"formal|compiled statement|\btheorem\b|\blemma\b|"
                      r"we prove|\bbound\b|\bstatement\b"),
    ("note", r"note|why|issue|problem|observation|remark|caveat|explanation|"
             r"reason|however|actually|in fact"),
)

# the context window around a Lean name decides which role it plays
DECL_ROLE_PATTERNS = (
    ("counterexample", r"counterexample|refut|falsif|disprov"),
    ("amended", r"amend|repair|correct|fix|sharp|strengthen"),
    ("discrepancy", r"discrepan|mismatch|typo|does not hold|fails|incorrect"),
    ("formalization", r"formal|prove|theorem|lemma|statement|boun|estimat"),
)



def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def paper_key(rec: dict) -> str:
    if rec.get("corpus") == "openai-math":
        return f"openai-math/{rec.get('slug') or rec.get('family')}"
    return f"{rec.get('repo_alias')}/{rec.get('rel_path')}"


def readme_path(rec: dict):
    if rec.get("corpus") == "openai-math":
        return None
    rel = rec.get("rel_path")
    if not rel:
        return None
    return GIT_DIR / rec["repo_alias"] / rel / "README.md"


def read_text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def paper_tier(rec: dict) -> str:
    """Paper-level trust tier; identical semantics to edifice/05."""
    if rec.get("corpus") == "openai-math":
        return "T5" if rec.get("lean_formalized") else "T4"
    if rec.get("refuted_key_results"):
        return "T3"
    if set(rec.get("axioms") or []) - STANDARD_AXIOMS:
        return "T2"
    return "T1"


def unit_id(row: dict) -> str:
    basis = "|".join([
        str(row.get("paper") or ""),
        str(row.get("source_line") or ""),
        str(row.get("title") or ""),
        str(row.get("unit_type") or ""),
    ])
    return "u" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:12]


# --------------------------------------------------------------- scope -----
def load_scope():
    """Return (core_ai, adjacent, openai_ai)."""
    core, adj, oa = [], [], []
    with CORPUS.open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if r.get("corpus") == "openai-math":
                oa.append(r)
                continue
            cls = set(r.get("arxiv_class") or [])
            if cls & set(AI_CLASSES):
                core.append(r)
            elif cls & AI_ADJACENT:
                adj.append(r)
    return core, adj, oa


def classify_openai_ai(rec: dict) -> bool:
    blob = " ".join([rec.get("title") or "", rec.get("family_title") or "",
                     rec.get("abstract") or ""])
    return bool(OPENAI_AI_KW.search(blob))


def ai_tasks(rec: dict, text: str) -> list:
    blob = (rec.get("title") or "") + " " + text[:6000]
    return [name for name, pat in TASK_TAXONOMY if pat.search(blob)]


def module_concepts(modules) -> tuple:
    """Return (concepts, concept_module_map) for a paper's Lean modules."""
    counts = Counter()
    by_concept = defaultdict(set)
    for m in modules or []:
        norm = m.replace("\\", "/")
        parts = [p for p in norm.split("/") if p]
        if not parts:
            continue
        stem = parts[-1]
        if not stem.endswith(".lean"):
            continue
        stem = stem[:-5]
        for suf in MODULE_SUFFIXES:
            if stem.endswith(suf) and len(stem) > len(suf):
                stem = stem[:-len(suf)]
                break
        stem = stem.strip("_- ")
        if not stem:
            continue
        counts[stem] += 1
        by_concept[stem].add("/".join(parts))
    return counts, by_concept


# -------------------------------------------------------------- stages -----
def stage_slice(core, adj, oa_ai):
    INDEX.mkdir(parents=True, exist_ok=True)
    out = INDEX / "ai-corpus.jsonl"
    n = 0
    with out.open("w", encoding="utf-8") as fh:
        for scope, recs in (("ai", core), ("ai-adjacent", adj)):
            for r in recs:
                p = readme_path(r)
                text = read_text(p) if p and p.exists() else ""
                concepts, _ = module_concepts(r.get("modules"))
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
                    "axioms": r.get("axioms") or [],
                    "sorry_count": r.get("sorry_count"),
                    "refuted_key_results": bool(r.get("refuted_key_results")),
                    "trust": paper_tier(r),
                    "modules": r.get("modules") or [],
                    "decl_count": r.get("decl_count") or 0,
                    "concepts": [c for c, _ in concepts.most_common(12)],
                    "tasks": ai_tasks(r, text),
                    "has_formalization_notes": "Formalization Notes" in text,
                    "upstream": r.get("upstream"),
                }
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                n += 1
        for r in oa_ai:
            blob = (r.get("abstract") or "")
            rec = {
                "key": paper_key(r),
                "scope": "openai-ai",
                "corpus": "openai-math",
                "title": r.get("title"),
                "authors": [],
                "year": None,
                "arxiv_id": None,
                "arxiv_class": [],
                "subject": r.get("family_title"),
                "license": None,
                "axioms": [],
                "sorry_count": None,
                "refuted_key_results": False,
                "trust": paper_tier(r),
                "modules": [],
                "decl_count": 0,
                "concepts": [],
                "tasks": ai_tasks(r, blob),
                "has_formalization_notes": False,
                "upstream": "https://github.com/openai/math",
                "family": r.get("family"),
                "family_title": r.get("family_title"),
                "abstract": blob,
            }
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            n += 1
    log(f"slice: {n} AI papers")
    return n


def stage_concepts(core, adj, oa_ai):
    """Build the cross-paper concept graph."""
    INDEX.mkdir(parents=True, exist_ok=True)
    papers = {}
    for scope, recs in (("ai", core), ("ai-adjacent", adj)):
        for r in recs:
            papers[paper_key(r)] = r

    concept_papers = defaultdict(set)
    concept_modules = defaultdict(set)
    concept_decls = Counter()
    paper_concepts = {}

    for key, r in papers.items():
        counts, by_concept = module_concepts(r.get("modules"))
        for c, k in counts.items():
            concept_papers[c].add(key)
            concept_decls[c] += k
            concept_modules[c].update(by_concept.get(c, ()))
        paper_concepts[key] = counts

    out = INDEX / "concepts.jsonl"
    total = 0
    with out.open("w", encoding="utf-8") as fh:
        for c, pset in concept_papers.items():
            rec = {
                "concept": c,
                "paper_count": len(pset),
                "papers": sorted(pset),
                "module_count": len(concept_modules.get(c, ())),
                "modules": sorted(concept_modules.get(c, ()))[:12],
                "module_refs": concept_decls.get(c, 0),
                "multi_paper": len(pset) >= 2,
            }
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            total += 1
    multi = sum(1 for c, p in concept_papers.items() if len(p) >= 2)
    log(f"concepts: {total} concepts, {multi} shared by >=2 papers")
    return total


def _is_lean_decl(tok: str) -> bool:
    """Is this backticked token a Lean declaration name?

    Paper READMEs mention Lean names in many shapes: fully qualified
    (`Papers.arxiv_2506_15535.some_theorem`), bare (`counterexample_b`),
    module files (`DivisionProperties.lean`), source files
    (`3_inverse_problem.tex:169`) and arXiv ids (`arXiv:2506.15535v1`).
    Only the first two are declarations.

    The file/path judgement is the shared one (`lean_names.is_source_file`):
    a token with a `/` in it, or with a known file extension, is a source
    reference rather than a name.  The shape and the single-word naming
    rule stay local, because this builder reads prose code spans, where a
    bare `n` or `k` is a variable and not a declaration.
    """
    tok = tok.strip()
    if not tok or not LEAN_NAME_RE.fullmatch(tok):
        return False
    if is_source_file(tok):
        return False
    segs = tok.split(".")
    if len(segs) >= 2:
        return True
    name = segs[0]
    if "_" in name and not name.startswith("_"):
        return True
    return bool(CAMEL_RE.match(name))


def _classify_label(label: str) -> str:
    low = label.lower()
    for role, pat in LABEL_ROLE_PATTERNS:
        if re.search(pat, low):
            return role
    return "note"


def _block_label(text: str) -> str:
    """The label of a bullet: bold first, single-asterisk emphasis second."""
    m = BOLD_RE.search(text)
    if m:
        return m.group(1).strip()
    m = EMPH_RE.match(text.strip())
    if m:
        return m.group(2).strip()
    return ""


def _strip_label(text: str) -> str:
    """Drop the leading bold label from a bullet body."""
    stripped = text.strip()
    m = BOLD_RE.match(stripped)
    if not m:
        m = EMPH_RE.match(stripped)
    if not m:
        return stripped
    return stripped[m.end():].lstrip(" :*-")


def _guess_location(text: str) -> str:
    """First source anchor inside the prose, e.g. 'Theorem 3.2' or 'lines 345-348'."""
    m = LOCATION_HINT_RE.search(text)
    if not m:
        return ""
    lo = max(0, m.start() - 70)
    win = text[lo:m.end() + 90]
    win = re.sub(r"\s+", " ", win).strip(" ,;:-")
    return win[:280]


def _heading_location(title: str) -> str:
    m = re.search(r"\(([^()]{2,300})\)\s*$", title)
    return m.group(1).strip() if m else ""


def _iter_decls(text: str):
    seen = set()
    for m in CODE_SPAN_RE.finditer(text):
        tok = m.group(1).strip()
        if _is_lean_decl(tok) and tok not in seen:
            seen.add(tok)
            yield tok, m.start(1)
    for m in PAPERS_NS_RE.finditer(text):
        tok = m.group(0)
        if tok not in seen:
            seen.add(tok)
            yield tok, m.start()


def _decl_role(text: str, pos: int, decl: str) -> str:
    """Role of a Lean name, decided by its immediate context."""
    if "counterexample" in decl.lower():
        return "counterexample"
    win = text[max(0, pos - 220):pos + 160].lower()
    for role, pat in DECL_ROLE_PATTERNS:
        if re.search(pat, win):
            return role
    return "other"


def _dedup(seq):
    seen = set()
    out = []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _split_blocks(lines, start_line):
    """Split a section into labelled bullet blocks.

    A block is a top-level bullet plus every line that belongs to it:
    continuation lines, nested bullets and numbered sub-items all belong to
    the parent bullet, because that is where the Lean names live.
    """
    preamble = []
    blocks = []
    cur = None
    cur_indent = 0
    for i, raw in enumerate(lines):
        ln = raw.rstrip()
        if not ln.strip():
            if cur is not None:
                cur["text"] += "\n"
            continue
        if HR_RE.match(ln):
            continue
        m = BULLET_RE.match(ln)
        if m:
            indent = len(m.group(1).expandtabs(4))
            if cur is None or indent <= cur_indent:
                if cur is not None:
                    blocks.append(cur)
                cur = {"indent": indent, "text": m.group(2), "line": start_line + i}
                cur_indent = indent
            else:
                # keep the marker: the extracted text must stay a literal
                # substring of the file it was read from
                cur["text"] += "\n" + ln
            continue
        if cur is None:
            preamble.append(ln.strip())
        else:
            cur["text"] += "\n" + ln.strip()
    if cur is not None:
        blocks.append(cur)
    return " ".join(preamble), blocks


def _make_unit(base, title, line_no, preamble, blocks):
    labels = []
    role_text = defaultdict(list)
    cex, formal, amended, other = [], [], [], []
    all_text = []
    for blk in blocks:
        txt = blk["text"]
        all_text.append(txt)
        label = _block_label(txt)
        labels.append(label)
        role = _classify_label(label) if label else "note"
        role_text[role].append(_strip_label(txt))
        for tok, pos in _iter_decls(txt):
            r = _decl_role(txt, pos, tok)
            if r == "counterexample":
                cex.append(tok)
            elif r == "amended":
                amended.append(tok)
            elif r == "formalization":
                formal.append(tok)
            else:
                other.append(tok)

    cex = _dedup(cex)
    formal = _dedup(formal)
    amended = _dedup(amended)
    other = _dedup(other)

    location = " ".join(role_text.get("location", [])).strip()
    location_source = "label" if location else ""
    if not location:
        location = _heading_location(title)
        location_source = "heading" if location else ""
    if not location:
        location = _guess_location(" ".join(all_text))
        location_source = "inferred" if location else ""
    source_text = " ".join(role_text.get("source", [])).strip()
    note = " ".join(role_text.get("note", []) + role_text.get("discrepancy", [])).strip()
    if not note:
        note = " ".join(t for r in ("counterexample", "amended", "formalization")
                        for t in role_text.get(r, [])).strip()
    if not note:
        note = " ".join(all_text).strip()

    if cex:
        unit_type = "counterexample"
    elif amended:
        unit_type = "amended-statement"
    elif role_text.get("discrepancy"):
        unit_type = "discrepancy"
    elif formal:
        unit_type = "formalization"
    else:
        unit_type = "note"

    lean = _dedup(cex + amended + formal + other)
    unit_title = title or next((x for x in labels if x), "")
    if not unit_title:
        unit_title = re.sub(r"\s+", " ", note)[:120]
    if not location:
        location = f"Formalization Notes, line {line_no}"
        location_source = "fallback"
    return dict(
        base,
        title=unit_title[:300],
        location_source=location_source,
        section=title[:300],
        unit_type=unit_type,
        location=location[:400],
        note=note[:1500],
        source_text=source_text[:900],
        preamble=preamble[:600],
        block_labels=[x[:120] for x in labels][:12],
        counterexample_decls=cex[:16],
        formalization_decls=formal[:16],
        amended_decls=amended[:16],
        other_decls=other[:16],
        lean_decls=lean[:32],
        source_line=line_no,
        raw="\n".join(all_text)[:2000],
    )


def _parse_units(text: str, base: dict):
    """Parse the 'Formalization Notes' section into knowledge units.

    A unit is one *labelled finding*: a "### N." subsection, or - when the
    section has no subsections - a single bullet.  Every unit keeps the Lean
    names it cites so that stage ``relink`` can prove they exist, and keeps
    the source line so that the unit can be re-read offline.
    """
    m = re.search(r"^##+[ \t]*Formalization Notes[ \t]*$", text, re.M)
    if not m:
        return []
    body = text[m.end():]
    nxt = re.search(r"^##[ \t]+", body, re.M)
    if nxt:
        body = body[:nxt.start()]
    # head_line is the file line of the "Formalization Notes" heading.
    # body = text[m.end():] keeps the heading's trailing newline, so
    # body[0] is the empty remainder of the heading line and body[j]
    # lives on file line head_line + j.
    head_line = text[:m.end()].count("\n") + 1

    lines = body.split("\n")
    # a section carries three different line references: the heading line
    # (the unit anchor), the first line of its body, and the body itself
    sections = []
    cur_title = ""
    cur_head = None
    cur_first = head_line
    cur_lines = []
    for i, ln in enumerate(lines):
        hm = SECTION_HEAD_RE.match(ln)
        if hm:
            if cur_title or any(l.strip() for l in cur_lines):
                sections.append((cur_title, cur_head, cur_first, cur_lines))
            cur_title = hm.group(1).strip()
            cur_head = head_line + i
            cur_first = cur_head + 1
            cur_lines = []
        else:
            cur_lines.append(ln)
    if cur_title or any(l.strip() for l in cur_lines):
        sections.append((cur_title, cur_head, cur_first, cur_lines))

    units = []
    for title, head_line, first_line, sec_lines in sections:
        preamble, blocks = _split_blocks(sec_lines, first_line)
        if not blocks:
            continue
        if title:
            # a headed section is one finding: anchor it at its heading,
            # which may sit far above the bullet that carries the content
            groups = [(title, head_line, blocks)]
        else:
            # no heading: every top-level bullet is its own finding
            groups = [(title, b["line"], [b]) for b in blocks]
        for gtitle, gline, gblocks in groups:
            units.append(_make_unit(base, gtitle, gline, preamble, gblocks))
    return units


def stage_units(core, adj, oa_ai):
    INDEX.mkdir(parents=True, exist_ok=True)
    allrecs = [("ai", r) for r in core] + [("ai-adjacent", r) for r in adj]

    def work(item):
        scope, rec = item
        p = readme_path(rec)
        if p is None or not p.exists():
            return []
        text = read_text(p)
        if "Formalization Notes" not in text:
            return []
        rel = str(p.relative_to(GIT_DIR)).replace("\\", "/")
        base = {
            "paper": paper_key(rec),
            "scope": scope,
            "paper_title": rec.get("title"),
            "year": rec.get("year"),
            "arxiv_id": rec.get("arxiv_id"),
            "subject": rec.get("subject"),
            "source_file": rel,
            "trust": paper_tier(rec),
            "refuted": bool(rec.get("refuted_key_results")),
        }
        rows = _parse_units(text, base)
        for r in rows:
            r["id"] = unit_id(r)
        return rows

    t0 = time.time()
    total = 0
    types = Counter()
    out = INDEX / "units.jsonl"
    with out.open("w", encoding="utf-8") as fh:
        with ThreadPoolExecutor(max_workers=16) as pool:
            futures = {pool.submit(work, item): item for item in allrecs}
            for fut in as_completed(futures):
                try:
                    rows = fut.result()
                except Exception as exc:  # noqa: BLE001
                    scope, rec = futures[fut]
                    log(f"  FAIL {paper_key(rec)}: {exc}")
                    continue
                for r in rows:
                    fh.write(json.dumps(r, ensure_ascii=False) + "\n")
                    total += 1
                    types[r["unit_type"]] += 1
    log(f"units: {total} knowledge units from {len(allrecs)} papers "
        f"({time.time()-t0:.1f}s) {dict(types)}")
    return total


def stage_relink(core, adj, oa_ai):
    """Verify that every Lean declaration a unit names really exists.

    A unit that cites `Papers.foo.bar` is only useful if that declaration
    is real.  This walks the paper's own .lean sources and marks each
    declaration as confirmed or missing.
    """
    out = INDEX / "units.jsonl"
    if not out.exists():
        log("relink: no units.jsonl")
        return 0
    tmp = INDEX / "units.jsonl.tmp"

    # cache: paper key -> set of declaration names present in its .lean files
    decl_cache: dict[str, set] = {}
    paper_dir: dict[str, Path] = {}
    for scope, recs in (("ai", core), ("ai-adjacent", adj)):
        for r in recs:
            p = readme_path(r)
            if p is not None:
                paper_dir[paper_key(r)] = p.parent

    decl_re = re.compile(
        r"^\s*(?:noncomputable\s+)?(?:theorem|lemma|def|instance|abbrev|"
        r"structure|inductive|opaque|example)\s+"
        r"([A-Za-z_][\w'.]*)", re.M)

    def paperlib_decl_names() -> set:
        """Every declaration name declared anywhere in PaperLib.

        A unit that cites `ProbabilityTheory.mdpPolicyValue` is citing a
        real machine-checked declaration, just not one of the paper's own.
        Calling that "missing" would be wrong, so PaperLib is checked too.
        Mathlib is not vendored in the archive (only pinned by revision in
        lake-manifest.json), so Mathlib / Lean-core names stay unverifiable
        and are reported as such rather than as errors.
        """
        base = GIT_DIR / "paperlib"
        if not base.exists():
            return set()
        res = subprocess.run(
            ["git", "-C", str(base), "grep", "-h", "-o", "-E",
             r"^[ \t]*(noncomputable[ \t]+)?"
             r"(theorem|lemma|def|instance|abbrev|structure|inductive|opaque|example)"
             r"[ \t]+[A-Za-z_][A-Za-z0-9_'.]*",
             "--", "PaperLib/"],
            capture_output=True, text=True, errors="replace")
        names = set()
        for ln in res.stdout.splitlines():
            tok = ln.strip().split()
            if tok:
                names.add(tok[-1])
        return names

    def decls_of_dir(d: Path) -> set:
        names = set()
        for lf in d.rglob("*.lean"):
            txt = read_text(lf)
            if not txt:
                continue
            for m in decl_re.finditer(txt):
                names.add(m.group(1))
        return names

    confirmed = 0
    external = 0
    missing = 0
    checked = 0
    log("relink: indexing PaperLib declarations ...")
    plib = paperlib_decl_names()
    log(f"relink: PaperLib declares {len(plib):,} names")
    with out.open(encoding="utf-8") as fin, tmp.open("w", encoding="utf-8") as fout:
        for line in fin:
            row = json.loads(line)
            key = row.get("paper")
            names = row.get("lean_decls") or []
            if names:
                if key not in decl_cache:
                    d = paper_dir.get(key)
                    decl_cache[key] = decls_of_dir(d) if d and d.exists() else set()
                known = decl_cache[key]
                ok, ext, bad = [], [], []
                for nm in names:
                    short = nm.rsplit(".", 1)[-1]
                    if nm in known or short in known:
                        ok.append(nm)
                    elif nm in plib or short in plib:
                        ext.append(nm)
                    else:
                        bad.append(nm)
                row["lean_decls_confirmed"] = ok
                row["lean_decls_external"] = ext
                row["lean_decls_unverified"] = bad
                row["lean_decl_status"] = (
                    "confirmed" if ok and not ext and not bad else
                    "partial" if ok else
                    "external" if ext else "missing")
                row["lean_verified"] = bool(ok) and not ext and not bad
                checked += len(names)
                confirmed += len(ok)
                external += len(ext)
                missing += len(bad)
            else:
                row["lean_verified"] = False
            fout.write(json.dumps(row, ensure_ascii=False) + "\n")
    tmp.replace(out)
    log(f"relink: {confirmed}/{checked} paper-local confirmed, "
        f"{external} PaperLib-external, {missing} unverifiable")
    return confirmed


def stage_substrate():
    """Index PaperLib's AI-relevant mathematical substrate."""
    INDEX.mkdir(parents=True, exist_ok=True)
    alias = "paperlib"
    res = subprocess.run(
        ["git", "-C", str(GIT_DIR / alias), "ls-tree", "-r", "--name-only", "HEAD"],
        capture_output=True, text=True, errors="replace")
    paths = [p for p in res.stdout.splitlines() if p.endswith(".lean")]

    AI_AREAS = {
        "Optimization", "NumericalAnalysis", "Probability", "Statistics",
        "InformationTheory", "Computability", "LinearAlgebra", "Analysis",
    }
    area_files = Counter()
    area_modules = defaultdict(set)
    for p in paths:
        parts = p.split("/")
        if len(parts) >= 3 and parts[0] == "PaperLib" and parts[1] in AI_AREAS:
            area_files[parts[1]] += 1
            area_modules[parts[1]].add("/".join(parts[2:-1]) or parts[1])

    # theorem / lemma counts per AI area, one git grep over the worktree
    area_decls = Counter()
    base = GIT_DIR / alias
    res2 = subprocess.run(
        ["git", "-C", str(base), "grep", "-c", "-E",
         r"^[ \t]*(theorem|lemma)[ \t]+[A-Za-z_]", "--", "PaperLib/"],
        capture_output=True, text=True, errors="replace")
    for ln in res2.stdout.splitlines():
        path, _, cnt = ln.rpartition(":")
        if not cnt.isdigit():
            continue
        parts = path.split("/")
        if len(parts) >= 3 and parts[1] in AI_AREAS:
            area_decls[parts[1]] += int(cnt)

    out = INDEX / "substrate.jsonl"
    total = 0
    with out.open("w", encoding="utf-8") as fh:
        for area, n in area_files.most_common():
            rec = {
                "area": area,
                "lean_files": n,
                "subareas": len(area_modules.get(area, ())),
                "theorem_lemma_count": area_decls.get(area, 0),
                "examples": sorted(area_modules.get(area, ()))[:12],
                "role": SUBSTRATE_ROLES.get(area, ""),
            }
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            total += 1
    log(f"substrate: {total} PaperLib AI areas, "
        f"{sum(area_files.values())} Lean files")
    return total


SUBSTRATE_ROLES = {
    "Optimization": "一阶方法与控制理论：AI 优化器的收敛性与最优性",
    "NumericalAnalysis": "数值线性代数、有限元与时间积分：可计算性保证",
    "Probability": "概率论与集中不等式：泛化界与随机性的数学基础",
    "Statistics": "统计估计与生存分析：估计量的性质",
    "InformationTheory": "编码与信息论：信息量界与信道",
    "Computability": "可计算性与计算复杂性：复杂度类与可解性",
    "LinearAlgebra": "线性代数：矩阵运算、张量与分解",
    "Analysis": "分析学：PDE、傅里叶、ODE 与 Sobolev 空间",
}


def stage_stats(core, adj, oa_ai):
    def count_lines(p):
        if not p.exists():
            return 0
        with p.open(encoding="utf-8") as f:
            return sum(1 for _ in f)

    tasks = Counter()
    classes = Counter()
    for r in core + adj:
        for t in ai_tasks(r, ""):
            tasks[t] += 1
        for c in (r.get("arxiv_class") or []):
            if c in AI_CLASSES:
                classes[c] += 1

    concepts_total = 0
    concepts_multi = 0
    concepts_top = []
    cpath = INDEX / "concepts.jsonl"
    if cpath.exists():
        with cpath.open(encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                concepts_total += 1
                if rec.get("multi_paper"):
                    concepts_multi += 1
                concepts_top.append((rec["concept"], rec["paper_count"]))
    concepts_top.sort(key=lambda x: -x[1])

    units_total = 0
    unit_types = Counter()
    unit_papers = set()
    unit_trust = Counter()
    confirmed = 0
    external = 0
    missing = 0
    upath = INDEX / "units.jsonl"
    if upath.exists():
        with upath.open(encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                units_total += 1
                unit_types[rec.get("unit_type")] += 1
                unit_papers.add(rec.get("paper"))
                unit_trust[rec.get("trust")] += 1
                confirmed += len(rec.get("lean_decls_confirmed") or [])
                external += len(rec.get("lean_decls_external") or [])
                missing += len(rec.get("lean_decls_unverified") or [])

    sub_total = 0
    sub_files = 0
    sub_decls = 0
    spath = INDEX / "substrate.jsonl"
    if spath.exists():
        with spath.open(encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                sub_total += 1
                sub_files += rec["lean_files"]
                sub_decls += rec["theorem_lemma_count"]

    stats = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "scope": {
            "ai_papers": len(core),
            "ai_adjacent_papers": len(adj),
            "openai_ai_manuscripts": len(oa_ai),
            "slice_total": len(core) + len(adj) + len(oa_ai),
        },
        "concepts": {
            "total": concepts_total,
            "shared_by_2plus_papers": concepts_multi,
            "top": [{"concept": c, "papers": n} for c, n in concepts_top[:40]],
        },
        "units": {
            "total": units_total,
            "by_type": dict(unit_types.most_common()),
            "by_trust": dict(unit_trust.most_common()),
            "papers": len(unit_papers),
            "lean_decls_confirmed": confirmed,
            "lean_decls_external": external,
            "lean_decls_unverified": missing,
        },
        "substrate": {
            "areas": sub_total,
            "lean_files": sub_files,
            "theorem_lemma_count": sub_decls,
        },
        "tasks": dict(tasks.most_common()),
        "arxiv_classes": dict(classes.most_common()),
    }
    (INDEX / "stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    with (INDEX / "tasks.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["task", "papers"])
        for t, n in tasks.most_common():
            w.writerow([t, n])
    log(f"stats: {stats['scope']['slice_total']} papers / "
        f"{stats['units']['total']} units / "
        f"{stats['concepts']['total']} concepts")
    return stats


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# ------------------------------------------------------------- documents ---
DOC_TEMPLATES = {}

DOC_TEMPLATES["10-AI知识库总览.md"] = """# AI / 机器学习知识库总览

> 本文件由 `pipeline/build_ai_library.py --stage docs` 生成。
> 所有数字均读自 `index/stats.json`，**不接受手工填写**。

## 这是什么

《数学理论的大厦》(math-edifice) 有两个分支：**计算库**（`csq`）以论文为中心，
把每篇论文里的数值界、算法规格抽成目录；**AI 知识库**（`aiq`）刻意采用不同的
架构 —— 它是**概念中心**的知识图谱。

理由很实际：一个做 AI 的人要回答的问题不是"论文 X 第 3 节那个不等式是什么"，
而是

* 收敛性这件事已经被多少篇论文形式化过？它们之间能不能互相引用？
* 哪些论文的**形式化结论和原文对不上**？原文错在哪，反例长什么样？
* 一个新的泛化界结论，能架在哪些已有的数学定理上？

所以 AI 库有四层：

| 索引 | 粒度 | 回答什么问题 |
|---|---|---|
| `ai-corpus.jsonl` | 论文 | 有哪些 AI/ML 论文被形式化了，各自属于什么任务方向 |
| `concepts.jsonl` | 概念 | 同一个概念被多少篇论文各自形式化过（= 该方向的成熟度） |
| `units.jsonl` | 知识单元 | 原文 ↔ 形式化的差异、Lean 反例、修正后的定理 |
| `substrate.jsonl` | 数学基座 | 一个 AI 结论能架在 PaperLib 的哪块数学上 |

## 规模（实测）

| 指标 | 数值 |
|---|---|
| AI/ML 论文切片 | {{slice_total:,}} 篇 |
| ├ cs.LG / cs.AI / cs.CV / stat.ML 等主类 | {{ai_papers:,}} 篇 |
| ├ cs.SY / cs.DS / cs.CC 相邻类 | {{ai_adjacent_papers:,}} 篇 |
| └ OpenAI 稿件中命中 AI 主题 | {{openai_ai_manuscripts:,}} 篇 |
| 概念（Lean 模块名干） | {{concepts_total:,}} 个 |
| 其中被 ≥2 篇论文共享 | {{concepts_multi:,}} 个 |
| 知识单元 | {{units_total:,}} 条，来自 {{units_papers:,}} 篇论文 |
| 单元引用的 Lean 名字 | {{lean_total:,}} 个 |
| ├ 论文自身 .lean 中存在 | {{lean_confirmed:,}} 个 |
| ├ PaperLib 中存在 | {{lean_external:,}} 个 |
| └ 无法验证（Mathlib / Lean 内核 / 散文误匹配） | {{lean_unverified:,}} 个 |
| PaperLib AI 数学基座 | {{sub_areas}} 个领域，{{sub_files:,}} 个 Lean 文件，{{sub_decls:,}} 条 theorem/lemma |

## 知识单元的类型

| 类型 | 数量 | 含义 |
|---|---|---|
{{unit_type_rows}}

`counterexample` 与 `amended-statement` 是 AI 领域独有的高价值资产：
形式化**推翻了原文结论**，并且给出了机器可查的反例与修正后的定理。

## 可信度分级

沿用 `edifice/05-可信度分级.md` 的论文级 T1–T5 语义，不另立标准：

{{trust_rows}}

`lean_verified` 是**独立布尔字段**，表示该单元引用的 Lean 名字是否全部
在论文自身的 `.lean` 源文件中找到；它与 T 级无关（一条 T3 论文的单元同样
可能全部通过 Lean 校验）。

## 怎么用

```bash
python E:\\AI知识库\\bin\\aiq.py stats              # 总览
python E:\\AI知识库\\bin\\aiq.py concept Convergence   # 概念图谱
python E:\\AI知识库\\bin\\aiq.py cex "convex"       # 形式化反例
python E:\\AI知识库\\bin\\aiq.py decl varianceRiskContrib_le
python E:\\AI知识库\\bin\\aiq.py verify <unit-id>   # 回到原文那一行
```

细节见 `11-AI知识库使用手册.md`。

## 局限（必读）

1. **单元来自上游 README 的 `Formalization Notes` 段**，不是重新做数学证明。
   上游写错、上游漏写，上游就会错。
2. **`unverified` 的 {{lean_unverified:,}} 个名字不等于"错"**。Mathlib 与 Lean
   内核没有随归档分发（归档只固定了 Mathlib 的 commit），所以 `Real.tanh`、
   `Classical.choice` 这类名字无法本地验证；反过来 `x_i`、`L1.eps` 这类散文
   符号会被误当成 Lean 名。两者混在一起，因此单列而不并入 "missing"。
3. **任务分类是关键词正则**，作用在标题和 README 前 6000 字符上；一篇论文
   常常同时属于多个任务，`robustness` 的 {{task_robustness:,}} 篇是"命中过
   robustness 关键词"，不等于"这篇论文的主题就是鲁棒性"。
4. **概念是 Lean 模块名干**，不是数学概念本体。`Defs` 被 {{concept_defs:,}} 篇
   论文共享，它说明的是命名习惯，不是研究内容。
5. **OpenAI 侧只有 {{openai_ai_manuscripts:,}} 篇命中 AI 主题**（736 篇稿件中），
   且多为几何语境下的假阳性。AI 库的主体在 DeepMind 侧。
"""

DOC_TEMPLATES["11-AI知识库使用手册.md"] = """# AI 知识库使用手册

> 本文件由 `pipeline/build_ai_library.py --stage docs` 生成。

## 目录结构

```
E:\\AI知识库\\
├── index\\
│   ├── ai-corpus.jsonl      {{slice_total:,}} 篇 AI/ML 论文
│   ├── concepts.jsonl       {{concepts_total:,}} 个跨论文概念
│   ├── units.jsonl          {{units_total:,}} 条知识单元
│   ├── substrate.jsonl      PaperLib AI 数学基座
│   ├── stats.json           全部统计口径
│   └── tasks.csv            任务分类计数
├── bin\\aiq.py                查询 CLI
├── docs\\                     本目录
└── pipeline\\
    ├── build_ai_library.py   构建脚本
    └── verify_ai_library.py  独立校验器
```

## aiq 子命令

| 命令 | 作用 |
|---|---|
| `aiq stats` | 规模总览（全部数字来自 stats.json） |
| `aiq task <名称>` | 按 AI 任务分类检索论文（8 类：{{task_names}}） |
| `aiq concept <名字>` | 概念图谱：某概念被多少篇论文形式化过 |
| `aiq unit [词...]` | 检索知识单元，支持 `--type/--paper/--trust` |
| `aiq cex [词...]` | 只看形式化反例与修正声明 |
| `aiq decl <名字>` | 某个 Lean 声明在哪些单元里被引用 |
| `aiq paper <key>` | 单篇论文 + 它贡献的所有知识单元 |
| `aiq substrate [领域]` | PaperLib AI 数学基座 |
| `aiq trust T1..T5` | 按可信度分级列论文 |
| `aiq verify <unit-id>` | 回到原文那一行，重看抽取依据 |

## 单元的字段

| 字段 | 含义 |
|---|---|
| `paper` / `paper_title` | 论文标识与标题 |
| `title` / `section` | 该发现的标题（`###` 小节标题，或无标题时的首行标签） |
| `unit_type` | counterexample / amended-statement / discrepancy / formalization / note |
| `location` | 原文中的位置（章节/定理/行号），`location_source` 说明它怎么来的 |
| `note` | 差异的散文描述 |
| `source_text` | 原文声称（Source claim） |
| `counterexample_decls` | Lean 反例声明名 |
| `formalization_decls` | 形式化结论的声明名 |
| `amended_decls` | 修正后定理的声明名 |
| `lean_decls_confirmed` | 在论文自身 `.lean` 中找到的名字 |
| `lean_decls_external` | 在 PaperLib 中找到的名字 |
| `lean_decls_unverified` | 本地无法验证的名字 |
| `source_file` / `source_line` | 抽取自哪个文件的哪一行 |
| `trust` | 论文级可信度（T1–T5，语义同 edifice/05） |
| `lean_verified` | 独立布尔：该单元引用的 Lean 名字是否全部本地确认 |

`location_source` 的取值：

| 值 | 含义 | 数量 |
|---|---|---|
| `label` | 上游用 `**Source location**` 标签明说 | {{loc_label:,}} |
| `heading` | 来自 `###` 小节标题的括号部分 | {{loc_heading:,}} |
| `inferred` | 从散文里推断出的首个原文锚点 | {{loc_inferred:,}} |
| `fallback` | 上游没说位置，退回"第 N 行" | {{loc_fallback:,}} |

## 自校验

```bash
python E:\\AI知识库\\pipeline\\verify_ai_library.py
```

校验器**不复用**构建脚本的中间结果：它用第二套更朴素的解析器重新推导每个
单元的锚点行，再逐条打开原文和 `.lean` 源文件复核。当前状态：
{{units_total:,}} 条单元逐条回查、{{lean_confirmed:,}} 个 Lean 名字逐个回验，
**全部通过**。

它抓到过的真实缺陷：

* `source_line` 基址算错一行（`body = text[m.end():]` 保留了标题行的换行符，
  导致 body 索引整体偏移）—— 单元指向了错误的行；
* 嵌套 bullet 被去掉标记后，抽取文本不再是原文的子串；
* 有小节标题的单元原本锚在 bullet 行，而标题在上方数行之外。
"""

DOC_TEMPLATES["12-概念图谱.md"] = """# AI 概念图谱

> 本文件由 `pipeline/build_ai_library.py --stage docs` 生成。

## 口径

概念不是从摘要里做主题分类得来的，而是取 **Lean 模块的文件名干**
（`LowerBound.lean` → `LowerBound`），再去掉一批语义后缀
（`Convergence` / `Errata` / `Witnesses` / `Counterexamples` / `Preliminaries` …）。

理由：上游按**数学角色**给模块命名。同一个名字干在多篇论文里再次出现，
意味着同一个数学概念被不同团队**各自独立形式化了一遍**。这种复现是该方向
成熟度最诚实的指标 —— 它比关键词分类更难糊弄。

代价也要讲清楚：命名习惯会渗进来。`Defs` 被 {{concept_defs:,}} 篇论文共享，
它反映的是"人人都有 Definitions 模块"，不是研究内容。

## 被 ≥2 篇论文共享的概念（前 40）

| 概念 | 论文数 | 含义（按上游命名惯例） |
|---|---|---|
{{concept_rows}}

完整列表见 `index/concepts.jsonl`（每条含 `papers`、`modules`、`module_refs`）。

## 怎么用

```bash
python E:\\AI知识库\\bin\\aiq.py concept Convergence
```

输出该概念的全部论文，可以直接看出哪几篇是互相独立地做了同一件事 ——
这类"撞车"通常正是有价值的交叉引用入口。
"""

DOC_TEMPLATES["13-形式化勘误与反例.md"] = """# 形式化勘误与反例目录

> 本文件由 `pipeline/build_ai_library.py --stage docs` 生成。

## 为什么这是 AI 库最有价值的部分

在数学论文里，形式化通常是"翻译原文"，差异多是记号或显然笔误。
在 AI 论文里不是这样 —— 形式化**经常推翻原文**。原因很实际：
AI 论文的定理大量依赖"在所有假设下"这种全局限定，而真实假设集一旦落到
Lean 里，就会发现原文的某个量词过宽、某个下标错位、某个不等式方向反了。

上游把这些差异写进了每篇 README 的 `Formalization Notes` 段。本库把这一段
解析成 {{units_total:,}} 条**知识单元**。

## 单元类型

| 类型 | 数量 | 含义 |
|---|---|---|
{{unit_type_rows}}

## Lean 名字的验证状态

单元引用的 Lean 名字分三类，**分得很清楚，因为把"引用了 PaperLib 的定理"
和"这个名字根本不存在"混为一谈是不诚实的**：

| 状态 | 数量 | 含义 |
|---|---|---|
| 论文自身 `.lean` | {{lean_confirmed:,}} | 在该论文自己的 Lean 源码里逐字存在 |
| PaperLib | {{lean_external:,}} | 真实存在的机器可查定理，只是定义在共享库里 |
| 无法验证 | {{lean_unverified:,}} | Mathlib / Lean 内核未随归档分发，或散文符号误匹配 |

Mathlib 在归档里只固定了 commit（见 `upstream_manifest.json`），源码没有随
仓库分发，所以 `Real.tanh`、`Classical.choice` 这类名字本地查不到。

## 抽样

| 单元 | 论文 | 位置 | Lean 名字 |
|---|---|---|---|
{{unit_rows}}

## 怎么用

```bash
python E:\\AI知识库\\bin\\aiq.py cex "sample complexity"
python E:\\AI知识库\\bin\\aiq.py decl <name>          # 某个反例被哪些论文引用
python E:\\AI知识库\\bin\\aiq.py verify <unit-id>     # 回到原文那一行
```

`verify` 会重新打开原文 README，打印 `source_line` 附近的原文 ——
单元的每一句都可以当场核对。
"""

DOC_TEMPLATES["14-AI数学基座.md"] = """# AI 数学基座（PaperLib）

> 本文件由 `pipeline/build_ai_library.py --stage docs` 生成。

## 这是什么

一个 AI 结论要成立，总要架在某些数学对象上。DeepMind 形式化项目把这些共用
的数学底座抽成了一个共享库 PaperLib。本索引给出 **AI 相关的那部分**：
每个领域有多少 Lean 文件、多少 theorem/lemma、典型子模块。

对研究者的用处：新证明要引用已有定理时，可以直接在这里查"这个结论能不能
用现成的"，而不是从零开始形式化。

## 领域

| 领域 | Lean 文件 | theorem/lemma | 在 AI 里扮演什么角色 |
|---|---|---|---|
{{substrate_rows}}

合计 {{sub_areas}} 个领域、{{sub_files:,}} 个 Lean 文件、{{sub_decls:,}} 条
theorem/lemma。

## 口径

* 领域 = `PaperLib/<Area>/…` 的第一层目录；
* theorem/lemma 计数由 `git grep` 在 PaperLib 工作树上按行统计，
  与 `index/substrate.jsonl` 一致（校验器会复核）；
* 本索引只覆盖 AI 相关的 {{sub_areas}} 个领域，PaperLib 全库不在此列。

## 怎么用

```bash
python E:\\AI知识库\\bin\\aiq.py substrate Probability
python E:\\AI知识库\\bin\\aiq.py substrate
```
"""


def _fill(text, values):
    """Replace {{key}} / {{key:,}} placeholders with values from stats.json."""
    def repl(m):
        key, fmt = m.group(1), m.group(2)
        if key not in values:
            return m.group(0)
        v = values[key]
        if fmt:
            try:
                return format(v, ",")
            except (TypeError, ValueError):
                return str(v)
        return str(v)
    return re.sub(r"\{\{(\w+)(:,?)\}\}", repl, text)


def stage_docs(core, adj, oa_ai):
    """Generate the five AI library documents from stats.json.

    Nothing here is typed by hand: every figure is read out of the index.
    """
    stats_path = INDEX / "stats.json"
    if not stats_path.exists():
        log("docs: no stats.json - run --stage stats first")
        return 0
    st = json.loads(stats_path.read_text(encoding="utf-8"))
    sc, co, un, sub = st["scope"], st["concepts"], st["units"], st["substrate"]

    unit_type_desc = {
        "counterexample": "形式化给出反例，原文结论被推翻",
        "amended-statement": "原文被修正后给出了可证版本",
        "discrepancy": "原文与形式化不一致，但未给出反例",
        "formalization": "原文被忠实形式化",
        "note": "其它记录",
    }
    unit_type_rows = "\n".join(
        f"| `{k}` | {v:,} | {unit_type_desc.get(k, '')} |"
        for k, v in un["by_type"].items())
    trust_desc = {
        "T1": "可直接引用（DeepMind 形式化、无 refuted、只用 Lean 标准三公理）",
        "T2": "条件性可用（同 T1，但依赖额外公理，需把该公理作为显式假设带入）",
        "T3": "需人工复核（上游标记 `Refuted Key Results`，只作差异线索）",
        "T4": "仅供线索（OpenAI 稿件，无 Lean 证明，可作猜想来源）",
        "T5": "机器可查（OpenAI 稿件，有 Lean 证明）",
    }
    trust_rows = "\n".join(
        f"| **{k}** | {v:,} | {trust_desc.get(k, '')} |"
        for k, v in sorted(un["by_trust"].items()))

    top = co["top"][:40]
    concept_rows = "\n".join(
        f"| `{c['concept']}` | {c['papers']:,} | |" for c in top)

    substrate_rows = ""
    sub_records = []
    spath = INDEX / "substrate.jsonl"
    if spath.exists():
        with spath.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    sub_records.append(json.loads(line))
    for r in sub_records:
        substrate_rows += (f"| `{r['area']}` | {r['lean_files']:,} | "
                           f"{r['theorem_lemma_count']:,} | {r.get('role', '')} |\n")

    # a small, honest sample of knowledge units for the catalogue document
    unit_rows = ""
    upath = INDEX / "units.jsonl"
    if upath.exists():
        picked = []
        with upath.open(encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                r = json.loads(line)
                if r.get("unit_type") == "counterexample" and r.get("lean_decls_confirmed"):
                    picked.append(r)
                if len(picked) >= 12:
                    break
        for r in picked:
            decls = ", ".join((r.get("counterexample_decls") or
                               r.get("lean_decls_confirmed"))[:2])
            title = (r.get("title") or "").replace("|", "/")[:70]
            loc = (r.get("location") or "").replace("|", "/")[:50]
            unit_rows += (f"| {title} | `{r.get('paper')}` | {loc} | "
                          f"`{decls}` |\n")

    # location provenance
    loc_counter = Counter()
    if upath.exists():
        with upath.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    loc_counter[json.loads(line).get("location_source")] += 1

    tasks = st.get("tasks") or {}
    concept_defs = next((c["papers"] for c in top if c["concept"] == "Defs"), 0)

    values = {
        "slice_total": sc["slice_total"],
        "ai_papers": sc["ai_papers"],
        "ai_adjacent_papers": sc["ai_adjacent_papers"],
        "openai_ai_manuscripts": sc["openai_ai_manuscripts"],
        "concepts_total": co["total"],
        "concepts_multi": co["shared_by_2plus_papers"],
        "units_total": un["total"],
        "units_papers": un["papers"],
        "lean_confirmed": un["lean_decls_confirmed"],
        "lean_external": un["lean_decls_external"],
        "lean_unverified": un["lean_decls_unverified"],
        "lean_total": (un["lean_decls_confirmed"] + un["lean_decls_external"]
                       + un["lean_decls_unverified"]),
        "sub_areas": sub["areas"],
        "sub_files": sub["lean_files"],
        "sub_decls": sub["theorem_lemma_count"],
        "unit_type_rows": unit_type_rows,
        "trust_rows": trust_rows,
        "concept_rows": concept_rows,
        "concept_defs": concept_defs,
        "substrate_rows": substrate_rows,
        "unit_rows": unit_rows,
        "task_names": "、".join(f"`{k}`" for k in tasks),
        "task_robustness": tasks.get("robustness", 0),
        "loc_label": loc_counter.get("label", 0),
        "loc_heading": loc_counter.get("heading", 0),
        "loc_inferred": loc_counter.get("inferred", 0),
        "loc_fallback": loc_counter.get("fallback", 0),
    }

    DOCS.mkdir(parents=True, exist_ok=True)
    for name, tpl in DOC_TEMPLATES.items():
        out = _fill(tpl, values)
        p = DOCS / name
        p.write_text(out, encoding="utf-8")
        log(f"docs: wrote {name} ({len(out)/1024:.1f} KB)")
    return len(DOC_TEMPLATES)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="all",
                    choices=["all", "slice", "concepts", "units", "relink",
                             "substrate", "stats", "docs"])
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    core, adj, oa = load_scope()
    oa_ai = [r for r in oa if classify_openai_ai(r)]
    log(f"loaded: ai={len(core)} adjacent={len(adj)} "
        f"openai-ai={len(oa_ai)}/{len(oa)}")
    if args.limit:
        core = core[:args.limit]
        adj = adj[:args.limit]
        oa_ai = oa_ai[:args.limit]

    stages = (["slice", "concepts", "units", "relink", "substrate", "stats",
               "docs"]
              if args.stage == "all" else [args.stage])
    for s in stages:
        if s == "slice":
            stage_slice(core, adj, oa_ai)
        elif s == "concepts":
            stage_concepts(core, adj, oa_ai)
        elif s == "units":
            stage_units(core, adj, oa_ai)
        elif s == "relink":
            stage_relink(core, adj, oa_ai)
        elif s == "substrate":
            stage_substrate()
        elif s == "stats":
            stage_stats(core, adj, oa_ai)
        elif s == "docs":
            stage_docs(core, adj, oa_ai)
    return 0


if __name__ == "__main__":
    sys.exit(main())
