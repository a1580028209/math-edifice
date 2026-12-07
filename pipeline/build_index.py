#!/usr/bin/env python3
"""Build the unified corpus index (v2: line-based parsing + threaded IO).

Fixes over v1:
  * CONTENTS.md is parsed line-by-line instead of with catastrophic
    backtracking regexes (the old `(.+?)` groups over a 650 KB document
    were the bottleneck).
  * YAML/README reads run on a thread pool.
  * Output streams to disk per repo instead of one big final write.
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ARCHIVE = Path(os.environ.get("MATH_EDIFICE_ARCHIVE", r"E:\数学大厦"))
GIT_DIR = ARCHIVE / "raw" / "git"
INDEX = ARCHIVE / "index"

SOURCE_KINDS = ("arxiv", "journals", "books", "other")

ARXIV_MAP = {
    "math.AG": "Algebraic Geometry", "math.AT": "Algebraic Topology",
    "math.AP": "Analysis", "math.CA": "Commutative Algebra",
    "math.CO": "Combinatorics", "math.CT": "Category Theory",
    "math.CV": "Complex Geometry", "math.DG": "Differential Geometry",
    "math.DS": "Discrete Mathematics", "math.FA": "Functional Analysis",
    "math.GM": "General Mathematics", "math.GN": "General Topology",
    "math.GR": "Group Theory", "math.GT": "Geometric Topology",
    "math.HO": "History and Overview", "math.IT": "Information Theory",
    "math.KT": "K-Theory and Homology", "math.LO": "Logic",
    "math.MG": "Metric Geometry", "math.MP": "Mathematical Physics",
    "math.NA": "Numerical Analysis", "math.NT": "Number Theory",
    "math.PR": "Probability", "math.QA": "Quantum Algebra",
    "math.RA": "Rings and Algebras", "math.RT": "Representation Theory",
    "math.SG": "Symplectic Geometry", "math.SP": "Spectral Theory",
    "math.ST": "Statistics", "math-ph": "Mathematical Physics",
    "cs.DM": "Discrete Mathematics", "cs.DS": "Algorithms and Data Structures",
    "cs.CC": "Computational Complexity", "cs.CR": "Cryptography",
    "cs.LG": "Machine Learning", "cs.CL": "Computational Linguistics",
    "cs.IT": "Information Theory", "cs.SE": "Software Engineering",
    "cs.SI": "Social and Behavioral Sciences",
    "quant-ph": "Quantum Physics", "physics.comp-ph": "Computational Physics",
    "stat.ML": "Statistics", "eess.SP": "Signal Processing",
    "q-bio.NC": "Neural and Cognitive Science",
}
FALLBACK_SUBJECT = "Unclassified"

# arXiv archive-level fallback, used when classification.arxiv is empty
ARCHIVE_MAP = {
    "math": "Mathematics (unclassified)", "cs": "Computer Science",
    "quant-ph": "Quantum Physics", "stat": "Statistics",
    "physics": "Physics", "math-ph": "Mathematical Physics",
    "cond-mat": "Condensed Matter", "eess": "Signal Processing",
    "q-bio": "Quantitative Biology", "econ": "Economics",
    "hep-th": "High Energy Physics", "nlin": "Nonlinear Sciences",
    "chao-dyn": "Chaotic Dynamics", "dg-ga": "Differential Geometry",
    "cmp-lg": "Computational Linguistics", "alg-geom": "Algebraic Geometry",
    "funct-an": "Functional Analysis", "q-alg": "Quantum Algebra",
    "ao-sci": "Atmospheric-Oceanic Sciences", "plasm-ph": "Plasma Physics",
    "adap-org": "Adaptation and Self-Organizing Systems",
    "mtrl-th": "Materials Theory", "atom-ph": "Atomic and Optical Physics",
}

# keyword fallback for old-style arXiv ids (0704.1234) that carry no archive
KEYWORD_SUBJECT = [
    ("Number Theory", ("number theor", "prime", "congruence", "zeta",
                       "diophant", "lattice", "modular form", "galois",
                       "divisor", "quadratic form", "p-adic")),
    ("Algebraic Geometry", ("algebraic geometr", "scheme", "variet",
                            "algebraic cycle", "intersection theory",
                            "moduli", "birational", "k3 surface",
                            "chow group", "cohomology ring")),
    ("Algebraic Topology", ("homotop", "homology", "cohomology", "topolog",
                            "fibration", "spectrum", "cobordism")),
    ("Analysis", ("pde", "partial differential", "sobolev", "operator",
                  "elliptic", "hyperbolic", "spectral", "functional analysis",
                  "fourier", "distribution", "hamiltonian", "dynamical system")),
    ("Probability and Statistics", ("probability", "random walk", "martingale",
                                    "markov chain", "statistic", "gaussian",
                                    "concentration", "estimation", "spin glass")),
    ("Combinatorics", ("graph theor", "extremal combin", "hypergraph",
                       "matroid", "design", "tiling", "permutation",
                       "partition", "matching", "set system", "ramsey")),
    ("Geometry", ("geometry", "geometr", "curvature", "manifold",
                  "metric space", "differential form", "symplectic",
                  "riemannian", "moduli space")),
    ("Optimization and Algorithms", ("algorithm", "complexity", "optimiz",
                                     "linear program", "combinatorial",
                                     "approximation", "np-hard", "flow",
                                     "polynomial time", "lower bound")),
    ("Logic and Foundations", ("logic", "set theor", "proof theor",
                               "constructiv", "foundations", "model theory",
                               "recursion theory", "computability")),
    ("Machine Learning", ("neural", "learning", "gradient", "training",
                          "backpropagation", "reinforcement", "transformer")),
    ("Mathematical Physics", ("quantum mechanic", "field theor", "lattice gauge",
                               "relativ", "hamiltonian", "spin model",
                               "statistical mechanic", "topological order")),
]


def infer_subject(arxiv_class, arxiv_id, title, source_kind):
    """Three-tier subject inference: declared class > arXiv archive > keyword."""
    for c in arxiv_class or []:
        if c in ARXIV_MAP:
            return ARXIV_MAP[c], "declared"
    aid = (arxiv_id or "")
    prefix = aid.split("/")[0] if "/" in aid else ""
    if prefix in ARCHIVE_MAP:
        return ARCHIVE_MAP[prefix], "archive"
    blob = (title or "").lower()
    for subject, words in KEYWORD_SUBJECT:
        for w in words:
            if w in blob:
                return subject, "keyword"
    if source_kind == "journals":
        return "Journal Literature (unclassified)", "kind"
    return FALLBACK_SUBJECT, "none"


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def git(alias, *args):
    import subprocess
    res = subprocess.run(["git", "-C", str(GIT_DIR / alias), *args],
                         capture_output=True, text=True, errors="replace")
    return res.stdout


def tree_paths(alias, suffix=None):
    out = git(alias, "ls-tree", "-r", "--name-only", "HEAD")
    paths = [p for p in out.splitlines() if p.strip()]
    if suffix:
        paths = [p for p in paths if p.endswith(suffix)]
    return paths


def year_from_alias(alias):
    m = re.search(r"fp-(\d{4})", alias)
    return int(m.group(1)) if m else None


TABLE_HINT_A = ("module", "file", "section", "result", "source", "item")
TABLE_HINT_B = ("declaration", "contents", "summary", "formalized", "lemma",
                "theorem", "statement", "coverage", "correspondence")

# The shape of a Lean declaration name: dot-separated segments, each starting
# with a letter or an underscore and continuing with letters, digits, `_`,
# `'` (prime), `!` or `?`.
#
# The pattern is Unicode-aware on purpose.  Lean accepts Greek letters and
# subscripts, and this corpus really contains such names (`K₀_nonneg`,
# `biInfΩ`, `array_set!_getElem!_eq`, `getElem?_pair_F1_struct`).  Measured
# against 137,769 declaration names harvested from the 480,611 Lean files in
# the archive, an ASCII-only pattern rejects 869 of them — real Lean names
# that would silently vanish from the index.
LEAN_IDENT_RE = re.compile(r"^[^\W\d][\w'!?]*(\.[^\W\d][\w'!?]*)*$", re.UNICODE)

# File extensions that show up in the upstream tables.  They are matched
# case-sensitively on purpose: `main.tex` is a file, `pY` is a Lean name.
FILE_SUFFIXES = {"lean", "md", "markdown", "tex", "toml", "yaml", "yml",
                  "json", "csv", "py", "txt", "pdf", "rst", "html", "xml",
                  "bib", "v1", "v2", "v3"}


def is_lean_declaration(token: str) -> bool:
    """True when `token` names a Lean declaration.

    Three guards on top of the shape test:

    * a token containing `/` is a path, not a name;
    * a token whose last segment is a known file extension is a source file,
      not a name.  Without this guard `Defs.lean` and `main.tex` pass the
      shape test, because `.lean` / `.tex` happen to be well-formed
      dot-separated pairs of identifiers — and the upstream READMEs use
      104,308 file names as module references and 3,962 more inside the
      declaration column;
    * `Papers.<namespace>` with a single dot is the paper's Lean namespace
      root, i.e. a module, not a declaration.
    """
    if "/" in token:
        return False
    segs = token.split(".")
    if segs[-1] in FILE_SUFFIXES:
        return False
    if len(segs) == 2 and segs[0] == "Papers":
        return False
    return bool(LEAN_IDENT_RE.match(token))


def parse_readme(text):
    """Extract the formalisation table (paper item -> module -> declarations)
    and the overview bullet list from a paper README.

    The 'Modules & Formalized Results' table is the bridge between informal
    mathematics and the Lean statements, which is what makes a per-paper
    theorem chain possible for the whole corpus instead of a sample.
    README table headers vary a lot across papers, so the header is detected
    by vocabulary rather than by an exact column layout.

    The table cell of a paper section carries backticked *source references*
    (`main.tex:166-226`, `(c1)`, `20`, `Θ'`), not declarations.  They used to
    be pooled with the Lean names, so the published "declaration mapping"
    count was inflated by ~20%.  They are now split off into `source_refs`
    and kept verbatim, so no information is lost.
    """
    modules, decls, source_refs, overview = [], [], [], []
    in_table = False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("|"):
            cells = [c.strip() for c in s.strip("|").split("|")]
            if len(cells) < 2:
                continue
            joined = " ".join(cells).lower()
            if not in_table:
                if (any(h in joined for h in TABLE_HINT_A)
                        and any(h in joined for h in TABLE_HINT_B)):
                    in_table = True
                continue
            if all(set(c) <= set("-: ") for c in cells if c):
                continue
            tokens = re.findall(r"`([^`]+)`", s)
            row_mod = None
            row_rest = []
            for t in tokens:
                if (t.endswith(".lean") or "/" in t or t.startswith("Papers.")) \
                        and row_mod is None:
                    row_mod = t
                    continue
                row_rest.append(t)
            if row_mod:
                modules.append(row_mod)
            for t in row_rest:
                if is_lean_declaration(t):
                    decls.append(t)
                else:
                    source_refs.append(t)
            continue
        in_table = False
        m = re.match(r"^\d+\.\s+\*\*(.+?)\*\*", s)
        if m:
            overview.append(m.group(1).strip())
    return modules, decls, source_refs, overview


def read_one(rel, alias):
    """Parse one formalization.yaml into a flat record."""
    repo_dir = GIT_DIR / alias
    ypath = repo_dir / rel
    try:
        data = yaml.safe_load(ypath.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:  # noqa: BLE001
        return None
    if not isinstance(data, dict):
        return None
    src = (data.get("sources") or [{}])[0] or {}
    proj = data.get("project") or {}
    cls = (data.get("classification") or {}).get("arxiv") or []
    status = data.get("status") or {}
    review = data.get("review") or {}
    models = []
    for m in (data.get("automation") or {}).get("methods") or []:
        models.extend(m.get("models") or [])

    rel_dir = rel.rsplit("/", 1)[0] if "/" in rel else ""
    parts = rel_dir.split("/")
    bucket_year = year_from_alias(alias)
    if len(parts) >= 3 and parts[0].isdigit():
        year, kind, ident = int(parts[0]), parts[1], parts[2]
    elif len(parts) >= 2:
        kind, ident = parts[0], parts[1]
        year = src.get("year") or bucket_year
    else:
        kind, ident, year = "other", parts[-1], src.get("year") or bucket_year

    refuted = False
    notes_head = ""
    modules = []
    decls = []
    source_refs = []
    overview = []
    readme = ypath.parent / "README.md"
    if readme.exists():
        text = readme.read_text(encoding="utf-8", errors="replace")
        refuted = "Refuted Key Results" in text
        head = [h.strip("# ").strip() for h in text.strip().splitlines()[:6]]
        notes_head = " / ".join(h for h in head if h)[:400]
        modules, decls, source_refs, overview = parse_readme(text)

    paperlib_rev = ""
    lakefile = ypath.parent / "lakefile.toml"
    if lakefile.exists():
        m = re.search(r'rev\s*=\s*"([^"]+)"',
                      lakefile.read_text(encoding="utf-8", errors="replace"))
        if m:
            paperlib_rev = m.group(1)

    subject, subject_src = infer_subject(
        cls, src.get("arxiv"), src.get("title") or proj.get("description") or "",
        kind)

    return {
        "corpus": "deepmind-formal-papers",
        "repo_alias": alias,
        "rel_path": rel_dir,
        "title": src.get("title") or proj.get("description") or "",
        "authors": src.get("authors") or [],
        "year": year,
        "source_kind": kind,
        "source_id": ident,
        "arxiv_id": src.get("arxiv"),
        "arxiv_version": src.get("arxiv_version"),
        "arxiv_class": cls,
        "subject": subject,
        "subject_source": subject_src,
        "license": src.get("license"),
        "author_endorsement": src.get("author_endorsement"),
        "review_status": review.get("status"),
        "models": models,
        "axioms": status.get("axioms") or [],
        "sorry_count": status.get("sorry_count"),
        "sorry_in_definitions": status.get("sorry_in_definitions"),
        "paperlib_rev": paperlib_rev,
        "refuted_key_results": refuted,
        "notes_head": notes_head,
        "modules": modules,
        "declarations": decls,
        "source_refs": source_refs,
        "overview": overview,
        "decl_count": len(decls),
        "upstream": "https://github.com/google-deepmind/"
                     + alias.replace("fp-", "formal-papers-"),
    }


def parse_openai():
    """Line-based parse of CONTENTS.md + formalization.yaml + preprint notes."""
    repo_dir = GIT_DIR / "openai-math"
    families = []
    manuscripts = []
    contents = repo_dir / "CONTENTS.md"
    if contents.exists():
        lines = contents.read_text(encoding="utf-8", errors="replace").splitlines()
        cur_family = None
        cur_ms = None
        fam_meta = {}
        ms_meta = {}
        order = []
        ms_order = []
        for line in lines:
            s = line.strip()
            if not s:
                continue
            m = re.match(r"^(?:<a name=\"family-\d+\"></a>)?\*\*(\d{3})\.\s*(.+?)\*\*\s*(.*)$", s)
            if m and m.group(1).isdigit():
                cur_family = m.group(1)
                fam_meta[cur_family] = {"title": m.group(2).strip(),
                                        "desc": m.group(3).strip()}
                order.append(cur_family)
                cur_ms = None
                continue
            m = re.match(r"^&emsp;\[(.+?)\]\((preprints/.+?\.pdf)\)", s)
            if m:
                cur_ms = (cur_family, m.group(1).strip(), m.group(2).strip())
                ms_order.append(cur_ms)
                ms_meta[cur_ms] = {"abstract": ""}
                continue
            if cur_ms and not s.startswith(("&emsp;", "**", "<", "-", "*")) \
                    and not s.startswith("&emsp;"):
                if not ms_meta[cur_ms]["abstract"]:
                    ms_meta[cur_ms]["abstract"] = s
        for fam in order:
            meta = fam_meta[fam]
            members = [x for x in ms_order if x[0] == fam]
            families.append({
                "family": fam,
                "title": meta["title"],
                "description": meta["desc"],
                "manuscript_count": len(members),
                "manuscripts": [
                    {"title": t, "pdf": p, "abstract": ms_meta[(f, t, p)]["abstract"]}
                    for f, t, p in members],
            })
        for fam, title, pdf in ms_order:
            manuscripts.append({
                "corpus": "openai-math",
                "family": fam,
                "family_title": fam_meta[fam]["title"],
                "title": title,
                "pdf": pdf,
                "abstract": ms_meta[(fam, title, pdf)]["abstract"],
                "slug": pdf.split("/")[1] if "/" in pdf else "",
            })

    formalized = set()
    fyaml = repo_dir / "lean" / "formalization.yaml"
    if fyaml.exists():
        data = yaml.safe_load(fyaml.read_text(encoding="utf-8", errors="replace"))
        for s in (data or {}).get("sources") or []:
            ident = s.get("id") or ""
            if ident.startswith("../preprints/"):
                formalized.add(ident.split("/")[2])

    notes = {}
    for rd in (repo_dir / "preprints").glob("*/README.md"):
        notes[rd.parent.name] = " ".join(
            rd.read_text(encoding="utf-8", errors="replace").split())[:600]

    for rec in manuscripts:
        rec["lean_formalized"] = rec["slug"] in formalized
        rec["note"] = notes.get(rec["slug"], "")
        rec["withdrawn"] = bool(re.search(r"\bwithdraw", rec["note"], re.I))
    return families, manuscripts


def scan_openai_upstream_state(repo_dir):
    """Count upstream withdrawal notices and version notes.

    The upstream `preprints/` tree keeps withdrawn and superseded
    manuscripts on disk — upstream `history.md` states this explicitly:
    "For any withdrawn papers, their README files explain the gap and link
    to the retracted manuscript. For any updated papers, previously
    published editions remain accessible through the version notes in their
    README."

    Those two counts are therefore a property of the upstream repository,
    not of the current catalogue: `CONTENTS.md` only lists the live
    manuscripts, so a withdrawn paper never shows up in `corpus.jsonl` and
    `rec["withdrawn"]` stays False for the whole catalogue. Counting them
    from the per-paper README is the only way to keep the published
    numbers traceable to a file.

    * withdrawn — README whose head carries a "Withdrawal notice".
    * revised  — README carrying a "## Version note" section.
    """
    withdrawn = 0
    revised = 0
    pre = repo_dir / "preprints"
    if not pre.exists():
        return {"upstream_withdrawn": 0, "upstream_revised": 0}
    for rd in pre.glob("*/README.md"):
        try:
            text = rd.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if re.search(r"withdrawal notice", text[:400], re.I):
            withdrawn += 1
        elif re.search(r"^##\s*version note", text, re.I | re.M):
            revised += 1
    return {"upstream_withdrawn": withdrawn, "upstream_revised": revised}


def parse_paperlib(alias="paperlib"):
    repo_dir = GIT_DIR / alias
    areas = defaultdict(lambda: {"files": 0})
    decls = Counter()
    lean_paths = [p for p in tree_paths(alias, ".lean")
                  if p.startswith("PaperLib/")]
    for rel in lean_paths:
        parts = rel.split("/")
        areas[parts[1] if len(parts) > 2 else "Root"]["files"] += 1
    materialized = 0
    for rel in lean_paths:
        p = repo_dir / rel
        if not p.exists():
            continue
        materialized += 1
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in re.finditer(r"^\s*(theorem|lemma)\s+([A-Za-z_][\w'.]*)",
                             text, re.M):
            decls[m.group(1)] += 1
    return {"areas": {a: v for a, v in sorted(areas.items())},
            "lean_files_total": len(lean_paths),
            "lean_files_materialized": materialized,
            "declaration_counts": dict(decls)}


def main():
    INDEX.mkdir(parents=True, exist_ok=True)
    corpus_path = INDEX / "corpus.jsonl"
    dm_all = []
    with corpus_path.open("w", encoding="utf-8") as out:
        for alias_dir in sorted(GIT_DIR.iterdir()):
            alias = alias_dir.name
            if alias in ("openai-math", "paperlib"):
                continue
            rels = tree_paths(alias, "formalization.yaml")
            if not rels:
                continue
            t0 = time.time()
            with ThreadPoolExecutor(max_workers=16) as pool:
                recs = list(pool.map(lambda r: read_one(r, alias), rels))
            recs = [r for r in recs if r]
            for r in recs:
                out.write(json.dumps(r, ensure_ascii=False) + "\n")
            dm_all.extend(recs)
            log(f"{alias}: {len(recs)} works ({time.time()-t0:.1f}s)")

        families, oa = parse_openai()
        log(f"openai-math: {len(families)} families / {len(oa)} manuscripts")
        oa_state = scan_openai_upstream_state(GIT_DIR / "openai-math")
        log(f"openai upstream state: {oa_state['upstream_withdrawn']} withdrawn"
            f" / {oa_state['upstream_revised']} revised")
        for r in oa:
            out.write(json.dumps(r, ensure_ascii=False) + "\n")

    with (INDEX / "families.jsonl").open("w", encoding="utf-8") as fh:
        for rec in families:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    log("scanning PaperLib ...")
    pl = parse_paperlib()
    log(f"paperlib: {pl['lean_files_total']} lean files, "
        f"{pl['lean_files_materialized']} materialised")

    subjects = Counter(c.get("subject") or FALLBACK_SUBJECT for c in dm_all)
    years = Counter(c.get("year") for c in dm_all)
    axioms = Counter()
    for c in dm_all:
        for a in c.get("axioms") or []:
            axioms[a] += 1
    stats = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "deepmind": {
            "works": len(dm_all),
            "declarations_total": sum(c.get("decl_count", 0) for c in dm_all),
            "source_refs_total": sum(len(c.get("source_refs") or [])
                                     for c in dm_all),
            "refuted_key_results": sum(1 for c in dm_all
                                       if c.get("refuted_key_results")),
            "with_extra_axioms": sum(
                1 for c in dm_all
                if set(c.get("axioms") or []) - {"propext", "Classical.choice",
                                                "Quot.sound"}),
            "by_subject": dict(subjects.most_common()),
            "by_year": {str(k): v for k, v in sorted(
                years.items(), key=lambda x: (x[0] is None, x[0]))},
            "axiom_frequency": dict(axioms.most_common()),
        },
        "openai": {
            "manuscripts": len(oa),
            "families": len(families),
            "lean_formalized": sum(1 for c in oa if c.get("lean_formalized")),
            # Manuscripts in the live catalogue that carry a withdrawal
            # marker. Upstream withdraws papers by pulling them out of
            # CONTENTS.md, so this stays 0 for the current catalogue —
            # `upstream_withdrawn` / `upstream_revised` below count the
            # upstream repository's own withdrawal notices and version
            # notes, which is where the real numbers live.
            "catalogue_withdrawn": sum(1 for c in oa if c.get("withdrawn")),
            **oa_state,
        },
        "paperlib": pl,
    }
    (INDEX / "stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    with (INDEX / "subjects.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["subject", "formalized_works"])
        for s, c in subjects.most_common():
            w.writerow([s, c])
    log(f"wrote {len(dm_all) + len(oa)} corpus records, {len(families)} families")
    return 0


if __name__ == "__main__":
    sys.exit(main())
