import pytest


pytest.importorskip("PyQt6")
pytest.importorskip("symspellpy")
pytest.importorskip("pyaudio")

from tools.T import Regex, HtmlOperator, TextOperator, buildCharMap, HTML


def test_predikt_cleanup_normalizes_whitespace_and_oe():
    if not hasattr(Regex, "Predikt_cleanup_whitespace"):
        pytest.skip("Predikt_cleanup_whitespace is not defined on Regex")
    text = "  fÅ“   bar  "
    assert Regex.Predikt_cleanup(text) == "foe bar"


def test_tokenize_yields_word_pairs():
    text = "Hello world!"
    tokens = list(Regex.tokenize(text))
    # yields (index, prev_word, current_word, next_word)
    assert tokens[0][2] == "Hello"
    assert tokens[0][3] == "world"


def test_complete_page_filter_strips_styles_and_sets_height():
    raw = '''<p style=" font-family:\\'Arial\\',\\'Arial\\'; font-size:12pt;
        margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px;
        line-height:100%; text-indent:10px;">X</p>
        <img src="paragraph_time_123" width="0" height="15" />
    '''
    out = Regex.complete_page_filter(raw)
    assert "font-family" not in out
    assert "font-size:12pt" not in out
    assert "margin-top" not in out
    assert "text-indent" not in out
    assert f'height="{HTML.default_height}"' in out


def test_html_paragraph_time_helpers():
    block = '<img src="paragraph_time_456" width="0" height="20" />'
    assert HtmlOperator.hasParagraphTime(block) is True
    assert HtmlOperator.paragraphTime(block) == 456
    assert HtmlOperator.paragraphTime("<p>nope</p>") == 0


def test_html_extract_text_fragment_markers():
    html = "<body><!--StartFragment-->ABC<!--EndFragment--></body>"
    assert HtmlOperator.extractTextFragment(html) == "ABC"


def test_text_operator_valid_and_split():
    text_op = TextOperator()
    assert text_op.valid("Hello") is True
    assert text_op.valid("Hello!") is False
    phrases = list(text_op.split("Hello world! bad ok"))
    assert phrases == [["Hello", "world"], ["bad", "ok"]]


def test_build_char_map():
    cmap = buildCharMap("a", "b")
    assert cmap[ord("a")] == "a"
    assert cmap[ord("b")] == "b"
