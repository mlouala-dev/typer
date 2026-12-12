"""
Tests for tools.AI Gemini helpers.

These tests stub the Gemini client to avoid network calls and verify:
- Markdown/HTML helper behavior.
- Prompt path selection (simple vs hadith).
- Error and empty-input fallbacks.
- Emoji wrapping and bullet normalization.
"""
import pytest


pytest.importorskip("PyQt6")
pytest.importorskip("markdown")
pytest.importorskip("markdownify")
pytest.importorskip("google.genai")

from PyQt6.QtWidgets import QApplication

from tools import AI


@pytest.fixture(scope="session")
def qapp():
    """
    Provide a QApplication instance for tests that touch Qt classes.
    """
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class FakeResponse:
    """
    Minimal stand-in for the Gemini response object.
    """
    def __init__(self, text):
        self.text = text


class FakeModels:
    """
    Fake models namespace exposing generate_content.
    """
    def __init__(self, text):
        self._text = text

    def generate_content(self, model=None, contents=None):
        return FakeResponse(self._text)


class FakeClient:
    """
    Fake client wrapper with a models attribute.
    """
    def __init__(self, text):
        self.models = FakeModels(text)


def test_helpers_double_indent_and_bullets_and_emojis(qapp, monkeypatch):
    """
    Validate helper transformations for indentation, bullets, and emojis.
    """
    payload = {"step": 0, "parts": [], "html_part": "<p>Test</p>"}
    monkeypatch.setenv("GEMINI_API", "dummy")
    monkeypatch.setattr(AI.genai, "Client", lambda **_kwargs: FakeClient("ok"))
    worker = AI.GeminiGeneration(payload, lambda *_: None)
    worker.done = lambda name: None

    assert worker.double_indent(type("m", (), {"group": lambda _self, i: "  "})()) == "    "

    md_text = "* a\n  * b\ntext"
    assert worker.replace_bullets(md_text).splitlines()[:2] == ["- a", "  - b"]

    html = "Hi 🙂!"
    wrapped = worker.wrap_emojis_with_span(html)
    assert '<span class="emoji">' in wrapped


def test_convert_to_markdown_strips_audio_and_page_number(qapp, monkeypatch):
    """
    Ensure markdown conversion removes audio tags and page-number markers.
    """
    payload = {"step": 0, "parts": [], "html_part": "<p>Test</p>"}
    monkeypatch.setenv("GEMINI_API", "dummy")
    monkeypatch.setattr(AI.genai, "Client", lambda **_kwargs: FakeClient("ok"))
    worker = AI.GeminiGeneration(payload, lambda *_: None)
    worker.done = lambda name: None

    raw = '<p>Text -[12]-</p><img src="x" width="0" height="15" />'
    md = worker.convert_to_markdown(raw)
    assert "-[12]-" not in md
    assert "img" not in md


def test_missing_key_does_not_initialize_client(monkeypatch):
    monkeypatch.delenv("GEMINI_API", raising=False)
    monkeypatch.setattr(AI.genai, "Client", lambda **_kwargs: pytest.fail("unexpected Gemini client"))

    with pytest.raises(ValueError, match="GEMINI_API"):
        AI.GeminiGeneration({}, lambda *_: None)


def test_run_simple_prompt_success(monkeypatch, qapp):
    """
    Exercise the simple prompt path and verify HTML output structure.
    """
    monkeypatch.setenv("GEMINI_API", "dummy")
    payload = {"step": 0, "parts": ["<p>simple text</p>"], "html_part": "<p>simple text</p>"}
    results = {}

    def callback(*args):
        results["args"] = args

    worker = AI.GeminiGeneration(payload, callback)
    worker.client = FakeClient("# Title\n\n- item 🙂")
    worker.done = lambda name: None
    worker.run()

    assert results["args"][0] == 0
    html = results["args"][1]
    assert "<h1" in html or "font-size:17pt" in html
    assert 'class="emoji"' in html


def test_run_hadith_prompt_success(monkeypatch, qapp):
    """
    Exercise the hadith prompt path and verify reconstruction includes audio and matn.
    """
    monkeypatch.setenv("GEMINI_API", "dummy")
    hadith = '<p><span>1</span> [2] matn (deg)</p><img src="audio" width="0" height="15" />'
    explain = '<p><span style=" font-size:19pt;">Header</span></p><p>details</p>'
    payload = {"step": 0, "parts": [hadith, explain], "html_part": hadith}
    results = {}

    def callback(*args):
        results["args"] = args

    worker = AI.GeminiGeneration(payload, callback)
    worker.client = FakeClient("# Explication\n\ntext")
    worker.done = lambda name: None
    worker.run()

    assert results["args"][0] == 0
    html = results["args"][1]
    assert "audio" in html
    assert "matn" in html
    assert "Explication" in html


def test_run_empty_part_triggers_assertion(monkeypatch, qapp):
    """
    Ensure empty input triggers the AssertionError path and emits only the step.
    """
    monkeypatch.setenv("GEMINI_API", "dummy")
    payload = {"step": 0, "parts": ["<p> </p>"], "html_part": "<p> </p>"}
    results = {}

    def callback(*args):
        results["args"] = args

    worker = AI.GeminiGeneration(payload, callback)
    worker.client = FakeClient("ignored")
    worker.done = lambda name: None
    worker.run()

    assert results["args"] == (0,)


def test_run_exception_path_returns_raw(monkeypatch, qapp):
    """
    Force a client error and verify the fallback returns raw HTML.
    """
    monkeypatch.setenv("GEMINI_API", "dummy")
    html_part = "<p>text</p>"
    payload = {"step": 0, "parts": [html_part, "<p>explain</p>"], "html_part": html_part}
    results = {}

    def callback(*args):
        results["args"] = args

    class ExplodingClient:
        """
        Client stub that raises to trigger exception handling.
        """
        def __init__(self):
            self.models = self

        def generate_content(self, model=None, contents=None):
            raise RuntimeError("boom")

    worker = AI.GeminiGeneration(payload, callback)
    worker.client = ExplodingClient()
    worker.done = lambda name: None
    worker.run()

    assert results["args"][0] == 0
    assert results["args"][1].startswith(html_part)
