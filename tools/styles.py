# بسم الله الرحمان الرحيم
"""
Text style definitions and application helpers for the Typer editor.

This module centralizes paragraph and character formatting presets used by the
application, as well as the keyboard shortcuts that map to those presets.
"""
from PyQt6.QtGui import QTextBlockFormat, QTextCharFormat, QFont, QTextCursor, QTextBlock, QBrush, QColor
from PyQt6.QtCore import Qt

from tools import G, T


class TyperStyle:
    """
    Base style implementation for Typer editor blocks.

    Subclasses override :meth:`apply` to customize paragraph and character
    formatting. Instances are typically accessed through :class:`Styles`.
    """
    # Unique identifier stored in QTextBlock.userState().
    id = 0
    # Optional list of valid child style names for structural constraints.
    children = []
    # Optional heading level for HTML <h1>-<h6> blocks (0 = not a heading).
    heading_level = 0

    def applyStyle(self, *args):
        """
        Apply a style given flexible input types.

        This is a convenience wrapper used by the app and input widgets. It
        accepts either:
        - A ``QTextCursor`` instance
        - A ``QTextBlock`` instance
        - ``(QTextBlockFormat, QTextCharFormat)``

        Parameters
        ----------
        *args:
            One of the supported input forms described above.
        """
        def _reset_heading_level(block_format: QTextBlockFormat):
            """
            Ensure heading level is cleared before applying a style.

            This prevents heading tags from leaking onto non-heading styles.
            """
            if hasattr(block_format, "setHeadingLevel"):
                block_format.setHeadingLevel(0)

        # Forward to the subclass apply() based on argument type and
        # re-apply the mutated formats back to the source.
        if len(args) == 1:
            tc = args[0]
            if isinstance(tc, QTextCursor):
                # Cursor: apply based on cursor's current block and char format.
                block_format = tc.blockFormat()
                char_format = tc.blockCharFormat()
                _reset_heading_level(block_format)
                self.apply(block_format, char_format)
                tc.setBlockFormat(block_format)
                tc.setBlockCharFormat(char_format)

            elif isinstance(tc, QTextBlock):
                # Block: apply based on block and its stored char format.
                cursor = QTextCursor(tc)
                block_format = tc.blockFormat()
                char_format = tc.charFormat()
                _reset_heading_level(block_format)
                self.apply(block_format, char_format)
                cursor.setBlockFormat(block_format)
                cursor.setBlockCharFormat(char_format)

        # Two args implies (QTextBlockFormat, QTextCharFormat).
        elif len(args) == 2:
            block_format, char_format = args
            _reset_heading_level(block_format)
            self.apply(block_format, char_format)

    def apply(self, block: QTextBlockFormat, textchar: QTextCharFormat):
        """
        Apply the base (default) style to the provided formats.

        Subclasses should override this method to customize paragraph or
        character formatting.

        Parameters
        ----------
        block:
            The paragraph/block format to mutate.
        textchar:
            The character format to mutate.
        """
        block: QTextBlockFormat
        textchar: QTextCharFormat

        # Reset block to the application's baseline paragraph format.
        T.QOperator.ApplyDefault.BlockFormat(block)

        # Normalize character formatting to the application's default font.
        f = textchar.font()
        f.setPointSizeF(G.get_font().pointSizeF())
        f.setItalic(False)
        f.setBold(False)
        # f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)

        textchar.setFont(f)
        textchar.setFontPointSize(f.pointSize())
        textchar.setFont(f)

    def matching_props(self, block: QTextBlock) -> bool:
        """
        Check whether a text block matches this style.

        Parameters
        ----------
        block:
            The block to compare against this style.

        Returns
        -------
        bool
            ``True`` if the block's ``userState`` matches this style's id.
        """
        if self.heading_level:
            try:
                if block.blockFormat().headingLevel() != self.heading_level:
                    return False
            except AttributeError:
                # headingLevel not supported; fall back to userState only.
                pass
        return self.id == block.userState()

    def __eq__(self, other):
        """
        Equality comparison based on :meth:`matching_props`.

        Parameters
        ----------
        other:
            Expected to be a ``QTextBlock`` for comparison.
        """
        return self.matching_props(other)


