"""
Unit tests for UI.Editor.

These tests build a minimal Qt environment and stub external dependencies
(`tools.G`, `tools.T`, `tools.S`, `tools.styles`, `tools.translitteration`,
`tools.Audio`, `UI.Dialogs`, and `UI.QuranWorker`) so the editor widgets can
be instantiated and exercised without the full application runtime.
"""
from __future__ import annotations

import importlib
import re
import sqlite3
import sys
import types
from dataclasses import dataclass

import pytest


pytest.importorskip("PyQt6")

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt, QMimeData, QObject, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QContextMenuEvent,
    QFont,
    QIcon,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPaintEvent,
    QPixmap,
    QResizeEvent,
    QWheelEvent,
    QTextCursor,
    QTextDocument,
)
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication, QMainWindow, QMenu, QTextEdit

from tools.G import open_data


@pytest.fixture(scope="session")
def qapp():
    """Provide a QApplication instance for Qt-related tests."""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _build_lang_db(path):
    """Create a minimal language database used by synonym/conjugation features."""
    conn = sqlite3.connect(path)
    cur = conn.cursor()
    cur.execute("CREATE TABLE ref (id INTEGER, field TEXT, value TEXT)")
    cur.execute("CREATE TABLE synonymes (entry TEXT, synonym TEXT)")
    cur.execute("CREATE TABLE conjugaison (forme TEXT, source TEXT, head TEXT, mode INTEGER, temps INTEGER, id INTEGER)")
    cur.execute("INSERT INTO synonymes VALUES ('fast', 'quick')")
    cur.execute("INSERT INTO conjugaison VALUES ('mange', 'manger', 'manger', 0, 0, 1)")
    conn.commit()
    conn.close()


class _StubG:
    """Minimal stub for tools.G used by UI.Editor."""

    __font_size__ = 14
    __la_font__ = "Arial"
    __app__ = "Typer"

    open_data = staticmethod(open_data)

    State_Default = 0
    State_Reference = 1
    State_Correction = 2

    def __init__(self, lang_db_path):
        self._lang_db_path = lang_db_path

    def get_font(self, scale=1.0, italic=False):
        """Return a basic QFont, optionally italicized."""
        font = QFont()
        font.setItalic(bool(italic))
        font.setPointSize(int(self.__font_size__ * scale))
        return font

    def icon(self, name):
        """Return a placeholder icon."""
        return QIcon()

    def pixmap(self, name, size=10):
        """Return a transparent pixmap of the given size."""
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        return pix

    def rsc_path(self, name):
        """Return the path to the stubbed language DB for Editor init."""
        if name.endswith("lang.db"):
            return str(self._lang_db_path)
        return str(self._lang_db_path)

    def log(self, fn):
        """Decorator stub that returns the original function unchanged."""
        def wrapper(*args, **kwargs):
            return fn(*args, **kwargs)
        return wrapper

    def tr(self, key, **kwargs):
        """Translation stub that interpolates kwargs when possible."""
        if kwargs:
            try:
                return key.format(**kwargs)
            except Exception:
                return key
        return key

    def exception(self, exc):
        """No-op exception handler."""
        return None


class _StubSpellSuggestion:
    """Simple suggestion holder for spell lookup results."""

    def __init__(self, term):
        self.term = term


