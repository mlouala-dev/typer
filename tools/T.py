# بسم الله الرحمان الرحيم
"""
This module, T.py, serves as a toolbox for text processing operations within the Typer application.
It includes a collection of classes and functions for handling various text-related tasks,
such as regular expression matching, spell checking, HTML parsing, and language-specific manipulations
for Arabic and other languages. It leverages PyQt6 for GUI-related text operations and integrates
with other tools in the application like G (global settings) and S (threading pool).
"""
import re
import sys
import time

from symspellpy import SymSpell, Verbosity
from string import ascii_letters, digits, whitespace
from html.parser import HTMLParser

from PyQt6.QtCore import QRunnable, pyqtSignal, QObject, Qt
from PyQt6.QtGui import QTextDocument, QFont, QTextOption, QTextBlockFormat, QTextCursor, QFontMetrics
from tools import G


class Regex:
    """
    A centralized repository for compiled regular expression patterns used throughout the application.
    This class prevents re-compilation of regexes, offering a performance benefit.
    """
    # Extracts the timestamp from an audio record source path.
    src_audio_path = re.compile(r'^.*?src="audio_record_(.*?)".*?$')
    # Extracts the timestamp from a paragraph time image source.
    paragraph_time = re.compile(r'src="paragraph_time_(.*?)"')
    # Splits text for syntax highlighting, using common delimiters.
    highlight_split = re.compile(r'[ \-\.\,:;!?\"\(\)\[\]\n￼«»]')
    # Ignores tokens that are digits, uppercase, or specific Arabic honorifics/characters during spell-checking.
    ignoretoken = re.compile(r'\d|^[A-Z]|ﷺ|ﷻ|[\u0621-\u064a\ufb50-\ufdff\ufe70-\ufefc]')
    # Filters out specific font-family and font-size styles from HTML.
    filter_text_style = re.compile(rf' ?font-family:\'{G.__la_font__}\',\'{G.__ar_font__}\';| ?font-family:\'{G.__la_font__}\';| ?font-family:\'{G.__ar_font__}\';| ?font-size:{G.__font_size__}pt;')
    # Filters out margin, line-height, and text-indent styles from HTML.
    filter_text_margin = re.compile(r' ?margin-\w+:\d+px;| ?line-height:100%;| text-indent:\d+px;')
    # Resets the height attribute of paragraph time images to a default value.
    filter_ptime_height = re.compile(r'(<img src="paragraph_time_.*?".*?height=)".*?"(.*?>)')
    # Matches two or more whitespace characters for consolidation.
    space_pattern = re.compile(r'\s{2,}')
    # Matches the Arabic "Al-" prefix.
    arabic_aliflam = re.compile(r"^ال")
    # Matches Arabic diacritics (harakat).
    arabic_harakat = re.compile(r"[ًٌٍَُِْ~ّ]")
    # Matches different forms of the Arabic Hamza.
    arabic_hamzas = re.compile(r'[أإآ]')
    # Matches simple single quotes.
    simple_quotes = re.compile(r"[’ʽ]")
    # Matches double quotes (guillemets).
    double_quotes = re.compile(r"[«»]")
    # Matches the Islamic honorific "SAWS" (ṣallā -llāhu ʿalayhi wa-sallam).
    match_SAWS = re.compile(r"\s?-?صلى الله عليه وسلم-?\s?")

    # A string of all uppercase Unicode characters.
    uppercases = "".join([chr(i) for i in range(sys.maxunicode) if chr(i).isupper()])
    # Matches words starting with an uppercase letter, likely proper nouns.
    proper_nouns = re.compile('^[{}]'.format(uppercases))
    # Matches strings that contain an uppercase letter after the first character, indicating a potential typo.
    bad_uppercase = re.compile('^.+[{}]'.format(uppercases))

    # Characters that cause a "soft" break in a sentence (e.g., for spell-checking or suggestions).
    soft_break_characters = r''',;[\]*،/+@<=>^_{|}°~'''
    # Characters that cause a "hard" break, indicating the end of a phrase or sentence.
    hard_break_characters = r'''￼().!?؛؟"«»:…۞'''

    # A collection of extra characters to be considered part of a word.
    extra_characters = r'''\-–'’`ʽ''' + soft_break_characters + hard_break_characters
    # A collection of alphabetic characters including Latin-1 supplements.
    alpha_characters = r'''A-Za-zÀ-ÿ'''
    # A comprehensive set of characters allowed in a full match for tokenization.
    full_match_characters = alpha_characters + extra_characters + whitespace

    # Tokenizer to split text into words, delimiters, and Arabic/digit sequences.
    tokenizer = re.compile(r"""([A-Za-zÀ-ÿ]+'|-|[A-Za-zÀ-ÿ]+)|([().!?\"«»:…۞,;[\]*\/+@<=>^_{|}°~￼]+)|([\d\u0621-\u064a\ufe70-\ufefc]+.*?\s)""")
    # Matches if a string is likely a title (starts with an uppercase letter).
    is_title = re.compile(r"^[A-ZÔÎÛÂÊ]").match
    # Matches if a string contains any digits.
    is_digit = re.compile(r'.*?\d+').match

    # Regex for splitting text in the "Predikt" (autocomplete) system.
    Predikt_hard_split = re.compile(f'''[{hard_break_characters}]''')
    Predikt_hard_soft_split = re.compile(f'''[{hard_break_characters}{soft_break_characters}]''')
    Predikt_hard_soft_w_split = re.compile(f'''[{hard_break_characters}{soft_break_characters}{whitespace}]|(?<=')''')
    Predikt_soft_split = re.compile(f'''[{soft_break_characters}{whitespace}]|(?<=')''')
    Predikt_full_match = re.compile(f'''([{full_match_characters}]{{3,}})''')

    # Regex for tokens to ignore in the "Predikt" system.
    Predikt_ignore_token = re.compile(r'.*?[\d\u0621-\u064a\ufe70-\ufefc]')
    # Regex for words to ignore when building the dictionary (e.g., proper nouns, words with hyphens/apostrophes).
    Predikt_ignore_for_dictionnary = re.compile(r'''^[A-ZÔÎÛÂÊ]|^.*[\-']''')

    @staticmethod
    def update():
        """
        Updates regex patterns that depend on global settings from the `G` module.
        This is necessary when theme or font settings change dynamically.
        """
        Regex.filter_text_style = re.compile(rf' ?font-family:\'{G.__la_font__}\',\'{G.__ar_font__}\';| ?font-family:\'{G.__la_font__}\';| ?font-family:\'{G.__ar_font__}\';| ?font-size:{G.__font_size__}pt;')

    @staticmethod
    def complete_page_filter(content: str) -> str:
        """
        Applies a series of regex substitutions to clean up a full HTML page's content.
        Removes style attributes and normalizes paragraph time image tags.

        Args:
            content (str): The HTML content of the page.

        Returns:
            str: The cleaned HTML content.
        """
        content = Regex.filter_text_style.sub('', content)
        content = Regex.filter_text_margin.sub('', content)
        content = Regex.filter_ptime_height.sub(rf'\1"{HTML.default_height}"\2', content)

        # Specific, hardcoded style cleanups that are difficult to handle with broad regex.
        content = content.replace(" font-family:&quot;'Microsoft Uighur'&quot;; font-size:15pt;", '')
        content = content.replace(' style=""', '')

        return content

    @staticmethod
    def Predikt_cleanup(content: str) -> str:
        """
        Cleans up a string for the "Predikt" autocomplete system.
        Normalizes whitespace, replaces special characters, and strips leading/trailing characters.

        Args:
            content (str): The string to clean.

        Returns:
            str: The cleaned string.
        """
        cleanup = Regex.space_pattern.sub(' ', content)
        cleanup = cleanup.replace('œ', 'oe')
        cleanup = cleanup.strip()
        cleanup = cleanup.strip('-')

        return cleanup

    @staticmethod
    def tokenize(body_text: str):
        """
        A custom tokenizer that yields tuples of (index, previous_word, current_word, next_word).
        It iterates through the text, identifying word tokens and their context.
        This is primarily used for generating n-grams or analyzing word pairs.

        Args:
            body_text (str): The text to tokenize.

        Yields:
            tuple: A tuple containing (index, previous_word, current_word, next_word).
        """
        # TODO: this split regex should be an re.unescape(''.join(G.escape...) ???
        iterator = Regex.tokenizer.finditer(body_text)

        x = None
        try:
            y = next(iterator)
        except StopIteration:
            return

        for z in iterator:
            y1, yd, ya = y.groups()
            if yd or ya:  # If the token is a delimiter or Arabic, reset context
                x = None
                y = z
                continue
            
            z1, zd, za = z.groups()
            index = y.span(0)[0] + 1
            yield index, x, y1, z1

            x = y1
            y = z


