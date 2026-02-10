# بسم الله الرحمان الرحيم
"""
This module contains the UI components for the Typer application.

It includes the following classes:
- SplashScreen: A splash screen to display while the application is loading.
- Toolbar: A base class for toolbars.
- MainToolbar: The main toolbar of the application.
- TextToolbar: The toolbar for text formatting.
- Summary: A tree view that displays a summary of the document.
- StatusBar: The status bar of the application.
- BreadCrumbs: A breadcrumbs navigation widget.
- TopicsBar: A bar to display and manage topics for the current page.
"""
import time
from functools import partial
from math import floor

from PyQt6.QtWidgets import *
from PyQt6.QtGui import *
from PyQt6.QtCore import *

from tools.styles import Styles
from tools import G, S
from UI.Dialogs import TopicsDialog


class SplashScreen(QWidget):
    """
    A Splash screen widget to display loading progress.

    This splash screen is displayed at the startup of the application to show the loading progress.
    It is a frameless window containing a background image, a title with the application version,
    a custom styled progress bar, and a message label for current status.
    """
    def __init__(self, parent=None, title=''):
        """
        Initializes the splash screen.

        Sets up the UI geometry, background pixmap, and progress indicators.

        Args:
            parent (QWidget, optional): The parent widget. Defaults to None.
            title (str, optional): The title to display (e.g., app name and version). Defaults to ''.
        """
        super(SplashScreen, self).__init__(parent)
        self.setWindowFlags(Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint)
        # Create background label with image
        bg = QLabel(self)
        pix = G.pixmap("typer:splash_screen.jpg", 350)
        bg.setPixmap(pix)
        bg.setGeometry(0, 0, pix.width(), pix.height())

        # a label displaying the current version / variant of the app
        # we force parent since we set the geometry manually
        self.title = QLabel(title, parent=self)
        self.title.setGeometry(260, 30, 500, 30)
        self.title.setStyleSheet("color:#ccc;")

        # Custom styled progress bar
        self.progress_bar = QProgressBar(self)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setGeometry(0, 385, 700, 6)
        self.progress_bar.setStyleSheet("""QProgressBar:horizontal {
background: white;
}
QProgressBar::chunk:horizontal {
background: qlineargradient(x1: 0, y1: 0.5, x2: 1, y2: 0.5, stop: 0 #0054AA, stop: 1 #00B2FF);
}""")

        self.message = QLabel("Initializing...", parent=self)
        self.message.setGeometry(20, 300, 700, 30)
        self.message.setStyleSheet("color:black;")

        self.propagateFont()
        # Center the splash screen on the primary screen
        self.setGeometry(
            QApplication.primaryScreen().size().width() // 2 - pix.width() // 2,
            QApplication.primaryScreen().size().height() // 2 - pix.height() // 2,
            pix.width(),
            pix.height()
        )

    def propagateFont(self):
        """
        Updates the font settings for the splash screen labels.
        Uses the global font configuration from G.get_font().
        """
        self.title.setFont(G.get_font(2.4, italic=True))
        self.message.setFont(G.get_font(1.9))

    def progress(self, v=0, msg=""):
        """
        Updates the splash screen's progress bar and status message.

        Forces an event loop process to ensure the UI updates immediately during the blocking startup sequence.

        Args:
            v (int): The progress value (0-100).
            msg (str): An additional message to display describing the current step.
        """
        self.message.setText(msg)
        self.progress_bar.setValue(int(v))

        # force window's update
        QApplication.processEvents()

        # give us the time to see what happened
        time.sleep(0.01)


