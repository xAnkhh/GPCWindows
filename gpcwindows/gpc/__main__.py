"""CLI: python -m gpcwindows.gpc FILE... [--bits 16|32] [--json] [--no-extended] [--ir]

Prints diagnostics as `file:line:col: severity CODE: message` (the GUI shows the same
text). Exit status: 0 compiled, 1 errors, 2 usage/IO problem.
"""
import argparse
import json
import pprint
import sys

from .compiler import compile_source


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m gpcwindows.gpc", description="Compile GPC scripts (GPCWindows).")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--bits", type=int, choices=(16, 32), default=32, help="compiler mode (default 32)")
    ap.add_argument("--json", action="store_true", help="print diagnostics as JSON lines")
    ap.add_argument("--no-extended", action="store_true", help="hide extended warnings (unused names, type hints)")
    ap.add_argument("--no-info", action="store_true", help="hide info-level notes")
    ap.add_argument("--ir", action="store_true", help="print the compiled program")
    a = ap.parse_args(argv)
    status = 0
    for path in a.files:
        try:
            with open(path, encoding="utf-8") as f:
                src = f.read()
        except OSError as e:
            print(f"{path}: {e.strerror}", file=sys.stderr)
            status = max(status, 2)
            continue
        res = compile_source(src, path, a.bits, extended=not a.no_extended)
        for d in res.diagnostics:
            if a.no_info and d.severity == "info":
                continue
            print(json.dumps(d.to_dict()) if a.json else d.format())
        if not res.ok:
            status = max(status, 1)
        elif a.ir:
            pprint.pprint(res.program, width=120)
        if not a.json:
            ne, nw = len(res.errors), len(res.warnings)
            print(f"{path}: {'compiled' if res.ok else 'failed'} ({ne} error(s), {nw} warning(s))", file=sys.stderr)
    return status


if __name__ == "__main__":
    sys.exit(main())
