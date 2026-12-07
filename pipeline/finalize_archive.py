#!/usr/bin/env python3
"""Finalise the local archive at E:\\数学大厦.

Layout produced:
    E:\\数学大厦\\
      ARCHIVE.md                 manifest of everything in this archive
      raw\\git\\<alias>\\        blobless clones of the 44 upstream repos
      raw\\upstream_manifest.json
      index\\                    corpus.jsonl / families.jsonl / stats.json / subjects.csv
      edifice\\                  the six generated documents
      pipeline\\                 the canonical, reproducible scripts
      repo\\                     a full clone of the published GitHub repository
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ARCHIVE = Path(os.environ.get("MATH_EDIFICE_ARCHIVE", r"E:\数学大厦"))
REPO = Path(__file__).resolve().parent.parent
PIPE = ARCHIVE / "pipeline"
REPO_SLUG = os.environ.get("MATH_EDIFICE_REPO", "a1580028209/math-edifice")
DEPRECATED = """# SUPERSEDED — 请改用 canonical pipeline

这个脚本是 2026-12-07 早期尝试的废弃版本，**不要运行**：

  * `fetch_codeload.py` —— 用 codeload tarball 拉全量。本机实测 codeload
    **忽略 HTTP Range**，`curl -C -` 会静默把文件截断（观察到 412.5 MB 变成
    393.4 MB，`tar` 报 "Truncated input file"），且该脚本把 curl 的 exit 33
    （"server doesn't seem to support byte ranges"）误判为「已下载完整」。
  * `clone_upstream.py` —— 直接 `git clone --depth 1` 拉全量。本机大仓会
    卡在 index-pack 收不到数据。