class Toolbar(QToolBar):
    """
    A base class for toolbars in the application.

    Extends QToolBar to provide simplified button insertion from QActions and
    dynamic resizing capabilities.
    """
    def __init__(self, parent=None):
        """
        Initializes the toolbar.

        Args:
            parent (QWidget, optional): The parent widget. Defaults to None.
        """
        self._win = parent
        super().__init__(parent)

        # Dictionary to store button references, keyed by action object name
        self.buttons = {}
        
        # basic ui settings
        default_size = getattr(S.GLOBAL, 'toolbar_size', 35)
        self.applySize(default_size)

    def applySize(self, size: int):
        """
        Sets the height of the toolbar and resizes all contained buttons.

        Args:
            size (int): The new height of the toolbar in pixels.
        """
        self.setFixedHeight(size)
        for button in self.buttons.values():
            button.setFixedSize(self.height() - 5, self.height() - 5)

    def insertButton(self, tool: QAction):
        """
        Creates and adds a QToolButton linked to the provided QAction.

        The button inherits the icon, tooltip, and enabled state from the action.
        Args:
            tool (QAction): The action to associate with the button.
        """

        b = QToolButton()

        # Set fixed size based on toolbar height
        b.setFixedSize(self.height() - 5, self.height() - 5)
        b.setAutoRaise(True)

        # Copy properties from the QAction
        b.setIcon(tool.icon())
        b.setToolTip(tool.text())
        b.setEnabled(tool.isEnabled())

        # Connect click signal to action trigger
        b.clicked.connect(tool.trigger)

        self.addWidget(b)
        self.buttons[tool.objectName()] = b


class MainToolbar(Toolbar):
    """
    The main toolbar of the application.

    Contains primary application actions: File operations (New, Open, Save),
    Export, Navigation, and specialized tools (Quran/Hadith search).
    """
    def __init__(self, *args):
        """
        Initializes the main toolbar and populates it with actions from G.SHORTCUT.
        """
        super().__init__(*args)

        # File operations
        self.insertButton(G.SHORTCUT['new'])
        self.insertButton(G.SHORTCUT['open'])
        self.insertButton(G.SHORTCUT['save'])
        self.insertButton(G.SHORTCUT['saveas'])
        self.addSeparator()
        self.insertButton(G.SHORTCUT['ref'])
        self.addSeparator()
        # Export operations
        self.insertButton(G.SHORTCUT['pdf'])
        self.insertButton(G.SHORTCUT['html'])
        self.addSeparator()
        # Editing tools
        self.insertButton(G.SHORTCUT['find'])
        self.insertButton(G.SHORTCUT['listen'])
        self.insertButton(G.SHORTCUT['note'])
        self.insertButton(G.SHORTCUT['tahsin'])
        self.addSeparator()
        # View toggles
        self.insertButton(G.SHORTCUT['navigator'])
        self.insertButton(G.SHORTCUT['viewer'])
        self.insertButton(G.SHORTCUT['bookmark'])
        self.insertButton(G.SHORTCUT['settings'])

        # Basmallah label in the center
        basmallah = QLabel('بسم الله الرحمان الرحيم')
        basmallah.setAlignment(Qt.AlignmentFlag.AlignCenter)
        basmallah.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        basmallah.setFont(G.get_font())

        self.addWidget(basmallah)

        # Quran and Hadith tools
        self.insertButton(G.SHORTCUT['quran_search'])
        self.insertButton(G.SHORTCUT['quran_insert'])
        self.insertButton(G.SHORTCUT['book_jumper'])
        self.insertButton(G.SHORTCUT['hadith_search'])

        self.applySize(getattr(S.GLOBAL, 'toolbar_size', 35))


class TextToolbar(Toolbar):
    """
    The toolbar for text formatting.

    Contains actions for rich text editing: Font styles, headings, alignment, indentation, and lists.
    """
    def __init__(self, *args):
        """
        Initializes the text toolbar and populates it with formatting actions.
        """
        super().__init__(*args)

        # Font styles
        self.insertButton(G.SHORTCUT['bold'])
        self.insertButton(G.SHORTCUT['italic'])
        self.insertButton(G.SHORTCUT['underline'])
        self.insertButton(G.SHORTCUT['strike'])
        self.insertButton(G.SHORTCUT['clear_format'])
        self.addSeparator()
        # Headings
        self.insertButton(G.SHORTCUT['h1'])
        self.insertButton(G.SHORTCUT['h2'])
        self.insertButton(G.SHORTCUT['h3'])
        self.insertButton(G.SHORTCUT['h4'])
        self.addSeparator()
        self.insertButton(G.SHORTCUT['aleft'])
        self.insertButton(G.SHORTCUT['acenter'])
        self.insertButton(G.SHORTCUT['aright'])
        self.insertButton(G.SHORTCUT['ajustify'])
        self.addSeparator()
        # Indentation
        self.insertButton(G.SHORTCUT['indent'])
        self.insertButton(G.SHORTCUT['outdent'])
        self.addSeparator()
        # Lists
        self.insertButton(G.SHORTCUT['list_bullet'])
        self.insertButton(G.SHORTCUT['list_number'])
        self.addSeparator()
        self.insertButton(G.SHORTCUT['zoom_in'])
        self.insertButton(G.SHORTCUT['zoom_out'])
        self.insertButton(G.SHORTCUT['zoom_reset'])

        self.applySize(getattr(S.GLOBAL, 'text_toolbar_size', 20))


