"""
Unit tests for Typer.py (main window and application scaffolding).

These tests build a minimal PyQt6 environment and stub external dependencies
(`tools.*`, `UI.*`) so the Typer main window can be instantiated and its
core methods exercised without launching the full application runtime.
"""
from __future__ import annotations

import importlib
import os
import sqlite3
import sys
import types

import pytest


pytest.importorskip("PyQt6")

from PyQt6.QtCore import QEvent, QObject, QPointF, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QCloseEvent, QFont, QIcon, QKeyEvent, QTextCursor, QTextListFormat
from PyQt6.QtWidgets import (
    QApplication,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStatusBar,
    QTextEdit,
    QWidget,
)


@pytest.fixture(scope="session")
def qapp():
    """Provide a QApplication instance for Qt-related tests."""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _StubShortcut(QAction):
    """Simple QAction wrapper that exposes a register() helper like the real shortcuts."""

    def __init__(self, name: str):
        super().__init__(name)
        self._shortcut = None
        self.hint = name

    def register(self, parent: QWidget, callback):
        """Attach callback to the action and parent it for lifetime management."""
        self.setParent(parent)
        self.triggered.connect(callback)


class _StubSignal(QObject):
    """Helper that provides a single `fired` signal for simple stubs."""

    fired = pyqtSignal()


class _StubG:
    """Minimal stub for tools.G used by Typer.py."""

    __ver__ = "0.0.0-test"
    __app__ = "Typer"
    __ext__ = "786"
    __additional_fonts__ = ["StubFont"]

    audio_input_devices_names = ["default"]
    audio_input_devices = {"default": {"sample": 48000}}

    class _MaxScreenSize:
        width = 1920
        height = 1080

    MAX_SCREEN_SIZE = _MaxScreenSize()

    def __init__(self):
        self.SHORTCUT = {name: _StubShortcut(name) for name in _shortcut_names()}

    def tr(self, key, **kwargs):
        """Return the translation key with optional parameters rendered."""
        if not kwargs:
            return key
        payload = ", ".join(f"{k}={v}" for k, v in kwargs.items())
        return f"{key} ({payload})"

    def get_font(self, *args, **kwargs):
        """Return a basic QFont instance."""
        return QFont()

    def icon(self, _name, _action=""):
        """Return a placeholder icon."""
        return QIcon()

    def warning(self, _msg):
        return None

    def error_exception(self, _exc, _tb):
        return None

    def exception(self, _exc):
        return None

    def rsc(self, name):
        """Return a fake resource path."""
        return name

    def rsc_path(self, name):
        return name

    def SQLConnection(self, _name):
        """Provide a sqlite connection context manager."""
        class _Result:
            """Minimal query result wrapper with next()/value()."""

            def __init__(self, rows, columns):
                self._rows = list(rows)
                self._columns = list(columns)
                self._index = -1

            def next(self):
                self._index += 1
                return self._index < len(self._rows)

            def value(self, idx):
                if 0 <= self._index < len(self._rows):
                    if isinstance(idx, str):
                        if idx in self._columns:
                            idx = self._columns.index(idx)
                        else:
                            return None
                    return self._rows[self._index][idx]
                return None

        class _DB:
            """DB wrapper that mimics QSqlDatabase.exec()."""

            def __init__(self):
                self._conn = sqlite3.connect(":memory:")
                self._conn.execute(
                    "CREATE TABLE surats ("
                    "\"Order\" INTEGER, "
                    "\"Name\" TEXT, "
                    "\"Arabic\" TEXT, "
                    "\"Revelation\" INTEGER, "
                    "\"Place\" TEXT)"
                )
                self._conn.execute("CREATE TABLE pages (surat INTEGER, verse INTEGER, page INTEGER)")
                self._conn.execute(
                    "CREATE TABLE quran ("
                    "surat INTEGER, "
                    "verse INTEGER, "
                    "ayat TEXT)"
                )
                self._conn.execute(
                    "INSERT INTO surats VALUES (1, 'Stub', 'StubAr', 1, 'Mecca')"
                )
                self._conn.execute("INSERT INTO pages VALUES (1, 1, 0)")
                self._conn.execute("INSERT INTO quran VALUES (1, 1, 'StubAyat')")

            def exec(self, query):
                cur = self._conn.cursor()
                cur.execute(query)
                rows = cur.fetchall()
                columns = [col[0] for col in (cur.description or [])]
                return _Result(rows, columns)

            def close(self):
                self._conn.close()

        class _Conn:
            def __enter__(self_inner):
                self_inner.conn = _DB()
                return self_inner.conn

            def __exit__(self_inner, exc_type, exc, tb):
                self_inner.conn.close()
                return False

        return _Conn()

    def log(self, fn):
        """Decorator that returns the original function unchanged."""
        def wrapper(*args, **kwargs):
            return fn(*args, **kwargs)
        return wrapper

    def debug(self, fn):
        """Decorator that returns the original function unchanged."""
        def wrapper(*args, **kwargs):
            return fn(*args, **kwargs)
        return wrapper


