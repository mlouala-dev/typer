"""
Unit tests for UI.HadithWorker.

These tests build a minimal Qt environment and stub external dependencies
(`tools.G`, `tools.S`, `tools.T`, and `UI.BasicElements`) so the worker and
search UI can be exercised without the full application runtime.
"""
from __future__ import annotations

import importlib
import sqlite3
import sys
import types
from pathlib import Path

import pytest


pytest.importorskip("PyQt6")

from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QCloseEvent, QFont, QIcon, QMouseEvent
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication

from tools.G import open_data


@pytest.fixture(scope="session")
def qapp():
    """Provide a QApplication instance for Qt-related tests."""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _Shortcut:
    """Simple shortcut placeholder with hint/icon attributes."""

    def __init__(self, hint, icon_name):
        self.hint = hint
        self.icon_name = icon_name


class _StubG:
    """Minimal stub for tools.G used by UI.HadithWorker."""

    open_data = staticmethod(open_data)

    def __init__(self, db_path: Path):
        self._db_path = db_path
        self.SHORTCUT = {"hadith_search": _Shortcut("Hadith Search", "hadith")}

    def tr(self, key: str, **kwargs) -> str:
        return key.format(**kwargs) if kwargs else key

    def rsc_path(self, name: str) -> str:
        if name.endswith("hadith.db"):
            return str(self._db_path)
        return name

    def get_font(self, *_args, **_kwargs):
        return QFont()

    def icon(self, _name: str):
        return QIcon()


class _StubPool:
    """Thread pool stub that runs jobs immediately."""

    def start(self, job, *args, **kwargs):
        if not hasattr(job, "done"):
            job.done = lambda *_a, **_k: None
        if hasattr(job, "run"):
            job.run()


class _StubS:
    """Minimal stub for tools.S used by HadithSearch."""

    POOL = _StubPool()


class _StubT:
    """Minimal stub for tools.T used by Hadith and search logic."""

    class Arabic:
        @staticmethod
        def clean(text: str) -> str:
            return text

    class Regex:
        import re as _re

        simple_quotes = _re.compile(r"[\u2019`]")
        double_quotes = _re.compile(r"[\u201c\u201d]")
        match_SAWS = _re.compile(r"\(\ufdfa\)")


class _StubBasicElements(types.ModuleType):
    """Minimal UI.BasicElements replacement for tests."""

    def __init__(self):
        super().__init__("UI.BasicElements")
        from PyQt6.QtCore import pyqtSignal
        from PyQt6.QtWidgets import QHBoxLayout, QLineEdit, QStyledItemDelegate, QTreeWidget

        class ListWidget(QTreeWidget):
            """Tree widget wrapper with a no-op applyModels helper."""

            def __init__(self, parent=None, models=None):
                super().__init__(parent)
                self._models = models or []

            def applyModels(self, models):
                self._models = list(models)

        class ArabicField(QLineEdit):
            """Line edit that exposes enterPressed like in app code."""

            enterPressed = pyqtSignal()

            def keyPressEvent(self, e):
                if e.key() == Qt.Key.Key_Return:
                    self.enterPressed.emit()
                super().keyPressEvent(e)

        class LineLayout(QHBoxLayout):
            """Layout helper accepting widgets or label text."""

            def __init__(self, parent=None, *widgets):
                super().__init__()
                for w in widgets:
                    if isinstance(w, str):
                        from PyQt6.QtWidgets import QLabel

                        self.addWidget(QLabel(w))
                    else:
                        self.addWidget(w)

        class AyatModelItem(QStyledItemDelegate):
            def __init__(self, font=None):
                super().__init__()
                self.font = font

        class MultiLineModelItem(QStyledItemDelegate):
            def __init__(self, font=None):
                super().__init__()
                self.font = font

        class NumberModelItem(QStyledItemDelegate):
            def __init__(self, font=None):
                super().__init__()
                self.font = font

        class HtmlModelItem(QStyledItemDelegate):
            def __init__(self, font=None):
                super().__init__()
                self.font = font

        self.ListWidget = ListWidget
        self.ArabicField = ArabicField
        self.LineLayout = LineLayout
        self.AyatModelItem = AyatModelItem
        self.MultiLineModelItem = MultiLineModelItem
        self.NumberModelItem = NumberModelItem
        self.HtmlModelItem = HtmlModelItem


def _build_hadith_db(path: Path) -> None:
    """Create a minimal hadith database used by HadithSearch.Loader."""
    conn = sqlite3.connect(path)
    cur = conn.cursor()
    cur.execute("CREATE TABLE books (id INTEGER, name TEXT)")
    cur.execute("CREATE TABLE entities (id INTEGER, name TEXT, type INTEGER)")
    cur.execute(
        "CREATE TABLE hadiths (id INTEGER, book_id INTEGER, book INTEGER, hadith TEXT, grade TEXT, entities TEXT)"
    )
    cur.execute("INSERT INTO books VALUES (1, 'Sahih')")
    cur.execute("INSERT INTO entities VALUES (1, 'Ali', 0)")
    cur.execute("INSERT INTO hadiths VALUES (1, 1, 1, 'Hello Ali', 'Good', '1')")
    conn.commit()
    conn.close()


