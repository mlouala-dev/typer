"""
Typer editor widget module.

This module provides the main rich-text editor (`Typer`), its syntax
highlighter (`TyperHighlighter`), and the audio map overlay widget
(`TyperAudioMap`). It encapsulates formatting, prediction, spell checking,
Quran/Hadith insertion, audio mapping, and context menu logic.
"""

# بسم الله الرحمان الرحيم
import re
import string
import os
import json
import html
from time import time, localtime, strftime
from functools import partial
from symspellpy import Verbosity

from PyQt6.QtWidgets import *
from PyQt6.QtGui import *
from PyQt6.QtCore import *

from UI import QuranWorker
from UI.Dialogs import Conjugate, DateTimePickerDialog
from tools.styles import Styles, Styles_Shortcut, TyperStyle
from tools import G, T, S, translitteration, Audio, Grammar


class Typer(QTextEdit):
    """
    The main text editor widget.

    This class extends QTextEdit to provide specialized features for the Typer application,
    including:
    - Custom syntax highlighting (TyperHighlighter).
    - Auto-completion and prediction.
    - Rich text formatting (bold, italic, headings, etc.).
    - Integration with Quran and Hadith databases for insertions.
    - Audio mapping visualization.
    - Context menus for spell checking and synonyms.
    - Handling of specific key events for text manipulation (e.g., transliteration).
    """
    _win: QMainWindow

    symspell = None
    auto_complete = False
    auto_complete_available = True

    # used to automatically superscript some patterns
    re_numbering = re.compile(r'((1)(ers?|ères?))|((\d+)([èe]mes?))')
    re_textblock = re.compile(r'(.*?>)( +)?[-\u2022]?(<span.*?>\d\)</span>)?( +)?([\w\d]+)(.*?)<', flags=re.IGNORECASE)
    prophet_match = ('Muhammad', 'Prophète', 'Messager')
    Allah_match = ('Allah', 'Dieu')
    ThanaaWaMadh = {
        'aas': 'e',
        'ra': 'h',
        'raha': 'i',
        'rahuma': 'j',
        'rahum': 'k'
    }
    honorifics = {
        'aas': 'عليه السلام',
        'ra': 'رضي الله عنه',
        'raha': 'رضي الله عنها',
        'rahuma': 'رضي الله عنهما',
        'rahum': 'رضي الله عنهم',
    }

    _alt_shortcut_keys = None
    _special_styles_cache = None
    _special_styles_cache_src = None

    contentChanged = pyqtSignal()
    contentEdited = pyqtSignal()
    blockSelectionChanged = pyqtSignal(int)

    @classmethod
    def _alt_shortcut_keys_cached(cls):
        if cls._alt_shortcut_keys is None:
            keys = set()
            for action in G.SHORTCUT.values():
                seq = getattr(action, "_shortcut", "")
                if not seq:
                    continue
                combo = QKeySequence(seq)[0]
                if combo.keyboardModifiers() == Qt.KeyboardModifier.AltModifier:
                    key = combo.key()
                    if key != Qt.Key.Key_unknown:
                        keys.add(key)
            keys.add(Qt.Key.Key_F)
            cls._alt_shortcut_keys = frozenset(keys)
        return cls._alt_shortcut_keys

    @classmethod
    def _special_styles_cached(cls):
        raw = getattr(S.GLOBAL, 'special_styles', '')
        if raw == cls._special_styles_cache_src and cls._special_styles_cache is not None:
            return cls._special_styles_cache

        cls._special_styles_cache_src = raw
        cls._special_styles_cache = cls._build_special_styles_map(raw)
        return cls._special_styles_cache

    @classmethod
    def _build_special_styles_map(cls, raw) -> dict:
        if isinstance(raw, str):
            try:
                data = json.loads(raw) if raw else []
            except (TypeError, json.JSONDecodeError):
                return {}
        elif isinstance(raw, dict):
            data = list(raw.values())
        elif isinstance(raw, list):
            data = raw
        else:
            return {}

        style_map = {
            'bold': (lambda f: f.bold(), lambda f: f.setBold),
            'italic': (lambda f: f.italic(), lambda f: f.setItalic),
            'underline': (lambda f: f.underline(), lambda f: f.setUnderline),
        }

        actions = {}
        for item in data:
            if not isinstance(item, dict):
                continue
            shortcut = item.get('shortcut')
            if not shortcut or not isinstance(shortcut, str):
                continue
            combo = QKeySequence(shortcut)[0]
            combo_mods = combo.keyboardModifiers()
            combo_key = combo.key()
            mods = combo_mods.value if hasattr(combo_mods, 'value') else int(combo_mods)
            key = combo_key.value if hasattr(combo_key, 'value') else int(combo_key)
            if key == int(Qt.Key.Key_unknown):
                continue

            action = str(item.get('action', 'style')).lower()
            if action == 'style':
                toggle = str(item.get('toggle', '')).lower()
                check_fn, apply_fn = style_map.get(toggle, (None, None))
                color_value = item.get('color')
                color = None
                if isinstance(color_value, str) and color_value:
                    color = QColor(color_value)
                    if not color.isValid():
                        color = None
                actions[(mods, key)] = {
                    'action': 'style',
                    'check': check_fn,
                    'apply': apply_fn,
                    'color': color,
                }
            elif action == 'insert_html':
                html = item.get('html', '')
                if not isinstance(html, str) or not html:
                    continue
                actions[(mods, key)] = {
                    'action': 'insert_html',
                    'html': html,
                    'smart_space': bool(item.get('smart_space', False)),
                }
        return actions

    def __init__(self, parent=None):
        """
        Initializes the Typer editor.

        Sets up the UI, connects signals, initializes the spell checker and conjugator,
        and configures the auto-complete label.

        Args:
            parent: parent.
        """
        super(Typer, self).__init__(parent)
        self._win = parent
        self.anchor = None
        self.currentBlock = 0

        children = self.children()
        self.setAttribute(Qt.WidgetAttribute.WA_PaintOnScreen, True)
        # self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        for child in children:
            if child.metaObject().className() == 'QWidgetTextControl':
                child.setProperty('openExternalLinks', True)

        # preparing the Conjugate dialog
        self.dictionary = G.open_data(G.rsc_path('lang.db'), {
            'ref': ('id', 'field', 'value'),
            'conjugaison': ('forme', 'source', 'head', 'mode', 'temps', 'id'),
            'synonymes': ('entry', 'synonym'),
        })
        self.cursor = self.dictionary.cursor() if self.dictionary is not None else None
        self.D_conjugate = Conjugate(self._win, self.dictionary) if self.dictionary is not None else None

        # will expand since the others have fixed widths
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        # autocomplete label
        self.WL_autoComplete = QLabel(self)
        self.WL_autoComplete.hide()
        self.WL_autoComplete.setStyleSheet("""
        QLabel {
            color: #2a82da;
            background-color: rgba(65, 59, 69, 230);
            padding-left:0;
            padding-right:3px;
            padding-top:1px;
            padding-bottom:1px;
            border-left:0;
            border-right:1px solid #333;
            border-top:1px solid #333;
            border-bottom:1px solid #333;
            border-top-left-radius:0;
            border-top-right-radius:3px;
            border-bottom-left-radius:0;
            border-bottom-right-radius:3px;
        }
        """)

        def opacity_effect(opacity=1.0):
            """
            Build an opacity effect for the autocomplete label.

            Args:
                opacity (float): Opacity value in the range 0.0-1.0.

            Returns:
                QGraphicsOpacityEffect: The configured effect instance.
            """
            effect = QGraphicsOpacityEffect(self)
            effect.setOpacity(opacity)
            return effect

        self.WL_autoComplete_effect = partial(opacity_effect, .9)
        self.WL_autoComplete_lighteffect = partial(opacity_effect, .6)
        self.WL_autoComplete.setGraphicsEffect(self.WL_autoComplete_effect())

        # we should never need a horizontal scrollbar since the text is wrapped
        self.horizontalScrollBar().setDisabled(True)
        self.horizontalScrollBar().hide()

        # this is the current word
        self._word = ''
        # we measure time spent to type a word
        self.word_time = time()

        self.new_word = True

        self.translitteration_bound = None
        self.translitterate_mode = False

        self.default_blockFormat = QTextBlockFormat()
        self.default_font = G.get_font()
        self.default_textFormat = QTextCharFormat()
        self.initFormatting()

        self.document().blockCountChanged.connect(self.contentChanged.emit)
        # Ensure any document mutation marks content as edited (paste, delete, programmatic edits).
        self.document().contentsChanged.connect(self.contentEdited.emit)
        self.cursorPositionChanged.connect(self.cursorPositionChange)

        # applying a simple syntax highlighter
        self.W_syntaxHighlighter = TyperHighlighter(self, self.document())
        self.grammar_manager = Grammar.GrammarManager(self.document(), self)
        self.contentEdited.connect(self.grammar_manager.on_document_edit)
        self.grammar_manager.updated.connect(self._on_grammar_updated)

        self.W_audioMap = TyperAudioMap(self)
        self.enableAudioMap()

    #     self.setHtml('''<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.0//EN" "http://www.w3.org/TR/REC-html40/strict.dtd">
    # <html><head><meta name="qrichtext" content="1" /><meta charset="utf-8" /><style type="text/css">
    # p, li { white-space: pre-wrap; }
    # hr { height: 1px; border-width: 0; }
    # li.unchecked::marker { content: "\2610"; }
    # li.checked::marker { content: "\2612"; }
    # </style></head><body>
    # <p style=" margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px; -qt-block-indent:0; text-indent:0px;"><!--StartFragment--><span style=" font-family:'Microsoft Uighur','Microsoft Uighur'; font-size:14pt;">Vous n'accédez pas au paradis jusqu'à ce que vous vous mettiez à croire, et vous ne croirez [pour accéder au paradis] que quand vous vaux aimerez mutuellement</span><!--EndFragment--></p></body></html>''')

    @property
    def word(self):
        """
        Gets the current word under the cursor or being typed.

        Args:
            None.
        """
        return self._word

    @word.setter
    def word(self, value):
        """
        Sets the current word. Resets typing timer if it's a new word.

        Args:
            value: value.
        """
        # if this is a new word we update the time
        if not len(value):
            self.word_time = time()
            self.new_word = False

        self._word = value

    def textOperation(self, text_cursor=None, operation=None):
        """
        Helper to perform a cursor move operation and return the selected text.

        Args:
            text_cursor (QTextCursor, optional): The cursor to use. Defaults to current cursor.
            operation (QTextCursor.MoveOperation): The move operation to perform.

        Returns:
            str: The text selected by the operation.
        """
        try:
            text_cursor.NextCharacter
        except AttributeError:
            text_cursor = self.textCursor()
        finally:
            text_cursor.movePosition(operation, QTextCursor.MoveMode.KeepAnchor)

        return text_cursor.selectedText()

    @property
    def next_character(self) -> str:
        """
        Returns the character immediately after the cursor.

        Returns:
            str: The next character, or an empty string if not available.
        """
        try:
            return self.textOperation(self.textCursor(), operation=QTextCursor.MoveOperation.NextCharacter)[0]
        except IndexError:
            return ''

    @property
    def previous_character(self) -> str:
        """
        Returns the character immediately before the cursor.

        Returns:
            str: The previous character, or an empty string if not available.
        """
        try:
            return self.textOperation(self.textCursor(), operation=QTextCursor.MoveOperation.PreviousCharacter)[0]
        except IndexError:
            return ''

    @property
    def next_word(self, *args) -> str:
        """
        Returns the next word from the given cursor (or current cursor).

        Args:
            args: Optional QTextCursor or other positional arguments forwarded
                to `textOperation` for selection context.

        Returns:
            str: The next word text.
        """
        return self.textOperation(*args, operation=QTextCursor.MoveOperation.NextWord)

    @property
    def previous_word(self, *args) -> str:
        """
        Returns the previous word from the given cursor (or current cursor).

        Args:
            args: Optional QTextCursor or other positional arguments forwarded
                to `textOperation` for selection context.

        Returns:
            str: The previous word text.
        """
        return self.textOperation(*args, operation=QTextCursor.MoveOperation.PreviousWord)

    def loadPage(self, page: int = 0):
        """
        Loads the content of a specific page from the local book data.

        Sets the HTML content, restores cursor position, and triggers background analysis.

        Args:
            page (int): The page index to load.
        """
        try:
            self.setHtml(S.LOCAL.BOOK[page].content)
            tc = self.textCursor()
            tc.setPosition(S.LOCAL.BOOK[page].cursor)
            self.setTextCursor(tc)
            self.ensureCursorVisible()

            def forward_analysis(*args, **kwargs):
                """
                Perform grammar analysis and refresh highlighting/UI.

                Args:
                    args: Positional args forwarded to the corpus solver.
                    kwargs: Keyword args forwarded to the corpus solver.
                """
                S.GLOBAL.CORPUS.get_solutions(*args, **kwargs)
                self.W_syntaxHighlighter.rehighlight()
                self.update()

            S.POOL.start(
                S.GLOBAL.CORPUS.Analyze(
                    T.Regex.tokenize(self.toPlainText()),
                    S.GLOBAL.CORPUS,
                    forward_analysis
                ),
                uniq='grammar_note'
            )

        except KeyError:
            pass

    def initFormatting(self):
        """
        Resets and applies default formatting (font, block format) to the document.

        Args:
            None.
        """
        self.default_blockFormat = QTextBlockFormat()
        T.QOperator.ApplyDefault.BlockFormat(self.default_blockFormat)

        self.default_font = G.get_font()
        self.WL_autoComplete.setFont(self.default_font)
        T.QOperator.ApplyDefault.Font(self.default_font)
        metrics = QFontMetrics(self.default_font)
        T.HTML.default_height = metrics.ascent()

        self.setFont(self.default_font)
        self.setCurrentFont(self.default_font)

        self.default_textFormat = QTextCharFormat()
        self.default_textFormat.setFont(self.default_font)
        # self.default_textFormat.setProperty(8167, [G.__font__])
        self.setCurrentCharFormat(self.default_textFormat)

        T.QOperator.ApplyDefault.Document(self.document(), self.default_font)
        self.document().setDefaultStyleSheet(T.QOperator.ApplyDefault.DocumentStyleSheet())
        self.document().setDocumentMargin(10)
        self.textCursor().setBlockFormat(self.default_blockFormat)

    def _insert_special_html(self, html_text: str, smart_space: bool = False) -> bool:
        if not isinstance(html_text, str) or not html_text:
            return False

        tc = self.textCursor()
        tc.beginEditBlock()
        bullet = html_text
        if '...' in bullet:
            selected_text = tc.selectedText()
            if selected_text:
                selected_text = selected_text.replace('\u2029', '\n').replace('\u2028', '\n')
                selected_html = html.escape(selected_text).replace('\n', '<br />')
                bullet = bullet.replace('...', selected_html)

        if smart_space:
            if tc.positionInBlock() != 0 and self.previous_character not in string.whitespace:
                tc.insertText(' ')

            next_char = self.next_character
            if not len(next_char) or next_char not in string.whitespace:
                bullet = f'{bullet} '

        tc.insertHtml(bullet)
        tc.endEditBlock()
        return True

    def insertNote(self):
        """
        Inserts a warning/note symbol and text at the current cursor position.

        Args:
            None.
        """
        c = self.textCursor()
        warning_format = '\u26A0 %s \u26A0️'
        # TODO: this could be way better

        # if no text was provided we ask for it
        if not c.hasSelection():
            text, ok = QInputDialog.getText(self, 'Insert Warning', 'Content :')

            # inserting the given text to to warning_format
            if ok:
                self.insertHtml(warning_format % str(text))
        else:
            self.insertHtml(warning_format % str(c.selectedText()))

        # rebuild the summary view
        self.contentChanged.emit()

    def applyOverallBlock(self, func):
        """
        Applies a function to every text block in the current selection.

        Args:
            func (callable): A function that takes a QTextBlock as argument.
        """
        tc = self.textCursor()

        tc.beginEditBlock()
        # getting the blocks boundary
        start_block = self.document().findBlock(tc.selectionStart()).blockNumber()
        end_block = self.document().findBlock(tc.selectionEnd()).blockNumber()

        # applying the function for every block in range
        for i in range(start_block, end_block + 1):
            block = self.document().findBlockByNumber(i)
            func(block)

        tc.endEditBlock()

        self.solveAudioMap()

    def offsetIndent(self, direction: int, block: QTextBlock):
        """
        Increases or decreases the indentation of a text block.

        Args:
            direction (int): +1 to indent, -1 to unindent.
            block (QTextBlock): The block to modify.
        """
        # placing the cursor if ever the block was called for somewhere else than the KeyPress event
        tc = self.textCursor()
        tc.setPosition(block.position(), tc.MoveMode.MoveAnchor)

        # increment the current indent level
        bf = tc.blockFormat()
        bf.setIndent(bf.indent() + direction)

        tc.setBlockFormat(bf)

    def applyStyle(self, check_function, apply_function, color=None):
        """
        Toggles a character style (bold, italic, etc.) on the current selection.

        Args:
            check_function (callable): Function to check if style is currently applied.
            apply_function (callable): Function to apply/remove the style.
            color (QColor, optional): Color to apply with the style.
        """
        if check_function and apply_function:
            # getting the previous character
            tc = self.textCursor()
            tc.movePosition(tc.MoveOperation.Right, tc.MoveMode.MoveAnchor)

            # check if function returns true
            checked = check_function(tc.charFormat().font())

        # get the current character format
        tc = self.textCursor()
        cf = tc.charFormat()
        f = cf.font()

        if color:
            # getting this default QTextCharFormat to know which foreground default color is used by the app
            default = QTextCharFormat()
            # toggling to color
            cf.setForeground(color if color != cf.foreground() else default.foreground())

        if check_function and apply_function:
            # apply the function by toggle the 'checked' state
            apply_function(f)(not checked)

        # apply the resulting font and char format
        cf.setFont(f)
        tc.setCharFormat(cf)

    def applyAlignment(self, alignment: Qt.AlignmentFlag):
        """
        Applies paragraph alignment to the current selection.

        Args:
            alignment (Qt.AlignmentFlag): Desired alignment for selected blocks.
        """
        def _apply(block: QTextBlock):
            """
            Args:
                block (QTextBlock): The block being updated.
            """
            tc = self.textCursor()
            tc.setPosition(block.position(), tc.MoveMode.MoveAnchor)
            bf = tc.blockFormat()
            bf.setAlignment(alignment)
            tc.setBlockFormat(bf)

        self.applyOverallBlock(_apply)

    def applyListStyle(self, list_style: QTextListFormat.Style):
        """
        Applies a list style (bullet, numbered) to the current selection.

        Args:
            list_style: QTextListFormat.Style: list style: QTextListFormat.Style.
        """
        tc = self.textCursor()
        b1, b2 = tc.selectionStart(), tc.selectionEnd()
        s, e = min(b1, b2), max(b1, b2)

        tc.setPosition(s, tc.MoveMode.MoveAnchor)
        tc.movePosition(tc.MoveOperation.StartOfBlock, tc.MoveMode.MoveAnchor)
        tc.setPosition(e, tc.MoveMode.KeepAnchor)
        tc.movePosition(tc.MoveOperation.EndOfBlock, tc.MoveMode.KeepAnchor)

        style = QTextListFormat()
        style.setStyle(list_style)
        style.setNumberSuffix(')')

        previous = self.textCursor()
        previous.movePosition(previous.MoveOperation.PreviousBlock, tc.MoveMode.MoveAnchor)
        previous_list = previous.currentList()

        if previous_list and tc.block().blockFormat().indent() >= previous_list.format().indent():
            if previous_list.format().style() == QTextListFormat.Style.ListDecimal and list_style == QTextListFormat.Style.ListDecimal:
                root_numbering = previous.block().textList().blockList().index(previous.block()) + 1
                style.setNumberPrefix(f'{root_numbering}.')
                style.setStyle(QTextListFormat.Style.ListUpperAlpha)
            elif previous_list.format().style() == QTextListFormat.Style.ListDisc and list_style == QTextListFormat.Style.ListDisc:
                style.setStyle(QTextListFormat.Style.ListSquare)

        tc.createList(style)

    def clearFormatting(self):
        """
        Resets character and block formatting to defaults for the selection.

        Clears custom formatting on the selected blocks and restores the editor's
        default block and character formats.
        """
        tc = self.textCursor()
        if not tc.hasSelection():
            tc.select(tc.SelectionType.BlockUnderCursor)

        tc.setCharFormat(self.default_textFormat)

        def _reset_block(block: QTextBlock):
            """
            Args:
                block (QTextBlock): The block to reset to default formatting.
            """
            _tc = self.textCursor()
            _tc.setPosition(block.position(), _tc.MoveMode.MoveAnchor)
            _tc.setBlockFormat(self.default_blockFormat)
            block.setUserState(0)

        self.applyOverallBlock(_reset_block)

    def toggleFormat(self, style: TyperStyle = None, block: QTextBlock = None):
        """
        Toggles a specific block style (e.g., Header, Title).

        If the style is already applied, reverts to default paragraph style.

        Args:
            style (TyperStyle): The style definition to apply.
            block (QTextBlock, optional): The block to apply to. Defaults to current.
        """
        tc = self.textCursor()

        # if block is defined, moving to the first char
        if block:
            tc.setPosition(block.position() + 1, tc.MoveMode.MoveAnchor)

        # clear selection and select the current block
        tc.clearSelection()
        tc.select(tc.SelectionType.BlockUnderCursor)

        b, t = tc.blockFormat(), tc.charFormat()

        # check if style corresponding based on the matching userState
        if style and style != tc.block():
            style.applyStyle(b, t)
            tc.setBlockFormat(b)
            tc.setCharFormat(t)

            # apply to the current block's userstate the uniqid value of the style
            # (this data goes in the HTML code and will be retrieved when loading
            # the document again in sha Allah)
            tc.block().setUserState(style.id)

        # revert to the default style
        else:
            tc.setBlockFormat(self.default_blockFormat)
            tc.setCharFormat(self.default_textFormat)
            tc.block().setUserState(0)

    def insertAyat(self, s, v, cmd=''):
        """
        Inserts a Quranic verse (Ayat) into the text.

        Handles formatting for inline insertion vs. block insertion.

        Args:
            s (int): Surat number.
            v (list): List of verse texts.
            cmd (str): The command used to fetch the verse (e.g., "2:255").
        """
        # getting the block under cursor,
        tc = self.textCursor()
        tc.beginEditBlock()
        tc.select(tc.SelectionType.BlockUnderCursor)
        text = tc.selectedText()

        # if block has no length
        l = len(text)
        if l == 2 and text[0] == '\u2029' and not T.TEXT.is_audio_tag(text[1]):
            l = 0

        # preparing the ayat paragraph for upcoming styling
        if len(v) and not l:
            res = "﴿ %s " % ' ۝ '.join(v)

        # this will insert the ayat(s) in-line
        elif len(v):
            res = (
                      "<span style='font-weight:600; color:#169b4c;'>﴾ %s ﴿</span> &#x200e; (%s %s)" if l else "﴿ %s ﴾ (%s %s)") % (
                      ' ۝ '.join(v),
                      QuranWorker.QuranQuote.surats[s].arabic,
                      translitteration.get_arabic_numbers(cmd, not l)
                  )

        # otherwise (len(v) == 0) we just print the surat's name
        else:
            try:
                res = QuranWorker.QuranQuote.surats[s].arabic
            except IndexError:
                tc.endEditBlock()
                return

        # printing in a new paragraph
        if not l:
            if len(v):
                # just adding a separator if ayat is inserted
                self.insertHtml(f"<p>• • •</p><p>{res}</p>")

                # before and after applied the "ayat" style
                self.toggleFormat(Styles.Ayat)
                self.insertHtml(f"<p>﴾</p><p>({QuranWorker.QuranQuote.surats[s].arabic} {translitteration.get_arabic_numbers(cmd, not l)})</p>")
                self.toggleFormat(Styles.Ayat)

                # applying some style to the text block
                default = QTextCharFormat()

                tc.select(tc.SelectionType.BlockUnderCursor)
                cf = tc.charFormat()
                f = cf.font()
                f.setBold(False)

                color = QColor(38, 125, 255)
                if color:
                    cf.setForeground(color if color != cf.foreground() else default.foreground())

                cf.setFont(f)
                tc.setCharFormat(cf)
                tc.clearSelection()

                # inserting an empty block
                tc.insertBlock()

            # otherwise we insert a block of text and decorators for a new surat
            else:
                self.insertHtml("<p align='center'>• • •</p>")
                tc.insertBlock()

                self.insertHtml(f"<center><p>{res}</p></center>")

                self.toggleFormat(Styles.SuratAR)
                tc.insertBlock()

                self.insertHtml("<p align='center'>•</p>")
                tc.insertBlock()

                self.insertHtml(f"<center><p>{QuranWorker.QuranQuote.surats[s].name} ({int(QuranWorker.QuranQuote.surats[s].order)})</p></center>")
                self.toggleFormat(Styles.SuratFR)
                tc.insertBlock()

                self.insertHtml("<p align='center'>• • •</p>")
                self.toggleFormat(Styles.SuratOrnament)
                tc.insertBlock()

        # if this is an inline insert, revert to normal
        else:
            cf = self.currentCharFormat()

            # getting the default font color
            default = QTextCharFormat()
            cf.setForeground(default.foreground())

            f = self.currentFont()
            f.setBold(False)
            cf.setFont(f)

            # insert the HTML styled block of text
            self.insertHtml(res)

            self.setCurrentCharFormat(cf)

        tc.endEditBlock()

    def insertBookSource(self, obj: S.LocalSettings.BookMap.Kitab | S.LocalSettings.BookMap.Bab | S.LocalSettings.BookMap.Hadith):
        """
        Inserts a formatted source citation (Kitab, Bab, or Hadith).

        Args:
            obj: The source object (Kitab, Bab, or Hadith).
        """
        tc = self.textCursor()
        tc.select(tc.SelectionType.BlockUnderCursor)
        # if block has no length
        is_empty_block = not len(tc.selectedText().
                                 replace(chr(T.TextOperator.audio_char), '').
                                 replace(chr(T.TextOperator.para_char), ''))
        tc = self.textCursor()
        tc.beginEditBlock()

        if is_empty_block:
            if isinstance(obj, S.LocalSettings.BookMap.Hadith):
                tc.movePosition(tc.MoveOperation.StartOfBlock, tc.MoveMode.MoveAnchor)
                tc.movePosition(tc.MoveOperation.EndOfBlock, tc.MoveMode.KeepAnchor)
                self.insertHtml(obj.toHtml())

            else:
                tc.insertBlock()

                if isinstance(obj, S.LocalSettings.BookMap.Kitab):
                    self.insertPlainText(obj.name)
                    self.toggleFormat(Styles.Kitab)

                elif isinstance(obj, S.LocalSettings.BookMap.Bab):
                    self.insertPlainText(obj.name)
                    self.toggleFormat(Styles.Bab)

                T.HTML.insertParagraphTime(tc)

            self.insertHtml(f'''<p align="justify" style="-qt-paragraph-type:empty; font-family:'{G.__la_font__}'; font-size:{G.__font_size__}pt;"><br /></p>''')

        else:
            reset_style = '<span style=""> </span>'

            if isinstance(obj, S.LocalSettings.BookMap.Kitab):
                self.insertHtml(f'<span style="color:#267dff; font-weight:600;">{obj.name}</span>{reset_style}')

            elif isinstance(obj, S.LocalSettings.BookMap.Bab):
                self.insertHtml(f'<span style="color:#73c3ff;">({obj.id}) {obj.name}</span>{reset_style}')

            elif isinstance(obj, S.LocalSettings.BookMap.Hadith):
                self.insertHtml(f'{obj.id} [{obj.sub_id}] {obj.toHtml()}{reset_style}')

        tc.endEditBlock()

    def insertBookReference(self, obj: S.LocalSettings.BookMap.Kitab | S.LocalSettings.BookMap.Bab | S.LocalSettings.BookMap.Hadith):
        """
        Inserts a hidden reference tag for a source object.

        Args:
            obj: S.LocalSettings.BookMap.Kitab | S.LocalSettings.BookMap.Bab | S.LocalSettings.BookMap.Hadith: obj: S.LocalSettings.BookMap.Kitab | S.LocalSettings.BookMap.Bab | S.LocalSettings.BookMap.Hadith.
        """

        if isinstance(obj, S.LocalSettings.BookMap.Kitab):
            r = obj.id

        elif isinstance(obj, S.LocalSettings.BookMap.Bab):
            r = f'{obj.kid}_{obj.id}'

        elif isinstance(obj, S.LocalSettings.BookMap.Hadith):
            r = f'{obj.id}'

        self.textCursor().insertText(f'#_REF_{r}_#')

    def quoteText(self, quote):
        """
        Wraps the selected text in quotes or brackets.

        Args:
            quote (str): The opening quote character.
        """
        # getting the HTML code of the selection
        html = T.HTML.extractTextFragment(self.textCursor().selection().toHtml())

        # an equivalence list of the quote characters
        eq = {
            "(": ")",
            "'": "'",
            '"': '"',
            "[": "]"
        }

        # if we quote through " we automatically make the text italic and uppercase the first char
        # TODO: implement in config.yaml file, and settings dialog
        if quote == '"':

            # we try to uppercase the first char after the ending of an HTML tag, it'll return 1 to the var "n"
            # if it matches something
            res = re.sub(r"(>|^)(\w)", lambda x: x.group().upper(), html, count=1)

            # italic everything inside the selection
            res = re.sub(r"^(<span.*?>)?(.*?)(</span>)?$", r'<i>\1"\2"</span></i>', res)

        else:
            # making a simple quoting if this is not "
            res = f"{quote}{html}{eq[quote]}"

        # insert the new char
        self.textCursor().insertHtml(res)

    def displayPrediction(self):
        """
        Calculates and displays an auto-complete prediction based on the current context.

        Args:
            None.
        """
        tc = self.textCursor()
        tc.select(tc.SelectionType.WordUnderCursor)
        self.word = tc.selectedText()

        # print('CURRENT WORD', self.word)
        tc = self.textCursor()
        tc.movePosition(tc.MoveOperation.StartOfBlock, tc.MoveMode.KeepAnchor, 1)
        # print('PREVIOUS 2 WORDS', tc.selectedText())
        # previous two words
        last_words = tc.selectedText()

        try:
            hard_split = T.Regex.Predikt_hard_split.split(last_words)[-1]
            hard_split = hard_split[0].lower() + hard_split[1:]
            words = T.Regex.Predikt_soft_split.split(hard_split)
            words_tuple = (('', '',) + tuple(words))[-3:]
            words_tuple = tuple([f[1] for f in filter(lambda i: not T.Regex.Predikt_ignore_token.match(''.join(words_tuple[i[0]:])), enumerate(words_tuple))])
            tail, word = words_tuple[:-1] + ('', '',), words_tuple[-1]

            candidate = S.GLOBAL.CORPUS.predict(*tail[:2], word, not len(self.word))

        except (AssertionError, IndexError):
            candidate, word = None, self.word

        if word in self.prophet_match:
            candidate = f'{word} ﷺ'
            
        elif word in self.Allah_match:
            candidate = f'{word} ﷻ'

        # if there is a candidate, we draw the autocomplete_label
        # we also require that the next character is a new word character (' ' or ", etc...)
        # OR that the cursor is at the end of the line
        if candidate:
            rect = self.cursorRect(self.textCursor())
            res = candidate[len(word):]

            # placing the label where the textCursor is
            self.WL_autoComplete.setFont(tc.charFormat().font())
            fm = QFontMetrics(self.WL_autoComplete.font())
            w = fm.boundingRect(res).width() + 10

            rect.setWidth(w)
            rect.translate(2, 0)
            self.WL_autoComplete.setGeometry(rect)
            self.WL_autoComplete.setText(res)
            self.WL_autoComplete.show()

        # if no candidate, hiding
        else:
            self.WL_autoComplete.hide()

    def cursorPositionChange(self):
        """
        Signal handler for cursor position changes. Emits blockSelectionChanged if the block changes.

        Args:
            None.
        """
        blockNumber = self.document().findBlock(self.textCursor().position()).blockNumber()

        if blockNumber != self.currentBlock:
            self.blockSelectionChanged.emit(blockNumber)
            self.currentBlock = blockNumber

    def _on_grammar_updated(self, block_number: int):
        """
        Refresh highlight for a single block after grammar analysis finishes.
        """
        block = self.document().findBlockByNumber(block_number)
        if block.isValid():
            self.W_syntaxHighlighter.rehighlightBlock(block)

    def alter(self, block_id, start, end, text, mode):
        """
        Programmatically modifies text in a specific block (used by Tahsin/AI).

        Args:
            block_id (int): Index of the block.
            start (int): Start position relative to block.
            end (int): End position relative to block.
            text (str): Text to insert/replace.
            mode (str): Operation mode ('insert', 'replace', 'delete').
        """
        doc: QTextDocument
        tc: QTextCursor

        tc = QTextCursor(self.document())
        doc = self.document()
        block = doc.findBlockByNumber(block_id)
        tc.setPosition(block.position() + start + 1, mode=QTextCursor.MoveMode.MoveAnchor)

        tc.select(QTextCursor.SelectionType.BlockUnderCursor)
        html_block = T.HTML.extractTextFragment(tc.selection().toHtml())
        has_time = T.HTML.hasParagraphTime(html_block)

        tc.setPosition(block.position() + start + (1 if has_time else 0), mode=QTextCursor.MoveMode.MoveAnchor)
        tc.setPosition(block.position() + end + (1 if has_time else 0), mode=QTextCursor.MoveMode.KeepAnchor)

        if mode == 'insert':
            tc.insertText(text)
        elif mode == 'replace':
            tc.removeSelectedText()
            tc.insertText(text)
        elif mode == 'delete':
            tc.removeSelectedText()

    @staticmethod
    def correctWord(action: QAction):
        """
        Applies a spelling correction selected from the context menu.

        Args:
            action: QAction: action: QAction.
        """
        tc, word = action.data()
        tc.insertHtml(word)

    def applyDefaultDocument(self, doc: QTextDocument):
        """
        Applies default editor font and indentation settings to a document.

        Args:
            doc (QTextDocument): The document to configure.
        """
        doc.setDefaultFont(self.default_font)
        doc.setIndentWidth(10)
        doc.setDefaultTextOption(QTextOption(Qt.AlignmentFlag.AlignLeft))

    def copyAs(self, mode: str):
        """
        Copies selected text to clipboard in a specific format.

        Args:
            mode (str): 'plain', 'html', or 'clean' (stripped HTML).
        """
        tc = self.textCursor()
        mimedata = QMimeData()

        if mode == 'plain':
            text = tc.selection().toPlainText()
            text = text.replace(chr(T.TextOperator.audio_char), '')
            mimedata.setText(text)

        elif mode in ('html', 'clean'):
            html = tc.selection().toHtml()

            if mode == 'clean':
                html = html.replace('<!--StartFragment-->', '').replace('<!--EndFragment-->', '')
                html = T.Regex.filter_ptime_height.sub('', html)
                html = T.Regex.filter_text_margin.sub('', html)

            mimedata.setHtml(html)

        QApplication.clipboard().setMimeData(mimedata, QClipboard.Mode.Clipboard)

    # AUDIO MAP

    def enableAudioMap(self):
        """
        Enables and wires up the audio map overlay.

        Shows the overlay and connects document/scroll signals to keep the
        audio mapping in sync with the editor content.
        """
        if not S.LOCAL.audio_map:
            return

        self.W_audioMap.show()
        self.document().blockCountChanged.connect(self.graphAudioMap)
        self.document().blockCountChanged.connect(self.solveAudioMap)
        # self.document().documentLayout().documentSizeChanged.connect(self.graphAudioMap)
        self.verticalScrollBar().valueChanged.connect(self.W_audioMap.update)
        self.graphAudioMap()
        self.solveAudioMap()

    def disableAudioMap(self):
        """
        Disables the audio map overlay and detaches related signals.
        """
        if not S.LOCAL.audio_map:
            return

        self.W_audioMap.hide()

        try:
            self.document().blockCountChanged.disconnect(self.graphAudioMap)
            self.document().blockCountChanged.disconnect(self.solveAudioMap)
            # self.document().documentLayout().documentSizeChanged.disconnect(self.graphAudioMap)
            self.verticalScrollBar().valueChanged.disconnect(self.W_audioMap.update)

        except TypeError:
            pass

    def graphAudioMap(self):
        """
        Builds the visual mapping for audio markers in the current document.
        """
        if not S.LOCAL.audio_map:
            return

        html = self.toHtml()
        if html != self.W_audioMap.page and len(self.toPlainText().strip()):
            self.W_audioMap.page = html
            S.POOL.start(Audio.graphBlockMap(self.document(), self.W_audioMap.setMap), uniq='graph')

    def solveAudioMap(self):
        """
        Resolves audio mapping offsets for playback alignment.
        """
        if S.LOCAL.audio_map and len(self.W_audioMap.map):
            S.POOL.start(Audio.solveAudioMapping(self.toHtml(), self.W_audioMap.addSolver), uniq='solve')

    # MENUS

    def openConjugate(self, cursor: QTextCursor, word: str, state: bool):
        """
        Opens the conjugation dialog for a specific verb.

        Args:
            cursor: QTextCursor: cursor: QTextCursor.
            word: str: word: str.
            state: bool: state: bool.
        """
        # display the dialog
        self.D_conjugate.load(cursor, word)
        self.D_conjugate.show()

    def buildSynMenu(self, word: str, cursor: QTextCursor, menu: QMenu):
        """
        Populates a menu with synonyms for the given word.

        Args:
            word: str: word: str.
            cursor: QTextCursor: cursor: QTextCursor.
            menu: QMenu: menu: QMenu.
        """
        def synonym(w: str) -> set:
            """
            get all synonyms for the current word and all words this one is a synonym for
            TODO: maybe that's redundant ? compare
            :param w: the word
            :return: a set of the synonyms

            Args:
                w: str: w: str.

            Returns:
                The result value.
            """
            s = set()
            # 'synonyme' field search all synonyms for the word
            # 'mot' field search all words this word is a synonym for
            res = self.cursor.execute(f'SELECT entry, synonym FROM synonymes WHERE entry="{w}" OR synonym="{w}"').fetchall()
            for a, b in res:
                if a == w:
                    s.add(b)
                if b == w:
                    s.add(a)
            # extending the set with results
            s.update(set([a[0] for a in res]))

            return s

        # getting the synonyms
        synonyms = synonym(word)

        # if no synonyms found, we try to get the original form of the word
        # TODO: search only if word is a verb, make a reusable function
        if not len(synonyms):
            try:
                # if we found the current word in 'forme' field it means the word is a conjugated form of a verbe
                source, mode, temps, id = self.cursor.execute(
                    f'SELECT source, mode, temps, id FROM conjugaison WHERE forme="{word}"').fetchone()

            except TypeError:
                pass

            # since its a conjugated form, we search all synonyms of the orignal verb, then re-apply the same
            # conjugation to the synonyms found
            else:
                syns = ", ".join([f'"{s}"' for s in synonym(source)])
                conjugated_syns = self.cursor.execute(
                    f'SELECT forme FROM conjugaison WHERE source IN ({syns}) AND mode={mode} AND temps={temps} AND id={id}')
                synonyms.update([a[0] for a in conjugated_syns.fetchall()])

        # adding results to menu
        self.insertItemsToMenu(synonyms, cursor, menu)

        return len(synonyms)

    def buildSpellMenu(self, text: str, cursor: QTextCursor, menu: QMenu):
        """
        Populates a menu with spelling suggestions for the given text.

        Args:
            text: str: text: str.
            cursor: QTextCursor: cursor: QTextCursor.
            menu: QMenu: menu: QMenu.
        """

        # looking for corrections
        suggestions = T.SPELL.lookup(text, max_edit_distance=2, verbosity=Verbosity.CLOSEST,
                                     include_unknown=False, transfer_casing=False)

        # adding results to menu
        self.insertItemsToMenu([a.term for a in suggestions], cursor, menu)

        return len(suggestions)

    def insertItemsToMenu(self, terms: set | list, cursor: QTextCursor, menu: QMenu):
        """
        Helper to add a list of terms as actions to a menu.

        Args:
            terms: set | list: terms: set | list.
            cursor: QTextCursor: cursor: QTextCursor.
            menu: QMenu: menu: QMenu.
        """
        # looping through items
        for solution in terms:
            action = QAction(solution, menu)
            action.triggered.connect(partial(self.correctWord, action))
            # adding the cursor as a userData
            action.setData((cursor, solution))
            menu.addAction(action)

    def upvoteGrammar(self, s: S.GLOBAL.CORPUS.Solution, text:str):
        """
        Submits feedback for grammar analysis.

        Args:
            s: S.GLOBAL.CORPUS.Solution: s: S.GLOBAL.CORPUS.Solution.
            text:str: text:str.
        """
        x1 = s.x1 if isinstance(s.x1, S.GLOBAL.CORPUS.Solution) else S.GLOBAL.CORPUS.Solution(role=s.x1)
        x2 = s.x2 if isinstance(s.x2, S.GLOBAL.CORPUS.Solution) else S.GLOBAL.CORPUS.Solution(role=s.x2)
        z = s.z if isinstance(s.z, S.GLOBAL.CORPUS.Solution) else S.GLOBAL.CORPUS.Solution(role=s.z)

        x1, x2, y, z = x1.role, x2.role, s.role, z.role
        scheme = '\n'.join([S.GLOBAL.CORPUS.morphs[n] for n in [x1, x2, y, z]])
        res = QMessageBox.warning(
            None,
            "Upvote grammar",
            f"Do you want to upvote the current grammar scheme ? \n {scheme}",
            buttons=QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
            defaultButton=QMessageBox.StandardButton.Yes
        )

        if res == QMessageBox.StandardButton.Yes:
            S.GLOBAL.CORPUS.upvote_grammar(x1, x2, y, z)
            S.POOL.start(
                S.GLOBAL.CORPUS.Analyze(
                    T.Regex.tokenize(text),
                    S.GLOBAL.CORPUS,
                    S.GLOBAL.CORPUS.get_solutions
                ),
                uniq='grammar_note'
            )

    def ignoreGrammarRule(self, rule_id: str):
        """
        Persistently ignore a grammar rule by its identifier.
        """
        rule_id = str(rule_id or "").strip()
        if not rule_id:
            return
        raw = str(getattr(S.GLOBAL, "grammar_ignored_rules", "") or "")
        parts = [p.strip() for p in raw.replace("\n", ",").replace(";", ",").split(",") if p.strip()]
        if rule_id in parts:
            return
        parts.append(rule_id)
        S.GLOBAL.grammar_ignored_rules = ",".join(parts)
        S.GLOBAL.saveSetting("grammar_ignored_rules")
        if getattr(self, "grammar_manager", None):
            self.grammar_manager.on_document_edit()
        self.W_syntaxHighlighter.rehighlight()

    # OVERRIDES

    def mousePressEvent(self, e: QMouseEvent) -> None:
        """
        Handles mouse press. Checks for hyperlinks and Alt-click for quick spell check.

        Args:
            e: QMouseEvent: e: QMouseEvent.

        Returns:
            The result value.
        """

        modifiers = QApplication.keyboardModifiers()

        self.anchor = self.anchorAt(e.pos())
        if self.anchor:
            QApplication.setOverrideCursor(Qt.CursorShape.PointingHandCursor)

        # if alt modifier is on we directly display the word corrections
        if modifiers == Qt.KeyboardModifier.AltModifier:
            c = self.cursorForPosition(e.pos())
            c.select(QTextCursor.SelectionType.WordUnderCursor)
            text = c.selectedText()

            solution_menu = QMenu(f'Suggestions for {text}', self)

            # appending all the suggestions for the given word
            self.buildSpellMenu(text, c, solution_menu)

            solution_menu.exec(self.mapToGlobal(e.pos()))

        # otherwise we pop the classic popupmenu
        else:
            super().mousePressEvent(e)

    def mouseReleaseEvent(self, e: QMouseEvent):
        """
        Handles mouse release to trigger hyperlink navigation.

        Args:
            e: QMouseEvent: e: QMouseEvent.
        """
        if self.anchor:
            QDesktopServices.openUrl(QUrl(self.anchor))
            QApplication.setOverrideCursor(Qt.CursorShape.ArrowCursor)
            self.anchor = None
        else:
            super().mouseReleaseEvent(e)

    @G.log
    def keyPressEvent(self, e: QKeyEvent) -> None:
        """
        Handles key presses.

        Implements custom logic for:
        - Arabic glyphs/ligatures.
        - Transliteration.
        - Auto-completion (Tab).
        - Formatting shortcuts.
        - Quote wrapping.
        - Fast typing correction.

        Args:
            e: QKeyEvent: e: QKeyEvent.

        Returns:
            The result value.
        """
        tc: QTextCursor

        # we check if next character exists to prevent useless autocompletion display
        next_character = self.next_character
        previous_character = self.previous_character

        self.auto_complete_available = bool(not len(next_character.strip())) or previous_character == "'"
        if not self.auto_complete_available:
            self.WL_autoComplete.hide()

        key, current_text = e.key(), e.text()
        modifiers = QApplication.keyboardModifiers()

        # getting the current word
        tc = self.textCursor()
        tc.select(tc.SelectionType.WordUnderCursor)
        self.word = tc.selectedText()

        lowered_text = self.word.lower()

        if self.translitterate_mode:
            if current_text in translitteration.accepted_letters or \
                    key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete, Qt.Key.Key_Right,
                            Qt.Key.Key_Left, Qt.Key.Key_twosuperior, Qt.Key.Key_Home,
                            Qt.Key.Key_End):
                pass
            else:
                return

        # ARABIC GLYPHS #
        if lowered_text in ("sws", "saws", "jj", "aas", "ra", 'raha', 'rahuma', 'rahum') and key in T.Keys.Exits:
            # a glyph for Salla Allahu 'alayhi wa sallam
            if lowered_text in ("sws", "saws"):
                tc.insertText("ﷺ" + current_text)

            # a glyph for Jalla Jalaaluhu
            elif lowered_text == "jj":
                tc.insertText("ﷻ" + current_text)

            elif 'ThanaaWaMadh' in QFontDatabase.families():
                # adding it as a HTML special font
                tc.insertHtml(f'''<span style="font-family:'ThanaaWaMadh';">{self.ThanaaWaMadh[lowered_text]}</span><span style=" font-family:'{G.__la_font__}'; font-size:normal;">{current_text}</span>''')
            else:
                tc.insertText(self.honorifics[lowered_text] + current_text)

            # setting word to null
            self.word = ""

            return

        # if it matches our regex for 1st 1er 2nd 34eme etc
        is_number = self.re_numbering.match(self.word)

        # if the user corrected the ى manually, we update the text database
        if current_text == "ى" and (next_character in T.Keys.NewWord.values() or len(next_character) == 0):
            translitteration.append_to_dict(self.word + "ى")

        # it makes the 'st' 'er' to superscript
        elif is_number and key in T.Keys.NewWord:
            # getting the groups from the regex match
            num = int(is_number.groups()[1] or is_number.groups()[4])
            sup = is_number.groups()[2] or is_number.groups()[5]

            # and insert the next char to force the <sup> tag to be closed
            tc.insertHtml(f"{num}<sup>{sup}</sup><span>{current_text}</span>")

            # since we added the current char, no need to continue
            return

        # Quote text
        elif key in T.Keys.Quotes and len(self.textCursor().selectedText()):
            self.quoteText(current_text)
            return

        # brackets override, this mean that < and > will become [ and ] useful when typing a translation
        # and need to insert a translation note
        elif key in [60, 62]:   # 60 is < and 62 >

            # the replacement pattern
            eq = {60: "[", 62: "]"}
            # if there is a selection, we apply quote to it
            if len(self.textCursor().selectedText()):
                self.quoteText("[")

            # otherwise we just override the < and >
            else:
                self.textCursor().insertText(eq[key])

            # since we added what we want from this event, abort
            return

        # if we're not typing translitteration and we are at the end of the document
        elif not self.translitterate_mode and (len(next_character) == 0 or next_character == '\u2029'):
            if len(self.word):

                # if we start a new word
                if key in T.Keys.NewWord:
                    # we measure the time it took to type the previous word and applies an automatic
                    # correction if ratio is under a given value
                    ratio = (time() - self.word_time) / len(self.word)

                    # needs to be implemented in settings and should be customizable by user
                    if S.GLOBAL.check_fast_typing and ratio <= 0.15 and not self.word[0].isupper():
                        # applies an automatic spell correction, the ignore token to be sure we don't try
                        # to correct the digits, proper names or glyphs
                        suggestions = T.SPELL.lookup(self.word, max_edit_distance=1, verbosity=Verbosity.TOP,
                                                     include_unknown=True, transfer_casing=True)

                        # this is the first and closest correction
                        correction = suggestions[0].term

                        # automatically replace it if correction is different
                        if tc.selectedText() != correction:
                            tc.insertText(correction)

                    # replacing the cursor
                    tc_prev = self.textCursor()
                    tc_prev.movePosition(QTextCursor.MoveOperation.PreviousWord, QTextCursor.MoveMode.KeepAnchor, 2)
                    tc_prev.select(tc.SelectionType.WordUnderCursor)

                    self.new_word = True

        if key == Qt.Key.Key_twosuperior and modifiers == Qt.KeyboardModifier.NoModifier:
            tc = self.textCursor()

            # selection has length
            if tc.position() != tc.anchor():
                txt = tc.selectedText()
                tc.removeSelectedText()

                # then we directly translitterate it
                tc.insertText(translitteration.translitterate(txt))

            # if there is no selection
            else:
                # revert state
                self.translitterate_mode = not self.translitterate_mode

                if self.translitterate_mode:
                    # recording the current position for upcoming translitteration
                    self.translitteration_bound = tc.position()

                    # adding a special character to indicate we're in translitteration mode
                    # TODO: we could indicate differently, maybe with a border, or a text color ?
                    self.insertHtml(u"<span style='font-weight:bold; color:orange;'>\u2026 </span>")

                # otherwise we just add a character to force the style to return to format
                else:
                    self.insertHtml("<span style='font-weight:normal;'>'</span>")

                    # selecting all the text, from the first special character to the end
                    tc.setPosition(tc.position(), tc.MoveMode.MoveAnchor)
                    tc.movePosition(tc.MoveOperation.Left, tc.MoveMode.KeepAnchor,
                                    tc.position() - self.translitteration_bound)
                    txt = tc.selectedText()[2:-1]

                    tc.removeSelectedText()

                    if len(txt):
                        # translitterate what's between the head and tail characters
                        tc.insertText(translitteration.translitterate(txt))
            return

        # resetting timing if backspace pressed for more accurate ratio
        if key == Qt.Key.Key_Backspace and len(previous_character):

            if T.TEXT.is_audio_tag(previous_character):
                super().keyPressEvent(e)

            self.word_time = time()

        elif key == Qt.Key.Key_Delete and len(next_character):
            if T.TEXT.is_audio_tag(next_character):
                super().keyPressEvent(e)

        elif key == Qt.Key.Key_Return:
            # insert time anchor before inserting new line
            if tc.block().length() > 2:
                T.HTML.insertParagraphTime(self.textCursor())

            if tc.block().userData():
                # we cleanup the previous block
                tc.select(tc.SelectionType.BlockUnderCursor)
                indent = tc.blockFormat().indent()

                # forward to superclass
                tc = self.textCursor()
                block = tc.blockFormat()
                block.setIndent(indent)
                tc.insertBlock(block)

                # light save settings
                S.LOCAL.saveVisualSettings()

                # # apply the default style to the new paragraph

                T.HTML.insertParagraphTime(self.textCursor())
                return

        elif key == Qt.Key.Key_Home and modifiers == Qt.KeyboardModifier.NoModifier:
            block = tc.block()
            if block.text().startswith(chr(T.TEXT.audio_char)):
                tc.setPosition(block.position() + 1, tc.MoveMode.MoveAnchor)
                self.setTextCursor(tc)
                return

        elif key == Qt.Key.Key_Left and previous_character:
            if T.TEXT.is_audio_tag(previous_character):
                super().keyPressEvent(e)

        elif key == Qt.Key.Key_Right and next_character:
            if T.TEXT.is_audio_tag(next_character):
                super().keyPressEvent(e)

        if modifiers & Qt.KeyboardModifier.ControlModifier:
            mod_value = modifiers.value if hasattr(modifiers, 'value') else int(modifiers)
            key_value = key.value if hasattr(key, 'value') else int(key)
            special = self._special_styles_cached().get((mod_value, key_value))
            
            if special:
                if special['action'] == 'insert_html':
                    self._insert_special_html(special.get('html', ''), special.get('smart_space', False))
                    return

                self.applyStyle(special.get('check'), special.get('apply'), special.get('color'))
                return

        if (modifiers & Qt.KeyboardModifier.ControlModifier) and (modifiers & Qt.KeyboardModifier.ShiftModifier):
            #
            # # to copy the HTML code of the selection
            if key == Qt.Key.Key_C:
                tc = self.textCursor()
                QApplication.clipboard().setText(tc.selection().toHtml())

            # to paste the clipboard as HTML
            elif key == Qt.Key.Key_V:
                self.insertHtml(QApplication.clipboard().text())
                self.contentChanged.emit()

            # to cut HTML code
            elif key == Qt.Key.Key_X:
                tc = self.textCursor()
                QApplication.clipboard().setText(tc.selection().toHtml())
                tc.removeSelectedText()
                self.contentChanged.emit()

            # insert a force RTL character
            elif key == Qt.Key.Key_E:
                self.insertHtml('&#x200e;')

            elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Underscore):
                self.zoom(5 if key == Qt.Key.Key_Plus else -5)

            # otherwise we just consider it a normal command
            else:
                super(Typer, self).keyPressEvent(e)

            return

        elif (modifiers & Qt.KeyboardModifier.ControlModifier) and (modifiers & Qt.KeyboardModifier.AltModifier):
            super(self._win.__class__, self._win).keyPressEvent(e)

        # the alt modifier is used to apply some fast styles
        elif modifiers == Qt.KeyboardModifier.AltModifier:
            # the main title shortcut
            if key in Styles_Shortcut:  # Alt+1

                # apply the style to the whold text block
                self.applyOverallBlock(partial(self.toggleFormat, Styles_Shortcut[key]))

                # and update parent's widget(s)
                self.contentChanged.emit()

            # unindent the text block
            elif key == Qt.Key.Key_Left:
                self.applyOverallBlock(partial(self.offsetIndent, -1))

            # indent the text block
            elif key == Qt.Key.Key_Right:
                self.applyOverallBlock(partial(self.offsetIndent, 1))

            # moving cursor to the previous text block
            elif key == Qt.Key.Key_Up:
                tc.movePosition(tc.MoveOperation.PreviousBlock, tc.MoveMode.MoveAnchor)
                self.setTextCursor(tc)

            # moving cursor to the next text block
            elif key == Qt.Key.Key_Down:
                tc.movePosition(tc.MoveOperation.NextBlock, tc.MoveMode.MoveAnchor)
                self.setTextCursor(tc)

            # add numerotation
            # TODO: could be largely improved, customized numerotation, automatic determination of sub numering, etc
            elif key in (Qt.Key.Key_B, Qt.Key.Key_N):
                self.applyListStyle(
                    QTextListFormat.Style.ListDisc if key == Qt.Key.Key_B else QTextListFormat.Style.ListDecimal
                )
                return

            # if we call some of the existing shortcuts... forward to parent
            elif key in self._alt_shortcut_keys_cached():
                super(self._win.__class__, self._win).keyPressEvent(e)

            else:
                super(Typer, self).keyPressEvent(e)

            return

        # same for Control modifier... forward to parent
        elif modifiers == Qt.KeyboardModifier.ControlModifier and key in (Qt.Key.Key_G, Qt.Key.Key_S):
            super(self._win.__class__, self._win).keyPressEvent(e)

        elif modifiers == Qt.KeyboardModifier.ControlModifier:
            if key in (Qt.Key.Key_Equal, Qt.Key.Key_Minus):
                self.zoom(1 if current_text == '=' else -1)

        # forwarding to parent to jump through pages
        elif key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            return super(self._win.__class__, self._win).keyPressEvent(e)

        if not (key == Qt.Key.Key_Tab and self.auto_complete_available):
            # forward Tab only if we're sure there is no autocomplete to do
            super().keyPressEvent(e)

        if self.auto_complete_available:
            self.WL_autoComplete.setGraphicsEffect(self.WL_autoComplete_effect())
            self.displayPrediction()

        # finally, if Tab was pressed and there is an auto complete suggestion active
        if key == Qt.Key.Key_Tab and self.auto_complete_available and self.WL_autoComplete.isVisible():
            # inserting the suggestion
            self.insertPlainText(self.WL_autoComplete.text())

            # resetting the auto_complete label
            # self.WL_autoComplete.setText('')
            # self.WL_autoComplete.hide()
            self.word = ""

            # update cursor
            tc = self.textCursor()
            tc.select(tc.SelectionType.WordUnderCursor)

            if next_character not in T.Keys.NewWord.values() and \
                    tc.selectedText() not in self.prophet_match and \
                    tc.selectedText() not in self.Allah_match:
                # adding a space since the previous word should be complete
                # if the next character is in the new word characters, we skip the space after
                if not self.WL_autoComplete.text().endswith("'"):
                    self.insertPlainText(" ")

            self.new_word = True
            self.WL_autoComplete.setGraphicsEffect(self.WL_autoComplete_lighteffect())
            self.displayPrediction()

        # if there is a character we update the changed state
        if len(current_text):
            self.contentEdited.emit()

    def canInsertFromMimeData(self, source):
        """
        Checks if the clipboard data contains an image or valid text.

        Args:
            source: source.
        """
        # overrides if the source is an image
        if source.hasImage():
            return True

        # otherwise return the normal behavior
        else:
            return super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source: QMimeData) -> None:
        """
        Handles pasting of data. Converts images to base64 HTML tags.

        Args:
            source: QMimeData: source: QMimeData.

        Returns:
            The result value.
        """
        if source.hasImage():
            # special behavior if we have an image
            # TODO: should be different, maybe only accept vector images ? maybe ask for a filename path ?
            image = QImage(QVariant(source.imageData()).value())

            # convert the image as a bytearray to source
            ba = QByteArray()
            buffer = QBuffer(ba)
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            image.save(buffer, 'PNG')
            img_str = ba.toBase64().data()

            # insert the image data
            cursor = self.textCursor()
            cursor.insertHtml(f'<img style="width:100%" src="data:image/png;base64,{img_str.decode()}" />')

        # continue with the default behavior
        super().insertFromMimeData(source)

    def contextMenuEvent(self, e: QContextMenuEvent):
        """
        Builds and shows the context menu.

        Adds options for copy formats, date/time insertion, audio management,
        spell checking, synonyms, and grammar analysis.

        Args:
            e: QContextMenuEvent: e: QContextMenuEvent.
        """
        # getting the current global pos of the cursor
        global_pos = self.mapToGlobal(e.pos())
        pos = e.pos()

        # create a standard context menu on the pos
        try:
            M_main = self.createStandardContextMenu(pos)

        except TypeError as e:
            G.exception(e)
            M_main = self.createStandardContextMenu()

        # removing Copy standard action
        M_main.removeAction(M_main.actions()[4])

        M_copy = QMenu(G.tr('editor.context.copy_menu'), M_main)
        M_main.insertMenu(M_main.actions()[4], M_copy)

        A_copy = QAction(G.tr('editor.context.copy_plain'), M_copy)
        A_copy.setShortcut('Ctrl+C')
        A_copy.setIcon(G.icon('Empty-Clipboard--Streamline-Core'))
        A_copy.triggered.connect(partial(self.copyAs, 'plain'))

        A_htmlCopy = QAction(G.tr('editor.context.copy_html'), M_copy)
        A_htmlCopy.setShortcut('Ctrl+Shift+C')
        A_htmlCopy.setIcon(G.icon('File-Code-1--Streamline-Core'))
        A_htmlCopy.triggered.connect(partial(self.copyAs, 'html'))

        A_cleanHtmlCopy = QAction(G.tr('editor.context.copy_clean_html'), M_copy)
        A_cleanHtmlCopy.setShortcut('Ctrl+Alt+Shift+C')
        A_cleanHtmlCopy.setIcon(G.icon('File-Add-Alternate--Streamline-Core'))
        A_cleanHtmlCopy.triggered.connect(partial(self.copyAs, 'clean'))

        M_copy.addActions([A_copy, A_htmlCopy, A_cleanHtmlCopy])

        # for i, action in enumerate(M_main.actions()):
        #     print(i, action.text())

        # allow the user to add a separator, this one will be used later when exporting as PDF, it marks
        # the text displayed on the column along the PDF page preview

        M_main.insertSeparator(M_main.actions()[0])

        A_addSeparator = QAction(G.tr('editor.context.add_translation_separator'), M_main)
        A_addSeparator.triggered.connect(lambda: self.insertHtml('<hr />'))
        M_main.insertAction(M_main.actions()[0], A_addSeparator)

        # getting the word
        tc = self.cursorForPosition(pos)
        tc.select(QTextCursor.SelectionType.WordUnderCursor)
        text = tc.selectedText()
        html_text = T.HTML.extractTextFragment(tc.selection().toHtml())

        p = tc.positionInBlock()
        sel_start = tc.selectionStart()
        sel_end = tc.selectionEnd()
        tc.select(tc.SelectionType.BlockUnderCursor)

        # getting the block
        c_block = self.cursorForPosition(pos)
        c_block.select(QTextCursor.SelectionType.BlockUnderCursor)
        block = c_block.block()
        block_pos = block.position()
        range_start = max(0, sel_start - block_pos)
        range_end = max(0, sel_end - block_pos)
        html_block = T.HTML.extractTextFragment(c_block.selection().toHtml())

        if S.LOCAL.audio_map:
            block_audio = self.W_audioMap.getSolver(block.blockNumber())
            if block_audio > -1:
                paragraph_realtime = T.HTML.paragraphTime(html_block)
                A_openAudioAtTime = QAction(G.tr('editor.context.open_audio_at_time'), M_main)
                A_openAudioAtTime.setIcon(G.icon('Voice-Scan-2--Streamline-Core'))

                A_openAudioAtTime.triggered.connect(partial(S.GLOBAL.AUDIOMAP.play, block_audio, paragraph_realtime))
                M_main.insertAction(M_main.actions()[0], A_openAudioAtTime)

        if T.HTML.hasParagraphTime(html_block):
            paragraph_realtime = T.HTML.paragraphTime(html_block)
            paragraph_time = strftime('%Y-%m-%d %H:%M:%S', localtime(paragraph_realtime))

            A_editDateTime = QAction(G.tr('editor.context.edit_datetime_anchor'), M_main)
            A_editDateTime.setIcon(G.icon('Calendar-Edit--Streamline-Core'))

            def edit_paragraph_time():
                """
                Edit the paragraph's timestamp anchor and reflow mappings.

                Opens a datetime picker initialized to the existing timestamp,
                updates the HTML marker, restores cursor position, and refreshes
                audio mapping overlays.
                """
                epoch, ok = DateTimePickerDialog.getDateTime(t=paragraph_realtime)
                if ok:
                    previous_pos = self.textCursor().position()

                    html = self.toHtml()
                    html = html.replace(str(paragraph_realtime), str(int(epoch)))
                    self.setHtml(html)

                    tc = self.textCursor()
                    tc.setPosition(previous_pos)
                    self.setTextCursor(tc)
                    self.ensureCursorVisible()

                    self.solveAudioMap()

            A_editDateTime.triggered.connect(edit_paragraph_time)
            M_main.insertAction(M_main.actions()[0], A_editDateTime)
            M_main.insertSection(
                M_main.actions()[0],
                G.tr('editor.context.datetime_section', datetime=paragraph_time)
            )

        else:
            A_setDateTime = QAction(G.tr('editor.context.set_datetime_anchor'), M_main)
            A_setDateTime.setIcon(G.icon('Calendar-Add--Streamline-Core'))

            def edit_paragraph_time():
                """
                Insert a datetime anchor into the current paragraph.

                Uses the datetime picker and writes a paragraph time marker,
                then refreshes audio mapping overlays.
                """
                epoch, ok = DateTimePickerDialog.getDateTime()
                if ok:
                    T.HTML.insertParagraphTime(self.textCursor(), t=int(epoch))
                    self.solveAudioMap()
            A_setDateTime.triggered.connect(edit_paragraph_time)
            M_main.insertAction(M_main.actions()[0], A_setDateTime)

        # insert a separator to the beginning
        M_main.insertSeparator(M_main.actions()[0])

        # if its recognized as an audio (thanks to the Highlighter class)
        if T.Regex.src_audio_path.match(html_text):
            # extract the correct filename
            audio_file = T.Regex.src_audio_path.sub(r'\1', html_text)
            audio_path = os.path.join(S.GLOBAL.audio_record_path, f'{audio_file}.ogg')

            def removeAudio(path: str, cursor_pos: QPoint):
                """
                Args:
                    path (str): The audio file path to delete.
                    cursor_pos (QPoint): Context-menu click position for cursor lookup.
                """
                # require confirmation to delete
                dialog = QMessageBox.question(
                    None,
                    G.tr('editor.context.remove_audio_title', app=G.__app__),
                    G.tr('editor.context.remove_audio_body', path=path),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel
                )

                if dialog == QMessageBox.StandardButton.Yes:
                    try:
                        os.remove(path)

                    except PermissionError as exp:
                        G.exception(exp)
                        QMessageBox.critical(
                            None,
                            G.tr('editor.context.remove_audio_failed_title', app=G.__app__),
                            G.tr('editor.context.remove_audio_failed_body', path=path),
                            QMessageBox.StandardButton.Ok
                        )

                # if the user says "No", we just remove the text from the document
                if dialog != QMessageBox.StandardButton.Cancel:
                    c = self.cursorForPosition(cursor_pos)
                    c.select(QTextCursor.SelectionType.WordUnderCursor)
                    c.removeSelectedText()

            M_main.insertSeparator(M_main.actions()[0])

            # adding the remove audio menu
            A_removeAudio = QAction(G.tr('editor.context.remove_audio'), M_main)
            A_removeAudio.setIcon(G.icon('Voice-Mail-Off--Streamline-Core'))

            A_removeAudio.triggered.connect(partial(removeAudio, audio_path, pos))
            M_main.insertAction(M_main.actions()[0], A_removeAudio)

            # adding the play audio menu
            if '_' in audio_file:
                real_time = int(audio_file.split('_')[0])
            else:
                real_time = S.GLOBAL.audio_record_epoch + int(audio_file)
            time_str = strftime('%Y-%m-%d %H:%M:%S', localtime(real_time))
            A_openAudio = QAction(G.tr('editor.context.open_audio', time=time_str), M_main)
            A_openAudio.setIcon(G.icon('Voice-Mail--Streamline-Core'))

            A_openAudio.triggered.connect(lambda: os.startfile(audio_path))
            M_main.insertAction(M_main.actions()[0], A_openAudio)
            M_main.insertSection(M_main.actions()[0], G.tr('editor.context.audio_record_section'))

        checked = T.SPELL.word_check(text)

        tc = self.cursorForPosition(pos)
        tc.select(QTextCursor.SelectionType.WordUnderCursor)

        # if the block's flagged as incorrect
        user_data = block.userData()
        if user_data and user_data.state == G.State_Correction and not checked:
            # we add suggestions for the given word
            M_suggestions = QMenu(G.tr('editor.context.suggestions_for', text=text), M_main)
            M_suggestions.setIcon(G.icon('Hand-Held--Streamline-Core'))
            cnt = self.buildSpellMenu(text, tc, M_suggestions)

            # add the word to the dictionary if it's not (flagged as incorrect means its not in the dictionary
            A_addWord = QAction(G.tr('editor.context.add_to_dictionary', text=text), M_main)
            A_addWord.setIcon(G.icon('Folder-Add--Streamline-Core'))
            A_addWord.setData(text)
            M_main.insertAction(M_main.actions()[0], A_addWord)
            A_addWord.triggered.connect(partial(T.SPELL.add, text))

            # if suggestions for the word are at least one we display the menu
            if cnt >= 1:
                M_main.insertMenu(M_main.actions()[0], M_suggestions)

        if S.GLOBAL.check_grammar and getattr(self, "grammar_manager", None):
            self.grammar_manager.issues_for_block(block, block.text())
            issue = self.grammar_manager.issue_for_range(block.blockNumber(), range_start, range_end)
            if not issue:
                issue = self.grammar_manager.issue_at(block.blockNumber(), p)
            if issue:
                original_tc = self.cursorForPosition(pos)
                original_tc.select(QTextCursor.SelectionType.WordUnderCursor)

                M_grammar = QMenu(G.tr('editor.context.grammar_for', text=text), M_main)
                M_grammar.setIcon(G.icon('Discount-Percent-Badge--Streamline-Core'))

                if issue.message:
                    A_msg = QAction(issue.message, M_grammar)
                    A_msg.setEnabled(False)
                    M_grammar.addAction(A_msg)
                    M_grammar.addSeparator()

                if issue.replacements:
                    self.insertItemsToMenu(issue.replacements, original_tc, M_grammar)

                if issue.rule_id:
                    if M_grammar.actions():
                        M_grammar.addSeparator()
                    A_ignore = QAction(G.tr('editor.context.ignore_grammar_rule', rule=issue.rule_id), M_grammar)
                    A_ignore.setIcon(G.icon('Eye-Closed--Streamline-Core'))
                    A_ignore.triggered.connect(lambda _checked=False, rid=issue.rule_id: self.ignoreGrammarRule(rid))
                    M_grammar.addAction(A_ignore)

                if M_grammar.actions():
                    M_main.insertMenu(M_main.actions()[0], M_grammar)

        if checked and self.cursor is not None:
            # adding synonyms suggestions
            M_synonyms = QMenu(G.tr('editor.context.synonyms_for', text=text), M_main)
            M_synonyms.setIcon(G.icon('Text-Square--Streamline-Core'))
            cnt = self.buildSynMenu(text, tc, M_synonyms)

            # if we got some synonyms
            if cnt >= 1:
                M_main.insertMenu(M_main.actions()[0], M_synonyms)

            # if word's flagged as a verb
            # TODO: add it as a signal to enable / disable a button in the Toolbar
            # TODO: batch the forms in a frozenset
            is_verb = self.cursor.execute(f'SELECT source FROM conjugaison WHERE forme="{text}"').fetchone()

            # if selection is a verb, display the menu...
            if is_verb:
                A_conjugate = QAction(G.tr('editor.context.conjugate'), M_main)
                A_conjugate.setIcon(G.icon('Manual-Book--Streamline-Core'))
                A_conjugate.triggered.connect(partial(self.openConjugate, tc, is_verb[0]))
                M_main.insertAction(M_main.actions()[0], A_conjugate)

        # adding a section "Edit" for suggestion, dictionary ops
        M_main.insertSection(M_main.actions()[0], G.tr('editor.context.lang_section'))

        # displaying the final popup menu
        M_main.exec(global_pos)

    def clear(self):
        """
        Clears the editor content and resets formatting.

        Args:
            None.
        """
        super().clear()
        self.textCursor().setBlockFormat(self.default_blockFormat)

    def resizeEvent(self, a0: QResizeEvent) -> None:
        """
        Handles resize events to update the audio map.

        Args:
            a0: QResizeEvent: a0: QResizeEvent.

        Returns:
            The result value.
        """
        self.W_audioMap.resize(5, a0.size().height())
        super().resizeEvent(a0)
        self.graphAudioMap()
        self.solveAudioMap()

    def wheelEvent(self, e: QWheelEvent) -> None:
        """
        Handles mouse wheel events for zooming (Ctrl+Wheel).

        Args:
            e: QWheelEvent: e: QWheelEvent.

        Returns:
            The result value.
        """
        if e.modifiers() == Qt.KeyboardModifier.ControlModifier:
            self.zoom(1 if e.angleDelta().y() > 0 else -1)

        super().wheelEvent(e)
        self.W_audioMap.update()

    def zoom(self, direction=1):
        """
        Adjusts the font size.

        Args:
            direction: direction.
        """
        self.zoom_to(G.__font_size__ + direction)

    def zoom_to(self, font_size: int):
        """
        Sets the editor font size to a specific value and refreshes the view.

        Args:
            font_size: int: font size: int.
        """
        temp_page = S.LOCAL.BOOK.Page(
            T.Regex.complete_page_filter(self.toHtml()),
            self.textCursor().position()
        )

        G.__font_size__ = int(font_size)

        T.Regex.update()
        self.document().setDefaultStyleSheet(T.QOperator.ApplyDefault.DocumentStyleSheet())
        self.setHtml(temp_page.content)

        tc = self.textCursor()
        tc.setPosition(temp_page.cursor)
        self.setTextCursor(tc)
        self.ensureCursorVisible()

        S.GLOBAL.font_size = G.__font_size__
        S.GLOBAL.saveSetting('font_size')


