"""Phase 10 language-tester compiler edge cases (memory/reports/2026-09-24-language-tester-phase10.md).

`test_bug_*` tests are strict xfails that assert the spec'd behavior the code does not
deliver yet; remove the marker when the bug is fixed.
"""
import pytest

from gpcwindows.gpc import compile_source


def codes(src, bits=32):
    r = compile_source(src, bits=bits)
    return [(d.code, d.span.line, d.span.col) for d in r.diagnostics if d.severity == "error"]


@pytest.mark.parametrize("src,want", [
    ("main {\n  int y;\n}", [("GPC4003", 2, 3)]),
    ("main {\n  wait(10);\n}", [("GPC4010", 2, 3)]),
    ("main { 1 +; }", [("GPC2102", 1, 11)]),
    ("main { +3; }", [("GPC2102", 1, 8)]),                 # no unary plus (§2.4)
    ("main { ;; }", [("GPC2108", 1, 8)]),
    ("main { set_val(TRACE_1, 1 ? 2); }", [("GPC2117", 1, 30)]),
    ("int a; main { a = 0x; }", [("GPC1111", 1, 19)]),
    ("/* unterminated", [("GPC1100", 1, 1)]),
    ("int a; main { a = b = ; }", [("GPC2102", 1, 23)]),
    ("main { a = 5/0; }", [("GPC4002", 1, 8), ("ZLN5001", 1, 12)]),
])
def test_negative_line_col(src, want):
    got = codes(src)
    for w in want:
        assert w in got, got


def test_16bit_decimal_literal_limit():
    assert codes("int a; main { a = 32768; }", bits=16) == [("GPC1109", 1, 19)]
    assert codes("int a; main { a = 32767; }", bits=16) == []


@pytest.mark.parametrize("ch", ["é", "½", "@"])
def test_stray_non_ascii_char_is_gpc1000_warning(ch):
    r = compile_source(f"int a; main {{ a = 1 {ch}; set_val(TRACE_1, a); }}")
    assert r.ok
    assert [d.code for d in r.warnings if d.code == "GPC1000"] == ["GPC1000"]


# BUG-1: str.isdigit() is true for superscript digits, but the number regex needs [0-9]
# or \d, so _NUM_RE.match returns None and the lexer crashes (reported as GPC5142).
@pytest.mark.parametrize("src", ["³", "int x²;", "main { set_val(TRACE_1, ¹); }"])
def test_bug_unicode_superscript_digit_crashes_lexer(src):
    r = compile_source(src)
    assert not any(d.code == "GPC5142" for d in r.diagnostics)
    assert any(d.code == "GPC1000" for d in r.diagnostics)


# BUG-2: \d in _NUM_RE matches any Unicode decimal digit, so '٣' (Arabic-Indic 3) or
# fullwidth digits are silently accepted as integer literals. §1.4 lists ASCII forms only;
# §1.1: a character that belongs to no token is GPC1000.
@pytest.mark.parametrize("lit", ["٣", "1٣", "３"])
def test_bug_non_ascii_decimal_digits_accepted_as_literal(lit):
    r = compile_source(f"int x; main {{ x = {lit}; set_val(TRACE_1, x); }}")
    assert any(d.code == "GPC1000" for d in r.diagnostics) or not r.ok


@pytest.mark.parametrize("src", ["remap 999 -> XB1_B;", "remap XB1_A -> -5;", "unmap TRACE_1;"])
def test_remap_operand_not_a_pad_identifier_warns_zln6004(src):
    """BUG-5 (fixed): a non-pad remap/unmap index compiles but warns that it has no effect."""
    res = compile_source(src + "\nmain { set_val(XB1_A, 1); }")
    assert res.ok and any("ZLN6004" in d.format() for d in res.warnings)