class _StubT:
    """Minimal stub for tools.T used by UI.Editor."""

    class Keys:
        # New word separators (space and punctuation).
        NewWord = {"space": " ", "dot": "."}
        Exits = {Qt.Key.Key_Space, Qt.Key.Key_Return}
        Quotes = {Qt.Key.Key_QuoteDbl, Qt.Key.Key_Apostrophe}

    class TextOperator:
        audio_char = 9829
        para_char = 8233

    class TEXT:
        audio_char = 9829
        para_char = 8233

        @staticmethod
        def is_audio_tag(ch):
            return ord(ch) == _StubT.TEXT.audio_char

    class Regex:
        # Split helpers for prediction.
        Predikt_hard_split = re.compile(r"[.!?]+")
        Predikt_soft_split = re.compile(r"\s+")
        Predikt_ignore_token = re.compile(r"^\d+$")

        # Cleaning helpers for copyAs(clean).
        filter_ptime_height = re.compile(r"data-time=\"\d+\"")
        filter_text_margin = re.compile(r"margin-[^;]+;?")

        src_audio_path = re.compile(r"src=['\"](.*?)['\"]")

        @staticmethod
        def tokenize(text):
            # Yield simple tokens with stable positional indices.
            tokens = []
            prev = ""
            for match in re.finditer(r"\w+", text):
                word = match.group(0)
                tokens.append((match.start(), prev, word, word))
                prev = word
            return tokens

        @staticmethod
        def complete_page_filter(text):
            return text

        @staticmethod
        def update():
            return None

    class HTML:
        default_height = 0
        _ptime = re.compile(r"data-time=\"(\d+)\"")

        @staticmethod
        def extractTextFragment(html):
            return re.sub(r"<[^>]+>", "", html)

        @staticmethod
        def insertParagraphTime(cursor, t=0):
            cursor.insertHtml(f'<span data-time="{int(t)}"></span>')

        @staticmethod
        def hasParagraphTime(html):
            return bool(_StubT.HTML._ptime.search(html))

        @staticmethod
        def paragraphTime(html):
            match = _StubT.HTML._ptime.search(html)
            return int(match.group(1)) if match else 0

    class QOperator:
        class ApplyDefault:
            @staticmethod
            def BlockFormat(block_format):
                block_format.setIndent(0)

            @staticmethod
            def Font(font):
                return None

            @staticmethod
            def Document(document, font):
                document.setDefaultFont(font)

            @staticmethod
            def DocumentStyleSheet():
                return "p { margin: 0; }"

    class Arabic:
        @staticmethod
        def clean_harakats(text):
            return text

    class SPELL:
        loaded = True

        @staticmethod
        def word_check(word):
            return word.lower() != "bad"

        @staticmethod
        def lookup(text, **_kwargs):
            return [_StubSpellSuggestion(text + "_fix")]

        @staticmethod
        def add(word):
            return None


class _StubTranslitteration:
    """Minimal translitteration helper."""

    accepted_letters = set("abcdefghijklmnopqrstuvwxyz")

    @staticmethod
    def translitterate(text, _reverse=False):
        return text.upper()

    @staticmethod
    def append_to_dict(_word):
        return None

    @staticmethod
    def get_arabic_numbers(text, _inline=False):
        return text


class _StubAudio:
    """Stub for tools.Audio used by Editor audio map helpers."""

    class _Runnable:
        def __init__(self, cb, payload):
            self._cb = cb
            self._payload = payload

        def run(self):
            self._cb(self._payload)

    @staticmethod
    def graphBlockMap(document, callback):
        # Build a simple block map based on document length.
        mapping = {i: (i * 10, 5) for i in range(document.blockCount())}
        return _StubAudio._Runnable(callback, mapping)

    @staticmethod
    def solveAudioMapping(_html, callback):
        # Provide a placeholder mapping for solved blocks.
        return _StubAudio._Runnable(callback, {0: 0})


class _StubGrammarIssue:
    def __init__(self, start=0, length=0, message="", replacements=None, rule_id="", severity=2, lang="en"):
        self.start = start
        self.length = length
        self.message = message
        self.replacements = replacements or []
        self.rule_id = rule_id
        self.severity = severity
        self.lang = lang


class _StubGrammarManager(QObject):
    updated = pyqtSignal(int)

    def __init__(self, *_args, **_kwargs):
        super().__init__()

    def on_document_edit(self):
        return None

    def apply_settings(self):
        return None

    def issues_for_block(self, *_args, **_kwargs):
        return []

    def issue_at(self, *_args, **_kwargs):
        return None


class _StubGrammarModule:
    GrammarManager = _StubGrammarManager
    GrammarIssue = _StubGrammarIssue


class _StubPool:
    """Stub thread pool that executes runnables immediately."""

    def start(self, runnable, **_kwargs):
        if hasattr(runnable, "run"):
            runnable.run()


