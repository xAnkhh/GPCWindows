"""Stage only the pinned downloads verified by Inno Setup, without running setup.py."""
from pathlib import Path
from tarfile import open as open_tar
from zipfile import ZipFile


def prepare(folder: Path):
    runtime = folder / "runtime"
    for name in ("shiboken6", "PySide6_Essentials", "PySide6_Addons", "PySide6_WebEngine",
                 "PySide6_Pdf", "PySide6"):
        with ZipFile(folder / (name + ".zip")) as archive:
            archive.extractall(runtime)
    with open_tar(folder / "vgamepad.tar.gz", "r:gz") as archive:
        for member in archive:
            if not member.isfile():
                continue
            rel = Path(member.name).relative_to("vgamepad-0.1.0")
            if rel == Path("LICENSE"):
                rel = Path("vgamepad/LICENSE")
            elif not (rel.parts[0] == "vgamepad" and
                      (rel.suffix == ".py" or rel == Path("vgamepad/win/vigem/client/x64/ViGEmClient.dll"))):
                continue
            if ".." in rel.parts:
                raise ValueError("invalid package path")
            target = runtime / rel
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(archive.extractfile(member).read())
    for file in ("pythonw.exe", "PySide6/QtWebEngineProcess.exe", "PySide6/QtWebEngineWidgets.pyd",
                 "vgamepad/win/vigem/client/x64/ViGEmClient.dll", "vgamepad/LICENSE"):
        if not (runtime / file).is_file():
            raise FileNotFoundError(file)


if __name__ == "__main__":
    prepare(Path(__file__).resolve().parent)
