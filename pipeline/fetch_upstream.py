#!/usr/bin/env python3
"""Harvest the two upstream corpora with git blobless clones + sparse checkout.

Transport rationale (measured on this host):
  * `git clone --depth 1 --filter=blob:none --no-checkout` -> full file tree
    in seconds, because trees are tiny and need no blob transfer.
  * `git sparse-checkout set` then materialises only the metadata blobs we
    actually index (formalization.yaml / README.md / lakefile.toml).
  * codeload tarballs are NOT resumable here (server ignores Range and
    re-streams from byte 0, silently truncating the file), and
    api.github.com is capped at 60 req/h without a token. Both are dead ends.

Usage:
    python fetch_upstream.py --stage trees
    python fetch_upstream.py --stage metadata
    python fetch_upstream.py --stage lean --limit 400
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ARCHIVE = Path(os.environ.get("MATH_EDIFICE_ARCHIVE", r"E:\数学大厦"))
GIT_DIR = ARCHIVE / "raw" / "git"
MANIFEST = ARCHIVE / "raw" / "upstream_manifest.json"

PERIODS = [
    "pre1500", "1500s", "1600s", "1700s", "1800s", "1900s", "1910s",
    "1920s", "1930s", "1940s", "1950s", "1960s", "1970s", "1980s", "1990s",
    "2000", "2001", "2002", "2003", "2004", "2005", "2006", "2007",
    "2008", "2009", "2010", "2011", "2012", "2013", "2014", "2015",
    "2016", "2017", "2018", "2019", "2020", "2021", "2022", "2023",
    "2024", "2025", "2026",
]

REPOS = [
    ("google-deepmind/formal-papers", "paperlib"),
    ("openai/math", "openai-math"),
] + [
    (f"google-deepmind/formal-papers-{p}", f"fp-{p}") for p in PERIODS
]

METADATA_PATTERNS = [
    "formalization.yaml",
    "README.md",
    "lakefile.toml",
    "lake-manifest.json",
    "CONTENTS.md",
    "history.md",
]


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)


def run(cmd, cwd=None, timeout=1800, check=True, stdin=None):
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                         errors="replace", timeout=timeout, input=stdin)
    if check and res.returncode != 0:
        raise RuntimeError(f"{cmd[:3]} failed: {res.stderr.strip()[:300]}")
    return res


def read_sparse_patterns(dest):
    """The sparse-checkout pattern list a clone currently carries."""
    path = dest / ".git" / "info" / "sparse-checkout"
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            out.append(s)
    return out


def count_lean_files(dest):
    """Number of .lean files physically present in the work tree.

    Counts what is on disk, not what the index believes: a sparse
    checkout that pruned the work tree also drops the index entries.
    """
    total = 0
    for root, dirs, files in os.walk(dest):
        dirs[:] = [d for d in dirs if d != ".git"]
        total += sum(1 for f in files if f.endswith(".lean"))
    return total


def tree_paths(alias):
    """Full file list of a cloned repo, straight from the git tree."""
    out = run(["git", "ls-tree", "-r", "--name-only", "HEAD"],
              cwd=GIT_DIR / alias).stdout
    return [p for p in out.splitlines() if p.strip()]


def stage_trees():
    GIT_DIR.mkdir(parents=True, exist_ok=True)
    manifest = {}
    if MANIFEST.exists():
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    for repo, alias in REPOS:
        dest = GIT_DIR / alias
        if (dest / ".git").exists():
            sha = run(["git", "rev-parse", "HEAD"], cwd=dest).stdout.strip()
            manifest.setdefault(alias, {})["sha"] = sha
            log(f"SKIP {alias}")
            continue
        t0 = time.time()
        res = run(["git", "clone", "--depth", "1", "--filter=blob:none",
                   "--no-checkout", "--quiet",
                   f"https://github.com/{repo}.git", str(dest)], check=False)
        if res.returncode != 0:
            log(f"FAIL {alias}: {res.stderr.strip()[:160]}")
            continue
        sha = run(["git", "rev-parse", "HEAD"], cwd=dest).stdout.strip()
        npaths = len(run(["git", "ls-tree", "-r", "--name-only", "HEAD"],
                         cwd=dest).stdout.splitlines())
        log(f"OK   {alias}: {npaths} paths in {time.time()-t0:.1f}s sha={sha[:10]}")
        manifest[alias] = {
            "repo": repo,
            "alias": alias,
            "sha": sha,
            "paths": npaths,
            "cloned_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                            encoding="utf-8")
    log(f"TREES DONE: {len(manifest)} repos")


def stage_metadata():
    """Materialise only metadata blobs via sparse checkout.

    Large repos regularly fail their first checkout (the blob transfer is
    interrupted and git leaves the work tree empty). Retry until the repo
    actually has its formalization.yaml files on disk — otherwise the index
    silently loses thousands of works.
    """
    for repo, alias in REPOS:
        dest = GIT_DIR / alias
        if not (dest / ".git").exists():
            log(f"SKIP {alias} (no tree)")
            continue
        want = len([p for p in tree_paths(alias)
                    if p.endswith("formalization.yaml")])
        got = 0
        for attempt in range(1, 6):
            t0 = time.time()
            run(["git", "sparse-checkout", "init", "--no-cone"], cwd=dest,
                check=False)
            run(["git", "sparse-checkout", "set", "--no-cone",
                 *METADATA_PATTERNS], cwd=dest, check=False)
            res = run(["git", "checkout", "-f", "HEAD"], cwd=dest,
                      check=False, timeout=3600)
            got = sum(1 for _ in dest.rglob("formalization.yaml"))
            log(f"     {alias} attempt {attempt}: exit={res.returncode} "
                f"yaml={got}/{want} {time.time()-t0:.1f}s")
            if got >= want and res.returncode == 0:
                break
            time.sleep(5)
        if got < want:
            log(f"WARN {alias}: only {got}/{want} metadata files landed")


def stage_lean(limit: int, git_dir=None, repos=None):
    """Materialise Lean sources for a bounded number of paper directories.

    Materialisation is cumulative. `git sparse-checkout set` REPLACES the
    pattern list, so the previous implementation cropped every Lean file
    that an earlier run had materialised back down to the current batch:
    on the real archive one run turned 40,124 materialised Lean files into
    400 (the default `--limit`), and because the clones are blobless,
    re-materialising them needs the network again.

    The stage therefore merges the batch into the patterns the clone
    already carries. The upstream clones materialise Lean sources with a
    single `*.lean` wildcard — that wildcard is preserved, and the picked
    paths are only appended when it is absent.

    `git_dir` / `repos` exist so the stage can be driven against a
    throw-away repository; the defaults keep the production behaviour.
    """
    import random
    git_dir = Path(git_dir) if git_dir is not None else GIT_DIR
    if repos is None:
        repos = REPOS
    for repo, alias in repos:
        dest = git_dir / alias
        if not (dest / ".git").exists():
            continue
        paths = run(["git", "ls-tree", "-r", "--name-only", "HEAD"],
                    cwd=dest).stdout.splitlines()
        lean = [p for p in paths if p.endswith(".lean") and "/Papers/" in p]
        if not lean:
            continue
        random.seed(20261207)
        picked = sorted(set(random.sample(lean, min(limit, len(lean)))))
        existing = read_sparse_patterns(dest)
        # A `*.lean` wildcard already covers every Lean source in the
        # tree, so appending the picked paths would only bloat the
        # pattern list (and slow git's per-path matching down).
        batch = [] if "*.lean" in existing else picked
        patterns = []
        seen = set()
        for pat in existing + list(METADATA_PATTERNS) + batch:
            if pat not in seen:
                seen.add(pat)
                patterns.append(pat)
        before = count_lean_files(dest)
        t0 = time.time()
        res = run(["git", "sparse-checkout", "set", "--no-cone", "--stdin"],
                  cwd=dest, check=False,
                  stdin="\n".join(patterns) + "\n")
        run(["git", "checkout", "HEAD"], cwd=dest, check=False, timeout=3600)
        after = count_lean_files(dest)
        # Guard against a silent regression: a re-run must never shrink the
        # materialised set.  `sparse-checkout set` REPLACES the pattern
        # list, so a wrong pattern set prunes the work tree — and because
        # the clones are blobless, re-materialising those files needs the
        # network again.  Fail loudly instead of carrying on.
        if after < before:
            raise RuntimeError(
                f"{alias}: materialised Lean files shrank {before} -> {after} "
                f"(sparse patterns: {patterns})")
        log(f"OK   {alias}: {after} lean files on disk "
            f"(+{after - before}, {len(patterns)} sparse patterns) "
            f"in {time.time()-t0:.1f}s ({res.returncode})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", required=True,
                    choices=["trees", "metadata", "lean"])
    ap.add_argument("--limit", type=int, default=400)
    args = ap.parse_args()
    # stage_lean takes the --limit bound; the other stages take none.
    # Dispatching all three through one dict called it with no argument,
    # which raised TypeError on --stage lean.
    if args.stage == "lean":
        stage_lean(args.limit)
    elif args.stage == "trees":
        stage_trees()
    else:
        stage_metadata()
    return 0


if __name__ == "__main__":
    sys.exit(main())
