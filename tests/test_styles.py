"""
Tests for tools.styles module.

This suite validates style application, matching behavior, and shortcut mappings.
"""
import pytest


pytest.importorskip("PyQt6")

from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QTextBlockFormat, QTextCharFormat, QTextDocument, QTextCursor
from PyQt6.QtCore import Qt

from tools import styles


@pytest.fixture(scope="session")
def qapp():
    """Provide a QApplication instance for Qt-related tests."""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _block_and_char():
    doc = QTextDocument()
    cursor = QTextCursor(doc)
    return cursor.blockFormat(), cursor.blockCharFormat()


@pytest.mark.parametrize(
    "style, expected_size, bold, italic, underline, align, direction",
    [
        (styles.Styles.Default, None, False, False, False, None, None),
        (styles.Styles.Header, 21.0, True, False, False, Qt.AlignmentFlag.AlignCenter, None),
        (styles.Styles.Title, 19.0, True, True, False, Qt.AlignmentFlag.AlignLeft, None),
        (styles.Styles.Subtitle, 17.0, True, False, False, Qt.AlignmentFlag.AlignLeft, None),
        (styles.Styles.SuratAR, 40.0, True, False, False, Qt.AlignmentFlag.AlignCenter, Qt.LayoutDirection.LeftToRight),
        (styles.Styles.Kitab, 40.0, True, False, False, Qt.AlignmentFlag.AlignCenter, Qt.LayoutDirection.LeftToRight),
        (styles.Styles.Bab, 30.0, True, False, False, Qt.AlignmentFlag.AlignCenter, Qt.LayoutDirection.RightToLeft),
        (styles.Styles.Hadith, 21.0, False, False, False, Qt.AlignmentFlag.AlignCenter, Qt.LayoutDirection.RightToLeft),
        (styles.Styles.SuratFR, 30.0, True, False, False, Qt.AlignmentFlag.AlignCenter, Qt.LayoutDirection.LeftToRight),
        (styles.Styles.SuratOrnament, None, None, None, None, Qt.AlignmentFlag.AlignCenter, Qt.LayoutDirection.LeftToRight),
        (styles.Styles.Ayat, 17.0, True, False, False, Qt.AlignmentFlag.AlignCenter, Qt.LayoutDirection.RightToLeft),
    ],
)
def test_style_apply_sets_expected_formats(qapp, style, expected_size, bold, italic, underline, align, direction):
    """Apply styles to formats and validate key attributes."""
    block, char = _block_and_char()
    style.applyStyle(block, char)

    if align is not None:
        assert block.alignment() == align
    if direction is not None:
        assert block.layoutDirection() == direction
    if expected_size is not None:
        assert char.fontPointSize() == pytest.approx(expected_size)
    if bold is not None:
        assert char.font().bold() is bold
    if italic is not None:
        assert char.font().italic() is italic
    if underline is not None:
        assert char.font().underline() is underline


def test_apply_style_accepts_cursor_and_block(qapp):
    """Ensure applyStyle handles QTextCursor and QTextBlock inputs."""
    doc = QTextDocument()
    doc.setHtml('<html><body><p>Salam</p></body></html>')
    cursor = QTextCursor(doc)
    cursor.select(QTextCursor.SelectionType.Document)

    styles.Styles.Header.applyStyle(cursor)
    assert cursor.blockFormat().alignment() == Qt.AlignmentFlag.AlignCenter

    block = cursor.block()
    styles.Styles.Title.applyStyle(block)
    assert block.blockFormat().alignment() == Qt.AlignmentFlag.AlignLeft


def test_matching_props_and_eq(qapp):
    """Verify matching_props and __eq__ use block userState."""
    doc = QTextDocument()
    cursor = QTextCursor(doc)
    cursor.setBlockFormat(cursor.blockFormat())
    block = cursor.block()

    block.setUserState(styles.Styles.Title.id)
    block_format = block.blockFormat()
    if hasattr(block_format, "setHeadingLevel"):
        block_format.setHeadingLevel(styles.Styles.Title.heading_level)
        cursor.setBlockFormat(block_format)
    assert styles.Styles.Title.matching_props(block) is True
    assert styles.Styles.Title == block
    assert styles.Styles.Header.matching_props(block) is False


def test_styles_shortcut_mapping(qapp):
    """Validate that shortcut mapping points to expected style instances."""
    mapping = styles.Styles_Shortcut
    assert mapping[Qt.Key.Key_Ampersand] is styles.Styles.Header
    assert mapping[Qt.Key.Key_Eacute] is styles.Styles.Title
    assert mapping[Qt.Key.Key_QuoteDbl] is styles.Styles.Subtitle
    assert mapping[39] is styles.Styles.Ayat