class _StubCorpus:
    """Stub corpus engine for prediction and grammar hooks."""

    morphs = ["morph-a", "morph-b", "morph-c", "morph-d"]

    class Solution:
        def __init__(self, role=0, x1=0, x2=1, z=2):
            self.role = role
            self.x1 = x1
            self.x2 = x2
            self.z = z

        def to_notify(self):
            return False

    class Analyze:
        def __init__(self, _tokens, _corpus, callback):
            self._callback = callback

        def run(self):
            self._callback()

    def predict(self, *_args):
        return "prediction"

    def get_solution(self, *_args):
        return None

    def get_solutions(self, *_args, **_kwargs):
        return None

    def upvote_grammar(self, *_args, **_kwargs):
        return None


class _StubAudioMap:
    """Audio map stub that exposes play()."""

    def play(self, *_args, **_kwargs):
        return None


class _StubGlobal:
    """Global settings stub for Editor interactions."""

    check_fast_typing = False
    check_grammar = False
    audio_record_path = "C:/tmp"
    audio_record_epoch = 0
    font_size = 14

    CORPUS = _StubCorpus()
    AUDIOMAP = _StubAudioMap()

    def saveSetting(self, _key):
        return None


class _StubLocal:
    """Local settings stub containing book storage and audio map flag."""

    audio_map = True

    class Book(dict):
        class Page:
            def __init__(self, content, cursor=0):
                self.content = content
                self.cursor = cursor

    BOOK = Book({0: Book.Page("<p>sample</p>", 0)})

    def saveVisualSettings(self):
        return None


class _StubS:
    """Root stub module for tools.S used by UI.Editor."""

    GLOBAL = _StubGlobal()
    LOCAL = _StubLocal()
    POOL = _StubPool()

    class LocalSettings:
        class BookMap:
            class Kitab:
                def __init__(self, kid, name, page=1):
                    self.id = kid
                    self.name = name
                    self.page = page

            class Bab:
                def __init__(self, kid, bid, name, page=1):
                    self.kid = kid
                    self.id = bid
                    self.name = name
                    self.page = page

            class Hadith:
                def __init__(self, hid, sub_id, content):
                    self.id = hid
                    self.sub_id = sub_id
                    self._content = content

                def toHtml(self):
                    return self._content


class _StubStyle:
    """Simple style implementation with an ID and applyStyle helper."""

    def __init__(self, sid):
        self.id = sid

    def applyStyle(self, block_format, char_format):
        block_format.setIndent(1)
        char_format.setFontWeight(600)


class _StubStyles(types.ModuleType):
    """Container for style constants used by Editor."""

    def __init__(self):
        super().__init__("tools.styles")
        self.Styles = types.SimpleNamespace(
            Ayat=_StubStyle(1),
            SuratFR=_StubStyle(2),
            SuratOrnament=_StubStyle(3),
            Kitab=_StubStyle(4),
            Bab=_StubStyle(5),
        )
        self.Styles_Shortcut = {
            Qt.Key.Key_1: self.Styles.Ayat,
        }
        self.TyperStyle = _StubStyle


class _StubDialogs(types.ModuleType):
    """Dialog stubs for Conjugate and DateTimePickerDialog."""

    class Conjugate:
        def __init__(self, _parent, _conn):
            self.loaded = False
            self.shown = False

        def load(self, _cursor, _word):
            self.loaded = True

        def show(self):
            self.shown = True

    class DateTimePickerDialog:
        @staticmethod
        def getDateTime(t=None):
            return (float(t or 0), True)


@dataclass
class _StubSurat:
    arabic: str


class _StubQuranWorker(types.ModuleType):
    """Stub for UI.QuranWorker with minimal QuranQuote data."""

    class QuranQuote:
        surats = [_StubSurat("Alpha"), _StubSurat("Beta")]


