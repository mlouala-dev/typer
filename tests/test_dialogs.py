"""
Unit tests for UI.Dialogs.

These tests build a minimal Qt environment and stub external dependencies
(`tools.G`, `tools.S`, `tools.T`, `tools.PDF`, `UI.BasicElements`, `ollama`,
and `win32api`) so dialog classes can be instantiated and exercised without
the full application runtime.
"""
import importlib
import logging
import re
import sqlite3
import sys
import types

import pytest


pytest.importorskip("PyQt6")

from PyQt6.QtCore import QDateTime, QEvent, QObject, QPointF, Qt, pyqtSignal
from PyQt6.QtGui import QFont, QIcon, QKeyEvent, QMouseEvent, QTextCursor, QTextDocument
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import (
    QApplication,
    QLabel,
    QMainWindow,
    QMessageBox,
    QMenu,
    QTextEdit,
    QTreeWidgetItem,
)


@pytest.fixture(scope="session")
def qapp():
    """Provide a QApplication instance for Qt-related tests."""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _Shortcut:
    """Simple shortcut placeholder with hint/icon attributes."""

    def __init__(self, hint, icon_name, shortcut=""):
        self.hint = hint
        self.icon_name = icon_name
        self.shortcut = shortcut


class _Theme:
    """Theme stub providing a palette used by highlighters."""

    def __init__(self):
        from PyQt6.QtGui import QPalette

        self.palette = QPalette()


class _StubG:
    """Minimal stub for tools.G used by UI.Dialogs."""

    __debug_level__ = logging.INFO
    __emoji_scale__ = 1.0
    __emoji_weight__ = 1

    audio_input_devices_names = ["default"]
    audio_input_devices = {"default": {"sample": 48000}}

    def __init__(self):
        self.logger = logging.getLogger("stub-g")
        self.SHORTCUT = {
            "find": _Shortcut("Find", "find"),
            "settings": _Shortcut("Settings", "settings"),
            "navigator": _Shortcut("Navigator", "navigator"),
            "pdf": _Shortcut("Export", "pdf"),
            "book_jumper": _Shortcut("Jumper", "book_jumper"),
            "lexicon": _Shortcut("Lexicon", "lexicon"),
        }

    def tr(self, key, **kwargs):
        """Return a predictable translation string with placeholders resolved."""
        if not kwargs:
            return key
        payload = ", ".join(f"{k}={v}" for k, v in kwargs.items())
        return f"{key} ({payload})"

    def get_font(self, *args, **kwargs):
        """Return a basic QFont for UI elements."""
        return QFont()

    def icon(self, name):
        """Return an empty QIcon placeholder."""
        return QIcon()

    def list_langs(self):
        """Return a minimal language list."""
        return [{"short": "en", "full": "English"}]

    def is_host_reachable(self, host, port):
        """Assume host is reachable in tests."""
        return True

    def setLang(self, lang):
        return None

    def setTheme(self, theme):
        return None

    def setAudioRecordPath(self, path):
        return None

    def exception(self, exc):
        return None


class _StubLexicon:
    """Simple lexicon stub for LexiconView."""

    def __init__(self):
        self.roots = ["root"]
        self.barewords = ["word"]

    def find(self, needle):
        return (f"<b>{needle}</b>", "root")

    def find_by_root(self, needle):
        return (f"<b>{needle}</b>", "root")

    def find_deep(self, needle):
        return (f"<b>{needle}</b>", "root")


class _StubTahsin:
    """Tahsin configuration container."""

    def __init__(self):
        self.General = {
            "host": "localhost",
            "port": 1234,
            "auto_correct": False,
            "temperature_inc": 0.1,
        }
        self.LLM = {
            "model": "stub",
            "system": "system",
            "temperature": 0.1,
            "use_previous": False,
        }
        self.OLLAMA_PARAMS = {"mirostat": 0, "num_ctx": 2048}
        self.sections = {
            "General": dict(self.General),
            "LLM": dict(self.LLM),
            "OLLAMA_PARAMS": dict(self.OLLAMA_PARAMS),
        }