class _StubSpell(QObject):
    """Spell checker stub with a finished signal."""

    finished = pyqtSignal()

    def build(self):
        self.finished.emit()


class _StubT:
    """Minimal stub for tools.T used by Typer.py."""

    class Regex:
        @staticmethod
        def update():
            return None

    class QOperator:
        class ApplyDefault:
            @staticmethod
            def DocumentStyleSheet():
                return "p { margin: 0; }"

    class HTML:
        @staticmethod
        def extractTextFragment(html):
            return html

    class Arabic:
        @staticmethod
        def clean(text):
            return text

    SPELL = _StubSpell()


class _StubAudioWorker(QObject):
    """Audio worker stub used by TyperWIN."""

    audio_pike = pyqtSignal(int)
    progress = pyqtSignal(int)
    finished = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.filename = ""
        self.started = False
        self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True
        self.finished.emit()


class _StubAudioConverter:
    """Audio converter runnable stub."""

    def __init__(self, _filename):
        self.filename = _filename

    def run(self):
        return None


class _StubAudio:
    """Stub module for tools.Audio."""

    AudioWorker = _StubAudioWorker
    AudioConverter = _StubAudioConverter


class _StubViewerDoc:
    """Document stub for PDF viewer."""

    page_count = 10

    def close(self):
        return None


class _StubViewer(QWidget):
    """Minimal PDF viewer stub."""

    documentLoaded = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current_page = 0
        self.doc = _StubViewerDoc()

    def load_doc(self):
        self.documentLoaded.emit()

    def load_page(self, page=None):
        if page is not None:
            self.current_page = page


class _StubViewerFrame(QWidget):
    """Viewer frame stub used to host the PDF viewer."""

    def __init__(self, viewer, _topics, parent=None):
        super().__init__(parent)
        self.viewer = viewer
        self.docked = True


class _StubPDF(types.ModuleType):
    """Stub module for tools.PDF."""

    def __init__(self):
        super().__init__("tools.PDF")
        self.Viewer = _StubViewer
        self.ViewerFrame = _StubViewerFrame


class _StubBook(dict):
    """Book container stub that mimics the real book API."""

    class Page:
        def __init__(self, content="", cursor=0):
            self.content = content
            self.cursor = cursor

        @property
        def body(self):
            return self.content

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._modified = set()
        self._saved = []

    def setModified(self, page):
        self._modified.add(page)

    def savePage(self, page):
        self._saved.append(page)

    def saveAllPage(self):
        self._saved.extend(list(self.keys()))

    def removePage(self, page):
        self.pop(page, None)

    def maxPageNumber(self):
        return max(self.keys()) if self else 0

    def update(self, book):
        """Update pages while preserving Page objects for string payloads."""
        for key, value in dict(book).items():
            if isinstance(value, str):
                value = _StubBook.Page(value, 0)
            self[key] = value


class _StubBookMap:
    """Book map stub with an active flag."""

    def __init__(self, active=True):
        self.active = active