def _install_editor_stubs(monkeypatch, tmp_path):
    """Install stub modules to satisfy UI.Editor imports."""
    lang_db = tmp_path / "lang.db"
    _build_lang_db(lang_db)

    tools_mod = types.ModuleType("tools")
    tools_mod.G = _StubG(lang_db)
    tools_mod.T = _StubT
    tools_mod.S = _StubS
    tools_mod.translitteration = _StubTranslitteration
    tools_mod.Audio = _StubAudio
    tools_mod.Grammar = _StubGrammarModule()

    styles_mod = _StubStyles()
    dialogs_mod = _StubDialogs("UI.Dialogs")
    quran_mod = _StubQuranWorker("UI.QuranWorker")
    translit_mod = types.ModuleType("tools.translitteration")
    translit_mod.accepted_letters = _StubTranslitteration.accepted_letters
    translit_mod.translitterate = _StubTranslitteration.translitterate
    translit_mod.append_to_dict = _StubTranslitteration.append_to_dict
    translit_mod.get_arabic_numbers = _StubTranslitteration.get_arabic_numbers
    audio_mod = types.ModuleType("tools.Audio")
    audio_mod.graphBlockMap = _StubAudio.graphBlockMap
    audio_mod.solveAudioMapping = _StubAudio.solveAudioMapping

    # Inject stubs into sys.modules for import resolution.
    monkeypatch.setitem(sys.modules, "tools", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.G", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.T", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.S", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.Grammar", _StubGrammarModule())
    monkeypatch.setitem(sys.modules, "tools.translitteration", translit_mod)
    monkeypatch.setitem(sys.modules, "tools.Audio", audio_mod)
    monkeypatch.setitem(sys.modules, "tools.styles", styles_mod)
    monkeypatch.setitem(sys.modules, "UI.Dialogs", dialogs_mod)
    monkeypatch.setitem(sys.modules, "UI.QuranWorker", quran_mod)

    editor = importlib.import_module("UI.Editor")
    editor = importlib.reload(editor)
    return editor, tools_mod


@pytest.fixture()
def editor_module(monkeypatch, tmp_path):
    """Provide UI.Editor with stubbed dependencies."""
    return _install_editor_stubs(monkeypatch, tmp_path)


def test_typer_basic_formatting_and_word_ops(qapp, editor_module, monkeypatch):
    """Typer should format text, compute word boundaries, and manage selection helpers."""
    editor, _tools = editor_module

    # Avoid modal input dialogs during tests.
    monkeypatch.setattr(editor.QInputDialog, "getText", lambda *_args, **_kwargs: ("note", True))

    typer = editor.Typer(QMainWindow())
    typer.setPlainText("Hello world")

    # Exercise text operations and word tracking.
    assert isinstance(typer.next_character, str)
    assert isinstance(typer.previous_character, str)

    typer.initFormatting()
    typer.insertNote()

    # Apply and clear formatting across blocks.
    typer.applyOverallBlock(lambda block: block.setUserState(1))
    typer.clearFormatting()


def test_typer_formatting_helpers_and_inserts(qapp, editor_module):
    """Typer should handle styles, lists, quotes, and content inserts."""
    editor, tools_mod = editor_module

    typer = editor.Typer(QMainWindow())
    typer.setPlainText("Line 1\nLine 2")

    # Indent and alignment helpers.
    block = typer.document().findBlockByNumber(0)
    typer.offsetIndent(1, block)
    typer.applyAlignment(Qt.AlignmentFlag.AlignCenter)
    typer.applyListStyle(editor.QTextListFormat.Style.ListDisc)

    # Toggle a style and clear formatting again.
    typer.toggleFormat(editor.Styles.Ayat, block)
    typer.clearFormatting()

    # Quran insert uses stubbed QuranWorker and translitteration helpers.
    typer.insertAyat(0, ["Ayat"], cmd="1:1")

    # Book source and reference inserts.
    kitab = tools_mod.S.LocalSettings.BookMap.Kitab(1, "Kitab")
    bab = tools_mod.S.LocalSettings.BookMap.Bab(1, 2, "Bab")
    hadith = tools_mod.S.LocalSettings.BookMap.Hadith(3, 1, "<b>Hadith</b>")
    typer.insertBookSource(kitab)
    typer.insertBookSource(bab)
    typer.insertBookSource(hadith)
    typer.insertBookReference(kitab)
    typer.insertBookReference(bab)
    typer.insertBookReference(hadith)

    # Quote selected text.
    cursor = typer.textCursor()
    cursor.select(QTextCursor.SelectionType.WordUnderCursor)
    typer.setTextCursor(cursor)
    typer.quoteText('"')