class _StubGlobal:
    """Minimal stub for tools.S.GLOBAL used by UI.Dialogs."""

    def __init__(self):
        self.themes = {"light": _Theme(), "dark": _Theme()}
        self.theme = "light"
        self.lang = "en"
        self.update_default_path = True
        self.toolbar = True
        self.text_toolbar = True
        self.arabic_font_family = "Arial"
        self.latin_font_family = "Arial"
        self.emoji_size = 1.0
        self.emoji_weight = 1
        self.toolbar_size = 35
        self.text_toolbar_size = 20
        self.audio_record_path = "C:/tmp"
        self.audio_input_device = "default"
        self.audio_sample_rate = 16000
        self.auto_load = False
        self.minimum_word_length = 2
        self.check_grammar = False
        self.check_fast_typing = False
        self.grammar_provider = "languagetool"
        self.grammar_autostart = True
        self.grammar_server_host = "127.0.0.1"
        self.grammar_server_port = 8081
        self.languagetool_home = "C:/tmp/LanguageTool"
        self.grammar_http_timeout = 2.5
        self.grammar_ignored_rules = ""
        self.grammar_highlight_major = "#2F7BFF"
        self.grammar_highlight_minor = "#26C281"
        self.grammar_highlight_info = "#9AA0A6"
        self.grammar_underline_weight = 2.0
        self.grammar_min_block_len = 20
        self.grammar_max_block_len = 4000
        self.grammar_use_document_lang = True
        self.grammar_doc_detect_delay_ms = 800
        self.grammar_doc_detect_min_len = 200
        self.grammar_doc_detect_max_len = 2000
        self.font_size = 14
        self.default_path = "C:/tmp"
        self.verbose_level = logging.INFO
        self.tahsin = _StubTahsin()
        self.LEXICON = _StubLexicon()

    def saveSetting(self, key):
        return None

    def setTheme(self, theme):
        self.theme = theme

    def setLang(self, lang):
        self.lang = lang

    def setAudioRecordPath(self, path):
        self.audio_record_path = path

    def _yaml_read(self):
        return {"tahsin": {}}

    def _yaml_write(self, data):
        return None


class _BookPage:
    """Page stub that stores HTML content and a cursor position."""

    def __init__(self, content, cursor=0):
        self.content = content
        self.cursor = cursor


class _Book:
    """Book stub supporting iteration and content lookup."""

    def __init__(self, pages):
        self._pages = pages

    def __iter__(self):
        return iter(self._pages)

    def __len__(self):
        return len(self._pages)

    def __getitem__(self, key):
        return self._pages[key]

    def getBook(self):
        return {k: v.content for k, v in self._pages.items()}


class _TopicsStore:
    """Topics store stub for TopicsDialog."""

    class _Topic:
        def __init__(self, name, domain):
            self.name = name
            self.domain = domain

        def __lt__(self, other):
            return self.name < other.name

    def __init__(self):
        self.Domains = {"general": "General"}
        self.topics = {"alpha": self._Topic("alpha", "general")}
        self.pages = {1: {self.topics["alpha"]}}

    def getTopic(self, name):
        return self.topics[name]

    def addTopic(self, name, domain, page):
        if name not in self.topics:
            self.topics[name] = self._Topic(name, domain)
        self.pages.setdefault(page, set()).add(self.topics[name])

    def removeTopicFromPage(self, name, page):
        if page in self.pages:
            self.pages[page] = {t for t in self.pages[page] if t.name != name}


class _BookMap:
    """BookMap stub for navigation and jumper dialogs."""

    class _Page:
        def __init__(self, page):
            self.page = page

    def getTextResult(self, text):
        return f"Result for {text}"

    def getPageResult(self, text):
        return self._Page(2)

    def getObjectResult(self, text):
        return {"query": text}


