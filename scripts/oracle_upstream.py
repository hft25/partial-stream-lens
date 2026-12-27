"""Optional oracle: cross-check ``pstream`` against the real upstream stack.

Runs only where the upstream dependencies are installed (jiter, pydantic,
mirascope).  Point it at an interpreter that can import them, e.g. the
repository's own editable venv::

    <upstream-venv-python> scripts/oracle_upstream.py --out results/oracle_upstream.json

It does three things:

1. **Prefix equivalence** -- for every prefix of every corpus document (fed in
   several chunk sizes) compares the incremental snapshot with a from-scratch
   ``jiter.from_json(_strip_json_preamble(prefix), partial_mode="trailing-strings")``
   call, which is what upstream re-parses per delta.  Counts mismatches.
2. **Divergence probe** -- records what upstream does when the JSON payload
   itself contains the ```` ```json ```` fence inside a string value.
3. **Timing / memory** -- measures the per-delta re-parse kernel vs the
   incremental feed (same outputs), plus a reference timing of upstream's full
   ``structured_stream()`` (which additionally re-validates a pydantic
   ``Partial[Model]`` per delta) and retained memory when all snapshots are kept.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jiter  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from mirascope import llm  # noqa: E402
from mirascope.llm.responses._utils import _strip_json_preamble  # noqa: E402

from pstream import PartialParser, to_plain  # noqa: E402


# ---------------------------------------------------------------------------
# Corpus
# ---------------------------------------------------------------------------
def _random_value(rng: random.Random, depth: int) -> Any:
    choices = ["int", "float", "str", "bool", "null"]
    if depth > 0:
        choices += ["obj", "obj", "arr"]
    kind = rng.choice(choices)
    if kind == "int":
        return rng.choice([0, 1, -1, 7, 42, -12345, 10**9])
    if kind == "float":
        return rng.choice([1.5, -0.25, 3.14159, 1e-3, 2.5e6, -0.0])
    if kind == "str":
        alphabet = "abc xyz 中文 émoji😀 \"\\\n\t/{}[],:"
        return "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 24)))
    if kind == "bool":
        return rng.choice([True, False])
    if kind == "null":
        return None
    if kind == "obj":
        return {
            f"k{i}_{rng.choice('abc')}": _random_value(rng, depth - 1)
            for i in range(rng.randint(0, 4))
        }
    return [_random_value(rng, depth - 1) for _ in range(rng.randint(0, 4))]


def _fixed_docs() -> list[tuple[str, str]]:
    docs: list[tuple[str, str]] = []
    docs.append(("flat", json.dumps({"title": "The Name of the Wind", "year": 2007})))
    docs.append(("report", json.dumps({
        "title": "Quarterly report",
        "items": [{"name": f"item-{i}", "qty": i, "note": "x" * 12} for i in range(6)],
        "conclusion": "y" * 40,
    })))
    docs.append(("numbers", json.dumps({
        "ints": [0, -0, 1, -1, 12345678901234567890],
        "floats": [0.0, -0.0, 1.5, -2.25, 1e-3, 1e6, 6.02e23],
        "literals": [True, False, None],
        "empty_obj": {},
        "empty_arr": [],
    })))
    docs.append(("escapes", json.dumps({
        "quote": "say \"hi\"",
        "backslash": "a\\b\\\\c",
        "controls": "line\nbreak\ttab\rret\x08\x0c",
        "slashes": "a/b",
        "unicode": "中文 émoji 😀 \u2028",
    })))
    docs.append(("escapes-ascii", json.dumps({
        "unicode": "中文 émoji 😀 \u2028",
        "mixed": "quote\" emoji😀 end",
    }, ensure_ascii=True)))
    docs.append(("nested", json.dumps({
        "a": {"b": {"c": [1, {"d": "deep", "e": [True, None, -3.5]}]}},
        "f": [[], [{}], [[["x"]]]],
    })))
    docs.append(("duplicate-keys", '{"a": 1, "b": {"x": 1, "x": 2}, "a": 3}'))
    docs.append(("long-string", json.dumps({"conclusion": "lorem ipsum " * 120})))
    docs.append(("whitespace", '{\n  "a" : 1 ,\n  "b" : [ 1 , 2 , 3 ]\n}'))
    docs.append(("array-of-objects", json.dumps(
        [{"id": i, "ok": i % 2 == 0, "v": i / 4} for i in range(12)]
    )))
    return docs


def _corpus() -> list[tuple[str, str]]:
    docs = _fixed_docs()
    rng = random.Random(20261227)
    for index in range(28):
        value = _random_value(rng, 3)
        if not isinstance(value, (dict, list)):
            value = {"value": value}
        docs.append((f"rand-{index:02d}", json.dumps(value, ensure_ascii=bool(index % 2))))
    return docs


PREAMBLES = ["", "Here is the JSON:\n", "```json\n", "Sure, here you go:\n```json\n"]


# ---------------------------------------------------------------------------
# Upstream reference
# ---------------------------------------------------------------------------
def upstream_partial(text: str) -> Any:
    """What upstream's parse_partial_json does before pydantic validation."""
    stripped = _strip_json_preamble(text)
    if stripped is None:
        return None
    try:
        return jiter.from_json(stripped.encode("utf-8"), partial_mode="trailing-strings")
    except Exception:
        return None