class TyperHighlighter(QSyntaxHighlighter):
    """
    Syntax highlighter for Typer editor content.

    Applies spelling and grammar highlights, reference markers, and audio
    markers to the document as the user types.
    """
    typer: Typer

    # defining some formats
    err_format = QTextCharFormat()
    err_format.setUnderlineColor(Qt.GlobalColor.red)
    err_format.setUnderlineStyle(QTextCharFormat.UnderlineStyle.SpellCheckUnderline)

    audio_format = QTextCharFormat()
    audio_format.setForeground(QColor(255, 125, 35))
    audio_format.setTextOutline(QPen(QColor(255, 125, 35), 1))

    ref_format = QTextCharFormat()
    ref_format.setForeground(QColor(255, 35, 45))
    ref_format.setFontWeight(800)

    # defining some formats
    grammar_format = QTextCharFormat()
    grammar_format.setUnderlineColor(QColor(53, 135, 255))
    grammar_format.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)

    grammar_style_format = QTextCharFormat()
    grammar_style_format.setUnderlineColor(QColor(41, 173, 107))
    grammar_style_format.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)

    grammar_info_format = QTextCharFormat()
    grammar_info_format.setUnderlineColor(QColor(150, 150, 150))
    grammar_info_format.setUnderlineStyle(QTextCharFormat.UnderlineStyle.DotLine)

    def __init__(self, parent=None, *args):
        """
        Create a highlighter bound to the editor and document.

        Args:
            parent (Typer): The owning editor widget.
            args: Additional arguments forwarded to QSyntaxHighlighter.
        """
        self.typer = parent
        super(TyperHighlighter, self).__init__(*args)
        self.applyGrammarStyles()

    def applyGrammarStyles(self):
        """
        Update grammar underline styles and colors from global settings.
        """
        def resolve_color(value, fallback):
            if isinstance(value, QColor):
                return value
            if isinstance(value, str) and value:
                color = QColor(value)
                if color.isValid():
                    return color
            if isinstance(value, (list, tuple)) and len(value) >= 3:
                color = QColor(int(value[0]), int(value[1]), int(value[2]))
                if color.isValid():
                    return color
            return fallback

        weight = float(getattr(S.GLOBAL, "grammar_underline_weight", 1.0) or 1.0)
        underline_style = (
            QTextCharFormat.UnderlineStyle.SpellCheckUnderline
            if weight >= 1.5
            else QTextCharFormat.UnderlineStyle.WaveUnderline
        )

        major = resolve_color(getattr(S.GLOBAL, "grammar_highlight_major", ""), QColor(47, 123, 255))
        minor = resolve_color(getattr(S.GLOBAL, "grammar_highlight_minor", ""), QColor(38, 194, 129))
        info = resolve_color(getattr(S.GLOBAL, "grammar_highlight_info", ""), QColor(154, 160, 166))

        def apply_format(fmt, color):
            fmt.setUnderlineColor(color)
            fmt.setUnderlineStyle(underline_style)
            if weight > 1.0:
                alpha = min(160, int(60 * (weight - 1.0)))
                bg = QColor(color)
                bg.setAlpha(alpha)
                fmt.setBackground(bg)
            else:
                fmt.clearBackground()

        apply_format(self.grammar_format, major)
        apply_format(self.grammar_style_format, minor)
        apply_format(self.grammar_info_format, info)

    def highlightBlock(self, text):
        """
        Apply spelling, grammar, and marker highlights to a block.

        Args:
            text (str): The block text to analyze and highlight.
        """
        if not len(text):
            return

        # we define a default BlockUser State data scanning the words
        data = QTextBlockUserData()
        data.state = state = G.State_Default

        previous_word = None

        raw_text = text
        text = text.replace(chr(T.TEXT.para_char), '')
        text = text.replace(chr(T.TEXT.audio_char), '')

        if len(text):
            text = text[0].lower() + text[1:]

        if self.typer and getattr(self.typer, "grammar_manager", None):
            for issue in self.typer.grammar_manager.issues_for_block(self.currentBlock(), raw_text):
                if issue.severity >= 3:
                    fmt = self.grammar_format
                elif issue.severity == 2:
                    fmt = self.grammar_style_format
                else:
                    fmt = self.grammar_info_format
                self.setFormat(issue.start, issue.length, fmt)

        for pos, x, y, z in T.Regex.tokenize(text):
            if len(y) > 1:
                # a word with # around is a reference
                # TODO: should match a regex pattern, same for the audio

                if [*map(ord, y)] == [9834, T.TEXT.audio_char]:
                    self.setFormat(pos, len(y), self.audio_format)

                elif y.startswith("#") and y.endswith("#"):
                    self.setFormat(pos, len(y), self.ref_format)
                    state = G.State_Reference

                # otherwise we check if word' spelling is invalid
                if T.SPELL.loaded and not T.SPELL.word_check(y):
                    # if we reach this point it means the word is incorrect and have some spell suggestions
                    self.setFormat(pos, len(y), self.err_format)

                    state = G.State_Correction

                previous_word = x

                # finally setting the data state
                data.state = state

        # applying the data
        self.setCurrentBlockUserData(data)


