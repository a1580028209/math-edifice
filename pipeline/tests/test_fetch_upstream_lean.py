#!/usr/bin/env python3
"""Regression test: `stage_lean` must materialise Lean sources cumulatively.

The original implementation called `git sparse-checkout set`, which
REPLACES the sparse pattern list. Every re-run of the stage therefore
cropped the Lean files that an earlier run had already materialised back
down to the current batch. On the real archive that turned 40,124
materialised Lean files (fp-2026) into 400 — the default `--limit` — and
because the clones are blobless, re-materialising them needs the network
again.

The property under test: running the stage twice must never reduce the
number of Lean files on disk.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fetch_upstream  # noqa: E402


def git(args, cwd):
    res = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True,
                         text=True, errors="replace")
    if res.returncode != 0:
        raise RuntimeError(f"git {args} failed: {res.stderr[:400]}")
    return res.stdout


class StageLeanCumulativeTest(unittest.TestCase):
    """Builds a throw-away upstream repo and drives stage_lean against it.

    Nothing here touches the real archive under E:\\数学大厦 — the stage is
    pointed at a temp directory through explicit arguments.
    """

    N_LEAN = 40

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        src = self.tmp / "src"
        src.mkdir()
        git(["init", "-q", "-b", "main"], src)
        git(["config", "user.email", "t@example.invalid"], src)
        git(["config", "user.name", "test"], src)
        for i in range(self.N_LEAN):
            # Mirror the upstream layout: arxiv/<id>/Papers/<dir>/*.lean
            d = src / "arxiv" / f"case{i:03d}" / "Papers" / f"case{i:03d}"
            d.mkdir(parents=True)
            (d / "Thm.lean").write_text(f"theorem t{i} : True := trivial\n",
                                        encoding="utf-8")
        (src / "README.md").write_text("# demo\n", encoding="utf-8")
        git(["add", "-A"], src)
        git(["commit", "-qm", "seed"], src)
        # Mirror the production clones: `--no-checkout` leaves an empty
        # work tree, so every file on disk was materialised by the stage
        # itself. A plain clone would keep every file on disk and hide the
        # destructive behaviour of `sparse-checkout set`.
        self.repo = self.tmp / "upstream"
        git(["clone", "-q", "--no-checkout", str(src), str(self.repo)], self.tmp)
        self.repos = [("demo/upstream", "upstream")]

    def tearDown(self):
        self._tmp.cleanup()

    def lean_files(self):
        return {p.relative_to(self.repo).as_posix()
                for p in self.repo.rglob("*.lean")}

    def stage(self, limit):
        fetch_upstream.stage_lean(limit, git_dir=self.tmp, repos=self.repos)

    def test_first_pass_materialises_the_requested_batch(self):
        self.stage(self.N_LEAN)
        self.assertEqual(len(self.lean_files()), self.N_LEAN)

    def test_rerun_with_smaller_limit_keeps_already_materialised_files(self):
        self.stage(self.N_LEAN)
        before = self.lean_files()
        self.stage(5)
        after = self.lean_files()
        self.assertGreaterEqual(
            len(after), len(before),
            f"sparse-checkout set is destructive: {len(before)} -> {len(after)}")
        self.assertTrue(
            before.issubset(after),
            f"files lost between runs: {sorted(before - after)[:5]}")

    def test_metadata_patterns_survive_a_lean_run(self):
        self.stage(5)
        self.assertTrue((self.repo / "README.md").exists(),
                        "metadata patterns must stay materialised")

    def test_stage_fails_loudly_when_materialised_files_shrink(self):
        """The self-check must abort the stage, not carry on silently.

        Simulates the regression this guard exists for: the sparse pattern
        list no longer covers the Lean sources that are already on disk, so
        `sparse-checkout set` prunes them.
        """
        self.stage(self.N_LEAN)
        self.assertEqual(len(self.lean_files()), self.N_LEAN)

        # Drop every pattern that covers a Lean source, so the next `set`
        # prunes the already-materialised files (the original bug).
        with mock.patch.object(fetch_upstream, "read_sparse_patterns",
                               return_value=list(fetch_upstream.METADATA_PATTERNS)):
            with self.assertRaises(RuntimeError) as ctx:
                self.stage(5)
        self.assertIn("shrank", str(ctx.exception))

    def test_guard_does_not_fire_on_a_normal_rerun(self):
        """The same guard must stay quiet while the stage is behaving."""
        self.stage(self.N_LEAN)
        self.stage(5)
        self.stage(self.N_LEAN)
        self.assertEqual(len(self.lean_files()), self.N_LEAN)


if __name__ == "__main__":
    unittest.main(verbosity=2)
