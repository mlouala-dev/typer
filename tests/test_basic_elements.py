"""
Unit tests for UI.BasicElements.

These tests exercise the UI helpers, item delegates, and widgets in a
controlled Qt environment. External dependencies such as ``win32api`` are
stubbed to keep the tests deterministic and platform-friendly.
"""
import importlib
import sys
import pytest


pytest.importorskip("PyQt6")

from PyQt6.QtCore import QEvent, QRect, Qt
from PyQt6.QtGui import QFocusEvent, QFont, QImage, QKeyEvent, QPainter
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QStyle,
    QVBoxLayout,
    QWidget,
)
from PyQt6.QtTest import QSignalSpy


@pytest.fixture(scope="session")
def qapp():
    """Provide a QApplication instance for Qt-related tests."""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _load_basic_elements(monkeypatch):
    """Load UI.BasicElements with a stubbed ``win32api`` dependency."""
    calls = []

    class _StubWin32Api:
        """Minimal stub capturing keyboard layout changes."""
        @staticmethod
        def LoadKeyboardLayout(layout, flags):
            calls.append((layout, flags))
            return None

    # Ensure the module sees the stubbed win32api.
    monkeypatch.setitem(sys.modules, "win32api", _StubWin32Api)

    elements = importlib.import_module("UI.BasicElements")
    elements = importlib.reload(elements)
    return elements, calls


class _FakeIndex:
    """Simple index stub with row and data accessors."""

    def __init__(self, row, value):
        self._row = row
        self._value = value

    def row(self):
        return self._row

    def data(self):
        return self._value


def _make_index(text, row=0):
    """Create a lightweight index stub holding the provided text."""
    return _FakeIndex(row, text)


class _FakePainter:
    """Lightweight painter stub to exercise delegate paint logic safely."""

    def __init__(self):
        self._font = QFont()

    def fillRect(self, *_args, **_kwargs):
        return None

    def setFont(self, font):
        self._font = font
        return None

    def font(self):
        return self._font

    def setPen(self, *_args, **_kwargs):
        return None

    def drawText(self, *_args, **_kwargs):
        return None

    def save(self):
        return None

    def translate(self, *_args, **_kwargs):
        return None


class _FakeOption:
    """Minimal option stub providing rect and state attributes."""

    def __init__(self, rect, state):
        self.rect = rect
        self.state = state


def _paint_with_delegate(delegate, index, width=220, height=80):
    """Invoke a delegate's paint method using safe stubs."""
    painter = _FakePainter()

    # Provide only the fields used by the delegate implementations.
    option = _FakeOption(QRect(0, 0, width, height), QStyle.StateFlag.State_Enabled)

    # Execute the paint path under test.
    delegate.paint(painter, option, index)


def _paint_with_qt_painter(delegate, index, width=220, height=80):
    """Invoke a delegate's paint method using a real QPainter on a QImage."""
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.black)
    painter = QPainter(image)

    option = _FakeOption(QRect(0, 0, width, height), QStyle.StateFlag.State_Enabled)

    delegate.paint(painter, option, index)
    painter.end()


@pytest.fixture()
def basic_elements(monkeypatch):
    """Provide the UI.BasicElements module with stubbed dependencies."""
    return _load_basic_elements(monkeypatch)


def test_get_item_color_states(basic_elements):
    """get_item_color should respect row parity and state flags."""
    elements, _ = basic_elements

    # Even row base color.
    even = elements.get_item_color(0, QStyle.StateFlag.State_Enabled)
    assert even.getRgb()[:3] == (32, 32, 32)

    # Odd row base color.
    odd = elements.get_item_color(1, QStyle.StateFlag.State_Enabled)
    assert odd.getRgb()[:3] == (45, 45, 45)

    # Mouse-over should override.
    hover = elements.get_item_color(0, QStyle.StateFlag.State_MouseOver)
    assert hover.getRgb()[:3] == (42, 130, 218)

    # Selected should override when not hovered.
    selected = elements.get_item_color(0, QStyle.StateFlag.State_Selected)
    assert selected.getRgb()[:3] == (42, 81, 128)