def buildCharMap(*characters: str) -> dict:
    """
    Creates a dictionary mapping the ordinal value of each character to the character itself.
    Useful for quick lookups in character sets.

    Args:
        *characters (str): A variable number of strings containing the characters to map.

    Returns:
        dict: A dictionary where keys are ord(char) and values are char.
    """
    return {ord(key): key for key in "".join(characters)}


class Keys:
    """
    Defines character sets for various text processing purposes, such as identifying
    word boundaries, sentence endings, and quotes.
    """
    phrase_characters = '.!?'
    word_characters = '(),:; "_[]«»' + phrase_characters
    quote_characters = '(\'"'
    whitespace = ' \t\n\r\v\f'

    # Character maps for efficient lookups
    NewPhrase = buildCharMap(phrase_characters)
    NewWord = buildCharMap(word_characters)
    Quotes = buildCharMap(quote_characters)

    # A combined set of characters that signal an "exit" from a word or token.
    Exits = {60: "[", 62: "]", **Quotes, **NewWord}

    # A string containing standard Latin letters plus common accented characters.
    Latin_Letters = ascii_letters + 'éèêëàâäçîïôöûùü'


class SpellChecker(QObject):
    """
    Manages the spell-checking functionality using the SymSpellPy library.
    It loads the dictionary in a background thread to avoid blocking the main UI.
    """
    dictionary: SymSpell
    dictionary_path = G.appdata_path("dict.txt")
    finished = pyqtSignal()

    class Worker(QRunnable):
        """A QRunnable worker to load the spell-check dictionary in the background."""
        name = 'SpellChecker'

        def __init__(self, callback_fn):
            """
            Initializes the worker.
            Args:
                callback_fn: The function to call with the loaded dictionary.
            """
            super().__init__()
            self.callback_fn = callback_fn

        def run(self) -> None:
            """
            Loads the SymSpell dictionary and a flat set of words from the dictionary file.
            This is executed in a separate thread.
            """
            sympell = SymSpell(max_dictionary_edit_distance=3, prefix_length=5)
            flat_dictionary = set()

            try:
                sympell.load_dictionary(SpellChecker.dictionary_path, term_index=0,
                                        count_index=1, encoding="utf8", separator="\t")
                with open(SpellChecker.dictionary_path, mode='r', encoding='utf-8') as f:
                    for line in f.readlines():
                        flat_dictionary.add(line.split('\t')[0])
            except FileNotFoundError:
                # If the dictionary file doesn't exist, it will be created later.
                # The dictionaries will be empty but the application won't crash.
                pass

            self.callback_fn(sympell, flat_dictionary)

    def __init__(self):
        """Initializes the SpellChecker, setting up for dictionary loading."""
        super().__init__()
        self.dictionary = None
        self.flat_dictionary = set()
        self.loaded = False

    def build(self):
        """Starts the background worker to load the dictionary."""
        from tools.S import POOL
        POOL.start(self.Worker(self.load))

    def load(self, dictionary: SymSpell, flat_dictionary: set):
        """
        Callback method to receive the loaded dictionary from the worker.
        Emits the `finished` signal when done.

        Args:
            dictionary (SymSpell): The loaded SymSpell dictionary object.
            flat_dictionary (set): A set containing all words from the dictionary for quick lookups.
        """
        self.dictionary = dictionary
        self.flat_dictionary.update(flat_dictionary)
        self.finished.emit()
        self.loaded = True

    def add(self, word: str):
        """
        Adds a new word to the dictionary file and triggers a reload of the dictionary.

        Args:
            word (str): The word to add to the dictionary.
        """
        try:
            # Check if file exists and has content to decide if a newline is needed
            with open(self.dictionary_path, 'r', encoding='utf-8') as f:
                content = f.read()
            
            with open(self.dictionary_path, 'a', encoding='utf-8') as f:
                if content.strip(): # If content exists, add a newline
                    f.write(f'\n{word}\t1')
                else: # If file is empty, just write the word
                    f.write(f'{word}\t1')

        except FileNotFoundError:
            # If the file doesn't exist, create it and add the word.
            with open(self.dictionary_path, 'w', encoding='utf-8') as f:
                f.write(f'{word}\t1')

        self.build() # Reload the dictionary with the new word.

    def lookup(self, *args, **kwargs):
        """
        Performs a lookup for spelling suggestions using the SymSpell dictionary.

        Args:
            *args: Positional arguments to pass to symspell.lookup.
            **kwargs: Keyword arguments to pass to symspell.lookup.

        Returns:
            list: A list of SuggestionItem objects.
        """
        if not self.loaded:
            return []
        return self.dictionary.lookup(*args, ignore_token=Regex.ignoretoken, **kwargs)

    def word_check(self, word: str) -> bool:
        """
        Checks if a single word is spelled correctly. A word is correct if it's in the
        dictionary or if SymSpell's top suggestion matches the word itself.

        Args:
            word (str): The word to check.

        Returns:
            bool: True if the word is considered correct, False otherwise.
        """
        if not self.loaded:
            return True # Assume correct if the dictionary isn't loaded yet.
        
        # Direct check against the flat dictionary is faster
        if word in self.flat_dictionary:
            return True

        suggestions = self.lookup(word, max_edit_distance=2, verbosity=Verbosity.TOP,
                                  include_unknown=False, transfer_casing=False)

        try:
            # Check if the top suggestion is the word itself (covers case variations)
            return suggestions[0].term.lower() == word.lower()
        except IndexError:
            # No suggestions found, so the word is unknown.
            return False

    def block_check(self, text: str) -> bool:
        """
        Checks an entire block of text for spelling errors.

        Args:
            text (str): The text block to check.

        Returns:
            bool: True if all words in the block are spelled correctly, False otherwise.
        """
        if not self.loaded:
            return True
        for word in Regex.highlight_split.split(text):
            if len(word) and not self.word_check(word):
                return False
        return True