def check_equivalence() -> dict[str, Any]:
    comparisons = 0
    mismatches: list[dict[str, str]] = []
    docs = _corpus()
    prefixes = [(name, pre, doc) for name, doc in docs for pre in PREAMBLES]
    for name, pre, doc in prefixes:
        text = pre + doc
        for chunk_size in (1, 3, 5, 16):
            parser = PartialParser()
            prefix = ""
            for start in range(0, len(text), chunk_size):
                delta = text[start : start + chunk_size]
                prefix += delta
                expected = upstream_partial(prefix)
                mine = to_plain(parser.feed(delta))
                comparisons += 1
                if mine != expected or type(mine) is not type(expected):
                    if len(mismatches) < 8:
                        mismatches.append({
                            "doc": name,
                            "chunk": str(chunk_size),
                            "prefix": prefix[-60:],
                            "expected": repr(expected)[:80],
                            "mine": repr(mine)[:80],
                        })
    return {
        "documents": len(docs),
        "preamble_variants": len(PREAMBLES),
        "chunk_sizes": [1, 3, 5, 16],
        "comparisons": comparisons,
        "mismatches": len(mismatches) if len(mismatches) < 8 else len(mismatches),
        "examples": mismatches,
    }


def check_divergence() -> dict[str, Any]:
    """A payload containing the closing fence marker inside a string value."""
    doc = json.dumps({"code": "```json\n{\"a\": 1}", "note": "hello"})
    chunks = [doc[i : i + 4] for i in range(0, len(doc), 4)]
    parser = PartialParser()
    prefix = ""
    upstream_none = 0
    mine_none = 0
    first_upstream_none = None
    for index, chunk in enumerate(chunks):
        prefix += chunk
        up = upstream_partial(prefix)
        mine = to_plain(parser.feed(chunk))
        if up is None:
            upstream_none += 1
            if first_upstream_none is None:
                first_upstream_none = index
        if mine is None:
            mine_none += 1
    return {
        "doc": doc,
        "prefixes": len(chunks),
        "upstream_none_prefixes": upstream_none,
        "upstream_first_none_at_prefix": first_upstream_none,
        "mine_none_prefixes": mine_none,
        "upstream_final": upstream_partial(doc),
        "mine_final": to_plain(parser.snapshot()),
        "note": "upstream re-strips the whole text every delta, so the fence inside "
                "the string hijacks the parse; the incremental parser only honours a "
                "fence while still in the preamble.",
    }


# ---------------------------------------------------------------------------
# Benchmarks
# ---------------------------------------------------------------------------
def _report_doc(n_items: int, note_len: int, conclusion_len: int) -> str:
    return json.dumps({
        "title": "Quarterly report",
        "items": [{"name": f"item-{i:04d}", "qty": i, "note": "x" * note_len} for i in range(n_items)],
        "conclusion": "y" * conclusion_len,
    })


def _chunks(text: str, size: int) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)]


def _time(fn, repeats: int = 3) -> float:
    samples = []
    for _ in range(repeats):
        start = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - start)
    return statistics.median(samples)


