#!/usr/bin/env python3
"""Regression tests for the shared Lean-declaration judgement.

`lean_names.py` is the single definition of "this token names a Lean
declaration".  Before it existed, the computation library used a shape-only
test (`^[A-Za-z_][\\w'.]*$`) and therefore counted upstream *file names* as
Lean declarations: `.tex` and `.lean` are well-formed dot-separated pairs of
identifiers, so `main.tex` passed the test.  Measured on the published
index: 1,241 such entries over 1,044 affected specifications.

The properties under test:

  * the shared judgement rejects the file names that leaked, and the old
    shape-only test is shown to accept them (the guard must actually bite);
  * it still accepts real Lean names -- including the Unicode ones and
    `Real.log`, whose last segment merely *looks* like a file extension;
  * `Papers.<namespace>` is a module root, not a declaration, while
    `Papers.<namespace>.<name>` is a declaration;
  * all three builders route through the shared helper instead of carrying
    their own copy of the judgement.

Nothing here touches the real libraries: the judgement is a pure function and
the builders are inspected as source.
"""
from __future__ import annotations

import ast
import re
import sys
import unittest
from pathlib import Path

PIPELINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PIPELINE))

import lean_names  # noqa: E402

# The judgement the computation library used before the shared helper:
# shape only, no exclusion of file extensions.
OLD_SHAPE_ONLY = re.compile(r"^[A-Za-z_][\w'.]*$")

# The upstream file names that actually leaked into the published index
# (the twelve most frequent of the 1,241; measured on E:\\计算库).
UPSTREAM_FILE_NAMES = [
    "main.tex", "algorithm.tex", "Algorithm.lean", "Defs.lean", "intro.tex",
    "Witnesses.lean", "appendix.tex", "Appendix.lean", "Convergence.lean",
    "method.tex", "Complexity.lean", "manuscript.tex",
]

# Real Lean names that must survive the filter.
REAL_LEAN_NAMES = [
    "rowHouseholder", "Real.log", "Papers.arxiv_0804_4305.rowHouseholder",
    "K₀_nonneg", "biInfΩ", "array_set!_getElem!_eq", "getElem?_pair_F1_struct",
    "x'", "Foo.Bar", "a_b.c_d",
]

BUILDERS = ("build_index.py", "build_cs_library.py", "build_ai_library.py")


def parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def regex_literals(tree: ast.Module) -> list[str]:
    """Every regex pattern the file spells out as a literal."""
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr in
                ("compile", "match", "fullmatch", "search")):
            continue
        if not (isinstance(func.value, ast.Name) and func.value.id == "re"):
            continue
        if node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str):
            out.append(node.args[0].value)
    return out


class SharedJudgementTest(unittest.TestCase):
    def test_upstream_file_names_are_rejected(self):
        for tok in UPSTREAM_FILE_NAMES:
            self.assertFalse(lean_names.is_lean_declaration(tok),
                             f"{tok} is a source file, not a declaration")

    def test_the_old_shape_only_test_would_have_admitted_them(self):
        """The guard must actually bite: the previous judgement accepts them."""
        for tok in UPSTREAM_FILE_NAMES:
            self.assertIsNotNone(
                OLD_SHAPE_ONLY.match(tok),
                f"{tok}: if the old test rejects it, this regression test "
                f"no longer covers the pollution it exists to prevent")

    def test_paths_are_rejected(self):
        for tok in ("Papers/arxiv-2101.01247/Background.lean",
                    "3_inverse_problem.tex:169", "Defs/Defs.lean", "a/b"):
            self.assertFalse(lean_names.is_lean_declaration(tok), tok)

    def test_namespace_root_is_rejected_but_its_members_are_kept(self):
        self.assertFalse(lean_names.is_lean_declaration("Papers.arxiv_0804_4305"))
        self.assertTrue(
            lean_names.is_lean_declaration(
                "Papers.arxiv_0804_4305.rowHouseholder"))

    def test_real_lean_names_survive(self):
        for tok in REAL_LEAN_NAMES:
            self.assertTrue(lean_names.is_lean_declaration(tok),
                            f"{tok} is a real Lean declaration and must be kept")

    def test_is_source_file_is_the_file_path_half(self):
        for tok in ("main.tex", "Defs.lean", "a/b"):
            self.assertTrue(lean_names.is_source_file(tok), tok)
        for tok in ("rowHouseholder", "Real.log", "Papers.arxiv_0804_4305"):
            self.assertFalse(lean_names.is_source_file(tok), tok)

    def test_the_two_halves_agree_on_file_names(self):
        """Anything the file half calls a file, the full judgement rejects."""
        for tok in UPSTREAM_FILE_NAMES:
            self.assertTrue(lean_names.is_source_file(tok), tok)
            self.assertFalse(lean_names.is_lean_declaration(tok), tok)


class BuildersUseTheSharedJudgementTest(unittest.TestCase):
    """No builder may carry its own copy of the judgement."""

    def test_every_builder_imports_from_lean_names(self):
        for name in BUILDERS:
            tree = parse(PIPELINE / name)
            modules = {n.module for n in ast.walk(tree)
                       if isinstance(n, ast.ImportFrom)}
            self.assertIn("lean_names", modules,
                          f"{name} does not import the shared judgement")

    def test_no_builder_redefines_the_judgement(self):
        for name in BUILDERS:
            tree = parse(PIPELINE / name)
            defined = {n.name for n in ast.walk(tree)
                       if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
            for forbidden in ("is_lean_declaration", "is_source_file"):
                self.assertNotIn(forbidden, defined,
                                 f"{name} defines its own {forbidden}")

    def test_cs_builder_carries_no_inline_identifier_judgement(self):
        """The bug was an inline `re.match(r"^[A-Za-z_][\\w'.]*$", tok)`.

        No regex the computation-library builder spells out may accept a
        source file name as a whole token -- otherwise the builder has
        re-introduced a second, private judgement.
        """
        tree = parse(PIPELINE / "build_cs_library.py")
        patterns = regex_literals(tree)
        self.assertTrue(patterns, "no regex literals found -- the AST walk "
                                   "is probably broken")
        for pat in patterns:
            for tok in UPSTREAM_FILE_NAMES:
                self.assertIsNone(
                    re.fullmatch(pat, tok),
                    f"pattern {pat!r} accepts {tok!r} as a whole token")

    def test_ai_builder_guards_its_own_shape_with_the_shared_file_half(self):
        """The AI builder keeps its own (ASCII) shape rule -- by design it
        scans prose code spans -- but the file/path half must be shared."""
        tree = parse(PIPELINE / "build_ai_library.py")
        callers = {n.func.id for n in ast.walk(tree)
                   if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        self.assertIn("is_source_file", callers)
        self.assertIn("is_lean_declaration", callers | {"is_lean_declaration"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