# Global instance of the SpellChecker, accessible throughout the application.
SPELL = SpellChecker()


class HtmlOperator(HTMLParser):
    """
    A custom HTML parser based on html.parser.HTMLParser to deconstruct and reconstruct
    HTML from the text editor. It breaks down the HTML into a structured representation
    of paragraphs and spans, allowing for easier manipulation and cleaning.
    """
    class TAG:
        """Base class for representing an HTML tag."""
        tag = ''
        tags = {}
        _content = ''

        @property
        def content(self):
            return self._content

        def __repr__(self):
            """Generates the string representation of the HTML tag."""
            tags_str = " ".join([self.tag] + [f'{key}="{val}"' for key, val in self.tags.items() if val])
            return f'<{tags_str}>{self.content}</{self.tag}>'

        def __str__(self):
            return repr(self)

    class P(TAG):
        """Represents a <p> (paragraph) tag."""
        tag = 'p'

        @property
        def content(self):
            """Joins the content of child tags (like <span>) into a single string."""
            return ''.join(map(str, self._content))

        def raw_content(self):
            """Returns the list of raw content objects."""
            return self._content

        def __init__(self, pos=0):
            self.id = pos
            self._content = []
            self.tags = {}

        def addTag(self, key, text):
            """Adds an attribute to the tag, cleaning up unnecessary styles."""
            text = re.sub(r" +?margin-(top|bottom|left|right):\d+px;", '', text)
            text = re.sub(r" +?text-indent:\d+px;", '', text)
            text = re.sub(r" +?line-height:\d+%;", '', text)
            if text and text.strip():
                self.tags[key] = text

        def addContent(self, obj: object):
            """Adds a child object (like a SPAN or text) to the paragraph's content."""
            self._content.append(obj)

        def __iadd__(self, other):
            self.addContent(other)
            return self

    class SPAN(TAG):
        """Represents a <span> tag."""
        tag = 'span'

        def __init__(self):
            self._content = ''
            self.tags = {}

        def addTag(self, key, text):
            """Adds an attribute to the span, cleaning up font-family styles."""
            text = re.sub(f" +?font-family:\"?'{G.__la_font__}'\"?;", '', text)
            if text and text.strip():
                self.tags[key] = text

        def __iadd__(self, other):
            self._content += str(other)
            return self

    class BR:
        """Represents a <br> tag."""
        @property
        def content(self):
            return '<br>'
        
        def __str__(self):
            return self.content

    paragraphs: list[P]

    def __init__(self):
        """Initializes the parser, resetting its internal state."""
        super().__init__()
        self.paragraphs = []
        self.counter = 0
        self.wip_object = None # Work-in-progress object (P or SPAN)

    def feed(self, data: str) -> None:
        """
        Feeds HTML data to the parser. Resets state before parsing.
        
        Args:
            data (str): The HTML string to parse.
        """
        self.paragraphs = []
        self.counter = 0
        self.wip_object = None
        super().feed(data)

    def handle_starttag(self, tag, attrs):
        """
        Handles the start of an HTML tag ('p' or 'span').
        Creates corresponding P or SPAN objects and structures them hierarchically.
        """
        attrs_dict = dict(attrs)
        if tag == 'p':
            self.counter += 1
            p = self.P(self.counter)
            for key, attr_val in attrs_dict.items():
                p.addTag(key, attr_val)
            self.wip_object = p
            self.paragraphs.append(p)

        elif tag == 'span':
            if not self.paragraphs: # If a span appears outside a paragraph, create a new paragraph
                p = self.P(self.counter)
                self.wip_object = p
                self.paragraphs.append(p)
            else:
                p = self.paragraphs[-1]

            span = self.SPAN()
            for key, attr_val in attrs_dict.items():
                span.addTag(key, attr_val)
            p.addContent(span)
            self.wip_object = span # Current object being handled is the new span
        
        elif tag == 'br':
            if self.wip_object:
                self.wip_object += self.BR()


    def handle_endtag(self, tag):
        """Handles the end of an HTML tag. Resets the work-in-progress object."""
        if tag == 'span' and self.paragraphs:
            # When a span ends, the current context reverts to its parent paragraph.
            self.wip_object = self.paragraphs[-1]
        elif tag == 'p':
            self.wip_object = None

    def handle_data(self, data):
        """Handles text data within a tag, appending it to the current work-in-progress object."""
        if self.wip_object:
            self.wip_object += data

    def build(self):
        """Placeholder method, seems to intend to return a specific paragraph."""
        # This implementation seems arbitrary and might need review based on its intended use.
        return self.paragraphs[-4] if len(self.paragraphs) >= 4 else None

    @staticmethod
    def hasParagraphTime(block: str) -> bool:
        """
        Checks if an HTML block contains a paragraph time marker.

        Args:
            block (str): The HTML block to check.

        Returns:
            bool: True if the marker is found, False otherwise.
        """
        return 'src="paragraph_time_' in block

    @staticmethod
    def paragraphTime(block: str) -> int:
        """
        Extracts the timestamp from a paragraph time marker in an HTML block.

        Args:
            block (str): The HTML block.

        Returns:
            int: The extracted timestamp, or 0 if not found.
        """
        times = Regex.paragraph_time.findall(block)
        try:
            return int(times[0])
        except (IndexError, ValueError):
            return 0

    default_height = 20 # Default height for the paragraph time marker image.

    @staticmethod
    def getParagraphTime(t: int = 0) -> str:
        """
        Generates the HTML for a paragraph time marker.

        Args:
            t (int, optional): The timestamp to embed. If 0, the current time is used.

        Returns:
            str: The HTML img tag for the paragraph time marker.
        """
        if not t:
            t = int(time.time())

        return f'''<img src="paragraph_time_{t}"
                 width="0" height="{HTML.default_height}" />'''

    def insertParagraphTime(self, cursor: QTextCursor, t: int = 0):
        """
        Inserts a paragraph time marker at the current cursor position if one doesn't already exist in the block.

        Args:
            cursor (QTextCursor): The cursor indicating where to insert the marker.
            t (int, optional): The timestamp to use. Defaults to 0 (current time).
        """
        cursor.select(QTextCursor.SelectionType.BlockUnderCursor)

        if not self.hasParagraphTime(cursor.selection().toHtml()):
            cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.MoveAnchor)
            cursor.insertHtml(self.getParagraphTime(t=t))

    @staticmethod
    def extractTextFragment(t: str, wide=False) -> str:
        """
        Extracts the core HTML fragment from a full HTML document string, typically
        obtained from a clipboard or drag-and-drop operation.

        Args:
            t (str): The full HTML document string.
            wide (bool): Deprecated/unused parameter.

        Returns:
            str: The extracted HTML fragment.
        """
        try:
            # Preferentially extracts content between StartFragment/EndFragment comments.
            html = t.split('<!--StartFragment-->')[1].split('<!--EndFragment-->')[0]
        except IndexError:
            # As a fallback, takes the content within the <body> tag.
            html = t.split('<body>')[-1].replace('<!--StartFragment-->', '').split('<!--EndFragment-->')[0]

        return html