def test_remove_layout_clears_widgets(qapp, basic_elements):
    """removeLayout should hide and delete widgets in a nested layout."""
    elements, _ = basic_elements

    parent = QWidget()
    layout = QVBoxLayout(parent)

    # Add widgets and a nested layout to exercise recursive removal.
    label = QLabel("Alpha", parent)
    nested = QHBoxLayout()
    nested_label = QLabel("Beta", parent)
    nested.addWidget(nested_label)

    layout.addWidget(label)
    layout.addLayout(nested)

    elements.removeLayout(layout)

    # Widgets should be hidden after removal.
    assert not label.isVisible()
    assert not nested_label.isVisible()


def test_delegate_painting_paths(qapp, basic_elements):
    """Delegates should paint without raising and handle their paths."""
    elements, _ = basic_elements

    # AyatModelItem paints RTL text.
    ayat = elements.AyatModelItem(font=QFont())
    _paint_with_delegate(ayat, _make_index("salam"))

    # MultiLineModelItem paints LTR text.
    multiline = elements.MultiLineModelItem(font=QFont())
    _paint_with_delegate(multiline, _make_index("Hello world"))

    # HighlightModelItem paints highlighted spans.
    highlight = elements.HighlightModelItem(font=QFont(), highlight="mid")
    _paint_with_delegate(highlight, _make_index("startmidend"))
    _paint_with_delegate(highlight, _make_index("no-highlight"))

    # NumberModelItem renders centered numeric text.
    number = elements.NumberModelItem()
    _paint_with_delegate(number, _make_index("123"))

    # HtmlModelItem renders HTML content.
    html = elements.HtmlModelItem(font=QFont())
    _paint_with_qt_painter(html, _make_index("<b>Bold</b>"))


def test_line_layout_builds_widgets(qapp, basic_elements):
    """LineLayout should build widgets and apply text to checkboxes."""
    elements, _ = basic_elements

    parent = QWidget()
    checkbox = QCheckBox(parent)
    editor = QLineEdit(parent)

    layout = elements.LineLayout(parent, "Check me", checkbox, "Label", editor)

    # Checkbox should inherit the text of the previous string.
    assert checkbox.text() == "Check me"

    # The internal widgets list should include checkbox, label, and editor.
    assert len(layout.widgets) == 3
    assert isinstance(layout.widgets[0], QCheckBox)
    assert isinstance(layout.widgets[1], QLabel)
    assert isinstance(layout.widgets[2], QLineEdit)


def test_list_widget_apply_models(qapp, basic_elements):
    """ListWidget should attach delegates to the requested columns."""
    elements, _ = basic_elements

    parent = QWidget()
    model_a = elements.AyatModelItem(parent=parent, font=QFont())
    model_b = elements.MultiLineModelItem(parent=parent, font=QFont())

    widget = elements.ListWidget(parent, models=(model_a, model_b))

    assert widget.itemDelegateForColumn(0) is model_a
    assert widget.itemDelegateForColumn(1) is model_b


def test_search_field_emits_signals(qapp, basic_elements):
    """SearchField should emit keyPressed and enterPressed signals."""
    elements, _ = basic_elements

    field = elements.SearchField()
    key_spy = QSignalSpy(field.keyPressed)
    enter_spy = QSignalSpy(field.enterPressed)

    # Regular key press should emit only keyPressed.
    event_a = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier)
    field.keyPressEvent(event_a)
    assert len(key_spy) == 1
    assert len(enter_spy) == 0

    # Return key press should emit both signals.
    event_ret = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    field.keyPressEvent(event_ret)
    assert len(key_spy) == 2
    assert len(enter_spy) == 1


def test_radio_group_box_selection(qapp, basic_elements):
    """RadioGroupBox should keep selection helpers in sync."""
    elements, _ = basic_elements

    layout = QVBoxLayout()
    group = elements.RadioGroupBox(layout, title="Options", widgets=["A", "B", "C"])

    # The first item should be selected by default.
    assert group.selection().text() == "A"
    assert group.selectionIndex() == 0

    # Selecting another should update selection helpers.
    group.items[2].setChecked(True)
    assert group.selection().text() == "C"
    assert group.selectionIndex() == 2


def test_arabic_field_keyboard_layout_calls(qapp, basic_elements):
    """ArabicField should switch keyboard layouts on focus in/out."""
    elements, calls = basic_elements

    field = elements.ArabicField()

    # Trigger focus in/out events and verify win32api calls.
    field.focusInEvent(QFocusEvent(QEvent.Type.FocusIn))
    field.focusOutEvent(QFocusEvent(QEvent.Type.FocusOut))

    assert calls == [("00000401", 1), ("0000040c", 1)]
