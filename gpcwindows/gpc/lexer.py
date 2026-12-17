"""GPC lexer (language.md §1). Tokens carry exact spans; the GUI editor reuses it for highlighting."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .diagnostics import Reporter, Span
from .intops import wrap

KEYWORDS = frozenset("""
define data const int remap unmap init main combo function enum fcombo
if else while do for break return switch case default continue wait call sizeof addr
""".split())
# Const element types (§1.7a). They are reserved words too.
TYPE_WORDS = frozenset("int8 uint8 int16 uint16 int32 string image ps5adt int24 uint24 char byte".split())
RESERVED = KEYWORDS | TYPE_WORDS

OPERATORS = sorted("""
+ - * / % ++ -- ! ~ & | ^ << >> && || ^^ == != < <= > >= ? : = += -= *= /= %= &= |= ^=
<<= >>= &&= ||= ^^= ( ) [ ] { } , ; ->
""".split(), key=len, reverse=True)
_OP_RE = re.compile("|".join(re.escape(o) for o in OPERATORS))
_ID_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NUM_RE = re.compile(r"""
    0[xX][0-9A-Za-z_]* | 0[bB][0-9A-Za-z_]* |
    [0-9]+\.[0-9]*(?:[eE][+-]?[0-9]*)? | [0-9]+[eE][+-]?[0-9]* | [0-9]+
