import pytest


pytest.importorskip("PyQt6")
pytest.importorskip("google")
pytest.importorskip("markdown")
pytest.importorskip("markdownify")

from tools.AI import GeminiGeneration


def _make_generator():
    # Bypass __init__ to avoid external API config.
    return GeminiGeneration({}, None)


def test_replace_bullets_converts_asterisks():
    gen = _make_generator()
    text = "* a\n  * b\n- c"
    assert gen.replace_bullets(text) == "- a\n  - b\n- c"


def test_wrap_emojis_with_span():
    gen = _make_generator()
    text = "Hello 😀"
    assert gen.wrap_emojis_with_span(text) == 'Hello <span class="emoji">😀</span>'


def test_convert_to_markdown_strips_audio_and_page_num():
    gen = _make_generator()
    raw = '<img src="audio_record_123" width="0" height="15" /> Hello -[12]-'
    out = gen.convert_to_markdown(raw)
    assert "audio_record_123" not in out
    assert "-[12]-" not in out
