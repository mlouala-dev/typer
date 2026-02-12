"""
PDF viewer and export helpers.

This module provides a lightweight PDF viewer (PyMuPDF) and a simplified
PDF export pipeline that renders the whole book by joining all pages into
one HTML document and printing it via Qt's PDF printer. When available,
Qt WebEngine is used as a lighter HTML-to-PDF renderer and Qt's printer
backend is kept as a fallback.
"""
import os
import re
import tempfile
import time

import fitz

from PyQt6 import QtPrintSupport
from PyQt6.QtCore import QPoint, QRect, QRectF, QSize, QSizeF, Qt, pyqtSignal, QThread, QMarginsF, QEventLoop, QUrl
from PyQt6.QtGui import QCloseEvent, QColor, QFont, QImage, QMouseEvent, QPainter, QPageLayout, QPageSize, QPen, QPixmap, QResizeEvent, QWheelEvent, QTextDocument, QShowEvent
from PyQt6.QtWidgets import QLabel, QMenu, QSizePolicy, QVBoxLayout, QWidget, QMainWindow, QApplication

from tools import G, S

try:
    from PyQt6.QtWebEngineCore import QWebEnginePage
    _WEBENGINE_AVAILABLE = True
except Exception:
    QWebEnginePage = None
    _WEBENGINE_AVAILABLE = False


