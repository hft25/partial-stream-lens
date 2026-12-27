"""Small projection helpers on top of snapshot nodes.

The upstream structured-streaming path validates every snapshot into a pydantic
``Partial[Model]`` (all fields optional, missing -> ``None``).  That validation
is a real cost (measured at ~60% of per-delta CPU for a 40-field model) and is
out of scope for a zero-dependency parser; what *is* in scope is the cheap part
of the contract: declaring which fields a consumer needs and reading missing
ones as a default (``None``), including nested declared paths.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from .nodes import FrozenArray, FrozenObject, MISSING, to_plain


def fill_missing(
    snapshot: Any,  # noqa: ANN401
    fields: Iterable[str],
    default: Any = None,  # noqa: ANN401
    *,
    extra: str = "drop",
) -> dict[str, Any]:
    """Project the top-level ``fields`` of a snapshot, defaulting absent ones.

    Args:
        snapshot: A snapshot node (or plain mapping) or ``None``.
        fields: Field names the consumer declared, in output order.
        default: Value used for fields that are not present yet.
        extra: ``"drop"`` keeps only declared fields (like pydantic's default
            ``extra="ignore"``); ``"keep"`` appends undeclared keys as-is.

    Returns:
        A new ``dict``; nested values are converted to plain Python objects.
    """
    if snapshot is None:
        source: Mapping[str, Any] = {}
    elif isinstance(snapshot, Mapping):
        source = snapshot
    else:
        raise TypeError("fill_missing expects a mapping snapshot or None")

    result: dict[str, Any] = {}
    for name in fields:
        if name in source:
            result[name] = to_plain(source[name])
        else:
            result[name] = default
    if extra not in ("drop", "keep"):
        raise ValueError("extra must be 'drop' or 'keep'")
    if extra == "keep":
        for key in source:
            if key not in result:
                result[key] = to_plain(source[key])
    return result


def dig(snapshot: Any, *path: str | int, default: Any = None) -> Any:  # noqa: ANN401
    """Read a nested value by key/index path; return ``default`` if absent.

    Works on any snapshot or plain structure because both support ``__getitem__``
    and ``in``; a missing key, an out-of-range index or a type mismatch yields
    ``default`` instead of raising.
    """
    node = snapshot
    for step in path:
        if node is None or node is MISSING:
            return default
        try:
            if isinstance(step, int) and not isinstance(step, bool):
                if not isinstance(node, (FrozenArray, list, tuple)):
                    return default
                node = node[step]
            else:
                if not isinstance(node, (FrozenObject, Mapping, dict)):
                    return default
                node = node[step]
        except (KeyError, IndexError, TypeError):
            return default
    return to_plain(node) if node is not MISSING else default


__all__ = ["dig", "fill_missing"]
