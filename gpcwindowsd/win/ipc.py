r"""Windows transport for IPC protocol v1 (docs/IPC.md): TCP on 127.0.0.1.

Linux uses AF_UNIX SOCK_SEQPACKET (one datagram = one message). Windows has
neither, so each message is a 4-byte big-endian length followed by the JSON.
The daemon binds a free port and writes {port, token, pid} to
%LOCALAPPDATA%\GPCWindows\daemon.json; `hello` must carry that token, so another
local program can't drive the pad without reading a file only this user can.
"""
import json
import os
import secrets
import socket
import struct
import time
import tempfile

MAX_MSG = 1 << 20
HDR = struct.Struct(">I")


def info_path():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "GPCWindows", "daemon.json")


def read_info(path=None):
    """{port, token, pid} of a daemon that wrote one, else None."""
    try:
        with open(path or info_path(), encoding="utf-8") as f:
            d = json.load(f)
        if (isinstance(d, dict) and type(d.get("port")) is int and 0 < d["port"] <= 65535
                and isinstance(d.get("token"), str) and d["token"]
                and type(d.get("pid")) is int and 0 < d["pid"] <= 0xFFFFFFFF):
            return d
    except (OSError, ValueError, RecursionError):
        return None


def encode(obj):
    data = json.dumps(obj, separators=(",", ":")).encode()
    return HDR.pack(len(data)) + data


class Framer:
    """Accumulates bytes and yields complete JSON messages."""

    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        self.buf += data
        out = []
        while len(self.buf) >= 4:
            (n,) = HDR.unpack_from(self.buf)
            if n > MAX_MSG:
                raise ValueError("message too large")
            if len(self.buf) < 4 + n:
                break
            raw = bytes(self.buf[4:4 + n])
            del self.buf[:4 + n]
            try:
                msg = json.loads(raw)
            except (ValueError, RecursionError):
                msg = {}
            out.append(msg if isinstance(msg, dict) else {})
        return out


class Client:
    def __init__(self, sock, cid):
        self.sock = sock
        self.cid = cid
        self.role = None
        self.streams = set()
        self.rate = 30.0
        self.next_frame = 0.0
        self.oled_sent = -1
        self.dropped = 0
        self._deferred = None
        self.framer = Framer()
        self.out = bytearray()           # unsent bytes (replies are never dropped)

    def fileno(self):
        return self.sock.fileno()

    def _flush(self):
        while self.out:
            try:
                n = self.sock.send(self.out)
            except BlockingIOError:
                return True
            except OSError:
                n = 0
            if not n:
                self.close()
                return False
            del self.out[:n]
        return True

    def defer_replies(self):
        self._deferred = bytearray()

    def finish_reply(self, **obj):
        later, self._deferred = self._deferred, None
        self._queue(encode(obj) + (later or b""))

    def reply(self, **obj):
        data = encode(obj)
        if self._deferred is not None:
            if len(self._deferred) + len(data) > MAX_MSG:
                self.close()
                return
            self._deferred += data
            return
        self._queue(data)

    def _queue(self, data):
        if len(self.out) + len(data) > 8 * MAX_MSG:
            self.close()                 # a stuck client: end it rather than reorder replies
            return
        self.out += data
        self._flush()

    def push(self, obj):
        """Only replaceable stream frames may be dropped under backpressure."""
        if obj.get("event") != "frame":
            self._queue(encode(obj))
            return self.fileno() != -1
        if self.out:
            self._flush()
        if self.out:
            self.dropped += 1
            return False
        self.out += encode(obj)
        return self._flush()

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class Server:
    def __init__(self, path=None):
        import msvcrt
        self.path = os.path.abspath(path or info_path())
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._lock = open(self.path + ".lock", "a+b")
        try:
            self._lock.seek(0)
            msvcrt.locking(self._lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as ex:
            self._lock.close()
            raise RuntimeError("another gpcwindowsd owns the endpoint") from ex
        try:
            self._listen()
        except BaseException:
            if hasattr(self, "sock"):
                self.sock.close()
            self._lock.close()
            raise

    def _listen(self):
        self.token = secrets.token_hex(16)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        old = read_info(self.path)
        if old and self._alive(old):
            raise RuntimeError(f"another gpcwindowsd is running (port {old['port']})")
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.sock.setblocking(False)
        self.port = self.sock.getsockname()[1]
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"port": self.port, "token": self.token, "pid": os.getpid()}, f)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        self._next = 0

    @staticmethod
    def _alive(old, timeout=0.5):
        """A gpcwindowsd answers a hello with the token from daemon.json. A port that merely accepts a
        connection proves nothing: after a crash the stale file's port may belong to another program,
        and that must not stop GPCWindows from starting."""
        try:
            with socket.create_connection(("127.0.0.1", old["port"]), timeout=timeout) as s:
                s.settimeout(timeout)
                s.sendall(encode({"op": "hello", "protocol_version": "1.2", "role": "ctl",
                                  "token": old["token"]}))
                f = Framer()
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    data = s.recv(65536)
                    if not data:
                        return False
                    for m in f.feed(data):
                        return bool(m.get("ok"))
        except (OSError, ValueError):
            return False
        return False

    def fileno(self):
        return self.sock.fileno()

    def accept(self):
        conn, _ = self.sock.accept()
        conn.setblocking(False)
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._next += 1
        return Client(conn, self._next)

    @staticmethod
    def read(client):
        """List of request dicts, [] if nothing yet, None on EOF."""
        try:
            data = client.sock.recv(1 << 16)
        except BlockingIOError:
            return []
        except OSError:
            return None
        if not data:
            return None
        try:
            return client.framer.feed(data)
        except ValueError:
            return None

    def close(self):
        self.sock.close()
        try:
            if (read_info(self.path) or {}).get("token") == self.token:
                os.unlink(self.path)
        except OSError:
            pass
        finally:
            self._lock.close()