class Viewer(QWidget):
    """
    Minimal PDF viewer widget.

    This widget renders a single PDF page as a QPixmap, handles basic
    navigation (mouse wheel), and exposes a TOC-based context menu on
    right/middle click.
    """
    doc: fitz.Document
    win: QMainWindow
    pageChanged = pyqtSignal(int)
    documentLoaded = pyqtSignal()
    doc = None
    toc = []

    def __init__(self, parent: QMainWindow = None, **kwargs):
        """
        Build the viewer and optionally load a document for debugging.

        :param parent: optional QMainWindow used for navigation callbacks.
        :param kwargs: optional keyword args, including `filename` to auto-load.
        """
        super(Viewer, self).__init__(parent)
        self.win = parent
        self.current_page = 0
        self.ratio = 1
        self.pixmap = QPixmap()

        layout = QVBoxLayout(self)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.view = QLabel(self)
        self.view.setContentsMargins(0, 0, 0, 0)
        self.view.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

        layout.addWidget(self.view, stretch=1)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.setLayout(layout)

        # If a filename is provided (debug), load it immediately.
        if 'filename' in kwargs:
            self.load_doc(kwargs['filename'])

    def mousePressEvent(self, e: QMouseEvent):
        """
        Overrides mousePressEvent to catch the middle and right click.

        Right or middle click displays the PDF's TOC as a context menu and
        allows fast navigation to a selected page.
        """
        if e.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            menu = QMenu()
            actions = {}

            # Build a menu from the document's TOC entries.
            for lvl, title, page in self.toc:
                actions[menu.addAction(title)] = page

            # Display the menu for a quick jump.
            action = menu.exec(self.mapToGlobal(e.pos()))

            # If a menu item was chosen, jump to the corresponding page.
            if action in actions:
                self.current_page = actions[action] - 1
                self.load_page(actions[action] - 1)

    def wheelEvent(self, e: QWheelEvent):
        """
        Overrides wheelEvent to switch between PDF pages.

        The current page is clamped to valid bounds and persisted to
        `S.LOCAL.page` for global synchronization.
        """
        # prevent event forwarding
        e.ignore()

        # Determine if we scroll up or down.
        if e.angleDelta().y() > 0:

            # Clamp to avoid out-of-range errors.
            self.current_page = max(self.current_page - 1, 0)

        # Scroll down.
        else:
            self.current_page = min(self.current_page + 1, self.doc.page_count - 1)

        # Persist current page in shared settings.
        S.LOCAL.page = self.current_page

        # Display the new page.
        self.load_page()

        # Emit status for any listeners.
        self.pageChanged.emit(self.current_page)

    def mouseDoubleClickEvent(self, e: QMouseEvent):
        """
        Overrides mouseDoubleClickEvent to open the "go to" dialog.
        """
        if e.button() == Qt.MouseButton.LeftButton:
            self.win.goTo()

    @G.log
    def load_doc(self):
        """
        Load the currently configured PDF document.

        Uses `S.LOCAL.PDF` as the file path, stores the aspect ratio of the
        first page, and extracts the PDF's table of contents.
        """
        self.doc = fitz.Document(S.LOCAL.PDF)
        self.ratio = self.doc.page_cropbox(0).width / self.doc.page_cropbox(0).height

        # Extract the table of content for fast navigation.
        self.toc = self.doc.get_toc()

        # Notify listeners that a document is loaded.
        self.documentLoaded.emit()

    @G.log
    def load_page(self, *args):
        """
        Load the given page of the loaded PDF.

        This method respects the global `S.LOCAL.page` and will clamp to the
        available page range.
        """
        # Abort if there is no document loaded.
        if not self.doc:
            return

        page_num = max(min(S.LOCAL.page, self.doc.page_count - 1), 0)
        self.current_page = page_num

        # Redraw the pixmap for the current page.
        self.redrawPixmap(page_num)

    def redrawPixmap(self, page: int):
        """
        Redraw the pixmap for the current page.
        :param page: the page number
        """

        # Abort if the PDF document isn't set yet.
        if not self.doc:
            return

        self.makePixmap(page)

        # Scale the pixmap to fit the widget width with a quality factor.
        pixmap = self.pixmap.scaledToWidth(self.width() * 3, Qt.TransformationMode.SmoothTransformation)

        # Set the pixmap on the label for display.
        self.view.setPixmap(pixmap)
        self.view.setScaledContents(True)

    def makePixmap(self, page_num: int, for_printing=False) -> QPixmap:
        """
        Create a pixmap from a PDF page.

        :param page_num: the PDF page number (0-based).
        :param for_printing: if True, render at higher resolution (300 DPI).
        :return: the rendered page pixmap.
        """
        # Load the page data from the PDF document.
        page_data = self.doc.load_page(page_num)

        # Upscaling ratio for high-res rendering.
        ratio = 10 if for_printing else 1

        # Render page to a pixmap with no alpha channel.
        page = page_data.get_pixmap(matrix=fitz.Matrix(ratio, ratio), dpi=300, alpha=False)

        # Use a consistent image format for optional inversion.
        image_format = QImage.Format.Format_RGB888

        # Convert the raw pixmap buffer to QImage then to QPixmap.
        image_data = QImage(
            page.samples,
            page.width,
            page.height,
            page.stride,
            image_format
        )

        # Optional viewer inversion (dark mode style).
        if S.LOCAL.viewer_invert:
            image_data.invertPixels()

        self.pixmap = QPixmap()
        self.pixmap.convertFromImage(image_data)

        return self.pixmap

    @G.debug
    def resizeEvent(self, e: QResizeEvent):
        """
        Reload the page when the viewer is resized.

        This keeps the rendered pixmap consistent with the new widget size.
        """
        super(Viewer, self).resizeEvent(e)

        self.redrawPixmap(self.current_page)


