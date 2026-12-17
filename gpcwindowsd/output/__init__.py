"""Virtual output devices (directions.md 4.3).

The output type is a GUI setting (4.3.3). get_console() returns the PIO_*
constant of the selected type unless the GUI's "Report console as" override
is set (docs/spec/emulator-behavior-proposals.md §1). output_protocol()
never switches the device at runtime (AF-12).
"""
OWN_PHYS = "gpcwindows/"      # same as devices.discovery.OWN_PHYS_PREFIX (that module needs evdev)

XBOX360 = "xbox360"
DS4 = "ds4"
DUALSENSE = "dualsense"
KINDS = (XBOX360, DS4, DUALSENSE)
DEFAULT = XBOX360

# PIO_* values from docs/IDENTIFIERS.json.
PIO_XB360, PIO_PS4, PIO_PS5 = 2, 4, 7
CONSOLE_PIO = {XBOX360: PIO_XB360, DS4: PIO_PS4, DUALSENSE: PIO_PS5}

# Types that need /dev/uhid (root-only until install.sh adds a udev rule, and
# the uhid module must be loaded).
NEEDS_UHID = (DS4, DUALSENSE)


def get_console(kind, override=None):
    return override if override is not None else CONSOLE_PIO[kind]


def create(kind, slot=0):
    """Create the virtual device for `kind`. Raises OSError if the device
    node can't be opened (the GUI then offers the Xbox 360 default)."""
    if kind == XBOX360:
        from .xbox360 import Xbox360Output
        return Xbox360Output(slot)
    if kind in (DS4, DUALSENSE):
        from .playstation import PlayStationOutput
        return PlayStationOutput(kind, slot)
    raise ValueError(f"unknown output type {kind!r}")