class Summary(QTreeWidget):
    """
    A tree view that displays a summary of the document's structure.

    Parses the document structure (Headers, Titles, Subtitles) and displays them in a hierarchy.
    Also collects and displays "Notes" (warnings) inserted in the text.
    """
    clicked = pyqtSignal(int)

    def __init__(self, parent: QMainWindow = None):
        """
        Initializes the summary tree widget.

        Args:
            parent (QMainWindow): The parent main window.
        """
        super(Summary, self).__init__(parent)
        self.win = parent
        self.setMaximumWidth(400)
        self.setHeaderHidden(True)

        self.itemClicked.connect(self.summaryClick)

        self.summary = {}

    def findClosest(self, block: int) -> QTreeWidgetItem:
        """
        Locates the tree item corresponding to the section containing the given block number.

        Used to highlight the active section in the summary as the user navigates the text.

        Args:
            block (int): The block number in the text document.

        Returns:
            QTreeWidgetItem: The closest corresponding tree item, or None.
        """
        previous = None

        # Check if the exact block is in the summary
        if block in self.summary:
            previous = block
        else:
            # Iterate to find the closest preceding block
            for b in self.summary:
                if b > block:
                    break
                previous = b
        best_block = previous

        # If a parent block is found, check its children for a closer match
        if previous is not None:
            if len(self.summary[previous]['children']):
                for b in self.summary[previous]['children']:
                    if b > block:
                        break
                    best_block = b

            if best_block == previous:
                return self.summary[previous]['item']
            else:
                return self.summary[previous]['children'][best_block]['item']
        return None

    def updateSummaryHighLight(self):
        """
        Updates the selection in the summary tree to reflect the current cursor position.
        This provides visual feedback on "where you are" in the document structure.
        """
        if self.isHidden():
            return

        # Get current block number from editor cursor
        n = self.win.currentCursor().block().blockNumber()
        item = self.findClosest(n)

        # Select the item in the tree
        if item:
            self.clearSelection()
            self.scrollToItem(item)
            item.setSelected(True)

    def summaryClick(self, item: QTreeWidgetItem, column: int) -> None:
        """
        Handles clicks on summary items. Emits a signal to navigate to the corresponding block.

        Args:
            item (QTreeWidgetItem): The clicked item.
            column (int): The clicked column index.
        """
        self.clicked.emit(item.data(0, Qt.ItemDataRole.UserRole))

    def build(self, document: QTextDocument):
        """
        Parses the entire text document to reconstruct the summary tree.

        Iterates through blocks to find headers, titles, and subtitles based on their UserState.
        Args:
            document (QTextDocument): The document to analyze.
        """
        if self.isHidden():
            return

        # Helper to create an empty child structure
        def emptyChild(b: QTextBlock) -> dict:
            return {'text': b.text(), 'item': None, 'children': {}}

        self.clear()
        self.summary.clear()
        self.summary = {0: {'text': "", 'children': {}}}
        last_header = 0
        last_title = 0

        # First pass: Identify structural blocks (Headers, Titles, Subtitles)
        for i in range(document.blockCount()):
            block = document.findBlockByNumber(i)
            # Check for Header or Ayat styles
            if block.userState() in (Styles.Header.id, Styles.Ayat.id):
                self.summary[i] = emptyChild(block)
                last_header = i
            # Check for Title style
            elif Styles.Title.id == block.userState():
                self.summary[last_header]['children'][i] = emptyChild(block)
                last_title = i
            # Check for Subtitle style
            elif Styles.Subtitle.id == block.userState():
                try:
                    self.summary[last_header]['children'][last_title]['children'][i] = block.text()
                except KeyError:
                    # Handle case where subtitle appears without a parent title
                    self.summary[last_header]['children'][i] = emptyChild(block)

        font = G.get_font()

        def new(data: int | str, label: str = '', parent: QTreeWidgetItem = None) -> QTreeWidgetItem:
            """Helper to create a new tree item."""
            item = QTreeWidgetItem([label])
            item.setData(0, Qt.ItemDataRole.UserRole, data)
            item.setFont(0, font)
            if parent:
                parent.addChild(item)
            else:
                self.addTopLevelItem(item)
            return item

        # Build the tree hierarchy from the collected data
        for header in self.summary:
            header_item = new(header, label=self.summary[header]['text'])
            self.summary[header]['item'] = header_item

            for children in self.summary[header]['children']:
                title_item = new(children, label=self.summary[header]['children'][children]['text'], parent=header_item)
                self.summary[header]['children'][children]['item'] = title_item

                for subchildren in self.summary[header]['children'][children]['children']:
                    new(subchildren, label=self.summary[header]['children'][children]['children'][subchildren], parent=title_item)

        # Second pass: Find notes/warnings marked with specific unicode characters
        notes = {}
        font.setBold(True)
        highlight = QTextCursor(document)

        while not highlight.isNull() and not highlight.atEnd():
            # Search for the warning symbol
            highlight = document.find('\u26A0', highlight)
            if not highlight.isNull():
                nb = highlight.blockNumber()
                if nb not in notes:
                    # Find the closest structural item to attach the note to
                    notes[nb] = {'closest': self.findClosest(highlight.blockNumber()), 'items': []}
                    txt = highlight.block().text().split('\u26A0')
                    # Extract text between symbols (assuming pairs)
                    for i, p in enumerate(txt):
                        if i % 2:
                            notes[nb]['items'].append(p)

        for nb in notes:
            # Add notes as children of the closest structural item
            for child in notes[nb]['items']:
                new(notes[nb]['closest'].data(0, Qt.ItemDataRole.UserRole), label='\u26A0 - %s' % child, parent=notes[nb]['closest'])

        self.expandAll()