class ViewerFrame(QWidget):
    """
    Wrapper widget that hosts the Viewer and a topics sidebar.

    The frame keeps the viewer aspect ratio stable and toggles behavior
    depending on whether it is docked or floating.
    """
    docked = False

    def __init__(self, viewer: Viewer, topics_display: QWidget):
        """
        Create a frame for the viewer and attach the topics display.

        :param viewer: the Viewer instance to display.
        :param topics_display: widget listing topics for the current page.
        """
        super(ViewerFrame, self).__init__()
        self.viewer = viewer
        self.viewer.documentLoaded.connect(self.forceResize)
        self.setWindowIcon(G.icon('Orientation-Portrait--Streamline-Core'))

        viewer_frame_layout = QVBoxLayout(self)
        viewer_frame_layout.addWidget(viewer, stretch=1)
        self.setLayout(viewer_frame_layout)

        viewer_frame_layout.setContentsMargins(0, 0, 0, 0)
        viewer_frame_layout.setSpacing(0)
        viewer_frame_layout.addWidget(topics_display, stretch=1)
        viewer_frame_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

    @G.debug
    def forceResize(self):
        """
        Resize the frame to match the viewer's aspect ratio.
        """
        w, h = self.width(), int(self.width() / self.viewer.ratio)
        self.resize(QSize(w, h))

    @G.debug
    def resizeEvent(self, e: QResizeEvent):
        """
        Keep the viewer size consistent with the frame and docking mode.
        """
        if self.docked:
            w = int(e.size().height() * self.viewer.ratio)
            e.ignore()
            self.viewer.resize(QSize(w, e.size().height()))
            self.setMaximumWidth(w)
        else:
            w = e.size().width()
            h = int(w / self.viewer.ratio)
            e.ignore()
            self.resize(QSize(w, h))

    def closeEvent(self, e: QCloseEvent):
        """
        Persist viewer visibility when the frame closes.
        """
        S.LOCAL.viewer = False
        S.LOCAL.saveSetting('viewer')
        super().closeEvent(e)

    def showEvent(self, e: QShowEvent):
        """
        Persist viewer visibility when the frame is shown.
        """
        S.LOCAL.viewer = True
        S.LOCAL.saveSetting('viewer')
        super().showEvent(e)


