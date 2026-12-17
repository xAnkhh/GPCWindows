"""Phase 10 language-tester edge cases (memory/reports/2026-09-24-language-tester-phase10.md).

Passing tests pin behavior checked against docs/spec/language.md and D-036/D-037.
Tests named `test_bug_*` are strict xfails: they assert the spec'd behavior that the
current code does not deliver. When the bug is fixed they XPASS and fail the run, so
drop the xfail marker then.
"""
import pytest

from gpcwindows.gpc import compile_source
from gpcwindowsd.devices import indices as I

from harness import Rig

M32 = -2**31


def ev(expr, pre="", glob="int a,b,c,d;", bits=32):
    rig = Rig(f"{glob}\nmain {{ {pre} set_val(TRACE_1, {expr}); }}", bits=bits)
    rig.tick(1)
    return rig.trace(1)


# ---------------------------------------------------------------- §3.1 precedence
@pytest.mark.parametrize("expr,want", [
    ("2+3*4", 14), ("10-3-2", 5), ("100/10/5", 2), ("2*3%4", 2), ("1<<2+1", 8),
    ("16>>1>>1", 4), ("1<2==1", 1), ("5&3==3", 1), ("1|2^3", 1 | 2 ^ 3), ("6&3^1", 6 & 3 ^ 1),
    ("1||0&&0", 1), ("1^^1&&0", 1), ("0^^1||0", 1), ("1^^1^^1", 1), ("3>2>1", 0),
    ("1-2*3<<1", -10), ("!0+1", 2), ("- -3", 3), ("~-1", 0), ("1?2:3?4:5", 2), ("0?2:0?4:5", 5),
])
def test_precedence_constant_and_runtime(expr, want):
    assert ev(expr) == want
    # same expression with every literal routed through a variable (runtime path)
    names = {}
    out, pre = [], []
    i = 0
    while i < len(expr):
        if expr[i].isdigit():
            j = i
            while j < len(expr) and expr[j].isdigit():
                j += 1
            n = f"v{len(names)}"
            names[n] = expr[i:j]
            out.append(n)
            i = j
        else:
            out.append(expr[i])
            i += 1
    glob = "int " + ",".join(names) + ";" if names else "int a;"
    pre = "".join(f"{k}={v};" for k, v in names.items())
    assert ev("".join(out), pre=pre, glob=glob) == want


# ---------------------------------------------------------------- §3.2, §5.3 wrap / div
@pytest.mark.parametrize("pre,expr,want", [
    ("a=5;b=0;", "a/b", 0), ("a=5;b=0;", "a%b", 0),                     # AL-016
    ("a=-7;b=2;", "a/b", -3), ("a=-7;b=2;", "a%b", -1), ("a=7;b=-2;", "a%b", 1),   # AL-015
    ("a=-2147483647-1;b=-1;", "a/b", M32), ("a=-2147483647-1;b=-1;", "a%b", 0),
    ("a=65536;b=65536;", "a*b", 0), ("a=2147483647;b=1;", "a+b", M32), ("a=-2147483647-1;", "-a", M32),
    ("a=1;b=32;", "a<<b", 1), ("a=1;b=33;", "a<<b", 2), ("a=-8;b=1;", "a>>b", -4), ("a=-1;b=31;", "a>>b", -1),
    ("a=1;", "a++ + a", 3), ("a=1;", "++a + a", 4), ("", "a = b = 5", 5), ("a=1;", "(a+=2)*a", 9),
    ("a=6; a ^^= 7;", "a", 0), ("a=6; a ||= 0;", "a", 1), ("a=1; a <<= 31;", "a", M32),
    ("a=0;c=0; if(a && (c=1)) {}", "c", 0), ("a=1;c=0; if(a || (c=1)) {}", "c", 0),
    ("a=1;c=0; if(a ^^ (c=1)) {}", "c", 1), ("c=0; a = 0 ? (c=1) : 2;", "c", 0),
])
def test_runtime_arith_32(pre, expr, want):
    assert ev(expr, pre=pre) == want


