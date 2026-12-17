"""Recursive-descent GPC parser (language.md §2) with error recovery.

`;` is an optional terminator (§2.1, AL-001). A `:` in terminator position is
accepted as `;` with GPC3020 (A-018). Several errors can be reported per file:
after a syntax error the parser skips to the next statement or declaration.
"""
from __future__ import annotations

from . import ast as A
from .diagnostics import Reporter, Span
from .lexer import TYPE_WORDS, Token, tokenize

TOP_KEYWORDS = frozenset("define data const remap unmap int init main combo fcombo function enum".split())
STMT_KEYWORDS = frozenset("if while do for switch break continue return".split())
ASSIGN_OPS = frozenset("= += -= *= /= %= &= |= ^= <<= >>= &&= ||= ^^=".split())
BINARY_LEVELS = [("||",), ("^^",), ("&&",), ("|",), ("^",), ("&",), ("==", "!="),
                 ("<", "<=", ">", ">="), ("<<", ">>"), ("+", "-"), ("*", "/", "%")]
CONST_TYPES = frozenset("int8 uint8 int16 uint16 int32 string image ps5adt int char byte int24 uint24".split())
MAX_DEPTH = 200
PRECEDENCE = {op: i for i, ops in enumerate(BINARY_LEVELS) for op in ops}


class ParseError(Exception):
    pass


def _tok_text(t: Token) -> str:
    return "end of file" if t.kind == "eof" else t.text