class StatusBar(QStatusBar):
    """
    The status bar of the application.

    Manages multiple permanent widgets to display:
    - Background task status (processing icon)
    - Page number
    - Connection status (to PDF reference)
    - Audio recording status and volume level
    - Save status (modified/saved)
    """
    class VolumeBar(QProgressBar):
        """
        A custom progress bar to display audio volume.
        """
        def __init__(self, parent: QWidget = None):
            super(StatusBar.VolumeBar, self).__init__(parent)
            p = QPalette()
            p.setColor(p.ColorRole.Highlight, QColor(0, 255, 0))
            self.setPalette(p)

    def __init__(self, parent: QWidget = None):
        """
        Initializes the status bar.

        Args:
            parent (QWidget, optional): The parent widget.
        """
        super(StatusBar, self).__init__(parent)
        self.setFixedHeight(20)
        self.setContentsMargins(10, 0, 0, 2)
        self.layout().setAlignment(Qt.AlignmentFlag.AlignTop)

        # Page number label
        self.page_label = QLabel(self)
        self.page_label.setText("")
        self.page_label.setVisible(False)

        # Connection status (PDF)
        self.connection_status_icon = QLabel(self)
        self.connection_status_icon.setPixmap(G.pixmap("icons:Link-Chain--Streamline-Core", size=12))
        self.connection_status = QLabel("Connected to...")

        # Audio recording status
        self.record_status = QLabel("Recording (00:00) ...", parent=self)

        self.record_volume = StatusBar.VolumeBar(self)
        self.record_volume.setOrientation(Qt.Orientation.Vertical)
        self.record_volume.setFixedWidth(20)
        self.record_volume.setTextVisible(False)

        # General status message label
        self.label = QLabel(self)
        self.label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.label.setText("")

        # Hide optional widgets initially
        self.connection_status_icon.hide()
        self.connection_status.hide()
        self.record_status.hide()
        self.record_volume.hide()

        # Main progress bar
        self.progress = QProgressBar(self)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setMaximumWidth(200)
        self.progress.setVisible(False)

        # Background processing indicator
        self.processing_blink_state = True
        self.timer_id = 0
        self.processing_icon = QLabel(self)
        self.processing_icon.setPixmap(G.pixmap(f"icons:Threat-Document--Streamline-Core.png", size=10))
        self.processing_icon.setToolTipDuration(1000)
        self.processing_icon.hide()
        self.processing_progress = QProgressBar(self)
        self.processing_progress.setMaximumWidth(100)
        self.processing_progress.setTextVisible(False)
        self.max_counter = 1
        self.processing_progress.setMaximum(self.max_counter)

        # Save state icons
        self.not_saved_icon = QLabel(self)
        self.not_saved_icon.setPixmap(G.pixmap("icons:Warning-Triangle--Streamline-Core.png", size=12))
        self.not_saved_icon.hide()
        self.saving_icon = QLabel(self)
        self.saving_icon.setPixmap(G.pixmap("icons:Arrow-Up-Dashed-Square--Streamline-Core.png", size=12))
        self.saving_icon.hide()
        self.saved_icon = QLabel(self)
        self.saved_icon.setPixmap(G.pixmap("icons:Check-Square--Streamline-Core.png", size=12))

        # Add widgets to status bar
        self.addPermanentWidget(self.processing_icon, 0)
        self.addPermanentWidget(self.processing_progress, 0)
        self.addPermanentWidget(self.page_label, 1)
        self.addPermanentWidget(self.connection_status_icon, 0)
        self.addPermanentWidget(self.connection_status, 0)
        self.addPermanentWidget(self.record_volume, 0)
        self.addPermanentWidget(self.record_status, 0)
        self.addPermanentWidget(self.label, 1)
        self.addPermanentWidget(self.progress, 1)
        self.addPermanentWidget(self.not_saved_icon, 0)
        self.addPermanentWidget(self.saving_icon, 0)
        self.addPermanentWidget(self.saved_icon, 0)

    def propagateFont(self):
        """
        Updates the font for the status bar, using a slightly smaller size than the global default.
        """
        self.setFont(G.get_font(0.9))

    def updateStatus(self, val: int = 0, msg: str = '') -> None:
        """
        Updates the main progress bar and status message label.
        Shows the progress bar if value > 0, hides it if 0.

        Args:
            val (int): The progress value (0-100).
            msg (str): The status message to display.
        """

        # Toggle visibility based on value
        if self.progress.isHidden() and val > 0:
            self.progress.show()
        elif self.progress.isVisible() and val == 0:
            self.progress.hide()

        self.label.setText(f'{msg}')
        self.progress.setValue(int(val))

    def updateSavedState(self, state: int):
        """
        Updates the icon indicating the file's save status.

        Args:
            state (int): 0 for 'Not Saved' (Warning), 1 for 'Saving' (Arrow), 2 for 'Saved' (Check).
        """
        save_status = [self.not_saved_icon, self.saving_icon, self.saved_icon]
        for i, status in enumerate(save_status):
            status.setVisible(state == i)

    def updateRecording(self, sec: int):
        """
        Updates the label showing the duration of the current audio recording.

        Args:
            sec (int): The elapsed recording time in seconds.
        """
        self.record_status.setText(f"Recording ({floor(sec / 60.0):02}:{sec % 60:02})...")

    def setRecordingState(self, state: bool):
        """
        Toggles the visibility of recording indicators (status text and volume bar).

        Args:
            state (bool): True to show recording widgets, False to hide.
        """
        self.record_status.setVisible(state)
        self.record_volume.setVisible(state)

    def timerEvent(self, a0: QTimerEvent) -> None:
        """
        Handles the timer event to animate the background processing icon (blinking effect).
        """
        self.processing_blink_state = not self.processing_blink_state
        self.processing_icon.setPixmap(G.pixmap(f"icons:{'Arrow-Reload-Horizontal-1--Streamline-Core' if self.processing_blink_state else 'Arrow-Reload-Horizontal-2--Streamline-Core'}.png", size=10))

    def loadingState(self, state: int):
        """
        Updates the background task indicator based on the number of active threads in the pool.

        Args:
            state (int): The number of active tasks. If > 0, shows the indicator.
        """
        if state <= 0:
            # No active tasks, hide indicator
            self.processing_icon.hide()
            self.killTimer(self.timer_id)
            self.max_counter = 1
            self.processing_progress.hide()
            return

        # Show indicator if hidden
        elif self.processing_icon.isHidden():
            self.processing_icon.show()
            self.processing_progress.show()
            self.timer_id = self.startTimer(1000)

        if state > self.max_counter:
            self.max_counter = state
            self.processing_progress.setMaximum(state)

        # Update tooltip with active job names
        joblist = "\n".join(S.POOL.jobs)
        self.processing_icon.setToolTip(f'Active threads ({S.POOL.activeThreadCount()}) :\n{joblist}')
        self.processing_progress.setValue(self.max_counter - state)

    @G.log
    def setConnection(self, file: str | bool = False):
        """
        Updates the label indicating connection to an external reference file (PDF).

        Args:
            file (str | bool): The filename of the connected reference, or False to hide.
        """
        if file:
            self.connection_status.setText(f'Connected to <i>{file}</i>')

        self.connection_status.setVisible(bool(file))
        self.connection_status_icon.setVisible(bool(file))

    @G.log
    def updatePage(self, page: int = 1):
        """
        Updates the label showing the current page number.

        Args:
            page (int): The current page number.
        """
        if not self.page_label.isVisible():
            self.page_label.setVisible(True)
        self.page_label.setText(f'Page {page}')