@pytest.mark.parametrize("pre,expr,want", [
    ("a=32767;b=1;", "a+b", -32768), ("a=256;b=256;", "a*b", 0), ("a=1;b=15;", "a<<b", -32768),
    ("a=-32767-1;b=-1;", "a/b", -32768), ("a=-32767-1;", "-a", -32768), ("a=32767; a++;", "a", -32768),
    ("", "0xffff", -1), ("", "0x8000", -32768), ("", "32767+1", -32768),
    ("a=300;b=300;", "a*b", (90000 + 32768) % 65536 - 32768), ("a=1;b=16;", "a<<b", 1),
])
def test_runtime_arith_16(pre, expr, want):
    assert ev(expr, pre=pre, bits=16) == want


def test_dint32_in_16bit_mode_wraps_to_low_word():
    assert ev("dint32(0)", glob="data(1,2,3,4);", bits=16) == 0x0201


# ---------------------------------------------------------------- §4.3/4.7/4.8 storage
@pytest.mark.parametrize("glob,pre,expr,want", [
    ("int arr[3]; int after = 7; int i;", "i=3;", "arr[i]", 7),        # sequential aliasing
    ("int arr[3]; int after = 7; int i;", "i=-1;", "arr[i]", 0),       # before the table: 0 (AL-022)
    ("int arr[3]; int after = 7; int i;", "i=5000; arr[i]=9;", "after", 7),
    ("int arr[3]; int after = 7; int i;", "arr[2]=5;", "after[-1]", 5),
    ("int arr[3]; int after = 7; int i;", "i=-1; after[i]=6;", "arr[2]", 6),
    ("int arr[3]; int after = 7; int i;", "i=0; arr[i]++; arr[i]+=3;", "arr[0]", 4),
    ("data(255,1,128,0x7f); int i;", "", "dint16(0)", 511),
    ("data(255,1,128,0xff); int i;", "", "dint16(1)", -32767),
    ("data(255,1,0,0x80); int i;", "", "duint16(2)", 32768),
    ("data(1,2,3,4); int i;", "", "dint32(0)", 0x04030201),
    ("data(1,2,3,4); int i;", "i=2;", "dint32(i)", 0),                  # partial read past end
    ("data(300, 5); int i;", "", "dint16(1)", 0x0501),                  # 300 takes 2 bytes
    ("data(70000,9); int i;", "", "duint8(4)", 9),                      # 70000 takes 4 bytes
    ("const int8 M[][] = {{1,2,3},{4,5,6}}; int i;", "i=1;", "M[i][0]", 4),
    ("const int8 M[][] = {{1,2,3},{4,5,6}}; int i;", "", "sizeof(M)*10+sizeof(M[0])", 23),  # AL-024
    ('const string L[] = {"ab","cd"}; int i;', "", "duint8(addr(L[1]))", ord("c")),
    ("data(1,2,3); const int8 T[] = {5}; int i;", "", "addr(T)*10+duint8(addr(T))", 35),
    ("const int32 L[] = {5,6}; int i;", "i=-1;", "L[i]", 0),
])
def test_storage_edges(glob, pre, expr, want):
    assert ev(expr, pre=pre, glob=glob) == want


# ---------------------------------------------------------------- switch / loops / functions
def test_switch_fallthrough_matrix():
    body = ("b=0; switch(a) { case 1: { b+=1; } case 2: { b+=10; break; } case 3: { } "
            "case 4: { b+=100; } default: { b+=1000; } }")
    got = [ev("b", pre=f"a={v}; " + body) for v in range(6)]
    assert got == [1000, 11, 10, 1100, 1100, 1000]


def test_switch_default_first_falls_into_next_case():
    assert ev("b", pre="a=9; b=0; switch(a) { default: { b+=1000; } case 1: { b+=1; } }") == 1001
    assert ev("b", pre="a=1; b=0; switch(a) { default: { b+=1000; } case 1: { b+=1; } }") == 1