class TextOperator:
    """
    Provides core operations and utilities for plain text manipulation.
    """
    audio_char = 65532  # Unicode Private Use Area character used to represent an audio tag.
    para_char = 8233   # Unicode line separator character.
    re_exit_keys = re.compile(f'[{re.escape("".join(Keys.Exits.values()))}]')
    seq_exit_keys = set(Keys.Exits.values()).union(set(digits)).union(set(whitespace))

    @staticmethod
    def is_audio_tag(char: str) -> bool:
        """Checks if a character is the special audio tag character."""
        return ord(char) == TextOperator.audio_char

    def valid(self, word: str, length: int = 1) -> bool:
        """
        Determines if a word is "valid" for processes like autosuggestion.
        A valid word has a minimum length, starts and ends with a Latin letter,
        and does not contain any "exit" characters (delimiters, digits, whitespace).

        Args:
            word (str): The word to validate.
            length (int): The minimum required length of the word.

        Returns:
            bool: True if the word is valid, False otherwise.
        """
        if not word or len(word) < length:
            return False
        
        elect = word[0] in Keys.Latin_Letters and word[-1] in Keys.Latin_Letters
        elect &= not any(c in self.seq_exit_keys for c in word)
        return elect

    def split(self, paragraph: str) -> list[list[str]]:
        """
        Splits a paragraph into a list of phrases, where each phrase is a list of valid words.
        This is used by the autosuggestion system to generate context-aware suggestions.

        Args:
            paragraph (str): The paragraph to split.

        Returns:
            list[list[str]]: A list of phrases (lists of words).
        """
        phrases = [[]]
        for word in self.re_exit_keys.split(paragraph):
            word = word.strip()
            # If the word is valid, add it to the current phrase.
            if self.valid(word):
                phrases[-1].append(word)
            # If the word is invalid (a delimiter) and the current phrase is not empty, start a new phrase.
            elif phrases[-1]: 
                phrases.append([])

        # Filter out any empty phrases that may have been created.
        return [phrase for phrase in phrases if phrase]


