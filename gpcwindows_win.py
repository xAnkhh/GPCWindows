"""Windows entry point (PyInstaller builds this into GPCWindows.exe).

    GPCWindows.exe            the GUI (starts the daemon itself)
    GPCWindows.exe --daemon   the headless daemon (the GUI launches this)
"""
import sys


def main():
    if "--daemon" in sys.argv:
        sys.argv.remove("--daemon")
        from gpcwindowsd.win.daemon import main as daemon_main
        return daemon_main(sys.argv[1:])
    from gpcwindows.gui.__main__ import main as gui_main
    return gui_main()


if __name__ == "__main__":
    sys.exit(main())