class Parser:
    def __init__(self, tokens: list[Token], rep: Reporter):
        self.t = tokens
        self.i = 0
        self.rep = rep
        self.depth = 0
        self.depth_reported = False

    # ------------------------------------------------------------ helpers
    @property
    def tok(self) -> Token:
        return self.t[self.i]

    def peek(self, n: int = 1) -> Token:
        return self.t[min(self.i + n, len(self.t) - 1)]

    def next(self) -> Token:
        t = self.t[self.i]
        if t.kind != "eof":
            self.i += 1
        return t

    def prev_span(self) -> Span:
        return self.t[self.i - 1].span if self.i else self.tok.span

    def at_op(self, *ops: str) -> bool:
        return self.tok.is_op(*ops)

    def at_kw(self, *kws: str) -> bool:
        return self.tok.is_kw(*kws)

    def eat_op(self, op: str) -> bool:
        if self.tok.is_op(op):
            self.next()
            return True
        return False

    def error(self, code: str, message: str, span: Span | None = None, hint: str = "") -> ParseError:
        self.rep.add(code, message, span or self.tok.span, hint=hint)
        return ParseError(message)

    def expect_op(self, op: str, code: str, what: str) -> Token:
        if self.tok.is_op(op):
            return self.next()
        raise self.error(code, f"Expected '{op}' {what} got '{_tok_text(self.tok)}'.")

    def enter(self):
        self.depth += 1
        if self.depth > MAX_DEPTH:
            if not self.depth_reported:
                self.depth_reported = True
                self.error("GPC2255", "Expression or block nesting exceeds the maximum depth of 200.")
            raise ParseError("depth")

    def leave(self):
        self.depth -= 1

    def terminator(self, what: str):
        """Optional statement terminator (§2.1)."""
        if self.eat_op(";"):
            return
        if self.at_op(":"):
            t = self.next()
            self.rep.add("GPC3020", "':' used as a statement terminator; use ';'", t.span, severity="warning")
            return
        if self.at_op("}") or self.tok.kind == "eof":
            return
        self.rep.add("ZLN2001", f"Missing ';' after {what}", self.prev_span(),
                     hint="The official compiler accepts this, but a ';' makes the statement boundary explicit.")

    # ------------------------------------------------------------ program
    def program(self) -> A.Program:
        start = self.tok.span
        decls: list[A.Decl] = []
        while self.tok.kind != "eof":
            before = self.i
            try:
                d = self.top_decl()
                if d is not None:
                    decls.append(d)
            except ParseError:
                if self.depth_reported:
                    break
                self.sync_top(before)
        return A.Program(start.to(self.tok.span), decls)

    def sync_top(self, before: int):
        if self.i == before:
            self.next()
        while self.tok.kind != "eof":
            t = self.tok
            if t.kind == "kw" and t.text in TOP_KEYWORDS and t.nl_before:
                return
            if t.is_op("{"):
                self.skip_braces()
                continue
            if t.is_op("}"):
                self.next()
                continue
            self.next()

    def skip_braces(self):
        depth = 0
        while self.tok.kind != "eof":
            t = self.next()
            if t.is_op("{"):
                depth += 1
            elif t.is_op("}"):
                depth -= 1
                if depth <= 0:
                    return

    def top_decl(self) -> A.Decl | None:
        t = self.tok
        if t.kind == "kw":
            k = t.text
            if k == "define": return self.define_decl()
            if k == "enum": return self.enum_decl()
            if k == "data": return self.data_decl()
            if k == "const": return self.const_decl()
            if k == "remap": return self.remap_decl()
            if k == "unmap": return self.unmap_decl()
            if k == "int": return self.var_decl()
            if k in ("init", "main"):
                self.next()
                if not self.at_op("{"):
                    raise self.error("GPC2113", f"Expected '{{' before {k} statements got '{_tok_text(self.tok)}'.")
                body = self.block()
                return A.Section(t.span.to(body.span), k, body)
            if k in ("combo", "fcombo"): return self.combo_decl()
            if k == "function": return self.function_decl()
        if t.is_op(";"):
            self.next()
            raise self.error("GPC2108", "Unexpected ';' at top level.", t.span)
        raise self.error("GPC2103", f"Expected a top-level declaration. Got '{_tok_text(t)}'.", t.span,
                         hint="Statements must be inside init, main, a combo or a function."
                         if t.kind in ("id", "kw") and t.text not in TOP_KEYWORDS else "")

    def ident(self, code: str, message: str) -> Token:
        t = self.tok
        if t.kind == "id":
            return self.next()
        hint = f"'{t.text}' is a reserved word." if t.kind == "kw" else ""
        raise self.error(code, message.format(token=_tok_text(t)), t.span, hint=hint)

    def define_decl(self) -> A.Define:
        start = self.next().span
        name = self.ident("GPC2115", "Expected definition name.")
        if not self.eat_op("="):
            raise self.error("GPC2114", "Expected '=' after definition name.")
        value = self.expr()
        self.terminator("define")
        return A.Define(start.to(value.span), name.text, name.span, value)

    def enum_decl(self) -> A.Enum:
        start = self.next().span
        self.expect_op("{", "GPC2113", "after 'enum'")
        members = []
        while True:
            if self.at_op("}") and members:
                raise self.error("GPC2101", "Trailing comma in enum.", self.prev_span())
            n = self.ident("GPC2150", "Expected enum member name got '{token}'.")
            val = self.expr() if self.eat_op("=") else None
            members.append(A.EnumMember(n.span if val is None else n.span.to(val.span), n.text, val))
            if not self.eat_op(","):
                break
        end = self.expect_op("}", "GPC2106", "after enum members")
        self.terminator("enum")
        return A.Enum(start.to(end.span), members)

    def data_decl(self) -> A.Data:
        start = self.next().span
        if self.at_op("{"):
            raise self.error("GPC2140", "Invalid data syntax. Use 'data(value1, value2, ...);' instead of braces.")
        self.expect_op("(", "GPC2111", "after 'data'")
        values = []
        if self.at_op(")"):
            raise self.error("GPC2141", "data() must contain at least one value.", start.to(self.tok.span))
        while True:
            if self.at_op(")") and values:
                raise self.error("GPC2101", "Trailing comma in data section.", self.prev_span())
            values.append(self.expr())
            if not self.eat_op(","):
                break
        end = self.expect_op(")", "GPC2104", "after data values")
        self.terminator("data")
        return A.Data(start.to(end.span), values)

    def const_decl(self) -> A.ConstDecl:
        start = self.next().span
        tt = self.tok
        if tt.text not in CONST_TYPES or tt.kind not in ("kw",):
            raise self.error("GPC2131", f"Expected const array data type got '{_tok_text(tt)}'.",
                             hint="Use int8, uint8, int16, uint16, int32, string, image or ps5adt.")
        self.next()
        name = self.ident("GPC2150", f"Expected variable name after '{tt.text}' got '{{token}}'.")
        dims = 0
        while self.at_op("["):
            lb = self.next()
            if not self.at_op("]"):
                e = self.expr()
                self.rep.add("GPC2130", "Const arrays cannot have a size specified in brackets. "
                             "Use empty brackets [] instead.", lb.span.to(e.span))
            self.expect_op("]", "GPC2105", "in const array declaration")
            dims += 1
            if dims > 2:
                raise self.error("GPC2130", "Const arrays have at most two dimensions.", lb.span)
        if not self.eat_op("="):
            raise self.error("GPC2114", "Expected '=' before const array body.")
        if self.tok.kind == "str":
            s = self.next()
            init = A.ConstInit(s.span, A.Str(s.span, s.value))
        else:
            init = self.const_list()
        self.terminator("const declaration")
        return A.ConstDecl(start.to(init.span), tt.text, tt.span, name.text, name.span, dims, init)

    def const_list(self) -> A.ConstInit:
        self.enter()
        try:
            return self._const_list()
        finally:
            self.leave()

    def _const_list(self) -> A.ConstInit:
        lb = self.tok
        if not self.at_op("{"):
            raise self.error("GPC2113", f"Expected '{{' before const array values got '{_tok_text(lb)}'.")
        self.next()
        items: list[A.ConstInit] = []
        if not self.at_op("}"):
            while True:
                if self.at_op("}"):
                    raise self.error("GPC2101", "Trailing comma in array initializer.", self.prev_span())
                if self.at_op("{"):
                    items.append(self.const_list())
                elif self.tok.kind == "str":
                    s = self.next()
                    items.append(A.ConstInit(s.span, A.Str(s.span, s.value)))
                else:
                    e = self.expr()
                    items.append(A.ConstInit(e.span, e))
                if self.eat_op(","):
                    continue
                if self.at_op("}"):
                    break
                if self.tok.kind in ("num", "id", "str") or self.at_op("{"):
                    raise self.error("GPC2116", f"Expected ',' between values got '{_tok_text(self.tok)}'.")
                raise self.error("GPC2106", "Expected '}' after const array values.")
        rb = self.next()
        return A.ConstInit(lb.span.to(rb.span), None, items)

    def remap_decl(self) -> A.Remap:
        start = self.next().span
        src = self.expr()
        self.expect_op("->", "GPC2102", "in remap")
        dst = self.expr()
        self.terminator("remap")
        return A.Remap(start.to(dst.span), src, dst)

    def unmap_decl(self) -> A.Unmap:
        start = self.next().span
        target = self.expr()
        self.terminator("unmap")
        return A.Unmap(start.to(target.span), target)

    def var_decl(self) -> A.VarDecl:
        start = self.next().span
        items = [self.var_item()]
        while self.eat_op(","):
            items.append(self.var_item())
        self.terminator("variable declaration")
        return A.VarDecl(start.to(items[-1].span), items)

    def var_item(self) -> A.VarItem:
        n = self.ident("GPC2150", "Expected variable name after 'int' got '{token}'.")
        size = init = None
        end = n.span
        if self.eat_op("["):
            size = self.expr()
            end = self.expect_op("]", "GPC2105", "after array size").span
        elif self.eat_op("="):
            init = self.expr()
            end = init.span
        return A.VarItem(n.span.to(end), n.text, size, init)

    def combo_decl(self) -> A.Combo:
        kw = self.next()
        name = self.ident("GPC2100", "Expected combo name got '{token}'.")
        if not self.at_op("{"):
            raise self.error("GPC2113", f"Expected '{{' before combo statements got '{_tok_text(self.tok)}'.")
        body = self.block()
        return A.Combo(kw.span.to(body.span), name.text, name.span, body, kw.text == "fcombo")

    def function_decl(self) -> A.Function:
        kw = self.next()
        name = self.ident("GPC2100", "Expected function name")
        self.expect_op("(", "GPC2102", "after function name")
        params: list[A.Param] = []
        if not self.at_op(")"):
            while True:
                if self.at_kw("int"):
                    self.next()
                p = self.ident("GPC2181", "Expected parameter name got '{token}'.")
                params.append(A.Param(p.span, p.text))
                if not self.eat_op(","):
                    break
        if not self.at_op(")"):
            raise self.error("GPC2180", f"Expected ')' after function parameters got '{_tok_text(self.tok)}'.")
        self.next()
        if not self.at_op("{"):
            raise self.error("GPC2113", f"Expected '{{' before function statements got '{_tok_text(self.tok)}'.")
        body = self.block()
        return A.Function(kw.span.to(body.span), name.text, name.span, params, body)

    # ------------------------------------------------------------ statements
    def block(self) -> A.Block:
        lb = self.next()
        self.enter()
        body: list[A.Stmt] = []
        try:
            while not self.at_op("}"):
                if self.tok.kind == "eof":
                    raise self.error("GPC2120", "Expected '}' after block.", self.tok.span)
                before = self.i
                try:
                    s = self.statement()
                    if s is not None:
                        body.append(s)
                except ParseError:
                    if self.depth_reported or self.tok.kind == "eof":
                        raise
                    self.sync_stmt(before)
                    if self.at_kw(*TOP_KEYWORDS - {"int"}) and self.tok.nl_before:
                        # a top-level declaration after an unclosed block
                        raise self.error("GPC2120", "Expected '}' after block.", lb.span)
            rb = self.next()
        finally:
            self.leave()
        return A.Block(lb.span.to(rb.span), body)

    def sync_stmt(self, before: int):
        if self.i == before:
            self.next()
        while self.tok.kind != "eof":
            t = self.tok
            if t.is_op(";"):
                self.next()
                return
            if t.is_op("}"):
                return
            if t.is_op("{"):
                self.skip_braces()
                return
            if t.nl_before and (t.kind == "kw" and (t.text in STMT_KEYWORDS or t.text in TOP_KEYWORDS)):
                return
            self.next()

    def statement(self) -> A.Stmt | None:
        t = self.tok
        if t.is_op("{"):
            return self.block()
        if t.kind == "kw":
            k = t.text
            if k == "if": return self.if_stmt()
            if k == "while": return self.while_stmt()
            if k == "do": return self.do_stmt()
            if k == "for": return self.for_stmt()
            if k == "switch": return self.switch_stmt()
            if k in ("break", "continue"):
                self.next()
                self.terminator(k)
                return A.Break(t.span) if k == "break" else A.Continue(t.span)
            if k == "return":
                self.next()
                val = None
                if not (self.at_op(";", "}") or self.tok.kind == "eof"):
                    val = self.expr()
                self.terminator("return")
                return A.Return(t.span if val is None else t.span.to(val.span), val)
            if k == "int":
                # no declaration statement (§2.3)
                self.next()
                self.var_item()
                while self.eat_op(","):
                    self.var_item()
                self.rep.add("GPC4003", "Variables should be declared at top level", t.span.to(self.prev_span()),
                             hint="Move the declaration above init/main.")
                self.terminator("variable declaration")
                return None
            if k in TOP_KEYWORDS - {"int"}:
                raise self.error("GPC2102", f"Expected expression got '{k}'.", t.span,
                                 hint=f"'{k}' declarations are only allowed at the top level.")
            if k == "else":
                raise self.error("GPC2102", "Expected expression got 'else'.", t.span, hint="'else' without 'if'.")
        if t.is_op(";"):
            self.next()
            raise self.error("GPC2108", "Expected statement after ';' got ';'.", t.span, hint="Remove the extra ';'.")
        e = self.expr()
        self.terminator("expression")
        return A.ExprStmt(e.span, e)

    def paren_cond(self, kw: str, open_code: str, close_code: str) -> A.Expr:
        if not self.at_op("("):
            raise self.error(open_code, f"Expected '(' after '{kw}' got '{_tok_text(self.tok)}'.")
        self.next()
        c = self.expr()
        if not self.at_op(")"):
            raise self.error(close_code, f"Expected ')' after {kw} condition got '{_tok_text(self.tok)}'.")
        self.next()
        return c

    def body(self, extra_paren: tuple[str, str] | None = None) -> A.Stmt:
        if extra_paren and self.at_op(")"):
            raise self.error(extra_paren[0], f"Expected '{{' after {extra_paren[1]} got ')'.",
                             hint="Remove the extra ')'.")
        if self.at_op("}") or self.tok.kind == "eof":
            raise self.error("GPC2102", f"Expected statement got '{_tok_text(self.tok)}'.")
        self.enter()
        try:
            s = self.statement()
        finally:
            self.leave()
        return s if s is not None else A.Block(self.prev_span(), [])

    def if_stmt(self, else_if: bool = False) -> A.If:
        kw = self.next()
        c = self.paren_cond("if", "GPC2200", "GPC2201")
        then = self.body(("GPC2212", "else if condition") if else_if else ("GPC2202", "if condition"))
        other = None
        if self.at_kw("else"):
            self.next()
            # a flat `else if` chain is not nesting (GPCWindows choice, D-036)
            other = self.if_stmt(True) if self.at_kw("if") else self.body()
        return A.If(kw.span.to((other or then).span), c, then, other)

    def while_stmt(self) -> A.While:
        kw = self.next()
        c = self.paren_cond("while", "GPC2102", "GPC2104")
        b = self.body(("GPC2232", "while condition"))
        return A.While(kw.span.to(b.span), c, b)

    def do_stmt(self) -> A.DoWhile:
        kw = self.next()
        b = self.body()
        if not self.at_kw("while"):
            raise self.error("GPC2240", "Expected 'while' after do block.")
        self.next()
        c = self.paren_cond("while", "GPC2102", "GPC2104")
        self.terminator("do-while")
        return A.DoWhile(kw.span.to(self.prev_span()), b, c)

    def for_stmt(self) -> A.For:
        kw = self.next()
        if not self.at_op("("):
            raise self.error("GPC2250", f"Expected '(' after 'for' got '{_tok_text(self.tok)}'.")
        self.next()
        init = cond = step = None
        if self.at_kw("int"):
            it = self.next()
            item = self.var_item()
            self.rep.add("GPC4013", "Variables should be declared at top level", it.span.to(item.span),
                         hint=f"Declare 'int {item.name};' at the top level and write 'for({item.name} = ...'.")
            if item.init is not None:
                init = A.Assign(item.span, "=", A.Name(item.span, item.name), item.init)
        elif not self.at_op(";"):
            init = self.expr()
        if not self.eat_op(";"):
            raise self.error("GPC2251", "Expected ';' after for loop initializer.")
        if not self.at_op(";"):
            cond = self.expr()
        if not self.eat_op(";"):
            raise self.error("GPC2252", "Expected ';' after for loop condition.")
        if not self.at_op(")"):
            step = self.expr()
        if not self.eat_op(")"):
            raise self.error("GPC2104", f"Expected ')' after expression got '{_tok_text(self.tok)}'.")
        b = self.body(("GPC2254", "for loop header"))
        return A.For(kw.span.to(b.span), init, cond, step, b)

    def switch_stmt(self) -> A.Switch:
        kw = self.next()
        e = self.paren_cond("switch", "GPC2102", "GPC2104")
        self.expect_op("{", "GPC2113", "before switch cases")
        cases: list[A.Case] = []
        while not self.at_op("}"):
            ct = self.tok
            if ct.is_kw("case"):
                self.next()
                val = self.expr()
            elif ct.is_kw("default"):
                self.next()
                val = None
            else:
                raise self.error("GPC2102", f"Expected 'case' or 'default' got '{_tok_text(ct)}'.")
            if not self.eat_op(":"):
                self.rep.add("ZLN2002", f"Missing ':' after {'case label' if val else 'default'}",
                             self.prev_span(), hint="The official compiler accepts 'case X {' but 'case X: {' is the usual form.")
            if not self.at_op("{"):
                raise self.error("GPC2113", f"Expected '{{' before case statements got '{_tok_text(self.tok)}'.",
                                 hint="GPC case bodies must be wrapped in braces: case 1: { ... }")
            b = self.block()
            cases.append(A.Case(ct.span.to(b.span), val, b))
        rb = self.next()
        return A.Switch(kw.span.to(rb.span), e, cases)

    # ------------------------------------------------------------ expressions
    def expr(self) -> A.Expr:
        self.enter()
        try:
            return self.assign()
        finally:
            self.leave()

    def assign(self) -> A.Expr:
        lhs = self.cond()
        if self.tok.kind == "op" and self.tok.text in ASSIGN_OPS:
            op = self.next().text
            rhs = self.expr()
            return A.Assign(lhs.span.to(rhs.span), op, lhs, rhs)
        return lhs

    def cond(self) -> A.Expr:
        c = self.binary(0)
        if self.at_op("?"):
            self.next()
            a = self.expr()
            if not self.at_op(":"):
                raise self.error("GPC2117", f"Expected ':' after conditional expression got '{_tok_text(self.tok)}'.")
            self.next()
            self.enter()
            try:
                b = self.cond()
            finally:
                self.leave()
            return A.Cond(c.span.to(b.span), c, a, b)
        return c

    def binary(self, min_level: int = 0) -> A.Expr:
        """Precedence climbing. A flat chain counts one nesting level per operator (CL:26:173)."""
        left = self.unary()
        chain = 0
        while self.tok.kind == "op" and self.tok.text in PRECEDENCE and PRECEDENCE[self.tok.text] >= min_level:
            opt = self.next()
            level = PRECEDENCE[opt.text]
            nxt = self.tok
            if opt.text == "-" and opt.space_before and not nxt.space_before and nxt.kind == "num":
                self.rep.add("GPC3019", f"You should put spaces between - and the number in '-{nxt.text}'.",
                             opt.span.to(nxt.span), severity="warning",
                             hint=f"This is a subtraction; write '- {nxt.text}'.")
            chain += 1
            if self.depth + chain > MAX_DEPTH:
                self.depth_reported = True
                raise self.error("GPC2255", "Expression or block nesting exceeds the maximum depth of 200.",
                                 opt.span)
            right = self.binary(level + 1)
            left = A.Binary(left.span.to(right.span), opt.text, left, right, opt.span)
        return left

    def unary(self) -> A.Expr:
        t = self.tok
        if t.kind == "op" and t.text in ("!", "-", "~", "++", "--"):
            self.next()
            self.enter()
            try:
                operand = self.unary()
            finally:
                self.leave()
            return A.Unary(t.span.to(operand.span), t.text, operand)
        if t.is_op("+"):
            raise self.error("GPC2102", "Expected expression got '+'.", t.span, hint="GPC has no unary '+'.")
        return self.postfix()

    def postfix(self) -> A.Expr:
        e = self.primary()
        while True:
            t = self.tok
            if t.is_op("["):
                self.next()
                idx = self.expr()
                rb = self.tok
                if not rb.is_op("]"):
                    raise self.error("GPC2105", f"Expected ']' after expression got '{_tok_text(rb)}'.")
                self.next()
                e = A.Index(e.span.to(rb.span), e, idx)
            elif t.is_op("(") and isinstance(e, A.Name):
                self.next()
                args = self.call_args()
                e = A.Call(e.span.to(self.prev_span()), e.name, args, e.span)
            elif t.is_op("++", "--"):
                self.next()
                e = A.Postfix(e.span.to(t.span), t.text, e)
            else:
                return e

    def call_args(self) -> list[A.Expr]:
        args: list[A.Expr] = []
        if self.eat_op(")"):
            return args
        while True:
            if self.tok.kind == "str" and self.peek().is_op(",", ")"):
                s = self.next()
                args.append(A.Str(s.span, s.value))
            else:
                args.append(self.expr())
            if self.eat_op(","):
                continue
            if self.eat_op(")"):
                return args
            raise self.error("GPC2104", f"Expected ')' after expression got '{_tok_text(self.tok)}'.")

    def primary(self) -> A.Expr:
        t = self.tok
        if t.kind == "num":
            self.next()
            return A.Num(t.span, t.value, t.text)
        if t.kind == "str":
            self.next()
            return A.Str(t.span, t.value)
        if t.kind == "id":
            self.next()
            return A.Name(t.span, t.text)
        if t.is_op("("):
            self.next()
            e = self.expr()
            if not self.at_op(")"):
                raise self.error("GPC2104", f"Expected ')' after expression got '{_tok_text(self.tok)}'.")
            self.next()
            return e
        if t.is_kw("wait", "call"):
            self.next()
            if not self.at_op("("):
                raise self.error("GPC2102", f"Expected '(' after '{t.text}' got '{_tok_text(self.tok)}'.")
            self.next()
            args = self.call_args()
            return A.Call(t.span.to(self.prev_span()), t.text, args, t.span)
        if t.is_kw("sizeof"):
            self.next()
            self.expect_op("(", "GPC2102", "after 'sizeof'")
            if self.tok.kind == "kw" and (self.tok.text in TYPE_WORDS or self.tok.text == "int"):
                tn = self.next().text
                operand = None
            else:
                tn, operand = None, self.expr()
            if not self.at_op(")"):
                raise self.error("GPC2104", f"Expected ')' after expression got '{_tok_text(self.tok)}'.")
            rp = self.next()
            return A.Sizeof(t.span.to(rp.span), tn, operand)
        if t.is_kw("addr"):
            self.next()
            self.expect_op("(", "GPC2102", "after 'addr'")
            if self.tok.kind == "str":
                s = self.next()
                operand = A.Str(s.span, s.value)
            else:
                operand = self.expr()
            if not self.at_op(")"):
                raise self.error("GPC2104", f"Expected ')' after expression got '{_tok_text(self.tok)}'.")
            rp = self.next()
            return A.Addr(t.span.to(rp.span), operand)
        hint = ""
        if t.kind == "kw" and t.text in TYPE_WORDS | {"int"}:
            hint = f"'{t.text}' is a reserved word."
        raise self.error("GPC2102", f"Expected expression got '{_tok_text(t)}'.", t.span, hint=hint)


def parse(src: str, rep: Reporter | None = None, bits: int = 32) -> A.Program:
    rep = rep or Reporter()
    return Parser(tokenize(src, rep, bits), rep).program()
