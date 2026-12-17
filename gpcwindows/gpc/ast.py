"""AST for GPC programs (language.md §2). Every node has a source span.

Semantic analysis annotates nodes in place (`sym` on names/calls, `const` on
constant-folded expressions); codegen lowers the annotated tree to program IR.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .diagnostics import Span


@dataclass(eq=False)
class Node:
    span: Span


# ---------------------------------------------------------------- expressions
@dataclass(eq=False)
class Expr(Node):
    pass


@dataclass(eq=False)
class Num(Expr):
    value: int
    text: str = ""


@dataclass(eq=False)
class Str(Expr):
    value: bytes


@dataclass(eq=False)
class Name(Expr):
    name: str
    sym: object = None


@dataclass(eq=False)
class Unary(Expr):
    op: str            # '-', '!', '~', '++', '--' (prefix)
    operand: Expr


@dataclass(eq=False)
class Postfix(Expr):
    op: str            # '++', '--'
    operand: Expr


@dataclass(eq=False)
class Binary(Expr):
    op: str
    left: Expr
    right: Expr
    op_span: Span | None = None


@dataclass(eq=False)
class Assign(Expr):
    op: str            # '=', '+=', ...
    target: Expr
    value: Expr


@dataclass(eq=False)
class Cond(Expr):
    cond: Expr
    then: Expr
    other: Expr


@dataclass(eq=False)
class Index(Expr):
    base: Expr
    index: Expr


@dataclass(eq=False)
class Call(Expr):
    name: str
    args: list[Expr]
    name_span: Span
    sym: object = None


@dataclass(eq=False)
class Sizeof(Expr):
    type_name: str | None     # element type keyword, or None when `operand` is used
    operand: Expr | None


@dataclass(eq=False)
class Addr(Expr):
    operand: Expr


# ---------------------------------------------------------------- statements
@dataclass(eq=False)
class Stmt(Node):
    pass


@dataclass(eq=False)
class Block(Stmt):
    body: list[Stmt]


@dataclass(eq=False)
class If(Stmt):
    cond: Expr
    then: Stmt
    other: Stmt | None


@dataclass(eq=False)
class While(Stmt):
    cond: Expr
    body: Stmt


@dataclass(eq=False)
class DoWhile(Stmt):
    body: Stmt
    cond: Expr


@dataclass(eq=False)
class For(Stmt):
    init: Expr | None
    cond: Expr | None
    step: Expr | None
    body: Stmt


@dataclass(eq=False)
class Case(Node):
    value: Expr | None        # None for default
    body: Block


@dataclass(eq=False)
class Switch(Stmt):
    expr: Expr
    cases: list[Case]


@dataclass(eq=False)
class Break(Stmt):
    pass


@dataclass(eq=False)
class Continue(Stmt):
    pass


@dataclass(eq=False)
class Return(Stmt):
    value: Expr | None


@dataclass(eq=False)
class ExprStmt(Stmt):
    expr: Expr


# ---------------------------------------------------------------- top level
@dataclass(eq=False)
class Decl(Node):
    pass


@dataclass(eq=False)
class Define(Decl):
    name: str
    name_span: Span
    value: Expr


@dataclass(eq=False)
class EnumMember(Node):
    name: str
    value: Expr | None


@dataclass(eq=False)
class Enum(Decl):
    members: list[EnumMember]


@dataclass(eq=False)
class Data(Decl):
    values: list[Expr]


@dataclass(eq=False)
class ConstInit(Node):
    """A const initializer item: an expression, a string, or a nested { } list."""
    expr: Expr | None = None
    items: list["ConstInit"] | None = None


@dataclass(eq=False)
class ConstDecl(Decl):
    type_name: str
    type_span: Span
    name: str
    name_span: Span
    dims: int                  # 0 (scalar string/image), 1 or 2
    init: ConstInit


@dataclass(eq=False)
class Remap(Decl):
    src: Expr
    dst: Expr


@dataclass(eq=False)
class Unmap(Decl):
    target: Expr


@dataclass(eq=False)
class VarItem(Node):
    name: str
    size: Expr | None          # runtime array `int a[N]`
    init: Expr | None


@dataclass(eq=False)
class VarDecl(Decl):
    items: list[VarItem]


@dataclass(eq=False)
class Section(Decl):
    kind: str                  # 'init' or 'main'
    body: Block


@dataclass(eq=False)
class Combo(Decl):
    name: str
    name_span: Span
    body: Block
    fcombo: bool = False


@dataclass(eq=False)
class Param(Node):
    name: str


@dataclass(eq=False)
class Function(Decl):
    name: str
    name_span: Span
    params: list[Param]
    body: Block


@dataclass(eq=False)
class Program(Node):
    decls: list[Decl] = field(default_factory=list)