def test_prediction_alter_copy_and_document_defaults(qapp, editor_module):
    """Typer should predict, alter blocks, and copy content in multiple formats."""
    editor, _tools = editor_module

    typer = editor.Typer(QMainWindow())
    typer.setPlainText("pre")
    cursor = typer.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    typer.setTextCursor(cursor)

    # Prediction should update the autocomplete label.
    typer.displayPrediction()
    assert typer.WL_autoComplete.text() != ""

    # Alter the first block with insert/replace/delete flows.
    typer.alter(0, 0, 0, "X", "insert")
    typer.alter(0, 0, 1, "Y", "replace")
    typer.alter(0, 0, 1, "", "delete")

    # Apply default document settings and copy in various formats.
    doc = QTextDocument()
    typer.applyDefaultDocument(doc)

    cursor = typer.textCursor()
    cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
    typer.setTextCursor(cursor)

    typer.copyAs("plain")
    typer.copyAs("html")
    typer.copyAs("clean")


def test_audio_map_flow(qapp, editor_module):
    """Audio map should graph, solve, enable, and disable without errors."""
    editor, _tools = editor_module

    typer = editor.Typer(QMainWindow())
    typer.setPlainText("Audio block")

    typer.graphAudioMap()
    typer.solveAudioMap()
    typer.enableAudioMap()
    typer.disableAudioMap()


def test_menu_builders_and_conjugate(qapp, editor_module):
    """Menus should populate with synonyms/spellings and conjugate dialog should open."""
    editor, _tools = editor_module

    typer = editor.Typer(QMainWindow())
    typer.setPlainText("fast")

    menu = QMenu()
    cursor = typer.textCursor()
    cursor.select(QTextCursor.SelectionType.WordUnderCursor)

    # Synonym menu should be populated based on the temp DB.
    syn_count = typer.buildSynMenu("fast", cursor, menu)
    assert syn_count >= 1

    spell_menu = QMenu()
    spell_count = typer.buildSpellMenu("bad", cursor, spell_menu)
    assert spell_count >= 1

    # Insert menu items and apply correction action.
    typer.insertItemsToMenu(["fix"], cursor, menu)
    action = QAction("fix")
    action.setData((cursor, "fix"))
    typer.correctWord(action)

    # Open conjugation dialog.
    typer.openConjugate(cursor, "manger", True)


def test_events_keypress_and_context_menu(qapp, editor_module, monkeypatch):
    """Event handlers should process mouse, key, and context menu events."""
    editor, _tools = editor_module

    typer = editor.Typer(QMainWindow())
    typer.setPlainText("Hello world")

    # Prevent actual menu popups during tests.
    monkeypatch.setattr(QMenu, "exec", lambda *_args, **_kwargs: None)

    # Mouse press with Alt modifier should open suggestion menu.
    monkeypatch.setattr(QApplication, "keyboardModifiers", lambda: Qt.KeyboardModifier.AltModifier)
    mouse_event = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(1, 1),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.AltModifier,
    )
    typer.mousePressEvent(mouse_event)

    # Mouse release should route to default handler when no anchor.
    release_event = QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        QPointF(1, 1),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    typer.mouseReleaseEvent(release_event)

    # Key press with Control modifier triggers styling path.
    monkeypatch.setattr(QApplication, "keyboardModifiers", lambda: Qt.KeyboardModifier.ControlModifier)
    key_event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier, "b")
    typer.keyPressEvent(key_event)

    # Tab should attempt autocomplete if available.
    monkeypatch.setattr(QApplication, "keyboardModifiers", lambda: Qt.KeyboardModifier.NoModifier)
    tab_event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier, "\t")
    typer.keyPressEvent(tab_event)

    # Context menu event should build without raising.
    ctx_event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(1, 1))
    typer.contextMenuEvent(ctx_event)