class _StubLocal:
    """Minimal stub for tools.S.LOCAL used by UI.Dialogs."""

    def __init__(self):
        self.page = 1
        self.PDF = True
        self.audio_map = False
        self.connected = False
        self.viewer_external = False
        self.viewer_invert = False
        self.W_lineGraph = False
        self.BOOK = _Book(
            {
                1: _BookPage("<p>Hello world</p>"),
                2: _BookPage("<p>Another page</p>"),
            }
        )
        self.BOOKMAP = _BookMap()
        self.TOPICS = _TopicsStore()

    def hasPDF(self):
        return bool(self.PDF)

    def saveSetting(self, key):
        return None

    def saveTopics(self, added, removed):
        return None

    def changeTopicDomain(self, topic, new_domain):
        return None


class _StubPool:
    """Thread pool stub used by TahsinBlock and settings."""

    def __init__(self):
        self.jobs = ["job-a", "job-b"]

    def activeThreadCount(self):
        return len(self.jobs)

    def start(self, runnable, **kwargs):
        if hasattr(runnable, "run"):
            runnable.run()


class _StubS:
    """Root stub module for tools.S used by UI.Dialogs."""

    GLOBAL = _StubGlobal()
    LOCAL = _StubLocal()
    POOL = _StubPool()


class _StubT:
    """Minimal stub for tools.T used by UI.Dialogs."""

    class Keys:
        NewWord = {"space": " "}

    class Regex:
        paragraph_time = re.compile(r"data-time=\"(\d+)\"")
        highlight_split = re.compile(r"\s+")

        @staticmethod
        def tokenize(text):
            return text.split()

    class Arabic:
        @staticmethod
        def is_arabic(text):
            return any("\u0600" <= ch <= "\u06FF" for ch in text)

        @staticmethod
        def clean_harakats(text):
            return text

        @staticmethod
        def reformat_hamza(text):
            return text

        @staticmethod
        def wide_arabic_pattern(text):
            return re.escape(text)

    class TextOperator:
        audio_char = 0

    class SPELL:
        loaded = True


class _StubPDFExporter(QObject):
    """PDF exporter stub exposing the signals used by the dialog."""

    finished = pyqtSignal()
    log = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.settings = {}
        self.path = None

    def export_book(self, book):
        self.log.emit("exported")
        self.finished.emit()


class _StubWin32Api:
    """Stub for win32api ShellExecute."""

    @staticmethod
    def ShellExecute(*args, **kwargs):
        return None


class _StubBasicElements(types.ModuleType):
    """Minimal UI.BasicElements replacement for tests."""

    def __init__(self):
        super().__init__("UI.BasicElements")
        from PyQt6.QtWidgets import QHBoxLayout, QLineEdit, QStyledItemDelegate, QTreeWidget

        class LineLayout(QHBoxLayout):
            """Simple layout that accepts widgets or labels."""

            def __init__(self, parent=None, *widgets):
                super().__init__()
                self.widgets = []
                for w in widgets:
                    if isinstance(w, str):
                        label = QLabel(w)
                        self.addWidget(label)
                        self.widgets.append(label)
                    else:
                        self.addWidget(w)
                        self.widgets.append(w)

        class ListWidget(QTreeWidget):
            """Tree widget wrapper with a no-op applyModels helper."""

            def __init__(self, parent=None, models=None):
                super().__init__(parent)
                self._models = models or []

            def applyModels(self, models):
                self._models = list(models)

        class HighlightModelItem(QStyledItemDelegate):
            """Delegate placeholder with highlight support."""

            def __init__(self, font=None, highlight=None):
                super().__init__()
                self.font = font
                self.highlight = highlight

        class NumberModelItem(QStyledItemDelegate):
            """Delegate placeholder for numeric columns."""

            def __init__(self):
                super().__init__()

        class SearchField(QLineEdit):
            """Line edit that emits keyPressed on key events."""

            keyPressed = pyqtSignal()

            def keyPressEvent(self, e):
                self.keyPressed.emit()
                super().keyPressEvent(e)

        class MultiLineModelItem(QStyledItemDelegate):
            """Delegate placeholder for multi-line list rows."""

            def __init__(self, font=None):
                super().__init__()
                self.font = font

        class ArabicField(QLineEdit):
            """Basic line edit used for Arabic input."""

            pass

        def removeLayout(layout):
            """Helper to clear layouts in tests."""
            while layout.count():
                item = layout.takeAt(0)
                if item.widget():
                    item.widget().setParent(None)

        self.LineLayout = LineLayout
        self.ListWidget = ListWidget
        self.HighlightModelItem = HighlightModelItem
        self.NumberModelItem = NumberModelItem
        self.SearchField = SearchField
        self.MultiLineModelItem = MultiLineModelItem
        self.ArabicField = ArabicField
        self.removeLayout = removeLayout