class _StubTopicsBar(QWidget):
    """Topics bar stub with a dialog placeholder."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.topic_dialog = types.SimpleNamespace(propagateFont=lambda: None)

    def propagateFont(self):
        return None

    def changePage(self, _page):
        return None


class _StubSummary(QWidget):
    """Summary widget stub with a clicked signal."""

    clicked = pyqtSignal(int)

    def build(self, _doc):
        return None

    def updateSummaryHighLight(self):
        return None


class _StubStatusBar(QStatusBar):
    """Status bar stub exposing the methods invoked by TyperWIN."""

    def __init__(self):
        super().__init__()
        self.last_status = None
        self.saved_state = None
        self.record_state = None
        self.record_volume = types.SimpleNamespace(setValue=lambda _val: None)

    def updateStatus(self, _val, msg=""):
        self.last_status = msg

    def updateSavedState(self, state):
        self.saved_state = state

    def updatePage(self, _page):
        return None

    def loadingState(self, _state):
        return None

    def setConnection(self, _name):
        return None

    def setRecordingState(self, state):
        self.record_state = state

    def updateRecording(self, _value):
        return None

    def propagateFont(self):
        return None


class _StubToolbar(QWidget):
    """Toolbar stub with button registry."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.buttons = {name: QPushButton(name) for name in _toolbar_button_names()}
        self.size = None

    def applySize(self, size):
        self.size = size


class _StubTextToolbar(_StubToolbar):
    """Text toolbar stub (same behavior as main toolbar)."""


class _StubBreadCrumbs(QWidget):
    """Breadcrumbs stub used by TyperWIN."""

    def updatePage(self, _page):
        return None


class _StubSplashScreen(QWidget):
    """Splash screen stub that records progress calls."""

    def __init__(self, parent=None, title=""):
        super().__init__(parent)
        self.title = title
        self.progress_updates = []

    def progress(self, value, _msg):
        self.progress_updates.append(value)

    def propagateFont(self):
        return None


class _StubTyper(QTextEdit):
    """Lightweight editor stub exposing Typer API surface."""

    contentEdited = pyqtSignal()
    contentChanged = pyqtSignal()
    blockSelectionChanged = pyqtSignal()

    def __init__(self, parent=None, book=None):
        super().__init__(parent)
        self._book = book
        self.W_syntaxHighlighter = types.SimpleNamespace(rehighlight=lambda: None)
        self.grammar_manager = types.SimpleNamespace(apply_settings=lambda: None)

    def initFormatting(self):
        return None

    def applyStyle(self, getter, setter):
        """Call style getter/setter to simulate formatting hooks."""
        dummy = types.SimpleNamespace(
            bold=lambda: False,
            italic=lambda: False,
            underline=lambda: False,
            strikeOut=lambda: False,
            setBold=lambda *_args: None,
            setItalic=lambda *_args: None,
            setUnderline=lambda *_args: None,
            setStrikeOut=lambda *_args: None,
        )
        try:
            getter(dummy)
        except TypeError:
            getter()
        target = setter(dummy)
        if callable(target):
            target(True)

    def applyOverallBlock(self, callback):
        callback(self.textCursor())

    def clearFormatting(self):
        return None

    def applyAlignment(self, _alignment):
        return None

    def offsetIndent(self, _direction, _block=None):
        return None

    def applyListStyle(self, _style):
        return None

    def zoom(self, _direction):
        return None

    def zoom_to(self, _value):
        return None

    def toggleFormat(self, *_args, **_kwargs):
        return None

    def insertNote(self):
        self.insertPlainText("[note]")
        self.contentEdited.emit()

    def insertAyat(self, *_args, **_kwargs):
        self.insertPlainText("[ayat]")

    def insertBookSource(self, *_args):
        self.insertPlainText("[book]")

    def insertBookReference(self, *_args):
        self.insertPlainText("[ref]")

    def enableAudioMap(self):
        return None

    def disableAudioMap(self):
        return None

    def graphAudioMap(self):
        return None

    def solveAudioMap(self):
        return None

    def alter(self, *_args, **_kwargs):
        return None

    def loadPage(self, page):
        """Load a page from the stub book into the editor."""
        if self._book and page in self._book:
            self.setHtml(self._book[page].content)


class _StubEditor(types.ModuleType):
    """Stub module for UI.Editor."""

    def __init__(self, book):
        super().__init__("UI.Editor")
        self.Typer = lambda parent=None: _StubTyper(parent, book=book)


class _StubQuranQuote(QObject):
    """Minimal Quran quote stub with signals."""

    result_insert = pyqtSignal(int, list)
    result_reference = pyqtSignal(int, int)
    result_goto = pyqtSignal(int, int)

    def __init__(self, _parent=None):
        super().__init__()
        self.inited = False

    def init_db(self, _db):
        self.inited = True

    def show(self):
        return None

    def query(self, _cmd):
        return (0, ["stub"])

    def propagateFont(self):
        return None


