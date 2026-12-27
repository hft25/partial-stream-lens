"""Immutable JSON snapshot nodes with O(1) path overlays.

A snapshot never copies the document.  Every open container caches a frozen
base built from its *committed* children; what a snapshot shows is that base
plus at most one overlay per open path level (the in-flight child).  Building
a snapshot therefore costs O(depth) tiny wrappers and reuses every untouched
subtree **by reference** -- retaining all snapshots of a stream costs memory
proportional to the streams' *changes*, not to ``snapshots x document size``.

``FrozenObject`` is an immutable ``Mapping``; ``FrozenArray`` is an immutable
``Sequence``.  Both compare equal to the plain ``dict`` / ``list`` they
represent and convert with :func:`to_plain`.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Any


class _MissingType:
    """Sentinel type for "no overlay yet" (distinct from JSON ``null``)."""

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - debug aid
        return "MISSING"


MISSING = _MissingType()


def to_plain(node: Any) -> Any:  # noqa: ANN401
    """Recursively convert frozen nodes into plain ``dict`` / ``list`` values."""
    if isinstance(node, FrozenObject):
        return {key: to_plain(node[key]) for key in node}
    if isinstance(node, FrozenArray):
        return [to_plain(item) for item in node]
    return node


class FrozenObject(Mapping[str, Any]):
    """Immutable object view: a base mapping plus an optional single-key overlay.

    The base is itself immutable (a plain ``dict`` snapshot copy or another
    ``FrozenObject``), so wrappers can be stacked along the open path without
    touching committed state.  An overlay replaces an existing key in place
    (JSON "last key wins") and appends a new key at the end.
    """

    __slots__ = ("_base", "_extra_key", "_extra_value")

    def __init__(
        self,
        base: Mapping[str, Any],
        extra_key: Any = MISSING,  # noqa: ANN401
        extra_value: Any = MISSING,  # noqa: ANN401
    ) -> None:
        self._base = base
        self._extra_key = extra_key
        self._extra_value = extra_value

    def __getitem__(self, key: str) -> Any:  # noqa: ANN401
        if self._extra_key is not MISSING and key == self._extra_key:
            return self._extra_value
        return self._base[key]

    def __iter__(self) -> Iterator[str]:
        yield from self._base
        extra_key = self._extra_key
        if extra_key is not MISSING and extra_key not in self._base:
            yield extra_key

    def __len__(self) -> int:
        extra_key = self._extra_key
        if extra_key is not MISSING and extra_key not in self._base:
            return len(self._base) + 1
        return len(self._base)

    def __eq__(self, other: object) -> bool:
        if self is other:
            return True
        if isinstance(other, Mapping):
            if len(self) != len(other):
                return False
            for key in self:
                if key not in other or self[key] != other[key]:
                    return False
            return True
        return NotImplemented

    def __repr__(self) -> str:
        return repr(to_plain(self))


class FrozenArray(Sequence[Any]):
    """Immutable array view: a committed tuple plus an optional trailing item."""

    __slots__ = ("_base", "_extra")

    def __init__(self, base: tuple[Any, ...], extra: Any = MISSING) -> None:
        self._base = base
        self._extra = extra

    def __len__(self) -> int:
        return len(self._base) + (1 if self._extra is not MISSING else 0)

    def __getitem__(self, index: int | slice) -> Any:  # noqa: ANN401
        if isinstance(index, slice):
            return tuple(self)[index]
        size = len(self)
        if index < 0:
            index += size
        if index < 0 or index >= size:
            raise IndexError("FrozenArray index out of range")
        if index < len(self._base):
            return self._base[index]
        return self._extra

    def __iter__(self) -> Iterator[Any]:
        yield from self._base
        if self._extra is not MISSING:
            yield self._extra

    def __eq__(self, other: object) -> bool:
        if self is other:
            return True
        if isinstance(other, (str, bytes)):
            return NotImplemented
        if isinstance(other, Sequence):
            if len(self) != len(other):
                return False
            return all(mine == theirs for mine, theirs in zip(self, other))
        return NotImplemented

    def __repr__(self) -> str:
        return repr(to_plain(self))


__all__ = ["MISSING", "FrozenArray", "FrozenObject", "to_plain"]
