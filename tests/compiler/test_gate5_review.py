"""Regression tests for the Gate 5 final review (memory/reports/2026-09-24-gate5-final-review.md)."""
import json
from pathlib import Path

import pytest

from tests.compiler.test_core import err, find, ok
from gpcwindows.gpc import compile_source

ROOT = Path(__file__).resolve().parents[2]


def sizes(r):
    return {s.name: s.size for s in r.checked.variables}


def test_h1_sizeof_addr_whole_program():
    assert sizes(ok("const uint8 tbl[] = {1,2,3}; int x[sizeof(tbl)]; main { x[2] = 1; }"))["x"] == 3
    r = ok("const uint8 pre[]={1,2}; const uint8 tbl[]={1,2,3}; define N=sizeof(tbl); define A=addr(tbl);"
           " int v[N]; int w[A]; main { v[0] = w[0]; set_val(1, pre[0] + tbl[0]); }")
    assert sizes(r) == {"v": 3, "w": 2}
    r = ok("const uint8 a[] = {addr(b), sizeof(b)}; const uint8 b[] = {5,6,7}; main { set_val(1, a[0] + b[0]); }")
    assert r.program.data == bytes([2, 3, 5, 6, 7])
    assert sizes(ok("int b[sizeof(a)]; int a[5]; main { b[0] = a[0]; }"))["b"] == 5
    err("data(addr(t)); const int8 t[] = {1}; main { set_val(1, t[0]); }", "GPC5102")


def test_h2_enum_in_define():
    assert sizes(ok("enum { E1 = 5, E2 }; define X = E2 + 1; int v[X]; main { v[0] = 1; }"))["v"] == 7
    assert sizes(ok("enum { A = B }; enum { B = 3 }; int v[A]; main { v[0] = 1; }"))["v"] == 3


@pytest.mark.parametrize("src", [
    "int v; main { v = " + "(" * 250 + "1" + ")" * 250 + "; }",
    "const int8 t[][] = " + "{" * 1200 + "1" + "}" * 1200 + "; main { }",
    "int v; main { v = " + "+".join(["v"] * 500) + "; }",
    "int v; main { if (" + "&&".join(["v"] * 600) + ") v = 1; }",
    "int v; main { v = " + "v ? 1 : " * 600 + "0; }",
    "main { " + "{" * 250 + "}" * 250 + " }",
])
def test_h3_h4_depth_gives_gpc2255(src):
    err(src, "GPC2255")


@pytest.mark.parametrize("src", [
    "int v; main { v = " + "(" * 150 + "1" + ")" * 150 + "; }",
    "function f(a) { return a; } int v; main { v = " + "f(" * 150 + "1" + ")" * 150 + "; }",
    "int w[2]; int v; main { v = " + "w[" * 150 + "0" + "]" * 150 + "; }",
    "int v; main { if (v == 0) v = 1; " + " ".join(f"else if (v == {i}) v = {i};" for i in range(1, 1500)) + " }",
], ids=["parens", "calls", "index", "else-if"])    # short ids: Windows caps an env var (PYTEST_CURRENT_TEST) at 32767 chars
def test_h3_m1_deep_but_legal(src):
    ok(src)


@pytest.mark.parametrize("lit,code", [("1e400", "GPC1114"), ("1" * 5000, "GPC1113"), ("9" * 400 + ".5", "GPC1114")])
def test_h5_literals(lit, code):
    err(f"int v; main {{ v = {lit}; }}", code)


def test_m2_logical_compound_short_circuits():
    r = ok("int v; function f() { return 1; } main { v &&= f(); v ||= f(); }")
    assert find(r.program.main, "cset") is None and find(r.program.main, "and") and find(r.program.main, "or")


@pytest.mark.parametrize("src", ["int w[3]; int i; main { w[i++] += 2; }",
                                 "int w[3]; function f() { return 1; } main { w[f()]++; }",
                                 "int w[3]; int i; main { --w[i = 1]; }"])
def test_m3_double_index_warns(src):
    assert any(d.code == "GPC6030" for d in ok(src).diagnostics)


def test_low_items():
    err("int v; main { v = 1;; }", "GPC2108")
    err("int v; main { if (v == 1)) v = 2; }", "GPC2202")
    err("int v; main { while (v)) v = 0; }", "GPC2232")
    err("int v; main { for (v = 0; v < 2; v++)) v = 0; }", "GPC2254")
    err("int v; main { if (v) v = 1; else if (v == 1)) v = 2; }", "GPC2212")
    r = compile_source("main { foo; }")
    assert [d.code for d in r.errors] == ["GPC4002"]
    assert any(d.code == "GPC6017" for d in ok("int v; main { v <<= 40; }").diagnostics)
    err("const int8 e[][] = {{}}; main { set_val(1, e[0][0]); }", "GPC4017")
    assert any(d.code == "GPC6038" for d in ok("combo c { }\nmain { combo_run(c); }").diagnostics)


def test_l8_every_name_equals_its_raw_index():
    ids = json.loads((ROOT / "docs" / "IDENTIFIERS.json").read_text())
    for bits in (32, 16):
        for fam in ids["families"]:
            for i in fam["identifiers"]:
                a = compile_source(f"main {{ set_val({i['name']}, 1); }}", bits=bits).program.main
                b = compile_source(f"main {{ set_val({i['index']}, 1); }}", bits=bits).program.main
                assert a == b, (i["name"], bits)
