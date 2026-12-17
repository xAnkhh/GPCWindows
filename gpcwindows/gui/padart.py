"""Controller art (D-055): flat, layered pads in a black or white shell.

Every model is an SVG built here (original art, ground rule 5: no traced files,
no console logos). The static shell has id `shell`; every live part has id
`b<cronus index>` so PadView can draw, move, tint and hit-test it on its own.
"""
from __future__ import annotations

import math
import re

W = 600.0

LS, RS, LT, RT, LB, RB = 8, 5, 7, 4, 6, 3
UP, DOWN, LEFT, RIGHT, Y, B, A, X = range(13, 21)
SHARE_XB1, TOUCH, CAPTURE, MUTE = 21, 27, 27, 50
PR1, PR2, PL1, PL2 = 34, 35, 36, 37

COLORS = ("black", "white")


def _fmt(p):
    return f"{p[0]:g},{p[1]:g}"


def _segs(spec: str):
    """'C x y x y x y L x y' -> [(cmd, [(x, y), ...]), ...] (absolute C/L/Q only)."""
    out = []
    for cmd, nums in re.findall(r"([CLQ])([^CLQ]*)", spec):
        v = [float(n) for n in nums.replace(",", " ").split()]
        out.append((cmd, list(zip(v[0::2], v[1::2]))))
    return out


def sym(start, spec: str) -> str:
    """Closed path symmetric about x = W/2: `spec` runs from `start` (on the axis)
    down the left side and ends back on the axis; the right side is mirrored."""
    segs = _segs(spec)
    pts, out = [start], [f"M{_fmt(start)}"]
    for cmd, cps in segs:
        out.append(cmd + " ".join(_fmt(p) for p in cps))
        pts.append(cps[-1])
    for i in range(len(segs) - 1, -1, -1):
        cmd, cps = segs[i]
        rev = list(reversed(cps[:-1])) + [pts[i]]
        out.append(cmd + " ".join(_fmt((W - x, y)) for x, y in rev))
    return " ".join(out) + " Z"


def mirror(d: str) -> str:
    """Mirror an absolute M/L/C/Q/Z path about x = W/2."""
    def flip(m):
        cmd, nums = m.group(1), m.group(2)
        v = [float(n) for n in nums.replace(",", " ").split()]
        return cmd + " ".join(_fmt((W - x, y)) for x, y in zip(v[0::2], v[1::2])) + " "
    return re.sub(r"([MLCQ])([^MLCQZ]*)", flip, d)


def knurl(cx, cy, r0, r1, n, color, width=1.6):
    """Ring of short radial ridges (stick cap grip)."""
    s = []
    for i in range(n):
        a = 2 * math.pi * i / n
        c, d = math.cos(a), math.sin(a)
        s.append(f"M{cx + r0 * c:.2f},{cy + r0 * d:.2f} L{cx + r1 * c:.2f},{cy + r1 * d:.2f}")
    return f'<path d="{" ".join(s)}" stroke="{color}" stroke-width="{width}" fill="none"/>'


# --- Xbox One / Series ----------------------------------------------------------------------

XB1_PAL = {
    "black": dict(body="#0a0a0b", rim="#1b1b1d", top="#1c1c1e", trig="#1a1a1c", trig2="#131315",
                  well="#030303", ring="#1a1414", cap="#2b2b2d", ridge="#5a5a5e", capin="#232325",
                  btn="#141415", btn2="#0c0c0d", dpad="#141415", dpad2="#2a2a2c", icon="#8a8a90",
                  seam="#000000", pad="#18181a", dwell="#060606", edge="#3a3a40"),
    "white": dict(body="#e6e6e6", rim="#cfcfcf", top="#1c1c1e", trig="#1a1a1c", trig2="#131315",
                  well="#050505", ring="#d4d4d4", cap="#2b2b2d", ridge="#5a5a5e", capin="#232325",
                  btn="#141415", btn2="#0c0c0d", dpad="#141415", dpad2="#2a2a2c", icon="#8a8a90",
                  seam="#1a1a1a", pad="#d0d0d0", dwell="#e2e2e2", edge="#bdbdbd"),
}
XB1_FACE = {Y: ("Y", "#f2e32a", 437, 214), B: ("B", "#cc2a30", 477, 254),
            A: ("A", "#3fb54c", 437, 293), X: ("X", "#1677c8", 398, 254)}