def test_mime_data_and_view_events(qapp, editor_module):
    """Clipboard, resize, wheel, zoom, and clear behaviors should work."""
    editor, _tools = editor_module

    typer = editor.Typer(QMainWindow())
    typer.setPlainText("Mime")

    # Image mime data should be accepted and inserted.
    mime = QMimeData()
    image = QImage(5, 5, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.red)
    mime.setImageData(image)

    assert typer.canInsertFromMimeData(mime) is True
    typer.insertFromMimeData(mime)

    # Resize and wheel events should not raise.
    resize_event = QResizeEvent(typer.size(), typer.size())
    typer.resizeEvent(resize_event)

    wheel_event = QWheelEvent(
        QPointF(1, 1),
        QPointF(1, 1),
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.ControlModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )
    typer.wheelEvent(wheel_event)

    # Zoom helpers and clear should run without errors.
    typer.zoom(1)
    typer.zoom_to(12)
    typer.clear()


def test_highlighter_and_audio_map(qapp, editor_module):
    """Highlighter and audio map widgets should exercise core paths."""
    editor, _tools = editor_module

    doc = QTextDocument()
    doc.setPlainText("bad")

    highlighter = editor.TyperHighlighter(None, doc)
    highlighter.rehighlight()

    # User data should reflect a correction state for "bad".
    block_data = doc.firstBlock().userData()
    assert block_data is not None

    # Audio map should accept updates and paint.
    parent = QTextEdit()
    audio_map = editor.TyperAudioMap(parent)
    audio_map.setMap({0: (0, 5)})
    audio_map.addSolver({0: 0})
    assert audio_map.getSolver(0) == 0

    paint_event = QPaintEvent(audio_map.rect())
    audio_map.paintEvent(paint_event)


def test_highlighter_uses_grammar_manager(qapp, editor_module):
    """Grammar issues from the manager should produce highlight ranges."""
    editor, _tools = editor_module

    typer = editor.Typer(QMainWindow())
    typer.setPlainText("This are wrong.")

    called = {"count": 0}

    class DummyIssue:
        def __init__(self, start, length, severity):
            self.start = start
            self.length = length
            self.severity = severity

    class DummyGrammar:
        def issues_for_block(self, *_args, **_kwargs):
            called["count"] += 1
            return [DummyIssue(0, 4, 3)]

        def issue_at(self, *_args, **_kwargs):
            return None

    typer.grammar_manager = DummyGrammar()
    typer.W_syntaxHighlighter.rehighlight()

    block = typer.document().firstBlock()
    formats = block.layout().formats()
    assert any(fr.start == 0 and fr.length == 4 for fr in formats)
    assert called["count"] >= 1


def test_special_styles_and_insert_html(qapp, editor_module):
    """Special style parsing and HTML insertion should handle expected inputs."""
    editor, _tools = editor_module

    # Verify special style map creation for both style and insert_html actions.
    raw = [
        {"shortcut": "Alt+K", "action": "style", "toggle": "bold", "color": "#ff0000"},
        {"shortcut": "Alt+J", "action": "insert_html", "html": "<b>...</b>", "smart_space": True},
    ]
    style_map = editor.Typer._build_special_styles_map(raw)

    alt_mod = Qt.KeyboardModifier.AltModifier.value
    key_k = Qt.Key.Key_K.value
    key_j = Qt.Key.Key_J.value

    assert (alt_mod, key_k) in style_map
    assert style_map[(alt_mod, key_k)]["action"] == "style"
    assert (alt_mod, key_j) in style_map
    assert style_map[(alt_mod, key_j)]["action"] == "insert_html"

    # Invalid inputs should return an empty map.
    assert editor.Typer._build_special_styles_map("not json") == {}

    typer = editor.Typer(QMainWindow())
    typer.setPlainText("word")
    cursor = typer.textCursor()
    cursor.select(QTextCursor.SelectionType.WordUnderCursor)
    typer.setTextCursor(cursor)

    assert typer._insert_special_html("<b>...</b>", smart_space=True) is True