class PDF_Exporter(QThread):
    """
    PDF export worker that renders the entire book as one HTML document.

    It builds a single long HTML body by concatenating all page bodies,
    then paginates and paints it to PDF while adding optional headers,
    footers, and page numbers.
    """
    finished = pyqtSignal()
    progress = pyqtSignal(int, str)
    log = pyqtSignal(str)

    # Regex helpers used to extract only the <head> and <body> contents
    # from each page's HTML fragment.
    _html_head_re = re.compile(r'<head.*?>(.*?)</head>', re.IGNORECASE | re.DOTALL)
    _html_body_re = re.compile(r'<body.*?>(.*?)</body>', re.IGNORECASE | re.DOTALL)

    def __init__(self):
        super().__init__()
        # User-configurable export settings populated by the dialog.
        # - path: destination PDF file path
        # - hq: high-quality (higher DPI) rendering
        # - factor: global font scaling factor applied to the whole export
        # - header: header text printed at the top of each page
        # - footer: footer text printed at the bottom of each page
        # - page_numbers: toggle page numbering in footer
        self.settings = {
            'path': '',
            'hq': False,
            'factor': 1.0,
            'header': '',
            'footer': '',
            'page_numbers': True,
            'pages': None,
            'engine': 'auto'
        }

    def run(self):
        """
        QThread entry point.
        """
        # Delegate all work to the synchronous export method. The dialog
        # can call export_book() directly too, but using QThread keeps
        # the UI responsive if this gets moved back to a background thread.
        self.export_book()

    def export_book(self, book=None):
        """
        Export the given book to a PDF file.

        Args:
            book: optional book instance, defaults to S.LOCAL.BOOK.
        """
        # Default to the currently opened book in the application.
        book = book or S.LOCAL.BOOK
        path = (self.settings.get('path') or '').strip()

        if not path:
            # Fail fast when no destination path is provided.
            self.log.emit('No output path selected.')
            self.finished.emit()
            return

        self.log.emit('Building HTML from book pages...')
        pages = self.settings.get('pages')
        if pages is None:
            html = self.build_book_html(book)
        else:
            try:
                html = self.build_book_html(book, pages=pages)
            except TypeError:
                html = self.build_book_html(book)

        if not html.strip():
            # Nothing to export after filtering empty pages.
            self.log.emit('No content to export.')
            self.finished.emit()
            return

        self.progress.emit(80, 'Rendering PDF')
        self.log.emit('Rendering PDF...')
        # Render the aggregated HTML into a single PDF file (with headers/footers).
        self.render_html_to_pdf(html, path)
        self.log.emit('PDF export finished.')
        self.progress.emit(100, 'PDF export finished')
        self.finished.emit()

    def build_book_html(self, book, pages=None) -> str:
        """
        Join all pages into a single HTML document.
        """
        # Collect all page ids in order so the export follows the book flow.
        all_pages = sorted(book.pages())
        if pages is None:
            pages = all_pages
        else:
            page_set = set(pages)
            pages = [p for p in all_pages if p in page_set]

        if not pages:
            return ''

        head_parts = []
        body_parts = []

        # Progress scaling: collecting pages is roughly the first 60%.
        total = max(len(pages), 1)

        for idx, page in enumerate(pages, start=1):
            # Page content is stored as HTML (with <head>/<body> or fragments).
            page_html = book[page].content

            if not self._has_content(page_html):
                # Skip pages that only contain empty HTML or whitespace.
                continue

            head, body = self._split_html(page_html)

            if head and not head_parts:
                # Only keep the first head section to avoid duplicated
                # styles or scripts across pages.
                head_parts.append(head)

            if body:
                # Concatenate bodies in order; this becomes one long document.
                body_parts.append(body)

            progress = int((idx / total) * 60)
            self.progress.emit(progress, f'Collecting page {page}')

        head_html = '\n'.join(head_parts)
        body_html = '\n'.join(body_parts)

        # Wrap everything into a single HTML document so Qt can paginate it.
        return f'<!DOCTYPE html><html><head>{head_html}</head><body>{body_html}</body></html>'

    @staticmethod
    def _css_escape(text: str) -> str:
        """
        Escape text for inclusion in a CSS string literal.
        """
        return (
            (text or '')
            .replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\r", " ")
            .replace("\n", " ")
            .strip()
        )

    def _build_weasyprint_css(self, base_font: QFont, factor: float, header_text: str, footer_text: str, show_numbers: bool) -> str:
        """
        Build a minimal CSS override for WeasyPrint output.
        """
        base_size = base_font.pointSizeF() if base_font.pointSizeF() > 0 else 12.0
        scaled_size = max(base_size * factor, 1.0)
        family = base_font.family()

        header_text = (header_text or '').strip()
        footer_text = (footer_text or '').strip()

        top_content = ''
        bottom_content = ''

        if header_text:
            top_content = f"\"{self._css_escape(header_text)}\""

        if footer_text or show_numbers:
            parts = []
            if footer_text:
                parts.append(f"\"{self._css_escape(footer_text)}\"")
            if show_numbers:
                if footer_text:
                    parts.append("\" - \"")
                parts.extend(["\"Page \"", "counter(page)", "\" / \"", "counter(pages)"])
            bottom_content = " ".join(parts)

        page_rule = [
            "@page {",
            "  size: A4;",
            "  margin: 10mm;"
        ]
        if top_content:
            page_rule.append(f"  @top-center {{ content: {top_content}; }}")
        if bottom_content:
            page_rule.append(f"  @bottom-center {{ content: {bottom_content}; }}")
        page_rule.append("}")

        css_parts = [
            "\n".join(page_rule),
            "body { margin: 0; }",
            f"html {{ font-size: {scaled_size:.2f}pt; }}"
        ]

        if family:
            css_parts.append(f"body {{ font-family: \"{self._css_escape(family)}\"; }}")

        return "\n".join(css_parts)

    def _build_webengine_css(self, base_font: QFont, factor: float) -> str:
        """
        Build a minimal CSS override for WebEngine output.
        """
        base_size = base_font.pointSizeF() if base_font.pointSizeF() > 0 else 12.0
        scaled_size = max(base_size * factor, 1.0)
        family = base_font.family()

        css_parts = [
            "@page { size: A4; margin: 10mm; }",
            "body { margin: 0; }",
            f"html {{ font-size: {scaled_size:.2f}pt; }}"
        ]

        if family:
            css_parts.append(f"body {{ font-family: \"{self._css_escape(family)}\"; }}")

        return "\n".join(css_parts)

    @staticmethod
    def _inject_style(html: str, style_text: str) -> str:
        """
        Inject a <style> block into the HTML <head>.
        """
        style_block = f"<style>{style_text}</style>"
        if re.search(r"</head\s*>", html, flags=re.IGNORECASE):
            return re.sub(r"</head\s*>", style_block + "</head>", html, count=1, flags=re.IGNORECASE)
        if re.search(r"<html[^>]*>", html, flags=re.IGNORECASE):
            return re.sub(r"<html[^>]*>", lambda m: m.group(0) + "<head>" + style_block + "</head>", html, count=1, flags=re.IGNORECASE)
        return "<head>" + style_block + "</head>" + html

    def _stamp_pdf_headers_footers(self, source_path: str, dest_path: str, base_font: QFont, factor: float, header_text: str, footer_text: str, show_numbers: bool):
        """
        Stamp header/footer text and optional page numbers onto a PDF file.
        """
        header_text = (header_text or '').strip()
        footer_text = (footer_text or '').strip()
        if not header_text and not footer_text and not show_numbers:
            if source_path != dest_path:
                os.replace(source_path, dest_path)
            return

        base_size = base_font.pointSizeF() if base_font.pointSizeF() > 0 else 12.0
        font_size = max(base_size * factor * 0.9, 8.0)

        margin_pt = (10.0 / 25.4) * 72.0

        doc = fitz.open(source_path)
        page_count = doc.page_count
        if page_count < 1:
            doc.close()
            if source_path != dest_path:
                os.replace(source_path, dest_path)
            return

        for page_index in range(page_count):
            page = doc.load_page(page_index)
            rect = page.rect

            header_rect = fitz.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + margin_pt)
            footer_rect = fitz.Rect(rect.x0, rect.y1 - margin_pt, rect.x1, rect.y1)

            if header_text:
                page.insert_textbox(
                    header_rect,
                    header_text,
                    fontsize=font_size,
                    fontname="helv",
                    align=1
                )

            footer_line = footer_text
            if show_numbers:
                page_label = f"Page {page_index + 1}/{page_count}"
                footer_line = f"{footer_text} - {page_label}".strip(" -")

            if footer_line:
                page.insert_textbox(
                    footer_rect,
                    footer_line,
                    fontsize=font_size,
                    fontname="helv",
                    align=1
                )

        if os.path.exists(dest_path):
            try:
                os.remove(dest_path)
            except OSError:
                doc.close()
                raise

        doc.save(dest_path, deflate=True, garbage=4)
        doc.close()

        if source_path != dest_path:
            try:
                os.remove(source_path)
            except OSError:
                pass

    def _render_html_to_pdf_webengine(self, html: str, path: str):
        """
        Render HTML to PDF using Qt WebEngine.
        """
        if not _WEBENGINE_AVAILABLE:
            raise RuntimeError("Qt WebEngine is not available.")

        app = QApplication.instance()
        if app is None:
            raise RuntimeError("QApplication is not initialized.")
        if QThread.currentThread() != app.thread():
            raise RuntimeError("Qt WebEngine requires the GUI thread.")

        base_font = G.get_font()
        factor = max(float(self.settings.get('factor', 1.0)), 0.1)
        css = self._build_webengine_css(base_font, factor)
        html = self._inject_style(html, css)

        base_dir = getattr(S.GLOBAL, 'default_path', '') or os.getcwd()
        base_url = QUrl.fromLocalFile(os.path.join(base_dir, ""))

        page = QWebEnginePage()

        def wait_for_load() -> bool:
            load_loop = QEventLoop()
            load_ok = {'ok': False}

            def on_load_finished(ok: bool):
                load_ok['ok'] = bool(ok)
                load_loop.quit()

            page.loadFinished.connect(on_load_finished)
            load_loop.exec()
            page.loadFinished.disconnect(on_load_finished)
            return load_ok['ok']

        temp_html_path = None
        load_ok = False

        # Large HTML strings can fail with setHtml; use a file-based load when big.
        if len(html) <= 1_000_000:
            page.setHtml(html, base_url)
            load_ok = wait_for_load()

        if not load_ok:
            if len(html) > 1_000_000:
                self.log.emit("Large HTML detected; loading via temporary file for WebEngine.")
            else:
                self.log.emit("WebEngine setHtml failed; retrying with temporary file.")

            temp_html_path = os.path.join(
                tempfile.gettempdir(),
                f"typer_export_{os.getpid()}_{int(time.time() * 1000)}.html"
            )
            with open(temp_html_path, "w", encoding="utf-8") as handle:
                handle.write(html)

            page.load(QUrl.fromLocalFile(temp_html_path))
            load_ok = wait_for_load()

        if not load_ok:
            if temp_html_path and os.path.exists(temp_html_path):
                try:
                    os.remove(temp_html_path)
                except OSError:
                    pass
            raise RuntimeError("Qt WebEngine failed to load HTML.")

        layout = QPageLayout(
            QPageSize(QPageSize.PageSizeId.A4),
            QPageLayout.Orientation.Portrait,
            QMarginsF(10, 10, 10, 10),
            QPageLayout.Unit.Millimeter
        )

        print_loop = QEventLoop()
        done = {'ok': False}

        def on_print_finished(_path: str, ok: bool):
            done['ok'] = bool(ok)
            print_loop.quit()

        output_path = path
        header_text = self.settings.get('header') or ''
        footer_text = self.settings.get('footer') or ''
        show_numbers = bool(self.settings.get('page_numbers', True))
        needs_stamp = bool(header_text.strip() or footer_text.strip() or show_numbers)

        if needs_stamp:
            output_path = path + ".webengine.pdf"

        if hasattr(page, "pdfPrintingFinished"):
            page.pdfPrintingFinished.connect(on_print_finished)
            page.printToPdf(output_path, layout)
            print_loop.exec()
            if not done['ok']:
                raise RuntimeError("Qt WebEngine failed to write PDF.")
        else:
            data_holder = {'data': None}

            def on_pdf_ready(data):
                data_holder['data'] = bytes(data)
                print_loop.quit()

            page.printToPdf(on_pdf_ready, layout)
            print_loop.exec()
            if not data_holder['data']:
                raise RuntimeError("Qt WebEngine failed to generate PDF.")
            with open(output_path, "wb") as handle:
                handle.write(data_holder['data'])

        page.deleteLater()
        QApplication.processEvents()

        if temp_html_path and os.path.exists(temp_html_path):
            try:
                os.remove(temp_html_path)
            except OSError:
                pass

        if needs_stamp:
            self._stamp_pdf_headers_footers(output_path, path, base_font, factor, header_text, footer_text, show_numbers)

    def _render_html_to_pdf_qt(self, html: str, path: str):
        """
        Render the given HTML to PDF using Qt's printer backend.
        """
        # Choose printer quality based on the user's "High Quality" toggle.
        if self.settings.get('hq'):
            printer = QtPrintSupport.QPrinter(QtPrintSupport.QPrinter.PrinterMode.HighResolution)
            printer.setResolution(300)
        else:
            printer = QtPrintSupport.QPrinter()
            printer.setResolution(96)

        printer.setOutputFormat(QtPrintSupport.QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(path)
        printer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
        printer.setPageMargins(QMarginsF(10, 10, 10, 10), QPageLayout.Unit.Millimeter)

        # Scale the base app font by the provided factor to mimic zoom.
        base_font = G.get_font()
        base_size = base_font.pointSizeF() if base_font.pointSizeF() > 0 else 12.0
        factor = max(float(self.settings.get('factor', 1.0)), 0.1)
        font = QFont(base_font)
        font.setPointSizeF(base_size * factor)

        # QTextDocument handles layout and pagination for us.
        doc = QTextDocument()
        doc.setDefaultFont(font)
        doc.setHtml(html)

        # Header/footer text and page-number toggle.
        header_text = (self.settings.get('header') or '').strip()
        footer_text = (self.settings.get('footer') or '').strip()
        show_numbers = bool(self.settings.get('page_numbers', True))

        # If there is no header/footer, use Qt's built-in printing for leaner output.
        if not header_text and not footer_text and not show_numbers:
            page_rect = printer.pageRect(QtPrintSupport.QPrinter.Unit.Point)
            doc.setPageSize(QSizeF(page_rect.size()))
            print_method = getattr(doc, "print", None) or getattr(doc, "print_", None)
            if print_method:
                print_method(printer)
                return

        # Reserve header/footer areas and lay out content within the remaining space.
        def mm_to_px(mm: float) -> float:
            return mm / 25.4 * printer.resolution()

        header_height = mm_to_px(10)
        footer_height = mm_to_px(10)

        page_rect = printer.pageRect(QtPrintSupport.QPrinter.Unit.DevicePixel)
        content_rect = QRectF(
            page_rect.left(),
            page_rect.top() + header_height,
            page_rect.width(),
            page_rect.height() - header_height - footer_height
        )

        doc.setPageSize(QSizeF(content_rect.size()))
        page_count = max(doc.pageCount(), 1)

        header_font = QFont(font)
        footer_font = QFont(font)
        header_font.setPointSizeF(max(font.pointSizeF() * 0.9, 8.0))
        footer_font.setPointSizeF(max(font.pointSizeF() * 0.9, 8.0))

        painter = QPainter(printer)

        for page_index in range(page_count):
            # Draw the page slice of the document inside the content rect.
            painter.save()
            painter.setClipRect(content_rect)
            painter.translate(content_rect.left(), content_rect.top() - page_index * content_rect.height())
            doc.drawContents(painter)
            painter.restore()

            # Header (centered).
            if header_text:
                painter.save()
                painter.setFont(header_font)
                painter.drawText(
                    QRectF(page_rect.left(), page_rect.top(), page_rect.width(), header_height),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter,
                    header_text
                )
                painter.restore()

            # Footer with optional page numbers (centered).
            footer_line = footer_text
            if show_numbers:
                page_label = f"Page {page_index + 1}/{page_count}"
                footer_line = f"{footer_text} - {page_label}".strip(" -")

            if footer_line:
                painter.save()
                painter.setFont(footer_font)
                painter.drawText(
                    QRectF(page_rect.left(), page_rect.bottom() - footer_height, page_rect.width(), footer_height),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter,
                    footer_line
                )
                painter.restore()

            # Advance to the next PDF page.
            if page_index < page_count - 1:
                printer.newPage()

            # Emit progress for UI feedback while rendering.
            progress = 80 + int(((page_index + 1) / page_count) * 20)
            self.progress.emit(progress, f'Rendering page {page_index + 1}/{page_count}')

        painter.end()

    def render_html_to_pdf(self, html: str, path: str):
        """
        Render the given HTML to PDF.

        Prefer Qt WebEngine (lighter output) when available, and fall back
        to Qt's printer backend otherwise.
        """
        engine = (self.settings.get('engine') or 'auto').strip().lower()

        if engine in ('auto', 'webengine') and _WEBENGINE_AVAILABLE:
            try:
                self._render_html_to_pdf_webengine(html, path)
                return
            except Exception as exc:
                self.log.emit(f"Qt WebEngine failed ({exc}). Falling back to Qt PDF renderer.")

        self._render_html_to_pdf_qt(html, path)

    def _split_html(self, html_text: str) -> tuple[str, str]:
        """
        Extract <head> and <body> contents from a page's HTML.

        Returns:
            (head, body) strings. If no <head> or <body> tags are found,
            head is empty and body falls back to the full html_text.
        """
        head = ''
        body = html_text

        head_match = self._html_head_re.search(html_text)
        if head_match:
            head = head_match.group(1)

        body_match = self._html_body_re.search(html_text)
        if body_match:
            body = body_match.group(1)

        return head, body

    @staticmethod
    def _has_content(html_text: str) -> bool:
        """
        Determine whether the HTML has visible text content.
        """
        doc = QTextDocument()
        doc.setHtml(html_text)
        return len(doc.toPlainText().strip()) > 0


if __name__ == "__main__":
    import sys
    from PyQt6.QtWidgets import QApplication

    def except_hook(cls, exception, traceback):
        sys.__excepthook__(cls, exception, traceback)

    sys.excepthook = except_hook
    app = QApplication(sys.argv)
    editor = Viewer()
    editor.show()
    editor.load_doc(r"example-local-path")
    editor.load_page(editor.current_page)
    app.exec()