def _xb_stick(idx, cx, cy, p):
    return (f'<g id="b{idx}"><circle cx="{cx}" cy="{cy}" r="32" fill="{p["cap"]}"/>'
            + knurl(cx, cy, 25, 31.5, 72, p["ridge"])
            + f'<circle cx="{cx}" cy="{cy}" r="23" fill="{p["capin"]}" stroke="#000" stroke-opacity=".5"'
              f' stroke-width="2"/><circle cx="{cx}" cy="{cy - 1}" r="18" fill="url(#capdome)"/></g>')


def _face(idx, label, color, cx, cy, p, r=21, size=30):
    return (f'<g id="b{idx}"><circle cx="{cx}" cy="{cy + 2}" r="{r}" fill="{p["btn2"]}"/>'
            f'<circle cx="{cx}" cy="{cy}" r="{r - 1}" fill="{p["btn"]}" stroke="#000" stroke-width="1.5"/>'
            f'<text x="{cx}" y="{cy + size * .36:.1f}" text-anchor="middle" font-family="DejaVu Sans, Arial"'
            f' font-weight="bold" font-size="{size}" fill="{color}">{label}</text></g>')


def _dpad(cx, cy, arm, half, p):
    out = []
    for idx, dx, dy in ((UP, 0, -1), (DOWN, 0, 1), (LEFT, -1, 0), (RIGHT, 1, 0)):
        if dx:
            x0, x1 = sorted((cx + dx * (half - 1), cx + dx * arm))
            y0, y1 = cy - half, cy + half
        else:
            y0, y1 = sorted((cy + dy * (half - 1), cy + dy * arm))
            x0, x1 = cx - half, cx + half
        out.append(f'<rect id="b{idx}" x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" rx="5"'
                   f' fill="{p["dpad"]}" stroke="{p["dpad2"]}" stroke-width="2"/>')
    return "".join(out) + (f'<rect x="{cx - half + 1}" y="{cy - half + 1}" width="{2 * half - 2}"'
                           f' height="{2 * half - 2}" fill="{p["dpad"]}"/>')


