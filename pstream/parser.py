"""Single-pass, resumable tolerant JSON parser for growing text streams.

Why this exists
---------------
A structured-output stream hands us one text delta at a time.  The usual way to
show a partial model is to re-parse the whole accumulated text after every
delta (``jiter.from_json(text, partial_mode="trailing-strings")``).  That is
correct but re-scans O(document) characters per delta, i.e. O(deltas x
document) for the stream, and materialises a fresh copy of the whole partial
value every time.

``PartialParser`` instead keeps the grammar state between deltas and scans each
character exactly once.  ``feed(delta)`` returns an immutable snapshot
(:mod:`pstream.nodes`) of everything parseable so far, with semantics matched
against jiter's ``trailing-strings`` partial mode for prefixes of valid JSON:

* an unterminated trailing **string** is completed with the characters decoded
  so far (dangling ``\\``, incomplete ``\\uXXXX`` and a pending high surrogate
  are simply not shown yet);
* an unterminated **container** is closed implicitly (missing ``}`` / ``]``);
* an in-flight number or literal (``1.``, ``1e``, ``tru``) is hidden: the parser
  falls back to the state before that value, so a snapshot can *retract* the
  last value and show it again once the token completes (``1`` -> ``{}`` for
  ``1.`` -> ``{"a": 1.5}``);
* a trailing comma, a pending key or a pending ``:`` contribute nothing;
* duplicate keys are resolved last-wins;
* text after a complete root value is ignored, as jiter does.

Tolerated, documented supersets of the upstream helper:

* any JSON root value is supported (not only objects);
* the ```` ```json ```` fence is recognised only in the *preamble* while
  streaming.  Re-scanning the whole text on every delta (what a stateless
  stripper has to do) also matches fences that appear inside a JSON string
  value, which hijacks the parse; this parser never does that.

Anything violating JSON syntax sets ``status = "invalid"``; ``feed`` then keeps
returning ``None`` (mirroring "partial parse failed -> yield nothing").
"""

from __future__ import annotations

import re
from typing import Any

from .nodes import MISSING, FrozenArray, FrozenObject

# Fast paths: runs of ordinary characters are consumed in C instead of one
# Python iteration per character.  Only runs that cannot change state qualify.
_STR_RUN = re.compile(r'[^"\\\x00-\x1f]+')
_WS_RUN = re.compile(r"[ \t\n\r]+")

# ---------------------------------------------------------------------------
# States
# ---------------------------------------------------------------------------
_STATUS_PREAMBLE = "preamble"
_STATUS_STREAMING = "streaming"
_STATUS_DONE = "done"
_STATUS_INVALID = "invalid"

_KIND_ROOT = 0
_KIND_OBJ = 1
_KIND_ARR = 2

_ROOT_VALUE = 0
_ROOT_DONE = 1
_OBJ_FIRST = 2  # right after '{': key or '}'
_OBJ_KEY = 3  # after ',': a key is required
_OBJ_COLON = 4  # after a key: ':'
_OBJ_VALUE = 5  # after ':': a value is required
_OBJ_AFTER = 6  # after a member value: ',' or '}'
_ARR_FIRST = 7  # right after '[': value or ']'
_ARR_EXPECT = 8  # after ',': a value is required (no trailing comma)
_ARR_AFTER = 9  # after an item: ',' or ']'

_WS = frozenset(" \t\n\r")
_JSON_DELIMS = frozenset(" \t\n\r,]}")  # characters that terminate a scalar token
_HEX = frozenset("0123456789abcdefABCDEF")
_SIMPLE_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}
_LITERALS = {"true": True, "false": False, "null": None}

# Number DFA states.
_NUM_SIGN = 0  # '-'
_NUM_ZERO = 1  # leading '0'
_NUM_INT = 2  # integer digits
_NUM_DOT = 3  # '.', needs a digit
_NUM_FRAC = 4  # fractional digits
_NUM_E = 5  # 'e'/'E', needs sign or digit
_NUM_ESIGN = 6  # exponent sign, needs a digit
_NUM_EXP = 7  # exponent digits
_NUM_COMPLETE = frozenset((_NUM_ZERO, _NUM_INT, _NUM_FRAC, _NUM_EXP))

_FENCE = "```json"


