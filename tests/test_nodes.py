"""Tests for the immutable snapshot nodes (overlay semantics and sharing)."""

from __future__ import annotations

import unittest

from pstream.nodes import MISSING, FrozenArray, FrozenObject, to_plain


class FrozenObjectTests(unittest.TestCase):
    def test_plain_mapping_behaviour(self) -> None:
        node = FrozenObject({"a": 1, "b": [2, 3]})
        self.assertEqual(node["a"], 1)
        self.assertEqual(list(node), ["a", "b"])
        self.assertEqual(len(node), 2)
        self.assertIn("b", node)
        self.assertNotIn("c", node)
        self.assertEqual(node.get("c", "fallback"), "fallback")
        self.assertEqual(sorted(node.keys()), ["a", "b"])
        self.assertEqual(dict(node.items()), {"a": 1, "b": [2, 3]})

    def test_equality_against_plain_dict(self) -> None:
        node = FrozenObject({"a": 1, "b": FrozenObject({"c": 2})})
        self.assertEqual(node, {"a": 1, "b": {"c": 2}})
        self.assertEqual({"a": 1, "b": {"c": 2}}, node)
        self.assertNotEqual(node, {"a": 1})
        self.assertNotEqual(node, {"a": 1, "b": {"c": 3}})
        self.assertNotEqual(node, [("a", 1)])

    def test_overlay_new_key_is_appended(self) -> None:
        node = FrozenObject({"a": 1}, "b", 2)
        self.assertEqual(list(node), ["a", "b"])
        self.assertEqual(len(node), 2)
        self.assertEqual(node, {"a": 1, "b": 2})

    def test_overlay_existing_key_replaces_in_place(self) -> None:
        # JSON duplicate key: last value wins, first position stays.
        node = FrozenObject({"a": 1, "b": 2}, "a", 9)
        self.assertEqual(list(node), ["a", "b"])
        self.assertEqual(len(node), 2)
        self.assertEqual(node["a"], 9)
        self.assertEqual(node, {"a": 9, "b": 2})

    def test_overlay_can_be_json_null(self) -> None:
        node = FrozenObject({"a": 1}, "b", None)
        self.assertIsNone(node["b"])
        self.assertEqual(len(node), 2)
        self.assertEqual(node, {"a": 1, "b": None})

    def test_stacked_overlays(self) -> None:
        inner = FrozenObject({"x": 1}, "y", FrozenArray((2,), 3))
        outer = FrozenObject({"a": inner, "b": 0}, "a", inner)
        self.assertEqual(outer, {"a": {"x": 1, "y": [2, 3]}, "b": 0})
        self.assertEqual(outer["a"]["y"][1], 3)

    def test_to_plain_and_repr(self) -> None:
        node = FrozenObject({"a": FrozenArray((FrozenObject({"k": "v"}), 1.5))})
        self.assertEqual(to_plain(node), {"a": [{"k": "v"}, 1.5]})
        self.assertEqual(repr(node), "{'a': [{'k': 'v'}, 1.5]}")

    def test_missing_is_not_none(self) -> None:
        self.assertIsNot(MISSING, None)
        node = FrozenObject({}, "k", None)
        self.assertIsNone(node["k"])
        self.assertEqual(len(node), 1)


class FrozenArrayTests(unittest.TestCase):
    def test_sequence_behaviour(self) -> None:
        node = FrozenArray((1, 2), 3)
        self.assertEqual(len(node), 3)
        self.assertEqual(list(node), [1, 2, 3])
        self.assertEqual(node[0], 1)
        self.assertEqual(node[-1], 3)
        self.assertEqual(node[1:], (2, 3))
        with self.assertRaises(IndexError):
            _ = node[3]
        with self.assertRaises(IndexError):
            _ = node[-4]

    def test_equality(self) -> None:
        node = FrozenArray((1, 2), 3)
        self.assertEqual(node, [1, 2, 3])
        self.assertEqual([1, 2, 3], node)
        self.assertEqual(node, (1, 2, 3))
        self.assertNotEqual(node, [1, 2])
        self.assertNotEqual(node, "[1, 2, 3]")

    def test_without_overlay(self) -> None:
        node = FrozenArray(())
        self.assertEqual(len(node), 0)
        self.assertEqual(node, [])
        with self.assertRaises(IndexError):
            _ = node[0]

    def test_nested_nodes_convert(self) -> None:
        node = FrozenArray((FrozenObject({"a": 1}), FrozenArray((), None)))
        self.assertEqual(to_plain(node), [{"a": 1}, [None]])
        self.assertEqual(node, [{"a": 1}, [None]])


if __name__ == "__main__":
    unittest.main()
