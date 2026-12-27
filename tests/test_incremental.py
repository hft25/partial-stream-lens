"""Incremental invariance, result equivalence with a fresh parse, and sharing."""

from __future__ import annotations

import json
import random
import unittest

from pstream import PartialParser, to_plain


def _corpus() -> list[str]:
    docs = [
        '{"a": 1}',
        '{"title": "The Name of the Wind", "year": 2007, "ok": true}',
        '{"items": [{"n": "x", "q": 1}, {"n": "y", "q": 2.5, "note": null}], "total": -3}',
        '{"s": "quote \\" and backslash \\\\ and \\n newline", "u": "中文 😀 \\u0041"}',
        '{"n": [0, -1, 1.5, -0.0, 1e3, 6.02e-2], "b": [true, false, null]}',
        '{"mix": {"deep": [[[{"k": [{}]}]]]}}',
        '{"a": 1, "b": {"x": 1, "x": 2}, "c": [1, 2, 3]}',
        '{\n  "pretty" : [ 1 , 2 ] ,\n  "spaced" : { "k" : "v" }\n}',
        '{"text": "' + "lorem ipsum " * 30 + '", "tail": "end"}',
        '{"root": [1, 2, 3]}',
    ]
    rng = random.Random(7)

    def make(depth: int) -> object:
        kinds = ["int", "float", "str", "bool", "null"] + (["obj", "arr"] if depth else [])
        kind = rng.choice(kinds)
        if kind == "int":
            return rng.randint(-1000, 1000)
        if kind == "float":
            return round(rng.uniform(-50, 50), 3)
        if kind == "str":
            alphabet = "ab 中文😀\"\\\n{}[],:"
            return "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 12)))
        if kind == "bool":
            return rng.choice([True, False])
        if kind == "null":
            return None
        if kind == "obj":
            return {f"k{i}": make(depth - 1) for i in range(rng.randint(0, 3))}
        return [make(depth - 1) for _ in range(rng.randint(0, 3))]

    for _ in range(12):
        value = make(3)
        if not isinstance(value, dict):
            value = {"root": value}
        docs.append(json.dumps(value, ensure_ascii=rng.choice([True, False])))
    return docs


def _fresh_parse(text: str) -> object:
    parser = PartialParser()
    return to_plain(parser.feed(text))


class IncrementalInvarianceTests(unittest.TestCase):
    def test_every_prefix_matches_a_fresh_parse(self) -> None:
        for doc in _corpus():
            for chunk_size in (1, 2, 3, 5, 8, 17, 64):
                with self.subTest(doc=doc[:40], chunk=chunk_size):
                    parser = PartialParser()
                    prefix = ""
                    for start in range(0, len(doc), chunk_size):
                        delta = doc[start : start + chunk_size]
                        prefix += delta
                        got = parser.feed(delta)
                        expected = _fresh_parse(prefix)
                        self.assertEqual(got, expected, f"prefix={prefix!r}")
                        self.assertEqual(to_plain(got), expected)

    def test_final_snapshot_equals_json_loads(self) -> None:
        for doc in _corpus():
            with self.subTest(doc=doc[:40]):
                parser = PartialParser()
                for ch in doc:
                    snapshot = parser.feed(ch)
                self.assertEqual(to_plain(snapshot), json.loads(doc))
                self.assertEqual(parser.status, "done")

    def test_each_character_is_scanned_once(self) -> None:
        doc = '{"a": [1, 2, 3], "b": "hello world", "c": {"d": true}}'
        parser = PartialParser()
        for ch in doc:
            parser.feed(ch)
        self.assertEqual(parser.chars_scanned, len(doc))

    def test_untouched_subtrees_are_shared_between_snapshots(self) -> None:
        parser = PartialParser()
        parser.feed('{"head": {"x": [1, 2]}, "tail": "abc')
        first = parser.feed("def")
        second = parser.feed("ghi")
        # The whole "head" value is reused by reference; only the overlay on
        # "tail" changes.
        self.assertIs(first["head"], second["head"])
        self.assertEqual(second["head"], {"x": [1, 2]})
        self.assertEqual(second["tail"], "abcdefghi")
        self.assertNotEqual(first, second)

    def test_prefix_shares_nested_container_until_it_changes(self) -> None:
        parser = PartialParser()
        parser.feed('{"items": [{"a": 1}, {"b": ')
        snap1 = parser.feed("2")
        # Growing the in-flight element must not replace the committed parent
        # list contents: [ {"a": 1} ] is reused while only the overlay changes.
        snap2 = parser.feed("3")
        self.assertEqual(to_plain(snap1), {"items": [{"a": 1}, {"b": 2}]})
        self.assertEqual(to_plain(snap2), {"items": [{"a": 1}, {"b": 23}]})
        self.assertIs(snap1["items"][0], snap2["items"][0])

    def test_retraction_does_not_mutate_previous_snapshots(self) -> None:
        parser = PartialParser()
        snap_number = parser.feed('{"n": 1')
        self.assertEqual(to_plain(snap_number), {"n": 1})
        snap_dot = parser.feed(".")
        self.assertEqual(to_plain(snap_number), {"n": 1})  # old snapshot intact
        self.assertEqual(to_plain(snap_dot), {})
        snap_value = parser.feed("5")
        self.assertEqual(to_plain(snap_value), {"n": 1.5})

    def test_random_chunk_boundaries(self) -> None:
        rng = random.Random(99)
        for doc in _corpus()[:6]:
            parser = PartialParser()
            index = 0
            while index < len(doc):
                step = rng.randint(1, 6)
                delta = doc[index : index + step]
                index += step
                parser.feed(delta)
            self.assertEqual(to_plain(parser.snapshot()), json.loads(doc))

    def test_empty_feed_is_a_noop(self) -> None:
        parser = PartialParser()
        self.assertIsNone(parser.feed(""))
        parser.feed('{"a": 1')
        self.assertEqual(to_plain(parser.feed("")), {"a": 1})


if __name__ == "__main__":
    unittest.main()
