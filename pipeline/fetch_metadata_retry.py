#!/usr/bin/env python3
"""Materialise metadata blobs for specific repos (sparse checkout + checkout)."""
import os
import subprocess
import sys
import time
from pathlib import Path

GIT_DIR = Path(os.environ.get("MATH_EDIFICE_ARCHIVE", r"E:\数学大厦")) / "raw" / "git"
PATTERNS = ["formalization.yaml", "README.md", "lakefile.toml",
            "lake-manifest.json", "CONTENTS.md", "history.md"]


def run(cmd, cwd=None, timeout=3600):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                          errors="replace", timeout=timeout)


def main(aliases):
    for alias in aliases:
        dest = GIT_DIR / alias
        if not (dest / ".git").exists():
            print(f"SKIP {alias}: no clone", flush=True)
            continue
        for attempt in range(1, 6):
            t0 = time.time()
            run(["git", "sparse-checkout", "init", "--no-cone"], cwd=dest)
            run(["git", "sparse-checkout", "set", "--no-cone", *PATTERNS], cwd=dest)
            res = run(["git", "checkout", "-f", "HEAD"], cwd=dest, timeout=3600)
            n = sum(1 for _ in dest.rglob("formalization.yaml"))
            print(f"{alias} attempt {attempt}: exit={res.returncode} "
                  f"yaml={n} {time.time()-t0:.1f}s "
                  f"{res.stderr.strip()[:120]}", flush=True)
            if n > 0 and res.returncode == 0:
                break
            time.sleep(5)
    print("METADATA-RETRY DONE", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
