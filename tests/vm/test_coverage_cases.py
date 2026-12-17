"""Check the VM against the expected traces and output values."""
import pytest

from harness import Rig
from tests.gate6.coverage_cases import all_cases, verify

CASES = all_cases()


def observe(r: Rig) -> dict:
    strong, weak = r.host.rumble.physical()
    return {"traces": list(r.vm.traces), "output": list(r.outs.val), "leds": list(r.vm.leds),
            "rumble": [strong * 100 // 65535, weak * 100 // 65535, 0, 0], "rgb": r.vm.lightbar,
            "touch": getattr(r.vm, "touch_out", None), "oled": list(r.vm.oled.px), "tick_ms": r.vm.tick_ms}


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_case_in_vm(case):
    r = Rig(case.src, bits=case.bits)
    r.tick(3)
    for inputs, n in case.steps:
        for idx, v in inputs.items():
            r.set(idx, v)
        r.tick(n)
    r.tick(3)
    verify(case, observe(r))