class _StubQuranSearch(QObject):
    """Minimal Quran search stub with signals."""

    result_insert = pyqtSignal(int, int)
    result_reference = pyqtSignal(int, int)
    result_goto = pyqtSignal(int, int)

    def __init__(self, _parent=None):
        super().__init__()

    def show(self):
        return None

    def propagateFont(self):
        return None


class _StubQuranWorker(types.ModuleType):
    """Stub module for UI.QuranWorker."""

    def __init__(self):
        super().__init__("UI.QuranWorker")
        self.QuranQuote = _StubQuranQuote
        self.QuranSearch = _StubQuranSearch


class _StubHadithSearch(QWidget):
    """Stub Hadith search dialog."""

    goto = pyqtSignal(int)
    result_click = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.search_field = QLineEdit()
        self.available = True

    def searchResults(self):
        return None

    def show(self):
        return None

    def propagateFont(self):
        return None


class _StubHadithWorker(types.ModuleType):
    """Stub module for UI.HadithWorker."""

    def __init__(self):
        super().__init__("UI.HadithWorker")
        self.HadithSearch = _StubHadithSearch


class _StubDialogBase(QWidget):
    """Base dialog stub with a propagateFont helper."""

    def __init__(self, *args, **_kwargs):
        parent = args[0] if args and isinstance(args[0], QWidget) else None
        super().__init__(parent)

    def propagateFont(self):
        return None


class _StubGlobalSearch(_StubDialogBase):
    """GlobalSearch stub exposing a bookUpdated signal."""

    bookUpdated = pyqtSignal(dict, int)


class _StubJumper(_StubDialogBase):
    """Jumper stub with result signals."""

    result_insert = pyqtSignal(object)
    result_ref = pyqtSignal(object)


