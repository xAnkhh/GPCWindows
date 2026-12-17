"""Script editor (directions 8.1): Monaco in a QWebEngineView (D-028).

- One web view and one Monaco instance; each tab is a Monaco model. That keeps
  one renderer process however many files are open.
- The page is served from our own `zl://app/` scheme so Monaco's worker is
  same-origin; nothing is fetched from the network.
- The view is created the first time the editor is shown (RAM, D-028).
- Language features call EditorBridge slots; live diagnostics run the real
  compiler on a worker thread, newest version wins.
"""
from __future__ import annotations

import errno
import json
import mimetypes
import os
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import (QBuffer, QByteArray, QFile, QIODevice, QObject, QRunnable, QThreadPool, QTimer, QUrl,
                            Signal, Slot)
from PySide6.QtWidgets import QFileDialog, QMessageBox, QStackedLayout, QTabBar, QVBoxLayout, QWidget, QLabel

from . import langservice as LS
from . import theme as TH
from ..gpc.lexer import KEYWORDS, TYPE_WORDS

WEB = Path(__file__).with_name("web")
SCHEME = b"zl"
SYNC_TIMEOUT_MS = 2000           # editor page text pull; cancel the operation on timeout
SEMANTIC_SYNC_LIMIT = 400_000     # chars; bigger files get highlighting from the last analysis


def setting_int(settings, key, default, minimum, maximum):
    try:
        value = int(settings.value(key, default))
    except (TypeError, ValueError, OverflowError):
        return default
    return value if minimum <= value <= maximum else default


def register_scheme():
    """Must run before the QApplication exists."""
    from PySide6.QtWebEngineCore import QWebEngineUrlScheme
    if QWebEngineUrlScheme.schemeByName(SCHEME).name() == SCHEME:
        return
    s = QWebEngineUrlScheme(SCHEME)
    s.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    s.setFlags(QWebEngineUrlScheme.Flag.SecureScheme | QWebEngineUrlScheme.Flag.LocalAccessAllowed
               | QWebEngineUrlScheme.Flag.CorsEnabled)
    QWebEngineUrlScheme.registerScheme(s)


def _handler_class():
    from PySide6.QtWebEngineCore import QWebEngineUrlRequestJob, QWebEngineUrlSchemeHandler

    class AppSchemeHandler(QWebEngineUrlSchemeHandler):
        """Serves gpcwindows/gui/web/ (and Qt's qwebchannel.js) under zl://app/."""

        def requestStarted(self, job):
            path = job.requestUrl().path().lstrip("/")
            if path == "qwebchannel.js":
                f = QFile(":/qtwebchannel/qwebchannel.js")
                data = bytes(f.readAll()) if f.open(QIODevice.OpenModeFlag.ReadOnly) else None
            else:
                target = (WEB / path).resolve()
                ok = WEB.resolve() in target.parents and target.is_file()
                data = target.read_bytes() if ok else None
            if data is None:
                job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
                return
            mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
            if path.endswith(".ttf"):
                mime = "font/ttf"
            buf = QBuffer(job)
            buf.setData(QByteArray(data))
            buf.open(QIODevice.OpenModeFlag.ReadOnly)
            job.reply(mime.encode(), buf)

    return AppSchemeHandler


@dataclass
class Doc:
    uri: str
    path: str | None
    name: str
    saved: str = ""
    text: str = ""
    version: int = 0
    encoding: str = "utf-8"             # latin-1 when the file isn't valid UTF-8 (kept on save)

    @property
    def dirty(self) -> bool:
        return self.text != self.saved


class _AnalysisSignals(QObject):
    done = Signal(str, int, object)       # uri, version, Analysis


class _AnalysisJob(QRunnable):
    def __init__(self, uri, version, text, bits, name, signals):
        super().__init__()
        self.args = (uri, version, text, bits, name)
        self.signals = signals

    def run(self):
        uri, version, text, bits, name = self.args
        try:
            res = LS.analyze(text, bits, name)
            if len(text) > SEMANTIC_SYNC_LIMIT:
                res.semantic = LS.semantic_tokens(text, bits, res.symbols)
        except Exception as ex:           # never let a worker exception vanish
            res = LS.Analysis([{"code": "GPC5142", "severity": "error", "message": f"analysis failed: {ex!r}",
                                "hint": "", "file": name, "line": 1, "col": 1, "end_line": 1, "end_col": 1}])
        self.signals.done.emit(uri, version, res)


