"""COVERAGE.md "Parsed": every built-in function, constant, identifier and trace name compiles (Gate 5 item 3)."""
import json
from pathlib import Path

import pytest

from gpcwindows.gpc import compile_source

ROOT = Path(__file__).resolve().parents[2]
IDS = json.loads((ROOT / "docs" / "IDENTIFIERS.json").read_text())
UNSUPPORTED = {"get_mk", "set_mk", "output_protocol"}      # ZLN5002 by design (AF-12, AF-24)


def call_source(f: dict) -> str:
    name = f["name"]
    if name in ("wait", "call"):
        arg = "10" if name == "wait" else "c2"
        return f"int v;\ncombo c2 {{ wait(10); }}\ncombo c {{ {name}({arg}); }}\nmain {{ combo_run(c); }}"
    if name == "addr":
        return "const int8 t[] = { 1 };\nint v;\nmain { v = addr(t); }"
    if name in ("remap", "unmap"):
        return "remap 1 -> 2;\nunmap 3;\nmain { set_val(1, 1); }"
    args = []
    for p in f["params"]:
        t = p.get("range_or_type") or ""
        if t == "combo identifier":
            args.append("c")
        elif "lvalue" in t:
            args.append("v")
        elif "string literal" in t:
            args.append('"x"')
        elif "addr(const ps5adt" in t:
            args.append("addr(adt)")
        elif "addr(const image" in t:
            args.append("addr(img)")
        elif p.get("const_only"):
            args.append("PS4T_P1")
        else:
            args.append("v")
    call = f"{name}({', '.join(args)})"
    body = f"v = {call};" if f["returns"]["type"] != "void" else f"{call};"
    return ("int v;\ncombo c { wait(10); }\nconst ps5adt adt = { 0,0,0,0,0,0,0,0,0,0,0 };\n"
            "const image img = { 1, 1, 0 };\n"
            f"main {{ combo_run(c); {body} set_val(v, addr(adt) + addr(img)); }}")


@pytest.mark.parametrize("f", IDS["functions"], ids=[f["name"] for f in IDS["functions"]])
def test_function_parsed(f):
    res = compile_source(call_source(f))
    codes = {d.code for d in res.errors}
    if f["name"] in UNSUPPORTED:
        assert codes == {"ZLN5002"}, [d.format() for d in res.errors]
    else:
        assert res.ok, [d.format() for d in res.errors]


def names():
    out = [(c, "constant") for c in IDS["constants"]] + [(t, "trace") for t in IDS["traces"]]
    for fam in IDS["families"]:
        out += [(i["name"], fam["id"]) for i in fam["identifiers"]]
    return sorted(set(out))


@pytest.mark.parametrize("name,kind", names())
def test_name_parsed(name, kind):
    res = compile_source(f"int v;\nmain {{ v = {name}; }}")
    assert res.ok, [d.format() for d in res.errors]