class Header(TyperStyle):
    """
    Heading style mapped to the Alt+1 shortcut.
    """
    id = 1
    heading_level = 1
    children = ['Title', 'SubTitle']

    def apply(self, block: QTextBlockFormat, textchar: QTextCharFormat):
        # Centered, bold, large header.
        block.setAlignment(Qt.AlignmentFlag.AlignCenter)
        block.setHeadingLevel(1)

        f = textchar.font()
        f.setBold(True)
        f.setItalic(False)
        f.setUnderline(False)
        textchar.setFont(f)
        textchar.setFontPointSize(21.0)


class Title(TyperStyle):
    """
    Title style mapped to the Alt+2 shortcut.
    """
    id = 2
    heading_level = 2
    children = ['Subtitle']

    def apply(self, block: QTextBlockFormat, textchar: QTextCharFormat):
        # Left-aligned, bold + italic title.
        block.setAlignment(Qt.AlignmentFlag.AlignLeft)
        block.setHeadingLevel(2)

        f = textchar.font()
        f.setBold(True)
        f.setItalic(True)
        f.setUnderline(False)

        textchar.setFont(f)
        textchar.setFontPointSize(19.0)


class Subtitle(TyperStyle):
    """
    Subtitle style mapped to the Alt+3 shortcut.
    """
    id = 3
    heading_level = 3

    def apply(self, block: QTextBlockFormat, textchar: QTextCharFormat):
        # Left-aligned, bold subtitle.
        block.setAlignment(Qt.AlignmentFlag.AlignLeft)
        block.setHeadingLevel(3)

        f = textchar.font()
        f.setBold(True)
        f.setItalic(False)
        f.setUnderline(False)
        textchar.setFont(f)
        textchar.setFontPointSize(17.0)


class Heading4(TyperStyle):
    """
    Heading 4 style mapped to the Alt+4 shortcut.
    """
    id = 4
    heading_level = 4

    def apply(self, block: QTextBlockFormat, textchar: QTextCharFormat):
        # Left-aligned, bold, smaller heading.
        block.setAlignment(Qt.AlignmentFlag.AlignLeft)
        block.setHeadingLevel(4)

        f = textchar.font()
        f.setBold(True)
        f.setItalic(False)
        f.setUnderline(False)
        textchar.setFont(f)
        textchar.setFontPointSize(15.0)


class SuratAR(TyperStyle):
    """
    Arabic "Surat" paragraph style.

    Centered, decorative paragraph with bold, large, blue text.
    """
    id = 98

    def apply(self, block: QTextBlockFormat, textchar: QTextCharFormat):
        # Centered Arabic surat header with decorative spacing.
        block.setAlignment(Qt.AlignmentFlag.AlignCenter)
        block.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        block.setLeftMargin(30)
        block.setRightMargin(30)
        block.setIndent(0)
        block.setTextIndent(0)

        # Fixed line height to create spacious separation.
        block.setLineHeight(80.0, 1)

        f = textchar.font()
        f.setBold(True)
        f.setItalic(False)
        f.setUnderline(False)
        textchar.setFont(f)
        textchar.setForeground(QBrush(QColor(38, 125, 255)))
        textchar.setFontPointSize(40.0)


class KitabAR(SuratAR):
    """
    Arabic "Kitab" header style.

    Inherits the Surat styling and narrows allowed children.
    """
    id = 981
    children = ['BabAR', 'HadithAR']
    pass


class BabAR(SuratAR):
    """
    Arabic "Bab" header style.

    Inherits the Surat styling and adapts size and direction for section titles.
    """
    id = 982
    children = ['HadithAR']

    def apply(self, block: QTextBlockFormat, textchar: QTextCharFormat):
        # Variant of SuratAR with RTL alignment and smaller size.
        super(BabAR, self).apply(block, textchar)
        block.setAlignment(Qt.AlignmentFlag.AlignCenter)
        block.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        block.setLineHeight(90.0, 1)

        f = textchar.font()
        f.setBold(True)
        f.setItalic(False)
        f.setUnderline(False)
        textchar.setFont(f)
        textchar.setForeground(QBrush(QColor(115, 195, 255)))
        textchar.setFontPointSize(30.0)