""", re.X)                                      # ASCII digits only (§1.4; Phase 10 BUG-2)


@dataclass
class Token:
    kind: str          # 'num' 'str' 'id' 'kw' 'op' 'eof'
    text: str
    span: Span
    value: object = None      # int for 'num', bytes for 'str'
    space_before: bool = False
    nl_before: bool = False

    def is_op(self, *ops: str) -> bool:
        return self.kind == "op" and self.text in ops

    def is_kw(self, *kws: str) -> bool:
        return self.kind == "kw" and self.text in kws

    def __repr__(self):
        return f"Token({self.kind},{self.text!r},{self.span.line}:{self.span.col})"


def _round_half_away(x: float) -> int:
    return int(x + 0.5) if x >= 0 else -int(-x + 0.5)


class Lexer:
    def __init__(self, src: str, rep: Reporter, bits: int = 32):
        self.src = src
        self.rep = rep
        self.bits = bits
        self.pos = 0
        self.line = 1
        self.col = 1

    def _span(self, start: int, sline: int, scol: int) -> Span:
        return Span(start, self.pos, sline, scol, self.line, self.col)

    def _advance(self, n: int):
        chunk = self.src[self.pos:self.pos + n]
        nl = chunk.count("\n")
        if nl:
            self.line += nl
            self.col = n - chunk.rfind("\n")
        else:
            self.col += n
        self.pos += n

    def tokens(self) -> list[Token]:
        out: list[Token] = []
        src = self.src
        space = True
        nl = True
        while True:
            # whitespace and comments
            while self.pos < len(src):
                c = src[self.pos]
                if c in " \t\r\f\v\n":
                    nl |= c == "\n"
                    self._advance(1)
                    space = True
                elif src.startswith("//", self.pos):
                    end = src.find("\n", self.pos)
                    self._advance((len(src) if end < 0 else end) - self.pos)
                    space = True
                elif src.startswith("/*", self.pos):
                    start, sl, sc = self.pos, self.line, self.col
                    end = src.find("*/", self.pos + 2)
                    if end < 0:
                        self._advance(len(src) - self.pos)
                        self.rep.add("GPC1100", "Unterminated block comment.", self._span(start, sl, sc),
                                     hint="Close the comment with */ (block comments do not nest).")
                    else:
                        nl |= "\n" in src[self.pos:end]
                        self._advance(end + 2 - self.pos)
                    space = True
                else:
                    break
            if self.pos >= len(src):
                out.append(Token("eof", "", self._span(self.pos, self.line, self.col), None, space, nl))
                return out
            tok = self._one()
            if tok is None:
                continue  # skipped character (GPC1000); keep space/nl flags
            tok.space_before, tok.nl_before = space, nl
            out.append(tok)
            space = nl = False

    def _one(self) -> Token | None:
        src, start, sl, sc = self.src, self.pos, self.line, self.col
        c = src[start]
        if "0" <= c <= "9":                         # not str.isdigit(): '³' or '٣' are GPC1000 (BUG-1)
            m = _NUM_RE.match(src, start)
            self._advance(m.end() - start)
            text = m.group()
            span = self._span(start, sl, sc)
            return Token("num", text, span, self._number(text, span))
        if c == "_" or c.isalpha() and c.isascii():
            m = _ID_RE.match(src, start)
            self._advance(m.end() - start)
            text = m.group()
            return Token("kw" if text in RESERVED else "id", text, self._span(start, sl, sc))
        if c == '"':
            return self._string()
        m = _OP_RE.match(src, start)
        if m:
            self._advance(m.end() - start)
            return Token("op", m.group(), self._span(start, sl, sc))
        self._advance(1)
        self.rep.add("GPC1000", f"Unexpected character '{c}' will be ignored.", self._span(start, sl, sc))
        return None

    def _number(self, text: str, span: Span) -> int:
        b = self.bits
        umax = (1 << b) - 1
        smax = (1 << (b - 1)) - 1
        low = text.lower()
        rng_hex = "0x0000 - 0xFFFF" if b == 16 else "0x00000000 - 0xFFFFFFFF"
        code = {16: ("GPC1107", "GPC1108", "GPC1109", "GPC1110"), 32: ("GPC1111", "GPC1112", "GPC1113", "GPC1114")}[b]
        if low.startswith("0x"):
            digits = low[2:]
            if not digits or not re.fullmatch(r"[0-9a-f]+", digits):
                self.rep.add(code[0], f"Failed parsing '{text}' as a int. It's probably out of range: {rng_hex}.", span)
                return 0
            v = int(digits, 16)
            if v > umax:
                self.rep.add(code[0], f"Failed parsing '{text}' as a int. It's probably out of range: {rng_hex}.", span)
                return 0
            return wrap(v, b)
        if low.startswith("0b"):
            digits = low[2:]
            if not digits or not re.fullmatch(r"[01]+", digits):
                self.rep.add(code[1], f"Failed parsing '{text}' as a int. It's probably out of range.", span)
                return 0
            sig = digits.lstrip("0") or "0"
            if len(digits) > b:
                self.rep.add("GPC1003" if b == 16 else "GPC1004",
                             f"Too many bits specified. Expected 1 - {b} got {len(digits)}. Value: '{text}'", span)
            v = int(digits, 2)
            if len(sig) > b:
                self.rep.add(code[1], f"Failed parsing '{text}' as a int. It's probably out of range.", span)
                return 0
            return wrap(v, b)
        if "." in text or "e" in low:
            try:
                x = float(text)
            except ValueError:
                self.rep.add(code[3], f"Failed parsing '{text}' as a int. It's probably out of range.", span,
                             hint="Complete the exponent (e.g. 1.0e+3) or write the value out.")
                return 0
            if not math.isfinite(x) or abs(x) >= 2.0 ** 63:
                self.rep.add(code[3], f"Failed parsing '{text}' as a int. It's probably out of range.", span)
                return 0
            r = _round_half_away(x)
            if -smax - 1 <= r <= smax:
                if r != x:
                    self.rep.add("GPC1002", f"The value '{text}' will be rounded to {r}.", span)
                return r
            t = wrap(r, b)
            self.rep.add("GPC1001", f"The value '{text}' is out of range for integer values. "
                                    f"It will be truncated to {t} after first having been rounded to {r}.", span)
            return t
        if not text.isdigit():
            self.rep.add(code[2], f"Failed parsing '{text}' as a int. It's probably out of range: 0 - {smax}.", span)
            return 0
        v = int(text) if len(text) <= 20 else smax + 1
        if v > smax:
            hint = "Use 0x80000000 for INT32_MIN." if b == 32 and v == smax + 1 else ""
            self.rep.add(code[2], f"Failed parsing '{text}' as a int. It's probably out of range: 0 - {smax}.", span,
                         hint=hint)
            return 0
        return v

    def _string(self) -> Token:
        src, start, sl, sc = self.src, self.pos, self.line, self.col
        self._advance(1)
        out = bytearray()
        while True:
            if self.pos >= len(src) or src[self.pos] == "\n":
                eof = self.pos >= len(src)
                text = src[start:self.pos]
                self.rep.add("GPC1102" if eof else "GPC1103",
                             f"Unterminated string detected. The leading '\"' character will be ignored: {text}",
                             self._span(start, sl, sc), hint="GPC strings must open and close on the same line.")
                return Token("str", text, self._span(start, sl, sc), bytes(out))
            c = src[self.pos]
            if c == '"':
                self._advance(1)
                return Token("str", src[start:self.pos], self._span(start, sl, sc), bytes(out))
            if c == "\\":
                esc_start, el, ec = self.pos, self.line, self.col
                nxt = src[self.pos + 1] if self.pos + 1 < len(src) else ""
                if nxt == "n":
                    out.append(10); self._advance(2)
                elif nxt == "\\":
                    out.append(92); self._advance(2)
                elif nxt == '"':
                    out.append(34); self._advance(2)
                elif nxt == "x":
                    hx = src[self.pos + 2:self.pos + 4]
                    if len(hx) == 2 and re.fullmatch(r"[0-9A-Fa-f]{2}", hx):
                        out.append(int(hx, 16)); self._advance(4)
                    else:
                        self._advance(2)
                        self.rep.add("GPC1104", "Invalid escape sequence. Expected '\\x' followed by 2 hex digits "
                                     "(00 to ff or FF). For example '\\x5E' for '^'", self._span(esc_start, el, ec))
                elif nxt in ("", "\n"):
                    self._advance(1)
                    self.rep.add("GPC1106", "Invalid escape sequence: '\\'.", self._span(esc_start, el, ec))
                else:
                    out.append(92); self._advance(1)
                    self.rep.add("GPC1105", f"Invalid escape sequence: '\\{nxt}'.", self._span(esc_start, el, ec),
                                 hint="Supported escapes: \\n, \\xHH, \\\\ and \\\". Use \\xHH for other bytes.")
                continue
            o = ord(c)
            if o > 255:
                self._advance(1)
                self.rep.add("GPC1115", f"Failed parsing '{c}' as a int. It's probably out of range.",
                             self._span(self.pos - 1, self.line, self.col - 1),
                             hint="Strings hold single bytes; use a \\xHH escape.")
                continue
            out.append(o)
            self._advance(1)


def tokenize(src: str, rep: Reporter | None = None, bits: int = 32) -> list[Token]:
    return Lexer(src, rep or Reporter(), bits).tokens()
