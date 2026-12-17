"""Integer semantics shared by constant folding and the VM (language.md §3, one implementation, CL:26:159-174).

Every value is a signed two's-complement integer of `bits` width (32 or 16, §5).
Choices: `/` truncates toward zero and `%` takes the dividend's sign (AL-015);
division or modulo by zero gives 0 at runtime (AL-016; constant folding reports it
instead); shift counts are masked to the width (AL-019); `>>` is arithmetic (§3.4).
"""


def wrap(v: int, bits: int = 32) -> int:
    """Reduce v to a signed `bits`-wide two's-complement value."""
    m = 1 << bits
    v &= m - 1
    return v - m if v >= (m >> 1) else v


def div(a: int, b: int, bits: int = 32) -> int:
    if b == 0:
        return 0
    q = abs(a) // abs(b)
    return wrap(-q if (a < 0) != (b < 0) else q, bits)


def mod(a: int, b: int, bits: int = 32) -> int:
    if b == 0:
        return 0
    r = abs(a) % abs(b)
    return wrap(-r if a < 0 else r, bits)


def shl(a: int, n: int, bits: int = 32) -> int:
    return wrap(a << (n & (bits - 1)), bits)


def shr(a: int, n: int, bits: int = 32) -> int:
    return wrap(a >> (n & (bits - 1)), bits)


def truth(v: int) -> int:
    return 1 if v else 0


def binop(op: str, a: int, b: int, bits: int = 32) -> int:
    """Evaluate a binary operator; `&&`/`||` here are the non-short-circuit value rule."""
    if op == "+": return wrap(a + b, bits)
    if op == "-": return wrap(a - b, bits)
    if op == "*": return wrap(a * b, bits)
    if op == "/": return div(a, b, bits)
    if op == "%": return mod(a, b, bits)
    if op == "<<": return shl(a, b, bits)
    if op == ">>": return shr(a, b, bits)
    if op == "&": return wrap(a & b, bits)
    if op == "|": return wrap(a | b, bits)
    if op == "^": return wrap(a ^ b, bits)
    if op == "==": return int(a == b)
    if op == "!=": return int(a != b)
    if op == "<": return int(a < b)
    if op == "<=": return int(a <= b)
    if op == ">": return int(a > b)
    if op == ">=": return int(a >= b)
    if op == "&&": return int(bool(a) and bool(b))
    if op == "||": return int(bool(a) or bool(b))
    if op == "^^": return int(bool(a) != bool(b))
    raise ValueError(op)


def unop(op: str, a: int, bits: int = 32) -> int:
    if op == "-": return wrap(-a, bits)
    if op == "!": return int(not a)
    if op == "~": return wrap(~a, bits)
    raise ValueError(op)