@pytest.fixture()
def hadith_module(tmp_path, monkeypatch):
    """Import UI.HadithWorker with stubbed dependencies."""
    hadith_db = tmp_path / "hadith.db"
    _build_hadith_db(hadith_db)

    g_mod = _StubG(hadith_db)
    s_mod = _StubS
    t_mod = _StubT
    basic_mod = _StubBasicElements()

    tools_pkg = types.ModuleType("tools")
    tools_pkg.G = g_mod
    tools_pkg.S = s_mod
    tools_pkg.T = t_mod

    monkeypatch.setitem(sys.modules, "tools", tools_pkg)
    monkeypatch.setitem(sys.modules, "tools.G", g_mod)
    monkeypatch.setitem(sys.modules, "tools.S", s_mod)
    monkeypatch.setitem(sys.modules, "tools.T", t_mod)
    monkeypatch.setitem(sys.modules, "UI.BasicElements", basic_mod)

    module = importlib.import_module("UI.HadithWorker")
    module = importlib.reload(module)

    return module


def test_hadith_entity_clean_and_contains(qapp, hadith_module):
    """Hadith should normalize text and support entity matching."""
    module = hadith_module

    book = module.Book(1, "Sahih")
    entity = module.Entity(1, "Ali", 0)
    hadith = module.Hadith(1, "Hello Ali", "Good", book, {entity})

    assert "Ali" in hadith.toPlainText()
    assert hadith.hasEntity(entity)
    assert "Ali" in hadith


def test_hadith_clean_and_html(qapp, hadith_module):
    """Hadith.clean should normalize quotes and SAWS marker, with HTML output."""
    module = hadith_module

    book = module.Book(1, "Sahih")
    entity = module.Entity(1, "Ali", 0)
    raw = "Quote \u2019double\u201c (\ufdfa)"
    hadith = module.Hadith(2, raw, "Sound", book, {entity})

    assert "'" in hadith.hadith
    assert '"' in hadith.hadith
    assert "(\ufdfa)" not in hadith.hadith
    assert "Sound" in hadith.toHtml()


def test_entity_filter_signals(qapp, hadith_module):
    """EntityFilter should emit selection and clear signals."""
    module = hadith_module

    filt = module.EntityFilter(arabic=False, type=2)
    entity = module.Entity(1, "Ali", 2)
    filt.addEntities([entity])

    selected = QSignalSpy(filt.entitySelected)
    cleared = QSignalSpy(filt.filterCleared)

    filt.setCurrentIndex(1)
    assert len(selected) == 1

    filt.setEditText("")
    assert len(cleared) >= 1


def test_hadith_search_refresh_and_search(qapp, hadith_module):
    """HadithSearch should load data, apply filters, and search results."""
    module = hadith_module

    search = module.HadithSearch()
    search.search_field.setText("Ali")
    search.searchResults()

    # Should produce at least one result item.
    assert search.result_view.topLevelItemCount() >= 1

    # Trigger item click and verify signal payload.
    item = search.result_view.topLevelItem(0)
    spy = QSignalSpy(search.result_click)
    search._prompt_insert_options = lambda: (True, True, False)
    search.itemClicked(item, 0)

    assert len(spy) == 1
    assert "Ali" in spy[0][0]


def test_hadith_search_close_resets(qapp, hadith_module):
    """HadithSearch should clear filters and results on close."""
    module = hadith_module

    search = module.HadithSearch()
    search.search_field.setText("Ali")
    search.searchResults()

    search.closeEvent(QCloseEvent())

    assert search.search_field.text() == ""
    assert search.result_label.text() == ""
    assert search.result_view.topLevelItemCount() == 0


def test_hadith_insert_dialog_selections(qapp, hadith_module):
    """HadithInsertDialog should report checkbox selections."""
    module = hadith_module

    dialog = module.HadithInsertDialog()
    dialog.number_check.setChecked(False)
    dialog.text_check.setChecked(True)
    dialog.grade_check.setChecked(True)

    assert dialog.selections() == (False, True, True)


def test_hadith_search_filters_trigger_search(qapp, hadith_module, monkeypatch):
    """applyFilter/removeFilter should update filters and trigger search."""
    module = hadith_module

    search = module.HadithSearch()

    calls = {"count": 0}

    def _fake_search():
        calls["count"] += 1

    monkeypatch.setattr(search, "searchResults", _fake_search)

    search.applyFilter(1, -2)
    assert calls["count"] == 1
    assert search.filters[-2] is not None

    search.removeFilter(-2)
    assert calls["count"] == 2
    assert search.filters[-2] is None


def test_hadith_search_resize_columns(qapp, hadith_module):
    """HadithSearch should update columns on resize/show."""
    module = hadith_module

    search = module.HadithSearch()
    search.resize(800, 600)
    search.resizeEvent(None)
    search.show()

    assert search.result_view.columnWidth(0) == 50
    assert search.result_view.columnWidth(1) == 40