class _StubOllama(types.ModuleType):
    """Ollama stub that yields no content."""

    def __init__(self):
        super().__init__("ollama")

    def chat(self, *args, **kwargs):
        return iter([])


def _install_dialogs_stubs(monkeypatch):
    """Install stub modules to satisfy UI.Dialogs imports."""
    tools_mod = types.ModuleType("tools")
    tools_mod.G = _StubG()
    tools_mod.S = _StubS
    tools_mod.T = _StubT

    tools_pdf_mod = types.ModuleType("tools.PDF")
    tools_pdf_mod.PDF_Exporter = _StubPDFExporter

    basic_mod = _StubBasicElements()

    monkeypatch.setitem(sys.modules, "tools", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.G", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.S", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.T", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.PDF", tools_pdf_mod)
    monkeypatch.setitem(sys.modules, "UI.BasicElements", basic_mod)
    monkeypatch.setitem(sys.modules, "win32api", _StubWin32Api())
    monkeypatch.setitem(sys.modules, "ollama", _StubOllama())

    dialogs = importlib.import_module("UI.Dialogs")
    dialogs = importlib.reload(dialogs)
    return dialogs, tools_mod


@pytest.fixture()
def dialogs_module(monkeypatch):
    """Provide UI.Dialogs with stubbed dependencies."""
    return _install_dialogs_stubs(monkeypatch)


def test_gemini_progress_dialog(qapp, dialogs_module):
    """GeminiProgressDialog should update progress state and emit cancel."""
    dialogs, _ = dialogs_module

    dialog = dialogs.GeminiProgressDialog()
    dialog.reset(5)

    dialog.updateProgress(2, 5, "Snippet")
    assert dialog.progress.value() == 2
    assert dialog.blockLabel.text() == "Snippet"

    dialog.markDone()
    assert dialog.quitButton.isEnabled()

    spy = QSignalSpy(dialog.cancelRequested)
    dialog._cancelClicked()
    assert len(spy) == 1


def test_topics_dialog_flow(qapp, dialogs_module):
    """TopicsDialog should update topics and apply domain changes."""
    dialogs, tools_mod = dialogs_module

    class _Ref:
        def __init__(self):
            self.current_page = 1

        def changePage(self, page):
            self.current_page = page

    dialog = dialogs.TopicsDialog(reference=_Ref())
    # Provide a PyQt6-compatible width helper for QFontMetrics.
    dialog.fm.width = dialog.fm.horizontalAdvance
    dialog.showTopics()

    dialog.addTopicItem("alpha", "general")
    dialog.updateTopics()
    dialog.changeDomain("alpha", 0)

    # Simulate adding a topic via double-click.
    item = QTreeWidgetItem(["alpha"])
    dialog.addTopic(item, 0)

    dialog.validForm()
    dialog.cancelForm()