class _Frame:
    """One open container (or the synthetic root frame)."""

    __slots__ = ("kind", "state", "data", "raw", "pending_key", "value")

    def __init__(self, kind: int, state: int) -> None:
        self.kind = kind
        self.state = state
        self.data: Any = {} if kind == _KIND_OBJ else ([] if kind == _KIND_ARR else None)
        self.raw: tuple[Any, ...] | dict[str, Any] | None = None
        self.pending_key: str | None = None
        self.value: Any = MISSING

    def committed_tuple(self) -> tuple[Any, ...]:
        """Cached tuple of committed items (rebuilt only after a commit)."""
        if self.raw is None:
            self.raw = tuple(self.data)
        return self.raw  # type: ignore[return-value]

    def committed_dict(self) -> dict[str, Any]:
        """Cached copy of committed members (rebuilt only after a commit)."""
        if self.raw is None:
            self.raw = dict(self.data)
        return self.raw  # type: ignore[return-value]


class PartialParser:
    """Incremental tolerant JSON parser.

    Feed text with :meth:`feed`; each call returns an immutable snapshot of the
    value parsed so far, or ``None`` while there is nothing to show yet (still
    in the preamble, or the text is not a valid JSON prefix).
    """

    def __init__(self, *, start: str = "object") -> None:
        """Create a parser.

        Args:
            start: Where the JSON body begins.  ``"object"`` (default, the
                upstream helper's contract) waits for the first ``{`` after an
                optional prose / ```` ```json ```` preamble.  ``"any"`` treats
                the first non-whitespace character as the start of the root
                value, enabling array and scalar roots.
        """
        if start not in ("object", "any"):
            raise ValueError("start must be 'object' or 'any'")
        self._start = start
        self._status = _STATUS_PREAMBLE
        self._preamble = ""
        self._frames: list[_Frame] = []
        # Scalar token state.  At most one of these groups is active.
        self._tok_kind: str | None = None
        self._s_chars: list[str] = []
        self._s_escape = False
        self._s_hex: str | None = None
        self._s_high = 0
        self._s_is_key = False
        self._lit_buf = ""
        self._lit_target = ""
        self._num_buf = ""
        self._num_state = _NUM_SIGN
        self._char_count = 0  # characters accepted into the JSON text

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    @property
    def status(self) -> str:
        """One of ``preamble`` / ``streaming`` / ``done`` / ``invalid``."""
        return self._status

    @property
    def chars_scanned(self) -> int:
        """Number of characters handed to the JSON state machine so far."""
        return self._char_count

    def feed(self, delta: str) -> Any:  # noqa: ANN401
        """Consume ``delta`` and return the snapshot after it (or ``None``)."""
        if not delta:
            return self.snapshot()
        if self._status == _STATUS_PREAMBLE:
            self._preamble += delta
            if self._start == "object":
                start_index = _locate_json_start(self._preamble)
            else:
                start_index = _first_non_ws(self._preamble)
            if start_index is None:
                return None
            rest = self._preamble[start_index:]
            self._preamble = ""
            self._status = _STATUS_STREAMING
            self._frames = [_Frame(_KIND_ROOT, _ROOT_VALUE)]
            self._stream_text(rest)
        elif self._status != _STATUS_INVALID:
            self._stream_text(delta)
        return self.snapshot()

    def _stream_text(self, text: str) -> None:
        """Advance the machine over ``text`` in runs where possible."""
        index = 0
        size = len(text)
        while index < size and self._status == _STATUS_STREAMING:
            token = self._tok_kind
            if token == "str":
                new_index = self._stream_string(text, index)
                self._char_count += new_index - index
                index = new_index
            elif token is None:
                # Skip whitespace between tokens as one run.
                if text[index] in _WS:
                    match = _WS_RUN.match(text, index)
                    if match is not None:
                        self._char_count += match.end() - index
                        index = match.end()
                        continue
                self._advance(text[index])
                self._char_count += 1
                index += 1
            else:
                self._advance(text[index])
                self._char_count += 1
                index += 1

    def _stream_string(self, text: str, index: int) -> int:
        """Consume the longest plain run inside a string token."""
        if not self._s_escape and self._s_hex is None:
            match = _STR_RUN.match(text, index)
            if match is not None:
                self._s_chars.append(match.group())
                return match.end()
        self._advance_string(text[index])
        return index + 1

    def snapshot(self) -> Any:  # noqa: ANN401
        """Snapshot of the current state without consuming input."""
        status = self._status
        if status == _STATUS_PREAMBLE or status == _STATUS_INVALID:
            return None
        frames = self._frames
        if status == _STATUS_DONE:
            value = frames[0].value
            return None if value is MISSING else value

        pending = self._pending_scalar()
        if len(frames) == 1:
            # Root scalar in flight (no container has been opened).
            return None if pending is MISSING else pending

        # Build the view from the deepest open container outwards.  Each level
        # adds one overlay wrapper and shares the cached committed base.
        deepest = frames[-1]
        if deepest.kind == _KIND_ARR:
            node: Any = FrozenArray(deepest.committed_tuple(), pending)
        elif pending is MISSING:
            node = FrozenObject(deepest.committed_dict())
        else:
            key = deepest.pending_key
            if key is None:  # pragma: no cover - defensive, grammar prevents it
                node = FrozenObject(deepest.committed_dict())
            else:
                node = FrozenObject(deepest.committed_dict(), key, pending)

        for index in range(len(frames) - 2, 0, -1):
            parent = frames[index]
            if parent.kind == _KIND_ARR:
                node = FrozenArray(parent.committed_tuple(), node)
            else:
                key = parent.pending_key
                if key is None:  # pragma: no cover - defensive
                    node = FrozenObject(parent.committed_dict())
                else:
                    node = FrozenObject(parent.committed_dict(), key, node)
        return node

    # ------------------------------------------------------------------
    # State machine
    # ------------------------------------------------------------------
    def _advance(self, ch: str) -> None:
        if self._status != _STATUS_STREAMING:
            return
        if self._tok_kind is not None:
            if self._tok_kind == "str":
                self._advance_string(ch)
            elif self._tok_kind == "lit":
                self._advance_literal(ch)
            else:
                self._advance_number(ch)
            return

        frame = self._frames[-1]
        state = frame.state
        if state == _ROOT_DONE:
            # Trailing text after a complete root value is ignored (jiter does
            # the same: it stops after the first value).
            self._status = _STATUS_DONE
            return
        if ch in _WS:
            return

        if state == _OBJ_FIRST:
            if ch == "}":
                self._close_container()
            elif ch == '"':
                self._begin_string(is_key=True)
            else:
                self._invalid()
        elif state == _OBJ_KEY:
            if ch == '"':
                self._begin_string(is_key=True)
            else:
                self._invalid()
        elif state == _OBJ_COLON:
            if ch == ":":
                frame.state = _OBJ_VALUE
            else:
                self._invalid()
        elif state == _OBJ_VALUE:
            self._begin_value(ch)
        elif state == _OBJ_AFTER:
            if ch == ",":
                frame.state = _OBJ_KEY
            elif ch == "}":
                self._close_container()
            else:
                self._invalid()
        elif state == _ARR_FIRST:
            if ch == "]":
                self._close_container()
            else:
                self._begin_value(ch)
        elif state == _ARR_EXPECT:
            self._begin_value(ch)
        elif state == _ARR_AFTER:
            if ch == ",":
                frame.state = _ARR_EXPECT
            elif ch == "]":
                self._close_container()
            else:
                self._invalid()
        elif state == _ROOT_VALUE:
            self._begin_value(ch)
        else:  # pragma: no cover - defensive
            self._invalid()

    def _begin_value(self, ch: str) -> None:
        """Route the first character of a value to its token / container."""
        if ch == "{":
            self._frames.append(_Frame(_KIND_OBJ, _OBJ_FIRST))
        elif ch == "[":
            self._frames.append(_Frame(_KIND_ARR, _ARR_FIRST))
        elif ch == '"':
            self._begin_string(is_key=False)
        elif ch == "t":
            self._begin_literal("true", ch)
        elif ch == "f":
            self._begin_literal("false", ch)
        elif ch == "n":
            self._begin_literal("null", ch)
        elif ch == "-":
            self._tok_kind = "num"
            self._num_buf = "-"
            self._num_state = _NUM_SIGN
        elif "0" <= ch <= "9":
            self._tok_kind = "num"
            self._num_buf = ch
            self._num_state = _NUM_ZERO if ch == "0" else _NUM_INT
        else:
            self._invalid()

    def _close_container(self) -> None:
        frame = self._frames.pop()
        if frame.kind == _KIND_ARR:
            node: Any = FrozenArray(frame.committed_tuple())
        else:
            node = FrozenObject(frame.committed_dict())
        self._commit(node)

    def _commit(self, node: Any) -> None:  # noqa: ANN401
        """Attach a completed value to the innermost open container."""
        frame = self._frames[-1]
        kind = frame.kind
        if kind == _KIND_ROOT:
            frame.value = node
            frame.state = _ROOT_DONE
            self._status = _STATUS_DONE
        elif kind == _KIND_OBJ:
            key = frame.pending_key
            if key is None:  # pragma: no cover - defensive
                self._invalid()
                return
            frame.data[key] = node
            frame.pending_key = None
            frame.raw = None
            frame.state = _OBJ_AFTER
        else:
            frame.data.append(node)
            frame.raw = None
            frame.state = _ARR_AFTER

    # ------------------------------------------------------------------
    # Strings
    # ------------------------------------------------------------------
    def _begin_string(self, *, is_key: bool) -> None:
        self._tok_kind = "str"
        self._s_chars = []
        self._s_escape = False
        self._s_hex = None
        self._s_high = 0
        self._s_is_key = is_key

    def _advance_string(self, ch: str) -> None:
        if self._s_hex is not None:
            if ch not in _HEX:
                self._invalid()
                return
            self._s_hex += ch
            if len(self._s_hex) == 4:
                codepoint = int(self._s_hex, 16)
                self._s_hex = None
                self._emit_codepoint(codepoint)
            return
        if self._s_escape:
            self._s_escape = False
            if ch == "u":
                self._s_hex = ""
            else:
                mapped = _SIMPLE_ESCAPES.get(ch)
                if mapped is None:
                    self._invalid()
                else:
                    self._s_chars.append(mapped)
            return
        if ch == "\\":
            self._s_escape = True
        elif ch == '"':
            self._finish_string()
        elif ord(ch) < 0x20:
            # Raw control characters are invalid inside JSON strings.
            self._invalid()
        else:
            self._s_chars.append(ch)

    def _emit_codepoint(self, codepoint: int) -> None:
        high = self._s_high
        if high:
            if 0xDC00 <= codepoint <= 0xDFFF:
                combined = 0x10000 + ((high - 0xD800) << 10) + (codepoint - 0xDC00)
                self._s_chars.append(chr(combined))
                self._s_high = 0
                return
            # A pending high surrogate not followed by a low one is replaced.
            self._s_chars.append("\ufffd")
            self._s_high = 0
        if 0xD800 <= codepoint <= 0xDBFF:
            # Hold the high surrogate back until its partner shows up; a
            # truncated stream must not display half an emoji.
            self._s_high = codepoint
        elif 0xDC00 <= codepoint <= 0xDFFF:
            self._s_chars.append("\ufffd")
        else:
            self._s_chars.append(chr(codepoint))

    def _finish_string(self) -> None:
        value = "".join(self._s_chars)
        is_key = self._s_is_key
        self._tok_kind = None
        self._s_chars = []
        self._s_is_key = False
        frame = self._frames[-1]
        if is_key:
            frame.pending_key = value
            frame.state = _OBJ_COLON
        else:
            self._commit(value)

    # ------------------------------------------------------------------
    # Literals
    # ------------------------------------------------------------------
    def _begin_literal(self, target: str, first_char: str) -> None:
        self._tok_kind = "lit"
        # ``first_char`` has already been consumed by ``_begin_value``.
        self._lit_buf = first_char
        self._lit_target = target

    def _advance_literal(self, ch: str) -> None:
        buf = self._lit_buf
        target = self._lit_target
        if buf == target:
            # Completed literal: only a delimiter may follow.
            if ch in _JSON_DELIMS:
                self._tok_kind = None
                self._commit(_LITERALS[target])
                self._advance(ch)
            else:
                self._invalid()
            return
        buf += ch
        if not target.startswith(buf):
            self._invalid()
            return
        self._lit_buf = buf
        # A complete literal stays tentative until the next character proves it
        # was not just a prefix of something longer (e.g. "truex").

    # ------------------------------------------------------------------
    # Numbers
    # ------------------------------------------------------------------
    def _advance_number(self, ch: str) -> None:
        state = self._num_state
        if state == _NUM_INT:
            if "0" <= ch <= "9":
                self._num_buf += ch
                return
            if ch == ".":
                self._num_state = _NUM_DOT
                self._num_buf += ch
                return
            if ch in "eE":
                self._num_state = _NUM_E
                self._num_buf += ch
                return
            if ch in _JSON_DELIMS:
                self._finish_number(ch)
                return
            self._invalid()
            return
        if state == _NUM_FRAC:
            if "0" <= ch <= "9":
                self._num_buf += ch
                return
            if ch in "eE":
                self._num_state = _NUM_E
                self._num_buf += ch
                return
            if ch in _JSON_DELIMS:
                self._finish_number(ch)
                return
            self._invalid()
            return
        if state == _NUM_ZERO:
            if ch == ".":
                self._num_state = _NUM_DOT
                self._num_buf += ch
            elif ch in "eE":
                self._num_state = _NUM_E
                self._num_buf += ch
            elif ch in _JSON_DELIMS:
                self._finish_number(ch)
            else:
                # Leading zeros ("01") and everything else are invalid.
                self._invalid()
            return
        if state == _NUM_EXP:
            if "0" <= ch <= "9":
                self._num_buf += ch
                return
            if ch in _JSON_DELIMS:
                self._finish_number(ch)
                return
            self._invalid()
            return
        if state == _NUM_SIGN:
            if ch == "0":
                self._num_state = _NUM_ZERO
                self._num_buf += ch
            elif "1" <= ch <= "9":
                self._num_state = _NUM_INT
                self._num_buf += ch
            else:
                self._invalid()
            return
        if state == _NUM_DOT:
            if "0" <= ch <= "9":
                self._num_state = _NUM_FRAC
                self._num_buf += ch
            else:
                self._invalid()
            return
        if state == _NUM_E:
            if ch in "+-":
                self._num_state = _NUM_ESIGN
                self._num_buf += ch
            elif "0" <= ch <= "9":
                self._num_state = _NUM_EXP
                self._num_buf += ch
            else:
                self._invalid()
            return
        # _NUM_ESIGN
        if "0" <= ch <= "9":
            self._num_state = _NUM_EXP
            self._num_buf += ch
        else:
            self._invalid()

    def _finish_number(self, delimiter: str) -> None:
        value = _number_value(self._num_buf)
        self._tok_kind = None
        self._num_buf = ""
        self._commit(value)
        # Re-dispatch the delimiter against the new container state.
        self._advance(delimiter)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _pending_scalar(self) -> Any:  # noqa: ANN401
        """The in-flight scalar if it is already showable, else ``MISSING``."""
        kind = self._tok_kind
        if kind is None:
            return MISSING
        if kind == "str":
            if self._s_is_key:
                return MISSING
            return "".join(self._s_chars)
        if kind == "lit":
            if self._lit_buf == self._lit_target:
                return _LITERALS[self._lit_target]
            return MISSING
        # Number: show only a complete number, hide "1." / "1e" / "-" so the
        # snapshot retracts the in-flight value until it is a valid number.
        if self._num_state in _NUM_COMPLETE:
            return _number_value(self._num_buf)
        return MISSING

    def _invalid(self) -> None:
        self._status = _STATUS_INVALID
        self._tok_kind = None


def _number_value(text: str) -> int | float:
    if "." in text or "e" in text or "E" in text:
        return float(text)
    return int(text)


def _first_non_ws(text: str) -> int | None:
    for index, ch in enumerate(text):
        if ch not in _WS:
            return index
    return None


def _locate_json_start(text: str) -> int | None:
    """Index of the opening ``{`` of the JSON body inside preamble ``text``.

    Streaming rule (applied to the preamble only):

    * if a ```` ```json ```` fence appears before the first ``{``, the body
      starts at the first ``{`` after the fence;
    * otherwise the first ``{`` starts the body.

    A fence that shows up *after* the body has started is ordinary content (it
    may well be inside a JSON string), never a restart signal.
    """
    cursor = 0
    while True:
        fence = text.find(_FENCE, cursor)
        brace = text.find("{", cursor)
        if fence == -1:
            return None if brace == -1 else brace
        if brace == -1 or fence < brace:
            # The fence wins; look for a brace after the whole marker.
            brace_after = text.find("{", fence + len(_FENCE))
            return None if brace_after == -1 else brace_after
        return brace


__all__ = ["PartialParser"]