def xb1_svg(color: str) -> str:
    p = XB1_PAL[color]
    body = sym((300, 153), "L214 153 C190 146 128 150 90 172 C72 182 62 190 57 206 C40 252 20 330 8 402"
                           " C0 450 2 492 18 512 C32 528 56 532 72 525 C102 512 142 470 176 440"
                           " C190 429 200 428 216 428 L300 428")
    rim = sym((300, 151), "L214 151 C190 140 128 140 86 166 C78 171 70 180 66 196 L300 196")
    panel = ("M208 153 L392 153 L380 176 C370 190 358 210 344 220 C340 223 336 224 330 224"
             " L270 224 C264 224 260 223 256 220 C242 210 230 190 220 176 Z")
    ltrig = "M114 136 C118 92 128 52 152 42 C160 36 178 36 182 44 C186 52 183 74 183 126 Z"
    ltrig2 = "M152 42 C160 36 178 36 182 44 C186 52 183 74 183 126 L152 130 Z"
    lbump = "M86 182 C96 162 150 140 190 140 C200 140 208 146 214 153 L206 162 C170 150 120 160 86 190 Z"
    shell = (f'<g id="shell"><path d="{rim}" fill="{p["rim"]}"/><path d="{body}" fill="{p["body"]}" stroke="{p["edge"]}" stroke-width="2.5"/>'
             f'<path d="{panel}" fill="{p["top"]}"/>'
             f'<path d="M208 153 L196 180 M392 153 L404 180" stroke="{p["seam"]}" stroke-width="2"/>'
             # stick wells and the d-pad well
             f'<circle cx="140" cy="257" r="53" fill="none" stroke="{p["ring"]}" stroke-width="2"/>'
             f'<circle cx="140" cy="257" r="44" fill="{p["well"]}"/>'
             f'<circle cx="365" cy="345" r="53" fill="none" stroke="{p["ring"]}" stroke-width="2"/>'
             f'<circle cx="365" cy="345" r="44" fill="{p["well"]}"/>'
             f'<circle cx="212" cy="351" r="47" fill="{p["dwell"]}" stroke="{p["ring"]}" stroke-width="2"/>'
             # face button collar
             + "".join(f'<circle cx="{cx}" cy="{cy + 1}" r="24" fill="{p["btn2"]}" fill-opacity=".35"/>'
                       for _, _, cx, cy in XB1_FACE.values())
             + '<circle cx="300" cy="190" r="34" fill="url(#glow)"/></g>')
    parts = [
        f'<g id="b{LT}"><path d="{ltrig}" fill="{p["trig"]}"/><path d="{ltrig2}" fill="{p["trig2"]}"/></g>',
        f'<g id="b{RT}"><path d="{mirror(ltrig)}" fill="{p["trig"]}"/>'
        f'<path d="{mirror(ltrig2)}" fill="{p["trig2"]}"/></g>',
        f'<path id="b{LB}" d="{lbump}" fill="{p["top"]}" stroke="{p["seam"]}" stroke-width="1.5"/>',
        f'<path id="b{RB}" d="{mirror(lbump)}" fill="{p["top"]}" stroke="{p["seam"]}" stroke-width="1.5"/>',
        # guide: glowing disc with a neutral ring glyph (no console logo)
        f'<g id="b0"><circle cx="300" cy="190" r="25" fill="#f4f4f4"/>'
        f'<circle cx="300" cy="190" r="13" fill="none" stroke="#1a1a1a" stroke-width="5"/>'
        f'<circle cx="300" cy="190" r="4" fill="#1a1a1a"/></g>',
        f'<g id="b1"><circle cx="246" cy="256" r="14" fill="{p["btn"]}" stroke="#000" stroke-width="2"/>'
        f'<path d="M239 250 h8 v5 M243 255 h8 v7 h-8 z" fill="none" stroke="{p["icon"]}" stroke-width="1.6"/></g>',
        f'<g id="b2"><circle cx="354" cy="256" r="14" fill="{p["btn"]}" stroke="#000" stroke-width="2"/>'
        f'<path d="M347 251 h14 M347 256 h14 M347 261 h14" stroke="{p["icon"]}" stroke-width="1.8"/></g>',
        f'<rect id="b{SHARE_XB1}" x="292" y="266" width="16" height="9" rx="4" fill="{p["btn"]}"'
        f' stroke="#000" stroke-width="1.5"/>',
        _xb_stick(LS, 140, 257, p), _xb_stick(RS, 365, 345, p),
        _dpad(212, 351, 40, 14, p),
    ] + [_face(i, lab, col, cx, cy, p) for i, (lab, col, cx, cy) in XB1_FACE.items()]
    # Elite paddles (seen from the front they sit between the grips)
    for idx, lab, x, y in ((PL1, "P3", 236, 466), (PL2, "P4", 236, 488), (PR1, "P1", 338, 466),
                           (PR2, "P2", 338, 488)):
        parts.append(f'<g id="b{idx}"><rect x="{x}" y="{y}" width="26" height="15" rx="7" fill="{p["pad"]}"'
                     f' stroke="{p["rim"]}" stroke-width="1.2"/><text x="{x + 13}" y="{y + 11}" text-anchor="middle"'
                     f' font-family="DejaVu Sans, Arial" font-size="9" fill="{p["icon"]}">{lab}</text></g>')
    return _doc(530, shell, parts)


# --- shared pieces for the other models -------------------------------------------------------

def _stick(idx, cx, cy, r, cap, rim, inner):
    """Plain concave stick cap: outer rim, dished centre."""
    return (f'<g id="b{idx}"><circle cx="{cx}" cy="{cy}" r="{r}" fill="{rim}"/>'
            f'<circle cx="{cx}" cy="{cy}" r="{r * .82:.1f}" fill="{cap}"/>'
            f'<circle cx="{cx}" cy="{cy}" r="{r * .55:.1f}" fill="{inner}"/>'
            f'<circle cx="{cx}" cy="{cy - 1}" r="{r * .5:.1f}" fill="url(#capdome)"/></g>')


