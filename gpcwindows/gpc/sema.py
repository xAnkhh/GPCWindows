"""Semantic analysis (language.md §2–§6): names, constants, layout and rule checks.

Two passes over the AST: declare every top-level name (whole-program resolution,
§6.2), then check bodies. Expressions are annotated in place:
  node.cv   folded constant value (int) or None
  node.sym  resolved Sym for names and calls
The result (`Checked`) is what codegen lowers to the runtime program.
"""
from __future__ import annotations

import difflib
from dataclasses import dataclass, field

from . import ast as A
from . import builtins as B
from .diagnostics import Reporter, Span
from .intops import binop, unop, wrap

MAX_SLOTS = 1020              # ZL:limits (AL-021)
CONST_TYPE_INFO = {           # element bytes, signed
    "int8": (1, True), "uint8": (1, False), "int16": (2, True), "uint16": (2, False), "int32": (4, True),
}
DEPRECATED_TYPES = {"int": ("int16", "GPC3001"), "char": ("int8", "GPC3002"), "byte": ("uint8", "GPC3003")}
SIZEOF_TYPES = {"int8": 1, "uint8": 1, "int16": 2, "uint16": 2, "int32": 4, "ps5adt": 11, "image": 1, "string": 1}
COMBO_FUNCS_ALL = ("combo_stop_all", "combo_suspend_all", "combo_resume_all")
COMBO_STARTERS = ("combo_run", "combo_restart", "call")
ZL_ONLY_BUILTIN_PATTERNS = ("min", "max", "clamp")
KIND_WORD = {"var": "variable", "array": "array", "define": "define", "enum": "enum member",
             "const": "const array", "param": "parameter", "func": "function", "combo": "combo"}


def type_range(t: str) -> tuple[int, int]:
    n, signed = CONST_TYPE_INFO[t]
    bits = 8 * n
    return (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)


@dataclass(eq=False)
class Sym:
    kind: str
    name: str
    span: Span | None = None
    decl: object = None
    value: int | None = None
    state: str = ""               # '' / 'busy' / 'done' for lazy define evaluation
    slot: int = -1
    size: int = 1
    index: int = -1
    # const data
    ctype: str = ""
    dims: int = 0
    rows: int = 0
    cols: int = 0
    addr: int = 0
    elem: int = 0
    signed: bool = True
    row_addrs: list = field(default_factory=list)
    nbytes: int = 0
    # usage and functions
    reads: int = 0
    writes: int = 0
    uses: int = 0
    returns_value: bool = False
    returns_void: bool = False
    params: list = field(default_factory=list)


@dataclass
class Checked:
    program: A.Program
    bits: int
    data: bytearray
    variables: list          # Sym list in slot order (var/array)
    slots: int
    var_init: dict           # slot → value
    functions: dict          # name → Sym (live and dead)
    combos: dict             # name → Sym
    init_blocks: list
    main_blocks: list
    remaps: list             # (src, dst) in source order; dst None = unmap
    live_functions: set
    live_combos: set
    strings: dict            # bytes → address (implicit const strings, A-015)


@dataclass
class Ctx:
    owner: str                        # 'init' 'main' 'combo' 'function'
    owner_sym: Sym | None = None
    loop: int = 0
    breakable: int = 0
    combo_root: bool = False
    in_return: bool = False

    def sub(self, **kw) -> "Ctx":
        c = Ctx(self.owner, self.owner_sym, self.loop, self.breakable, False, False)
        for k, v in kw.items():
            setattr(c, k, v)
        return c


def _line(span: Span | None) -> str:
    return f"line {span.line}" if span else "a built-in"


