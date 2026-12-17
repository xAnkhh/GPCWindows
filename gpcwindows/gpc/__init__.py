"""GPC compiler: lexer, parser, semantic analysis and codegen (docs/ARCHITECTURE.md §3)."""
from .compiler import CompileResult, compile_source

__all__ = ["CompileResult", "compile_source"]
