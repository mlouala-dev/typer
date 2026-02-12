"""
Unit tests for UI.QuranWorker.

These tests build a minimal Qt environment, stub external dependencies
(`tools.G`, `tools.T`, `tools.translitteration`, `UI.BasicElements`, and
`win32api`), and exercise the dialog classes against a temporary SQLite
Quran database to validate behavior without the full application runtime.
"""
from __future__ import annotations

import importlib
import sqlite3
import sys
import types
import uuid

import pytest


pytest.importorskip("PyQt6")

from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtGui import QCloseEvent, QFont, QIcon, QKeyEvent
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication, QLabel, QLineEdit, QStyledItemDelegate, QTreeWidget
from PyQt6.QtSql import QSqlDatabase


@pytest.fixture(scope="session")
def qapp():
    """Provide a QApplication instance for Qt-related tests."""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _create_quran_db(path):
    """
    Create a minimal Quran SQLite database matching the schema expected by
    UI.QuranWorker and populate it with a small data set.
    """
    conn = sqlite3.connect(path)
    cur = conn.cursor()
    cur.execute(
        'CREATE TABLE surats ([Order] INTEGER, Name TEXT, Arabic TEXT, Trad TEXT, Revelation INTEGER, Place TEXT, Verses INTEGER)'
    )
    cur.execute(
        "CREATE TABLE quran (Surat INTEGER, Ayat INTEGER, Text TEXT)"
    )

    # Two surats with a few verses each.
    cur.execute("INSERT INTO surats VALUES (1, 'Fatiha', 'ARABIC_FATIHA', '', 1, 'Madina', 2)")
    cur.execute("INSERT INTO surats VALUES (2, 'Baqara', 'ARABIC_BAQ', '', 1, 'Mecca', 2)")
    cur.execute("INSERT INTO quran VALUES (1, 1, 'In the name')")
    cur.execute("INSERT INTO quran VALUES (1, 2, 'All praise')")
    cur.execute("INSERT INTO quran VALUES (2, 1, 'Alif Lam Mim')")
    cur.execute("INSERT INTO quran VALUES (2, 2, 'This is the book')")
    conn.commit()
    conn.close()


class _SqliteQuery:
    """Simple cursor wrapper mimicking QSqlQuery's next/value API."""

    def __init__(self, cursor):
        self._rows = cursor.fetchall()
        self._index = -1

    def next(self):
        self._index += 1
        return self._index < len(self._rows)

    def value(self, key):
        row = self._rows[self._index]
        if isinstance(key, int):
            return row[key]
        return row[key]


class _SqliteContext:
    """Context manager that exposes a QSqlDatabase-like exec API."""

    def __init__(self, path):
        self._path = path
        self._conn = None

    def __enter__(self):
        self._conn = sqlite3.connect(self._path)
        self._conn.row_factory = sqlite3.Row

        # Provide REGEXP support used by QuranSearch.preview.
        self._conn.create_function(
            "REGEXP",
            2,
            lambda pattern, value: value is not None and __import__("re").search(pattern, value) is not None,
        )
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._conn is not None:
            self._conn.close()

    def exec(self, sql):
        cursor = self._conn.execute(sql)
        return _SqliteQuery(cursor)


class _StubG:
    """Minimal stub for tools.G used by UI.QuranWorker."""

    def __init__(self, db_path):
        self._db_path = db_path

    def get_font(self, *args, **kwargs):
        """Return a basic font for widgets."""
        return QFont()

    def icon(self, name):
        """Return an empty icon placeholder."""
        return QIcon()

    def SQLConnection(self, _name):
        """Return a SQLite context for the test database."""
        return _SqliteContext(self._db_path)


class _StubT:
    """Minimal stub for tools.T used by UI.QuranWorker."""

    class Arabic:
        @staticmethod
        def wide_arabic_pattern(text):
            import re
            return re.escape(text)


class _StubBasicElements(types.ModuleType):
    """Minimal UI.BasicElements replacements for QuranWorker tests."""

    def __init__(self):
        super().__init__("UI.BasicElements")

        class SearchField(QLineEdit):
            """Line edit that emits keyPressed on key events."""

            keyPressed = pyqtSignal()

            def keyPressEvent(self, e):
                self.keyPressed.emit()
                super().keyPressEvent(e)

        class ArabicField(QLineEdit):
            """Arabic input field emitting keyPressed."""

            keyPressed = pyqtSignal()

            def keyPressEvent(self, e):
                self.keyPressed.emit()
                super().keyPressEvent(e)

        class ListWidget(QTreeWidget):
            """Tree widget wrapper with a no-op applyModels helper."""

            def __init__(self, parent=None, models=None):
                super().__init__(parent)
                self._models = models or []

            def applyModels(self, models):
                self._models = list(models)

        class AyatModelItem(QStyledItemDelegate):
            """Delegate placeholder for ayat column styling."""

            def __init__(self, font=None):
                super().__init__()
                self.font = font

        class NumberModelItem(QStyledItemDelegate):
            """Delegate placeholder for numeric columns."""

            def __init__(self):
                super().__init__()

        self.SearchField = SearchField
        self.ArabicField = ArabicField
        self.ListWidget = ListWidget
        self.AyatModelItem = AyatModelItem
        self.NumberModelItem = NumberModelItem


class _StubWin32Api(types.ModuleType):
    """Stub win32api module to satisfy imports."""

    def __init__(self):
        super().__init__("win32api")


