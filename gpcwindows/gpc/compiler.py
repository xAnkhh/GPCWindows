"""Compiler entry point: source text → diagnostics + runtime program (directions.md Phase 5)."""
from __future__ import annotations

from dataclasses import dataclass

import sys
import threading

from .diagnostics import NO_SPAN, Diagnostic, Reporter
from .parser import parse
from .sema import Checked, analyze


# Depth 200 (GPC2255) costs about 8 Python frames per level in the parser, and flat
# else-if chains recurse per branch; pure-Python recursion doesn't use the C stack on 3.12+.
RECURSION_LIMIT = 20000
_COMPILER_LOCK = threading.RLock()


@dataclass
class CompileResult:
    diagnostics: list[Diagnostic]
    program: object = None        # codegen.Program when there are no errors
    checked: Checked | None = None

    @property
    def ok(self) -> bool:
        return self.program is not None

    @property
    def errors(self) -> list[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == "error"]

    @property
    def warnings(self) -> list[Diagnostic]:
        return [d for d in self.diagnostics if d.severity == "warning"]


def compile_source(src: str, file: str = "<input>", bits: int = 32, extended: bool = True) -> CompileResult:
    """Compile GPC source. `bits` is the project mode: 32 (default) or 16 (legacy, AL-008)."""
    if bits not in (16, 32):
        raise ValueError("bits must be 16 or 32")
    # Both the editor analysis pool and explicit Compile adjust the interpreter-wide limit.
    with _COMPILER_LOCK:
        return _compile_guarded(src, file, bits, extended)


def _compile_guarded(src, file, bits, extended):
    rep = Reporter(file)
    old_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old_limit, RECURSION_LIMIT))
    try:
        return _compile(src, rep, bits, extended)
    except RecursionError:
        rep.add("GPC2255", "Expression or block nesting exceeds the maximum depth of 200.", NO_SPAN)
    except Exception as e:  # never raise on user input: report an internal error instead
        rep.add("GPC5142", f"Internal error: {type(e).__name__}: {e}", NO_SPAN,
                hint="This is a GPCWindows compiler bug; please report it with the script.")
    finally:
        sys.setrecursionlimit(old_limit)
    return CompileResult(rep.sorted())


def _compile(src: str, rep: Reporter, bits: int, extended: bool) -> CompileResult:
    prog = parse(src, rep, bits)
    if rep.has_errors():
        return CompileResult(rep.sorted())
    checked = analyze(prog, rep, bits, extended)
    if rep.has_errors():
        return CompileResult(rep.sorted(), None, checked)
    from .codegen import generate
    program = generate(checked, rep)
    return CompileResult(rep.sorted(), program if not rep.has_errors() else None, checked)
