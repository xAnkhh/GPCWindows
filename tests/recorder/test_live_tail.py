from gpcwindows.gui.recorder import Recorder, Options


def test_dense_short_recording_obeys_line_limit():
    rec = Recorder(Options(names=False))
    rec.feed(0, [100] * 51)
    assert rec.tail_text(5).splitlines()[1:] == ["    " + line for line in rec.lines()[-5:]]


def test_live_suffix_retains_cumulative_rounding():
    rec = Recorder(Options(names=False))
    for k in range(700):
        values = [0] * 51
        values[19] = 100 if k % 2 else 0
        rec.feed(k, values, 10 if k < 400 else 15, k * 17450)
        if k in (128, 237, 405, 510, 621, 699):
            for n in (40, 40, 80):
                expected = ["    " + line for line in rec.lines()[-n:]]
                assert rec.tail_text(n).splitlines()[1:] == expected
        if k == 510:
            rec.opts.trim = False
    rec.reset()
    assert rec.tail_text(40) == rec.combo()