class TyperAudioMap(QWidget):
    def __init__(self, parent: QTextEdit = None):
        """
        Initialize the audio map overlay widget.

        Args:
            parent (QTextEdit): The editor this overlay is attached to.
        """
        super().__init__(parent)
        self.page = ''
        self._map = {}
        self.solved = {}
        self.scrollX = 0

    @property
    def map(self):
        """
        Returns the current audio block map.

        Returns:
            dict: Mapping of block IDs to audio timing/length data.
        """
        return self._map

    @map.setter
    def map(self, val):
        """
        Args:
            val (dict): New mapping of block IDs to audio timing/length data.
        """
        self._map = val

    def setMap(self, map: dict):
        """
        Args:
            map (dict): Mapping of block IDs to audio timing/length data.
        """
        self.map = map
        self.update()

    def addSolver(self, solver: dict):
        """
        Args:
            solver (dict): Mapping of solved audio offsets per block.
        """
        self.solved.clear()
        self.solved.update(solver)
        self.update()

    def getSolver(self, block_id: int):
        """
        Args:
            block_id (int): The block index to resolve.

        Returns:
            int: The solved audio offset, or -2 if missing.
        """
        try:
            return self.solved[block_id]

        except KeyError:
            return -2

    def update(self) -> None:
        """
        Sync overlay position with editor scroll and repaint.
        """
        self.scrollX = self.parent().verticalScrollBar().value()
        super().update()

    def paintEvent(self, event):
        """
        Paint the audio map overlay for visible blocks.

        Args:
            event (QPaintEvent): Paint event data.
        """
        qp = QPainter(self)
        qp.setPen(Qt.PenStyle.NoPen)
        qp.translate(0, -self.scrollX)

        for i, bound in enumerate(self._map.values()):
            s = self.getSolver(i)

            w = 3 if s >= -1 else 2
            c = self.palette().highlight() if s > 0 else self.palette().alternateBase()

            qp.setBrush(c)
            qp.drawRect(0, int(bound[0]), w, int(bound[1]))