class _StubTahsinDialog(_StubDialogBase):
    """Tahsin dialog stub with signals and refresh behavior."""

    blockUpdated = pyqtSignal(int, int, int, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.refreshing = False
        self.doc = None

    def refresh(self):
        return None

    def cursorChanged(self, *_args, **_kwargs):
        return None


class _StubGeminiProgressDialog(_StubDialogBase):
    """Gemini progress dialog stub used in AI generation flows."""

    cancelRequested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.last_progress = None
        self.last_snippet = None
        self.done = False

    def reset(self, _total):
        self.done = False

    def updateProgress(self, completed, total, snippet):
        self.last_progress = (completed, total)
        self.last_snippet = snippet

    def markDone(self):
        self.done = True


class _StubExporter(_StubDialogBase):
    """Exporter stub providing a PDF_exporter with a progress signal."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings = {}
        class _ExporterSignals(QObject):
            progress = pyqtSignal(int)
        self.PDF_exporter = _ExporterSignals()


class _StubDialogs(types.ModuleType):
    """Stub module for UI.Dialogs."""

    def __init__(self):
        super().__init__("UI.Dialogs")
        class _StubNavigator(_StubDialogBase):
            def buildMap(self):
                return None

        class _StubLexiconView(_StubDialogBase):
            def search(self, _text):
                return None

        self.Settings = _StubDialogBase
        self.Navigator = _StubNavigator
        self.GlobalSearch = _StubGlobalSearch
        self.Exporter = _StubExporter
        self.Jumper = _StubJumper
        self.LexiconView = _StubLexiconView
        self.TahsinDialog = _StubTahsinDialog
        self.TahsinMemory = types.SimpleNamespace(clear=lambda: None)
        self.GeminiProgressDialog = _StubGeminiProgressDialog


class _StubComponents(types.ModuleType):
    """Stub module for UI.Components."""

    def __init__(self):
        super().__init__("UI.Components")
        self.StatusBar = _StubStatusBar
        self.Summary = _StubSummary
        self.MainToolbar = _StubToolbar
        self.SplashScreen = _StubSplashScreen
        self.TextToolbar = _StubTextToolbar
        self.TopicsBar = _StubTopicsBar
        self.BreadCrumbs = _StubBreadCrumbs


class _StubPool(QObject):
    """Thread pool stub that runs runnables immediately."""

    state = pyqtSignal(int)

    def start(self, runnable, **_kwargs):
        if hasattr(runnable, "run"):
            runnable.run()

    def clear(self):
        return None

    def waitForDone(self):
        return None


class _StubGlobal(QObject):
    """Global settings stub with signals and defaults."""

    loaded = pyqtSignal()
    step = pyqtSignal(int, str)

    def __init__(self):
        super().__init__()
        self.default_path = os.getcwd()
        self.toolbar = True
        self.text_toolbar = True
        self.audio_input_device = "default"
        self.auto_load = False
        self.last_file = ""
        self.defaults = {"font_size": 12}
        self.AUDIOMAP = types.SimpleNamespace(run=lambda: None)
        self.QURAN = types.SimpleNamespace(available=True)
        self.LEXICON = types.SimpleNamespace(available=True)

    def loadSettings(self):
        self.loaded.emit()

    def saveSetting(self, _key):
        return None


class _StubLocal(QObject):
    """Local settings stub exposing book state and signals."""

    step = pyqtSignal(int, str)
    pageChanged = pyqtSignal(int)

    def __init__(self):
        super().__init__()
        self._page = 0
        self.filename = ""
        self.db = False
        self.PDF = ""
        self.pdf_name = ""
        self.connected = False
        self.viewer_external = False
        self.viewer_geometry = (0, 0, 300, 300)
        self.geometry = (10, 10, 800, 600)
        self.maximized = False
        self.summary = False
        self.viewer = False
        self.position = 0
        self.audio_map = False
        self._modified = False
        self.BOOK = _StubBook({0: _StubBook.Page("<p>stub</p>", 0)})
        self.BOOKMAP = _StubBookMap(active=True)

    @property
    def page(self):
        return self._page

    @page.setter
    def page(self, value):
        self._page = value
        self.pageChanged.emit(value)

    def loadSettings(self, filename):
        self.filename = filename
        self.db = True
        self.connected = True

    def createSettings(self, filename):
        self.filename = filename
        self.db = True
        self.connected = True

    def saveAllSettings(self):
        return None

    def saveVisualSettings(self):
        return None

    def saveSetting(self, _key):
        return None

    def backup(self):
        return None

    def digestPDF(self, filename):
        self.PDF = filename
        self.pdf_name = os.path.basename(filename)

    def setModifiedFlag(self):
        self._modified = True

    def unsetModifiedFlag(self):
        self._modified = False

    def isModified(self):
        return self._modified

    def isSummaryVisible(self):
        return self.summary

    def isViewerVisible(self):
        return self.viewer


class _StubS(types.ModuleType):
    """Stub module for tools.S."""

    def __init__(self):
        super().__init__("tools.S")
        self.GLOBAL = _StubGlobal()
        self.LOCAL = _StubLocal()
        self.POOL = _StubPool()


class _StubStyles(types.ModuleType):
    """Stub module for tools.styles."""

    def __init__(self):
        super().__init__("tools.styles")
        self.Styles = types.SimpleNamespace(
            Header="header",
            Title="title",
            Subtitle="subtitle",
            Heading4="heading4",
        )


class _StubGeminiGeneration:
    """Gemini generation stub that invokes callbacks immediately."""

    class _Splitter:
        @staticmethod
        def split(text):
            return [text]

    hadith_html_splitter = _Splitter()

    def __init__(self, payload, callback):
        self.payload = payload
        self.callback = callback
        self.terminate = False

    def run(self):
        if not self.terminate:
            self.callback(self.payload["step"], self.payload["html_part"])


class _StubAI(types.ModuleType):
    """Stub module for tools.AI."""

    def __init__(self):
        super().__init__("tools.AI")
        self.GeminiGeneration = _StubGeminiGeneration
        self.gemini_api_key = lambda: os.environ.get("GEMINI_API", "").strip()


def _shortcut_names():
    """List of shortcut keys referenced by TyperWIN."""
    return [
        "bookmark",
        "bold",
        "italic",
        "underline",
        "strike",
        "clear_format",
        "h1",
        "h2",
        "h3",
        "h4",
        "aleft",
        "acenter",
        "aright",
        "ajustify",
        "indent",
        "outdent",
        "list_bullet",
        "list_number",
        "zoom_in",
        "zoom_out",
        "zoom_reset",
        "viewer",
        "hadith_search",
        "quran_search",
        "find",
        "book_search",
        "settings",
        "navigator",
        "lexicon",
        "book_jumper",
        "tahsin",
        "refresh_tahsin",
        "undo",
        "redo",
        "cut",
        "copy",
        "paste",
        "select_all",
        "new",
        "open",
        "save",
        "saveas",
        "ref",
        "listen",
        "note",
        "pdf",
        "html",
        "quran_insert",
    ]


def _toolbar_button_names():
    """Toolbar button names used by the tests."""
    return ["viewer", "bookmark", "navigator", "book_jumper", "save", "saveas"]


def _install_typer_stubs(monkeypatch):
    """Install stub modules so Typer.py can be imported safely."""
    tools_mod = types.ModuleType("tools")
    tools_mod.G = _StubG()
    tools_mod.S = _StubS()
    tools_mod.T = _StubT
    tools_mod.Audio = _StubAudio()
    tools_mod.PDF = _StubPDF()
    tools_mod.styles = _StubStyles()
    tools_mod.AI = _StubAI()

    monkeypatch.setitem(sys.modules, "tools", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.G", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.S", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.T", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.Audio", tools_mod.Audio)
    monkeypatch.setitem(sys.modules, "tools.PDF", tools_mod.PDF)
    monkeypatch.setitem(sys.modules, "tools.styles", tools_mod.styles)
    monkeypatch.setitem(sys.modules, "tools.AI", tools_mod.AI)

    ui_pkg = importlib.import_module("UI")
    editor_mod = _StubEditor(tools_mod.S.LOCAL.BOOK)
    quran_mod = _StubQuranWorker()
    monkeypatch.setitem(sys.modules, "UI.Editor", editor_mod)
    monkeypatch.setitem(sys.modules, "UI.QuranWorker", quran_mod)
    monkeypatch.setattr(ui_pkg, "Editor", editor_mod, raising=False)
    monkeypatch.setattr(ui_pkg, "QuranWorker", quran_mod, raising=False)
    monkeypatch.setitem(sys.modules, "UI.HadithWorker", _StubHadithWorker())
    monkeypatch.setitem(sys.modules, "UI.Dialogs", _StubDialogs())
    monkeypatch.setitem(sys.modules, "UI.Components", _StubComponents())

    module = importlib.import_module("Typer")
    module = importlib.reload(module)
    return module, tools_mod


@pytest.fixture()
def typer_module(monkeypatch):
    """Provide Typer module with all dependencies stubbed."""
    return _install_typer_stubs(monkeypatch)


def test_typerwin_init_and_ui_flows(qapp, typer_module, monkeypatch):
    """TyperWIN should initialize and exercise basic UI paths."""
    module, tools_mod = typer_module

    # Avoid blocking dialogs during tests.
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.No)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: QMessageBox.StandardButton.No)

    win = module.TyperWIN()

    # Core UI refresh flows.
    win.propagateFont()
    win.refreshUI()
    win.updateShortcutTexts()

    # Basic formatting helpers on the editor.
    win.formatBold()
    win.formatItalic()
    win.formatUnderline()
    win.formatStrike()
    win.formatClear()
    win.formatHeading(None)
    win.formatAlign(Qt.AlignmentFlag.AlignCenter)
    win.formatIndent(1)
    win.formatList(QTextListFormat.Style.ListDisc)
    win.formatZoom(1)
    win.formatZoomReset()

    # Toggle summary and viewer panels.
    tools_mod.S.LOCAL.PDF = "stub.pdf"
    win.toggleWidgetDisplay(win.summary_view)
    win.toggleWidgetDisplay(win.viewer_frame)

    # Exercise AI helper path without running real jobs.
    snippet = win._ai_snippet_from_html("<p>Hello world</p>")
    assert "Hello world" in snippet


def test_missing_datasets_keep_editor_available(qapp, typer_module):
    module, tools_mod = typer_module
    tools_mod.S.GLOBAL.QURAN.available = False
    tools_mod.S.GLOBAL.LEXICON.available = False
    window = module.TyperWIN()
    window.hadith_dialog.available = False

    assert not window.quran_quote.inited
    window.typer.setPlainText("Offline notes")
    assert window.typer.toPlainText() == "Offline notes"
    for action, dataset in (
        (window.QuranDialog, "quran.db"),
        (window.hadithDialog, "hadith.db"),
        (window.lexiconDialog, "lexicon.db"),
    ):
        action()
        assert dataset in window.statusBar().currentMessage()


def test_project_and_settings_flow(qapp, typer_module, tmp_path, monkeypatch):
    """File, settings, and book updates should operate with stubs."""
    module, tools_mod = typer_module

    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.No)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: QMessageBox.StandardButton.No)

    win = module.TyperWIN()
    test_db = tmp_path / "sample.786"
    test_db.write_text("stub")

    # Ensure a new project can be created and saved.
    win.createNewFile(str(test_db))
    win.saveCurrentPage()
    win.setModified()
    win.saveSettings()
    win.saveVisibilitySettings()

    # Apply updates and reload settings.
    win.applyBookUpdate({0: "<p>updated</p>"}, 0)
    win.loadSettings()

    # Check file name resolution.
    win._file = str(test_db)
    assert win.getFilesName() == "sample"


def test_dialog_and_export_paths(qapp, typer_module, tmp_path, monkeypatch):
    """Dialogs and export helpers should execute with temporary files."""
    module, tools_mod = typer_module

    # Patch QFileDialog behavior by monkeypatching exec/selectedFiles at instance level.
    def _fake_exec(self):
        return True

    def _fake_selected_files(self):
        return [str(tmp_path / "export.html")]

    monkeypatch.setattr(module.QFileDialog, "exec", _fake_exec)
    monkeypatch.setattr(module.QFileDialog, "selectedFiles", _fake_selected_files)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.No)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: QMessageBox.StandardButton.No)

    win = module.TyperWIN()

    # Ensure HTML export writes a file.
    win.exportHTMLDialog()
    assert (tmp_path / "export.html").exists()

    # Exercise PDF dialog handoff and default dialog setup.
    win.exportPDFDialog()
    dialog = win.defaultDialogContext("title")
    assert dialog.windowTitle() == "title"


def test_ai_keypress_and_audio_toggle(qapp, typer_module, monkeypatch):
    """Keypress handling and audio recording should toggle states."""
    module, tools_mod = typer_module

    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.No)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: QMessageBox.StandardButton.No)

    win = module.TyperWIN()
    win.typer.setPlainText("Hello world")

    # Trigger AI generation flow via Alt+F.
    monkeypatch.setenv("GEMINI_API", "dummy")
    monkeypatch.setattr(QApplication, "keyboardModifiers", lambda: Qt.KeyboardModifier.AltModifier)
    event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F, Qt.KeyboardModifier.AltModifier, "f")
    win.keyPressEvent(event)
    assert win._ai_progress_dialog is not None

    # Toggle audio recording on/off.
    win.recordAudio()
    assert win.recording is True
    win.recordAudio()
    assert win.recording is False

    text_after_recording = win.typer.toPlainText()
    monkeypatch.setattr(tools_mod.G, "audio_input_devices", {})
    win.recordAudio()
    assert win.recording is False
    assert win.typer.toPlainText() == text_after_recording


def test_page_navigation_and_close_cleanup(qapp, typer_module, tmp_path, monkeypatch):
    """Page navigation and close-event cleanup should run without errors."""
    module, tools_mod = typer_module

    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.No)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: QMessageBox.StandardButton.No)

    win = module.TyperWIN()

    # Add a second page to enable page navigation.
    tools_mod.S.LOCAL.BOOK[1] = tools_mod.S.LOCAL.BOOK.Page("<p>page 1</p>", 0)
    tools_mod.S.LOCAL.page = 0

    # Page up/down navigation via keypress.
    event_up = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_PageUp, Qt.KeyboardModifier.NoModifier)
    win.keyPressEvent(event_up)
    event_down = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_PageDown, Qt.KeyboardModifier.NoModifier)
    win.keyPressEvent(event_down)

    # Close cleanup should remove temp PDF if set.
    pdf_path = tmp_path / "ref.pdf"
    pdf_path.write_text("stub")
    tools_mod.S.LOCAL.PDF = str(pdf_path)
    tools_mod.S.LOCAL.viewer_external = False

    close_event = QCloseEvent()
    win.closeEvent(close_event)
    assert not pdf_path.exists()