def benchmark() -> dict[str, Any]:
    sizes = [
        ("0.8K", _report_doc(10, 12, 60), 4),
        ("3K", _report_doc(40, 16, 120), 4),
        ("9K", _report_doc(120, 24, 400), 4),
        ("18K", _report_doc(240, 24, 400), 4),
    ]
    rows = []
    for label, doc, chunk_size in sizes:
        chunks = _chunks(doc, chunk_size)

        def upstream_kernel() -> None:
            parts: list[str] = []
            for chunk in chunks:
                parts.append(chunk)
                text = "".join(parts)
                stripped = _strip_json_preamble(text)
                if stripped is not None:
                    try:
                        jiter.from_json(stripped.encode("utf-8"), partial_mode="trailing-strings")
                    except Exception:
                        pass

        def incremental() -> None:
            parser = PartialParser()
            for chunk in chunks:
                parser.feed(chunk)

        up = _time(upstream_kernel)
        mine = _time(incremental)
        rows.append({
            "doc": label,
            "chars": len(doc),
            "chunk": chunk_size,
            "deltas": len(chunks),
            "upstream_kernel_ms": round(up * 1000, 2),
            "incremental_ms": round(mine * 1000, 2),
            "speedup": round(up / mine, 1) if mine else None,
        })

    # Retained memory when every snapshot of a stream is kept.
    doc = _report_doc(120, 24, 400)
    chunks = _chunks(doc, 4)
    tracemalloc.start()
    parser = PartialParser()
    kept_incremental = [parser.feed(chunk) for chunk in chunks]
    inc_current, inc_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    del kept_incremental, parser

    tracemalloc.start()
    parts: list[str] = []
    kept_upstream = []
    for chunk in chunks:
        parts.append(chunk)
        stripped = _strip_json_preamble("".join(parts))
        kept_upstream.append(jiter.from_json(stripped.encode("utf-8"), partial_mode="trailing-strings"))
    up_current, up_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    del kept_upstream

    memory = {
        "doc": "9K",
        "deltas": len(chunks),
        "upstream_plain_retained_kib": round(up_current / 1024, 1),
        "incremental_retained_kib": round(inc_current / 1024, 1),
        "upstream_peak_kib": round(up_peak / 1024, 1),
        "incremental_peak_kib": round(inc_peak / 1024, 1),
        "ratio": round(up_current / inc_current, 1) if inc_current else None,
    }

    # Reference: upstream's full structured_stream (adds pydantic Partial validation).
    end_to_end = None
    try:
        class Item(BaseModel):
            name: str
            qty: int
            note: str

        class Report(BaseModel):
            title: str
            items: list[Item]
            conclusion: str

        def run_structured_stream() -> int:
            def iterator():
                yield llm.TextStartChunk()
                for chunk in chunks:
                    yield llm.TextChunk(delta=chunk)
                yield llm.TextEndChunk()

            response = llm.StreamResponse(
                provider_id="openai",
                model_id="openai/gpt-5-mini",
                provider_model_name="gpt-5-mini",
                params={},
                input_messages=[llm.messages.user("hi")],
                chunk_iterator=iterator(),
                format=llm.format(Report, mode="json"),
            )
            return sum(1 for _ in response.structured_stream())

        run_structured_stream()  # warm-up (format schema build etc.)
        e2e = _time(run_structured_stream)
        end_to_end = {
            "doc": "9K",
            "deltas": len(chunks),
            "upstream_structured_stream_ms": round(e2e * 1000, 1),
            "note": "includes pydantic Partial[Report] re-validation per delta and upstream text accumulation",
        }
    except Exception as exc:  # pragma: no cover - optional reference measurement
        end_to_end = {"error": f"{type(exc).__name__}: {exc}"}

    return {"scaling": rows, "memory": memory, "upstream_end_to_end": end_to_end}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--skip-bench", action="store_true")
    args = parser.parse_args()

    result: dict[str, Any] = {"equivalence": check_equivalence(), "divergence": check_divergence()}
    if not args.skip_bench:
        result["benchmark"] = benchmark()

    eq = result["equivalence"]
    print(f"equivalence: {eq['comparisons']} prefix comparisons over {eq['documents']} docs x "
          f"{eq['preamble_variants']} preambles x chunk sizes {eq['chunk_sizes']} -> "
          f"{eq['mismatches']} mismatches")
    for example in eq["examples"]:
        print("  MISMATCH", example)
    div = result["divergence"]
    print(f"divergence: upstream_final={div['upstream_final']!r} mine_final={div['mine_final']!r}")
    if not args.skip_bench:
        for row in result["benchmark"]["scaling"]:
            print(f"  {row['doc']:>4s} chars={row['chars']:5d} deltas={row['deltas']:5d} "
                  f"upstream_kernel={row['upstream_kernel_ms']:8.2f}ms "
                  f"incremental={row['incremental_ms']:7.2f}ms speedup={row['speedup']}x")
        mem = result["benchmark"]["memory"]
        print(f"  memory retained: upstream={mem['upstream_plain_retained_kib']}KiB "
              f"incremental={mem['incremental_retained_kib']}KiB ratio={mem['ratio']}x")
        print("  upstream end-to-end:", result["benchmark"]["upstream_end_to_end"])

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"written {args.out}")
    return 0 if eq["mismatches"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
