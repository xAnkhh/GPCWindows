"""GUI side of the daemon protocol (docs/IPC.md, v1.1).

One SOCK_SEQPACKET connection driven by a QSocketNotifier, so the GUI thread
never blocks on the daemon. Replies come back in request order (the daemon
answers every request exactly once), so callbacks sit in a FIFO. Pushed
messages carry an "event" key and go out as signals.

Lifetime (D-026): the GUI starts the daemon when none is running and sends
`goodbye` on a normal exit, which shuts it down. If the connection drops
without a goodbye (daemon restart, GUI hiccup), the client reconnects and
says hello again inside the daemon's 10 s grace period.
"""
from __future__ import annotations

import collections
import errno
import hashlib
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QObject, QSocketNotifier, QTimer, Signal

IS_WIN = sys.platform == "win32"
if IS_WIN:        # no AF_UNIX SEQPACKET on Windows: loopback TCP, length-framed JSON (gpcwindowsd/win/ipc.py)
    from gpcwindowsd.win import ipc as winipc

PROTOCOL = "1.2"
RECONNECT_MS = 500
RESPAWN_S = 5.0
START_TIMEOUT_S = 8.0
MAX_DATAGRAM = 1 << 20
CLOSE_WAIT_S = 5.0                # daemon exit after goodbye, then SIGTERM …
TERM_WAIT_S = 2.0                 # … then SIGKILL
MAX_INLINE_SOURCE = 150_000      # bigger scripts go by path (IPC.md: requests stay under ~200 KiB)
MAX_REQUEST = 200_000            # one datagram; the kernel refuses more than wmem_default (~208 KiB) - 32


def default_socket() -> str:
    if IS_WIN:
        return winipc.info_path()
    run = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(run, "gpcwindows.sock")


# Built GPCWindows.exe: PyInstaller sets sys.frozen, Nuitka defines __compiled__ in compiled modules.
FROZEN = getattr(sys, "frozen", False) or "__compiled__" in globals()


def daemon_command() -> list:
    if FROZEN:
        return [sys.executable, "--daemon"]       # the same exe, headless (gpcwindows_win.py)
    return [sys.executable, "-m", "gpcwindowsd"]


def _win_alive(pid: int) -> bool:
    import ctypes
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x1000, False, pid)         # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        return bool(k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))) and code.value == 259
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def _daemon_pid(sock) -> int | None:
    """The peer's pid if it is our own user's gpcwindowsd (SO_PEERCRED), else None."""
    if IS_WIN:
        info = winipc.read_info()
        return info["pid"] if info and isinstance(info.get("pid"), int) and _win_alive(info["pid"]) else None
    try:
        pid, uid, _gid = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    except OSError:
        return None
    return pid if uid == os.getuid() and _is_daemon(pid) else None


def _is_daemon(pid: int) -> bool:
    """pid is alive and is a gpcwindowsd (checked again before every signal: pids get reused)."""
    if IS_WIN:
        info = winipc.read_info()
        return bool(info) and info.get("pid") == pid and _win_alive(pid)
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            cmd = f.read().split(b"\0")
    except OSError:
        return False
    return any(b"gpcwindowsd" in part for part in cmd[:3])