def test_global_search_basic(qapp, dialogs_module):
    """GlobalSearch should search and replace within the stub book."""
    dialogs, tools_mod = dialogs_module

    class _Parent(QMainWindow):
        def __init__(self):
            super().__init__()
            self.page_nb = 1
            self.typer = QTextEdit()
            self.typer.setHtml("<p>Hello world</p>")

    parent = _Parent()
    search = dialogs.GlobalSearch(parent)
    search.show()

    search.find_field.setText("Hello")
    search.search()
    assert search.result_list.topLevelItemCount() >= 1

    search.replace_check.setChecked(True)
    search.replace_field.setText("Hi")
    spy = QSignalSpy(search.bookUpdated)
    search.replace()
    assert len(spy) == 1


def test_settings_basic_updates(qapp, dialogs_module, monkeypatch):
    """Settings should apply global and Tahsin settings without errors."""
    dialogs, tools_mod = dialogs_module

    class _Toolbar:
        def __init__(self):
            self.size = None
            self.visible = True

        def applySize(self, size):
            self.size = size

        def setVisible(self, state):
            self.visible = state

    class _Viewer:
        def __init__(self):
            self.current_page = 1

        def redrawPixmap(self, page):
            return None

    class _Window(QMainWindow):
        def __init__(self):
            super().__init__()
            self.toolbar = _Toolbar()
            self.text_toolbar = _Toolbar()
            self.viewer = _Viewer()
            self.typer = QTextEdit()

        def refreshUI(self):
            return None

        def dockViewer(self, state):
            return None

    win = _Window()
    settings = dialogs.Settings(win, win.typer)

    settings.updateGlobalSettings("toolbar_size", 42)
    settings.updateGlobalSettings("text_toolbar_size", 18)
    settings.updateTahsinSettings("General", "port", 9999)
    settings.updateTahsinSettingsFromWidget("LLM", "model", settings.tahsin_model)
    settings.show()

    assert win.toolbar.size == 42


def test_navigator_build_map(qapp, dialogs_module):
    """Navigator should build the map and set a summary label."""
    dialogs, _ = dialogs_module

    parent = QMainWindow()
    dialog = dialogs.Navigator(parent)
    dialog.buildMap()

    assert dialog.WL_title.text()


@pytest.mark.parametrize(
    ("pages", "expected_ranges"),
    [
        (["<p>  </p>"], []),
        (["<h1>Introduction</h1>", "<h2>Glossary</h2>"], [(0, 1, "Introduction", "Glossary")]),
    ],
)
def test_navigator_handles_blank_pages_and_modern_headings(
    qapp, dialogs_module, monkeypatch, pages, expected_ranges
):
    dialogs, _ = dialogs_module
    book = {index: types.SimpleNamespace(content=content) for index, content in enumerate(pages)}
    monkeypatch.setattr(dialogs.S.LOCAL, "BOOK", book)
    parent = QMainWindow()
    dialog = dialogs.Navigator(parent)
    ranges = []
    monkeypatch.setattr(dialog, "addLine", lambda *args: ranges.append(args))

    dialog.buildMap()

    assert ranges == expected_ranges


def test_exporter_export_and_post(qapp, dialogs_module, monkeypatch, tmp_path):
    """Exporter should forward settings and run post-treatment."""
    dialogs, _ = dialogs_module

    parent = QMainWindow()
    dialog = dialogs.Exporter(parent)
    dialog.WI_path.setText(str(tmp_path / "out.pdf"))

    dialog.export()
    dialog.post_treatment()

    assert dialog.PDF_exporter.settings["path"].endswith("out.pdf")