def test_break_in_loop_inside_case_only_leaves_loop():
    assert ev("b", pre="b=0; a=1; switch(a){ case 1: { while(1){ b++; if(b>3) break; } b+=10; } "
                       "case 2: { b+=100; } }") == 114


def test_continue_in_switch_continues_enclosing_loop():
    assert ev("b", pre="b=0; for(a=0;a<5;a++){ switch(a){ case 2: { continue; } } b++; }") == 4
    assert ev("b", pre="b=0;a=0; do { a++; if(a<3) continue; b++; } while(a<5);") == 3


def test_function_args_left_to_right_and_param_shadow():
    assert ev("h(a++,a++)", pre="a=1;", glob="int a; function h(x,y){ return x*10+y; }") == 12
    assert ev("a*100+g(5)", pre="a=3;", glob="int a; function g(a){ a=a+1; return a; }") == 306


@pytest.mark.parametrize("depth,ok", [(255, True), (256, False)])
def test_recursion_depth_limit(depth, ok):
    from gpcwindowsd.vm import VMError
    rig = Rig(f"int r; function f(n){{ if(n<=0) return 0; return 1+f(n-1);}} "
              f"main {{ r=f({depth}); set_val(TRACE_1,r);}}")
    if ok:
        rig.tick(1)
        assert rig.trace(1) == depth
    else:
        with pytest.raises(VMError):
            rig.tick(1)


# ---------------------------------------------------------------- combos / timing
def _runs(series):
    out, prev, n = [], None, 0
    for v in series:
        if v == prev:
            n += 1
        else:
            if prev is not None:
                out.append((prev, n))
            prev, n = v, 1
    out.append((prev, n))
    return out


@pytest.mark.parametrize("w,ticks", [(1, 1), (9, 1), (10, 1), (11, 2), (15, 2), (25, 3), (4000, 400)])
def test_wait_is_ceil_ticks_over_long_run(w, ticks):
    rig = Rig(f"combo c {{ set_val(XB1_A,100); wait({w}); set_val(XB1_A,0); wait(10);}} "
              "main { combo_run(c); }")
    rig.tick(3000)
    rs = _runs(rig.series(I.A))[:-1]
    assert {n for v, n in rs if v == 100} == {ticks}
    assert {n for v, n in rs[1:] if v == 0} == {1}


@pytest.mark.parametrize("tc,w,ticks", [(-9, 15, 15), (-5, 15, 3), (5, 100, 7), (10, 100, 5), (30, 1000, 25)])
def test_wait_ticks_under_vm_tctrl(tc, w, ticks):
    rig = Rig(f"combo c {{ set_val(XB1_A,100); wait({w}); set_val(XB1_A,0); wait({w});}} "
              f"main {{ vm_tctrl({tc}); combo_run(c); }}")
    rig.tick(2000)
    rs = _runs(rig.series(I.A))[1:-1]
    assert {n for v, n in rs} == {ticks}


def test_call_holds_caller_until_callee_ends():
    rig = Rig("combo s { set_val(XB1_B,100); wait(30);} "
              "combo c { set_val(XB1_A,100); wait(20); call(s); set_val(XB1_X,100); wait(10);} "
              "main { combo_run(c); }")
    rig.tick(12)
    seq = [(h[I.A], h[I.B], h[I.X]) for h in rig.history]
    one = [(100, 0, 0)] * 2 + [(0, 100, 0)] * 3 + [(0, 0, 100)]
    assert seq == one + one


def test_suspend_resume_keeps_step_position():
    rig2 = Rig("int k; combo c { set_val(TRACE_1,k); wait(30); set_val(TRACE_1,100+k); wait(30); } "
               "main { k++; if(k==2) combo_suspend(c); if(k==5) combo_resume(c); if(k==1) combo_run(c); }")
    got = []
    for _ in range(9):
        rig2.tick(1)
        got.append(rig2.trace(1))
    # step 0 runs ticks 0, 4, 5 (3 ticks of 30 ms); suspended ticks 1..3 hold nothing new
    assert got == [1, 1, 1, 1, 5, 6, 107, 108, 109]


