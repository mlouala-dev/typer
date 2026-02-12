"""
Comprehensive tests for tools.T module.

These cover regex utilities, HTML parsing helpers, text operators,
Arabic utilities, Qt formatting helpers, and the spell checker pipeline.
"""
import pytest


pytest.importorskip("PyQt6")
pytest.importorskip("symspellpy")

from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QTextBlockFormat, QTextDocument, QFont

from symspellpy import SymSpell

from tools import T, G


@pytest.fixture(scope="session")
def qapp():
    """Provide a QApplication instance for Qt-related tests."""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_regex_update_and_complete_page_filter(qapp):
    """Ensure Regex.update and complete_page_filter behave as expected."""
    T.Regex.update()
    raw = (
        f"<p style=\" font-family:'{G.__la_font__}','{G.__ar_font__}'; "
        f"font-size:{G.__font_size__}pt; margin-top:0px; margin-bottom:0px; "
        "margin-left:0px; margin-right:0px; line-height:100%; text-indent:10px;\">X</p>"
        "<img src=\"paragraph_time_123\" width=\"0\" height=\"15\" />"
    )
    out = T.Regex.complete_page_filter(raw)
    assert "font-family" not in out
    assert f"font-size:{G.__font_size__}pt" not in out
    assert "margin-top" not in out
    assert "text-indent" not in out
    assert f'height="{T.HTML.default_height}"' in out


def test_regex_predikt_cleanup_and_tokenize(qapp):
    """Validate Predikt cleanup and tokenize output structure."""
    text = "  fœ   bar  "
    assert T.Regex.Predikt_cleanup(text) == "foe bar"

    tokens = list(T.Regex.tokenize("Hello world! Again"))
    assert tokens[0][1] is None
    assert tokens[0][2] == "Hello"
    assert tokens[0][3] == "world"


def test_build_char_map_and_keys(qapp):
    """Validate buildCharMap and Keys derived character maps."""
    cmap = T.buildCharMap("a", "b")
    assert cmap[ord("a")] == "a"
    assert cmap[ord("b")] == "b"

    assert ord(".") in T.Keys.NewPhrase
    assert ord('"') in T.Keys.Quotes
    assert ord(" ") in T.Keys.NewWord


def test_html_operator_parse_and_extract(qapp):
    """Validate HtmlOperator parsing, paragraph time helpers, and fragment extraction."""
    html = (
        "<p style=\" margin-top:0px;\"><span style=\" font-family:'Arial';\">Hi</span><br /></p>"
        "<img src=\"paragraph_time_456\" width=\"0\" height=\"20\" />"
    )
    parser = T.HtmlOperator()
    parser.feed(html)
    assert len(parser.paragraphs) == 1
    assert "Hi" in str(parser.paragraphs[0])

    assert T.HtmlOperator.hasParagraphTime(html) is True
    assert T.HtmlOperator.paragraphTime(html) == 456
    assert T.HtmlOperator.paragraphTime("<p>nope</p>") == 0

    fragment = "<body><!--StartFragment-->ABC<!--EndFragment--></body>"
    assert T.HtmlOperator.extractTextFragment(fragment) == "ABC"


def test_text_operator_valid_and_split(qapp):
    """Validate TextOperator word validation and phrase splitting."""
    text_op = T.TextOperator()
    assert text_op.valid("Hello") is True
    assert text_op.valid("Hello!") is False
    assert text_op.valid("A", length=2) is False

    phrases = list(text_op.split("Hello world! bad ok"))
    assert phrases == [["Hello", "world"], ["bad", "ok"]]


def test_arabic_operator_clean_and_wide_pattern(qapp):
    """Ensure ArabicOperator cleaning and pattern expansion works."""
    ar = T.ArabicOperator()
    assert ar.clean_harakats("سَلَام") == "سلام"
    assert ar.reformat_hamza("إسلام") == "اسلام"
    assert ar.clean("إسْلَام") == "اسلام"

    pattern = ar.wide_arabic_pattern("سلام")
    assert "س" in pattern
    assert ar.is_arabic("سلام") is True
    assert ar.is_arabic("Hello") is False


def test_qoperator_apply_defaults(qapp):
    """Validate QOperator default formatting helpers on Qt types."""
    block = QTextBlockFormat()
    T.QOperator.ApplyDefault.BlockFormat(block)
    assert block.textIndent() == 10

    doc = QTextDocument()
    T.QOperator.ApplyDefault.Document(doc)
    assert doc.defaultFont().family() == G.__la_font__
    assert doc.indentWidth() == 10

    font = QFont()
    T.QOperator.ApplyDefault.Font(font)
    assert font.italic() is False
    assert font.bold() is False


def test_spellchecker_worker_run_and_word_check(monkeypatch, tmp_path, qapp):
    """Run the worker directly and validate word_check behavior."""
    dict_path = tmp_path / "dict.txt"
    dict_path.write_text("hello\t1\nworld\t2", encoding="utf-8")
    monkeypatch.setattr(T.SpellChecker, "dictionary_path", str(dict_path))

    results = {}

    def capture(dictionary, flat_dictionary):
        results["dictionary"] = dictionary
        results["flat"] = flat_dictionary

    worker = T.SpellChecker.Worker(capture)
    worker.run()

    assert isinstance(results["dictionary"], SymSpell)
    assert "hello" in results["flat"]

    checker = T.SpellChecker()
    checker.dictionary = results["dictionary"]
    checker.flat_dictionary = results["flat"]
    checker.loaded = True
    assert checker.word_check("hello") is True
    assert checker.word_check("unknown") is False


def test_spellchecker_add_writes_file(monkeypatch, tmp_path, qapp):
    """Ensure add writes to file and triggers build."""
    dict_path = tmp_path / "dict.txt"
    dict_path.write_text("", encoding="utf-8")
    monkeypatch.setattr(T.SpellChecker, "dictionary_path", str(dict_path))

    called = {"build": 0}

    def fake_build(self):
        called["build"] += 1

    monkeypatch.setattr(T.SpellChecker, "build", fake_build)
    checker = T.SpellChecker()
    checker.add("alpha")

    content = dict_path.read_text(encoding="utf-8")
    assert "alpha\t1" in content
    assert called["build"] == 1