class BreadCrumbs(QWidget):
    """
    A breadcrumbs navigation widget.

    Displays the hierarchical location within the book structure (e.g., Kitab > Bab > Hadith).
    Allows navigation by clicking on levels.
    """
    goto = pyqtSignal(int)

    class Level(QLabel):
        """
        Represents a single level (segment) in the breadcrumbs.
        Draws a custom arrow shape and handles mouse interactions.
        """
        colors = ['267dff', '73c3ff', 'ffffff']
        hoverChanged = pyqtSignal(bool)
        clicked = pyqtSignal(QMouseEvent, int, int)

        def __init__(self, level=1, parent=None):
            self.level = level
            self.last = level == 3
            self.hover = False
            self.nextHover = False
            self.t = ''
            self.n = -1

            super().__init__('', parent)
            self.setContentsMargins(10, 3, 25, 1)
            self.setMaximumWidth(200)
            self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum)
            self.setMouseTracking(True)

        def mousePressEvent(self, e: QMouseEvent):
            """Emits clicked signal with level info on left click."""
            if e.button() == Qt.MouseButton.LeftButton:
                self.clicked.emit(e, self.level, self.n)

        def enterEvent(self, e):
            """Handles mouse enter to update hover state and trigger repaint."""
            self.hover = True
            self.hoverChanged.emit(True)
            self.repaint()

        def leaveEvent(self, e):
            """Handles mouse leave to reset hover state and trigger repaint."""
            self.hover = False
            self.hoverChanged.emit(False)
            self.repaint()

        def formatText(self, text=''):
            """Formats the label text with HTML for styling."""
            num = f'{self.n}.&#x200e; ' if self.n != -1 else ''
            return f'{num}<b><span style="color:#{self.colors[self.level - 1]}">{text}</span></b>'

        def setText(self, p_str):
            self.t = p_str
            super().setText(self.formatText(self.t))

        def setNum(self, num):
            self.n = num
            super().setText(self.formatText(self.t))

        def nextStateChanged(self, state):
            """Updates the visual state based on the hover state of the *next* level (for seamless joining)."""
            self.nextHover = state
            self.repaint()

        # Custom painting for the arrow shape
        def paintEvent(self, event):
            """Custom paint event to draw the breadcrumb arrow shape."""
            palette: QPalette = self.palette()
            default_bg = QBrush(palette.base())
            on_color = QBrush(palette.alternateBase())
            on_line = palette.alternateBase() if not self.hover else palette.highlight()
            button_color = on_color if self.hover else default_bg
            qp = QPainter(self)
            qp.setRenderHint(QPainter.RenderHint.Antialiasing)
            
            qp.setPen(Qt.PenStyle.NoPen)
            qp.setBrush(button_color)
            
            # Draw rounded start for first level, square for others
            if self.level == 1:
                qp.drawRoundedRect(QRect(0, 0, self.width() // 2 + 15, self.height()), 15, 15)
            else:
                qp.drawRect(QRect(0, 0, self.width() // 2, self.height()))

            # Draw connection to next level if not last
            if not self.last:
                qp.setBrush(default_bg if not self.nextHover else on_color)
                qp.drawRect(QRect(self.width() // 2, 0, self.width() // 2 + 5, self.height()))

            qp.setBrush(button_color)
            # Draw the arrow head
            qp.drawPolygon(QPolygon([
                QPoint(self.width() // 2, -10),
                QPoint(self.width() // 2, self.height() + 10),
                QPoint(self.width() - 20, self.height() + 10),
                QPoint(self.width(), self.height() // 2),
                QPoint(self.width() - 20, -10)
            ]), Qt.FillRule.OddEvenFill)

            # Draw the separator line
            qp.setPen(QPen(on_line, 3))
            qp.drawLines([QLine(
                    QPoint(self.width() - 20, self.height() + 10),
                    QPoint(self.width(), self.height() // 2)
                ), QLine(
                    QPoint(self.width(), self.height() // 2),
                    QPoint(self.width() - 20, -10)
                )
            ])

            super().paintEvent(event)

    def __init__(self, parent=None):
        """
        Initializes the BreadCrumbs widget with 3 levels.
        Connects signals between levels for coordinated hover effects.
        """
        super().__init__(parent)
        self.setContentsMargins(0, 5, 0, 3)
        layout = QHBoxLayout()
        self.setMouseTracking(True)

        # Create levels and connect hover signals
        self.l1 = BreadCrumbs.Level(1)
        self.l1.clicked.connect(self.crumbPressed)
        self.l2 = BreadCrumbs.Level(2)
        self.l2.clicked.connect(self.crumbPressed)
        self.l3 = BreadCrumbs.Level(3)
        self.l2.hoverChanged.connect(self.l1.nextStateChanged)
        self.l3.hoverChanged.connect(self.l2.nextStateChanged)

        self.levels = [self.l1, self.l2, self.l3]

        layout.addWidget(self.l1, stretch=0)
        layout.addWidget(self.l2, stretch=0)
        layout.addWidget(self.l3, stretch=0)
        layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        layout.setContentsMargins(10, 3, 0, 0)
        layout.setSpacing(0)

        self.setLayout(layout)

    def setLevel(self, level: int, text: str = '', num: int = -1):
        """
        Updates the content of a specific breadcrumb level.

        Args:
            level (int): The level index (1, 2, or 3).
            text (str): The text to display (e.g., Kitab name).
            num (int): The numeric identifier (e.g., Kitab ID).
        """
        self.levels[level - 1].setHidden(text == '')
        self.levels[level - 1].setText(text)
        self.levels[level - 1].setNum(num)

    def crumbPressed(self, e: QMouseEvent, level: int, num: int = -1):
        """
        Handles clicks on a breadcrumb segment.

        Opens a context menu listing siblings at that level (e.g., other Kitabs or Babs)
        to allow quick navigation.
        """
        global_pos = self.mapToGlobal(e.pos())
        menu = QMenu()

        def goto(page):
            S.LOCAL.page = page

        # Level 1: Kutub (Books)
        if level == 1:
            for kitab in S.LOCAL.BOOKMAP.kutub.values():
                action = QAction(f'{kitab.id}.\u200e{kitab.name} ({int(kitab.page)})', menu)
                if kitab.id == num:
                    action.setIcon(G.icon('Check-Square--Streamline-Core'))
                action.triggered.connect(partial(goto, int(kitab.page) + 1))
                menu.addAction(action)

        # Level 2: Abwab (Chapters)
        elif level == 2:
            kitab = S.LOCAL.BOOKMAP.getKitab(S.LOCAL.BOOKMAP.pages[S.LOCAL.page].kid)
            for bab in kitab.abwab:
                action = QAction(f'{bab.id}.\u200e{bab.name} ({int(bab.page)})', menu)
                if bab.id == num:
                    action.setIcon(G.icon('Check-Square--Streamline-Core'))
                action.triggered.connect(partial(goto, int(bab.page) + 1))
                menu.addAction(action)

        menu.exec(global_pos)

    @G.log
    def updatePage(self, page):
        """
        Refreshes the breadcrumbs to reflect the structure at the current page.
        Queries the global BookMap to find the Kitab, Bab, and Hadith for the page.

        Args:
            page (int): The current page number.
        """
        if S.LOCAL.PDF:
            p = S.LOCAL.BOOKMAP.getPage(page)
            if p is None:
                # No bookmap entry for this page; clear breadcrumbs.
                self.setLevel(1, '', -1)
                self.setLevel(2, '', -1)
                self.setLevel(3, '', -1)
                return
            try:
                # Get Kitab info
                k = S.LOCAL.BOOKMAP.getKitab(p.kid)
                kitab = k.name
            except (KeyError, AttributeError):
                kitab = ''

            try:
                b = S.LOCAL.BOOKMAP.getKitab(p.kid).getBab(p.bid)
                # Get Bab info
                bab = b.name
            except KeyError:
                bab = ''

            try:
                h = S.LOCAL.BOOKMAP.getHadithByPage(page)[0]
                # Get Hadith info
                hadith = h.content
                hadith_num = h.sub_id
                if len(hadith) > 30:
                    hadith = f'{hadith[:30]} (...)'
            except Exception:
                hadith = ''
                hadith_num = -1

            # Update levels
            self.setLevel(1, kitab, p.kid if 'p' in locals() and hasattr(p, 'kid') else -1)
            self.setLevel(2, bab, p.bid if 'p' in locals() and hasattr(p, 'bid') else -1)
            self.setLevel(3, hadith, hadith_num)


class TopicsBar(QWidget):
    """
    A bar to display and manage topics for the current page.
    Provides a summary of topics and buttons to edit them.
    """
    def __init__(self, parent=None):
        """
        Initializes the topics bar.

        Args:
            parent (QWidget, optional): The parent widget.
        """
        super(TopicsBar, self).__init__(parent)
        self.current_page = 0
        self.topic_dialog = TopicsDialog(parent, self)

        self.setContentsMargins(3, 3, 3, 3)
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum)
        self.setMaximumHeight(25)

        topic_layout = QHBoxLayout()
        self.topic_overview = QLabel("")

        # Button to open topic editor
        self.topic_edit = QPushButton("...")
        self.topic_edit.setFixedWidth(45)
        self.topic_edit.clicked.connect(self.topic_dialog.showTopics)

        # Button for topic settings (placeholder/future use)
        self.topics_settings = QPushButton(G.icon('Tag--Streamline-Core'), "")
        self.topics_settings.setFixedWidth(45)

        topic_layout.addWidget(self.topic_overview, 0)
        topic_layout.addWidget(self.topic_edit, 0)
        topic_layout.addWidget(self.topics_settings, 0)
        topic_layout.setStretch(1, 0)
        topic_layout.setContentsMargins(10, 0, 10, 0)
        topic_layout.setSpacing(0)

        self.setLayout(topic_layout)
        self.propagateFont()

    def propagateFont(self):
        """
        Updates the font for the topic display.
        """
        self.topic_overview.setFont(G.get_font())
        self.setFont(G.get_font())

    def changePage(self, page=0):
        """
        Updates the displayed topics based on the current page.
        Fetches topics from S.LOCAL.TOPICS.

        Args:
            page (int): The new page number.
        """
        try:
            self.topic_overview.setText(', '.join(map(str, sorted(S.LOCAL.TOPICS.pages[page]))))
        except KeyError as e:
            G.exception(e)
            self.topic_overview.setText('')

        self.current_page = page
