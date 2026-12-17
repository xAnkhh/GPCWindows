import sys

if sys.platform == "win32":
    from .win.daemon import main
else:
    from .control.daemon import main

sys.exit(main())