class HadithAR(TyperStyle):
    """
    Arabic Hadith body style.

    Right-to-left paragraph with standard foreground and medium size.
    """
    id = 983

    def apply(self, block: QTextBlockFormat, textchar: QTextCharFormat):
        # Body text: RTL with default foreground color.
        block.setAlignment(Qt.AlignmentFlag.AlignCenter)
        block.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

        f = textchar.font()
        f.setBold(False)
        f.setItalic(False)
        f.setUnderline(False)
        default = QTextCharFormat()
        textchar.setFont(f)
        textchar.setForeground(default.foreground())
        textchar.setFontPointSize(21.0)


class SuratFR(TyperStyle):
    """
    French "Surat" paragraph style.

    Centered, bold, blue text with left-to-right layout.
    """
    id = 97

    def apply(self, block: QTextBlockFormat, textchar: QTextCharFormat):
        # Centered French surat header with blue emphasis.
        block.setAlignment(Qt.AlignmentFlag.AlignCenter)
        block.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        block.setLeftMargin(30)
        block.setRightMargin(30)

        block.setLineHeight(0.0, 1)
        block.setIndent(0)
        block.setTextIndent(0)

        f = textchar.font()
        f.setBold(True)
        f.setItalic(False)
        f.setUnderline(False)
        textchar.setFont(f)
        textchar.setForeground(QBrush(QColor(38, 125, 255)))
        textchar.setFontPointSize(30.0)


class SuratOrnament(TyperStyle):
    """
    Decorative separator style used around Surat blocks.
    """
    id = 96

    def apply(self, block: QTextBlockFormat, textchar: QTextCharFormat):
        # Decorative separator: centered with extra spacing.
        block.setAlignment(Qt.AlignmentFlag.AlignCenter)
        block.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        block.setLeftMargin(30)
        block.setRightMargin(30)

        block.setLineHeight(60.0, 1)
        block.setIndent(0)
        block.setTextIndent(0)


class Ayat(TyperStyle):
    """
    Arabic Ayat paragraph style.

    Centered, right-to-left, bold text with blue coloring.
    """
    id = 99

    def apply(self, block: QTextBlockFormat, textchar: QTextCharFormat):
        # Centered RTL ayat with blue emphasis.
        block.setAlignment(Qt.AlignmentFlag.AlignCenter)
        block.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        block.setLineHeight(87.0, 1)

        f = textchar.font()
        f.setBold(True)
        f.setItalic(False)
        f.setUnderline(False)
        textchar.setFont(f)
        textchar.setForeground(QBrush(QColor(38, 125, 255)))
        textchar.setFontPointSize(17.0)


class Styles:
    """
    Singleton-like container for style instances.

    Use these attributes as shared instances across the app.
    """
    # Shared instances used throughout the app.
    Default = TyperStyle()
    Header = Header()
    Title = Title()
    Subtitle = Subtitle()
    Heading4 = Heading4()
    SuratAR = SuratAR()
    SuratFR = SuratFR()
    SuratOrnament = SuratOrnament()
    Ayat = Ayat()
    Kitab = KitabAR()
    Bab = BabAR()
    Hadith = HadithAR()


# the keyboard's shortcut connections
Styles_Shortcut = {
    # Keyboard layouts map Alt+1/2/3 and related symbols to headers.
    Qt.Key.Key_twosuperior: Styles.Default,
    Qt.Key.Key_Ampersand: Styles.Header,
    Qt.Key.Key_Eacute: Styles.Title,
    Qt.Key.Key_QuoteDbl: Styles.Subtitle,
    # 39 is the apostrophe key on some layouts; mapped to Ayat.
    39: Styles.Ayat
}
