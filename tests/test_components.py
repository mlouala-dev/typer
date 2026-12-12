"""
Unit tests for UI.Components.

These tests create a controlled Qt environment and stub external dependencies
(`tools.G`, `tools.S`, `tools.styles`, and `UI.Dialogs`) so UI components can be
instantiated and exercised without the full application runtime.
"""
import importlib
import sys
import types
import time as _time

import pytest


pytest.importorskip("PyQt6")

from PyQt6.QtCore import QEvent, QPointF, Qt, QTimerEvent
from PyQt6.QtGui import QAction, QFont, QIcon, QMouseEvent, QPixmap, QTextCursor, QTextDocument
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication, QLabel, QMainWindow, QMenu


@pytest.fixture(scope="session")
def qapp():
    """Provide a QApplication instance for Qt-related tests."""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class _StubG:
    """Minimal stub for tools.G used by UI.Components."""

    __app__ = "Typer"

    def __init__(self):
        # Build actions with stable object names.
        self.SHORTCUT = {}
        for name in [
            "new",
            "open",
            "save",
            "saveas",
            "ref",
            "pdf",
            "html",
            "find",
            "listen",
            "note",
            "tahsin",
            "navigator",
            "viewer",
            "bookmark",
            "settings",
            "quran_search",
            "quran_insert",
            "book_jumper",
            "hadith_search",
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
        ]:
            action = QAction(name)
            action.setObjectName(name)
            self.SHORTCUT[name] = action

    def get_font(self, scale=1.0, italic=False):
        """Return a basic QFont, optionally italicized."""
        font = QFont()
        font.setItalic(bool(italic))
        return font

    def pixmap(self, name, size=10):
        """Return a simple in-memory pixmap of the given size."""
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        return pix

    def icon(self, name):
        """Return an empty QIcon placeholder."""
        return QIcon()

    def log(self, fn):
        """Decorator stub that returns the original function unchanged."""
        def wrapper(*args, **kwargs):
            return fn(*args, **kwargs)
        return wrapper

    def exception(self, exc):
        """No-op exception handler used by TopicsBar."""
        return None


class _StubPool:
    """Stub thread pool object for status bar progress display."""
    def __init__(self):
        self.jobs = ["job-a", "job-b"]

    def activeThreadCount(self):
        return len(self.jobs)


class _StubTopics:
    """Stub topics store used by TopicsBar."""
    def __init__(self):
        self.pages = {1: {"alpha", "beta"}}


class _StubBookmap:
    """Minimal bookmap stub for breadcrumbs navigation."""
    class _Kitab:
        def __init__(self, kid, name, page, abwab):
            self.id = kid
            self.name = name
            self.page = page
            self.abwab = abwab

        def getBab(self, bid):
            for b in self.abwab:
                if b.id == bid:
                    return b
            raise KeyError(bid)

    class _Bab:
        def __init__(self, bid, name, page):
            self.id = bid
            self.name = name
            self.page = page

    class _Page:
        def __init__(self, kid, bid):
            self.kid = kid
            self.bid = bid

    class _Hadith:
        def __init__(self, sub_id, content):
            self.sub_id = sub_id
            self.content = content

    def __init__(self):
        bab = self._Bab(10, "Bab 10", 5)
        self.kutub = {1: self._Kitab(1, "Kitab 1", 1, [bab])}
        self.pages = {1: self._Page(1, 10)}

    def getKitab(self, kid):
        return self.kutub[kid]

    def getPage(self, page):
        return self.pages.get(page)

    def getHadithByPage(self, page):
        return [self._Hadith(3, "A long hadith snippet that is truncated.")]


class _StubS:
    """Minimal stub for tools.S used by UI.Components."""
    class GLOBAL:
        toolbar_size = 35
        text_toolbar_size = 20

    POOL = _StubPool()

    class LOCAL:
        PDF = True
        BOOKMAP = _StubBookmap()
        TOPICS = _StubTopics()
        page = 1


class _StubStyles:
    """Stub styles object with minimal IDs for Summary parsing."""
    class _Style:
        def __init__(self, sid):
            self.id = sid

    Header = _Style(1)
    Ayat = _Style(2)
    Title = _Style(3)
    Subtitle = _Style(4)


class _StubTopicsDialog:
    """Dialog stub that exposes showTopics used by TopicsBar."""
    def __init__(self, parent=None, bar=None):
        self.parent = parent
        self.bar = bar

    def showTopics(self):
        return None


