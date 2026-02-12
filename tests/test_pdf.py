import pytest


pytest.importorskip("PyQt6")
pytest.importorskip("fitz")

from PyQt6.QtWidgets import QApplication

from tools.PDF import PDF_Exporter


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


class FakePage:
    def __init__(self, content: str):
        self.content = content


class FakeBook:
    def __init__(self, pages: dict):
        self._pages = pages

    def pages(self):
        return list(self._pages.keys())

    def __getitem__(self, key):
        return self._pages[key]


def test_split_html_extracts_head_body(qapp):
    exporter = PDF_Exporter()
    html = "<html><head><style>.x{}</style></head><body><p>Hi</p></body></html>"
    head, body = exporter._split_html(html)
    assert "<style>" in head
    assert "<p>Hi</p>" in body


def test_split_html_fallbacks_when_missing(qapp):
    exporter = PDF_Exporter()
    html = "<div>No head or body</div>"
    head, body = exporter._split_html(html)
    assert head == ""
    assert body == html


def test_has_content_detects_visible_text(qapp):
    assert PDF_Exporter._has_content("<html><body>   </body></html>") is False
    assert PDF_Exporter._has_content("<html><body>Hello</body></html>") is True


def test_build_book_html_joins_pages_and_skips_empty(qapp):
    exporter = PDF_Exporter()
    pages = {
        2: FakePage("<html><head><style>.a{}</style></head><body>First</body></html>"),
        1: FakePage("<html><body>   </body></html>"),
        3: FakePage("<html><head><style>.b{}</style></head><body>Second</body></html>"),
    }
    book = FakeBook(pages)
    html = exporter.build_book_html(book)
    assert "<style>.a" in html
    assert "<style>.b" not in html
    assert "First" in html
    assert "Second" in html
    assert "   " not in html


def test_export_book_no_path_emits_log_and_finished(qapp):
    exporter = PDF_Exporter()
    logs = []
    finished = []
    exporter.log.connect(lambda msg: logs.append(msg))
    exporter.finished.connect(lambda: finished.append(True))
    exporter.settings["path"] = ""
    exporter.export_book(book=FakeBook({1: FakePage("<html><body>Hi</body></html>")}))
    assert logs[0] == "No output path selected."
    assert finished


def test_export_book_calls_render_and_emits_progress(qapp, tmp_path):
    exporter = PDF_Exporter()
    rendered = {}
    progress_events = []
    exporter.progress.connect(lambda pct, msg: progress_events.append((pct, msg)))
    exporter.log.connect(lambda msg: None)
    exporter.finished.connect(lambda: None)

    exporter.settings["path"] = str(tmp_path / "out.pdf")

    def fake_build(_book):
        return "<html><body>Hi</body></html>"

    def fake_render(html, path):
        rendered["html"] = html
        rendered["path"] = path

    exporter.build_book_html = fake_build
    exporter.render_html_to_pdf = fake_render

    exporter.export_book(book=FakeBook({1: FakePage("<html><body>Hi</body></html>")}))

    assert rendered["path"].endswith("out.pdf")
    assert "Hi" in rendered["html"]
    assert progress_events[0][0] == 80
    assert progress_events[-1][0] == 100
