#!/usr/bin/env python3
"""The single definition of "this token names a Lean declaration".

Three builders read Lean names out of upstream prose and each used to carry
its own idea of what a Lean name looks like:

  * ``build_index.py``     corpus README tables
  * ``build_cs_library.py`` algorithm-spec tables
  * ``build_ai_library.py`` knowledge-unit prose

They drifted.  The corpus side learned that ``main.tex`` and ``Defs.lean``
are *source files*, not declarations -- ``.tex`` / ``.lean`` are well-formed
dot-separated pairs of identifiers, so a plain "looks like an identifier"
test happily accepts them -- while the computation library kept using that
plain test and counted 1,241 file names as Lean declarations.

This module is the shared judgement.  The shape test is Unicode-aware on
purpose: Lean accepts Greek letters and subscripts, and this corpus really
contains such names (``K₀_nonneg``, ``biInfΩ``, ``array_set!_getElem!_eq``).
Measured against 137,769 declaration names harvested from the 480,611 Lean
files in the archive, an ASCII-only pattern rejects 869 of them -- real Lean
names that would silently vanish from the index.

The consumers differ in *what they scan*, not in what a Lean name is:

  * the corpus and the computation library read *declaration columns*, so
    they use the full judgement (:func:`is_lean_declaration`);
  * the AI library scans *prose code spans*, where most backticked text is
    not a declaration at all, so it uses the file/path half
    (:func:`is_source_file`) and keeps its own conservative naming rule.

This file is copied verbatim into every pipeline tree that runs a builder
(the published repository, the archive and both downstream libraries).  The
copies must stay byte-identical; ``assemble_cs_library.py`` /
``assemble_ai_library.py`` copy it back into the repository and refuse to
overwrite a repository copy that has drifted.
"""
from __future__ import annotations

import re

# A Lean identifier: starts with a letter or underscore and continues with
# letters, digits, `_`, `'` (prime), `!` or `?`.  Dotted names are a
# sequence of such segments, e.g. `Papers.arxiv_0804_4305.rowHouseholder`.
#
# The pattern is Unicode-aware on purpose.  Lean accepts Greek letters and
# subscripts, and this corpus really contains such names (`K₀_nonneg`,
# `biInfΩ`, `array_set!_getElem!_eq`, `getElem?_pair_F1_struct`).  Measured
# against 137,769 declaration names harvested from the 480,611 Lean files in
# the archive, an ASCII-only pattern rejects 869 of them -- real Lean names
# that would silently vanish from the index.
LEAN_IDENT_RE = re.compile(r"^[^\W\d][\w'!?]*(\.[^\W\d][\w'!?]*)*$", re.UNICODE)

# File extensions that show up in the upstream tables.  They are matched
# case-sensitively on purpose: `main.tex` is a file, `pY` is a Lean name.
FILE_SUFFIXES = {"lean", "md", "markdown", "tex", "toml", "yaml", "yml",
                 "json", "csv", "py", "txt", "pdf", "rst", "html", "xml",
                 "bib", "v1", "v2", "v3"}


def is_source_file(token: str) -> bool:
    """True when `token` points at a source file rather than at a name.

    Two shapes count:

    * a token containing `/` is a path, not a name;
    * a token whose last segment is a known file extension is a file name.
      Without this guard `Defs.lean` and `main.tex` pass the shape test,
      because `.lean` / `.tex` happen to be well-formed dot-separated pairs
      of identifiers -- and the upstream READMEs use 104,308 file names as
      module references and 3,962 more inside the declaration column.
    """
    if "/" in token:
        return True
    return token.split(".")[-1] in FILE_SUFFIXES


def is_lean_declaration(token: str) -> bool:
    """True when `token` names a Lean declaration.

    Three guards on top of the shape test:

    * a token containing `/` is a path, not a name;
    * a token whose last segment is a known file extension is a source file,
      not a name;
    * `Papers.<namespace>` with a single dot is the paper's Lean namespace
      root, i.e. a module, not a declaration.
    """
    if is_source_file(token):
        return False
    segs = token.split(".")
    if len(segs) == 2 and segs[0] == "Papers":
        return False
    return bool(LEAN_IDENT_RE.match(token))
