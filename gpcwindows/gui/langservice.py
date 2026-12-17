"""Editor language service (directions 8.1.2-8.1.5). Pure Python, no Qt.

Everything here is computed from the compiler's own lexer and compiler
(gpcwindows.gpc) and from data/reference.json (tools/build_gui_reference.py),
so what the editor shows matches what compiles. The Monaco side
(web/gpc.js) only draws the results.

Positions are 1-based line/column like the compiler's Span; Monaco uses the
same convention (columns in UTF-16 units, which match for the ASCII that GPC
scripts are written in).
"""
from __future__ import annotations

import bisect
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ..gpc import compile_source
from ..gpc.diagnostics import Reporter
from ..gpc.lexer import KEYWORDS, TYPE_WORDS, Token, tokenize

DATA = Path(__file__).with_name("data")

# Semantic token legend, shared with web/gpc.js (order matters).
TOKEN_TYPES = ["keyword", "number", "string", "function", "variable", "enumMember", "macro", "type",
               "operator", "parameter"]
TOKEN_MODS = ["defaultLibrary", "declaration", "readonly"]
_T = {n: i for i, n in enumerate(TOKEN_TYPES)}
LIB, DECL, RO = 1, 2, 4


@dataclass
class Symbol:
    name: str
    kind: str                 # 'variable' 'array' 'define' 'enum' 'const' 'function' 'combo' 'param'
    line: int
    col: int
    detail: str = ""


@dataclass
class Analysis:
    diagnostics: list = field(default_factory=list)   # Diagnostic.to_dict() list
    symbols: dict = field(default_factory=dict)       # name -> Symbol
    ok: bool = False
    semantic: list | None = None                      # giant scripts only: tokens lexed on the worker


class Reference:
    """reference.json with lookups by name."""

    def __init__(self, data: dict):
        self.data = data
        self.functions = {f["name"]: f for f in data["functions"]}
        self.families = {f["id"]: f for f in data["families"]}
        self.pad_families = data["pad_families"]
        self.equivalence = {int(k): v for k, v in data["equivalence"].items()}
        self.constants = data["constants"]
        self.traces = data["traces"]
        self.identifiers = {}                       # name -> (family, entry)
        for fam in data["families"]:
            for ent in fam["identifiers"]:
                self.identifiers.setdefault(ent["name"], (fam, ent))

    def is_pad_identifier(self, name: str) -> bool:
        hit = self.identifiers.get(name)
        return bool(hit and hit[0]["kind"] == "controller")

    def name_for(self, index: int, family: str) -> str | None:
        names = self.equivalence.get(index, {}).get(family) or []
        return names[0] if names else None

    def value_of(self, name: str):
        if name in self.identifiers:
            return self.identifiers[name][1]["index"]
        if name in self.constants:
            return self.constants[name]["value"]
        if name in self.traces:
            return self.traces[name]["value"]
        return None


@lru_cache(maxsize=1)
def reference() -> Reference:
    return Reference(json.loads((DATA / "reference.json").read_text(encoding="utf-8")))


def _lex(src: str, bits: int = 32) -> list[Token]:
    return tokenize(src, Reporter(), bits)


# --- user symbols -----------------------------------------------------------

