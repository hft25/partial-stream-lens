"""Command line entry point: ``python -m pstream demo|bench``."""

from __future__ import annotations

import argparse
import json
from typing import Any

from . import __version__
from .bench import run_bench
from .nodes import to_plain
from .parser import PartialParser
from .project import fill_missing
from .report import render_table

DEMO_DOC = '{"title": "Hi", "n": 1.5, "ok": true, "tags": ["a", "b"]}'
DEMO_FIELDS = ("title", "n", "ok", "tags", "note")


def _short(value: Any, limit: int = 46) -> str:  # noqa: ANN401
    text = json.dumps(to_plain(value), ensure_ascii=False)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def run_demo() -> int:
    """Print a delta-by-delta walkthrough, including a value retraction."""
    print(f"pstream {__version__} · 单遍增量解析演示（每个 delta 1 个字符）")
    print(f"doc = {DEMO_DOC}\n")

    parser = PartialParser()
    rows: list[list[str]] = []
    for index, ch in enumerate(DEMO_DOC, start=1):
        snapshot = parser.feed(ch)
        rows.append([
            str(index),
            repr(ch),
            parser.status,
            "None" if snapshot is None else _short(snapshot),
        ])
    print(render_table(
        ["#", "delta", "status", "snapshot"],
        rows,
        aligns=["right", "left", "left", "left"],
    ))

    print("\n投影示例（声明字段，缺失补 None）")
    parser = PartialParser()
    snapshot = parser.feed('{"title": "Hi", "n": 1.')
    print("  prefix   :", '{"title": "Hi", "n": 1.')
    print("  snapshot :", _short(snapshot))
    print("  filled   :", json.dumps(fill_missing(snapshot, DEMO_FIELDS), ensure_ascii=False))
    snapshot = parser.feed("5")
    print("  接上 '5' 后 snapshot :", _short(snapshot), "（1. 时的回退值重新出现）")
    return 0


def run_bench_cmd(*, quick: bool, repeats: int) -> int:
    """Print the scaling and memory tables."""
    report = run_bench(quick=quick, repeats=repeats)
    print("同算法两种策略：每次从头重解析前缀（naive） vs 单遍增量。chunk = 4 字符；耗时取中位数。\n")
    print(render_table(
        ["doc", "chars", "deltas", "naive ms", "incremental ms", "speedup"],
        [
            [
                row.label,
                str(row.chars),
                str(row.deltas),
                f"{row.naive_ms:.2f}",
                f"{row.incremental_ms:.2f}",
                f"{row.speedup:.1f}x",
            ]
            for row in report.scaling
        ],
        aligns=["left", "right", "right", "right", "right", "right"],
    ))
    mem = report.memory
    print(
        f"\n保留全部快照的常驻内存（{mem.label} 文档，{mem.deltas} 个 delta）："
        f"朴素全量副本 {mem.naive_kib:.1f} KiB vs 路径共享 {mem.incremental_kib:.1f} KiB"
        f"（{mem.ratio:.1f}x 更小）"
    )
    print(f"单遍扫描吞吐（64 字符 delta）：{report.chars_per_second:,.0f} chars/s")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pstream",
        description="Partial Stream Lens · 流式结构化输出的单遍增量 JSON 快照器",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("demo", help="逐 delta 演示快照、回退与字段投影")

    bench_parser = sub.add_parser("bench", help="对比从头重解析与单遍增量的耗时/内存")
    bench_parser.add_argument("--quick", action="store_true", help="只跑两个小文档")
    bench_parser.add_argument("--repeats", type=int, default=3, help="每个用例重复次数（取中位数）")

    args = parser.parse_args(argv)
    if args.command == "demo":
        return run_demo()
    if args.command == "bench":
        return run_bench_cmd(quick=args.quick, repeats=max(1, args.repeats))
    return 2  # pragma: no cover - argparse enforces the choices


__all__ = ["DEMO_DOC", "DEMO_FIELDS", "main", "run_bench_cmd", "run_demo"]
