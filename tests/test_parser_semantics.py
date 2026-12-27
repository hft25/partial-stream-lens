"""Grammar-level semantics: every prefix of a valid JSON text has a snapshot.

Expected values mirror jiter's ``partial_mode="trailing-strings"`` behaviour on
the same prefixes (see ``scripts/oracle_upstream.py`` for the exhaustive
prefix-by-prefix comparison against the real jiter).
"""

from __future__ import annotations

import unittest

from pstream import PartialParser, to_plain


def snap(text: str, **kwargs: object) -> object:
    parser = PartialParser(**kwargs)  # type: ignore[arg-type]
    return to_plain(parser.feed(text))


class StringPrefixTests(unittest.TestCase):
    def test_trailing_string_is_completed(self) -> None:
        self.assertEqual(snap('{"a": "xy'), {"a": "xy"})
        self.assertEqual(snap('{"a": "'), {"a": ""})
        self.assertEqual(snap('{"a": "héllo 😀'), {"a": "héllo 😀"})

    def test_dangling_escape_is_hidden(self) -> None:
        self.assertEqual(snap('{"a": "x\\'), {"a": "x"})
        self.assertEqual(snap('{"a": "x\\u'), {"a": "x"})
        self.assertEqual(snap('{"a": "x\\u00'), {"a": "x"})

    def test_complete_escapes_decode(self) -> None:
        self.assertEqual(snap('{"a": "x\\n'), {"a": "x\n"})
        self.assertEqual(snap('{"a": "x\\"'), {"a": 'x"'})
        self.assertEqual(snap('{"a": "x\\/'), {"a": "x/"})
        self.assertEqual(snap('{"a": "x\\u0041'), {"a": "xA"})
        self.assertEqual(snap('{"a": "x\\u00e9'), {"a": "xé"})

    def test_surrogate_pair_waits_for_its_partner(self) -> None:
        self.assertEqual(snap('{"a": "\\ud83d'), {"a": ""})
        self.assertEqual(snap('{"a": "\\ud83d\\'), {"a": ""})
        self.assertEqual(snap('{"a": "\\ud83d\\ude00'), {"a": "😀"})
        self.assertEqual(snap('{"a": "\\ud83d\\u'), {"a": ""})
        self.assertEqual(snap('{"a": "\\ud83d\\ude00!'), {"a": "😀!"})

    def test_lone_escaped_surrogate_becomes_replacement(self) -> None:
        self.assertEqual(snap('{"a": "\\ud83d\\u0041'), {"a": "\ufffdA"})
        self.assertEqual(snap('{"a": "\\ude00'), {"a": "\ufffd"})

    def test_pending_key_is_not_shown(self) -> None:
        self.assertEqual(snap('{"a"'), {})
        self.assertEqual(snap('{"a":'), {})
        self.assertEqual(snap('{"ab'), {})
        self.assertEqual(snap('{"a": 1, "b'), {"a": 1})


class ContainerPrefixTests(unittest.TestCase):
    def test_open_containers_close_implicitly(self) -> None:
        self.assertEqual(snap("{"), {})
        self.assertEqual(snap('{"a": {'), {"a": {}})
        self.assertEqual(snap('{"a": ['), {"a": []})
        self.assertEqual(snap('{"a": [1, 2'), {"a": [1, 2]})
        self.assertEqual(snap('{"a": {"b": [1, {"c": "x'), {"a": {"b": [1, {"c": "x"}]}})

    def test_trailing_comma_contributes_nothing(self) -> None:
        self.assertEqual(snap("[1, 2,", start="any"), [1, 2])
        self.assertEqual(snap('{"a": 1, '), {"a": 1})
        self.assertEqual(snap('{"a": 1, "b": [true, '), {"a": 1, "b": [True]})

    def test_root_may_be_any_value_with_start_any(self) -> None:
        self.assertEqual(snap("[1, 2", start="any"), [1, 2])
        self.assertEqual(snap('"abc', start="any"), "abc")
        self.assertEqual(snap("12", start="any"), 12)
        self.assertEqual(snap("true", start="any"), True)
        self.assertEqual(snap("  [", start="any"), [])

    def test_root_object_is_required_by_default(self) -> None:
        parser = PartialParser()
        self.assertIsNone(parser.feed("[1, 2"))
        self.assertEqual(parser.status, "preamble")

    def test_invalid_start_argument(self) -> None:
        with self.assertRaises(ValueError):
            PartialParser(start="array")