def user_symbols(tokens: list[Token]) -> dict:
    """Declarations found by a token scan. Works on scripts that don't parse yet."""
    out: dict = {}
    n = len(tokens)

    def add(tok, kind, detail=""):
        if tok.kind == "id" and tok.text not in out:
            out[tok.text] = Symbol(tok.text, kind, tok.span.line, tok.span.col, detail)

    i = 0
    while i < n:
        t = tokens[i]
        nxt = tokens[i + 1] if i + 1 < n else None
        if t.kind == "kw" and nxt is not None:
            if t.text == "define" and nxt.kind == "id":
                add(nxt, "define")
            elif t.text in ("combo", "fcombo") and nxt.kind == "id":
                add(nxt, "combo")
            elif t.text == "function" and nxt.kind == "id":
                params = []
                j = i + 2
                if j < n and tokens[j].is_op("("):
                    j += 1
                    while j < n and not tokens[j].is_op(")", "{"):
                        if tokens[j].kind == "id":
                            params.append(tokens[j].text)
                            add(tokens[j], "param", f"parameter of {nxt.text}")
                        j += 1
                add(nxt, "function", f"{nxt.text}({', '.join(params)})")
            elif t.text == "enum" and nxt.is_op("{"):
                j = i + 2
                expect_name = True
                depth = 0
                while j < n and not (depth == 0 and tokens[j].is_op("}")):
                    tj = tokens[j]
                    if tj.is_op("(", "["):
                        depth += 1
                    elif tj.is_op(")", "]"):
                        depth -= 1
                    elif depth == 0 and tj.is_op(","):
                        expect_name = True
                    elif expect_name and tj.kind == "id":
                        add(tj, "enum")
                        expect_name = False
                    j += 1
            elif t.text == "const":
                j = i + 1
                while j < n and (tokens[j].kind == "kw" and tokens[j].text in TYPE_WORDS | {"int"}):
                    j += 1
                if j < n:
                    add(tokens[j], "const")
            elif t.text == "int" and not (i > 0 and tokens[i - 1].is_kw("const")):
                _declarators(tokens, i + 1, add)
        i += 1
    return out


def _declarators(tokens, j, add):
    """`int a, b[3], c = expr;` from index j (just after the type)."""
    n = len(tokens)
    depth = 0
    expect = True
    while j < n:
        t = tokens[j]
        if t.kind == "eof" or (depth == 0 and t.is_op(";", "{", "}")):
            return
        if t.is_op("(", "[", "{"):
            depth += 1
        elif t.is_op(")", "]"):
            depth -= 1
            if depth < 0:
                return
        elif depth == 0 and t.is_op(","):
            expect = True
        elif depth == 0 and t.is_op("="):
            expect = False
        elif expect and depth == 0 and t.kind == "id":
            is_array = j + 1 < n and tokens[j + 1].is_op("[")
            add(t, "array" if is_array else "variable")
            expect = False
        elif t.kind == "kw" and t.text in KEYWORDS - {"sizeof", "addr"}:
            return
        j += 1


# --- analysis ---------------------------------------------------------------

def analyze(src: str, bits: int = 32, name: str = "<input>") -> Analysis:
    res = compile_source(src, file=name, bits=bits)
    syms = user_symbols(_lex(src, bits))
    return Analysis([d.to_dict() for d in res.diagnostics], syms, res.ok)


def markers(diags: list) -> list:
    """Monaco IMarkerData-like dicts. Zero-width spans get one character."""
    sev = {"error": 8, "warning": 4, "info": 2, "hint": 1}
    out = []
    for d in diags:
        line, col = d["line"], d["col"]
        eline, ecol = d.get("end_line") or line, d.get("end_col") or col
        if (eline, ecol) <= (line, col):
            eline, ecol = line, col + 1
        msg = d["message"] + (f"\nhint: {d['hint']}" if d.get("hint") else "")
        out.append({"severity": sev.get(d["severity"], 2), "message": msg, "code": d["code"],
                    "startLineNumber": line, "startColumn": col, "endLineNumber": eline, "endColumn": ecol})
    return out


# --- semantic tokens (highlighting from the compiler's lexer, 8.1.2) ----------

def classify(tok: Token, syms: dict, ref: Reference | None = None) -> tuple[int, int] | None:
    ref = ref or reference()
    if tok.kind == "kw":
        return _T["type"] if tok.text in TYPE_WORDS or tok.text == "int" else _T["keyword"], 0
    if tok.kind == "num":
        return _T["number"], 0
    if tok.kind == "str":
        return _T["string"], 0
    if tok.kind != "id":
        return None
    name = tok.text
    s = syms.get(name)
    if s is not None:
        mod = DECL if (s.line, s.col) == (tok.span.line, tok.span.col) else 0
        kind = {"function": "function", "combo": "type", "define": "macro", "enum": "macro",
                "const": "variable", "param": "parameter"}.get(s.kind, "variable")
        return _T[kind], mod | (RO if s.kind in ("const", "define", "enum") else 0)
    if name in ref.functions:
        return _T["function"], LIB
    if name in ref.identifiers:
        return _T["enumMember"], LIB
    if name in ref.constants or name in ref.traces:
        return _T["macro"], LIB | RO
    return _T["variable"], 0