def test_conjugate_load(qapp, dialogs_module, tmp_path):
    """Conjugate should render HTML content from a small sqlite db."""
    dialogs, _ = dialogs_module

    db_path = tmp_path / "conjugate.db"
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("CREATE TABLE ref (id INTEGER, field TEXT, value TEXT)")
    cur.execute("CREATE TABLE conjugaison (forme TEXT, head INTEGER, mode INTEGER, temps INTEGER, id INTEGER, source TEXT)")
    cur.execute("INSERT INTO ref VALUES (1, 'temps', 'Present')")
    cur.execute("INSERT INTO ref VALUES (2, 'mode', 'Indicatif')")
    cur.execute("INSERT INTO ref VALUES (3, 'head', 'Je')")
    cur.execute("INSERT INTO conjugaison VALUES ('mange', 0, 0, 0, 1, 'manger')")
    conn.commit()

    parent = QMainWindow()
    dialog = dialogs.Conjugate(parent, conn)
    doc = QTextDocument()
    cursor = QTextCursor(doc)
    dialog.load(cursor, "manger")

    assert "mange" in dialog.WL_subContent.text()


def test_jumper_preview_and_submit(qapp, dialogs_module, monkeypatch):
    """Jumper should preview and emit the insert signal on Enter."""
    dialogs, _ = dialogs_module

    parent = QMainWindow()
    dialog = dialogs.Jumper(parent)
    dialog.WI_searchField.setText("kitab")
    dialog.preview()

    spy = QSignalSpy(dialog.result_insert)

    monkeypatch.setattr(QApplication, "keyboardModifiers", lambda: Qt.KeyboardModifier.NoModifier)
    event = QKeyEvent(
        QEvent.Type.KeyPress,
        Qt.Key.Key_Return,
        Qt.KeyboardModifier.NoModifier,
    )
    dialog.keyPressEvent(event)

    assert len(spy) == 1


def test_datetime_picker(qapp, dialogs_module, monkeypatch):
    """DateTimePickerDialog should return a timestamp and result code."""
    dialogs, _ = dialogs_module

    monkeypatch.setattr(dialogs.DateTimePickerDialog, "exec", lambda self: dialogs.QDialog.DialogCode.Accepted)
    ts, result = dialogs.DateTimePickerDialog.getDateTime(t=0)

    assert isinstance(ts, float)
    assert result == dialogs.QDialog.DialogCode.Accepted


def test_lexicon_view_search_and_history(qapp, dialogs_module):
    """LexiconView should search and manage history state."""
    dialogs, _ = dialogs_module

    parent = QMainWindow()
    view = dialogs.LexiconView(parent)
    view.W_search.setText("\u0627\u062e\u062a\u0628\u0627\u0631")
    view.search()
    view.highlight("\u0627\u062e\u062a")
    view.goToRoot()

    assert len(view.history) >= 1


def test_tahsin_process_finalize(qapp, dialogs_module, monkeypatch):
    """TahsinProcess.finalize should emit signals for diff chunks."""
    dialogs, _ = dialogs_module

    process = dialogs.TahsinProcess("hello", temperature=0.1)
    monkeypatch.setattr(process, "done", lambda *_args, **_kwargs: None, raising=False)

    append_spy = QSignalSpy(process.signals.append)
    finished_spy = QSignalSpy(process.signals.finished)

    process.finalize("hello")

    assert len(append_spy) >= 1
    assert len(finished_spy) == 1


def test_tahsin_block_conform(qapp, dialogs_module):
    """TahsinBlock should auto-conform non-Latin text."""
    dialogs, _ = dialogs_module

    block = dialogs.TahsinBlock(1, 1, 0, "\u0645\u0631\u062d\u0628\u0627", None)
    block.setText("\u0645\u0631\u062d\u0628\u0627")

    assert block.conform is True
    assert block.done is True


def test_tahsin_dialog_update_block(qapp, dialogs_module):
    """TahsinDialog should build widgets for an Arabic-only document."""
    dialogs, _ = dialogs_module

    parent = QMainWindow()
    dialog = dialogs.TahsinDialog(parent)
    dialog.doc.setPlainText("\u0645\u0631\u062d\u0628\u0627. \u0643\u064a\u0641 \u062d\u0627\u0644\u0643")
    dialog.updateBlock(0)
    dialog.updateProgress()

    assert dialog.widgets
