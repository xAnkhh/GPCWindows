"""gpcwindowsd for Windows: one process, one loop (XInput in, ViGEmBus out).

The Linux daemon splits control and a real-time engine child; on Windows the
loop is simple enough to keep in one thread: every ~1 ms it polls the pad,
runs the VM when its tick is due, writes the virtual pad, and serves IPC.
A single worker reads and compiles scripts. Only the loop can activate them.
"""
from concurrent.futures import Future
import hashlib
import threading
import base64
import ctypes
import mmap
import os
import select
import signal
import sys
import time
import traceback

from .. import output as OUT
from ..control.lifetime import GRACE_S, Lifetime
from ..devices.inputstate import InputState
from ..engine import snapshot as SNAP
from ..feedback.rumble import RumbleControl
from ..vm import VM, Host
from . import xinput
from .ipc import Server

PROTOCOL_MAJOR, PROTOCOL_MINOR = 1, 2
OPTIONS = ("stop_release_first", "switch_release_first")
STREAMS = {"input": "input", "output": "output", "traces": "traces", "oled": "oled", "led": "led",
           "rumble": "rumble", "vm": "vm", "touch": "touch"}
MAX_RATE_HZ = 120
MAX_SCRIPT = 1 << 20
BASE_TICK_MS = 10
LOOP_S = 0.001
RESCAN_S = 0.5            # unplugged pad: how often to look for it again
RECLAIM_S = 0.25          # how often to check whether XInput slot 1 is free for the virtual pad
STALL_S = 0.100


def _log(msg):
    # Under pythonw there is no stderr; main() points it at a log file.
    try:
        print(f"gpcwindowsd[{os.getpid()}]: {msg}", file=sys.stderr, flush=True)
    except (AttributeError, OSError, ValueError):
        pass


def _is_console(f):
    """isatty() is also true for NUL (a character device); only a real console takes GetConsoleMode."""
    import msvcrt
    handle = msvcrt.get_osfhandle(f.fileno())
    mode = ctypes.c_ulong()
    return bool(ctypes.windll.kernel32.GetConsoleMode(ctypes.c_void_p(handle), ctypes.byref(mode)))


def _redirect_stderr():
    r"""Not run from a terminal (the GUI starts us with no console): log to
    %LOCALAPPDATA%\GPCWindows\daemon.log instead of a handle nobody reads."""
    try:
        if sys.stderr is not None and sys.stderr.isatty() and _is_console(sys.stderr):
            return
    except (AttributeError, OSError, ValueError):
        pass
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    os.makedirs(os.path.join(base, "GPCWindows"), exist_ok=True)
    path = os.path.join(base, "GPCWindows", "daemon.log")
    # Append, not truncate: a second daemon that refuses to start (one is already running) must not
    # wipe the running one's log. Rotate once it grows past 1 MiB.
    try:
        if os.path.getsize(path) > 1 << 20:
            os.replace(path, path + ".1")
    except OSError:
        pass
    sys.stderr = open(path, "a", encoding="utf-8", buffering=1)


class LocalReader(SNAP.Reader):
    """Snapshot reader on the daemon's own anonymous mapping (no fd to pass around)."""

    def __init__(self, mm):
        self.mm = mm


class WinHost(Host):
    console = 2          # PIO_XB360
    controller = 2       # PIO_XB360 pad captured
    motion = False

    def __init__(self, daemon):
        super().__init__(daemon.rumble)
        self.daemon = daemon

    def log(self, msg):
        self.daemon.log(msg)