def semantic_tokens(src: str, bits: int = 32, syms: dict | None = None) -> list[int]:
    """Monaco SemanticTokens.data: [dLine, dStart(0-based), length, type, mods]*."""
    toks = _lex(src, bits)
    syms = user_symbols(toks) if syms is None else syms
    ref = reference()
    data: list[int] = []
    pl, pc = 1, 1
    for t in toks:
        if t.kind == "eof" or t.span.end_line != t.span.line:
            continue
        c = classify(t, syms, ref)
        if c is None:
            continue
        line, col = t.span.line, t.span.col
        data += [line - pl, col - (pc if line == pl else 1), t.span.end - t.span.start, c[0], c[1]]
        pl, pc = line, col
    return data


# --- position helpers -------------------------------------------------------

class _Doc:
    def __init__(self, src: str, bits: int = 32):
        self.src = src
        self.toks = [t for t in _lex(src, bits) if t.kind != "eof"]
        self.starts = [(t.span.line, t.span.col) for t in self.toks]

    def at(self, line: int, col: int) -> int:
        """Index of the token touching (line, col), or -1. A cursor just after a token touches it."""
        i = bisect.bisect_right(self.starts, (line, col)) - 1
        for k in (i, i - 1):
            if 0 <= k < len(self.toks):
                s = self.toks[k].span
                if s.line == line and s.col <= col <= s.end_col and s.end_line == line:
                    return k
        return -1

    def before(self, line: int, col: int) -> int:
        """Index of the last token that starts before (line, col)."""
        return bisect.bisect_left(self.starts, (line, col)) - 1


def call_context(doc: _Doc, idx: int):
    """(function name, argument index, name token index) of the call enclosing token idx, or None."""
    depth = 0
    arg = 0
    k = idx
    while k >= 0:
        t = doc.toks[k]
        if t.is_op(")", "]"):
            depth += 1
        elif t.is_op("(", "["):
            if depth == 0:
                if t.is_op("(") and k > 0 and doc.toks[k - 1].kind == "id":
                    return doc.toks[k - 1].text, arg, k - 1
                return None
            depth -= 1
        elif depth == 0 and t.is_op(","):
            arg += 1
        elif depth == 0 and t.is_op(";", "{", "}"):
            return None
        k -= 1
    return None


def _identifier_param(fn: dict | None, arg: int) -> bool:
    if not fn or arg >= len(fn["params"]):
        return False
    r = fn["params"][arg]["range"]
    return "BUTTON_" in r or "input identifier" in r or "output identifier" in r or "PS4_LX" in r


def _is_identifier_slot(doc: _Doc, i: int, ref: Reference) -> bool:
    """Token i is a whole argument in an identifier position (set_val(14, ...), remap 14 -> 15)."""
    prev = doc.toks[i - 1] if i > 0 else None
    nxt = doc.toks[i + 1] if i + 1 < len(doc.toks) else None
    if prev is not None and (prev.is_kw("remap", "unmap") or prev.is_op("->")):
        return True
    if not (prev is not None and prev.is_op("(", ",") and nxt is not None and nxt.is_op(",", ")")):
        return False
    ctx = call_context(doc, i)
    return bool(ctx) and _identifier_param(ref.functions.get(ctx[0]), ctx[1])


# --- hover (8.1.5) ------------------------------------------------------------