def test_combo_statements_rerun_every_tick_of_a_step():   # AL-035
    rig = Rig("int n; combo c { n++; set_val(TRACE_1,n); wait(50);} main { combo_run(c); }")
    got = []
    for _ in range(7):
        rig.tick(1)
        got.append(rig.trace(1))
    assert got == [1, 2, 3, 4, 5, 6, 7]


def test_wait_negative_constant_is_gpc5132():
    r = compile_source("combo c { wait(-5); } main { combo_run(c); }")
    assert [d.code for d in r.errors] == ["GPC5132"]


# ---------------------------------------------------------------- §7.1 item 13 edges
@pytest.mark.parametrize("bits,cap", [(32, 40000), (16, 32767)])
def test_event_and_press_timers(bits, cap):
    rig = Rig("int np,nr; main { if(event_press(XB1_A)) np++; if(event_release(XB1_A)) nr++; "
              "set_val(TRACE_1,np); set_val(TRACE_2,nr); set_val(TRACE_3,get_ptime(XB1_A)); "
              "set_val(TRACE_4,get_brtime(XB1_A)); }", bits=bits)

    def t():
        return [rig.trace(i) for i in (1, 2, 3, 4)]
    rig.tick(3)
    assert t() == [0, 0, 30, 30]
    rig.hold(I.A).tick(1)
    assert t() == [1, 0, 0, 40]          # AF-29 (a): brtime keeps the ended release interval
    rig.tick(4)
    assert t() == [1, 0, 40, 40]
    rig.release(I.A).tick(1)
    assert t() == [1, 1, 0, 0]
    rig.tick(2)
    rig.hold(I.A).tick(1)
    assert t() == [2, 1, 0, 30]
    rig.tick(4000)
    assert t() == [2, 1, cap, 30]        # AF-30: 32767 cap only in 16-bit mode


# ---------------------------------------------------------------- §8 remap / unmap
def _outs(decl, press=(I.A,), body=""):
    rig = Rig(decl + " main { " + body + " }")
    for p in press:
        rig.hold(p)
    rig.tick(1)
    return [rig.out(o) for o in (I.A, I.B, I.X)]


@pytest.mark.parametrize("decl,want", [
    ("remap XB1_A -> XB1_B;", [100, 100, 0]),
    ("remap XB1_A -> XB1_B; remap XB1_B -> XB1_A;", [0, 100, 0]),
    ("remap XB1_A -> XB1_B; remap XB1_A -> XB1_X;", [100, 100, 100]),
    ("unmap XB1_A;", [0, 0, 0]),
    ("remap XB1_A -> XB1_B; unmap XB1_A;", [0, 100, 0]),
    ("unmap XB1_A; remap XB1_A -> XB1_B;", [0, 100, 0]),
    ("remap XB1_A -> XB1_B; unmap XB1_B;", [100, 0, 0]),
    ("remap XB1_A -> REMAP_NULL;", [0, 0, 0]),
    ("remap XB1_A -> XB1_B; unmap ALL_REMAPS;", [100, 0, 0]),
])
def test_remap_unmap_table(decl, want):
    assert _outs(decl) == want


def test_bug_unmap_then_remap_to_same_output_is_order_dependent():
    # AL-039: `unmap X` forces output X to neutral after remapping; §6.2: top-level order is free.
    assert _outs("remap XB1_A -> XB1_B; unmap XB1_B;") == [100, 0, 0]
    assert _outs("unmap XB1_B; remap XB1_A -> XB1_B;") == [100, 0, 0]


def test_bug_unmap_all_remaps_ignores_later_remaps():
    # AL-039: "cancels every remap declaration in the script".
    assert _outs("unmap ALL_REMAPS; remap XB1_A -> XB1_B;") == [100, 0, 0]