class Analyzer:
    def __init__(self, prog: A.Program, rep: Reporter, bits: int = 32, extended: bool = True):
        self.prog = prog
        self.rep = rep
        self.bits = bits
        self.extended = extended
        self.data: dict[str, Sym] = {}
        self.funcs: dict[str, Sym] = {}
        self.combos: dict[str, Sym] = {}
        self.variables: list[Sym] = []
        self.init_blocks: list[A.Block] = []
        self.main_blocks: list[A.Block] = []
        self.data_bytes = bytearray()
        self.strings: dict[bytes, int] = {}
        self.pending_strings: list[bytes] = []
        self.remaps: list = []
        self.edges: dict[str, set] = {}          # owner key → {('f', name) | ('c', name)}
        self.combo_calls: dict[str, set] = {}     # combo → combos it call()s
        self.combo_refs: list = []                # (combo name, keyword, span) for GPC3018
        self.builtin_vals = B.constant_values()
        self.builtin_funcs = B.functions()
        self.var_init: dict[int, int] = {}
        self.slots = 0
        self.addr_ready = False
        self.live_f: set = set()
        self.live_c: set = set()

    # ---------------------------------------------------------------- helpers
    def err(self, code, msg, span, hint="", severity=""):
        self.rep.add(code, msg, span, hint=hint, severity=severity)

    def zl_only(self, feature: str, span: Span):
        if self.bits == 16:
            self.err("ZLN3002", f"{feature} is not documented for the legacy 16-bit compiler", span,
                     hint="It is a feature of the official 32-bit compiler (AL-008).")

    def suggest(self, name: str, pool) -> str:
        m = difflib.get_close_matches(name, list(pool), n=1, cutoff=0.8)
        return f"Did you mean '{m[0]}'?" if m else ""

    # ---------------------------------------------------------------- pass 1
    def declare_data(self, sym: Sym):
        name, span = sym.name, sym.span
        if name in self.builtin_vals:
            self.err("GPC4001", f"'{name}' is already declared as a built-in constant", span,
                     hint="Built-in constants and identifiers are reserved; choose another name.")
            return
        if name in self.builtin_funcs:
            if self.bits == 16:
                self.err("GPC4001", f"'{name}' is a built-in function name", span,
                         hint="In the legacy 16-bit compiler built-in function names are reserved (AL-006).")
                return
            self.err("ZLN3001", f"'{name}' reuses the name of built-in function '{name}'", span,
                     hint="The official compiler accepts this (A-019), but the name is confusing.")
        prev = self.data.get(name)
        if prev is not None:
            if prev.kind == sym.kind:
                self.err("GPC4000", f"Redefinition of {KIND_WORD[sym.kind]} '{name}' detected "
                         f"(previously declared on {_line(prev.span)})", span)
            else:
                self.err("GPC4001", f"{KIND_WORD[sym.kind].capitalize()} '{name}' conflicts with "
                         f"{KIND_WORD[prev.kind]} '{name}' declared on {_line(prev.span)}", span,
                         hint="Variables, defines, enum members and const arrays share one namespace.")
            return
        self.data[name] = sym

    def declare(self):
        for d in self.prog.decls:
            if isinstance(d, A.Define):
                self.declare_data(Sym("define", d.name, d.name_span, d))
            elif isinstance(d, A.Enum):
                self.zl_only("enum", d.span)
                for m in d.members:
                    self.declare_data(Sym("enum", m.name, m.span, (d, m)))
            elif isinstance(d, A.ConstDecl):
                self.declare_data(Sym("const", d.name, d.name_span, d))
            elif isinstance(d, A.VarDecl):
                for it in d.items:
                    s = Sym("array" if it.size is not None else "var", it.name, it.span, it)
                    self.declare_data(s)
                    self.variables.append(s)
            elif isinstance(d, A.Function):
                self.declare_function(d)
            elif isinstance(d, A.Combo):
                if d.fcombo:
                    self.zl_only("fcombo", d.span)
                prev = self.combos.get(d.name)
                if prev:
                    self.err("GPC4000", f"Redefinition of combo '{d.name}' detected "
                             f"(previously declared on {_line(prev.span)})", d.name_span)
                else:
                    self.combos[d.name] = Sym("combo", d.name, d.name_span, d, index=len(self.combos))
            elif isinstance(d, A.Section):
                blocks = self.main_blocks if d.kind == "main" else self.init_blocks
                if blocks and self.bits == 16:
                    self.err("GPC4000", f"Redefinition of section '{d.kind}' detected", d.span,
                             hint="The legacy 16-bit compiler allows one init and one main (AL-011).")
                blocks.append(d.body)

    def declare_function(self, d: A.Function):
        name = d.name
        if name in self.builtin_funcs or name.startswith("combo_"):
            if name in ZL_ONLY_BUILTIN_PATTERNS and _matches_builtin(d, self.bits):
                self.err("GPC3010", f"Function '{name}' matches built-in '{name}' ({name} pattern) and will be "
                         "dropped", d.name_span, hint="Calls use the built-in; you can delete this function.")
            elif name in ZL_ONLY_BUILTIN_PATTERNS:
                self.err("GPC4025", f"Function '{name}' conflicts with built-in function '{name}' "
                         "and has different behavior", d.name_span,
                         hint=f"Remove it and call the built-in '{name}' directly.")
            else:
                self.err("GPC4001", f"Function '{name}' conflicts with built-in function '{name}'", d.name_span)
            return
        prev = self.funcs.get(name)
        if prev:
            self.err("GPC4000", f"Redefinition of function '{name}' detected "
                     f"(previously declared on {_line(prev.span)})", d.name_span)
            return
        s = Sym("func", name, d.name_span, d, index=len(self.funcs))
        seen: dict[str, A.Param] = {}
        for p in d.params:
            if p.name in seen:
                self.err("GPC4000", f"Duplicate parameter name '{p.name}' in function '{name}'", p.span)
            seen[p.name] = p
        s.params = [Sym("param", p.name, p.span, p, index=i) for i, p in enumerate(d.params)]
        s.returns_value = any(r.value is not None for r in _returns(d.body))
        self.funcs[name] = s

    # ---------------------------------------------------------------- constants
    def eval_define(self, s: Sym) -> int | None:
        if s.state == "done":
            return s.value
        if s.state == "busy":
            self.err("GPC5102", f"The constant '{s.name}' could not be computed at compile-time. "
                     "All definitions must be possible to compute at compile time.", s.span,
                     hint="The definition refers to itself.")
            s.state, s.value = "done", None
            return None
        s.state = "busy"
        d: A.Define = s.decl
        if isinstance(d.value, A.Str):
            self.err("GPC4029", "String literals are not allowed in define values", d.value.span,
                     hint="Use 'const string NAME = \"...\";' for text.")
            v = None
        else:
            v = self.const_expr(d.value, f"The constant '{s.name}' could not be computed at compile-time. "
                                         "All definitions must be possible to compute at compile time.")
        s.value, s.state = v, "done"
        return v

    def eval_enum(self, s: Sym) -> int | None:
        """Lazy enum member value: explicit value, else previous member + 1 (§4.6)."""
        if s.state == "done":
            return s.value
        d, m = s.decl
        nxt = 0
        for mm in d.members:
            ms = self.data.get(mm.name)
            own = ms is not None and ms.decl == (d, mm)
            if own and ms.state == "done":
                v = ms.value if ms.value is not None else nxt
            elif own and ms.state == "busy":
                self.err("GPC5102", f"The constant '{mm.name}' could not be computed at compile-time.", mm.span,
                         hint="The enum value refers to itself.")
                ms.state, ms.value = "done", None
                return None
            else:
                v = nxt
                if mm.value is not None:
                    if own:
                        ms.state = "busy"
                    cv = self.const_expr(mm.value, f"The constant '{mm.name}' could not be computed at compile-time.")
                    v = cv if cv is not None else nxt
                if own:
                    ms.value, ms.state = v, "done"
            nxt = wrap(v + 1, self.bits)
            if mm is m:
                return s.value
        return s.value

    def const_expr(self, e: A.Expr, msg: str) -> int | None:
        self.expr(e, Ctx("const"), used=True)
        if e.cv is None:
            self.err("GPC5102", msg, e.span, hint="Only literals, defines, enum members, built-in constants, "
                                                   "sizeof() and addr() can be used here.")
        return e.cv

    # ---------------------------------------------------------------- layout
    # Order (whole-program, §6.2): const shapes → data() values → const addresses → array sizes and
    # slots → defines/enums → const values → variable initializers. sizeof() needs only shapes and
    # array sizes; addr() needs placed consts, so addr() inside data(...) is a cycle (GPC5102).
    def array_size(self, s: Sym) -> int:
        if s.state == "done":
            return s.size
        it: A.VarItem = s.decl
        if it.size is None:
            s.size, s.state = 1, "done"
            return 1
        if s.state == "busy":
            self.err("GPC5103", "Array size must be a constant", it.size.span, hint="The size refers to itself.")
            s.size, s.state = 1, "done"
            return 1
        s.state = "busy"
        self.expr(it.size, Ctx("const"), used=True)
        n = it.size.cv
        if n is None:
            self.err("GPC5103", "Array size must be a constant", it.size.span)
            n = 1
        elif n < 0:
            self.err("GPC5123", f"Array size cannot be negative (got {n})", it.size.span)
            n = 1
        s.size, s.state = n, "done"
        return n

    def layout_variables(self):
        slot = 0
        for i, s in enumerate(self.variables):
            s.slot = slot
            n = self.array_size(s)
            if n == 0:
                if i + 1 < len(self.variables):
                    self.err("GPC6031", f"Zero-size array '{s.name}' occupies no storage and aliases "
                             "the next declared variable", s.span)
                else:
                    self.err("GPC5154", f"Zero-size array '{s.name}' has no following variable to alias "
                             "-- any access would write past the end of variable storage", s.span)
            if slot + n > MAX_SLOTS >= slot:
                self.err("GPC5143", f"Array '{s.name}' requires {n} variable slot(s), exceeding the "
                         f"device's maximum of {MAX_SLOTS} variables", s.span)
            slot += n
        self.slots = slot

    def var_initializers(self):
        for s in self.variables:
            it: A.VarItem = s.decl
            if it.size is None and it.init is not None:
                v = self.const_expr(it.init, f"The constant '{s.name}' could not be computed at compile-time. "
                                             "Variable initializers must be compile-time constants (AL-012).")
                if v is not None:
                    self.var_init[s.slot] = v

    def put(self, v: int, n: int):
        self.data_bytes += (v & ((1 << (8 * n)) - 1)).to_bytes(n, "little")

    def own_consts(self):
        for d in self.prog.decls:
            if isinstance(d, A.ConstDecl):
                s = self.data.get(d.name)
                if s is not None and s.decl is d:
                    yield s, d

    def layout_data(self):
        for s, d in self.own_consts():
            self.shape_const(s, d)
        for d in self.prog.decls:
            if not isinstance(d, A.Data):
                continue
            for e in d.values:
                v = self.const_expr(e, "The constant 'data' could not be computed at compile-time.")
                if v is None:
                    continue
                if -128 <= v <= 255:
                    self.put(v, 1)
                elif -32768 <= v <= 65535:
                    self.err("GPC6032", "Data value requires 2 bytes; subsequent data section indexes will be "
                             "offset by 1", e.span)
                    self.put(v, 2)
                else:
                    self.err("GPC6034", "Data value requires 4 bytes; subsequent data section indexes will be "
                             "offset by 3", e.span)
                    self.put(v, 4)
        base = len(self.data_bytes)
        for s, d in self.own_consts():
            s.addr = base
            s.row_addrs = [base + off for off in s.row_addrs]
            base += s.nbytes
        self.data_bytes += bytes(base - len(self.data_bytes))
        self.addr_ready = True

    def fill_consts(self):
        for s, d in self.own_consts():
            self.fill_const(s, d)

    def shape_const(self, s: Sym, d: A.ConstDecl):
        """Type, dimensions and byte size from the initializer's structure alone (no evaluation)."""
        t = d.type_name
        if t in DEPRECATED_TYPES:
            nt, code = DEPRECATED_TYPES[t]
            self.err(code, f"Type '{t}' is deprecated in const array declarations. Use '{nt}' instead.", d.type_span)
            t = nt
        if t in ("int24", "uint24"):
            self.err("GPC2131", f"Expected const array data type got '{t}'.", d.type_span,
                     hint="24-bit const types exist only on devices that support them, not the original device (AL-023).")
            t = "int32"
        if t in ("string", "image", "ps5adt"):
            self.zl_only(f"const {t}", d.type_span)
        if t == "int32" and self.bits == 16:
            self.zl_only("const int32", d.type_span)
        s.ctype, s.dims = t, d.dims
        init = d.init
        s.row_addrs = []          # offsets now, absolute after placement
        if t == "string":
            if d.dims == 0:
                if init.items is None and isinstance(init.expr, A.Str):
                    s.rows, s.nbytes, s.row_addrs = 1, len(init.expr.value) + 1, [0]
                return
            if d.dims == 2:
                self.err("GPC4006", "2D array access not supported in this context", d.name_span,
                         hint="String arrays have one dimension: const string NAME[] = { \"a\", \"b\" };")
            off = 0
            for it in init.items or []:
                s.row_addrs.append(off)
                off += (len(it.expr.value) if it.items is None and isinstance(it.expr, A.Str) else 0) + 1
            s.rows, s.nbytes = len(s.row_addrs), off
            return
        if t in ("image", "ps5adt"):
            if d.dims == 2:
                self.err("GPC4006", "2D array access not supported in this context", d.name_span)
            if init.items is None:
                return
            records = [init] if d.dims == 0 else list(init.items)
            off = 0
            for rec in records:
                s.row_addrs.append(off)
                off += len(rec.items) if rec.items is not None else 0
            s.rows, s.nbytes = len(records), off
            return
        n, signed = CONST_TYPE_INFO[t]
        s.elem, s.signed = n, signed
        if init.items is None:
            return
        if d.dims == 2:
            first = init.items[0] if init.items else None
            s.rows = len(init.items)
            s.cols = len(first.items) if first is not None and first.items is not None else 0
            s.nbytes = s.rows * s.cols * n
        else:
            s.rows = sum(1 for it in init.items if it.items is None)
            s.nbytes = s.rows * n

    def const_values(self, items: list[A.ConstInit], lo: int, hi: int, tname: str) -> list[int]:
        out = []
        for it in items:
            if it.expr is None or isinstance(it.expr, A.Str):
                self.err("GPC5102", f"Const array of type '{tname}' expects numbers here", it.span)
                out.append(0)
                continue
            v = self.const_expr(it.expr, "The constant value could not be computed at compile-time.")
            if v is None:
                out.append(0)
                continue
            if not lo <= v <= hi:
                self.err("GPC5114", f"Value {v} is out of range for type '{tname}' ({lo}..{hi})", it.span)
            out.append(v)
        return out

    def write(self, addr: int, vals: list[int], n: int):
        for i, v in enumerate(vals):
            a = addr + i * n
            self.data_bytes[a:a + n] = (v & ((1 << (8 * n)) - 1)).to_bytes(n, "little")

    def fill_const(self, s: Sym, d: A.ConstDecl):
        t, init = s.ctype, d.init
        if t == "string":
            self.fill_strings(s, d)
            return
        if t in ("image", "ps5adt"):
            self.fill_records(s, d)
            return
        n = s.elem
        lo, hi = type_range(t)
        if init.items is None:
            self.err("GPC5106", "String literals are not supported in expression context", init.span,
                     hint=f"A const {t} array needs '{{ values }}'.")
            return
        if not init.items:
            self.err("GPC4017", "Const array must not be empty", init.span)
            return
        if d.dims == 2:
            if s.cols == 0:
                self.err("GPC4017", "Const array must not be empty", init.items[0].span)
            rows = []
            for r, it in enumerate(init.items):
                if it.items is None:
                    self.err("GPC4018", f"All rows must be the same size. Row {r} is not a {{ }} list", it.span)
                    rows.append([])
                    continue
                rows.append(self.const_values(it.items, lo, hi, t))
                if len(rows[-1]) != s.cols:
                    self.err("GPC4018", f"All rows must be the same size. Row {r} has {len(rows[-1])} values, "
                             f"expected {s.cols}", it.span)
            vals = [v for row in rows for v in (row + [0] * s.cols)[:s.cols]]
        else:
            if d.dims == 0:
                self.err("GPC2112", "Expected '[' after const array name.", d.name_span,
                         hint=f"Write 'const {d.type_name} {d.name}[] = {{ ... }};'.")
            nested = [it for it in init.items if it.items is not None]
            if nested:
                self.err("GPC4018", f"Const array '{d.name}' is one-dimensional but has nested rows",
                         nested[0].span, hint=f"Declare it as '{d.name}[][]'.")
            vals = self.const_values([it for it in init.items if it.items is None], lo, hi, t)
        self.write(s.addr, vals, n)
        self.suggest_type(s, d, vals)

    def suggest_type(self, s: Sym, d: A.ConstDecl, vals: list[int]):
        if not self.extended or not vals:
            return
        t = s.ctype
        lo, hi = min(vals), max(vals)
        sugg = None
        if t in ("int16", "uint16", "int32") and -128 <= lo and hi <= 127:
            sugg = ("GPC3012", "int8")
        elif t in ("int16", "uint16", "int32") and 0 <= lo and hi <= 255:
            sugg = ("GPC3013", "uint8")
        elif t == "int32" and -32768 <= lo and hi <= 32767:
            sugg = ("GPC3014", "int16")
        elif t == "int32" and 0 <= lo and hi <= 65535:
            sugg = ("GPC3015", "uint16")
        if sugg:
            self.err(sugg[0], f"Const array '{s.name}' uses {t} but all values fit in {sugg[1]}. "
                     f"Consider using {sugg[1]} instead.", d.type_span)

    def fill_strings(self, s: Sym, d: A.ConstDecl):
        init = d.init
        if d.dims == 0:
            if init.items is not None or not isinstance(init.expr, A.Str):
                self.err("GPC5102", f"const string '{d.name}' needs a string literal", init.span)
                return
            self.write(s.addr, list(init.expr.value), 1)
            return
        if init.items is None:
            self.err("GPC5102", f"const string array '{d.name}' needs {{ \"...\", ... }}", init.span)
            return
        if not init.items:
            self.err("GPC4017", "Const array must not be empty", init.span)
            return
        for it, a in zip(init.items, s.row_addrs):
            if it.items is not None or not isinstance(it.expr, A.Str):
                self.err("GPC5102", f"const string array '{d.name}' element must be a string literal", it.span)
                continue
            self.write(a, list(it.expr.value), 1)

    def fill_records(self, s: Sym, d: A.ConstDecl):
        t, init = s.ctype, d.init
        if init.items is None:
            self.err("GPC5102", f"const {t} '{d.name}' needs {{ values }}", init.span)
            return
        records = [init] if d.dims == 0 else list(init.items)
        if not records or not init.items:
            self.err("GPC4017", "Const array must not be empty", init.span)
            return
        for rec, a in zip(records, s.row_addrs):
            if rec.items is None:
                self.err("GPC5102", f"Each {t} record must be a {{ }} list", rec.span)
                continue
            vals = self.const_values(rec.items, 0, 255, "uint8")
            if t == "ps5adt" and len(vals) != 11:
                self.err("GPC4019", f"PS5ADT data must have exactly 11 values, found {len(vals)}", rec.span)
            if t == "image":
                if len(vals) < 3:
                    self.err("GPC5116", f"Image data must have at least 3 values (width, height, pixels), "
                             f"found {len(vals)}", rec.span)
                else:
                    need = 2 + (vals[0] * vals[1] + 7) // 8
                    if len(vals) != need:
                        self.err("GPC5116", f"Image data for {vals[0]}x{vals[1]} needs {need} values "
                                 f"(width, height and {need - 2} pixel bytes), found {len(vals)}", rec.span)
            self.write(a, vals, 1)

    def string_addr(self, value: bytes) -> int:
        """Implicit deduplicated const string (A-015); placed after all declared const data."""
        if value not in self.strings:
            self.strings[value] = -1
            self.pending_strings.append(value)
        return -1

    def place_strings(self):
        for v in self.pending_strings:
            self.strings[v] = len(self.data_bytes)
            self.data_bytes += v + b"\0"

    # ---------------------------------------------------------------- remap
    def check_remaps(self):
        for d in self.prog.decls:
            if isinstance(d, A.Remap):
                src = self.const_expr(d.src, "The remap source could not be computed at compile-time.")
                if isinstance(d.dst, A.Name) and d.dst.name == "REMAP_NULL" and d.dst.name not in self.data:
                    self.err("GPC3000", "REMAP_NULL has been deprecated, use unmap instead.", d.dst.span,
                             hint="Write 'unmap ...;' (A-026).")
                    d.dst.cv = None
                    self.remaps.append((src, None, d))
                    continue
                dst = self.const_expr(d.dst, "The remap target could not be computed at compile-time.")
                self.pad_index(src, d.src, "remap")
                self.pad_index(dst, d.dst, "remap")
                self.remaps.append((src, dst, d))
            elif isinstance(d, A.Unmap):
                t = self.const_expr(d.target, "The unmap target could not be computed at compile-time.")
                if t != -1:                        # ALL_REMAPS
                    self.pad_index(t, d.target, "unmap")
                self.remaps.append((t, None, d))

    def pad_index(self, v, node, what):
        """remap/unmap operands must name a controller identifier (0..37, PS5_MUTE 50); Phase 10 BUG-5."""
        if isinstance(v, int) and not (0 <= v <= 37 or v == 50):
            self.err("ZLN6004", f"{v} is not a controller identifier index; this {what} has no effect", node.span)

    # ---------------------------------------------------------------- bodies
    def check_bodies(self):
        for b in self.init_blocks:
            self.stmt(b, Ctx("init"))
        for b in self.main_blocks:
            self.stmt(b, Ctx("main"))
        for c in self.combos.values():
            body: A.Block = c.decl.body
            ctx = Ctx("combo", c)
            self.edges.setdefault("c:" + c.name, set())
            self.block_stmts(body.body, ctx, combo_root=True)
            if not body.body:
                self.err("GPC6038", f"Combo '{c.name}' is empty", c.span)
        for f in self.funcs.values():
            d: A.Function = f.decl
            for p in f.params:
                g = self.data.get(p.name)
                if g is not None:
                    self.err("GPC3009", f"Function parameter '{p.name}' shadows {KIND_WORD[g.kind]} '{p.name}' "
                             f"declared on {_line(g.span)}.", p.span)
                elif p.name in self.builtin_vals:
                    self.err("GPC4001", f"'{p.name}' is already declared as a built-in constant", p.span)
                elif p.name in self.builtin_funcs and self.bits == 16:
                    self.err("GPC4001", f"'{p.name}' is a built-in function name", p.span,
                             hint="In the legacy 16-bit compiler built-in function names are reserved (AL-006).")
            self.edges.setdefault("f:" + f.name, set())
            self.stmt(d.body, Ctx("function", f))
            if f.returns_value and f.returns_void:
                self.err("GPC5125", f"Function '{f.name}' has inconsistent return statements. "
                         "Some return a value and some don't.", f.span)
            if self.extended:
                for p in f.params:
                    if not p.uses:
                        self.err("GPC6023", f"Function argument '{p.name}' is never used", p.span)

    def block_stmts(self, stmts: list[A.Stmt], ctx: Ctx, combo_root: bool = False):
        dead = False
        for s in stmts:
            if dead:
                self.err("GPC3004", "Unreachable code detected", s.span)
                dead = False
            if combo_root:
                self.stmt(s, ctx.sub(combo_root=True))
            else:
                self.stmt(s, ctx)
            if isinstance(s, (A.Return, A.Break, A.Continue)):
                dead = True

    def cond(self, e: A.Expr, ctx: Ctx, what: str):
        if isinstance(e, A.Assign) and e.op == "=":
            self.err("GPC6014", "Assignment in condition — did you mean '==' instead of '='?", e.span)
        self.expr(e, ctx, used=True)

    def stmt(self, s: A.Stmt, ctx: Ctx):
        if isinstance(s, A.Block):
            self.block_stmts(s.body, ctx.sub())
        elif isinstance(s, A.ExprStmt):
            self.expr_stmt(s, ctx)
        elif isinstance(s, A.If):
            self.cond(s.cond, ctx, "if")
            if s.cond.cv is not None:
                if s.cond.cv == 0:
                    self.err("GPC3007", "Condition is always false", s.cond.span)
                elif self.extended:
                    self.err("GPC3011", "Condition is always true", s.cond.span)
            self.stmt(s.then, ctx.sub())
            if s.other is not None:
                self.stmt(s.other, ctx.sub())
        elif isinstance(s, (A.While, A.DoWhile, A.For)):
            self.loop(s, ctx)
        elif isinstance(s, A.Switch):
            self.switch(s, ctx)
        elif isinstance(s, A.Break):
            if not ctx.breakable:
                self.err("GPC4005", "'break' is not allowed outside a loop or switch", s.span)
        elif isinstance(s, A.Continue):
            self.zl_only("continue", s.span)
            if not ctx.loop:
                self.err("GPC4005", "'continue' is not allowed outside a loop", s.span)
        elif isinstance(s, A.Return):
            if ctx.owner != "function":
                self.err("GPC4005", "Cannot use 'return' outside of a function", s.span,
                         hint="Only functions can return; use 'break' or restructure the condition.")
                if s.value is not None:
                    self.expr(s.value, ctx, used=True)
                return
            f = ctx.owner_sym
            if s.value is None:
                f.returns_void = True
            else:
                self.expr(s.value, ctx.sub(in_return=True, loop=ctx.loop, breakable=ctx.breakable), used=True)

    def loop(self, s, ctx: Ctx):
        inner = ctx.sub(loop=ctx.loop + 1, breakable=ctx.breakable + 1)
        if isinstance(s, A.For):
            if s.init is not None:
                self.expr(s.init, ctx, used=False)
            if s.cond is not None:
                self.cond(s.cond, ctx, "for")
            if s.step is not None:
                self.expr(s.step, ctx, used=False)
            cond_true = s.cond is None or (s.cond.cv not in (None, 0))
            code, what = "GPC4028", "for"
        else:
            self.cond(s.cond, ctx, "while")
            cond_true = s.cond.cv not in (None, 0)
            code, what = ("GPC4026", "do-while") if isinstance(s, A.DoWhile) else ("GPC4027", "while")
        if not isinstance(s, A.DoWhile) and s.cond is not None and s.cond.cv == 0:
            self.err("GPC3007", "Condition is always false", s.cond.span)
        self.stmt(s.body, inner)
        if cond_true and not _exits(s.body, 0):
            self.err(code, f"Never-ending {what} loop: condition is always true and body has no break or return",
                     s.span, hint="Only main may loop forever; add a break or a real condition.")

    def switch(self, s: A.Switch, ctx: Ctx):
        self.zl_only("switch", s.span)
        self.expr(s.expr, ctx, used=True)
        if not s.cases:
            self.err("GPC6026", "Switch statement has no cases and has no effect", s.span)
        seen: dict[int, A.Case] = {}
        inner = ctx.sub(loop=ctx.loop, breakable=ctx.breakable + 1)
        for i, c in enumerate(s.cases):
            if c.value is not None:
                self.expr(c.value, ctx, used=True)
                if c.value.cv is None:
                    self.err("GPC5138", "Case value must be an integer constant", c.value.span)
                elif c.value.cv in seen:
                    self.err("GPC5139", f"Duplicate case value '{c.value.cv}'", c.value.span)
                else:
                    seen[c.value.cv] = c
            self.stmt(c.body, inner)
            if i + 1 < len(s.cases) and c.body.body and not _ends_case(c.body):
                self.err("GPC6018", "Switch case falls through to the next case without break or return", c.span)
        if sum(1 for c in s.cases if c.value is None) > 1:
            self.err("GPC5139", "Duplicate case value 'default'", s.span)

    def expr_stmt(self, s: A.ExprStmt, ctx: Ctx):
        e = s.expr
        if isinstance(e, A.Call) and e.name in ("wait", "call"):
            if ctx.owner != "combo":
                self.err("GPC4010", f"'{e.name}' is only allowed inside combos. Use '{e.name}' within a combo block.",
                         e.name_span)
            elif not ctx.combo_root:
                self.err("GPC4010", f"'{e.name}' is only allowed at the root level of combos, not inside nested "
                         "blocks (if, while, for, etc.).", e.name_span)
            self.combo_command(e, ctx)
            return
        if isinstance(e, A.Cond):
            self.err("GPC4032", "Conditional expression result is not used", e.span,
                     hint="Use if/else, or assign the result: x = c ? a : b;")
        before = len(self.rep.errors)
        self.expr(e, ctx, used=False)
        if not isinstance(e, A.Cond) and not _has_effect(e) and not (
                isinstance(e, A.Name) and len(self.rep.errors) > before):
            self.err("GPC5145", "Expression has no effect", e.span,
                     hint="Did you mean '=' instead of '=='?" if isinstance(e, A.Binary) and e.op == "==" else "")

    def combo_command(self, e: A.Call, ctx: Ctx):
        e.cv = None
        if len(e.args) != 1:
            self.err("GPC5130", f"Function '{e.name}' expects 1 argument(s), but got {len(e.args)}", e.span)
            for a in e.args:
                self.expr(a, ctx, used=True)
            return
        if e.name == "wait":
            a = e.args[0]
            self.expr(a, ctx, used=True)
            p = self.builtin_funcs["wait"]["params"][0]
            for key in ("hard_range", "recommended_range"):
                if a.cv is None or not p.get(key):
                    continue
                spans = B.parse_range(p[key], self.bits, p.get("type", ""))
                if spans and not B.in_ranges(a.cv, spans):
                    lo, hi = spans[0][0], spans[-1][1]
                    if key == "hard_range":
                        self.err("GPC5132", f"wait() duration {a.cv} is outside valid range [{lo}..{hi}]", a.span)
                    else:
                        self.err("GPC6010", f"Argument 1 of 'wait' is {a.cv}, "
                                 f"{'minimum is ' + str(lo) if a.cv < lo else 'maximum is ' + str(hi)}", a.span,
                                 hint=f"Recommended: {lo}..{hi} ms (AL-033).")
                    break
            return
        target = self.combo_arg(e, ctx)
        if target is None:
            return
        if ctx.owner == "combo" and target.name == ctx.owner_sym.name:
            self.err("GPC4015", f"Combo '{target.name}' cannot call itself. Recursive combo calls are not allowed.",
                     e.span)
        if ctx.owner == "combo":
            self.combo_calls.setdefault(ctx.owner_sym.name, set()).add(target.name)

    def combo_arg(self, e: A.Call, ctx: Ctx) -> Sym | None:
        a = e.args[0]
        if not isinstance(a, A.Name):
            self.err("GPC4009", f"The argument to {e.name}() must be a combo name, not an expression.", a.span)
            self.expr(a, ctx, used=True)
            return None
        c = self.combos.get(a.name)
        if c is None:
            other = self.data.get(a.name) or self.funcs.get(a.name)
            if other is not None:
                self.err("GPC4009", f"'{a.name}' is {'an' if KIND_WORD[other.kind][0] in 'aeiou' else 'a'} "
                         f"{KIND_WORD[other.kind]} and cannot be used as a combo name in {e.name}(). "
                         "Only combo names are allowed here.", a.span)
            else:
                self.err("GPC5129", f"Combo '{a.name}' is not defined. Make sure you've declared this combo "
                         f"before using it in {e.name}().", a.span, hint=self.suggest(a.name, self.combos))
            return None
        a.sym = c
        a.cv = None
        c.uses += 1
        key = self.owner_key(ctx)
        if e.name in COMBO_STARTERS:
            self.edges.setdefault(key, set()).add(("c", c.name))
        else:
            self.combo_refs.append((c.name, e.name, e.span, key))
        return c

    @staticmethod
    def owner_key(ctx: Ctx) -> str:
        if ctx.owner in ("combo", "function"):
            return ("c:" if ctx.owner == "combo" else "f:") + ctx.owner_sym.name
        return ctx.owner

    # ---------------------------------------------------------------- expressions
    def expr(self, e: A.Expr, ctx: Ctx, used: bool = True):
        """Check e, resolve names and set e.cv (constant value or None)."""
        e.cv = None
        m = getattr(self, "x_" + type(e).__name__)
        m(e, ctx, used)

    def x_Num(self, e: A.Num, ctx, used):
        e.cv = e.value

    def x_Str(self, e: A.Str, ctx, used):
        self.err("GPC5106", "String literals are not supported in expression context", e.span,
                 hint="Declare 'const string NAME = \"...\";' and pass it, or pass the string as a whole argument.")

    def lookup(self, name: str, ctx: Ctx) -> Sym | None:
        if ctx.owner == "function":
            for p in ctx.owner_sym.params:
                if p.name == name:
                    return p
        return self.data.get(name)

    def x_Name(self, e: A.Name, ctx, used):
        s = self.lookup(e.name, ctx)
        if s is not None:
            e.sym = s
            s.uses += 1
            if s.kind == "define":
                e.cv = self.eval_define(s)
            elif s.kind == "enum":
                e.cv = self.eval_enum(s)
            elif s.kind in ("var", "array", "param"):
                if used:
                    s.reads += 1
            elif s.kind == "const":
                if ctx.owner != "const":
                    self.err("GPC4006", f"Const array '{e.name}' must be indexed or passed to addr()", e.span,
                             hint=f"Use {e.name}[i], sizeof({e.name}) or addr({e.name}).")
            return
        if e.name in self.builtin_vals:
            e.cv = wrap(self.builtin_vals[e.name], self.bits)
            e.sym = "builtin"
            return
        if e.name in self.funcs or e.name in self.builtin_funcs:
            self.err("GPC4004", f"'{e.name}' is a function and cannot be used as a variable or value", e.span,
                     hint=f"Call it: {e.name}(...)")
            return
        if e.name in self.combos:
            self.err("GPC4010", f"'{e.name}' is a combo and cannot be used as a variable or value", e.span,
                     hint=f"Use combo_run({e.name}) or combo_running({e.name}).")
            return
        pool = set(self.data) | set(self.builtin_vals)
        if ctx.owner == "function":
            pool |= {p.name for p in ctx.owner_sym.params}
        hint = self.suggest(e.name, pool)
        if not hint and e.name.isupper():
            hint = "It may be an undocumented constant of the official compiler (A-025)."
        self.err("GPC4002", f"'{e.name}' is not defined", e.span, hint=hint)

    def x_Unary(self, e: A.Unary, ctx, used):
        if e.op in ("++", "--"):
            self.lvalue(e.operand, ctx, "GPC5111", "Increment/decrement requires a variable operand")
            self.double_index(e.operand)
            return
        self.expr(e.operand, ctx, used=True)
        if e.operand.cv is not None:
            e.cv = unop(e.op, e.operand.cv, self.bits)

    def x_Postfix(self, e: A.Postfix, ctx, used):
        self.lvalue(e.operand, ctx, "GPC5111", "Increment/decrement requires a variable operand")
        self.double_index(e.operand)
        if used:
            word = "increment" if e.op == "++" else "decrement"
            if ctx.in_return:
                self.err("GPC6029", f"Postfix '{e.op}' in a return statement yields the value before the {word}.",
                         e.span, hint=f"Use prefix '{e.op}' if you meant the new value.")
            else:
                self.err("GPC6029", f"Postfix '{e.op}' result is used: the official compiler yields the value before the "
                         f"{word}; the original compiler yielded the new value (AL-007).", e.span,
                         hint=f"Use prefix '{e.op}' (same result on both compilers).")

    def x_Binary(self, e: A.Binary, ctx, used):
        self.expr(e.left, ctx, used=True)
        self.expr(e.right, ctx, used=True)
        a, b = e.left.cv, e.right.cv
        op = e.op
        if op in ("/", "%") and b == 0:
            self.err("ZLN5001", f"{'Division' if op == '/' else 'Modulo'} by zero in a constant expression",
                     e.span, hint="At runtime this would give 0 (AL-016).")
            return
        if op in ("<<", ">>") and b is not None and not 0 <= b < self.bits:
            self.err("GPC6017", f"Shift amount {b} exceeds maximum of {self.bits - 1} for {self.bits}-bit target",
                     e.right.span)
        if a is not None and b is not None:
            e.cv = binop(op, a, b, self.bits)
            if op == "/" and e.cv == 0 and a != 0:
                self.err("GPC6015", "Division with constant operands results in 0", e.span)
            if op == "%" and e.cv == 0 and a != 0:
                self.err("GPC6016", "Modulus with constant operands results in 0", e.span)
        elif op == "&&" and a == 0 or op == "||" and a not in (None, 0):
            e.cv = 0 if op == "&&" else 1

    def x_Assign(self, e: A.Assign, ctx, used):
        if e.op in ("&=", "|=", "^=", "<<=", ">>=", "&&=", "||=", "^^="):
            self.zl_only(f"'{e.op}'", e.span)
        self.lvalue(e.target, ctx, "GPC4007", "Invalid assignment target", compound=e.op != "=")
        self.expr(e.value, ctx, used=True)
        if e.op in ("/=", "%=") and e.value.cv == 0:
            self.err("ZLN5001", f"{'Division' if e.op == '/=' else 'Modulo'} by zero in a constant expression",
                     e.span, hint="At runtime this would give 0 (AL-016).")
        if e.op != "=":
            self.double_index(e.target)
        if e.op in ("<<=", ">>=") and e.value.cv is not None and not 0 <= e.value.cv < self.bits:
            self.err("GPC6017", f"Shift amount {e.value.cv} exceeds maximum of {self.bits - 1} for {self.bits}-bit "
                     "target", e.value.span)

    def double_index(self, t: A.Expr):
        """A read-modify-write evaluates the index twice (GPC6030, AL-018): warn on any side effect."""
        if not isinstance(t, A.Index) or not _has_effect(t.index):
            return
        calls = _calls(t.index)
        if calls:
            msg = f"Function '{calls[0].name}' is called twice: the array index is evaluated once for the read and once for the write"
        else:
            msg = "The array index has a side effect and is evaluated twice: once for the read and once for the write"
        self.err("GPC6030", msg, t.index.span, hint="Store the index in a variable first.")

    def lvalue(self, t: A.Expr, ctx: Ctx, code: str, msg: str, compound: bool = True):
        if isinstance(t, A.Name):
            s = self.lookup(t.name, ctx)
            if s is not None and s.kind in ("var", "array", "param"):
                t.sym = s
                s.writes += 1
                s.uses += 1
                if compound:
                    s.reads += 1
                return
            if s is None and t.name not in self.builtin_vals and t.name not in self.funcs \
                    and t.name not in self.combos and t.name not in self.builtin_funcs:
                self.expr(t, ctx, used=True)    # reports GPC4002
                return
            what = KIND_WORD.get(s.kind, s.kind) if s is not None else (
                "built-in constant" if t.name in self.builtin_vals else "function" if (
                    t.name in self.funcs or t.name in self.builtin_funcs) else "combo")
            self.err(code, msg, t.span, hint=f"'{t.name}' is a {what} and cannot be modified.")
            return
        if isinstance(t, A.Index):
            base = t.base
            if isinstance(base, A.Name):
                s = self.lookup(base.name, ctx)
                if s is not None and s.kind in ("var", "array"):
                    self.x_Index(t, ctx, True, write=True)
                    s.writes += 1
                    return
                if s is not None and s.kind == "const":
                    self.x_Index(t, ctx, True)
                    self.err(code, msg, t.span, hint=f"Const array '{base.name}' is read-only.")
                    return
            self.x_Index(t, ctx, True)
            self.err(code, msg, t.span)
            return
        self.expr(t, ctx, used=True)
        self.err(code, msg, t.span, hint="Only variables, parameters and array elements can be assigned.")

    def x_Cond(self, e: A.Cond, ctx, used):
        self.zl_only("'?:'", e.span)
        self.expr(e.cond, ctx, used=True)
        self.expr(e.then, ctx, used=True)
        self.expr(e.other, ctx, used=True)
        if e.cond.cv is not None:
            e.cv = e.then.cv if e.cond.cv else e.other.cv

    def x_Index(self, e: A.Index, ctx, used, write: bool = False):
        # 2-D const access: Index(Index(Name, r), c)
        if isinstance(e.base, A.Index):
            inner = e.base
            self.expr(e.index, ctx, used=True)
            self.expr(inner.index, ctx, used=True)
            base = inner.base
            s = self.lookup(base.name, ctx) if isinstance(base, A.Name) else None
            if s is None or s.kind != "const" or s.dims != 2 or s.ctype not in CONST_TYPE_INFO:
                if isinstance(base, A.Name) and s is None:
                    self.expr(base, ctx, used=True)
                else:
                    self.err("GPC4006", "2D array access not supported in this context", e.span,
                             hint="Only 2-D numeric const arrays take two indexes.")
                return
            base.sym, e.sym = s, s
            s.uses += 1
            self.check_const_index(s, inner.index, s.rows)
            self.check_const_index(s, e.index, s.cols)
            return
        self.expr(e.index, ctx, used=True)
        base = e.base
        if not isinstance(base, A.Name):
            self.expr(base, ctx, used=True)
            self.err("GPC4006", "Only named arrays can be indexed", e.span)
            return
        s = self.lookup(base.name, ctx)
        if s is None:
            self.expr(base, ctx, used=True)
            return
        base.sym = s
        e.sym = s
        s.uses += 1
        if s.kind in ("var", "array"):
            if not write:
                s.reads += 1
            i = e.index.cv
            if i is not None:
                slot = s.slot + i
                if slot < 0:
                    self.err("GPC4022", f"Array access '{s.name}[{i}]' resolves to slot {slot}, which is below slot 0",
                             e.span)
                elif slot >= self.slots:
                    self.err("GPC4023", f"Array access '{s.name}[{i}]' resolves to slot {slot}, which is past the "
                             f"last allocated slot ({self.slots - 1})", e.span)
            return
        if s.kind == "const":
            if s.dims == 2 and s.ctype in CONST_TYPE_INFO:
                self.err("GPC4031", f"Const array '{s.name}' is multi dimensional but is used as if it was single "
                         "dimensional", e.span, hint=f"Use {s.name}[row][column].")
                return
            n = s.rows if s.ctype in CONST_TYPE_INFO or s.dims else s.nbytes
            self.check_const_index(s, e.index, n)
            return
        self.err("GPC4006", f"'{s.name}' is a {KIND_WORD[s.kind]} and cannot be indexed", e.span)

    def check_const_index(self, s: Sym, idx: A.Expr, n: int):
        i = idx.cv
        if i is None:
            return
        if i < 0:
            self.err("GPC4020", f"Const array '{s.name}' accessed with negative index {i}", idx.span)
        elif i >= n:
            self.err("GPC4021", f"Const array '{s.name}' index {i} is out of bounds (size: {n})", idx.span)

    def x_Sizeof(self, e: A.Sizeof, ctx, used):
        self.zl_only("sizeof", e.span)
        if e.type_name is not None:
            v = SIZEOF_TYPES.get(e.type_name)
            if v is None:
                self.err("GPC5113", f"sizeof({e.type_name}) is not supported", e.span)
                return
            e.cv = v
            return
        op = e.operand
        if isinstance(op, A.Name):
            s = self.lookup(op.name, ctx)
            if s is not None:
                op.sym = s
                s.uses += 1
                if s.kind == "const":
                    e.cv = s.nbytes if (s.ctype == "string" and s.dims == 0) else s.rows
                    return
                if s.kind in ("var", "array", "param"):
                    e.cv = self.array_size(s) if s.kind == "array" else 1
                    return
            elif op.name in SIZEOF_TYPES or op.name in self.builtin_vals:
                pass
            else:
                self.expr(op, ctx, used=True)
                return
        elif isinstance(op, A.Index) and isinstance(op.base, A.Name):
            s = self.lookup(op.base.name, ctx)
            if s is not None and s.kind == "const" and s.dims == 2:
                self.expr(op.index, ctx, used=True)
                op.base.sym = s
                s.uses += 1
                e.cv = s.cols
                return
            if s is not None and s.kind in ("var", "array", "const"):
                self.expr(op, ctx, used=True)
                e.cv = 1
                return
        self.err("GPC4030", "sizeof() requires a variable, array access, or type keyword", e.span)

    def x_Addr(self, e: A.Addr, ctx, used):
        self.zl_only("addr", e.span)
        if not self.addr_ready and not isinstance(e.operand, A.Str):
            self.err("GPC5102", "The constant 'data' could not be computed at compile-time.", e.span,
                     hint="addr() of const data can't be used inside data(...): the const addresses depend on it.")
            return
        op = e.operand
        if isinstance(op, A.Str):
            self.string_addr(op.value)
            e.string = op.value
            return
        if isinstance(op, A.Name):
            s = self.lookup(op.name, ctx)
            if s is not None and s.kind == "const":
                op.sym = s
                s.uses += 1
                e.cv = s.addr
                return
            if s is not None:
                self.err("GPC5126", f"addr() only works with const arrays. '{op.name}' is a "
                         f"{KIND_WORD[s.kind]}, not a const array.", op.span)
                return
            self.expr(op, ctx, used=True)
            if op.sym == "builtin" or op.name in self.builtin_vals:
                self.err("GPC5126", f"addr() only works with const arrays. '{op.name}' is a built-in constant, "
                         "not a const array.", op.span)
            return
        if isinstance(op, A.Index) and isinstance(op.base, A.Name):
            s = self.lookup(op.base.name, ctx)
            if s is not None and s.kind == "const":
                self.expr(op.index, ctx, used=True)
                op.base.sym, op.sym = s, s
                s.uses += 1
                i = op.index.cv
                if i is not None:
                    if s.row_addrs:
                        self.check_const_index(s, op.index, len(s.row_addrs))
                        if 0 <= i < len(s.row_addrs):
                            e.cv = s.row_addrs[i]
                    else:
                        n = s.rows
                        self.check_const_index(s, op.index, n)
                        stride = s.elem * (s.cols if s.dims == 2 else 1)
                        e.cv = s.addr + i * stride
                return
        self.expr(op, ctx, used=True)
        self.err("GPC5126", "addr() only works with const arrays.", op.span)

    # ---------------------------------------------------------------- calls
    def x_Call(self, e: A.Call, ctx, used):
        name = e.name
        if name in ("wait", "call"):
            self.err("GPC5133", f"{name}() cannot be used in an expression context", e.span)
            self.combo_command(e, ctx)
            return
        f = self.funcs.get(name)
        if f is not None:
            e.sym = f
            f.uses += 1
            self.edges.setdefault(self.owner_key(ctx), set()).add(("f", name))
            if len(e.args) != len(f.params):
                self.err("GPC5130", f"Function '{name}' expects {len(f.params)} argument(s), but got {len(e.args)}",
                         e.span)
            for a in e.args:
                if isinstance(a, A.Str):
                    self.string_addr(a.value)
                    a.cv = None
                else:
                    self.expr(a, ctx, used=True)
            if used and not f.returns_value:
                self.err("GPC5134", f"Function '{name}' does not return a value and cannot be used where a value "
                         "is required", e.span)
            return
        spec = self.builtin_funcs.get(name)
        if spec is None:
            if name in self.combos:
                self.err("GPC4010", f"'{name}' is a combo and cannot be called as a function. Use combo keywords "
                         f"like combo_run({name}) instead.", e.name_span)
            elif self.lookup(name, ctx) is not None:
                self.err("GPC4004", f"'{name}' is not a function and cannot be called", e.name_span)
            else:
                self.err("GPC5128", f"Function '{name}' is not defined", e.name_span,
                         hint=self.suggest(name, set(self.funcs) | set(self.builtin_funcs)))
            for a in e.args:
                if not isinstance(a, A.Str):
                    self.expr(a, ctx, used=True)
            return
        e.sym = "builtin"
        self.builtin_call(e, spec, ctx, used)

    def builtin_call(self, e: A.Call, spec: dict, ctx: Ctx, used: bool):
        name, args, params = e.name, e.args, spec["params"]
        status = spec["status"]
        if status == "legacy_only":
            self.err("ZLN5002", f"'{name}' is not supported: removed in version 1.0.2 of the official compiler and undocumented "
                     "on the original device (AF-24)", e.name_span)
        elif status == "unsupported_on_zen":
            if self.bits == 32:
                self.err("ZLN5002", f"'{name}' is not supported: it is not a function of the original device (AF-12)", e.name_span)
            else:
                self.err("ZLN5002", f"'{name}' is not supported on the original device; it does nothing here (AF-12)",
                         e.name_span, severity="warning")
        elif status == "alias_candidate":
            canon = next((k for k, v in self.builtin_funcs.items() if name in " ".join(v["aliases"])), "")
            self.err("ZLN6003", f"'{name}' is an alias of '{canon}'", e.name_span)
        if spec.get("deprecated_diag") == "GPC6011":
            self.err("GPC6011", f"Function '{name}' is deprecated", e.name_span,
                     hint="Use 'print' instead." if name == "printf" else "")
        elif spec.get("deprecated_diag") == "GPC9000":
            repl = {"dbyte": "duint8", "dchar": "dint8", "dword": "dint16"}.get(name, "")
            self.err("GPC9000", f"Function '{name}' is deprecated — use '{repl}'", e.name_span)
        if spec["bits"] == "32" and self.bits == 16:
            self.zl_only(f"'{name}()'", e.name_span)
        if name == "set_pvar" and ctx.loop:
            self.err("GPC9001", "'set_pvar': Using set_pvar in a loop may shorten device lifespan. You can ignore "
                     "this warning if you know what you are doing.", e.name_span)
        if name == "combo_restart" and ctx.owner == "init":
            self.err("GPC6024", "combo_restart in init section is equivalent to combo_run", e.name_span)
        # argument count
        n, want = len(args), len(params)
        if name in COMBO_FUNCS_ALL and n == 1:
            self.err("ZLN6001", f"'{name}' takes no arguments in the official compiler; the argument is ignored", e.span)
            a = args[0]
            if not (isinstance(a, A.Name) and a.name in self.combos):
                self.expr(a, ctx, used=True)
            params, args = [], []
        elif name == "adt_off" and n == 0:
            if self.bits == 32:
                self.err("ZLN6002", "The official compiler expects a trigger argument: adt_off(PS5_L2) or adt_off(PS5_R2); "
                         "resetting both", e.span)
            params = []
        elif name == "sensitivity" and n == 6:
            self.err("GPC9002", "Function 'sensitivity' no longer accepts 6 parameters. Deadzone adjustment and "
                     "cutoff values are ignored.", e.span, severity="warning")
            params = params + [{"name": "ignored", "type": ""}] * 3
        elif n != want:
            self.err("GPC5130", f"Function '{name}' expects {want} argument(s), but got {n}", e.span)
        # arguments
        vals: list[int | None] = []
        for i, a in enumerate(args):
            p = params[i] if i < len(params) else {"type": ""}
            if B.is_combo_param(p):
                c = self.combo_arg(e, ctx) if i == 0 else None
                vals.append(None)
                if c is not None and ctx.owner == "combo" and c.name == ctx.owner_sym.name \
                        and name in ("combo_run", "combo_resume"):
                    self.err("GPC3008", f"Combo '{c.name}' is trying to {name}() itself. This has no effect since the "
                             "combo is already running.", e.span)
                continue
            if isinstance(a, A.Str):
                if B.takes_string(p):
                    self.string_addr(a.value)
                    a.cv = None
                else:
                    self.x_Str(a, ctx, True)
                vals.append(None)
                continue
            if B.is_lvalue_param(p):
                self.lvalue(a, ctx, "GPC4007", "Invalid assignment target")
                vals.append(None)
                continue
            self.expr(a, ctx, used=True)
            vals.append(a.cv)
            if p.get("const_only") and a.cv is None:
                self.err("GPC5131", f"Argument {i + 1} of '{name}' must be a compile-time constant", a.span)
        for i, p in enumerate(params[:len(args)]):
            v = vals[i]
            if v is None:
                continue
            for key, code in (("hard_range", "GPC5153"), ("recommended_range", "GPC6010")):
                rng = p.get(key)
                if not rng:
                    continue
                spans = B.parse_range(rng, self.bits, p.get("type", ""))
                if spans is None:
                    if vals[0] is None:
                        continue
                    a0 = args[0]
                    spans = B.per_identifier_band(a0.name if isinstance(a0, A.Name) else None, vals[0])
                if not B.in_ranges(v, spans):
                    lo, hi = spans[0][0], spans[-1][1]
                    bound = f"minimum is {lo}" if v < lo else f"maximum is {hi}"
                    self.err(code, f"Argument {i + 1} of '{name}' is {v}, {bound}", args[i].span,
                             hint=f"Allowed: {B.describe(spans)}.")
                    break
        rtype = spec["returns"]
        if used and rtype == "void":
            self.err("GPC5134", f"Function '{name}' does not return a value and cannot be used where a value is "
                     "required", e.span)
        if not used and rtype != "void" and spec["kind"] != "combo_command":
            self.err("GPC5135", f"Return value of '{name}' is not used", e.span, severity="warning",
                     hint="The official compiler rejects this; GPCWindows warns (AL-014).")

    # ---------------------------------------------------------------- whole program
    def whole_program(self):
        if not self.main_blocks or all(not b.body for b in self.main_blocks):
            span = self.main_blocks[0].span if self.main_blocks else self.prog.span
            self.err("GPC6037", "No main block, or the main block is empty", Span(span.start, span.start, span.line,
                                                                                  span.col, span.line, span.col))
        # reachability
        live_f, live_c = set(), set()
        work = ["init", "main"]
        seen = set(work)
        while work:
            k = work.pop()
            for kind, name in self.edges.get(k, ()):
                key = ("f:" if kind == "f" else "c:") + name
                if key in seen:
                    continue
                seen.add(key)
                (live_f if kind == "f" else live_c).add(name)
                work.append(key)
        self.live_f, self.live_c = live_f, live_c
        for f in self.funcs.values():
            if f.name not in live_f:
                self.err("GPC3005", f"Function '{f.name}' is never called and has been removed", f.span)
        for c in self.combos.values():
            if c.name not in live_c:
                self.err("GPC3006", f"Combo '{c.name}' is never run and has been removed", c.span)
        for cname, kw, span, owner in self.combo_refs:
            if cname not in live_c and (owner in ("init", "main") or owner[2:] in live_f | live_c):
                self.err("GPC3018", f"'{kw}({cname})' has been removed because combo '{cname}' was removed", span)
        # combo call() cycles
        for start in self.combo_calls:
            path = self.find_cycle(start, self.combo_calls)
            if path and len(path) > 2 and path[0] == start:
                self.err("GPC4016", f"Combo '{start}' is part of a circular call chain: {' → '.join(path)}. "
                         "Mutual recursion between combos is not allowed.", self.combos[start].span)
        # function recursion
        fgraph = {k[2:]: {n for kind, n in v if kind == "f"} for k, v in self.edges.items() if k.startswith("f:")}
        for f in fgraph:
            if self.find_cycle(f, fgraph):
                self.err("GPC6036", f"Recursive function call detected: {f}. Cannot statically determine max stack "
                         "usage.", self.funcs[f].span)
        if self.extended:
            for s in self.variables:
                if s.uses == 0:
                    self.err("GPC6019", f"Variable '{s.name}' is declared but never directly used", s.span)
                elif s.kind == "var" and s.reads == 0 and s.writes:
                    self.err("GPC6020", f"Variable '{s.name}' is directly assigned but never directly read", s.span)
                elif s.kind == "var" and s.writes == 0 and s.reads and s.slot not in self.var_init:
                    self.err("GPC6021", f"Variable '{s.name}' is directly read but never directly assigned "
                             "(always has default value 0)", s.span)
            for s in self.data.values():
                if s.kind == "const" and s.uses == 0:
                    self.err("GPC6022", f"Const array '{s.name}' is declared but never used", s.span)

    @staticmethod
    def find_cycle(start: str, graph: dict) -> list | None:
        stack = [(start, [start])]
        seen = set()
        while stack:
            node, path = stack.pop()
            for n in graph.get(node, ()):
                if n == start:
                    return path + [start]
                if n not in seen:
                    seen.add(n)
                    stack.append((n, path + [n]))
        return None

    def run(self) -> Checked:
        self.declare()
        self.layout_data()
        self.layout_variables()
        for s in list(self.data.values()):
            if s.kind == "define":
                self.eval_define(s)
            elif s.kind == "enum":
                self.eval_enum(s)
        self.fill_consts()
        self.var_initializers()
        self.check_remaps()
        self.check_bodies()
        self.place_strings()
        self.whole_program()
        return Checked(self.prog, self.bits, self.data_bytes, self.variables, self.slots, self.var_init,
                       self.funcs, self.combos, self.init_blocks, self.main_blocks, self.remaps,
                       self.live_f, self.live_c, self.strings)