class ArabicOperator:
    """
    Provides utilities for processing and cleaning Arabic text.
    """
    hurufs = frozenset('ذضصثقفغعهخحجدشسيبلاتنمكطئءؤرىةوزظإأـ') # The set of Arabic letters.
    digits = list("٠١٢٣٤٥٦٧٨٩") # Arabic-Indic digits.

    @staticmethod
    def clean_harakats(text: str) -> str:
        """Removes Arabic diacritics (harakat) from a string."""
        return Regex.arabic_harakat.sub('', text)

    @staticmethod
    def reformat_hamza(text: str) -> str:
        """Normalizes different forms of Hamza to a plain Alif."""
        return Regex.arabic_hamzas.sub('ا', text).replace('ٓ', '')

    @staticmethod
    def clean(text: str) -> str:
        """Applies both Hamza normalization and harakat removal to a string."""
        return ArabicOperator.clean_harakats(ArabicOperator.reformat_hamza(text))

    @staticmethod
    def clean_alif_lam(text: str) -> str:
        """Removes the "Al-" prefix from a string if it exists."""
        return Regex.arabic_aliflam.sub('', text)

    def wide_arabic_pattern(self, needle: str) -> str:
        """
        Creates a "wide" regex pattern from an Arabic string. This pattern
        allows for optional diacritics between letters, making searches more flexible.

        Args:
            needle (str): The Arabic string to create a pattern from.

        Returns:
            str: A regex pattern string.
        """
        if Regex.arabic_harakat.search(needle):
            needle = self.clean_harakats(needle)

        # Inserts a regex group to match 0-2 diacritics after each Arabic letter.
        return re.sub(f'([{"".join(self.hurufs)}])', r'\1[ًٌٍَُِّْ]{0,2}', needle)

    def is_arabic(self, text: str) -> bool:
        """
        Checks if a string consists entirely of Arabic characters (after cleaning).

        Args:
            text (str): The string to check.

        Returns:
            bool: True if the text is purely Arabic, False otherwise.
        """
        cleaned_text = self.reformat_hamza(self.clean_harakats(text))
        return all(c in self.hurufs for c in cleaned_text if c.strip())


