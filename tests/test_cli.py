"""CLI, table rendering and benchmark smoke tests."""

from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout

from pstream.bench import chunk_text, incremental, naive_reparse, report_doc, run_bench
from pstream.cli import main
from pstream.report import display_width, pad, render_table


class ReportTests(unittest.TestCase):
    def test_display_width_cjk(self) -> None:
        self.assertEqual(display_width("abc"), 3)
        self.assertEqual(display_width("中文"), 4)
        self.assertEqual(display_width("a中b"), 4)
        self.assertEqual(display_width("e\u0301"), 1)  # combining accent

    def test_pad_aligns_by_display_columns(self) -> None:
        self.assertEqual(display_width(pad("中文", 8)), 8)
        self.assertEqual(pad("ok", 5, align="right"), "   ok")

    def test_render_table_columns_line_up(self) -> None:
        table = render_table(["名称", "n"], [["alpha", "1"], ["中文项", "22"]])
        self.assertEqual(table, "名称    n\n------  --\nalpha   1\n中文项  22")


class CliTests(unittest.TestCase):
    def test_demo_runs_and_shows_retraction(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = main(["demo"])
        output = buffer.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("单遍增量解析演示", output)
        self.assertIn('{"title": "Hi", "n": 1}', output)
        self.assertIn("投影示例", output)
        self.assertIn('"note": null', output)

    def test_bench_quick_runs(self) -> None:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = main(["bench", "--quick", "--repeats", "1"])
        output = buffer.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("speedup", output)
        self.assertIn("路径共享", output)


class BenchModuleTests(unittest.TestCase):
    def test_helpers(self) -> None:
        doc = report_doc(2, note_len=3, conclusion_len=5)
        self.assertEqual(json.loads(doc)["items"][1]["note"], "xxx")
        self.assertEqual("".join(chunk_text(doc, 4)), doc)
        self.assertEqual(chunk_text("abcdef", 2), ["ab", "cd", "ef"])

    def test_naive_and_incremental_agree(self) -> None:
        doc = report_doc(3, note_len=2, conclusion_len=4)
        chunks = chunk_text(doc, 3)
        naive = naive_reparse(chunks)
        incr = incremental(chunks)
        self.assertEqual(naive, incr)
        self.assertEqual(dict(naive), json.loads(doc))

    def test_run_bench_quick_structure(self) -> None:
        report = run_bench(quick=True, repeats=1)
        self.assertEqual(len(report.scaling), 2)
        self.assertEqual(report.memory.label, "1.3K")
        self.assertGreater(report.memory.naive_kib, report.memory.incremental_kib)
        self.assertGreater(report.chars_per_second, 0)
        payload = report.as_dict()
        self.assertEqual(set(payload), {"scaling", "memory", "chars_per_second"})


if __name__ == "__main__":
    unittest.main()
