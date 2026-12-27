"""Preamble handling: prose, the ```` ```json ```` fence, and streaming edges."""

from __future__ import annotations

import json
import unittest

from pstream import PartialParser, to_plain


class PreambleTests(unittest.TestCase):
    def test_no_brace_stays_in_preamble(self) -> None:
        parser = PartialParser()
        self.assertIsNone(parser.feed(""))
        self.assertIsNone(parser.feed("   \n"))
        self.assertIsNone(parser.feed("Sure, here is your JSON:"))
        self.assertEqual(parser.status, "preamble")

    def test_prose_then_object(self) -> None:
        parser = PartialParser()
        seen = [
            parser.feed("Sure, here is"),
            parser.feed(" your JSON:\n"),
            parser.feed('{"a"'),
            parser.feed(": 1"),
        ]
        self.assertEqual(seen[:3], [None, None, {}])
        self.assertEqual(to_plain(seen[3]), {"a": 1})
        self.assertEqual(parser.status, "streaming")

    def test_code_fence(self) -> None:
        parser = PartialParser()
        self.assertIsNone(parser.feed("```json\n"))
        self.assertEqual(parser.status, "preamble")
        self.assertEqual(to_plain(parser.feed('{"a": 1')), {"a": 1})
        self.assertEqual(parser.status, "streaming")

    def test_fence_split_across_deltas(self) -> None:
        parser = PartialParser()
        for delta in ["Here you go:\n`", "`", "`js", "on\n", "{", '"a"', ": 2"]:
            snapshot = parser.feed(delta)
        self.assertEqual(to_plain(snapshot), {"a": 2})

    def test_prose_with_brace_before_fence_uses_first_brace(self) -> None:
        # Streaming decision: once the body starts at the first '{', a later
        # fence is ordinary content (it is never treated as a restart signal).
        parser = PartialParser()
        parser.feed('look: {"a": 1}')
        self.assertEqual(parser.status, "done")
        parser.feed(' ```json\n{"b": 2}')
        self.assertEqual(to_plain(parser.snapshot()), {"a": 1})

    def test_fence_inside_a_json_string_does_not_hijack_the_parse(self) -> None:
        doc = json.dumps({"code": "```json\n{\"a\": 1}", "note": "hello"})
        parser = PartialParser()
        snapshot = None
        for ch in doc:
            snapshot = parser.feed(ch)
        self.assertEqual(to_plain(snapshot), json.loads(doc))
        self.assertEqual(parser.status, "done")

    def test_fence_inside_earlier_string_value(self) -> None:
        doc = json.dumps({"s": "x ```json y", "n": [1, 2]})
        parser = PartialParser()
        for ch in doc:
            parser.feed(ch)
        self.assertEqual(to_plain(parser.snapshot()), json.loads(doc))

    def test_bare_fence_without_object(self) -> None:
        parser = PartialParser()
        self.assertIsNone(parser.feed("```json\n"))
        self.assertIsNone(parser.feed("no json at all"))
        self.assertEqual(parser.status, "preamble")

    def test_fence_followed_by_prose_then_brace(self) -> None:
        parser = PartialParser()
        self.assertIsNone(parser.feed("```json\n"))
        self.assertIsNone(parser.feed("still prose\n"))
        self.assertEqual(to_plain(parser.feed('{"k": [1, 2')), {"k": [1, 2]})


if __name__ == "__main__":
    unittest.main()