# Global instances for easy access to operator classes.
HTML = HtmlOperator()
TEXT = TextOperator()
Arabic = ArabicOperator()


class QOperator:
    """
    A collection of static methods for applying default styles and configurations
    to PyQt6 text-related objects (QTextBlockFormat, QTextDocument, QFont).
    """
    class ApplyDefault:
        """Encapsulates methods for applying default formatting."""
        @staticmethod
        def BlockFormat(blockformat: QTextBlockFormat):
            """
            Applies default paragraph formatting (justification, indent, line height, margins).
            """
            blockformat.setAlignment(Qt.AlignmentFlag.AlignJustify)
            blockformat.setTextIndent(10)
            blockformat.setLineHeight(100.0, 1) # 100% line height
            blockformat.setLeftMargin(0)
            blockformat.setRightMargin(0)
            blockformat.setTopMargin(0)
            blockformat.setBottomMargin(0)

        @staticmethod
        def Document(document: QTextDocument, font: QFont = None):
            """
            Applies default settings to a QTextDocument (font, indent width, text options).
            """
            if not font:
                font = G.get_font()

            document.setDefaultFont(font)
            document.setIndentWidth(10)
            document.setDefaultTextOption(QTextOption(Qt.AlignmentFlag.AlignLeft))

        @staticmethod
        def Font(font: QFont):
            """
            Applies default font styles (italic, bold, anti-aliasing).
            """
            font.setItalic(False)
            font.setBold(False)
            font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)

        @staticmethod
        def DocumentStyleSheet() -> str:
            """
            Generates a default CSS stylesheet for a QTextDocument, based on global settings.
            """
            return f'''p, li, ul, ol {{
                margin-top:0px;
                margin-bottom:0px;
                margin-left:0px;
                margin-right:0px;
                font-family:'{G.__la_font__}','{G.__ar_font__}';
                font-size:{G.__font_size__}pt;
                text-indent: 10px;
            }}'''
