"""Invalid input handling: status becomes ``invalid`` and snapshots stay ``None``."""

from __future__ import annotations

import unittest

from pstream import PartialParser


class InvalidInputTests(unittest.TestCase):
    INVALID = [
        '{"a": ]',
        '{"a": 01',
        '{"a": 1.2.3',
        '{"a": truex',
        '{"a": "\\q',
        '{"a": "line\nbreak"',
        '{"a": "\x01"',
        "{a: 1}",
        "{'a': 1}",
        '{"a": 1,}',
        "{,}",
        '{"a": 1 "b": 2',
        '{"a": 1., "b": 2}',
        '{"a": 1e, "b": 2}',
        '{"a": -x',
        '{"a": 1]',
        "}",
        '{"a": "\\u12zz',
    ]

    def test_invalid_texts_yield_none_and_sticky_status(self) -> None:
        for text in self.INVALID:
            with self.subTest(text=text):
                parser = PartialParser(start="any")
                snapshot = parser.feed(text)
                self.assertIsNone(snapshot)
                self.assertEqual(parser.status, "invalid")
                # Once invalid, later input cannot heal the parse.
                self.assertIsNone(parser.feed('{"b": 2}'))
                self.assertEqual(parser.status, "invalid")

    def test_partial_valid_prefix_is_not_invalid(self) -> None:
        parser = PartialParser()
        self.assertEqual(parser.feed('{"a": 1'), {"a": 1})
        self.assertEqual(parser.status, "streaming")
        self.assertEqual(parser.feed("0"), {"a": 10})  # "10" is a valid number
        self.assertEqual(parser.status, "streaming")
        self.assertEqual(parser.feed(", \"b\": tr"), {"a": 10})
        self.assertEqual(parser.feed("ue"), {"a": 10, "b": True})
        self.assertEqual(parser.status, "streaming")

    def test_leading_zero_is_rejected(self) -> None:
        parser = PartialParser()
        self.assertEqual(parser.feed('{"a": 0'), {"a": 0})
        self.assertEqual(parser.status, "streaming")
        self.assertIsNone(parser.feed("1"))
        self.assertEqual(parser.status, "invalid")

    def test_error_inside_string_detected_mid_token(self) -> None:
        parser = PartialParser()
        self.assertEqual(parser.feed('{"a": "ok'), {"a": "ok"})
        self.assertEqual(parser.status, "streaming")
        self.assertIsNone(parser.feed("\x02"))
        self.assertEqual(parser.status, "invalid")

    def test_complete_value_then_garbage_is_not_invalid(self) -> None:
        parser = PartialParser()
        self.assertEqual(parser.feed('{"a": 1}'), {"a": 1})
        self.assertEqual(parser.status, "done")
        self.assertEqual(parser.feed("garbage ]["), {"a": 1})
        self.assertEqual(parser.status, "done")

    def test_incomplete_number_at_delimiter_is_invalid(self) -> None:
        parser = PartialParser()
        parser.feed('{"a": 1.')
        self.assertEqual(parser.status, "streaming")
        parser.feed(",")
        self.assertEqual(parser.status, "invalid")
        self.assertIsNone(parser.snapshot())


if __name__ == "__main__":
    unittest.main()