# -------------------------------------------------------------------- AST queries
def _walk(n):
    """Yield every AST node under n (statements and expressions)."""
    stack = [n]
    while stack:
        x = stack.pop()
        if x is None:
            continue
        yield x
        if isinstance(x, list):
            stack.extend(x)
            continue
        for k, v in vars(x).items():
            if k in ("sym", "span", "cv", "name_span", "op_span", "type_span", "string"):
                continue
            if isinstance(v, (A.Node, list)):
                stack.append(v)


def _returns(body):
    return [x for x in _walk(body) if isinstance(x, A.Return)]


def _calls(e):
    return [x for x in _walk(e) if isinstance(x, A.Call)]


def _has_call(e) -> bool:
    return bool(_calls(e))


def _has_effect(e) -> bool:
    return any(isinstance(x, (A.Assign, A.Call)) or isinstance(x, A.Postfix)
               or isinstance(x, A.Unary) and x.op in ("++", "--") for x in _walk(e))


def _exits(s, depth: int) -> bool:
    """Does statement s contain a return, or a break that leaves the loop being checked?"""
    if isinstance(s, A.Return):
        return True
    if isinstance(s, A.Break):
        return depth == 0
    if isinstance(s, A.Block):
        return any(_exits(x, depth) for x in s.body)
    if isinstance(s, A.If):
        return _exits(s.then, depth) or (s.other is not None and _exits(s.other, depth))
    if isinstance(s, (A.While, A.DoWhile, A.For)):
        return _exits(s.body, depth + 1)
    if isinstance(s, A.Switch):
        return any(_exits(c.body, depth + 1) for c in s.cases)
    return False


