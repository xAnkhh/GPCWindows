# Third-party notices

The MIT license in this repository covers original GPCWindows contributions. It does not change upstream licenses, trademarks or rights in external documentation.

## Included in the source and installer

- The Monaco editor bundle is from Microsoft. Keep its [MIT license](gpcwindows/gui/web/monaco/LICENSE) and [third-party notices](gpcwindows/gui/web/monaco/ThirdPartyNotices.txt) with the files.
- The bundled codicon.ttf uses [Microsoft Codicons](https://github.com/microsoft/vscode-codicons), © Microsoft Corporation, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The font is included as supplied with the editor bundle, without further edits in this release.

## Runtime components downloaded during setup

The public installer contains application source and assets. It fetches separate Windows runtime archives directly from Python.org and PyPI. Their exact URLs and SHA-256 hashes are in packaging/windows/downloads.iss.

- [CPython](https://www.python.org/downloads/release/python-31411/) uses the [PSF license and included notices](https://docs.python.org/3/license.html).
- [Qt for Python](https://doc.qt.io/qtforpython-6/licenses.html), including PySide6 and shiboken6, is used with dynamically loaded libraries under LGPLv3 where offered. See [LGPLv3](https://www.gnu.org/licenses/lgpl-3.0.html), [GPLv3](https://www.gnu.org/licenses/gpl-3.0.html), [Qt sources](https://download.qt.io/archive/qt/), [Qt for Python sources](https://download.qt.io/official_releases/QtForPython/), and [Qt WebEngine licensing](https://doc.qt.io/qt-6/qtwebengine-licensing.html). The installation allows replacing compatible libraries. Nothing here restricts modification or reverse engineering for debugging such changes.
- [vgamepad](https://github.com/yannbouteiller/vgamepad) is MIT licensed. Setup extracts its Python modules, license and Windows x64 [ViGEmClient](https://github.com/nefarius/ViGEmClient) library. The client has its own [license](https://github.com/nefarius/ViGEmClient/blob/master/LICENSE).
- [ViGEmBus](https://github.com/nefarius/ViGEmBus) is an optional, separately installed kernel driver under the [BSD 3-Clause license](https://github.com/nefarius/ViGEmBus/blob/master/LICENSE). The project is archived. Setup does not run its MSI or change drivers.
- The installer is built using [Inno Setup](https://jrsoftware.org/isinfo.php) under its [license](https://jrsoftware.org/files/is/license.txt).

If you redistribute an offline bundle, review the actual binaries, corresponding source and notice obligations for every component separately.

## Compatibility

GPCWindows implements controller scripting independently. Compatibility names, numeric values, signatures and diagnostic identifiers refer to the [GPC documentation](https://guide.cronus.support/gpc/) and [GPC Script Guide](https://guide.cronuszen.com/gpcscripting/gpc-script-guide/). The upstream documentation and its example collection are not included. All product names belong to their respective owners. No endorsement is implied.
