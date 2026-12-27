"""Tests for fill_missing / dig projections."""

from __future__ import annotations

import unittest

from pstream import PartialParser, dig, fill_missing, to_plain


class FillMissingTests(unittest.TestCase):
    def test_declared_fields_get_none_for_missing(self) -> None:
        parser = PartialParser()
        snapshot = parser.feed('{"title": "Hi", "items": [{"a": 1}')
        projected = fill_missing(snapshot, ["title", "items", "note"])
        self.assertEqual(projected, {
            "title": "Hi",
            "items": [{"a": 1}],
            "note": None,
        })

    def test_custom_default(self) -> None:
        snapshot = PartialParser().feed('{"a": 1}')
        self.assertEqual(fill_missing(snapshot, ["a", "b"], default=0), {"a": 1, "b": 0})

    def test_none_snapshot_everything_default(self) -> None:
        self.assertEqual(fill_missing(None, ["a", "b"]), {"a": None, "b": None})

    def test_undecalred_extra_policy(self) -> None:
        snapshot = PartialParser().feed('{"a": 1, "b": 2}')
        self.assertEqual(fill_missing(snapshot, ["a"]), {"a": 1})
        self.assertEqual(fill_missing(snapshot, ["a"], extra="keep"), {"a": 1, "b": 2})
        with self.assertRaises(ValueError):
            fill_missing(snapshot, ["a"], extra="whatever")

    def test_explicit_null_is_kept(self) -> None:
        snapshot = PartialParser().feed('{"a": null')
        projected = fill_missing(snapshot, ["a", "b"], default="missing")
        self.assertIsNone(projected["a"])
        self.assertEqual(projected["b"], "missing")

    def test_non_mapping_snapshot_rejected(self) -> None:
        with self.assertRaises(TypeError):
            fill_missing([1, 2], ["a"])

    def test_output_is_plain_and_detached(self) -> None:
        snapshot = PartialParser().feed('{"obj": {"x": [1, 2]}')
        projected = fill_missing(snapshot, ["obj"])
        self.assertEqual(projected["obj"], {"x": [1, 2]})
        self.assertIs(type(projected["obj"]), dict)
        self.assertIs(type(projected["obj"]["x"]), list)


class DigTests(unittest.TestCase):
    def test_nested_path(self) -> None:
        snapshot = PartialParser().feed('{"a": {"b": [10, {"c": "ok"}]}}')
        self.assertEqual(dig(snapshot, "a", "b", 0), 10)
        self.assertEqual(dig(snapshot, "a", "b", 1, "c"), "ok")
        self.assertEqual(to_plain(dig(snapshot, "a", "b", 1)), {"c": "ok"})

    def test_missing_paths_return_default(self) -> None:
        snapshot = PartialParser().feed('{"a": {"b": [1]}}')
        self.assertEqual(dig(snapshot, "a", "zzz", default="d"), "d")
        self.assertEqual(dig(snapshot, "a", "b", 5, default="d"), "d")
        self.assertEqual(dig(snapshot, "a", 0, default="d"), "d")  # type mismatch
        self.assertEqual(dig(snapshot, 0, default="d"), "d")
        self.assertIsNone(dig(None, "a"))
        self.assertIsNone(dig(snapshot, "a", "b", 3))
        self.assertEqual(dig(snapshot, "a", "b", 3, default=-1), -1)

    def test_empty_path_returns_plain_value(self) -> None:
        snapshot = PartialParser().feed('{"a": [1]}')
        self.assertEqual(dig(snapshot), {"a": [1]})
        self.assertIs(type(dig(snapshot)), dict)


if __name__ == "__main__":
    unittest.main()