def _install_quranworker_stubs(monkeypatch, db_path):
    """Install stub modules to satisfy UI.QuranWorker imports."""
    tools_mod = types.ModuleType("tools")
    tools_mod.G = _StubG(db_path)
    tools_mod.T = _StubT

    translit_mod = types.ModuleType("tools.translitteration")

    def translitterate(text):
        return text

    def get_arabic_numbers(text):
        return f"AR_{text}"

    translit_mod.translitterate = translitterate
    translit_mod.get_arabic_numbers = get_arabic_numbers

    basic_mod = _StubBasicElements()

    monkeypatch.setitem(sys.modules, "tools", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.G", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.T", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.translitteration", translit_mod)
    monkeypatch.setitem(sys.modules, "UI.BasicElements", basic_mod)
    monkeypatch.setitem(sys.modules, "win32api", _StubWin32Api())

    quranworker = importlib.import_module("UI.QuranWorker")
    quranworker = importlib.reload(quranworker)
    return quranworker, tools_mod


@pytest.fixture()
def quranworker_module(monkeypatch, tmp_path):
    """Provide UI.QuranWorker with stubbed dependencies and a temp database."""
    db_path = tmp_path / "quran.db"
    _create_quran_db(db_path)
    return _install_quranworker_stubs(monkeypatch, str(db_path)), str(db_path)


def _open_qsql_db(path):
    """Open a QSqlDatabase connection against the provided SQLite file."""
    connection_name = f"quran-test-{uuid.uuid4()}"
    db = QSqlDatabase.addDatabase("QSQLITE", connection_name)
    db.setDatabaseName(path)
    if not db.open():
        raise RuntimeError("Failed to open test QSqlDatabase")
    return db


def test_quranquote_init_preview_and_formatted(qapp, quranworker_module):
    """
    QuranQuote should load the database, preview a verse, and format results.
    """
    (quranworker, _), db_path = quranworker_module

    # Reset shared class state between tests.
    quranworker.QuranQuote.surats = []

    quote = quranworker.QuranQuote()
    db = _open_qsql_db(db_path)
    quote.init_db(db)

    # Trigger a preview for a known verse.
    quote.search_field.setText("1:1")
    quote.preview(None)

    assert "ARABIC_FATIHA" in quote.result_title.text()
    assert "In the name" in quote.result_ayat.text()

    formatted = quote.formatted(0, ["In the name"], "1:1")
    assert "ARABIC_FATIHA" in formatted
    assert "AR_1:1" in formatted


def test_quranquote_query_and_keypress_signals(qapp, quranworker_module, monkeypatch):
    """
    QuranQuote.query should resolve surats by name and keyPressEvent
    should emit the correct signals based on modifiers.
    """
    (quranworker, _), db_path = quranworker_module

    quranworker.QuranQuote.surats = []
    quote = quranworker.QuranQuote()
    db = _open_qsql_db(db_path)
    quote.init_db(db)

    surat, verses, cmd = quote.query("baq:1")
    assert surat == 1
    assert verses == ["Alif Lam Mim"]
    assert cmd == "2:1"

    quote.search_field.setText("1:1")

    insert_spy = QSignalSpy(quote.result_insert)
    reference_spy = QSignalSpy(quote.result_reference)
    goto_spy = QSignalSpy(quote.result_goto)

    # No modifier -> insert.
    monkeypatch.setattr(QApplication, "keyboardModifiers", lambda: Qt.KeyboardModifier.NoModifier)
    quote.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))
    assert len(insert_spy) == 1

    # Alt -> reference.
    quote.search_field.setText("1:1")
    monkeypatch.setattr(QApplication, "keyboardModifiers", lambda: Qt.KeyboardModifier.AltModifier)
    quote.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier))
    assert len(reference_spy) == 1

    # Ctrl -> goto.
    quote.search_field.setText("1:1")
    monkeypatch.setattr(QApplication, "keyboardModifiers", lambda: Qt.KeyboardModifier.ControlModifier)
    quote.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier))
    assert len(goto_spy) == 1


def test_quranquote_close_event_resets(qapp, quranworker_module):
    """
    QuranQuote.closeEvent should reset UI fields and close the database.
    """
    (quranworker, _), db_path = quranworker_module

    quranworker.QuranQuote.surats = []
    quote = quranworker.QuranQuote()
    db = _open_qsql_db(db_path)
    quote.init_db(db)

    quote.search_field.setText("1")
    quote.result_title.setText("Title")
    quote.result_ayat.setText("Ayat")

    quote.closeEvent(QCloseEvent())

    assert quote.search_field.text() == ""
    assert quote.result_title.text() == ""
    assert quote.result_ayat.text() == ""
    assert not db.isOpen()


def test_quransearch_preview_itemclick_and_close(qapp, quranworker_module, monkeypatch):
    """
    QuranSearch should return results, emit signals on click, and reset on close.
    """
    (quranworker, _), _db_path = quranworker_module

    search = quranworker.QuranSearch()
    search.propagateFont()

    # Trigger preview with a matching text.
    search.search_field.setText("In the")
    search.preview(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))

    assert search.result_view.topLevelItemCount() >= 1
    assert "verses found" in search.result_label.text()

    # Simulate clicking the first result with no modifier.
    item = search.result_view.topLevelItem(0)
    insert_spy = QSignalSpy(search.result_insert)
    monkeypatch.setattr(QApplication, "keyboardModifiers", lambda: Qt.KeyboardModifier.NoModifier)
    search.itemClicked(item, 0)
    assert len(insert_spy) == 1

    # Exercise show() and closeEvent() branches.
    search.show()
    search.closeEvent(QCloseEvent())
    assert search.search_field.text() == ""
    assert search.result_label.text() == ""
    assert search.result_view.topLevelItemCount() == 0
