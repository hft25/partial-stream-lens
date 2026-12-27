"""Micro-benchmarks for the incremental parser (standard library only).

Two comparisons, both using this repository's own tolerant parser so the
algorithm is held constant and only the *strategy* differs:

* ``naive``: build the snapshot of every prefix by parsing that prefix from
  scratch -- the same shape upstream has when it calls jiter on the whole
  accumulated text after every delta (O(deltas x document)).
* ``incremental``: one :class:`PartialParser` fed delta by delta (O(document)).

The optional ``scripts/oracle_upstream.py`` repeats the timings against the
real jiter-based kernel; this module has to run with no third-party packages.
"""

from __future__ import annotations

import json
import statistics
import time
import tracemalloc
from dataclasses import dataclass
from typing import Any, Callable

from .nodes import to_plain
from .parser import PartialParser


def report_doc(n_items: int, note_len: int = 24, conclusion_len: int = 400) -> str:
    """A deterministic structured-output-like document (object root)."""
    return json.dumps({
        "title": "Quarterly report",
        "items": [
            {"name": f"item-{i:04d}", "qty": i, "note": "x" * note_len}
            for i in range(n_items)
        ],
        "conclusion": "y" * conclusion_len,
    })


def chunk_text(text: str, size: int) -> list[str]:
    """Split ``text`` into deltas of at most ``size`` characters."""
    return [text[i : i + size] for i in range(0, len(text), size)]


def naive_reparse(chunks: list[str]) -> Any:  # noqa: ANN401
    """Parse every growing prefix from scratch (upstream-style re-parse)."""
    parts: list[str] = []
    snapshot = None
    for delta in chunks:
        parts.append(delta)
        snapshot = PartialParser().feed("".join(parts))
    return snapshot


def incremental(chunks: list[str]) -> Any:  # noqa: ANN401
    """Feed one parser delta by delta."""
    parser = PartialParser()
    snapshot = None
    for delta in chunks:
        snapshot = parser.feed(delta)
    return snapshot


def time_call(fn: Callable[[], Any], repeats: int = 3) -> float:
    """Median wall time of ``fn`` in seconds."""
    samples: list[float] = []
    for _ in range(repeats):
        start = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - start)
    return statistics.median(samples)


@dataclass(frozen=True)
class ScalingRow:
    label: str
    chars: int
    deltas: int
    naive_ms: float
    incremental_ms: float
    speedup: float


@dataclass(frozen=True)
class MemoryRow:
    label: str
    deltas: int
    naive_kib: float
    incremental_kib: float
    ratio: float


@dataclass(frozen=True)
class BenchReport:
    scaling: list[ScalingRow]
    memory: MemoryRow
    chars_per_second: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "scaling": [row.__dict__ for row in self.scaling],
            "memory": self.memory.__dict__,
            "chars_per_second": self.chars_per_second,
        }


def _retained_bytes(fn: Callable[[], Any]) -> int:
    tracemalloc.start()
    kept = fn()
    current, _peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    del kept
    return current


def run_bench(*, quick: bool = False, repeats: int = 3, chunk_size: int = 4) -> BenchReport:
    """Measure scaling, retained memory and raw scanning throughput."""
    specs = [
        ("0.7K", report_doc(10, 12, 60)),
        ("2.6K", report_doc(40, 16, 120)),
        ("9K", report_doc(120, 24, 400)),
        ("17K", report_doc(240, 24, 400)),
    ]
    if quick:
        specs = specs[:2]

    rows: list[ScalingRow] = []
    for label, doc in specs:
        chunks = chunk_text(doc, chunk_size)
        naive = time_call(lambda: naive_reparse(chunks), repeats=repeats)
        incr = time_call(lambda: incremental(chunks), repeats=repeats)
        rows.append(ScalingRow(
            label=label,
            chars=len(doc),
            deltas=len(chunks),
            naive_ms=round(naive * 1000, 2),
            incremental_ms=round(incr * 1000, 2),
            speedup=round(naive / incr, 1) if incr else 0.0,
        ))

    if quick:
        mem_label = "1.3K"
        mem_doc = report_doc(20, 16, 80)
    else:
        mem_label = "9K"
        mem_doc = report_doc(120, 24, 400)
    mem_chunks = chunk_text(mem_doc, chunk_size)

    def keep_naive() -> list[Any]:
        kept = []
        parts: list[str] = []
        for delta in mem_chunks:
            parts.append(delta)
            snap = PartialParser().feed("".join(parts))
            kept.append(None if snap is None else to_plain(snap))
        return kept

    def keep_incremental() -> list[Any]:
        parser = PartialParser()
        return [parser.feed(delta) for delta in mem_chunks]

    naive_bytes = _retained_bytes(keep_naive)
    incr_bytes = _retained_bytes(keep_incremental)
    memory = MemoryRow(
        label=mem_label,
        deltas=len(mem_chunks),
        naive_kib=round(naive_bytes / 1024, 1),
        incremental_kib=round(incr_bytes / 1024, 1),
        ratio=round(naive_bytes / incr_bytes, 1) if incr_bytes else 0.0,
    )

    # Raw scanning throughput: one parser over a stream of 64-char deltas.
    throughput_doc = report_doc(400, 24, 800)
    throughput_chunks = chunk_text(throughput_doc, 64)
    seconds = time_call(lambda: incremental(throughput_chunks), repeats=repeats)
    chars_per_second = len(throughput_doc) / seconds if seconds else 0.0

    return BenchReport(scaling=rows, memory=memory, chars_per_second=chars_per_second)


__all__ = [
    "BenchReport",
    "MemoryRow",
    "ScalingRow",
    "chunk_text",
    "incremental",
    "naive_reparse",
    "report_doc",
    "run_bench",
    "time_call",
]
