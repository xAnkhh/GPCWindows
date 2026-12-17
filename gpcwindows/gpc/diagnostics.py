"""Message formatting and severity lookup by compatibility code."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

ERROR, WARNING, INFO = "error", "warning", "info"


@lru_cache(maxsize=None)
def catalog() -> dict:
    return json.loads((Path(__file__).parent / "data" / "diagnostics.json").read_text(encoding="utf-8"))


def severity_of(code: str) -> str:
    sev = catalog().get(code, {}).get("severity", "Error").lower()
    return {"error": ERROR, "warning": WARNING, "info": INFO}.get(sev, ERROR)


@dataclass(frozen=True)
class Span:
    """Half-open source range. Lines and columns are 1-based; offsets are 0-based."""
    start: int
    end: int
    line: int
    col: int
    end_line: int
    end_col: int

    def to(self, other: "Span") -> "Span":
        return Span(self.start, other.end, self.line, self.col, other.end_line, other.end_col)


NO_SPAN = Span(0, 0, 1, 1, 1, 1)


@dataclass
class Diagnostic:
    code: str
    message: str
    span: Span
    severity: str = ""
    hint: str = ""
    file: str = "<input>"
    related: list = field(default_factory=list)

    def __post_init__(self):
        if not self.severity:
            self.severity = severity_of(self.code)

    def format(self) -> str:
        s = f"{self.file}:{self.span.line}:{self.span.col}: {self.severity} {self.code}: {self.message}"
        if self.hint:
            s += f"\n    hint: {self.hint}"
        return s

    def to_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity, "message": self.message, "hint": self.hint,
                "file": self.file, "line": self.span.line, "col": self.span.col,
                "end_line": self.span.end_line, "end_col": self.span.end_col}


class Reporter:
    """Collects diagnostics for one compilation."""

    def __init__(self, file: str = "<input>"):
        self.file = file
        self.items: list[Diagnostic] = []

    def add(self, code: str, message: str, span: Span, hint: str = "", severity: str = "") -> Diagnostic:
        d = Diagnostic(code, message, span, severity, hint, self.file)
        self.items.append(d)
        return d

    @property
    def errors(self) -> list[Diagnostic]:
        return [d for d in self.items if d.severity == ERROR]

    def has_errors(self) -> bool:
        return any(d.severity == ERROR for d in self.items)

    def sorted(self) -> list[Diagnostic]:
        return sorted(self.items, key=lambda d: (d.span.start, d.code))
