import sys
import threading
from concurrent.futures import ThreadPoolExecutor

from gpcwindows.gpc import compiler


def test_concurrent_compiles_restore_recursion_limit(monkeypatch):
    initial = sys.getrecursionlimit()
    entered, release = threading.Event(), threading.Event()
    original = compiler._compile
    def compile_checked(*args):
        assert sys.getrecursionlimit() >= compiler.RECURSION_LIMIT
        entered.set()
        assert release.wait(5)
        return original(*args)
    monkeypatch.setattr(compiler, "_compile", compile_checked)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(compiler.compile_source, "main { }")
        assert entered.wait(5)
        second = pool.submit(compiler.compile_source, "main { }")
        release.set()
        assert first.result(timeout=5).ok and second.result(timeout=5).ok
    assert sys.getrecursionlimit() == initial