def identifier_line(name: str, ref: Reference | None = None) -> str:
    """`XB1_DOWN = 14 · 0 | 100 · PS4_DOWN / PS5_DOWN`"""
    ref = ref or reference()
    fam, ent = ref.identifiers[name]
    idx = ent["index"]
    others = []
    for f in ref.pad_families:
        other = ref.name_for(idx, f)
        if other and other != name and other not in others:
            others.append(other)
    parts = [f"{name} = {idx}"]
    if ent.get("range"):
        parts.append(ent["range"])
    if others:
        parts.append(" / ".join(others))
    return " · ".join(parts)


def function_signature(fn: dict) -> str:
    return f"{fn['returns']} {fn['name']}({', '.join(p['name'] for p in fn['params'])})"


def hover(src: str, line: int, col: int, bits: int = 32, syms: dict | None = None) -> dict | None:
    """{'contents': [markdown...], 'range': [line, col, end_line, end_col]} or None."""
    ref = reference()
    doc = _Doc(src, bits)
    i = doc.at(line, col)
    if i < 0:
        return None
    t = doc.toks[i]
    rng = [t.span.line, t.span.col, t.span.end_line, t.span.end_col]
    md: list[str] = []
    # wait/call/remap/unmap/addr lex as keywords but are documented functions (Phase 10 GUI #6)
    if t.kind == "id" or (t.kind == "kw" and t.text in ref.functions):
        syms = user_symbols(doc.toks) if syms is None else syms
        s = syms.get(t.text)
        if s is not None:
            md.append(f"```gpc\n{s.detail or s.name}\n```\n{s.kind}, declared on line {s.line}")
        elif t.text in ref.functions:
            fn = ref.functions[t.text]
            md.append(f"```gpc\n{function_signature(fn)}\n```")
            if fn["summary"]:
                md.append(fn["summary"])
            for p in fn["params"]:
                md.append(f"- `{p['name']}`: {p['description']}" + (f" ({p['range']})" if p["range"] else ""))
            if fn["status"] != "documented":
                md.append(f"*{fn['status'].replace('_', ' ')}*")
            if fn["doc_url"]:
                md.append(f"[Cronus docs]({fn['doc_url']})")
        elif t.text in ref.identifiers:
            fam, ent = ref.identifiers[t.text]
            md.append(f"`{identifier_line(t.text, ref)}`")
            if ent.get("description"):
                md.append(f"{ent['description']} ({fam['title']})")
        elif t.text in ref.constants:
            c = ref.constants[t.text]
            md.append(f"`{t.text} = {c['value']}`")
            if c["description"]:
                md.append(c["description"])
        elif t.text in ref.traces:
            md.append(f"`{t.text} = {ref.traces[t.text]['value']}` · {ref.traces[t.text]['bits']}-bit trace slot")
    elif t.kind == "num" and _is_identifier_slot(doc, i, ref):
        names = [ref.name_for(t.value, f) for f in ref.pad_families]
        names = [n for n in dict.fromkeys(names) if n]
        if names:
            md.append(f"`{t.text}` = " + " / ".join(f"`{n}`" for n in names))
            md.append("Use the light bulb (Ctrl+.) to replace the number with a name.")
    return {"contents": md, "range": rng} if md else None


# --- number <-> name quick actions (8.1.5) -------------------------------------

def code_actions(src: str, line: int, col: int, bits: int = 32) -> list:
    """[{'title', 'range': [l, c, el, ec], 'text'}] replacements at the cursor."""
    ref = reference()
    doc = _Doc(src, bits)
    i = doc.at(line, col)
    if i < 0:
        return []
    t = doc.toks[i]
    rng = [t.span.line, t.span.col, t.span.end_line, t.span.end_col]
    out = []
    if t.kind == "num" and _is_identifier_slot(doc, i, ref):
        for f in ref.pad_families:
            n = ref.name_for(t.value, f)
            if n and n not in [a["text"] for a in out]:
                out.append({"title": f"Replace {t.text} with {n}", "range": rng, "text": n})
    elif t.kind == "id" and ref.is_pad_identifier(t.text):
        idx = ref.identifiers[t.text][1]["index"]
        out.append({"title": f"Replace {t.text} with {idx}", "range": rng, "text": str(idx)})
        for f in ref.pad_families:
            n = ref.name_for(idx, f)
            if n and n != t.text and n not in [a["text"] for a in out]:
                out.append({"title": f"Replace {t.text} with {n}", "range": rng, "text": n})
    return out