def _ps_symbol(kind, cx, cy, s, color, w=3.2):
    if kind == "tri":
        return (f'<path d="M{cx},{cy - s} L{cx + s * .95:.1f},{cy + s * .65:.1f} L{cx - s * .95:.1f},'
                f'{cy + s * .65:.1f} Z" fill="none" stroke="{color}" stroke-width="{w}" stroke-linejoin="round"/>')
    if kind == "cir":
        return f'<circle cx="{cx}" cy="{cy}" r="{s * .85:.1f}" fill="none" stroke="{color}" stroke-width="{w}"/>'
    if kind == "crs":
        k = s * .75
        return (f'<path d="M{cx - k:.1f},{cy - k:.1f} L{cx + k:.1f},{cy + k:.1f} M{cx + k:.1f},{cy - k:.1f}'
                f' L{cx - k:.1f},{cy + k:.1f}" stroke="{color}" stroke-width="{w}" stroke-linecap="round"/>')
    k = s * .72
    return (f'<rect x="{cx - k:.1f}" y="{cy - k:.1f}" width="{2 * k:.1f}" height="{2 * k:.1f}" fill="none"'
            f' stroke="{color}" stroke-width="{w}"/>')


def _ps_face(idx, kind, color, cx, cy, r, p, w=3.2):
    return (f'<g id="b{idx}"><circle cx="{cx}" cy="{cy + 2}" r="{r}" fill="{p["btn2"]}"/>'
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{p["btn"]}"/>'
            + _ps_symbol(kind, cx, cy, r * .55, color, w) + '</g>')


def _arrow_dpad(cx, cy, inner, outer, w, fill, edge):
    """Four separate PlayStation-style arms, pointed toward the centre."""
    base = [(-w / 2, -outer), (w / 2, -outer), (w / 2, -inner - w / 2), (0, -inner), (-w / 2, -inner - w / 2)]
    out = []
    for idx, ang in ((UP, 0), (RIGHT, 90), (DOWN, 180), (LEFT, 270)):
        a = math.radians(ang)
        c, s = math.cos(a), math.sin(a)
        pts = " ".join(f"{cx + x * c - y * s:.1f},{cy + x * s + y * c:.1f}" for x, y in base)
        out.append(f'<polygon id="b{idx}" points="{pts}" fill="{fill}" stroke="{edge}" stroke-width="3"'
                   f' stroke-linejoin="round"/>')
    return "".join(out)


def _trigger(idx, d, fill, shade, shade_d=None, label="", lx=0, ly=0, lcolor=""):
    t = (f'<text x="{lx}" y="{ly}" text-anchor="middle" font-family="DejaVu Sans, Arial" font-weight="bold"'
         f' font-size="15" fill="{lcolor}">{label}</text>' if label else "")
    sh = f'<path d="{shade_d}" fill="{shade}"/>' if shade_d else ""
    return f'<g id="b{idx}"><path d="{d}" fill="{fill}"/>{sh}{t}</g>'


def _home(idx, cx, cy, r, disc, glyph):
    """Neutral home/guide button: a small house glyph (no console logo)."""
    return (f'<g id="b{idx}"><circle cx="{cx}" cy="{cy}" r="{r}" fill="{disc}"/>'
            f'<path d="M{cx - r * .45:.1f},{cy + r * .05:.1f} L{cx},{cy - r * .42:.1f} L{cx + r * .45:.1f},'
            f'{cy + r * .05:.1f} M{cx - r * .3:.1f},{cy - r * .08:.1f} L{cx - r * .3:.1f},{cy + r * .42:.1f}'
            f' L{cx + r * .3:.1f},{cy + r * .42:.1f} L{cx + r * .3:.1f},{cy - r * .08:.1f}" fill="none"'
            f' stroke="{glyph}" stroke-width="{max(1.5, r * .14):.1f}" stroke-linejoin="round"/></g>')


