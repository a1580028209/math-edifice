#!/usr/bin/env python3
"""Assemble the publishable repository: copy index + edifice, write the
upstream manifest, and initialise git."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ARCHIVE = Path(os.environ.get("MATH_EDIFICE_ARCHIVE", r"E:\数学大厦"))
GIT_DIR = ARCHIVE / "raw" / "git"
REPO = Path(__file__).resolve().parent.parent
UPSTREAM_MAP = {
    "paperlib": "google-deepmind/formal-papers",
    "openai-math": "openai/math",
}


def git_out(alias, *args):
    res = subprocess.run(["git", "-C", str(GIT_DIR / alias), *args],
                         capture_output=True, text=True, errors="replace")
    return res.stdout.strip()


def build_manifest():
    out = {}
    for alias_dir in sorted(GIT_DIR.iterdir()):
        alias = alias_dir.name
        if not (alias_dir / ".git").exists():
            continue
        repo = UPSTREAM_MAP.get(alias)
        if repo is None:
            repo = "google-deepmind/" + alias.replace("fp-", "formal-papers-")
        paths = len(git_out(alias, "ls-tree", "-r", "--name-only", "HEAD")
                    .splitlines())
        yaml_n = len([p for p in git_out(alias, "ls-tree", "-r", "--name-only",
                                         "HEAD").splitlines()
                      if p.endswith("formalization.yaml")])
        out[alias] = {
            "upstream_repo": repo,
            "clone_url": f"https://github.com/{repo}.git",
            "web_url": f"https://github.com/{repo}",
            "commit_sha": git_out(alias, "rev-parse", "HEAD"),
            "tree_paths": paths,
            "formalization_yaml_count": yaml_n,
            "retrieved": "2026-12-07",
        }
    return out


def shard_corpus(src: Path, out_dir: Path):
    """Split the 70+ MB corpus into per-year shards plus a gzip bundle.

    A single 73 MB JSONL is awkward on GitHub (poor rendering, heavy clone,
    near the 100 MB file limit). Per-year shards stay browsable; the gzip
    bundle stays a one-shot download.
    """
    import gzip
    out_dir.mkdir(parents=True, exist_ok=True)
    handles: dict[str, object] = {}
    counts: dict[str, int] = {}
    try:
        with gzip.open(out_dir.parent / "corpus.jsonl.gz", "wt",
                       encoding="utf-8", compresslevel=9) as gz:
            for line in src.open(encoding="utf-8"):
                gz.write(line)
                rec = json.loads(line)
                year = str(rec.get("year") or "undated")
                fh = handles.get(year)
                if fh is None:
                    fh = (out_dir / f"part-{year}.jsonl").open(
                        "w", encoding="utf-8")
                    handles[year] = fh
                    counts[year] = 0
                fh.write(line)
                counts[year] += 1
    finally:
        for fh in handles.values():
            fh.close()
    return counts


def main():
    (REPO / "index").mkdir(exist_ok=True)
    (REPO / "edifice").mkdir(exist_ok=True)
    (REPO / "upstream").mkdir(exist_ok=True)

    for name in ("families.jsonl", "stats.json", "subjects.csv"):
        src = ARCHIVE / "index" / name
        if src.exists():
            shutil.copy2(src, REPO / "index" / name)
            print(f"index/{name} <- {(src.stat().st_size)/1e6:.1f} MB")

    corpus_src = ARCHIVE / "index" / "corpus.jsonl"
    if corpus_src.exists():
        counts = shard_corpus(corpus_src, REPO / "index" / "corpus")
        print(f"index/corpus/ <- {len(counts)} shards, "
              f"{sum(counts.values())} records")
        gz = REPO / "index" / "corpus.jsonl.gz"
        print(f"index/corpus.jsonl.gz <- {gz.stat().st_size/1e6:.1f} MB")

    for src in sorted((ARCHIVE / "edifice").glob("*.md")):
        shutil.copy2(src, REPO / "edifice" / src.name)
        print(f"edifice/{src.name} <- {src.stat().st_size/1024:.1f} KB")

    manifest = build_manifest()
    (REPO / "upstream" / "upstream_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"upstream/upstream_manifest.json <- {len(manifest)} repos")
    return 0


if __name__ == "__main__":
    sys.exit(main())