class Daemon:
    def __init__(self, standalone=False, grace=GRACE_S, log=_log, clock=time.monotonic):
        self.log = log
        self.clock = clock
        self.lifetime = Lifetime(standalone, grace)
        self.server = None
        self.clients = {}
        self.stopping = False
        self._job = None
        self._job_client = None
        self.options = {k: False for k in OPTIONS}
        self.out_pref = OUT.DEFAULT
        self.script = None
        self.inp = InputState()
        self.out = InputState()
        self.rumble = RumbleControl()
        self.pad = None              # xinput.Pad being driven
        self.output = None
        self.active = None           # (controller id, kind)
        self.lost = False
        self.program = None
        self.tick_ms = self.base_tick = BASE_TICK_MS
        self.next_tick = 0.0
        self.cost_us = 0
        self.stalls = 0
        self.phys_rumble = (0, 0)
        self._other_slots = set()
        self._rescan_at = 0.0
        self._reclaim_at = 0.0
        self._reclaim_block = None       # slots seen when a move didn't reach slot 1: no retry until they change
        self._mm = mmap.mmap(-1, SNAP.SIZE)
        self.snap_w = SNAP.Writer(self._mm)
        self.snap_r = LocalReader(self._mm)

    # --- setup / teardown ---------------------------------------------------

    def start(self):
        try:
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            me = ctypes.c_void_p(k32.GetCurrentProcess())
            # Windows 11 may ignore the timer resolution a windowless background process asks for, and run
            # it as EcoQoS on efficiency cores; then the 1 ms loop wait becomes up to 15.6 ms and passthrough
            # latency jumps from ~1 ms to ~16 ms (measured). Opt out of both (PROCESS_POWER_THROTTLING_STATE:
            # ControlMask = EXECUTION_SPEED | IGNORE_TIMER_RESOLUTION, StateMask = 0).
            state = (ctypes.c_ulong * 3)(1, 0x1 | 0x4, 0)
            k32.SetProcessInformation(me, 4, ctypes.byref(state), ctypes.sizeof(state))   # ProcessPowerThrottling
            ctypes.windll.winmm.timeBeginPeriod(1)       # 1 ms timer/select resolution
            k32.SetPriorityClass(me, 0x80)               # HIGH_PRIORITY_CLASS
        except (OSError, AttributeError):
            pass
        self.server = Server()
        # Create the virtual pad now, before the physical one connects: XInput hands out slots in
        # connection order, and most games read only slot 1 (first slot = the pad the game uses).
        try:
            self.output = ViGEm()
            self.log(f"virtual Xbox 360 pad ready (XInput slot {_slot_name(self.output.index)})")
        except RuntimeError as ex:
            self.log(str(ex))
        for sig in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGBREAK", signal.SIGTERM)):
            signal.signal(sig, self._on_signal)
        return self

    def _on_signal(self, signum, _frame):
        self.log(f"signal {signum}: shutting down")
        self.stopping = True

    def shutdown(self):
        self._job_client = None  # a late worker result can never install a program
        try:
            self._stop_pad(close_output=True)
        except Exception:
            self.log("shutdown:\n" + traceback.format_exc())
        for c in list(self.clients.values()):
            c.close()
        self.clients.clear()
        if self.server is not None:
            self.server.close()
            self.server = None
        try:
            ctypes.windll.winmm.timeEndPeriod(1)
        except (OSError, AttributeError):
            pass

    # --- loop -------------------------------------------------------------

    def run(self):
        perf = {} if os.environ.get("GPCWINDOWS_PERF") else None     # phase -> [count over 5 ms, max ms]
        pc = time.perf_counter
        try:
            while not self.stopping and not self.lifetime.should_exit():
                for c in [c for c in self.clients.values() if c.sock.fileno() == -1]:
                    self._drop(c)        # closed by Client.reply (stuck client): one dead socket fails select() for all
                t0 = self.clock()
                p0 = pc()
                try:
                    self._engine(t0)
                except Exception:
                    self.log("engine error:\n" + traceback.format_exc())
                    self._neutral()
                p1 = pc()
                socks = [self.server.sock] + [c.sock for c in self.clients.values()]
                wlist = [c.sock for c in self.clients.values() if c.out]
                try:
                    r, _w, _ = select.select(socks, wlist, [], LOOP_S)
                except (OSError, ValueError):
                    r = []
                p2 = pc()
                for s in r:
                    try:
                        self._ready(s)
                    except Exception:
                        self.log("internal error:\n" + traceback.format_exc())
                self._finish_compile()
                for c in list(self.clients.values()):
                    if c.out:
                        c._flush()
                p3 = pc()
                try:
                    self._streams(self.clock())
                except Exception:
                    self.log("stream error:\n" + traceback.format_exc())
                p4 = pc()
                if perf is not None:
                    for name, ms in (("engine", (p1 - p0) * 1e3), ("select", (p2 - p1) * 1e3),
                                     ("ipc", (p3 - p2) * 1e3), ("streams", (p4 - p3) * 1e3),
                                     ("loop", (p4 - p0) * 1e3)):
                        e = perf.setdefault(name, [0, 0.0, 0, 0.0])
                        e[2] += 1
                        e[3] += ms
                        if ms > 5:
                            e[0] += 1
                        e[1] = max(e[1], ms)
                dt = self.clock() - t0
                if dt > STALL_S and self.program is not None:
                    self.stalls += 1
                    self._neutral()
                    self.log(f"loop stalled {int(dt * 1000)} ms")
                    self.broadcast({"event": "stall", "ms": int(dt * 1000)})
        finally:
            if perf is not None:
                for name, (over, mx, n, tot) in perf.items():
                    self.log(f"perf {name}: n={n} mean={tot / max(n, 1):.3f} ms max={mx:.1f} ms over5ms={over}")
            self.shutdown()

    def _ready(self, s):
        if s is self.server.sock:
            try:
                c = self.server.accept()
            except OSError as ex:
                self.log(f"accept failed: {ex}")
                return
            self.clients[c.cid] = c
            return
        for c in list(self.clients.values()):
            if c.sock is s:
                reqs = Server.read(c)
                if reqs is None:
                    self._drop(c)
                else:
                    for msg in reqs:
                        if c.cid in self.clients:
                            self._request(c, msg)
                return

    def _drop(self, c):
        if self._job_client is c:
            self._job_client = None
        self.clients.pop(c.cid, None)
        c.close()
        if self.lifetime.lost(c.cid):
            self.log(f"GUI lost without goodbye: {self.lifetime.grace:g} s grace")

    # --- engine -----------------------------------------------------------

    def _engine(self, now):
        if now >= self._reclaim_at:
            self._reclaim_at = now + RECLAIM_S
            self._reclaim_first_slot()
        if self.output is not None:
            self.rumble.from_game_bytes(*self.output.rumble)
        if self.pad is None:
            if self.lost and now >= self._rescan_at:
                self._rescan_at = now + RESCAN_S
                self._try_resume()
            return
        alive, changed = self.pad.poll(self.inp)
        if not alive:
            self._lose()
            return
        running = self.program is not None
        if not running and changed and self.output is not None:
            self._write_output(self.inp)                      # passthrough: at once, not on the tick
        if now >= self.next_tick:
            # One schedule for both modes, so stopping or starting a script never re-counts time.
            k = self._advance(now)
            if running:
                self._tick(k)
            else:
                self._publish(0, k)
        self._feedback()

    def _advance(self, now):
        """Ticks elapsed since the next one was due (more than 1: the loop was late) and schedule the
        following one on the same drift-free grid; missed ticks are skipped, not burst."""
        iv = self.tick_ms / 1000
        k = int((now - self.next_tick) // iv) + 1
        self.next_tick += k * iv
        return k

    def _tick(self, k):
        t0 = time.perf_counter()
        try:
            self.program.tick(self.inp, self.out)
        except Exception as ex:
            self.log(f"program error: {ex!r}")
            self._stop_program(neutral_first=True)
            if self.script is not None:
                self.script["state"] = "error"
                self.script["error"] = repr(ex)
                self.broadcast({"event": "script", "state": "error", "name": self.script["name"],
                                "message": repr(ex)})
            return
        self.cost_us = int((time.perf_counter() - t0) * 1e6)
        if self.output is not None:
            self._write_output(self.out)
        self.tick_ms = getattr(self.program, "tick_ms", self.base_tick)
        self._publish(self.cost_us, k)

    def _publish(self, cost_us, advance=1):
        prog = self.program if hasattr(self.program, "oled") else None
        running = self.program is not None
        strong, weak = self.rumble.physical()
        self.snap_w.write(self.inp, self.out if running else self.inp, prog, cost_us, self.tick_ms,
                          running, running and self.lost, self.pad is not None,
                          (strong * 100 // 65535, weak * 100 // 65535, 0, 0), advance)

    def _feedback(self):
        cur = self.rumble.physical()
        if cur != self.phys_rumble and self.pad is not None:
            self.phys_rumble = cur
            self.pad.rumble(*cur)

    def _write_output(self, state):
        try:
            self.output.write(state)
        except Exception as ex:
            # XInput has consumed this packet. Another change may never come.
            self._output_failed(ex)

    def _output_failed(self, error):
        self.log(f"virtual pad failed: {error!r}")
        cid = self.active[0] if self.active else None
        output, self.output = self.output, None
        if output is not None:
            try:
                output.close()
            except Exception as ex:
                self.log(f"virtual pad close failed: {ex!r}")
        self._stop_pad()
        self.broadcast({"event": "engine", "reason": str(error), "controller": cid})

    def _neutral(self):
        if self.output is not None:
            try:
                self.output.neutral()
            except Exception as ex:
                self.log(f"neutral failed: {ex!r}")

    def _lose(self):
        """Unplug: neutral now, script paused, tell the clients; look for it again."""
        cid = self.active[0] if self.active else None
        self._neutral()
        self.pad = None
        self.inp.neutral()
        self.lost = True
        self._other_slots = set(self._real_slots())
        self.out.neutral()
        self.phys_rumble = (0, 0)
        self._publish(0)
        self._rescan_at = self.clock() + RESCAN_S
        self.log(f"controller lost: {cid}")
        self.broadcast({"event": "lost", "controller": cid})

    def _reclaim_first_slot(self):
        """XInput gives a reconnecting pad the lowest free slot, and games read slot 1. So when
        slot 1 frees up (the real pad was turned off) while the virtual pad sits further back,
        re-plug the virtual pad at once: it takes slot 1 and the real pad comes back behind it."""
        if self.output is not None and self.output.index is None:
            self.output.locate()
        if self.output is None or not self.output.index:
            return
        now_slots = frozenset(xinput.connected())
        if 0 in now_slots or now_slots == self._reclaim_block:
            return
        previous, self.output = self.output, None
        old = previous.index
        try:
            previous.close()
            self.output = ViGEm()
            if self.output.index is None:
                raise RuntimeError("could not locate replacement virtual pad")
            if self.active is not None and self.pad is not None:
                self.output.write(self.out if self.program is not None else self.inp)
        except Exception as ex:
            self._output_failed(ex)
            return
        if self.output.index != 0:
            # Slot 1 looked free but wasn't given to us: a wireless receiver keeps its slot while the
            # controller is off. Don't re-plug again (every re-plug drops the pad in games) until the
            # set of connected slots changes, e.g. the receiver is unplugged.
            self._reclaim_block = frozenset(xinput.connected())
        else:
            self._reclaim_block = None
        self.log(f"virtual pad moved from XInput slot {old + 1} to slot {_slot_name(self.output.index)}")
        self.broadcast({"event": "devices"})

    def _try_resume(self):
        if self.active is None:
            return
        slot = int(self.active[0].split(":")[1])
        real = self._real_slots()
        if slot not in real and len(real) == 1 and real[0] not in self._other_slots:
            # It came back on another slot (behind the virtual pad after _reclaim_first_slot).
            slot = real[0]
            self.active = (f"xinput:{slot}", self.active[1])
        if slot in real:
            self.pad = xinput.Pad(slot)
            self.lost = False
            self.next_tick = self.clock()
            if self.program is not None:
                self.program.last = None  # paused time must not advance waits or combos
            self.log(f"controller back: {self.active[0]}")

    def _stop_program(self, neutral_first=False):
        prog, self.program = self.program, None
        if prog is not None and hasattr(prog, "stop"):
            try:
                prog.stop()
            except Exception as ex:
                self.log(f"program stop failed: {ex!r}")
        wrote = False
        if neutral_first:
            self._neutral()
        if self.output is not None and self.pad is not None:
            try:
                self.output.write(self.inp)
                wrote = True
            except Exception as ex:
                self.log(f"write failed: {ex!r}")
        if not wrote and not neutral_first:
            self._neutral()
        self.rumble.reset()
        self.rumble.game = [0, 0, 0, 0]
        self.tick_ms = self.base_tick

    def _stop_pad(self, close_output=False):
        """Release the physical pad. The virtual pad stays (neutral) so it keeps its XInput slot
        until the daemon exits."""
        self._stop_program()
        if self.script and self.script["state"] == "running":
            self.script["state"] = "loaded"
        if self.pad is not None:
            self.pad.rumble(0, 0)
        self.phys_rumble = (0, 0)        # the next pad starts with its motors off; resend from scratch
        self.pad = None
        if self.output is not None:
            if close_output:
                out, self.output = self.output, None
                out.close()
            else:
                self._neutral()
        self.active = None
        self.lost = False
        self.inp.neutral()
        self.out.neutral()
        self._publish(0)

    def _real_slots(self):
        """XInput slots with a pad, minus our own virtual pad. While the virtual pad's slot is unknown
        nothing counts as real: taking our own pad for the controller feeds the output back into itself
        (seen in the field after a failed slot detection: 'controller back' on the virtual pad)."""
        if self.output is not None and self.output.index is None:
            self.output.locate()
            if self.output.index is None:
                return []
        virt = self.output.index if self.output is not None else None
        return [s for s in xinput.connected() if s != virt]

    # --- ops (docs/IPC.md) --------------------------------------------------

    def _request(self, c, msg):
        op = msg.get("op")
        if c.role is None and op != "hello":
            return c.reply(ok=False, error="hello first")
        if not isinstance(op, str):
            return c.reply(ok=False, error="invalid operation")
        if op in ("stop", "release") or (op == "goodbye" and c is self._job_client):
            self._cancel_compile("cancelled")
        handler = OPS.get(op)
        if handler is None:
            return c.reply(ok=False, error=f"unknown op {op!r}")
        try:
            if op in ("compile", "run"):
                self._begin_compile(c, msg)
            else:
                handler(self, c, msg)
        except (KeyError, ValueError, TypeError, OSError, RuntimeError) as ex:
            c.reply(ok=False, error=str(ex))
        except Exception as ex:
            self.log(f"{op!r} failed:\n" + traceback.format_exc())
            c.reply(ok=False, error=f"bad request: {ex!r}")

    def op_hello(self, c, msg):
        ver = str(msg.get("protocol_version", ""))
        if not ver.split(".")[0].isdigit() or int(ver.split(".")[0]) != PROTOCOL_MAJOR:
            return c.reply(ok=False, error="unsupported protocol version",
                           protocol_version=f"{PROTOCOL_MAJOR}.{PROTOCOL_MINOR}")
        if msg.get("token") != self.server.token:
            return c.reply(ok=False, error="bad token")
        c.role = "gui" if msg.get("role") == "gui" else "ctl"
        self.lifetime.hello(c.cid, c.role)
        c.reply(ok=True, protocol_version=f"{PROTOCOL_MAJOR}.{PROTOCOL_MINOR}", streams=sorted(STREAMS))

    def op_goodbye(self, c, msg):
        self.lifetime.goodbye(c.cid)
        c.reply(ok=True)

    def op_status(self, c, msg):
        sc = self.script
        c.reply(ok=True, active=self.active and self.active[0], output=self.active and self.active[1],
                output_pref=self.out_pref, lost=self.lost,
                engine={"pid": os.getpid(), "sched": "windows"},
                script=None if sc is None else {k: sc[k] for k in ("name", "bits", "state", "error")})

    def op_devices(self, c, msg):
        devs = []
        virt = self.output.index if self.output is not None else None
        for s in self._real_slots():
            cid = f"xinput:{s}"
            notices = []
            if virt is not None and s < virt:
                notices.append({
                    "level": "warn",
                    "text": f"Games will read this real controller (XInput slot {s + 1}), not GPCWindows's "
                            f"virtual pad (slot {virt + 1}), so scripts will have no effect in them.",
                    "steps": ["Turn the controller off for 2 seconds and on again, or unplug and replug "
                              "its cable.",
                              "While it is off, the virtual pad moves to slot 1; the controller comes "
                              "back on slot 2 and this warning goes away.",
                              "After closing GPCWindows, turn the controller off and on once more so it "
                              "returns to slot 1 for other games."]})
            devs.append({"id": cid, "label": f"Xbox-compatible controller (XInput slot {s + 1})",
                         "family": "xb360", "connection": "other", "battery": None,
                         "grabbed": bool(self.active and self.active[0] == cid and not self.lost),
                         "notices": notices})
        c.reply(ok=True, devices=devs)

    def _check_kind(self, kind):
        if kind != OUT.XBOX360:
            raise ValueError("only the xbox360 output is available on Windows so far")

    def op_select(self, c, msg):
        cid = _str(msg, "controller")
        kind = msg.get("output", self.out_pref)
        self._check_kind(kind)
        if not cid.startswith("xinput:") or int(cid.split(":")[1]) not in self._real_slots():
            raise KeyError(f"no controller {cid!r}")
        if self.active == (cid, kind) and not self.lost and self.output is not None and self.pad is not None:
            return c.reply(ok=True)
        slot = int(cid.split(":")[1])
        if self.output is None:
            self.output = ViGEm()
        if self.output.index is None:
            # Without its slot the virtual pad can't be told from a real one, and reading it back
            # would feed the output into itself.
            raise RuntimeError("couldn't find which XInput slot the virtual pad took; restart GPCWindows")
        if slot == self.output.index:
            raise ValueError("that is GPCWindows's own virtual pad")
        pad, inp = xinput.Pad(slot), InputState()
        if not pad.poll(inp)[0]:
            raise RuntimeError("controller disconnected during selection")
        if self.active is not None and self.options["switch_release_first"]:
            self._neutral()
        if self.pad is not None and self.pad.slot != slot:
            self.pad.rumble(0, 0)        # the old pad keeps nothing of ours
        try:
            self.output.write(inp)
        except Exception as ex:
            self._output_failed(ex)
            raise
        try:
            self.pad, self.inp = pad, inp
            self.phys_rumble = (0, 0)
            self.active = (cid, kind)
            self.lost = False
            self.next_tick = self.clock()
            self._start_program()
        except Exception:
            self._stop_pad()
            raise
        c.reply(ok=True)

    def op_release(self, c, msg):
        self._stop_pad()
        c.reply(ok=True)

    def op_output(self, c, msg):
        kind = _str(msg, "kind")
        if kind not in OUT.KINDS:
            raise ValueError(f"unknown output type {kind!r}")
        self._check_kind(kind)
        self.out_pref = kind
        c.reply(ok=True)

    def _begin_compile(self, c, msg):
        if self._job is not None:
            return c.reply(ok=False, error="compiler busy, retry shortly")
        future = Future()

        def work():
            try:
                future.set_result(self.compile(msg))
            except Exception as ex:
                future.set_exception(ex)

        # No queue. A blocked file read cannot delay Stop, shutdown or start more workers.
        threading.Thread(target=work, name="GPC compile", daemon=True).start()
        self._job = (future, msg["op"], self.clock() + 12)
        self._job_client = c
        c.defer_replies()

    def _cancel_compile(self, reason):
        c, self._job_client = self._job_client, None
        if c is not None:
            c.finish_reply(ok=False, error=reason)

    def _finish_compile(self):
        if self._job is None:
            return
        future, op, deadline = self._job
        if self._job_client is not None and self.clock() >= deadline:
            self._cancel_compile("compile timeout")
        if not future.done():
            return
        self._job = None
        c, self._job_client = self._job_client, None
        if c is None or c.fileno() == -1:
            return
        try:
            OPS[op](self, c, future.result())
        except Exception as ex:
            self.log(f"{op} failed: {ex!r}")
            c.finish_reply(ok=False, error=str(ex))

    def op_compile(self, c, result):
        res, name = result
        c.finish_reply(ok=res.ok, name=name, diagnostics=_diags(res))

    def op_run(self, c, result):
        res, name = result
        if not res.ok:
            return c.finish_reply(ok=False, error="compile failed", name=name, diagnostics=_diags(res))
        candidate = self._prepare_program(res.program)
        if self.program is not None:
            self._stop_program()
        self.script = {"name": name, "bits": res.program.bits, "program": res.program, "state": "loaded",
                       "error": None}
        self._start_program(candidate)
        c.finish_reply(ok=True, name=name, state=self.script["state"], diagnostics=_diags(res))

    def _prepare_program(self, program):
        from gpcwindows.gpc.codegen import verify
        verify(program)
        return VM(program, host=WinHost(self), clock=self.clock) if self.active else None

    def _start_program(self, candidate=None):
        sc = self.script
        if sc is None or sc["state"] not in ("loaded", "running") or self.active is None:
            return
        self.program = candidate if candidate is not None else self._prepare_program(sc["program"])
        self.tick_ms = self.base_tick
        self.next_tick = self.clock()
        sc["state"] = "running"
        sc["error"] = None
        self.broadcast({"event": "script", "state": "running", "name": sc["name"]})

    def op_stop(self, c, msg):
        self._stop_program(neutral_first=self.options["stop_release_first"])
        if self.script is not None:
            self.script["state"] = "stopped"
        c.reply(ok=True)

    def op_options(self, c, msg):
        for k in OPTIONS:
            if k in msg:
                if not isinstance(msg[k], bool):
                    return c.reply(ok=False, error=f"{k} must be true or false")
        self.options.update({k: msg[k] for k in OPTIONS if k in msg})
        c.reply(ok=True, **self.options)

    def op_subscribe(self, c, msg):
        streams = msg.get("streams", [])
        if not isinstance(streams, list) or not all(isinstance(x, str) and x in STREAMS for x in streams):
            raise ValueError(f"streams must be a list of {sorted(STREAMS)}")
        rate = float(msg.get("rate_hz", c.rate))
        if not 1 <= rate <= MAX_RATE_HZ:
            raise ValueError(f"rate_hz must be 1..{MAX_RATE_HZ}")
        c.streams |= set(streams)
        c.rate = rate
        c.oled_sent = -1
        c.reply(ok=True, streams=sorted(c.streams), rate_hz=c.rate)

    def op_unsubscribe(self, c, msg):
        streams = msg.get("streams")
        c.streams = set() if streams is None else c.streams - set(streams)
        c.reply(ok=True, streams=sorted(c.streams))

    # --- helpers ----------------------------------------------------------

    def compile(self, msg):
        from gpcwindows.gpc import compile_source
        bits = int(msg.get("bits", 32))
        if "path" in msg:
            path = _str(msg, "path")
            src = read_script(path, msg.get("encoding", "utf-8"))
            if "sha256" in msg and hashlib.sha256(src.encode("utf-8")).hexdigest() != msg["sha256"]:
                raise ValueError("Script changed on disk. Reload or save before running.")
            name = msg.get("name") or os.path.basename(path)
        else:
            src = _str(msg, "source")
            name = str(msg.get("name") or "script.gpc")
        return compile_source(src, name, bits), name

    def broadcast(self, event):
        for c in list(self.clients.values()):
            if c.role is not None:
                c.push(event)

    def _streams(self, now):
        subs = [c for c in self.clients.values() if c.streams and now >= c.next_frame]
        if not subs:
            return
        for c in subs:
            c.next_frame = now + 1.0 / c.rate
        snap = self.snap_r.read(with_oled=any("oled" in c.streams for c in subs))
        if snap is None:
            return
        for c in subs:
            frame = {"event": "frame", "ticks": snap["ticks"], "t_us": snap["t_us"]}
            for name in c.streams:
                if name == "oled":
                    if snap["oled_seq"] != c.oled_sent:
                        frame["oled"] = base64.b64encode(snap["oled"]).decode()
                elif name == "vm":
                    frame["vm"] = {k: snap[k] for k in ("running", "paused", "tick_ms", "rtime", "cost_us",
                                                        "max_cost_us", "overruns", "p99_us")}
                    frame["vm"]["dropped"] = c.dropped
                elif name == "led":
                    frame["led"] = {"leds": snap["leds"], "rgb": snap["rgb"]}
                else:
                    frame[name] = snap[STREAMS[name]]
            if c.push(frame) and "oled" in frame:
                c.oled_sent = snap["oled_seq"]


def _slot_name(index):
    return "unknown" if index is None else index + 1


def ViGEm():
    try:
        from .output import ViGEmXbox360
        return ViGEmXbox360()
    except Exception as ex:
        raise RuntimeError(f"can't create the virtual Xbox 360 pad: {ex}. "
                           "Is the ViGEmBus driver installed? (github.com/nefarius/ViGEmBus/releases)") from None


def read_script(path, encoding="utf-8"):
    if encoding not in ("utf-8", "latin-1"):
        raise ValueError("unsupported script encoding")
    with open(path, "rb") as f:
        data = f.read(MAX_SCRIPT + 1)
    if len(data) > MAX_SCRIPT:
        raise ValueError(f"{path}: larger than {MAX_SCRIPT >> 20} MiB")
    try:
        return data.decode(encoding)
    except UnicodeDecodeError as ex:
        raise ValueError(f"{path}: not UTF-8 text ({ex.reason} at byte {ex.start})") from None


def _str(msg, key):
    v = msg[key]
    if not isinstance(v, str):
        raise TypeError(f"{key!r} must be a string")
    return v


def _diags(res, limit=200):
    return [d.to_dict() for d in res.diagnostics[:limit]]


OPS = {name[3:]: fn for name, fn in vars(Daemon).items() if name.startswith("op_")}
OPS["start"] = Daemon.op_select


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="gpcwindowsd")
    ap.add_argument("--standalone", action="store_true", help="run until Ctrl+C, ignoring the GUI lifetime rule")
    args = ap.parse_args(argv)
    try:
        _redirect_stderr()
    except OSError as ex:
        _log(f"cannot open daemon log: {ex}")
    Daemon(standalone=args.standalone).start().run()
    return 0