def _ends_case(b: A.Block) -> bool:
    last = b.body[-1] if b.body else None
    if isinstance(last, (A.Break, A.Return, A.Continue)):
        return True
    if isinstance(last, A.Block):
        return bool(last.body) and _ends_case(last)
    if isinstance(last, A.If) and last.other is not None:
        return _ends_case(_as_block(last.then)) and _ends_case(_as_block(last.other))
    return False


def _as_block(s) -> A.Block:
    return s if isinstance(s, A.Block) else A.Block(s.span, [s])


class _NotPure(Exception):
    pass


_REFERENCE = {"min": (2, lambda a, b: min(a, b)), "max": (2, lambda a, b: max(a, b)),
              "clamp": (3, lambda v, lo, hi: lo if v < lo else hi if v > hi else v)}
_PROBES = (-40000, -100, -7, -1, 0, 1, 3, 7, 50, 100, 40000)


def _matches_builtin(d: A.Function, bits: int) -> bool:
    """Does a user min/max/clamp compute exactly the built-in (GPC3010)? Checked on probe values."""
    n, ref = _REFERENCE[d.name]
    if len(d.params) != n:
        return False
    names = [p.name for p in d.params]
    import itertools
    probes = [c for c in itertools.product(_PROBES, repeat=n) if n < 3 or c[1] <= c[2]]
    try:
        return all(_pure_call(d.body, dict(zip(names, args)), bits) == ref(*args) for args in probes)
    except _NotPure:
        return False


