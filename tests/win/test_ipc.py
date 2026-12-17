"""Windows IPC transport (gpcwindowsd/win/ipc.py)."""
import json
import socket
import sys
import threading

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows transport")

from gpcwindowsd.win import ipc  # noqa: E402


def test_stale_daemon_json_pointing_at_another_program_does_not_block_start(tmp_path):
    # Another program now owns the port a crashed daemon left in daemon.json: it accepts the
    # connection but never speaks our protocol.
    other = socket.socket()
    other.bind(("127.0.0.1", 0))
    other.listen(1)
    held = []
    threading.Thread(target=lambda: held.append(other.accept()), daemon=True).start()
    path = tmp_path / "daemon.json"
    path.write_text(json.dumps({"port": other.getsockname()[1], "token": "old", "pid": 1}))
    srv = ipc.Server(str(path))                       # must not raise "another gpcwindowsd is running"
    try:
        assert json.loads(path.read_text())["port"] == srv.port
    finally:
        srv.close()
        other.close()


def test_framer_splits_and_joins_messages():
    f = ipc.Framer()
    data = ipc.encode({"a": 1}) + ipc.encode({"b": 2})
    assert f.feed(data[:3]) == []
    assert f.feed(data[3:]) == [{"a": 1}, {"b": 2}]


def test_framer_rejects_oversized_length():
    with pytest.raises(ValueError):
        ipc.Framer().feed((ipc.MAX_MSG + 1).to_bytes(4, "big"))


def test_tick_schedule_counts_late_ticks_once_and_never_from_time_zero():
    from gpcwindowsd.win.daemon import Daemon
    d = Daemon(standalone=True)
    d.next_tick = 100.0
    assert d._advance(100.0) == 1 and abs(d.next_tick - 100.01) < 1e-9
    assert d._advance(100.035) == 3 and abs(d.next_tick - 100.04) < 1e-9     # 2 ticks missed, no burst
    assert d._advance(100.04) == 1                                          # one grid for both modes
