# GPCWindows

[![Download Here](docs/download.svg)](https://github.com/xAnkhh/GPCWindows/releases/download/v0.3.0-beta.1/GPCWindows-Setup-0.3.0-beta.1.exe "Download GPCWindows for Windows x64")

Windows x64 | 0.3.0 Beta 1 | 3.86 MB web installer

A free, open-source GPC editor and controller runtime for Windows x64. Write and check scripts, watch controller input and output, record inputs, and run scripts through a virtual Xbox 360 controller.

**[Release notes and checksum](https://github.com/xAnkhh/GPCWindows/releases/tag/v0.3.0-beta.1)** · [Report a problem](https://github.com/xAnkhh/GPCWindows/issues/new) · [MIT license](LICENSE)

## Install

1. Click **Download Here** above to get the setup EXE. Compare its SHA-256 against the published checksum using PowerShell `Get-FileHash .\GPCWindows-Setup-0.3.0-beta.1.exe`. The beta is unsigned. Do not disable Windows security protections.
2. Close older copies of GPCWindows and save your scripts. Run setup under your normal Windows account. It downloads about 275 MB from Python.org and PyPI and checks each archive. Allow 2 GB of free disk space. No separate Python installation is required.
3. Virtual output requires [ViGEmBus](https://github.com/nefarius/ViGEmBus/releases/tag/v1.22.0). If missing, review and install it separately from its publisher. The driver is archived and may require administrator approval and a restart. The editor can be used without controller output.
4. Launch **GPCWindows Beta** from Start. Keep your scripts outside the installation folder. This beta installs separately from older builds but shares preferences. Only run one version at a time.

## First test

Close your game. Open the startup guide, then connect an XInput controller. Check the input monitor before testing output. The virtual pad needs the first XInput slot for games that read only the first controller.

Try this in a new tab. It displays the A button on trace 1.

```c
main {
    set_val(TRACE_1, get_val(XB1_A));
}
```

Press **F5** to run and **Shift+F5** to stop while the app has focus. Use **F9** to select a device. The app can reopen the previous session and load the last script automatically. Change this in the Script menu. Review scripts before running them.

## Limits and troubleshooting

- Windows x64, XInput input and virtual Xbox 360 output. No native DualSense or DualShock input. Physical and virtual controllers can both be visible. For duplicate input, close other remapping software and check the game’s selected device.
- If output is missing, close the game, check the driver, start GPCWindows before connecting the physical controller, then reopen the game. Stop and reselect the device after a driver failure.
- Script execution is limited to 1 MiB. This is a software implementation. Timing, unsupported hardware functions and behavior may differ from a physical device.
- Use only where controller automation is allowed. No game or anti-cheat approval is claimed. Check game and server rules, including for private sessions.
- For feedback include your Windows version, app version, controller, connection type, and the smallest steps that reproduce the issue. Logs are in `%LOCALAPPDATA%\GPCWindows`. Remove personal paths, names and scripts before sharing excerpts. Never post daemon.json.
- Uninstall GPCWindows Beta through Windows Settings. The separate driver, user scripts and preferences are not removed by the app uninstaller.

## Development

Use a clean Windows x64 checkout with Python 3.14 and a virtual environment. Install the packages in `requirements-dev.txt` and run `python -m pytest -q`. Tests use simulated hardware, a real loopback connection and an offscreen Qt editor. The upstream vgamepad source package may prompt to install a driver during pip installation. Use a disposable environment for driver testing.

Run `python -m gpcwindows.gui` from the repository root. Build the web installer using Inno Setup 6.7 or later and `packaging\windows\build_installer.bat`. Output goes to `dist\installer`. The build uses checked-in artwork and pinned runtime URLs. Build from a clean checkout to avoid packaging local files.

See [third-party notices](THIRD_PARTY_NOTICES.md) for dependencies and licensing. GPCWindows is an independent project.