def _letter_face(idx, lab, cx, cy, r, base, base2, color, size):
    return (f'<g id="b{idx}"><circle cx="{cx}" cy="{cy + 2}" r="{r}" fill="{base2}"/>'
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{base}"/><text x="{cx}" y="{cy + size * .36:.1f}"'
            f' text-anchor="middle" font-family="DejaVu Sans, Arial" font-weight="bold" font-size="{size}"'
            f' fill="{color}">{lab}</text></g>')


# --- PlayStation -----------------------------------------------------------------------------

PS_KINDS = {Y: "tri", B: "cir", A: "crs", X: "sqr"}
PS_COLORS = {Y: "#3ec9a7", B: "#f25f69", A: "#6f9fe8", X: "#e489d0"}

PS4_PAL = {
    "white": dict(body="#e6e6e6", edge="#c4c4c4", tip="#d4d4d4", trig="#dadada", trig2="#c8c8c8",
                  bump="#d0d0d0", disc="#0a0a0a", btn="#2c2c2e", btn2="#161618", dpad="#e6e6e6",
                  dpad2="#bdbdbd", collar="#d0d0d0", cap="#1c1c1e", rim="#0a0a0a", inner="#2c2c2e",
                  touch="#dcdcdc", touch2="#c9c9c9", label="#2a2a2a", tlabel="#a8a8a8", small="#dadada",
                  home="#0a0a0a", glyph="#e6e6e6", grille="#0a0a0a"),
    "black": dict(body="#0c0c0e", edge="#3a3a40", tip="#141417", trig="#26262a", trig2="#1c1c20",
                  bump="#202024", disc="#0a0a0b", btn="#2c2c2e", btn2="#161618", dpad="#3a3a3e",
                  dpad2="#2a2a2e", collar="#222226", cap="#2a2a2e", rim="#1a1a1c", inner="#333337",
                  touch="#1c1c1f", touch2="#2c2c30", label="#d0d0d4", tlabel="#55555a", small="#2a2a2e",
                  home="#2a2a2e", glyph="#d0d0d4", grille="#3a3a40"),
}


