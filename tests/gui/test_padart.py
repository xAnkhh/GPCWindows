"""Controller art (D-055): models, Visualizer in/out, Devices look and shell colour (no daemon, no devices)."""
import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest  # noqa: E402
from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from gpcwindows.gui import padart as PA  # noqa: E402
from gpcwindows.gui import panels as P  # noqa: E402
from gpcwindows.gui import theme as TH  # noqa: E402
from gpcwindows.gui.padview import STYLES, PadView, renderer  # noqa: E402


@pytest.fixture(autouse=True)
def styles(tmp_path):
    """Pad art settings go to a temp file, never the user's."""
    STYLES.bind(QSettings(str(tmp_path / "pad_styles.ini"), QSettings.Format.IniFormat))
    return STYLES


@pytest.fixture
def theme():
    return TH.resolve()


def test_pad_art_has_every_part_in_both_shells():
    common = [0, 1, 2, 3, 4, 5, 6, 7, 8, 13, 14, 15, 16, 17, 18, 19, 20]
    extra = {"xb1": [21, 34, 35, 36, 37], "ps4": [27], "ps5": [27, 50], "switch": [27]}
    assert set(PA.MODELS) == set(extra)
    for model in PA.MODELS:
        for color in PA.COLORS:
            r = renderer(model, color)
            assert r.isValid() and r.elementExists("shell"), (model, color)
            for i in common + extra[model]:
                assert r.elementExists(f"b{i}"), (model, color, i)


def test_pad_families_and_outputs_pick_the_right_art(theme):
    # no art of their own for the Xbox 360 and PS3 (the user turned the drafts down): closest model
    assert [PA.model_for(f) for f in ("xb360", "xb1", "ps3", "ps4", "ps5", "swi", None)] == \
        ["xb1", "xb1", "ps4", "ps4", "ps5", "switch", "xb1"]
    v = P.VisualizerPanel(theme)
    v.set_family("ps4")
    assert v.inp.model == "ps4"
    v.set_family("xb1", "switch")                                   # the look picked in Devices wins
    assert v.inp.model == "switch"
    for kind, model in (("xbox360", "xb1"), ("ds4", "ps4"), ("dualsense", "ps5")):
        v.set_output(kind)
        assert v.out.model == model


def test_pad_sticks_move_and_pressed_parts_light_up(theme):
    pad = PadView(theme, "xb1")
    pad.resize(480, 460)
    rest = pad.grab().toImage()
    v = [0] * 51
    v[11] = 100                                                     # LX full right
    pad.set_values(v)
    assert pad.grab().toImage() != rest
    v = [0] * 51
    v[19] = 100                                                     # A
    pad.set_values(v)
    s, ox, oy = pad._xf()
    a = dict(pad.parts)[19].center()
    x, y = int(ox + a.x() * s), int(oy + a.y() * s + 9 * s)
    assert pad.grab().toImage().pixelColor(x, y) != rest.pixelColor(x, y)


def test_devices_panel_look_and_shell_colour(styles):
    p = P.DevicesPanel()
    p.set_devices([{"id": "a", "label": "Xbox pad", "family": "xb1", "connection": "usb", "battery": None,
                    "grabbed": True, "notices": []}])
    assert not p.table.item(0, 0).icon().isNull()
    assert p.preview.model == "xb1" and p.preview.color == "black"
    white = next(b for b in p.shell.buttons() if b.property("color") == "white")
    white.click()
    assert styles.color("xb1") == "white" and p.preview.color == "white" and white.isChecked()
    p.look.setCurrentIndex(p.look.findData("switch"))
    p.look.activated.emit(p.look.currentIndex())
    assert styles.device_override("a") == "switch" and p.preview.model == "switch"
    assert p.preview.color == "black"                               # colours are per model
    p.look.setCurrentIndex(0)
    p.look.activated.emit(0)
    assert styles.device_override("a") == "" and p.preview.model == "xb1"