# --- signature help (8.1.5) ---------------------------------------------------

def signature_help(src: str, line: int, col: int, bits: int = 32, syms: dict | None = None) -> dict | None:
    ref = reference()
    doc = _Doc(src, bits)
    i = doc.before(line, col)
    if i < 0:
        return None
    t = doc.toks[i]
    # The cursor right after "(" or "," belongs to the next argument.
    ctx = call_context(doc, i) if not t.is_op("(") else (
        (doc.toks[i - 1].text, 0, i - 1) if i > 0 and doc.toks[i - 1].kind == "id" else None)
    if ctx is None:
        return None
    name, arg, _ = ctx
    fn = ref.functions.get(name)
    if fn is not None:
        params = [{"label": p["name"], "documentation": (p["description"] + (f" · {p['range']}" if p["range"] else ""))}
                  for p in fn["params"]]
        return {"label": function_signature(fn), "documentation": fn["summary"], "parameters": params,
                "activeParameter": min(arg, max(len(params) - 1, 0))}
    syms = user_symbols(doc.toks) if syms is None else syms
    s = syms.get(name)
    if s is not None and s.kind == "function":
        pnames = re.findall(r"\w+", s.detail.split("(", 1)[1]) if "(" in s.detail else []
        return {"label": s.detail, "documentation": "user function",
                "parameters": [{"label": p, "documentation": ""} for p in pnames],
                "activeParameter": min(arg, max(len(pnames) - 1, 0))}
    return None


def definition(src: str, line: int, col: int, bits: int = 32) -> list | None:
    doc = _Doc(src, bits)
    i = doc.at(line, col)
    if i < 0 or doc.toks[i].kind != "id":
        return None
    s = user_symbols(doc.toks).get(doc.toks[i].text)
    return None if s is None else [s.line, s.col, s.line, s.col + len(s.name)]


# --- completion (8.1.4) --------------------------------------------------------

SNIPPETS = [
    ("script skeleton", "Script skeleton: init, main, a combo",
     "// ${1:Script name}\n\nint ${2:toggle};\n\ninit {\n\t$3\n}\n\nmain {\n\t$0\n}\n\ncombo ${4:MyCombo} {\n\tset_val(XB1_A, 100);\n\twait(40);\n\tset_val(XB1_A, 0);\n\twait(40);\n}\n"),
    ("init", "init block", "init {\n\t$0\n}"),
    ("main", "main block", "main {\n\t$0\n}"),
    ("combo", "combo block", "combo ${1:Name} {\n\t$0\n\twait(${2:40});\n}"),
    ("function", "function block", "function ${1:name}(${2:arg}) {\n\t$0\n\treturn ${3:0};\n}"),
    ("toggle mod", "Toggle a mod on a hotkey", "if (get_val(${1:XB1_LT}) && event_press(${2:XB1_UP})) {\n\t${3:modOn} = !${3:modOn};\n}\nif (${3:modOn}) {\n\t$0\n}"),
    ("rapid fire", "Rapid fire while a button is held",
     "if (get_val(${1:XB1_RT})) {\n\tcombo_run(${2:RapidFire});\n}\n$0\n// combo ${2:RapidFire} { set_val(${1:XB1_RT}, 100); wait(40); set_val(${1:XB1_RT}, 0); wait(40); }"),
    ("oled menu", "OLED menu scaffold",
     "const string ${4:menuText}[] = {\"Option 1\", \"Option 2\", \"Option 3\"};\n"
     "int ${1:menuItem};\nint ${2:redraw} = TRUE;\n\nmain {\n\tif (event_press(XB1_DOWN)) { ${1:menuItem} = (${1:menuItem} + 1) % ${3:3}; ${2:redraw} = TRUE; }\n\tif (event_press(XB1_UP)) { ${1:menuItem} = (${1:menuItem} + ${3:3} - 1) % ${3:3}; ${2:redraw} = TRUE; }\n\tif (${2:redraw}) {\n\t\tcls_oled(OLED_BLACK);\n\t\tprint(2, 2 + ${1:menuItem} * 10, OLED_FONT_SMALL, OLED_WHITE, ${4:menuText}[${1:menuItem}]);\n\t\t${2:redraw} = FALSE;\n\t}\n\t$0\n}"),
]