def _install_component_stubs(monkeypatch):
    """Install stub modules to satisfy UI.Components imports."""
    tools_mod = types.ModuleType("tools")
    tools_mod.G = _StubG()
    tools_mod.S = _StubS

    styles_mod = types.ModuleType("tools.styles")
    styles_mod.Styles = _StubStyles

    dialogs_mod = types.ModuleType("UI.Dialogs")
    dialogs_mod.TopicsDialog = _StubTopicsDialog

    monkeypatch.setitem(sys.modules, "tools", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.styles", styles_mod)
    monkeypatch.setitem(sys.modules, "UI.Dialogs", dialogs_mod)

    # Ensure submodule references resolve correctly.
    monkeypatch.setitem(sys.modules, "tools.G", tools_mod)
    monkeypatch.setitem(sys.modules, "tools.S", tools_mod)

    components = importlib.import_module("UI.Components")
    components = importlib.reload(components)
    return components, tools_mod


@pytest.fixture()
def components_module(monkeypatch):
    """Provide UI.Components with stubbed dependencies."""
    return _install_component_stubs(monkeypatch)


def test_splash_screen_progress_and_fonts(qapp, components_module, monkeypatch):
    """SplashScreen should update labels, progress bar, and font settings."""
    components, _ = components_module

    # Speed up the test by skipping the sleep in progress().
    monkeypatch.setattr(components.time, "sleep", lambda *_: None)

    splash = components.SplashScreen(title="v1")
    splash.propagateFont()
    splash.progress(42, "Loading...")

    assert splash.title.text() == "Typer v1"
    assert splash.message.text() == "Loading..."
    assert splash.progress_bar.value() == 42


def test_toolbar_insert_and_resize(qapp, components_module):
    """Toolbar should create buttons, store them, and resize correctly."""
    components, tools_mod = components_module

    toolbar = components.Toolbar()
    action = tools_mod.G.SHORTCUT["new"]
    toolbar.insertButton(action)

    assert action.objectName() in toolbar.buttons
    button = toolbar.buttons[action.objectName()]

    toolbar.applySize(40)
    assert toolbar.height() == 40
    assert button.width() == 35


def test_main_and_text_toolbar_buttons(qapp, components_module):
    """MainToolbar and TextToolbar should insert expected actions."""
    components, _ = components_module

    main_toolbar = components.MainToolbar()
    text_toolbar = components.TextToolbar()

    # Check representative buttons exist.
    for name in ["new", "open", "save", "quran_search", "hadith_search"]:
        assert name in main_toolbar.buttons

    for name in ["bold", "italic", "underline", "h1", "list_bullet", "zoom_reset"]:
        assert name in text_toolbar.buttons


def test_summary_build_and_highlight(qapp, components_module):
    """Summary should build tree items and update highlight based on cursor."""
    components, _ = components_module

    doc = QTextDocument()
    doc.setPlainText("Header\nTitle\nSubtitle \u26A0note\u26A0")

    # Assign userState ids to blocks to simulate styles.
    doc.findBlockByNumber(0).setUserState(components.Styles.Header.id)
    doc.findBlockByNumber(1).setUserState(components.Styles.Title.id)
    doc.findBlockByNumber(2).setUserState(components.Styles.Subtitle.id)

    class _DummyWin(QMainWindow):
        """Window stub exposing a currentCursor method."""
        def __init__(self, document):
            super().__init__()
            self._cursor = QTextCursor(document)

        def currentCursor(self):
            return self._cursor

    summary = components.Summary(parent=_DummyWin(doc))
    summary.show()
    summary.build(doc)

    # Verify that a closest item can be resolved.
    assert summary.findClosest(0) is not None

    # Update highlight should select the closest item.
    summary.updateSummaryHighLight()
    selected = summary.selectedItems()
    assert len(selected) == 1


def test_summary_click_emits_signal(qapp, components_module):
    """Summary should emit its clicked signal with the block index."""
    components, _ = components_module

    summary = components.Summary()
    tree_item = components.QTreeWidgetItem(["Header"])
    tree_item.setData(0, Qt.ItemDataRole.UserRole, 7)

    spy = QSignalSpy(summary.clicked)
    summary.summaryClick(tree_item, 0)

    assert len(spy) == 1
    assert spy[0][0] == 7


def test_status_bar_updates(qapp, components_module):
    """StatusBar should update progress, save state, and recording info."""
    components, _ = components_module

    status = components.StatusBar()

    status.updateStatus(10, "Working")
    assert not status.progress.isHidden()
    assert status.label.text() == "Working"

    status.updateSavedState(0)
    assert not status.not_saved_icon.isHidden()

    status.updateSavedState(2)
    assert not status.saved_icon.isHidden()

    status.updateRecording(75)
    assert "01:15" in status.record_status.text()

    status.setRecordingState(True)
    assert not status.record_status.isHidden()
    assert not status.record_volume.isHidden()

    # Simulate timer event to toggle processing icon pixmap.
    status.timerEvent(QTimerEvent(1))

    status.loadingState(2)
    assert not status.processing_icon.isHidden()

    status.loadingState(0)
    assert status.processing_icon.isHidden()


def test_breadcrumbs_levels_and_menu(qapp, components_module, monkeypatch):
    """BreadCrumbs should set levels and build menus for navigation."""
    components, _ = components_module

    breadcrumbs = components.BreadCrumbs()
    breadcrumbs.setLevel(1, "Kitab 1", 1)
    breadcrumbs.setLevel(2, "Bab 10", 10)
    breadcrumbs.setLevel(3, "Hadith", 3)

    assert breadcrumbs.l1.t == "Kitab 1"
    assert breadcrumbs.l2.t == "Bab 10"
    assert breadcrumbs.l3.t == "Hadith"

    # Stub QMenu to capture added actions without showing UI.
    captured = {}

    def _menu_factory():
        menu = QMenu()
        # Disable actual UI popup in test runs.
        menu.exec = lambda *_args, **_kwargs: None
        captured["menu"] = menu
        return menu

    monkeypatch.setattr(components, "QMenu", _menu_factory)

    # Trigger level 1 menu creation.
    event = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(1, 1),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    breadcrumbs.crumbPressed(event, 1, 1)
    assert len(captured["menu"].actions()) > 0


def test_topics_bar_change_page(qapp, components_module):
    """TopicsBar should update the overview label with topics for a page."""
    components, _ = components_module

    topics = components.TopicsBar()
    topics.changePage(1)

    assert "alpha" in topics.topic_overview.text()

    # Missing page should clear the text.
    topics.changePage(999)
    assert topics.topic_overview.text() == ""