class DaemonClient(QObject):
    connected = Signal(dict)          # hello reply
    disconnected = Signal(str)        # reason
    event = Signal(dict)              # script / lost / engine / stall events
    frame = Signal(dict)              # stream frames
    log = Signal(str, str)            # level, text

    def __init__(self, sock_path: str | None = None, autostart: bool = True, parent=None):
        super().__init__(parent)
        self.path = sock_path or default_socket()
        self.autostart = autostart
        self.sock: socket.socket | None = None
        self.notifier: QSocketNotifier | None = None
        self.pending: collections.deque = collections.deque()
        self.proc: subprocess.Popen | None = None
        self.peer_pid: int | None = None          # the connected gpcwindowsd (SO_PEERCRED)
        self.hello: dict | None = None
        self._framer = winipc.Framer() if IS_WIN else None
        self._token = ""
        self.closing = False
        self._subs: tuple | None = None          # (streams, rate) re-sent after a reconnect
        self._start_deadline = 0.0
        self._respawn_at = 0.0
        self.reply_timer = QTimer(self)
        self.reply_timer.setSingleShot(True)
        self.reply_timer.timeout.connect(self._reply_timeout)
        self.retry = QTimer(self)
        self.retry.setSingleShot(True)
        self.retry.timeout.connect(self._try_connect)

    # --- connection ---------------------------------------------------------

    @property
    def is_connected(self) -> bool:
        return self.sock is not None and self.hello is not None

    def start(self):
        """Connect, starting the daemon first if none is listening (autostart setting)."""
        self.closing = False
        self._try_connect(first=True)

    def connect_now(self, spawn=True):
        """The user pressed Connect: start the daemon if needed, then connect."""
        if self.sock is None:
            self.retry.stop()
            saved, self.autostart = self.autostart, spawn
            self._try_connect(first=True)
            self.autostart = saved

    def _try_connect(self, first=False):
        if self.closing or self.sock is not None:
            return
        try:
            s = self._open()
        except OSError as ex:
            dead = self.proc is None or self.proc.poll() is not None
            if first and self.autostart and dead:
                self._spawn()
            elif self.autostart and dead and time.monotonic() >= self._respawn_at:
                # The daemon went away after we had one (crash): start it again, at most every
                # RESPAWN_S so a daemon that dies at start doesn't loop fast (Phase 10 GUI #1).
                self._respawn_at = time.monotonic() + RESPAWN_S
                self.log.emit("warn", "gpcwindowsd is gone; starting it again")
                self._spawn()
            elif first:
                self.disconnected.emit(f"no daemon at {self.path} ({ex.strerror})")
            starting = time.monotonic() < self._start_deadline
            if starting and self.proc is not None and self.proc.poll() is not None:
                self.log.emit("error", f"gpcwindowsd exited with status {self.proc.returncode} before listening")
                self._start_deadline = 0.0
                starting = False
            self.retry.start(100 if starting else RECONNECT_MS)
            return
        self.sock = s
        self.peer_pid = _daemon_pid(s)
        if IS_WIN:
            self._framer = winipc.Framer()
        s.setblocking(False)
        self.notifier = QSocketNotifier(s.fileno(), QSocketNotifier.Type.Read, self)
        self.notifier.activated.connect(self._readable)
        self.request("hello", self._on_hello, protocol_version=PROTOCOL, role="gui")

    def _open(self) -> socket.socket:
        if IS_WIN:
            info = winipc.read_info()
            if info is None:
                raise ConnectionRefusedError(0, "daemon.json not found")
            if not (isinstance(info.get("pid"), int) and _win_alive(info["pid"])):
                # Left by a daemon that died: its port may belong to another program by now, which
                # would take the hello and never answer. Start a new daemon instead.
                raise ConnectionRefusedError(0, "daemon.json is stale (its daemon is not running)")
            self._token = info["token"]
            return socket.create_connection(("127.0.0.1", info["port"]), timeout=1.0)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET | socket.SOCK_CLOEXEC)
        try:
            s.connect(self.path)
        except OSError:
            s.close()
            raise
        return s

    def _spawn(self):
        root = str(Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parents[2])
        env = dict(os.environ)
        env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        cmd = daemon_command()
        if not IS_WIN and self.path != default_socket():
            cmd += ["--socket", self.path]
        try:
            # Own session: a GUI crash must not take the daemon down with it (D-026 grace period).
            if IS_WIN:
                flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
                self.proc = subprocess.Popen(cmd, cwd=root, env=env, creationflags=flags,
                                             stdin=subprocess.DEVNULL)
            else:
                self.proc = subprocess.Popen(cmd, cwd=root, env=env, start_new_session=True,
                                             stdin=subprocess.DEVNULL)
            self._start_deadline = time.monotonic() + START_TIMEOUT_S
            self.log.emit("info", f"started gpcwindowsd (pid {self.proc.pid})")
        except OSError as ex:
            self.log.emit("error", f"could not start gpcwindowsd: {ex}")

    def _on_hello(self, r):
        if self.sock is None:
            return
        if not r.get("ok"):
            self.log.emit("error", f"daemon refused the GUI: {r.get('error')}")
            self._drop("refused", reconnect=False)
            return
        self.hello = r
        self._start_deadline = 0.0
        self.connected.emit(r)
        if self._subs:
            self.request("subscribe", streams=list(self._subs[0]), rate_hz=self._subs[1])

    def _reply_timeout(self):
        if self.pending:
            self._drop("daemon reply timeout")

    def _drop(self, reason: str, reconnect=True):
        self.reply_timer.stop()
        if self.notifier is not None:
            self.notifier.setEnabled(False)
            self.notifier.deleteLater()
            self.notifier = None
        if self.sock is not None:
            self.sock.close()
            self.sock = None
        was = self.hello is not None
        self.hello = None
        waiting, self.pending = self.pending, collections.deque()
        for _, cb in waiting:
            if cb is not None:
                try:
                    cb({"ok": False, "error": "disconnected"})
                except Exception as ex:
                    self.log.emit("error", f"disconnect handler failed: {ex!r}")
        if was or not reconnect:
            self.disconnected.emit(reason)
        if reconnect and not self.closing:
            self.retry.start(RECONNECT_MS)

    def close(self, goodbye=True):
        """Normal exit: goodbye stops the daemon (D-026)."""
        self.closing = True
        self.retry.stop()
        if self.sock is not None and goodbye and self.hello is not None:
            try:
                if IS_WIN:
                    self._send_all(self._wire({"op": "goodbye"}))
                else:
                    self.sock.setblocking(True)
                    self.sock.settimeout(1.0)
                    self.sock.sendall(self._wire({"op": "goodbye"}))
            except OSError as ex:
                self.log.emit("warn", f"goodbye not sent: {ex}")
        self._drop("closed", reconnect=False)
        if IS_WIN:
            # Only the service knows whether this was the last GUI or a standalone session.
            # Its lifetime manager handles goodbye, crashes and the initial connection grace.
            return
        if self.proc is not None:
            # It exits on goodbye; reap it. A hung daemon must not outlive the
            # GUI with the pad grabbed: SIGTERM runs its safe shutdown, SIGKILL
            # gives the engine EOF/PDEATHSIG and it restores the pad itself.
            for step in (None, self.proc.terminate, self.proc.kill):
                if step is not None:
                    self.log.emit("warn", f"gpcwindowsd did not exit; {step.__name__}")
                    step()
                try:
                    self.proc.wait(timeout=CLOSE_WAIT_S if step is None else TERM_WAIT_S)
                    break
                except subprocess.TimeoutExpired:
                    pass
        elif self.peer_pid is not None:
            # A daemon this GUI reconnected to (e.g. after a GUI crash) gets the same escalation,
            # by the pid SO_PEERCRED gave at connect (Phase 10 F5).
            pid = self.peer_pid
            for sig, wait in ((None, CLOSE_WAIT_S), (signal.SIGTERM, TERM_WAIT_S), (signal.SIGKILL, TERM_WAIT_S)):
                if sig is not None:
                    if not _is_daemon(pid):
                        break
                    self.log.emit("warn", f"gpcwindowsd did not exit; {sig.name}")
                    try:
                        os.kill(pid, sig)
                    except ProcessLookupError:
                        break
                end = time.monotonic() + wait
                while time.monotonic() < end and _is_daemon(pid):
                    time.sleep(0.05)
                if not _is_daemon(pid):
                    break

    # --- requests -------------------------------------------------------------

    def request(self, op: str, callback=None, **fields) -> bool:
        if self.sock is None or (op != "hello" and self.hello is None):
            if callback is not None:
                callback({"ok": False, "error": "not connected to gpcwindowsd"})
            return False
        if len(self.pending) >= 64:
            if callback is not None:
                callback({"ok": False, "error": "too many outstanding requests"})
            return False
        if op == "hello" and IS_WIN:
            fields["token"] = self._token
        data = json.dumps(dict(fields, op=op)).encode()
        if len(data) > MAX_REQUEST:
            # this request's problem, not the connection's (Gate 8 final #1)
            if callback is not None:
                callback({"ok": False, "error": f"request too large ({len(data) // 1024} KiB)"})
            return False
        try:
            if IS_WIN:       # a TCP stream can take a request in pieces: send it whole, bounded
                self._send_all(self._wire_raw(data))
            else:
                self.sock.send(data)
        except BlockingIOError:
            # Replies wait at most 1 s for space on the daemon side; a full
            # buffer here means the daemon is stuck. Treat it as a drop.
            if callback is not None:
                callback({"ok": False, "error": "daemon not reading"})
            self._drop("daemon not reading")
            return False
        except OSError as ex:
            if callback is not None:
                callback({"ok": False, "error": str(ex)})
            if ex.errno != errno.EMSGSIZE:           # too big: nothing was sent, the connection is fine
                self._drop(str(ex))
            return False
        timeout = START_TIMEOUT_S if op == "hello" else 15.0
        self.pending.append((time.monotonic() + timeout, callback))
        if len(self.pending) == 1:
            self.reply_timer.start(int(timeout * 1000))
        return True

    def subscribe(self, streams, rate_hz: int):
        self._subs = (tuple(streams), rate_hz)
        if self.is_connected:
            self.request("unsubscribe")          # the set replaces the old one (subscribe only adds)
            if streams:
                self.request("subscribe", streams=list(streams), rate_hz=rate_hz)

    def script_request(self, op: str, source: str, name: str, bits: int, path: str | None = None, callback=None, encoding="utf-8"):
        """compile/run: inline source when small, by path for big saved files (IPC.md)."""
        fields = {"name": name, "bits": bits}
        if len(json.dumps(source)) > MAX_INLINE_SOURCE:      # as sent: non-ASCII becomes \uXXXX
            if not path:
                if callback:
                    callback({"ok": False, "error": "script too large to send unsaved; save it first"})
                return False
            fields["path"] = path
            if IS_WIN:
                fields.update(encoding=encoding, sha256=hashlib.sha256(source.encode("utf-8")).hexdigest())
        else:
            fields["source"] = source
        return self.request(op, callback, **fields)

    # --- incoming ---------------------------------------------------------------

    def _send_all(self, data: bytes, timeout: float = 1.0):
        """Whole message on a non-blocking socket (Qt's notifier keeps it non-blocking on Windows)."""
        import select
        end = time.monotonic() + timeout
        view = memoryview(data)
        while view:
            try:
                sent = self.sock.send(view)
                if not sent:
                    raise ConnectionError("daemon socket closed")
                view = view[sent:]
            except BlockingIOError:
                left = end - time.monotonic()
                if left <= 0 or not select.select([], [self.sock], [], left)[1]:
                    raise BlockingIOError("daemon not reading") from None

    @staticmethod
    def _wire_raw(data: bytes) -> bytes:
        return winipc.HDR.pack(len(data)) + data

    def _wire(self, obj: dict) -> bytes:
        data = json.dumps(obj).encode()
        return self._wire_raw(data) if IS_WIN else data

    def _messages(self):
        """Yield decoded messages (None for an undecodable one); returns when the socket is dry."""
        while self.sock is not None:
            try:
                data = self.sock.recv(MAX_DATAGRAM) if IS_WIN else self.sock.recv(MAX_DATAGRAM, socket.MSG_DONTWAIT)
            except BlockingIOError:
                return
            except OSError as ex:
                self._drop(str(ex))
                return
            if not data:
                self._drop("daemon closed the connection")
                return
            if IS_WIN:
                try:
                    msgs = self._framer.feed(data)
                except ValueError:
                    self._drop("bad message from daemon")
                    return
                yield from msgs
                continue
            try:
                yield json.loads(data)
            except ValueError:
                yield None

    def _readable(self):
        for msg in self._messages():
            if not isinstance(msg, dict):
                # Can't tell whose reply this was: the FIFO is no longer trustworthy.
                self.log.emit("error", "bad message from daemon; reconnecting")
                self._drop("bad message from daemon")
                return
            if "event" in msg:
                if msg["event"] == "frame":
                    self.frame.emit(msg)
                else:
                    self.event.emit(msg)
                continue
            if not self.pending:
                self._drop("unexpected daemon reply")
                return
            _, cb = self.pending.popleft()
            self.reply_timer.stop()
            if self.pending:
                self.reply_timer.start(max(1, int((self.pending[0][0] - time.monotonic()) * 1000)))
            if cb is not None:
                try:
                    cb(msg)
                except Exception as ex:          # a GUI bug must not kill the connection
                    self.log.emit("error", f"reply handler failed: {ex!r}")