def _pure_call(body: A.Stmt, env: dict, bits: int) -> int:
    class Ret(Exception):
        def __init__(self, v):
            self.v = v

    def ev(e):
        if isinstance(e, A.Num):
            return e.value
        if isinstance(e, A.Name) and e.name in env:
            return env[e.name]
        if isinstance(e, A.Unary) and e.op in ("-", "!", "~"):
            return unop(e.op, ev(e.operand), bits)
        if isinstance(e, A.Binary):
            return binop(e.op, ev(e.left), ev(e.right), bits)
        if isinstance(e, A.Cond):
            return ev(e.then) if ev(e.cond) else ev(e.other)
        raise _NotPure()

    def run(st):
        if isinstance(st, A.Block):
            for x in st.body:
                run(x)
        elif isinstance(st, A.If):
            if ev(st.cond):
                run(st.then)
            elif st.other is not None:
                run(st.other)
        elif isinstance(st, A.Return) and st.value is not None:
            raise Ret(ev(st.value))
        else:
            raise _NotPure()

    try:
        run(body)
    except Ret as r:
        return r.v
    raise _NotPure()


def analyze(prog: A.Program, rep: Reporter, bits: int = 32, extended: bool = True) -> Checked:
    return Analyzer(prog, rep, bits, extended).run()