class LiteralPrefixTests(unittest.TestCase):
    def test_complete_literal_is_visible_immediately(self) -> None:
        self.assertEqual(snap('{"a": true'), {"a": True})
        self.assertEqual(snap('{"a": false'), {"a": False})
        self.assertEqual(snap('{"a": null'), {"a": None})

    def test_incomplete_literal_is_hidden(self) -> None:
        self.assertEqual(snap('{"a": t'), {})
        self.assertEqual(snap('{"a": tr'), {})
        self.assertEqual(snap('{"a": tru'), {})
        self.assertEqual(snap('{"a": fals'), {})
        self.assertEqual(snap('{"a": nul'), {})

    def test_literal_in_array(self) -> None:
        self.assertEqual(snap("[true, fal", start="any"), [True])
        self.assertEqual(snap("[true, false", start="any"), [True, False])


class NumberPrefixTests(unittest.TestCase):
    def test_complete_numbers(self) -> None:
        self.assertEqual(snap('{"a": 1'), {"a": 1})
        self.assertEqual(snap('{"a": -1'), {"a": -1})
        self.assertEqual(snap('{"a": 0'), {"a": 0})
        self.assertEqual(snap('{"a": 1.5'), {"a": 1.5})
        self.assertEqual(snap('{"a": 1.5e-3'), {"a": 0.0015})
        self.assertEqual(snap('{"a": 1e+2'), {"a": 100.0})
        self.assertEqual(snap('{"a": 1E2'), {"a": 100.0})
        self.assertEqual(snap('{"a": 123456789012345678901234567890'),
                         {"a": 123456789012345678901234567890})

    def test_number_types(self) -> None:
        self.assertIs(type(snap('{"a": 1')["a"]), int)  # type: ignore[index]
        self.assertIs(type(snap('{"a": 1.0')["a"]), float)  # type: ignore[index]
        self.assertEqual(snap('{"a": -0'), {"a": 0})
        self.assertEqual(snap('{"a": -0.0'), {"a": -0.0})

    def test_incomplete_numbers_are_hidden_before_the_member(self) -> None:
        self.assertEqual(snap('{"a": 1.'), {})
        self.assertEqual(snap('{"a": 1e'), {})
        self.assertEqual(snap('{"a": 1e+'), {})
        self.assertEqual(snap('{"a": -'), {})
        self.assertEqual(snap('{"a": 1, "b": 2.'), {"a": 1})
        self.assertEqual(snap("[1, 2.", start="any"), [1])

    def test_closing_delimiter_completes_a_number(self) -> None:
        self.assertEqual(snap('{"a": 1e2}'), {"a": 100.0})
        self.assertEqual(snap("[1.5]", start="any"), [1.5])
        self.assertEqual(snap('{"a": 1, "b": 2'), {"a": 1, "b": 2})

    def test_snapshot_retracts_then_restores(self) -> None:
        parser = PartialParser()
        seen = []
        for ch in '{"n": 1.5e2}':
            seen.append(to_plain(parser.feed(ch)))
        # '1' visible -> '.' retracts -> '1.5' visible -> 'e' retracts -> '1.5e2' visible
        self.assertEqual(seen[5], {})  # ' '
        self.assertEqual(seen[6], {"n": 1})  # '1'
        self.assertEqual(seen[7], {})  # '.'
        self.assertEqual(seen[8], {"n": 1.5})  # '5'
        self.assertEqual(seen[9], {})  # 'e'
        self.assertEqual(seen[10], {"n": 150.0})  # '2'
        self.assertEqual(seen[11], {"n": 150.0})  # '}'
        self.assertEqual(parser.status, "done")


class ObjectShapeTests(unittest.TestCase):
    def test_duplicate_keys_last_wins(self) -> None:
        self.assertEqual(snap('{"a": 1, "a": 2'), {"a": 2})
        self.assertEqual(snap('{"a": 1, "b": 9, "a": "x'), {"a": "x", "b": 9})
        # last-wins keeps the first insertion position
        self.assertEqual(list(snap('{"a": 1, "b": 9, "a": "x')), ["a", "b"])  # type: ignore[arg-type]

    def test_overlay_duplicate_pending_key(self) -> None:
        self.assertEqual(snap('{"a": 1, "a": "x'), {"a": "x"})
        self.assertEqual(snap('{"a": 1, "a": '), {"a": 1})
        self.assertEqual(snap('{"a": 1, "a": tr'), {"a": 1})

    def test_whitespace(self) -> None:
        self.assertEqual(snap('  \n { "a" :\n 1'), {"a": 1})
        self.assertEqual(snap('{"a":\t"x'), {"a": "x"})

    def test_trailing_text_after_root_is_ignored(self) -> None:
        self.assertEqual(snap('{"a": 1}extra'), {"a": 1})
        self.assertEqual(snap('{"a": 1}}'), {"a": 1})
        self.assertEqual(snap('{"a": 1}\n```'), {"a": 1})

    def test_nested_mixed(self) -> None:
        text = '{"x": [{"y": "z"}, true, null, -2.5e1], "w": {"in": [1]}}'
        self.assertEqual(snap(text), {
            "x": [{"y": "z"}, True, None, -25.0],
            "w": {"in": [1]},
        })


if __name__ == "__main__":
    unittest.main()
