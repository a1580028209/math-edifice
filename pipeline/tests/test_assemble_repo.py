#!/usr/bin/env python3
"""Regression tests for the downstream-library document sync chain.

The edifice document set is split across three trees:

    E:\\计算库\\docs\\06..09      the CS computation library
    E:\\AI知识库\\docs\\10..14    the AI knowledge library
    <archive>\\edifice\\00..15    where all fifteen documents meet

Before this chain existed the archive only received the copies that were
made by hand, so every rebuild of a downstream library silently left the
archive -- and with it the published repository -- behind.  The visible
symptom was a stale `edifice/06-09` in the archive while `E:\\计算库\\docs`
already carried a newer version.

The properties under test:

  * the downstream library copy wins over a stale archive copy;
  * `assemble_repo.main()` publishes the synced documents;
  * the pipeline copy keeps sub-directories (`tests/`), which a flat
    `glob("*.py")` copy dropped.

Nothing here touches the real libraries: every path is a temporary
directory and the module-level roots are patched per test.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import assemble_repo  # noqa: E402
import finalize_archive  # noqa: E402


CS_DOC = "# 计算库总览\n\n来自计算库的新版本。\n"
AI_DOC = "# AI 知识库总览\n\n来自 AI 库的新版本。\n"
STALE_DOC = "# 计算库总览\n\n归档里的旧版本。\n"


class SyncDownstreamDocsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.archive = self.tmp / "archive"
        self.repo = self.tmp / "repo"
        self.cs = self.tmp / "cs"
        self.ai = self.tmp / "ai"
        for d in (self.archive / "index", self.repo / "pipeline",
                  self.cs / "docs", self.ai / "docs"):
            d.mkdir(parents=True)
        (self.cs / "docs" / "06-计算库总览.md").write_text(
            CS_DOC, encoding="utf-8")
        (self.ai / "docs" / "10-AI知识库总览.md").write_text(
            AI_DOC, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def sync(self):
        return assemble_repo.sync_downstream_docs(
            archive=self.archive, cs_root=self.cs, ai_root=self.ai)

    def test_downstream_documents_land_in_the_archive(self):
        copied = self.sync()
        self.assertEqual(copied, ["06-计算库总览.md", "10-AI知识库总览.md"])
        self.assertEqual(
            (self.archive / "edifice" / "06-计算库总览.md").read_text(
                encoding="utf-8"), CS_DOC)
        self.assertEqual(
            (self.archive / "edifice" / "10-AI知识库总览.md").read_text(
                encoding="utf-8"), AI_DOC)

    def test_downstream_copy_replaces_a_stale_archive_copy(self):
        ed = self.archive / "edifice"
        ed.mkdir(parents=True, exist_ok=True)
        (ed / "06-计算库总览.md").write_text(STALE_DOC, encoding="utf-8")
        self.sync()
        self.assertEqual(
            (ed / "06-计算库总览.md").read_text(encoding="utf-8"), CS_DOC,
            "the downstream library copy must win over the stale archive copy")

    def test_missing_library_root_is_not_fatal(self):
        copied = assemble_repo.sync_downstream_docs(
            archive=self.archive,
            cs_root=self.tmp / "does-not-exist",
            ai_root=self.ai)
        self.assertEqual(copied, ["10-AI知识库总览.md"])

    def test_assemble_publishes_the_synced_documents(self):
        (self.archive / "index" / "corpus.jsonl").write_text(
            json.dumps({"year": 2020, "title": "t"}) + "\n", encoding="utf-8")
        with mock.patch.object(assemble_repo, "ARCHIVE", self.archive), \
                mock.patch.object(assemble_repo, "REPO", self.repo), \
                mock.patch.object(assemble_repo, "CS_LIBRARY_ROOT", self.cs), \
                mock.patch.object(assemble_repo, "AI_LIBRARY_ROOT", self.ai), \
                mock.patch.object(assemble_repo, "build_manifest",
                                  return_value={}):
            assemble_repo.main()
        published = self.repo / "edifice" / "06-计算库总览.md"
        self.assertTrue(published.exists(), "06-计算库总览.md was not published")
        self.assertEqual(published.read_text(encoding="utf-8"), CS_DOC)
        self.assertTrue((self.repo / "edifice" / "10-AI知识库总览.md").exists())

    def test_assemble_creates_the_corpus_shards(self):
        (self.archive / "index" / "corpus.jsonl").write_text(
            json.dumps({"year": 2020, "title": "t"}) + "\n"
            + json.dumps({"year": 2021, "title": "u"}) + "\n", encoding="utf-8")
        with mock.patch.object(assemble_repo, "ARCHIVE", self.archive), \
                mock.patch.object(assemble_repo, "REPO", self.repo), \
                mock.patch.object(assemble_repo, "CS_LIBRARY_ROOT", self.cs), \
                mock.patch.object(assemble_repo, "AI_LIBRARY_ROOT", self.ai), \
                mock.patch.object(assemble_repo, "build_manifest",
                                  return_value={}):
            assemble_repo.main()
        self.assertTrue((self.repo / "index" / "corpus" / "part-2020.jsonl")
                        .exists())
        self.assertTrue((self.repo / "index" / "corpus.jsonl.gz").exists())


class CopyPipelineTest(unittest.TestCase):
    """`finalize_archive` must copy the whole pipeline tree, not just *.py."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.src = self.tmp / "src"
        self.dst = self.tmp / "dst"
        (self.src / "tests").mkdir(parents=True)
        (self.src / "build_index.py").write_text("# build\n", encoding="utf-8")
        (self.src / "tests" / "test_assemble_repo.py").write_text(
            "# test\n", encoding="utf-8")
        (self.src / "__pycache__").mkdir()
        (self.src / "__pycache__" / "build_index.cpython-312.pyc").write_bytes(
            b"\x00")
        (self.src / "tests" / "__pycache__").mkdir()
        (self.src / "tests" / "__pycache__" / "x.pyc").write_bytes(b"\x00")

    def tearDown(self):
        self._tmp.cleanup()

    def test_sub_directories_are_copied(self):
        copied = finalize_archive.copy_pipeline(self.src, self.dst)
        self.assertIn("tests/test_assemble_repo.py", copied)
        self.assertTrue((self.dst / "tests" / "test_assemble_repo.py").exists(),
                        "the tests/ tree must reach the archive")
        self.assertTrue((self.dst / "build_index.py").exists())

    def test_bytecode_is_skipped(self):
        copied = finalize_archive.copy_pipeline(self.src, self.dst)
        self.assertFalse(any("__pycache__" in c for c in copied))
        self.assertFalse((self.dst / "__pycache__").exists())
        self.assertFalse((self.dst / "tests" / "__pycache__").exists())

    def test_copying_onto_itself_does_not_raise(self):
        """The archive copy of the script copies the archive copy of itself."""
        finalize_archive.copy_pipeline(self.src, self.dst)
        copied = finalize_archive.copy_pipeline(self.dst, self.dst)
        self.assertIn("build_index.py", copied)
        self.assertTrue((self.dst / "build_index.py").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