_KIND = {"function": "Function", "combo": "Module", "define": "Constant", "enum": "EnumMember",
         "const": "Constant", "variable": "Variable", "array": "Variable", "param": "Variable"}


@lru_cache(maxsize=1)
def static_completions() -> list:
    """Built-ins, identifiers of every family, constants, keywords and snippets."""
    ref = reference()
    items = []
    for fn in ref.data["functions"]:
        if fn["kind"] not in ("function", "combo_command"):
            continue
        args = ", ".join(f"${{{k + 1}:{p['name']}}}" for k, p in enumerate(fn["params"]))
        items.append({"label": fn["name"], "kind": "Function", "detail": function_signature(fn),
                      "documentation": fn["summary"], "insertText": f"{fn['name']}({args})", "snippet": True})
    for name, (fam, ent) in sorted(ref.identifiers.items()):
        items.append({"label": name, "kind": "EnumMember",
                      "detail": identifier_line(name, ref) if fam["kind"] == "controller" else f"{name} = {ent['index']}",
                      "documentation": f"{ent.get('description', '')} ({fam['title']})"})
    for name, c in ref.constants.items():
        items.append({"label": name, "kind": "Constant", "detail": f"{name} = {c['value']}",
                      "documentation": c["description"]})
    for name, c in ref.traces.items():
        items.append({"label": name, "kind": "Constant", "detail": f"{name} = {c['value']}", "documentation": ""})
    for kw in sorted(KEYWORDS | TYPE_WORDS):
        items.append({"label": kw, "kind": "Keyword", "detail": "keyword", "documentation": ""})
    for label, doc, body in SNIPPETS:
        items.append({"label": label, "kind": "Snippet", "detail": doc, "documentation": "",
                      "insertText": body, "snippet": True})
    return items


def user_completions(syms: dict) -> list:
    return [{"label": s.name, "kind": _KIND.get(s.kind, "Variable"), "detail": s.detail or s.kind,
             "documentation": f"{s.kind}, line {s.line}"} for s in syms.values()]


# --- convert identifiers (8.1.5) ----------------------------------------------

def convert_identifiers(src: str, target: str, bits: int = 32) -> tuple[str, int, list]:
    """Rewrite every controller identifier to `target` family ('xb1', 'ps4', 'ps5').

    Returns (new source, number replaced, [names with no equivalent])."""
    ref = reference()
    edits, missing = [], []
    for t in _lex(src, bits):
        if t.kind != "id" or not ref.is_pad_identifier(t.text):
            continue
        idx = ref.identifiers[t.text][1]["index"]
        names = ref.equivalence.get(idx, {}).get(target) or []
        if t.text in names:
            continue
        if not names:
            if t.text not in missing:
                missing.append(t.text)
            continue
        edits.append((t.span.start, t.span.end, names[0]))
    out, pos = [], 0
    for s, e, text in edits:
        out.append(src[pos:s])
        out.append(text)
        pos = e
    out.append(src[pos:])
    return "".join(out), len(edits), missing


def insert_call(fn_name: str, args: list) -> str:
    """Code for the Insert-function dialog: `name(a, b);` (statements get no parentheses)."""
    fn = reference().functions[fn_name]
    args = [a.strip() or p["name"] for a, p in zip(list(args) + [""] * len(fn["params"]), fn["params"])]
    if fn_name == "remap":
        return f"remap {args[0]} -> {args[1]};"
    if fn_name == "unmap":
        return f"unmap {args[0]};"
    return f"{fn_name}({', '.join(args)});"
