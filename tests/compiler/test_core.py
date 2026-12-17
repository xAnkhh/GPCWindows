"""Core compiler rules (directions.md Phase 5.4 and language.md §1–§6)."""
from gpcwindows.gpc import compile_source
from gpcwindows.gpc.intops import binop, div, mod, shr, wrap


def ok(src, bits=32):
    r = compile_source(src, bits=bits)
    assert r.ok, [d.format() for d in r.errors]
    return r


def err(src, code, line=None, col=None, bits=32):
    r = compile_source(src, bits=bits)
    hits = [d for d in r.errors if d.code == code]
    assert hits, f"want {code}, got {[d.format() for d in r.diagnostics]}"
    if line is not None:
        assert (hits[0].span.line, hits[0].span.col) == (line, col), hits[0].format()
    return r


def test_identifier_equals_raw_number():
    ir = [ok(f"main {{ set_val({x}, 100); }}").program.main for x in ("14", "XB1_DOWN", "PS4_DOWN", "PS5_DOWN")]
    assert ir[0] == ir[1] == ir[2] == ir[3]


def test_intops():
    assert div(-7, 2) == -3 and mod(-7, 2) == -1 and mod(7, -2) == 1
    assert div(5, 0) == 0 and mod(5, 0) == 0
    assert wrap(0xFFFFFFFF) == -1 and wrap(0x8000, 16) == -32768
    assert shr(-8, 1) == -4 and binop("<<", 1, 33) == 2
    assert binop("^^", 3, 0) == 1 and binop("&&", 2, 3) == 1


def test_literals():
    assert ok("int a = 0xFFFFFFFF; main { a = a; }").program.var_init == [(0, -1)]
    err("int a = 2147483648; main { a = a; }", "GPC1113", 1, 9)
    err("int a = 40000; main { a = a; }", "GPC1109", bits=16)
    r = ok("int a = 2.5; main { a = a; }")
    assert r.program.var_init == [(0, 3)] and any(d.code == "GPC1002" for d in r.diagnostics)


def find(node, tag):
    if isinstance(node, (tuple, list)):
        if node and node[0] == tag:
            return node
        for x in node:
            hit = find(x, tag)
            if hit:
                return hit
    return None


def test_postfix_dialects():
    assert find(ok("int a; int b; main { b = a++; }").program.main, "inc")[3] == 1
    assert find(ok("int a; int b; main { b = a++; }", bits=16).program.main, "inc")[3] == 0


def test_positions_and_codes():
    err("main {\n  int x;\n}", "GPC4003", 2, 3)
    err("int speed;\nmain {\n    sped = 100;\n}", "GPC4002", 3, 5)
    err("main { wait(10); }", "GPC4010")
    err("combo c { if (1) { wait(10); } }\nmain { combo_run(c); }", "GPC4010")
    err("main { while(TRUE) { } }", "GPC4027")
    err("const int8 a[] = { 200 };\nmain { set_val(a[0], 1); }", "GPC5114")
    err("main { a = 1 }\nfunction f() { return; return 1; }", "GPC4002")
    err("function f() { return; }\nfunction g() { return 1; }\nmain { f(); g(); x = f(); }", "GPC4002")
    err("main { set_val(1); }", "GPC5130")
    err("int a; main { a = 1 / 0; }", "ZLN5001")


def test_semicolons_optional_and_whole_program_order():
    ok("main { set_val(1, f()) set_val(2, N) }\nfunction f() { return 1 }\ndefine N = 5")


def test_multiple_errors_reported():
    r = compile_source("main { a = ; b = ; }\ncombo { }\n")
    assert len(r.errors) >= 2


def test_legacy_mode():
    err("main { }\nmain { }", "GPC4000", bits=16)
    ok("main { set_val(1,1); }\nmain { set_val(2,1); }")
    r = ok("enum { A }\nmain { set_val(A, 1); }", bits=16)
    assert any(d.code == "ZLN3002" for d in r.diagnostics)


def test_builtin_pattern_functions():
    r = ok("function max(a, b) { if (a > b) return a; return b; }\nint v;\nmain { v = max(v, 3); }")
    assert any(d.code == "GPC3010" for d in r.diagnostics)
    assert find(r.program.main, "bi")[1] == "max"
    err("function min(a, b) { return a + b; }\nint v;\nmain { v = min(v, 3); }", "GPC4025")
    ok("function clamp(v, lo, hi) { return v < lo ? lo : v > hi ? hi : v; }\nint v;\nmain { v = clamp(v, 0, 9); }")
