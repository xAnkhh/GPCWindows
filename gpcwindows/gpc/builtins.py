"""The compiler reads local identifier, numeric range and signature tables."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

INT32 = (-2**31, 2**31 - 1)
INT16 = (-32768, 32767)


@lru_cache(maxsize=None)
def tables() -> dict:
    return json.loads((Path(__file__).parent / "data" / "builtins.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def constant_values() -> dict[str, int]:
    """Every built-in value name → value: identifiers (index), constants, traces."""
    t = tables()
    out = dict(t["identifiers"])
    out.update(t["constants"])
    out.update({k: v["value"] for k, v in t["traces"].items()})
    return out


def functions() -> dict:
    return tables()["functions"]


def function(name: str) -> dict | None:
    return tables()["functions"].get(name)


# Functions whose first argument must be an assignable variable (functions.json "variable (lvalue)").
def is_lvalue_param(p: dict) -> bool:
    return "lvalue" in (p.get("type") or "")


def is_combo_param(p: dict) -> bool:
    return (p.get("type") or "") == "combo identifier"


def takes_string(p: dict) -> bool:
    return "string literal" in (p.get("type") or "")


def _notation(bits: int) -> dict:
    v = INT32 if bits == 32 else INT16
    return {
        "BUTTON_MIN..BUTTON_MAX": [(0, 37)],
        "BUTTON_MIN..BUTTON_MAX_EXTENDED": [(0, 47), (50, 50), (54, 59)],
        "VALUE_MIN..VALUE_MAX": [v],
        "1..TIME_MAX": [(1, v[1])],
        "0..VALUE_MAX": [(0, v[1])],
        "RUMBLE_MIN..RUMBLE_MAX": [(0, 3), (26, 27)] if bits == 32 else [(0, 3)],
        "LED_ID_MIN..LED_ID_MAX": [(0, 3)],
        "LED_MIN..LED_MAX": [(0, 3)],
        "LEDX_MIN..LEDX_MAX": [(0, 255)],
    }


_RANGE_PART = re.compile(r"(-?\d+|[A-Z_]+)(?:\.\.(-?\d+|[A-Z_]+))?")
_NARROW16 = re.compile(r"(-?\d+)\s*[-~]\s*(-?\d+)\s*\(16-bit")


def parse_range(rng: str, bits: int = 32, param_type: str = "") -> list[tuple[int, int]] | None:
    """A functions.json range string → list of (lo, hi); None for 'per identifier' (depends on arg 0)."""
    if rng.startswith("per identifier"):
        return None
    vals = constant_values()
    if rng.startswith("allowed value set:"):
        return [(vals[n], vals[n]) for n in (x.strip() for x in rng.split(":", 1)[1].split("|"))]
    if bits == 16 and param_type:
        m = _NARROW16.search(param_type)
        if m:
            return [(int(m.group(1)), int(m.group(2)))]
    notation = _notation(bits)
    bound = {"VALUE_MIN": (INT32 if bits == 32 else INT16)[0], "VALUE_MAX": (INT32 if bits == 32 else INT16)[1],
             "TIME_MAX": (INT32 if bits == 32 else INT16)[1]}
    out: list[tuple[int, int]] = []
    for part in (p.strip() for p in rng.split(",")):
        if part in notation:
            out += notation[part]
            continue
        m = _RANGE_PART.fullmatch(part)
        if not m:
            raise ValueError("unparseable range: " + rng)
        lo, hi = (bound[x] if x in bound else int(x) if x is not None else None for x in m.groups())
        out.append((lo, hi if hi is not None else lo))
    return out


_IS_0_100 = re.compile(r"0 *[|~] *100")


def per_identifier_band(arg_name: str | None, ident: int) -> list[tuple[int, int]]:
    """set_val value band for identifier value `ident` (AL-026)."""
    t = tables()
    traces = {v["value"] for v in t["traces"].values()}
    if ident in traces:
        return [(-100, 100)]
    consts = t["constants"]
    if any(k.startswith("ANALOG_") and v == ident for k, v in consts.items()):
        return [(-10000, 10000)]
    if any(k in ("POLAR_LX", "POLAR_LY", "POLAR_RX", "POLAR_RY") and v == ident for k, v in consts.items()):
        return [INT16]
    own = t["identifier_range"].get(arg_name or "")
    if own:
        return [(0, 100)] if _IS_0_100.fullmatch(own) else [(-100, 100)]
    ranges = t["index_ranges"].get(str(ident), [])
    return [(0, 100)] if ranges and all(_IS_0_100.fullmatch(r) for r in ranges) else [(-100, 100)]


def in_ranges(v: int, spans: list[tuple[int, int]]) -> bool:
    return any(lo <= v <= hi for lo, hi in spans)


def describe(spans: list[tuple[int, int]]) -> str:
    return ", ".join(f"{lo}..{hi}" if lo != hi else str(lo) for lo, hi in spans)
