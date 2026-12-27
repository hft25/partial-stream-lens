"""Partial Stream Lens: single-pass tolerant JSON snapshots for streaming text.

Public surface:

* :class:`PartialParser` -- feed text deltas, get an immutable snapshot after
  each one (single pass over the characters, tolerant of any valid-JSON prefix,
  matching jiter's ``trailing-strings`` partial mode on object documents).
* :class:`FrozenObject` / :class:`FrozenArray` -- immutable snapshot nodes with
  path-sharing overlays (``mapping`` / ``sequence`` semantics, compare equal to
  plain ``dict`` / ``list``, convert with :func:`to_plain`).
* :func:`fill_missing` / :func:`dig` -- projection helpers.
"""

from .nodes import MISSING, FrozenArray, FrozenObject, to_plain
from .parser import PartialParser
from .project import dig, fill_missing

__version__ = "1.0.0"

__all__ = [
    "MISSING",
    "FrozenArray",
    "FrozenObject",
    "PartialParser",
    "__version__",
    "dig",
    "fill_missing",
    "to_plain",
]