class EditorBridge(QObject):
    """The object Monaco sees as `bridge`. Slots return JSON strings."""
    command = Signal(str)

    def __init__(self, editor: "EditorWidget"):
        super().__init__(editor)
        self.ed = editor

    def send(self, cmd: str, **fields):
        self.command.emit(json.dumps(dict(fields, cmd=cmd)))

    @Slot(result=str)
    def init(self):
        return json.dumps({"keywords": sorted(KEYWORDS | TYPE_WORDS), "tokenTypes": LS.TOKEN_TYPES,
                           "semanticSyncLimit": SEMANTIC_SYNC_LIMIT,
                           "tokenModifiers": LS.TOKEN_MODS, "completions": LS.static_completions(),
                           "theme": TH.monaco_theme(self.ed.theme), "options": self.ed.editor_options()})

    @Slot()
    def ready(self):
        self.ed._page_ready()

    @Slot(str, int, str)
    def changed(self, uri, version, text):
        self.ed._changed(uri, version, text)

    @Slot(str, int, str, result=str)
    def semanticTokens(self, uri, version, text):
        return json.dumps(self.ed._semantic(uri, version, text))

    @Slot(str, int, result=str)
    def semanticTokensBig(self, uri, version):
        return json.dumps(self.ed._semantic(uri, version, None))

    @Slot(str, str, int, int, int, result=str)
    def hover(self, uri, text, offset, line, col):
        r = LS.hover(text, line - offset, col, self.ed.bits, self.ed._symbols(uri))
        if r:
            r["range"] = [r["range"][0] + offset, r["range"][1], r["range"][2] + offset, r["range"][3]]
        return json.dumps(r)

    @Slot(str, str, int, int, int, result=str)
    def signature(self, uri, text, offset, line, col):
        return json.dumps(LS.signature_help(text, line - offset, col, self.ed.bits, self.ed._symbols(uri)))

    @Slot(str, str, int, int, int, result=str)
    def codeActions(self, uri, text, offset, line, col):
        acts = LS.code_actions(text, line - offset, col, self.ed.bits)
        for a in acts:
            a["range"] = [a["range"][0] + offset, a["range"][1], a["range"][2] + offset, a["range"][3]]
        return json.dumps(acts)

    @Slot(str, int, int, result=str)
    def definition(self, uri, line, col):
        doc = self.ed.docs.get(uri)
        return json.dumps(LS.definition(doc.text, line, col, self.ed.bits) if doc else None)

    @Slot(int, int)
    def cursorMoved(self, line, col):
        self.ed.cursor = (line, col)
        self.ed.cursorMoved.emit(line, col)

    @Slot(str)
    def shortcut(self, name):
        self.ed.shortcut.emit(name)

    @Slot(str, str)
    def log(self, level, text):
        self.ed.message.emit(level, f"editor: {text}")


