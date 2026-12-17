"""Lower the checked AST to the runtime program form (D-036).

The program is a tree IR of plain tuples, lists and ints: names are resolved
to slots, parameters, function/combo indexes and data addresses; constants are
folded; syntax sugar is gone. It pickles cheaply (control → engine, ARCHITECTURE
§7) and the engine builds closures from it (Phase 6). `verify()` checks the
structure so a malformed program can't crash the VM.

Expression nodes
  ('k', v)                    constant
  ('g', slot)                 global variable
  ('gx', slot, e)             global at slot + e (sequential aliasing, §4.3)
  ('p', i)                    function parameter i
  ('set', lv, e)              assignment; value is the stored value
  ('cset', op, lv, e)         compound assignment `lv op= e`: read lv, evaluate e, write lv. A ('gx', slot, i)
                              lvalue evaluates i twice, once for the read and once for the write (GPC6030,
                              AL-018). `&&=`/`||=` are lowered to ('set', lv, ('and'|'or', lv, e)).
  ('inc', lv, delta, post)    ++/--; post=1 yields the old value (Live, AL-007); a 'gx' index is evaluated
                              twice like cset
  ('un', op, e)  ('bin', op, a, b)  ('and', a, b)  ('or', a, b)  ('cond', c, a, b)
  ('call', fidx, [args])      user function
  ('bi', name, [args])        built-in; args may be ('combo', idx) or ('ref', lv)
  ('cr', ctype, addr, e)      const element read at addr + e*size(ctype)
  ('cr2', ctype, addr, r, c, cols)
  ('tab', [addrs], e)         record/string-row address (0 when out of range)
lvalues: ('g', slot) | ('gx', slot, e) | ('p', i)
Statement nodes
  ('blk', [s]) ('expr', e) ('if', c, s, s|None) ('while', c, s) ('do', s, c)
  ('for', e|None, c|None, e|None, s) ('switch', e, [(v|None, s)]) ('break',) ('continue',)
  ('ret', e|None) ('wait', e) ('callc', combo_idx)
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import ast as A
from .diagnostics import Reporter
from .sema import COMBO_FUNCS_ALL, CONST_TYPE_INFO, Checked

IR_VERSION = 1


@dataclass
class Function:
    name: str
    nparams: int
    body: tuple
    returns_value: bool
    live: bool


@dataclass
class Combo:
    name: str
    body: tuple
    live: bool


@dataclass
class Program:
    bits: int
    slots: int
    var_init: list                      # [(slot, value)]
    data: bytes
    functions: list = field(default_factory=list)
    combos: list = field(default_factory=list)
    init: tuple = ("blk", [])
    main: tuple = ("blk", [])
    remaps: list = field(default_factory=list)       # [(src, dst|None)] in source order; None = unmap
    variables: list = field(default_factory=list)    # [(name, slot, size)] for the debugger/visualizer
    version: int = IR_VERSION


class CodeGen:
    def __init__(self, ck: Checked, rep: Reporter):
        self.ck = ck
        self.rep = rep
        self.bits = ck.bits
        self.fidx = {name: s.index for name, s in ck.functions.items()}
        self.cidx = {name: s.index for name, s in ck.combos.items()}

    # ------------------------------------------------------------ statements
    def stmts(self, body: list[A.Stmt]) -> tuple:
        return ("blk", [self.stmt(s) for s in body])

    def stmt(self, s: A.Stmt) -> tuple:
        if isinstance(s, A.Block):
            return self.stmts(s.body)
        if isinstance(s, A.ExprStmt):
            e = s.expr
            if isinstance(e, A.Call) and e.name == "wait":
                return ("wait", self.expr(e.args[0]))
            if isinstance(e, A.Call) and e.name == "call":
                return ("callc", self.cidx[e.args[0].name])
            return ("expr", self.expr(e))
        if isinstance(s, A.If):
            c = s.cond.cv
            if c is not None:         # constant condition: dead branch removed (GPC3007)
                if c:
                    return self.stmt(s.then)
                return self.stmt(s.other) if s.other is not None else ("blk", [])
            return ("if", self.expr(s.cond), self.stmt(s.then), self.stmt(s.other) if s.other else None)
        if isinstance(s, A.While):
            return ("while", self.expr(s.cond), self.stmt(s.body))
        if isinstance(s, A.DoWhile):
            return ("do", self.stmt(s.body), self.expr(s.cond))
        if isinstance(s, A.For):
            return ("for", self.expr(s.init) if s.init else None, self.expr(s.cond) if s.cond else None,
                    self.expr(s.step) if s.step else None, self.stmt(s.body))
        if isinstance(s, A.Switch):
            return ("switch", self.expr(s.expr), [(c.value.cv if c.value is not None else None, self.stmt(c.body))
                                                   for c in s.cases])
        if isinstance(s, A.Break):
            return ("break",)
        if isinstance(s, A.Continue):
            return ("continue",)
        if isinstance(s, A.Return):
            return ("ret", self.expr(s.value) if s.value is not None else None)
        raise TypeError(type(s).__name__)

    # ------------------------------------------------------------ expressions
    def expr(self, e: A.Expr) -> tuple:
        if getattr(e, "cv", None) is not None:
            return ("k", e.cv)
        m = getattr(self, "e_" + type(e).__name__)
        return m(e)

    def e_Num(self, e):
        return ("k", e.value)

    def e_Name(self, e: A.Name):
        s = e.sym
        if s.kind == "param":
            return ("p", s.index)
        if s.kind in ("var", "array"):
            return ("g", s.slot)
        raise TypeError(f"name {e.name} ({s.kind}) has no runtime value")

    def lvalue(self, t: A.Expr) -> tuple:
        if isinstance(t, A.Name):
            return self.e_Name(t)
        if isinstance(t, A.Index):
            s = t.base.sym
            i = t.index.cv
            return ("g", s.slot + i) if i is not None else ("gx", s.slot, self.expr(t.index))
        raise TypeError("not an lvalue")

    def e_Unary(self, e: A.Unary):
        if e.op in ("++", "--"):
            return ("inc", self.lvalue(e.operand), 1 if e.op == "++" else -1, 0)
        return ("un", e.op, self.expr(e.operand))

    def e_Postfix(self, e: A.Postfix):
        # Live yields the old value; the legacy 16-bit compiler yielded the new one (AL-007).
        return ("inc", self.lvalue(e.operand), 1 if e.op == "++" else -1, 1 if self.bits == 32 else 0)

    def e_Binary(self, e: A.Binary):
        a, b = self.expr(e.left), self.expr(e.right)
        if e.op == "&&":
            return ("and", a, b)
        if e.op == "||":
            return ("or", a, b)
        return ("bin", e.op, a, b)

    def e_Assign(self, e: A.Assign):
        lv = self.lvalue(e.target)
        v = self.expr(e.value)
        if e.op == "=":
            return ("set", lv, v)
        if e.op in ("&&=", "||="):     # short-circuit like && / || (AL-017)
            return ("set", lv, ("and" if e.op == "&&=" else "or", lv, v))
        return ("cset", e.op[:-1], lv, v)

    def e_Cond(self, e: A.Cond):
        return ("cond", self.expr(e.cond), self.expr(e.then), self.expr(e.other))

    def e_Index(self, e: A.Index):
        if isinstance(e.base, A.Index):          # 2-D const
            s = e.sym
            return ("cr2", s.ctype, s.addr, self.expr(e.base.index), self.expr(e.index), s.cols)
        s = e.sym
        if s.kind in ("var", "array"):
            i = e.index.cv
            return ("g", s.slot + i) if i is not None else ("gx", s.slot, self.expr(e.index))
        if s.kind == "param":
            return ("p", s.index)
        # const data
        if s.row_addrs and s.dims:
            return ("tab", list(s.row_addrs), self.expr(e.index))
        if s.ctype in CONST_TYPE_INFO:
            return ("cr", s.ctype, s.addr, self.expr(e.index))
        return ("cr", "uint8", s.addr, self.expr(e.index))   # byte of a const string/record

    def e_Addr(self, e: A.Addr):
        if hasattr(e, "string"):
            return ("k", self.ck.strings[e.string])
        op = e.operand
        s = op.sym
        return ("tab", list(s.row_addrs), self.expr(op.index)) if s.row_addrs else (
            "bin", "+", ("k", s.addr), ("bin", "*", self.expr(op.index), ("k", s.elem * max(s.cols, 1))))

    def e_Call(self, e: A.Call):
        if e.sym == "builtin":
            args = e.args
            if e.name in COMBO_FUNCS_ALL:
                args = []                        # ignored argument (ZLN6001)
            elif e.name == "sensitivity":
                args = args[:3]                  # extra arguments ignored (GPC9002)
            return ("bi", e.name, [self.bi_arg(e, i, a) for i, a in enumerate(args)])
        f = e.sym
        args = [("k", self.ck.strings[a.value]) if isinstance(a, A.Str) else self.expr(a) for a in e.args]
        return ("call", self.fidx[f.name], args)

    def bi_arg(self, call: A.Call, i: int, a: A.Expr) -> tuple:
        kind = getattr(getattr(a, "sym", None), "kind", "")
        if isinstance(a, A.Name) and kind == "combo":
            return ("combo", self.cidx[a.name])
        if isinstance(a, A.Str):
            return ("k", self.ck.strings[a.value])
        if kind in ("var", "array", "param") and isinstance(a, (A.Name, A.Index)) and _is_ref_param(call.name, i):
            return ("ref", self.lvalue(a))
        return self.expr(a)

    # ------------------------------------------------------------ program
    def program(self) -> Program:
        ck = self.ck
        funcs = [None] * len(ck.functions)
        for name, s in ck.functions.items():
            funcs[s.index] = Function(name, len(s.params), self.stmt(s.decl.body), s.returns_value,
                                      name in ck.live_functions)
        combos = [None] * len(ck.combos)
        for name, s in ck.combos.items():
            combos[s.index] = Combo(name, self.stmt(s.decl.body), name in ck.live_combos)
        init = ("blk", [self.stmt(b) for b in ck.init_blocks])
        main = ("blk", [self.stmt(b) for b in ck.main_blocks])
        remaps = [(src, dst) for src, dst, _ in ck.remaps if src is not None]
        return Program(self.bits, ck.slots, sorted(ck.var_init.items()), bytes(ck.data), funcs, combos, init, main,
                       remaps, [(s.name, s.slot, s.size) for s in ck.variables])


def _is_ref_param(name: str, i: int) -> bool:
    from .builtins import function, is_lvalue_param
    spec = function(name)
    return bool(spec) and i < len(spec["params"]) and is_lvalue_param(spec["params"][i])


# ---------------------------------------------------------------- verification
class VerifyError(ValueError):
    pass


_EXPR_ARITY = {"k": 1, "g": 1, "gx": 2, "p": 1, "set": 2, "cset": 3, "inc": 3, "un": 2, "bin": 3, "and": 2, "or": 2,
               "cond": 3, "call": 2, "bi": 2, "cr": 3, "cr2": 5, "tab": 2, "combo": 1, "ref": 1}
_BINOPS = frozenset("+ - * / % << >> & | ^ == != < <= > >= ^^ && ||".split())


def verify(p: Program) -> None:
    """Structural check of a program (raises VerifyError). Cheap; run before a program is loaded."""
    from .builtins import functions as builtin_functions
    bis = builtin_functions()
    if p.version != IR_VERSION or p.bits not in (16, 32) or not 0 <= p.slots <= 1 << 16:
        raise VerifyError("bad header")
    nf, nc = len(p.functions), len(p.combos)

    def lv(x, nparams):
        if x[0] == "g" and 0 <= x[1] < max(p.slots, 1):
            return
        if x[0] == "gx" and 0 <= x[1] <= p.slots:
            return ex(x[2], nparams)
        if x[0] == "p" and 0 <= x[1] < nparams:
            return
        raise VerifyError(f"bad lvalue {x!r:.60}")

    def ex(x, nparams):
        if not isinstance(x, tuple) or not x or x[0] not in _EXPR_ARITY or len(x) != _EXPR_ARITY[x[0]] + 1:
            raise VerifyError(f"bad expression {x!r:.60}")
        k = x[0]
        if k == "k":
            if not isinstance(x[1], int):
                raise VerifyError("bad constant")
        elif k in ("g", "gx", "p"):
            lv(x, nparams)
        elif k in ("set", "cset", "inc"):
            lv(x[1] if k != "cset" else x[2], nparams)
            if k == "set":
                ex(x[2], nparams)
            elif k == "cset":
                if x[1] not in _BINOPS:
                    raise VerifyError("bad operator")
                ex(x[3], nparams)
        elif k == "un":
            if x[1] not in ("-", "!", "~"):
                raise VerifyError("bad operator")
            ex(x[2], nparams)
        elif k == "bin":
            if x[1] not in _BINOPS:
                raise VerifyError("bad operator")
            ex(x[2], nparams); ex(x[3], nparams)
        elif k in ("and", "or"):
            ex(x[1], nparams); ex(x[2], nparams)
        elif k == "cond":
            for y in x[1:]:
                ex(y, nparams)
        elif k == "call":
            if not 0 <= x[1] < nf or len(x[2]) != p.functions[x[1]].nparams:
                raise VerifyError("bad call")
            for y in x[2]:
                ex(y, nparams)
        elif k == "bi":
            if x[1] not in bis:
                raise VerifyError(f"unknown built-in {x[1]}")
            for y in x[2]:
                if y[0] == "combo":
                    if not 0 <= y[1] < nc:
                        raise VerifyError("bad combo")
                elif y[0] == "ref":
                    lv(y[1], nparams)
                else:
                    ex(y, nparams)
        elif k in ("cr", "cr2"):
            if x[1] not in CONST_TYPE_INFO or not 0 <= x[2] <= len(p.data):
                raise VerifyError("bad const read")
            if k == "cr2" and not (isinstance(x[5], int) and x[5] > 0):
                raise VerifyError("bad const columns")
            for y in x[3:5] if k == "cr2" else x[3:]:
                ex(y, nparams)
        elif k == "tab":
            if not x[1] or not all(isinstance(a, int) and 0 <= a < len(p.data) for a in x[1]):
                raise VerifyError("bad table")
            ex(x[2], nparams)
        else:
            raise VerifyError(f"misplaced {k}")

    def st(x, nparams, combo, loop=0, brk=0, rv=None):
        k = x[0]
        if k == "blk":
            for y in x[1]:
                st(y, nparams, combo, loop, brk, rv)
        elif k == "expr":
            ex(x[1], nparams)
        elif k == "if":
            ex(x[1], nparams); st(x[2], nparams, combo, loop, brk, rv)
            if x[3] is not None:
                st(x[3], nparams, combo, loop, brk, rv)
        elif k == "while":
            ex(x[1], nparams); st(x[2], nparams, combo, loop + 1, brk + 1, rv)
        elif k == "do":
            st(x[1], nparams, combo, loop + 1, brk + 1, rv); ex(x[2], nparams)
        elif k == "for":
            for y in x[1:4]:
                if y is not None:
                    ex(y, nparams)
            st(x[4], nparams, combo, loop + 1, brk + 1, rv)
        elif k == "switch":
            ex(x[1], nparams)
            for v, b in x[2]:
                if v is not None and not isinstance(v, int):
                    raise VerifyError("bad case")
                st(b, nparams, combo, loop, brk + 1, rv)
        elif k == "break" and brk or k == "continue" and loop:
            pass
        elif k == "ret" and rv is not None:
            if (x[1] is not None) != rv:
                raise VerifyError("return value mismatch")
            if x[1] is not None:
                ex(x[1], nparams)
        elif k == "wait" and combo:
            ex(x[1], nparams)
        elif k == "callc" and combo and 0 <= x[1] < nc:
            pass
        else:
            raise VerifyError(f"bad statement {k}")

    if not all(isinstance(sl, int) and 0 <= sl < p.slots and isinstance(v, int) for sl, v in p.var_init):
        raise VerifyError("bad variable initializer")
    if not all(isinstance(a, int) and (b is None or isinstance(b, int)) for a, b in p.remaps):
        raise VerifyError("bad remap")
    for f in p.functions:
        st(f.body, f.nparams, False, rv=f.returns_value)
    for c in p.combos:
        st(c.body, 0, True)
    st(p.init, 0, False)
    st(p.main, 0, False)


def generate(ck: Checked, rep: Reporter) -> Program:
    prog = CodeGen(ck, rep).program()
    verify(prog)
    return prog
