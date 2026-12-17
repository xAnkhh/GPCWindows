"""python -m gpcwindows.gui [FILE.gpc ...] — the GPCWindows GUI (directions Phase 8)."""
import os
import sys

# RAM (D-028): one renderer process and no Chromium extras. Must be set before Qt WebEngine starts.
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS",
                      "--renderer-process-limit=1 --disable-extensions --disable-background-networking "
                      "--disable-component-update --disable-sync --no-pings")


def _gui_log():
    """Without a console (the windowed GPCWindows.exe) errors would vanish: write them, Qt's warnings
    and hard crashes to %LOCALAPPDATA%\\GPCWindows\\gui.log. Returns the log (or None) and a writer."""
    if sys.platform != "win32" or (sys.stderr is not None and sys.stderr.isatty()):
        return None, lambda msg: None
    import faulthandler
    import time
    import traceback
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    os.makedirs(os.path.join(base, "GPCWindows"), exist_ok=True)
    path = os.path.join(base, "GPCWindows", "gui.log")
    try:
        if os.path.getsize(path) > 1 << 20:
            os.replace(path, path + ".1")
    except OSError:
        pass
    log = open(path, "a", encoding="utf-8", buffering=1)
    sys.stderr = log
    if sys.stdout is None:
        sys.stdout = log
    faulthandler.enable(log)                     # native crashes (Qt, WebEngine) still leave a trace

    def write(msg):
        try:
            log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{os.getpid()}] {msg}\n")
        except OSError:
            pass  # avoid recursively failing inside Qt and Python exception handlers

    def hook(kind, value, tb):
        write("uncaught exception:\n" + "".join(traceback.format_exception(kind, value, tb)))
    sys.excepthook = hook
    return log, write


def _migrate_settings():
    """First start after the rename: copy settings saved under the old ZenWindows name."""
    from PySide6.QtCore import QSettings
    new = QSettings()
    if new.allKeys():
        return
    old = QSettings("ZenWindows", "ZenWindows")
    for key in old.allKeys():
        new.setValue(key, old.value(key))
    new.sync()


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    try:
        _log, write = _gui_log()
    except OSError:
        _log, write = None, lambda msg: None
    write(f"start with {len(argv) - 1} argument(s)")
    from PySide6.QtCore import QCoreApplication, Qt, qInstallMessageHandler
    from PySide6.QtWidgets import QApplication

    if _log is not None:
        qInstallMessageHandler(lambda mode, ctx, text: write(f"qt {mode.name}: {text}"))
    from .editor import register_scheme
    register_scheme()
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(argv)
    app.setApplicationName("GPCWindows")
    app.setOrganizationName("GPCWindows")
    app.setDesktopFileName("gpcwindows")
    _migrate_settings()
    app.aboutToQuit.connect(lambda: write("quitting (event loop ending)"))
    from . import winstyle
    winstyle.init_app(app)
    from .app import MainWindow
    w = MainWindow()
    w.show()
    winstyle.style_window(w, w.theme)
    w.start([a for a in argv[1:] if not a.startswith("-")])
    rc = app.exec()
    write(f"exit rc={rc}")
    w.editor.release_web()
    return rc


if __name__ == "__main__":
    sys.exit(main())
