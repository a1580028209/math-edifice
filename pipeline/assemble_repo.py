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
CS_LIBRARY_ROOT = Path(os.environ.get("CS_LIBRARY_ROOT", r"E:\计算库"))
AI_LIBRARY_ROOT = Path(os.environ.get("AI_LIBRARY_ROOT", r"E:\AI知识库"))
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


def sync_downstream_docs(archive=None, cs_root=None, ai_root=None):
    """Copy the downstream libraries' documents into the archive's edifice.

    The CS computation library (docs 06-09) and the AI knowledge library
    (docs 10-14) are built in their own trees; `edifice/` is the one place
    where all fifteen documents meet.  Previously the archive only ever saw
    the copies that were made by hand, so every rebuild of a downstream
    library silently left the archive -- and with it the published
    repository -- behind.  Syncing here closes that loop: downstream library
    -> archive -> published repository, in that order.

    The downstream copy always wins: it is the newer, authoritative one.
    """
    archive = Path(archive) if archive is not None else ARCHIVE
    cs_root = Path(cs_root) if cs_root is not None else CS_LIBRARY_ROOT
    ai_root = Path(ai_root) if ai_root is not None else AI_LIBRARY_ROOT
    ed = archive / "edifice"
    ed.mkdir(parents=True, exist_ok=True)
    copied = []
    for root in (cs_root, ai_root):
        docs = root / "docs"
        if not docs.is_dir():
            print(f"downstream docs: {root} has no docs/ -- skipped")
            continue
        for src in sorted(docs.glob("*.md")):
            shutil.copy2(src, ed / src.name)
            copied.append(src.name)
            print(f"edifice/{src.name} <- {src}")
    return copied


def main():
    (REPO / "index").mkdir(exist_ok=True)
    (REPO / "edifice").mkdir(exist_ok=True)
    (REPO / "upstream").mkdir(exist_ok=True)

    # 0. downstream libraries first: their documents are the authoritative
    #    copy of docs 06-14 and must land in the archive before the archive
    #    is published, otherwise the repository keeps shipping stale ones.
    copied = sync_downstream_docs()
    print(f"downstream docs synced: {len(copied)}")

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