def _ps_touch(x, y, w, h, p, rx=10):
    dots = "".join(f'<circle cx="{x + 10 + i * 12}" cy="{y + 10 + j * 12}" r="1" fill="{p["touch2"]}"/>'
                   for i in range(int((w - 14) // 12)) for j in range(int((h - 14) // 12)))
    return (f'<g id="b{TOUCH}"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{p["touch"]}"'
            f' stroke="{p["touch2"]}" stroke-width="2"/>{dots}</g>')


def ps4_svg(color: str) -> str:
    p = PS4_PAL[color]
    body = sym((300, 104), "L100 104 C80 104 70 118 60 140 C44 180 30 250 22 320 C16 370 16 410 34 428"
                           " C52 444 84 446 104 436 C122 426 136 404 148 370 C156 348 162 326 172 316 L300 316")
    tip = "M18 372 C16 404 20 420 34 428 C52 444 84 446 104 436 C116 430 126 418 134 402 C100 404 50 396 18 372 Z"
    grille = ((-20, 0), (-10, 0), (0, 0), (10, 0), (20, 0), (-15, 8), (-5, 8), (5, 8), (15, 8),
              (-10, 16), (0, 16), (10, 16))
    shell = (f'<g id="shell"><path d="{body}" fill="{p["body"]}" stroke="{p["edge"]}" stroke-width="2"/>'
             f'<path d="{tip}" fill="{p["tip"]}"/><path d="{mirror(tip)}" fill="{p["tip"]}"/>'
             + "".join(f'<circle cx="{cx}" cy="270" r="53" fill="{p["collar"]}" stroke="{p["edge"]}"'
                       f' stroke-width="1.5"/>' for cx in (209, 391))
             + f'<circle cx="125" cy="192" r="66" fill="{p["disc"]}"/>'
             f'<circle cx="475" cy="192" r="66" fill="{p["disc"]}"/>'
             + "".join(f'<circle cx="{300 + dx}" cy="{226 + dy}" r="3.2" fill="{p["grille"]}"/>' for dx, dy in grille)
             + "".join(f'<text x="{x}" y="128" text-anchor="middle" font-family="DejaVu Sans, Arial"'
                       f' font-size="10" font-weight="bold" fill="{p["label"]}">{t}</text>'
                       for x, t in ((180, "SHARE"), (424, "OPTIONS")))
             + '</g>')
    trig = "M96 86 C96 52 106 28 128 24 C150 28 160 52 162 86 Z"
    bump = "M94 104 C96 94 104 90 128 90 C152 90 160 94 164 104 Z"
    parts = [
        _trigger(LT, trig, p["trig"], p["trig2"], None, "L2", 129, 72, p["tlabel"]),
        _trigger(RT, mirror(trig), p["trig"], p["trig2"], None, "R2", 471, 72, p["tlabel"]),
        f'<path id="b{LB}" d="{bump}" fill="{p["bump"]}" stroke="{p["edge"]}"/>',
        f'<path id="b{RB}" d="{mirror(bump)}" fill="{p["bump"]}" stroke="{p["edge"]}"/>',
        _ps_touch(208, 106, 184, 104, p),
        f'<rect id="b1" x="181" y="134" width="10" height="20" rx="5" fill="{p["small"]}" stroke="{p["edge"]}"/>',
        f'<rect id="b2" x="409" y="134" width="10" height="20" rx="5" fill="{p["small"]}" stroke="{p["edge"]}"/>',
        _home(0, 300, 274, 14, p["home"], p["glyph"]),
        _arrow_dpad(125, 192, 10, 46, 26, p["dpad"], p["dpad2"]),
        _stick(LS, 209, 270, 36, p["cap"], p["rim"], p["inner"]),
        _stick(RS, 391, 270, 36, p["cap"], p["rim"], p["inner"]),
    ]
    fc = {Y: (475, 152), B: (515, 192), A: (475, 232), X: (435, 192)}
    parts += [_ps_face(i, PS_KINDS[i], PS_COLORS[i], cx, cy, 19, p) for i, (cx, cy) in fc.items()]
    return _doc(450, shell, parts)


PS5_PAL = {
    "white": dict(body="#f1f1f3", edge="#c8c8cc", centre="#141416", trig="#ececef", trig2="#d9d9dd",
                  bump="#e2e2e6", btn="#ececef", btn2="#c9c9ce", dpad="#ececef", dpad2="#c9c9ce",
                  collar="#141416", cap="#1c1c1e", rim="#0e0e10", inner="#29292c", touch="#f6f6f8",
                  touch2="#d6d6da", label="#a0a0a6", small="#d9d9dd", home="#0e0e10", glyph="#e6e6ea",
                  mute="#2a2a2e", sym="#7d7d84"),
    "black": dict(body="#0e0e11", edge="#3a3a40", centre="#060607", trig="#24242a", trig2="#1b1b20",
                  bump="#202026", btn="#27272d", btn2="#0e0e11", dpad="#2d2d33", dpad2="#1e1e23",
                  collar="#0b0b0d", cap="#26262b", rim="#141417", inner="#303036", touch="#1d1d22",
                  touch2="#2c2c32", label="#55555c", small="#2d2d33", home="#26262b", glyph="#c9c9ce",
                  mute="#2d2d33", sym="#a8a8b0"),
}


def ps5_svg(color: str) -> str:
    p = PS5_PAL[color]
    body = sym((300, 100), "L110 100 C84 100 66 112 56 134 C40 174 24 250 16 330 C10 390 12 420 32 440"
                           " C52 458 88 456 108 440 C126 424 140 396 152 364 C160 344 168 330 180 326 L300 326")
    centre = sym((300, 206), "L206 206 C190 230 180 280 188 330 L300 330")
    shell = (f'<g id="shell"><path d="{body}" fill="{p["body"]}" stroke="{p["edge"]}" stroke-width="2"/>'
             f'<path d="{centre}" fill="{p["centre"]}"/>'
             + "".join(f'<circle cx="{cx}" cy="278" r="50" fill="{p["collar"]}"/>' for cx in (212, 388))
             + '</g>')
    trig = "M100 84 C98 52 108 30 130 26 C152 30 162 52 162 84 Z"
    bump = "M96 100 C98 92 106 88 130 88 C154 88 162 92 166 100 Z"
    parts = [
        _trigger(LT, trig, p["trig"], p["trig2"], None, "L2", 131, 72, p["label"]),
        _trigger(RT, mirror(trig), p["trig"], p["trig2"], None, "R2", 469, 72, p["label"]),
        f'<path id="b{LB}" d="{bump}" fill="{p["bump"]}" stroke="{p["edge"]}"/>',
        f'<path id="b{RB}" d="{mirror(bump)}" fill="{p["bump"]}" stroke="{p["edge"]}"/>',
        _ps_touch(204, 102, 192, 100, p, 16),
        f'<rect id="b1" x="182" y="118" width="9" height="20" rx="4.5" fill="{p["small"]}" stroke="{p["edge"]}"/>',
        f'<rect id="b2" x="409" y="118" width="9" height="20" rx="4.5" fill="{p["small"]}" stroke="{p["edge"]}"/>',
        _home(0, 300, 262, 14, p["home"], p["glyph"]),
        f'<rect id="b{MUTE}" x="288" y="286" width="24" height="9" rx="4.5" fill="{p["mute"]}"/>',
        _arrow_dpad(124, 186, 10, 44, 26, p["dpad"], p["dpad2"]),
        _stick(LS, 212, 278, 35, p["cap"], p["rim"], p["inner"]),
        _stick(RS, 388, 278, 35, p["cap"], p["rim"], p["inner"]),
    ]
    fc = {Y: (476, 146), B: (516, 186), A: (476, 226), X: (436, 186)}
    parts += [_ps_face(i, PS_KINDS[i], p["sym"], cx, cy, 19, p, 2.6) for i, (cx, cy) in fc.items()]
    return _doc(470, shell, parts)


# --- Switch Pro ------------------------------------------------------------------------------

SWI_PAL = {
    "black": dict(body="#0d0d0f", edge="#3a3a40", trig="#232326", trig2="#19191b", bump="#202023",
                  btn="#2a2a2d", btn2="#121214", letter="#d8d8dc", dpad="#2a2a2d", dpad2="#121214",
                  collar="#050506", cap="#2a2a2d", rim="#1d1d20", inner="#333336", small="#2a2a2d",
                  glyph="#c9c9ce", tlabel="#6a6a70", home="#3a3a3e"),
    "white": dict(body="#e8e8ea", edge="#bdbdc2", trig="#d6d6da", trig2="#c6c6ca", bump="#dcdce0",
                  btn="#2a2a2d", btn2="#121214", letter="#e8e8ea", dpad="#2a2a2d", dpad2="#121214",
                  collar="#c9c9cd", cap="#2a2a2d", rim="#1d1d20", inner="#333336", small="#2a2a2d",
                  glyph="#c9c9ce", tlabel="#8a8a90", home="#3a3a3e"),
}
# Cronus indices are positional: 17 = top (X), 18 = right (A), 19 = bottom (B), 20 = left (Y)
SWI_FACE = {Y: ("X", 446, 210), B: ("A", 484, 248), A: ("B", 446, 286), X: ("Y", 408, 248)}


def switch_svg(color: str) -> str:
    p = SWI_PAL[color]
    body = sym((300, 150), "L214 150 C176 138 122 138 88 158 C62 174 50 200 44 232 C30 304 16 384 14 432"
                           " C12 474 32 502 62 502 C92 502 114 480 142 448 C170 418 192 408 222 406 L300 406")
    trig = "M110 140 C112 98 124 62 150 52 C162 46 178 48 184 58 C188 70 188 100 188 132 Z"
    bump = "M84 166 C100 148 150 134 196 136 C206 137 212 142 216 150 L208 158 C170 146 120 152 84 176 Z"
    shell = (f'<g id="shell"><path d="{body}" fill="{p["body"]}" stroke="{p["edge"]}" stroke-width="2.5"/>'
             + "".join(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{p["collar"]}"/>'
                       for cx, cy, r in ((150, 248, 46), (378, 330, 46), (220, 330, 48)))
             + '</g>')
    parts = [
        _trigger(LT, trig, p["trig"], p["trig2"], None, "ZL", 152, 112, p["tlabel"]),
        _trigger(RT, mirror(trig), p["trig"], p["trig2"], None, "ZR", 448, 112, p["tlabel"]),
        f'<path id="b{LB}" d="{bump}" fill="{p["bump"]}" stroke="{p["edge"]}" stroke-width="1.5"/>',
        f'<path id="b{RB}" d="{mirror(bump)}" fill="{p["bump"]}" stroke="{p["edge"]}" stroke-width="1.5"/>',
        f'<g id="b1"><circle cx="246" cy="200" r="11" fill="{p["small"]}"/>'
        f'<path d="M240 200 h12" stroke="{p["glyph"]}" stroke-width="2.4"/></g>',
        f'<g id="b2"><circle cx="354" cy="200" r="11" fill="{p["small"]}"/>'
        f'<path d="M348 200 h12 M354 194 v12" stroke="{p["glyph"]}" stroke-width="2.4"/></g>',
        f'<g id="b{CAPTURE}"><rect x="256" y="230" width="20" height="20" rx="3" fill="{p["small"]}"/>'
        f'<circle cx="266" cy="240" r="5" fill="{p["glyph"]}" fill-opacity=".7"/></g>',
        _home(0, 334, 240, 13, p["home"], p["glyph"]),
        _stick(LS, 150, 248, 34, p["cap"], p["rim"], p["inner"]),
        _stick(RS, 378, 330, 34, p["cap"], p["rim"], p["inner"]),
        _dpad(220, 330, 38, 13, dict(dpad=p["dpad"], dpad2=p["dpad2"])),
    ]
    parts += [_letter_face(i, lab, cx, cy, 19, p["btn"], p["btn2"], p["letter"], 22)
              for i, (lab, cx, cy) in SWI_FACE.items()]
    return _doc(510, shell, parts)


def _doc(h, shell, parts) -> str:
    defs = ('<defs><radialGradient id="glow"><stop offset=".6" stop-color="#ffffff" stop-opacity=".55"/>'
            '<stop offset="1" stop-color="#ffffff" stop-opacity="0"/></radialGradient>'
            '<radialGradient id="capdome" cx=".45" cy=".4" r=".6"><stop offset="0" stop-color="#ffffff"'
            ' stop-opacity=".07"/><stop offset="1" stop-color="#ffffff" stop-opacity="0"/></radialGradient></defs>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W:g} {h:g}" width="{W:g}" height="{h:g}">'
            + defs + shell + "".join(parts) + "</svg>")


# --- registry ------------------------------------------------------------------------------

class Model:
    def __init__(self, key, title, build, faces, stick_travel=14.0):
        self.key, self.title, self.build = key, title, build
        self.faces = faces            # idx -> accent colour (tint when pressed)
        self.stick_travel = stick_travel


MODELS = {
    "xb1": Model("xb1", "Xbox One / Series", xb1_svg, {i: v[1] for i, v in XB1_FACE.items()}),
    "ps4": Model("ps4", "PlayStation 4", ps4_svg, PS_COLORS, 12.0),
    "ps5": Model("ps5", "PlayStation 5", ps5_svg, PS_COLORS, 12.0),
    "switch": Model("switch", "Switch Pro", switch_svg, {}),
}

# pad family (daemon / identifier family) -> art model. The Xbox 360 and PS3 have no art of
# their own (the user turned the drafts down, D-055): they use the closest approved model.
FAMILY_MODEL = {"xb360": "xb1", "xb1": "xb1", "ps3": "ps4", "ps4": "ps4", "ps5": "ps5", "swi": "switch",
                "switch": "switch"}
# virtual output kind -> art model
OUTPUT_MODEL = {"xbox360": "xb1", "ds4": "ps4", "dualsense": "ps5"}


def model_for(family: str | None) -> str:
    return FAMILY_MODEL.get(family or "", "xb1")


def svg(model: str, color: str) -> str:
    return MODELS[model].build(color if color in COLORS else "black")