class EditorWidget(QWidget):
    currentChanged = Signal(object)          # Doc or None
    diagnosticsChanged = Signal(str, list)   # uri, diagnostics (dicts)
    documentsChanged = Signal()              # dirty flags / names
    cursorMoved = Signal(int, int)
    shortcut = Signal(str)
    message = Signal(str, str)
    pageReady = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.theme = TH.resolve()
        self.bits = 16 if str(settings.value("bits", 32)) == "16" else 32
        self.docs: dict[str, Doc] = {}
        self.analysis: dict[str, tuple[int, LS.Analysis]] = {}
        self.cursor = (1, 1)
        self._seq = 0
        self.view = None
        self.page = None
        self._released = False
        self.page_ready = False
        self._ever_ready = False
        self._queue: list = []                 # commands sent before the page was ready
        self._closing: set = set()             # uris whose close is asking/saving
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self._asig = _AnalysisSignals()
        self._asig.done.connect(self._analysis_done)
        self._pending: dict[str, tuple] = {}   # uri -> latest (version, text) not yet analyzed
        self._running: set = set()

        self.tabs = QTabBar()
        self.tabs.setObjectName("doctabs")
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.setExpanding(False)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.tabs.tabCloseRequested.connect(lambda i: self.close_tab(i))
        self.stack = QStackedLayout()
        self.placeholder = QLabel("Loading editor…")
        self.placeholder.setObjectName("muted")
        self.stack.addWidget(self.placeholder)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.tabs)
        lay.addLayout(self.stack)
        self.bridge = EditorBridge(self)

    # --- lazy web view ------------------------------------------------------------

    def showEvent(self, e):
        super().showEvent(e)
        if self.view is None:
            QTimer.singleShot(0, self, self.ensure_view)

    def ensure_view(self):
        if self.view is not None or self._released:
            return
        from PySide6.QtWebChannel import QWebChannel
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
        from PySide6.QtWebEngineWidgets import QWebEngineView
        self.profile = QWebEngineProfile(self)           # no storage name: off the record, no disk cache
        self.scheme_handler = _handler_class()(self)
        self.profile.installUrlSchemeHandler(SCHEME, self.scheme_handler)
        page = _Page(self.profile, self)
        self.channel = QWebChannel(page)
        self.channel.registerObject("bridge", self.bridge)
        page.setWebChannel(self.channel)
        self.view = QWebEngineView(self)
        self.view.setPage(page)
        self.view.setContextMenuPolicy(self.view.contextMenuPolicy())
        page.setBackgroundColor(TH.qcolor(self.theme, "ed_bg"))
        self.stack.addWidget(self.view)
        self.view.load(QUrl("zl://app/index.html"))
        self.page = page
        page.renderProcessTerminated.connect(self._renderer_gone)

    def _renderer_gone(self, status, code):
        """The editor's renderer died (OOM, GPU reset): reload the page and re-open every document from the
        Python side's copy. Up to the last 250 ms of typing (the mirror debounce) can be lost."""
        if self._released or self.view is None:
            return
        self.page_ready = False
        self.message.emit("error", f"editor page stopped ({getattr(status, 'name', status)}, code {code}); "
                                   "restoring the last mirrored text. Check your most recent edits.")
        cur = self.current()
        self._queue = [("theme", {"data": TH.monaco_theme(self.theme)}), ("options", {"options": self.editor_options()})]
        for i in range(self.tabs.count()):
            d = self.docs.get(self.tabs.tabData(i))
            if d is not None:
                d.version = 0  # new Monaco model starts at version 1
                self._queue.append(("open", {"uri": d.uri, "text": d.text, "select": False}))
                self._schedule(d.uri, d.version, d.text)       # markers + symbols again
        if cur is not None:
            self._queue.append(("select", {"uri": cur.uri}))
        QTimer.singleShot(0, self, lambda: self.view is not None and self.view.reload())

    def release_web(self):
        """Delete the view and page before their profile (Qt warns, and can crash at exit, when a
        profile goes first). Call outside the view's own event handlers; the editor is dead after."""
        if self.view is None:
            return
        import shiboken6
        self._released = True
        self.page_ready = False
        view, page, self.view, self.page = self.view, self.page, None, None
        self.stack.removeWidget(view)
        shiboken6.delete(view)
        shiboken6.delete(page)

    def _page_ready(self):
        if self._released:
            return
        self.page_ready = self._ever_ready = True
        self.stack.setCurrentWidget(self.view)
        queued, self._queue = self._queue, []
        for cmd, fields in queued:
            self.bridge.send(cmd, **fields)
        self.pageReady.emit()

    def send(self, cmd, **fields):
        if self.page_ready:
            self.bridge.send(cmd, **fields)
        else:
            self._queue.append((cmd, fields))
            self.ensure_view()

    def run_js(self, script: str, callback):
        if not self.page_ready:
            callback(None)
            return
        self.page.runJavaScript(script, 0, callback)

    # --- documents -------------------------------------------------------------------

    def editor_options(self) -> dict:
        return {"fontSize": setting_int(self.settings, "font_size", 13, 8, 32),
                "fontFamily": self.settings.value("font_family", "JetBrains Mono, Fira Code, DejaVu Sans Mono, monospace")}

    def current(self) -> Doc | None:
        i = self.tabs.currentIndex()
        return self.docs.get(self.tabs.tabData(i)) if i >= 0 else None

    def new_document(self, text: str = "", name: str | None = None, clean: bool = False) -> Doc:
        """clean=True: the text counts as saved (the starter script isn't an unsaved change)."""
        self._seq += 1
        uri = f"inmemory://zl/untitled-{self._seq}.gpc"
        # a new doc with content is dirty unless the caller says otherwise
        saved = text if (clean or text == "") else "\0unsaved"
        doc = Doc(uri, None, name or f"untitled-{self._seq}.gpc", saved=saved, text=text)
        return self._add(doc)

    def open_path(self, path: str) -> Doc | None:
        path = os.path.abspath(path)
        for d in self.docs.values():
            if d.path and self._same_path(d.path, path):
                self.tabs.setCurrentIndex(self._index(d.uri))
                return d
        try:
            with open(path, "rb") as f:
                size = os.fstat(f.fileno()).st_size
                if size > 1 << 20 and QMessageBox.question(
                        self, "Large script", "This exceeds the 1 MiB execution limit. Open for editing anyway?"
                        ) != QMessageBox.StandardButton.Yes:
                    return None
                data = f.read(size + 1)
                if len(data) != size:
                    raise OSError(errno.EBUSY, "file size changed during open. Retry")
        except OSError as ex:
            self._remove_recent(path)            # a gone file leaves Open recent (Phase 10 GUI #13)
            QMessageBox.warning(self, "Open", f"Could not open {path}:\n{ex.strerror}")
            return None
        enc = "utf-8"
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:               # keep every byte: Latin-1 maps 1:1 (Phase 10 GUI #5)
            enc, text = "latin-1", data.decode("latin-1")
            self.message.emit("warn", f"{os.path.basename(path)} is not UTF-8; opened as Latin-1 and "
                                      "it will be saved as Latin-1")
        doc = Doc(f"inmemory://zl/file-{uuid.uuid4().hex}.gpc", path, os.path.basename(path), saved=text, text=text,
                  encoding=enc)
        self._add_recent(path)
        return self._add(doc)

    def _add(self, doc: Doc) -> Doc:
        self.docs[doc.uri] = doc
        self.send("open", uri=doc.uri, text=doc.text, select=True)
        i = self.tabs.addTab(doc.name)
        self.tabs.setTabData(i, doc.uri)
        self.tabs.setTabToolTip(i, doc.path or doc.name)
        self.tabs.setCurrentIndex(i)
        self._schedule(doc.uri, 0, doc.text)
        self._refresh_titles()
        return doc

    def _index(self, uri) -> int:
        for i in range(self.tabs.count()):
            if self.tabs.tabData(i) == uri:
                return i
        return -1

    def _tab_changed(self, i):
        doc = self.current()
        if doc is not None:
            self.send("select", uri=doc.uri)
        self.currentChanged.emit(doc)

    def _refresh_titles(self):
        for i in range(self.tabs.count()):
            d = self.docs.get(self.tabs.tabData(i))
            if d:
                self.tabs.setTabText(i, ("● " if d.dirty else "") + d.name)
        self.documentsChanged.emit()

    @staticmethod
    def _same_path(a, b):
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))

    def sync(self, callback, failed=None):
        """Only commit a complete, current snapshot. Before first load Python owns all text."""
        if not self.docs or not self._ever_ready:
            callback()
            return
        done = False

        def got(res):
            nonlocal done
            if done:
                return
            done = True
            try:
                data = json.loads(res) if isinstance(res, str) else None
            except (ValueError, RecursionError):
                data = None
            if (not self.page_ready or not isinstance(data, dict) or data.keys() != self.docs.keys()
                    or any(not isinstance(v, list) or len(v) != 2 or type(v[0]) is not int
                           or v[0] < self.docs[u].version or not isinstance(v[1], str)
                           for u, v in data.items())):
                self.message.emit("error", "Editor text unavailable or changed. Operation cancelled. Please retry.")
                if failed:
                    failed()
                return
            for uri, (version, text) in data.items():
                doc = self.docs[uri]
                if doc.text != text or doc.version != version:
                    doc.text, doc.version = text, version
                    self._schedule(uri, version, text)
            self._refresh_titles()
            callback()

        QTimer.singleShot(SYNC_TIMEOUT_MS, self, lambda: got(None))
        self.run_js("zl.snapshot()", got)

    def save(self, doc: Doc | None = None, save_as=False, callback=None) -> None:
        doc = doc or self.current()
        if doc is None:
            return

        def write():
            path = doc.path
            if save_as or not path:
                start = path or os.path.join(self.script_dir(), doc.name)
                path, _ = QFileDialog.getSaveFileName(self, "Save script", start, "GPC scripts (*.gpc);;All files (*)")
                if not path:
                    if callback:
                        callback(False)
                    return
                if not os.path.splitext(path)[1]:
                    path += ".gpc"
            if (self.docs.get(doc.uri) is not doc or
                    any(d is not doc and d.path and self._same_path(d.path, path) for d in self.docs.values())):
                QMessageBox.warning(self, "Save", "This tab closed or the destination is open in another tab.")
                if callback:
                    callback(False)
                return
            try:
                self._write_file(path, doc)
            except (OSError, UnicodeEncodeError) as ex:
                msg = ex.strerror if isinstance(ex, OSError) else str(ex)
                QMessageBox.warning(self, "Save", f"Could not save {path}:\n{msg}")
                if callback:
                    callback(False)
                return
            if doc.path != path:
                self._rename(doc, path)
            doc.saved = doc.text
            self._add_recent(path)
            self._refresh_titles()
            self.message.emit("info", f"saved {path}")
            if callback:
                callback(True)
        self.sync(write, lambda: callback and callback(False))

    def save_all(self, callback=None) -> None:
        """Save every changed script in turn; stops at the first one that fails or is cancelled."""
        def chain(docs):
            if not docs:
                if callback:
                    callback(True)
                return
            self.save(docs[0], callback=lambda ok: chain(docs[1:]) if ok else (callback and callback(False)))
        self.sync(lambda: chain(self.dirty_docs()), lambda: callback and callback(False))

    def _rename(self, doc: Doc, path: str):
        """Save-as of a new file: the model keeps its URI; only the name/path change."""
        doc.path = os.path.abspath(path)
        doc.name = os.path.basename(path)
        i = self._index(doc.uri)
        self.tabs.setTabToolTip(i, doc.path)
        self._schedule(doc.uri, doc.version, doc.text)

    def close_tab(self, i: int, callback=None):
        uri = self.tabs.tabData(i)
        doc = self.docs.get(uri)
        if doc is None or uri in self._closing:        # a second Ctrl+W while the first one still asks
            return
        self._closing.add(uri)

        def finish(ok):
            self._closing.discard(uri)
            if callback:
                callback(ok)

        def decide():
            if doc.dirty:
                b = QMessageBox.question(self, "Unsaved changes", f"Save changes to {doc.name}?",
                                         QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                                         | QMessageBox.StandardButton.Cancel)
                if b == QMessageBox.StandardButton.Cancel:
                    finish(False)
                    return
                if b == QMessageBox.StandardButton.Save:
                    self.save(doc, callback=lambda ok: (ok and self._drop(doc), finish(ok)))
                    return
            self._drop(doc)
            finish(True)
        self.sync(decide, lambda: finish(False))

    def _drop(self, doc: Doc):
        i = self._index(doc.uri)
        if i >= 0:
            self.tabs.removeTab(i)
        self.docs.pop(doc.uri, None)
        self.analysis.pop(doc.uri, None)
        self.send("close", uri=doc.uri)
        self.diagnosticsChanged.emit(doc.uri, [])
        self._refresh_titles()

    def open_paths(self) -> list:
        """Paths of the open documents that are files, in tab order (untitled ones have none)."""
        out = []
        for i in range(self.tabs.count()):
            d = self.docs.get(self.tabs.tabData(i))
            if d is not None and d.path:
                out.append(d.path)
        return out

    def dirty_docs(self) -> list:
        return [d for d in self.docs.values() if d.dirty]

    def script_dir(self) -> str:
        d = self.settings.value("script_dir", "") or os.path.expanduser("~/Documents/GPCWindows")
        return d

    def _write_file(self, path: str, doc: Doc):
        """Write atomically without changing what the path is (Phase 10 GUI #9): through a symlink
        to its target, keeping the file's permission bits; a read-only file is not overwritten."""
        real = os.path.realpath(path)
        st = None
        try:
            st = os.stat(real)
        except FileNotFoundError:
            pass
        if st is not None and not os.access(real, os.W_OK):
            raise PermissionError(errno.EACCES, "the file is read-only", real)
        data = doc.text.encode(doc.encoding)     # a Latin-1 doc with a new non-Latin-1 char fails here
        if doc.path and self._same_path(doc.path, path):
            # Compare the bytes originally loaded, including encoding and line endings.
            with open(real, "rb") as source:
                expected = doc.saved.encode(doc.encoding)
                if source.read(len(expected) + 1) != expected:
                    raise OSError(errno.EBUSY, "file changed on disk. Use Save As to keep both versions")
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(real), suffix=".zl-tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            if st is not None:
                os.chmod(tmp, st.st_mode & 0o7777)   # O_CREAT's mode is masked by umask
            os.replace(tmp, real)                # never leave a half-written script
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _remove_recent(self, path):
        rec = [p for p in (self.settings.value("recent", [], type=list) or []) if p != path]
        self.settings.setValue("recent", rec)

    def _add_recent(self, path):
        rec = [p for p in (self.settings.value("recent", [], type=list) or []) if p != path]
        self.settings.setValue("recent", ([path] + rec)[:10])

    # --- text operations ---------------------------------------------------------------------

    def insert(self, text: str, snippet=False):
        if self.current() is None:
            self.new_document()
        self.send("insert", text=text, snippet=snippet)

    def reveal(self, line: int, col: int = 1, uri: str | None = None):
        if uri and uri in self.docs:
            self.tabs.setCurrentIndex(self._index(uri))
        self.send("reveal", uri=uri, line=line, col=col)

    def replace_all(self, doc: Doc, text: str, expect: str | None = None):
        """expect: only replace if the model still holds exactly this text."""
        self.send("replaceAll", uri=doc.uri, text=text, expect=expect)

    def cycle_tab(self, step: int):
        n = self.tabs.count()
        if n > 1:
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + step) % n)

    def focus_editor(self):
        if self.view is not None:
            self.view.setFocus()
        self.send("focus")

    def action(self, action_id: str):
        self.send("action", id=action_id)

    def set_theme(self, t: dict):
        self.theme = t
        self.send("theme", data=TH.monaco_theme(t))
        if self.view is not None:
            self.page.setBackgroundColor(TH.qcolor(t, "ed_bg"))

    def set_bits(self, bits: int):
        self.bits = bits
        self.analysis.clear()
        for d in self.docs.values():
            self._schedule(d.uri, d.version, d.text)
        self.send("semanticChanged")

    def apply_options(self):
        self.send("options", options=self.editor_options())

    # --- live analysis -------------------------------------------------------------------------

    def _changed(self, uri, version, text):
        doc = self.docs.get(uri)
        if doc is None or version < doc.version:
            return
        doc.text, doc.version = text, version
        self._refresh_titles()
        self._schedule(uri, version, text)

    def _schedule(self, uri, version, text):
        self._pending[uri] = (version, text)
        self._kick(uri)

    def _kick(self, uri):
        if uri in self._running or uri not in self._pending:
            return
        version, text = self._pending.pop(uri)
        doc = self.docs.get(uri)
        if doc is None:
            return
        self._running.add(uri)
        self.pool.start(_AnalysisJob(uri, version, text, self.bits, doc.path or doc.name, self._asig))

    def _analysis_done(self, uri, version, res):
        self._running.discard(uri)
        if uri in self.docs and uri not in self._pending and self.docs[uri].version == version:
            self.analysis[uri] = (version, res)
            self.send("markers", uri=uri, markers=LS.markers(res.diagnostics))
            self.send("symbols", uri=uri, items=LS.user_completions(res.symbols))
            self.diagnosticsChanged.emit(uri, res.diagnostics)
            if len(self.docs[uri].text) > SEMANTIC_SYNC_LIMIT:
                self.send("semanticChanged")
        self._kick(uri)

    def _symbols(self, uri):
        a = self.analysis.get(uri)
        return a[1].symbols if a else None

    def _semantic(self, uri, version, text):
        doc = self.docs.get(uri)
        if doc is None:
            return None
        if text is None:
            # Giant script (semanticTokensBig, no text): tokens come from the worker's analysis of exactly
            # this version; until it lands, none (analysis done → semanticChanged → asked again).
            a = self.analysis.get(uri)
            return a[1].semantic if a is not None and a[0] == version else None
        if version >= doc.version:
            doc.text, doc.version = text, version
        return LS.semantic_tokens(text, self.bits)


class _Page:
    """QWebEnginePage factory that routes console messages to the log."""

    def __new__(cls, profile, editor):
        from PySide6.QtWebEngineCore import QWebEnginePage

        class Page(QWebEnginePage):
            def javaScriptConsoleMessage(self, level, message, line, source):
                lvl = {0: "info", 1: "warn", 2: "error"}.get(int(level.value) if hasattr(level, "value") else int(level),
                                                              "info")
                if lvl != "info":
                    editor.message.emit(lvl, f"editor js: {message} ({source}:{line})")
        return Page(profile, editor)