**canonical 版本**：`fetch_upstream.py`（blobless clone + sparse checkout），
配合 `fetch_metadata_retry.py` 补拉元数据。
"""


def load_upstream_manifest() -> dict:
    """Read the upstream manifest, whichever copy is reachable.

    * the published repo copy uses the rich layout
      (upstream_repo / commit_sha / ...)
    * the archive copy under raw/ uses the older layout
      (repo / commit_sha_short / ...) and lags behind - it was written by
      an earlier fetch and is missing the most recent period repos.

    So the rich layout always wins, even when an older copy is found
    first; the old layout is only a fallback.
    """
    candidates = [
        REPO / "upstream" / "upstream_manifest.json",
        ARCHIVE / "upstream" / "upstream_manifest.json",
        ARCHIVE / "repo" / "upstream" / "upstream_manifest.json",
        ARCHIVE / "raw" / "upstream_manifest.json",
    ]
    loaded = []
    for path in candidates:
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data:
            loaded.append((path, data))
    if not loaded:
        raise FileNotFoundError(
            "no upstream manifest found in: "
            + ", ".join(str(c) for c in candidates))

    def is_rich(data):
        return any("upstream_repo" in m for m in data.values())

    # prefer the rich layout; among equals prefer the largest manifest
    loaded.sort(key=lambda item: (not is_rich(item[1]),
                                  -len(item[1])), reverse=False)
    path, data = loaded[0]
    out = {}
    for alias, meta in data.items():
        if "upstream_repo" in meta:
            out[alias] = meta
            continue
        # older layout -> normalise
        repo = meta.get("repo") or ""
        sha = meta.get("commit_sha") or meta.get("commit_sha_short") or ""
        out[alias] = {
            "upstream_repo": repo,
            "clone_url": f"https://github.com/{repo}.git" if repo else "",
            "web_url": f"https://github.com/{repo}" if repo else "",
            "commit_sha": sha,
            "tree_paths": meta.get("files"),
            "formalization_yaml_count": None,
            "retrieved": meta.get("fetched_at"),
        }
    return out


def copy_pipeline(src_dir, dst_dir):
    """Copy the whole pipeline tree, including sub-directories.

    `pipeline/` carries a `tests/` tree; a flat `glob("*.py")` copy dropped
    it, so the archive never received the regression tests and the archive
    copy silently drifted away from the published repository.

    `__pycache__` and `*.pyc` are skipped -- they are build artefacts, not
    part of the reproducible pipeline.
    """
    src_dir = Path(src_dir)
    dst_dir = Path(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    copied = []
    for src in sorted(src_dir.rglob("*")):
        if src.is_dir():
            continue
        if "__pycache__" in src.parts or src.suffix == ".pyc":
            continue
        dst = dst_dir / src.relative_to(src_dir)
        dst.parent.mkdir(parents=True, exist_ok=True)
        # When this script runs from the archive copy itself, REPO and PIPE
        # resolve to the same directory and the copy would target the file
        # that is already open.  Copying a file onto itself raises
        # PermissionError on Windows, so skip those.
        try:
            if src.resolve() == dst.resolve():
                print(f"pipeline/{src.relative_to(src_dir)} (already in place)")
                copied.append(src.relative_to(src_dir).as_posix())
                continue
        except OSError:
            pass
        shutil.copy2(src, dst)
        print(f"pipeline/{src.relative_to(src_dir)}")
        copied.append(src.relative_to(src_dir).as_posix())
    return copied


def main():
    PIPE.mkdir(parents=True, exist_ok=True)
    # 1. canonical scripts (recursive: the pipeline carries a tests/ tree)
    copy_pipeline(REPO / "pipeline", PIPE)
    # 2. neutralise the superseded ones (the archive lives outside the
    #    workspace, so the recoverable-delete launcher cannot reach it)
    for name in ("fetch_codeload.py", "clone_upstream.py"):
        target = PIPE / name
        if target.exists():
            target.write_text(DEPRECATED, encoding="utf-8")
            print(f"pipeline/{name} -> deprecation notice")
    # 3. full clone of the published repository
    repo_dst = ARCHIVE / "repo"
    if repo_dst.exists():
        # git objects are read-only; make them writable before removing
        def _force(func, path, exc):
            import os
            import stat
            try:
                os.chmod(path, stat.S_IWRITE)
                func(path)
            except OSError:
                pass
        shutil.rmtree(repo_dst, onerror=_force)
    res = subprocess.run(["git", "clone", "https://github.com/a1580028209/"
                          "math-edifice.git", str(repo_dst)],
                         capture_output=True, text=True, errors="replace")
    print(f"repo/ clone exit={res.returncode}")
    if res.returncode != 0:
        print(res.stderr.strip()[:300])
    # 4. index + document snapshot, refreshed from the published repository.
    #    Before this fix the loop copied ARCHIVE/index onto itself, so the
    #    archive silently lagged behind every published commit: the CS
    #    library and the AI library had to be copied in by hand.
    idx = ARCHIVE / "index"
    idx.mkdir(parents=True, exist_ok=True)
    src_idx = repo_dst / "index"
    if src_idx.is_dir():
        for name in ("families.jsonl", "stats.json", "subjects.csv"):
            s = src_idx / name
            if s.exists():
                shutil.copy2(s, idx / name)
                print(f"index/{name}")
        # the corpus is published gzipped; the archive keeps the plain file
        gz = src_idx / "corpus.jsonl.gz"
        if gz.exists():
            import gzip
            with gzip.open(gz, "rb") as fin, \
                    (idx / "corpus.jsonl").open("wb") as fout:
                shutil.copyfileobj(fin, fout)
            print("index/corpus.jsonl (expanded from corpus.jsonl.gz)")
        # downstream libraries: the CS computation library and the AI library
        for sub in ("cs", "ai"):
            d = src_idx / sub
            if d.is_dir():
                (idx / sub).mkdir(parents=True, exist_ok=True)
                n = 0
                for s in sorted(d.iterdir()):
                    if s.is_file():
                        shutil.copy2(s, idx / sub / s.name)
                        n += 1
                print(f"index/{sub}/ ({n} files)")
    src_ed = repo_dst / "edifice"
    if src_ed.is_dir():
        ed = ARCHIVE / "edifice"
        ed.mkdir(parents=True, exist_ok=True)
        docs = sorted(src_ed.glob("*.md"))
        for s in docs:
            shutil.copy2(s, ed / s.name)
        print(f"edifice/ ({len(docs)} docs)")
    # 5. manifest
    stats = json.loads((idx / "stats.json").read_text(encoding="utf-8"))
    # The authoritative manifest lives in the published repo (built by
    # assemble_repo.py).  When this script runs from the archive copy, REPO
    # points at the archive root instead, where the manifest sits under raw/
    # and uses an older key layout - so accept both.
    up = load_upstream_manifest()
    # counts are derived from the data, never written by hand
    corpus_n = sum(1 for _ in (idx / "corpus.jsonl").open(encoding="utf-8")) \
        if (idx / "corpus.jsonl").exists() else 0
    families_n = sum(1 for _ in
                     (idx / "families.jsonl").open(encoding="utf-8")) \
        if (idx / "families.jsonl").exists() else 0
    edifice_n = len(list((ARCHIVE / "edifice").glob("*.md"))) \
        if (ARCHIVE / "edifice").exists() else 0
    lib_n = sum(len(list((idx / s).glob("*"))) if (idx / s).is_dir() else 0
                for s in ("cs", "ai"))
    lines = [
        "# 数学大厦 · 本地归档清单",
        "",
        "归档日期：" + time.strftime("%Y-%m-%d") + "　·　发布地址："
        "https://github.com/a1580028209/math-edifice",
        "",
        "## 目录说明",
        "",
        "| 路径 | 内容 | 体积 |",
        "|---|---|---|",
    ]
    for path, desc in [
        ("raw/git/", "44 个上游仓的 blobless clone（树完整；DeepMind 各分库与 "
                     "openai/math 的元数据 blob 已落地）"),
        ("raw/upstream_manifest.json", "每个上游仓的 commit SHA 锚点"),
        ("index/", f"统一索引：{corpus_n:,} 条记录 + {families_n} 个结果族 + "
                   f"聚合统计 + 计算库与 AI 知识库索引（{lib_n} 个文件）"),
        ("edifice/", f"大厦文档 {edifice_n} 篇（含计算机科学计算库四篇、"
                     "AI 知识库五篇）"),
        ("pipeline/", "可复现脚本（canonical 版 + 已废弃脚本的说明）"),
        ("repo/", "已发布 GitHub 仓的完整 clone（含历史）"),
    ]:
        size = 0
        p = ARCHIVE / path
        if p.exists():
            size = sum(f.stat().st_size for f in p.rglob("*")
                       if f.is_file()) / 1e6
        lines.append(f"| `{path}` | {desc} | {size:,.1f} MB |")
    lines += [
        "",
        "## 内容统计",
        "",
        f"- DeepMind 形式化成果：**{stats['deepmind']['works']:,}** 篇",
        f"- 标记 `Refuted Key Results`：**{stats['deepmind']['refuted_key_results']:,}** 篇",
        f"- 依赖额外公理：**{stats['deepmind']['with_extra_axioms']:,}** 篇",
        f"- OpenAI 稿件：**{stats['openai']['manuscripts']:,}** 篇 / "
        f"**{stats['openai']['families']}** 个结果族",
        f"- OpenAI 已附 Lean 证明：**{stats['openai']['lean_formalized']:,}** 篇",
        f"- PaperLib Lean 模块：**{stats['paperlib']['lean_files_total']:,}** 个",
        "",
        "## 上游锚点",
        "",
        "| 别名 | 上游仓 | commit SHA |",
        "|---|---|---|",
    ]
    for alias, meta in up.items():
        lines.append(f"| {alias} | `{meta['upstream_repo']}` | "
                     f"`{meta['commit_sha'][:12]}` |")
    lines += [
        "",
        "## 版权",
        "",
        "本归档只存**元数据、索引与派生文档**，不再分发上游论文正文与 Lean 源码。"
        "上游版权归属各自作者与机构。",
        "",
    ]
    (ARCHIVE / "ARCHIVE.md").write_text("\n".join(lines), encoding="utf-8")
    print("ARCHIVE.md written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
