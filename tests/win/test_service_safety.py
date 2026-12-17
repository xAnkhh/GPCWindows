import hashlib
import json
import socket
import threading
from types import SimpleNamespace

import pytest

from gpcwindowsd.win import daemon as D, ipc


class Socket:
    def __init__(self):
        self.data = bytearray()
        self.block = False
        self.closed = False

    def send(self, data):
        if self.block:
            raise BlockingIOError()
        self.data.extend(data)
        return len(data)

    def fileno(self):
        return -1 if self.closed else 1

    def close(self):
        self.closed = True


def test_endpoint_exclusive_and_cleanup_owned(tmp_path):
    path = tmp_path / "daemon.json"
    for invalid in [[], None, {"pid": 1, "port": 99999, "token": "test"}]:
        path.write_text(json.dumps(invalid))
        assert ipc.read_info(path) is None
    first = ipc.Server(str(path))
    try:
        with pytest.raises(RuntimeError):
            ipc.Server(str(path))
        assert ipc.read_info(path)["token"] == first.token
        path.write_text(json.dumps({"pid": 1, "port": 1, "token": "replacement"}))
    finally:
        first.close()
    assert ipc.read_info(path)["token"] == "replacement"
    path.unlink()
    ipc.Server(str(path)).close()
    assert not path.exists()


def test_backpressure_preserves_lost_and_resends_oled():
    d = D.Daemon(standalone=True)
    c = ipc.Client(Socket(), 1)
    c.role = "gui"
    d.clients[1] = c
    c.streams = {"oled"}
    d._publish(0)
    c.sock.block = True
    c.reply(ok=True)
    d._streams(1)
    assert c.oled_sent == -1 and c.dropped == 1
    d.broadcast({"event": "lost"})
    c.sock.block = False
    d._streams(2)
    reply, lost, frame = c.framer.feed(c.sock.data)
    assert reply["ok"] and lost["event"] == "lost" and "oled" in frame


@pytest.mark.parametrize("stop", [True, False])
def test_slow_compile_preserves_input_and_reply_order(monkeypatch, stop):
    d = D.Daemon(standalone=True)
    c = ipc.Client(Socket(), 1)
    c.role = "gui"
    d.clients[1] = c
    gate = threading.Event()
    compile_script = d.compile
    def slow(msg):
        assert gate.wait(5)
        return compile_script(msg)
    monkeypatch.setattr(d, "compile", slow)
    d._request(c, {"op": "run", "source": "main { }"})
    job = d._job[0]
    try:
        d._request(c, {"op": "status"})
        assert not c.sock.data
        d._reclaim_at = 100
        d.pad = SimpleNamespace(poll=lambda inp: (True, False))
        d._engine(0)
        assert d.snap_r.read()["ticks"] == 1
        if stop:
            d._request(c, {"op": "stop"})
            assert c.sock.data
    finally:
        gate.set()
        job.result(timeout=5)
    d._finish_compile()
    replies = c.framer.feed(c.sock.data)
    assert "engine" in replies[1]
    if stop:
        assert replies[0]["error"] == "cancelled" and replies[2]["ok"] and d.script is None
    else:
        assert replies[0]["ok"] and d.script["state"] == "loaded"


@pytest.mark.parametrize("reason", ["timeout", "disconnect"])
def test_abandoned_compile_is_never_installed(reason):
    d = D.Daemon(standalone=True, clock=lambda: 0)
    c = ipc.Client(Socket(), 1)
    c.role = "gui"
    d.clients[1] = c
    d._request(c, {"op": "run", "source": "main { }"})
    d._job[0].result(timeout=5)
    if reason == "timeout":
        d.clock = lambda: 20
    else:
        d._drop(c)
    d._finish_compile()
    assert d.script is None and d._job is None
    if reason == "timeout":
        assert "timeout" in c.framer.feed(c.sock.data)[0]["error"]


def test_script_digest_and_read_limit(tmp_path):
    p = tmp_path / "test.gpc"
    src = "// café\nmain { }"
    p.write_bytes(src.encode("latin-1"))
    msg = dict(path=str(p), encoding="latin-1", sha256=hashlib.sha256(src.encode()).hexdigest())
    d = D.Daemon(standalone=True)
    assert d.compile(msg)[0].ok
    p.write_bytes(b"main { }")
    with pytest.raises(ValueError, match="changed"):
        d.compile(msg)
    p.write_bytes(b"x" * (D.MAX_SCRIPT + 1))
    with pytest.raises(ValueError, match="larger"):
        d.compile(msg)


def test_options_validation_is_atomic():
    d = D.Daemon(standalone=True)
    c = ipc.Client(Socket(), 1)
    d.op_options(c, dict(stop_release_first=True, switch_release_first=1))
    assert not any(d.options.values())


def test_real_loopback_two_guis_and_service_shutdown(tmp_path, monkeypatch):
    d = D.Daemon()
    d.server = ipc.Server(str(tmp_path / "daemon.json"))
    # No start(), OS priority changes, physical device access or timer changes.
    monkeypatch.setattr(D, "ctypes", SimpleNamespace())
    monkeypatch.setattr(d, "_reclaim_first_slot", lambda: None)
    failures = []
    def serve():
        try:
            d.run()
        except Exception as exc:
            failures.append(exc)
    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    addr = ("127.0.0.1", d.server.port)
    def request(sock, **msg):
        sock.sendall(ipc.encode(msg))
        framer = ipc.Framer()
        while True:
            block = sock.recv(65536)
            assert block
            for reply in framer.feed(block):
                if "event" not in reply:
                    return reply
    try:
        with socket.create_connection(addr, timeout=3) as a, socket.create_connection(addr, timeout=3) as b:
            for client in (a, b):
                assert request(client, op="hello", token=d.server.token, role="gui", protocol_version="1.2")["ok"]
            assert request(a, op="goodbye")["ok"]
            assert request(b, op="run", source="main { }")["state"] == "loaded"
            assert request(b, op="status")["script"]["state"] == "loaded"
            assert request(b, op="stop")["ok"]
            assert request(b, op="goodbye")["ok"]
        thread.join(3)
        assert not thread.is_alive() and not failures and not (tmp_path / "daemon.json").exists()
    finally:
        d.stopping = True
        thread.join(3)
