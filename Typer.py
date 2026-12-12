"""
Typer main application module.

This module defines the primary Qt application window (`TyperWIN`) and the
custom QApplication (`TApp`). It wires together the editor, PDF viewer,
toolbars, dialogs, and background workers, and it owns the project lifecycle
(open/save/export), UI state persistence, and global shortcuts.
"""
# بسم الله الرحمان الرحيم
import sys
import os
import time
import json
import string

from functools import partial
from shutil import copyfile

from PyQt6.QtWidgets import *
from PyQt6.QtGui import *
from PyQt6.QtCore import *

from UI import QuranWorker, Editor
from UI.HadithWorker import HadithSearch
from UI.Dialogs import Settings, Navigator, GlobalSearch, Exporter, Jumper, LexiconView, TahsinDialog, TahsinMemory, GeminiProgressDialog
from UI.Components import StatusBar, Summary, MainToolbar, SplashScreen, TextToolbar, TopicsBar, BreadCrumbs

from tools import G, PDF, Audio, S, T
from tools.styles import Styles
from tools.AI import GeminiGeneration, gemini_api_key

# Exception catch for Qt


def except_hook(cls, exception, traceback):
    """
    Global exception hook for Qt.

    Logs the exception through the application's logger, then delegates to the
    original Python exception hook to preserve default behavior.
    """
    G.error_exception(exception, traceback)
    sys.__excepthook__(cls, exception, traceback)


sys.excepthook = except_hook

# TODO: liens de références :
# TODO: rajouter au début https://leporteurdesavoir.fr/wp-content/uploads/frise-chronologique-vie-prophete.png
# TODO: rajouter dans l'introduction récit des prophète chaine génération des prophètes ?
# TODO: https://media.kenanaonline.com/photos/1238014/1238014670/1238014670.jpg?1301706366
# TODO: http://arab-ency.com.sy/img/res/2255/1.jpg

# TODO: reorder the RSC folder and update link everywhere : database / images / icons


class TyperWIN(QMainWindow):
    """
    The main application window for Typer.

    This class manages the main UI layout, menus, toolbars, and coordinates
    interactions between the text editor, PDF viewer, and various helper dialogs
    (Quran, Hadith, Lexicon, etc.). It handles project file operations (load, save),
    settings management, and global application state.
    """
    ai_generation_done = pyqtSignal(str)
    ai_generation_progress = pyqtSignal(int, int, str)
    _file: str
    _version = G.__ver__
    _variant = ''
    _title = f"{G.__app__} {_variant}"

    modified = set()    # a list of all the modified page

    def __init__(self):
        """
        Initializes the main window.

        Sets up the splash screen, loads resources, initializes UI components
        (Editor, Viewer, Summary, etc.), registers shortcuts, builds the menu bar,
        and loads global settings and the initial project if applicable.
        """
        super().__init__()
        _splash = SplashScreen(self, title=f'{self._variant} v{self._version}')
        _splash.show()
        _layout = QGridLayout(self)
        self.font_propagate = [_splash.propagateFont]

        self.winId()

        window_icon = QPixmap("typer:ico.png")
        self.setWindowIcon(QIcon(window_icon) if not window_icon.isNull() else G.icon('', 'new'))
        self.setAttribute(Qt.WidgetAttribute.WA_PaintOnScreen, True)
        # self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        _splash.progress(7, G.tr('typer.splash.loading_settings'))
        self._file = None
        self.page_nb = 0
        self.undo_stack = QUndoStack(self)
        self.undo_stack.setUndoLimit(1000)
        self._ai_generation_mutex = QMutex()
        self.ai_generation_done.connect(self._apply_ai_generation)
        self.ai_generation_progress.connect(self._update_ai_generation_progress)
        self._ai_progress_dialog = None
        self._ai_progress_snippets = []
        self._ai_generation_jobs = []
        self._ai_generation_cancelled = False

        _splash.progress(10, G.tr('typer.splash.loading_hadith_db'))
        self.container = QWidget(self)
        self.summary_view = Summary(self)
        G.SHORTCUT['bookmark'].register(self, partial(self.toggleWidgetDisplay, self.summary_view))
        self.typer = Editor.Typer(self)
        self.font_propagate.append(self.typer.initFormatting)

        G.SHORTCUT['bold'].register(self, self.formatBold)
        G.SHORTCUT['italic'].register(self, self.formatItalic)
        G.SHORTCUT['underline'].register(self, self.formatUnderline)
        G.SHORTCUT['strike'].register(self, self.formatStrike)
        G.SHORTCUT['clear_format'].register(self, self.formatClear)
        G.SHORTCUT['h1'].register(self, partial(self.formatHeading, Styles.Header))
        G.SHORTCUT['h2'].register(self, partial(self.formatHeading, Styles.Title))
        G.SHORTCUT['h3'].register(self, partial(self.formatHeading, Styles.Subtitle))
        G.SHORTCUT['h4'].register(self, partial(self.formatHeading, Styles.Heading4))
        G.SHORTCUT['aleft'].register(self, partial(self.formatAlign, Qt.AlignmentFlag.AlignLeft))
        G.SHORTCUT['acenter'].register(self, partial(self.formatAlign, Qt.AlignmentFlag.AlignCenter))
        G.SHORTCUT['aright'].register(self, partial(self.formatAlign, Qt.AlignmentFlag.AlignRight))
        G.SHORTCUT['ajustify'].register(self, partial(self.formatAlign, Qt.AlignmentFlag.AlignJustify))
        G.SHORTCUT['indent'].register(self, partial(self.formatIndent, 1))
        G.SHORTCUT['outdent'].register(self, partial(self.formatIndent, -1))
        G.SHORTCUT['list_bullet'].register(self, partial(self.formatList, QTextListFormat.Style.ListDisc))
        G.SHORTCUT['list_number'].register(self, partial(self.formatList, QTextListFormat.Style.ListDecimal))
        G.SHORTCUT['zoom_in'].register(self, partial(self.formatZoom, 1))
        G.SHORTCUT['zoom_out'].register(self, partial(self.formatZoom, -1))
        G.SHORTCUT['zoom_reset'].register(self, self.formatZoomReset)
        G.SHORTCUT['undo'].register(self, self.typer.undo)
        G.SHORTCUT['redo'].register(self, self.typer.redo)
        G.SHORTCUT['cut'].register(self, self.typer.cut)
        G.SHORTCUT['copy'].register(self, self.typer.copy)
        G.SHORTCUT['paste'].register(self, self.typer.paste)
        G.SHORTCUT['select_all'].register(self, self.typer.selectAll)

        self.viewer = PDF.Viewer(self)
        self.topic_display = TopicsBar(self)
        self.font_propagate.extend([
            self.topic_display.propagateFont,
            self.topic_display.topic_dialog.propagateFont
        ])

        self.viewer_frame = PDF.ViewerFrame(self.viewer, self.topic_display)
        G.SHORTCUT['viewer'].register(self, partial(self.toggleWidgetDisplay, self.viewer_frame))

        _splash.progress(15, G.tr('typer.splash.loading_hadith_db'))
        self.hadith_dialog = HadithSearch()
        G.SHORTCUT['hadith_search'].register(self, self.hadithDialog)

        _splash.progress(45, G.tr('typer.splash.loading_quran_quote'))
        self.quran_quote = QuranWorker.QuranQuote(self)

        _splash.progress(50, G.tr('typer.splash.loading_quran_search'))
        self.quran_search = QuranWorker.QuranSearch(self)
        G.SHORTCUT['quran_search'].register(self, self.quranSearchDialog)

        self.font_propagate.extend([
            self.hadith_dialog.propagateFont,
            self.quran_quote.propagateFont,
            self.quran_search.propagateFont
        ])

        self.find_dialog = GlobalSearch(self)
        self.find_dialog.bookUpdated.connect(self.applyBookUpdate)
        G.SHORTCUT['find'].register(self, self.find_dialog.show)
        G.SHORTCUT['book_search'].register(self, self.find_dialog.show)
        self.font_propagate.append(self.find_dialog.propagateFont)

        self.settings_dialog = Settings(self, self.typer)
        G.SHORTCUT['settings'].register(self, self.settings_dialog.show)

        _splash.progress(53, G.tr('typer.splash.loading_additional_dialogs'))
        self.navigator = Navigator(self)
        G.SHORTCUT['navigator'].register(self, self.navigatorDialog)
        self.lexicon = LexiconView(self)
        G.SHORTCUT['lexicon'].register(self, self.lexiconDialog)
        self.exporter = Exporter(self)
        self.jumper = Jumper(self)
        G.SHORTCUT['book_jumper'].register(self, self.jumper.show)

        self.tahsin = TahsinDialog(self)
        G.SHORTCUT['tahsin'].register(self, self.openTahsin)
        G.SHORTCUT['refresh_tahsin'].register(self, self.refreshTahsin)

        self.font_propagate.extend([
            self.navigator.propagateFont,
            self.lexicon.propagateFont,
            self.exporter.propagateFont,
            self.jumper.propagateFont,
            self.tahsin.propagateFont
        ])

        self.viewer_frame.hide()
        self.summary_view.hide()

        # connecting the shortcuts
        G.SHORTCUT['new'].register(self, self.newProjectDialog)
        G.SHORTCUT['open'].register(self, self.openProjectDialog)
        G.SHORTCUT['save'].register(self, self.saveProject)
        G.SHORTCUT['saveas'].register(self, self.saveAsProject)
        G.SHORTCUT['ref'].register(self, self.loadReferenceDialog)
        G.SHORTCUT['listen'].register(self, self.recordAudio)
        G.SHORTCUT['listen'].setEnabled(bool(G.audio_input_devices_names))
        G.SHORTCUT['note'].register(self, self.typer.insertNote)
        G.SHORTCUT['pdf'].register(self, self.exportPDFDialog)
        G.SHORTCUT['html'].register(self, self.exportHTMLDialog)
        G.SHORTCUT['quran_insert'].register(self, self.QuranDialog)


        self.toolbar = MainToolbar(self)
        self.text_toolbar = TextToolbar(self)
        self.breadcrumbs = BreadCrumbs(self)
        self.breadcrumbs.setHidden(True)

        self.buildMenuBar()
        _splash.progress(55, G.tr('typer.splash.loading_window_title'))
        # self.window_title = TitleBar(self)
        # self.font_propagate.append(self.window_title.propagateFont)

        _splash.progress(60, G.tr('typer.splash.loading_main_layout'))
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.insertWidget(0, self.viewer_frame)
        self.splitter.addWidget(self.typer)
        self.splitter.addWidget(self.summary_view)
        self.splitter.setStretchFactor(0, 33)
        self.splitter.setStretchFactor(1, 2)
        self.splitter.setStretchFactor(2, 20)

        _splash.progress(65, G.tr('typer.splash.loading_status_bar'))
        self.statusbar = StatusBar()

        self.font_propagate.append(self.statusbar.propagateFont)

        _splash.progress(70, G.tr('typer.splash.loading_audio_recorder'))
        self.audio_recorder = Audio.AudioWorker()
        self.recording = False

        # Main layout operations
        _layout.addWidget(self.toolbar)
        _layout.addWidget(self.text_toolbar)
        _layout.addWidget(self.breadcrumbs)
        _layout.addWidget(self.splitter)
        _layout.setRowStretch(0, 0)
        _layout.setRowStretch(1, 0)
        _layout.setRowStretch(2, 0)
        _layout.setRowStretch(3, 1)
        _layout.setColumnStretch(0, 1)
        _layout.setSpacing(0)
        _layout.setContentsMargins(0, 0, 0, 0)

        self.container.setLayout(_layout)
        self.setStatusBar(self.statusbar)
        self.setCentralWidget(self.container)
        self.setBaseSize(600, 800)

        _splash.progress(75, G.tr('typer.splash.loading_global_settings'))
        S.GLOBAL.loaded.connect(self.refreshUI)
        S.GLOBAL.loadSettings()
        self.typer.grammar_manager.apply_settings()
        S.GLOBAL.step.connect(self.statusbar.updateStatus)
        S.LOCAL.step.connect(self.statusbar.updateStatus)
        S.POOL.state.connect(self.statusbar.loadingState)
        S.LOCAL.pageChanged.connect(self.changePage)
        S.LOCAL.pageChanged.connect(self.viewer.load_page)
        # S.LOCAL.pageChanged.connect(self.refreshTahsin)
        S.LOCAL.pageChanged.connect(lambda x: self.viewer_frame.setWindowTitle(G.tr('typer.window.page_title', page=x)))

        self.modified.clear()

        # DATABASES
        if not S.LOCAL.BOOKMAP.active:
            self.toolbar.buttons['book_jumper'].setEnabled(False)

        # additional books data (for other variants)
        _splash.progress(85, G.tr('typer.splash.loading_quran_db'))

        if S.GLOBAL.QURAN.available:
            with G.SQLConnection(G.rsc_path('quran.db')) as db:
                self.quran_quote.init_db(db)
                _splash.progress(95, G.tr('typer.splash.init_quran_widget'))

        _splash.progress(95, G.tr('typer.splash.quran_loaded'))
        if G.audio_input_devices_names and S.GLOBAL.audio_input_device not in G.audio_input_devices_names:
            QMessageBox.critical(
                None,
                G.tr('typer.error.device_not_found_title'),
                G.tr(
                    'typer.error.device_not_found_body',
                    device=S.GLOBAL.audio_input_device,
                    fallback=G.audio_input_devices_names[0]
                ),
                defaultButton=QMessageBox.StandardButton.Ok
            )

            S.GLOBAL.audio_input_device = G.audio_input_devices_names[0]
            S.GLOBAL.saveSetting('audio_input_device')
        self.toolbar.setVisible(S.GLOBAL.toolbar)
        self.text_toolbar.setVisible(S.GLOBAL.text_toolbar)

        _splash.progress(100, G.tr('typer.splash.opening'))

        _splash.deleteLater()

        # SIGNALS
        T.SPELL.finished.connect(self.typer.W_syntaxHighlighter.rehighlight)
        T.SPELL.build()

        self.typer.contentEdited.connect(self.setModified)
        self.typer.document().blockCountChanged.connect(self.refreshTahsin)
        self.summary_view.clicked.connect(self.updateTextCursor)

        self.audio_recorder.audio_pike.connect(self.statusbar.record_volume.setValue)
        self.audio_recorder.progress.connect(lambda x: self.statusbar.updateRecording(x))
        self.audio_recorder.finished.connect(lambda: S.POOL.start(Audio.AudioConverter(self.audio_recorder.filename)))

        self.viewer.documentLoaded.connect(partial(self.statusbar.updateStatus, 100, G.tr('typer.status.reference_loaded')))
        self.exporter.PDF_exporter.progress.connect(self.statusbar.updateStatus)

        def insertReference(s, v):
            self.typer.insertPlainText(f"(#_REF_{s}_{v}_#)")

        self.quran_quote.result_insert.connect(self.typer.insertAyat)
        self.quran_quote.result_reference.connect(insertReference)
        self.quran_quote.result_goto.connect(self.goToReference)
        self.quran_search.result_insert.connect(lambda s, v: self.typer.insertAyat(*self.quran_quote.query(f'{s}:{v}')))
        self.quran_search.result_reference.connect(insertReference)
        self.quran_search.result_goto.connect(self.goToReference)

        self.jumper.result_insert.connect(self.typer.insertBookSource)
        self.jumper.result_ref.connect(self.typer.insertBookReference)
        self.hadith_dialog.goto.connect(self.goTo)
        self.hadith_dialog.result_click.connect(self.typer.insertHtml)

        self.tahsin.blockUpdated.connect(self.typer.alter)
        self.typer.contentChanged.connect(partial(self.summary_view.build, self.typer.document()))
        self.typer.contentChanged.connect(self.summary_view.updateSummaryHighLight)
        self.typer.cursorPositionChanged.connect(self.summary_view.updateSummaryHighLight)
        self.typer.blockSelectionChanged.connect(self.tahsin.cursorChanged)
        self.setWindowTitle(G.tr('typer.window.title', title=self._title, ver=G.__ver__))

        self.show()
        self.typer.setFocus()

        if S.GLOBAL.AUDIOMAP is not None:
            S.POOL.start(S.GLOBAL.AUDIOMAP)

        if S.GLOBAL.auto_load and len(S.GLOBAL.last_file):
            self.openProject(S.GLOBAL.last_file)

        elif len(sys.argv) == 2:
            # if app ran from a file opening, loads it
            self.openProject(sys.argv[1])

    # FILE OPERATION

    def newProjectDialog(self):
        """
        Opens a file dialog to create a new project file (.786).

        If a file is selected, it initializes a new database structure for the project
        and resets the UI state.
        """

        # markin file as saving
        self.statusbar.updateSavedState(1)

        # open new file dialog
        dialog = self.defaultDialogContext(G.tr('typer.dialog.new_project_title'), path=S.GLOBAL.default_path)

        if dialog.exec():
            filename = dialog.selectedFiles()
            filename = filename[0]

            # init a new database for the file
            self.createNewFile(filename)
            self._file = filename

            # reset some ui's settings
            self.viewer_frame.hide()
            self.toolbar.buttons['viewer'].setDisabled(True)

            # marks file as saved
            self.statusbar.updateSavedState(2)

    def openProjectDialog(self):
        """
        Opens a file dialog to select and open an existing project file.

        Checks for unsaved changes before proceeding. If a file is selected,
        it triggers the project loading process.
        """
        # we first make sure that changes has been saved
        if self.checkChanges():

            # creating the dialog
            dialog = self.defaultDialogContext(G.tr('typer.dialog.open_project_title'),
                                               path=S.GLOBAL.default_path,
                                               filemode=QFileDialog.FileMode.ExistingFile,
                                               acceptmode=QFileDialog.AcceptMode.AcceptOpen)

            if dialog.exec():
                filename = dialog.selectedFiles()
                filename = filename[0]

                self.openProject(filename)

                # Some UI settings
                self.toolbar.buttons['viewer'].setDisabled(False)
                self.toolbar.buttons['save'].setDisabled(True)

    def openProject(self, filename):
        """
        Loads a project from the specified filename.

        Updates the status bar, loads local settings from the file, and populates
        the editor with the project content.

        Args:
            filename (str): The absolute path to the project file.
        """

        # marking file as saving
        self.statusbar.updateSavedState(1)

        self._file = filename

        self.updateStatus(30, G.tr('typer.status.loading_project'))
        S.LOCAL.loadSettings(self._file)
        self.updateStatus(50, G.tr('typer.status.loading_settings'))
        self.loadSettings()
        self.updateStatus(85, G.tr('typer.status.loading_book'))

        self.loadProject()
        self.updateTitle()

        # we mark the file as saved since it's freshly loaded
        self.statusbar.updateSavedState(2)

    def loadProject(self):
        """
        Populates the editor with content from the loaded project.

        Loads the current page into the editor and updates the status bar.
        Clears the modification flag.
        """
        # check if the current page exists in the book
        if self.page_nb in S.LOCAL.BOOK:
            self.typer.clear()
            self.typer.loadPage(self.page_nb)

            # rebuild the summary (F2)
            # self.summary_view.build(self.typer.document())

        # flagging as not modified
        self.modified.clear()
        self.statusbar.updateStatus(100, G.tr('typer.status.book_loaded', file=self.getFilesName()))

    def saveAsProject(self):
        """
        Saves the current project to a new file.

        Opens a save dialog to choose the new location, copies the current database
        file to the new location, and then performs a save operation on the new file.
        """

        # querying new file's name
        dialog = self.defaultDialogContext(G.tr('typer.dialog.save_project_as_title'), path=os.path.dirname(self._file))

        if dialog.exec():
            new_file_path = dialog.selectedFiles()[0]

            # we'll simply clone the old file, and save everything to the new
            copyfile(self._file, new_file_path)

            # updating the protected _file attr
            self._file = new_file_path

            self.updateTitle()

            # and finally save to the new file
            self.saveProject()

    @G.log
    def saveProject(self):
        """
        Saves the current state of the project to the active database file.

        If no file is currently open, it prompts to create a new one.
        Backs up the database, saves the current page content, saves all modified pages,
        and persists UI settings.
        """
        
        # if file hasn't been saved yet : ask for file
        if not S.LOCAL.db:
            self.newProjectDialog()
            return

        # marking file as saving
        self.statusbar.updateSavedState(1)

        # make sure the file's db is connected
        S.LOCAL.backup()

        # save current page
        self.saveCurrentPage()

        S.LOCAL.BOOK.saveAllPage()

        # update widgets
        self.statusbar.updateSavedState(2)
        self.toolbar.buttons['save'].setDisabled(True)

        # final save process
        self.saveSettings()
        self.statusbar.updateStatus(100, G.tr('typer.status.book_saved', file=self.getFilesName()))

    # REFERENCE

    @G.log
    def goTo(self, page: int = None):
        """
        Navigates to a specific page in the document/PDF.

        If `page` is not provided, opens an input dialog to ask the user for the page number.
        Updates the local page state and the PDF viewer.

        Args:
            page (int, optional): The target page number (0-indexed). Defaults to None.
        """

        # If no page is specified then ask where we want to go
        if page is None:
            page, ok = QInputDialog.getInt(
                self,
                G.tr('typer.dialog.go_to_page_title'),
                G.tr('typer.dialog.go_to_page_label'),
                value=self.page_nb,
                min=0,
                max=self.viewer.doc.page_count - 1
            )
        else:
            # making same state as if QInputDialog was filled
            ok = True

            # closing the navigator before updating
            if self.navigator.isVisible():
                self.navigator.close()

        # updating the PDF view
        if ok:
            S.LOCAL.page = page

    @G.log
    def goToReference(self, s, v, cmd=''):
        """
        Navigates to a specific Quranic reference in the PDF.

        Uses the Quran database to find the page number corresponding to the
        surat and verse, then loads that page in the viewer.

        Args:
            s (int|str): Surat number (unused directly if cmd is provided).
            v (int|str): Verse number (unused directly if cmd is provided).
            cmd (str, optional): A string in "surat:verse" format. Defaults to ''.
        """
        if not S.GLOBAL.QURAN.available:
            self.showMissingDataset('quran.db')
            return

        try:
            if cmd:
                s, v = cmd.split(':')
            surat, verse = int(s), int(v)
        except (TypeError, ValueError):
            return

        entry = S.GLOBAL.QURAN.db.execute(
            'SELECT page FROM pages WHERE surat=? AND verse>=? ORDER BY verse LIMIT 1',
            (surat, verse),
        ).fetchone()
        if entry is None:
            return
        page = entry[0] + 1
        self.viewer.load_page(page)
        if S.LOCAL.connected:
            S.LOCAL.page = page

    def loadReferenceDialog(self):
        """
        Opens a file dialog to associate a PDF reference file with the current project.

        If the project is not saved, prompts to save/create it first.
        Upon selection, digests the PDF and reloads the reference view.
        """
        # if file hasn't been saved yet : ask for file
        if not S.LOCAL.db:
            res = QMessageBox.critical(
                None,
                G.tr('typer.dialog.file_not_saved_title'),
                G.tr('typer.dialog.file_not_saved_body'),
                buttons=QMessageBox.StandardButton.Cancel,
                defaultButton=QMessageBox.StandardButton.Ok
            )

            if res == QMessageBox.StandardButton.Cancel:
                return

            self.newProjectDialog()

        dialog = QFileDialog(None, G.tr('typer.dialog.open_reference_title'), S.GLOBAL.default_path)
        dialog.setFileMode(dialog.FileMode.ExistingFile)
        dialog.setDefaultSuffix("pdf")
        dialog.setNameFilter(G.tr('typer.dialog.pdf_name_filter'))
        dialog.setAcceptMode(dialog.AcceptMode.AcceptOpen)

        if dialog.exec():
            filename = dialog.selectedFiles()[0]

            S.LOCAL.digestPDF(filename)

            self.saveProject()
            self.loadReference()

            self.updateStatus(90, G.tr('typer.status.pdf_connected_loaded'))
            self.viewer_frame.show()
            self.saveSettings()

    @G.log
    def loadReference(self):
        """
        Loads the associated PDF reference into the viewer.

        If a PDF is linked in the local settings, attempts to open it.
        Handles errors if the file cannot be opened.
        """

        if S.LOCAL.PDF:
            try:
                # trying to open the PDF and load in the viewer
                self.viewer.load_doc()
                self.viewer.load_page()

                self.toolbar.buttons['viewer'].setDisabled(False)
                self.statusbar.setConnection(S.LOCAL.pdf_name)

            except RuntimeError as e:
                G.exception(e)
                # if any error occurs
                QMessageBox.critical(
                    None,
                    G.tr('typer.error.cant_open_reference_title'),
                    G.tr('typer.error.cant_open_reference_body', error=repr(e)),
                )
                self.viewer_frame.hide()
                return

        else:
            # if ever path isn't valid we hide the PDF viewer
            self.viewer_frame.hide()
            self.toolbar.buttons['viewer'].setDisabled(True)

    @G.log
    def changePage(self, page: int):
        """
        Switches the active page in the editor.

        Saves the current page content before switching.
        Loads the content for the new page from the database.
        Updates the status bar, breadcrumbs, and audio map.

        Args:
            page (int): The new page number to load.

        Returns:
            bool: True if the page change was successful (or if it proceeded).
        """
        # we first save the current page to book
        self.typer.disableAudioMap()

        if len(self.typer.toPlainText()):
            self.saveCurrentPage()

        elif self.page_nb != 0 and self.page_nb in S.LOCAL.BOOK:
            res = QMessageBox.warning(
                None,
                G.tr('typer.dialog.remove_page_title'),
                G.tr('typer.dialog.remove_page_body'),
                buttons=QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Yes,
                defaultButton=QMessageBox.StandardButton.Yes
            )

            if res == QMessageBox.StandardButton.Yes:
                S.LOCAL.BOOK.removePage(self.page_nb)

            elif res == QMessageBox.StandardButton.Cancel:
                self.typer.enableAudioMap()
                return

        self.page_nb = page

        if not S.LOCAL.connected:
            page = 0

        else:
            self.topic_display.changePage(page)

        self.typer.clear()
        # load the current page if exists
        self.typer.loadPage(page)

        self.statusbar.updatePage(self.page_nb)
        self.breadcrumbs.updatePage(self.page_nb)

        self.typer.enableAudioMap()

        TahsinMemory.clear()

        return True

    # SETTINGS

    @G.log
    def loadSettings(self):
        """
        Applies local settings (per-project) to the UI.

        Restores window geometry, widget visibility (summary, viewer),
        and reloads the reference PDF if connected.
        """

        # we update the visual settings
        self.summary_view.setVisible(S.LOCAL.isSummaryVisible())
        self.dockViewer(not S.LOCAL.viewer_external)
        self.viewer_frame.setVisible(S.LOCAL.isViewerVisible())

        self.setGeometry(*S.LOCAL.geometry)
        # self.window_title.setMaximized(S.LOCAL.maximized)

        self.breadcrumbs.setVisible(S.LOCAL.BOOKMAP.active)

        # if it's not connected to a PDF reference, we update the viewer and current page
        if not S.LOCAL.connected:
            if len(S.LOCAL.BOOK) > 1:
                QMessageBox.warning(
                    None,
                    G.tr('typer.dialog.bad_data_title'),
                    G.tr('typer.dialog.bad_data_body'),
                    defaultButton=QMessageBox.StandardButton.Ok
                )

        self.changePage(S.LOCAL.page)
        self.loadReference()

        self.toolbar.buttons['book_jumper'].setEnabled(S.LOCAL.BOOKMAP.active)

        if S.LOCAL.audio_map:
            self.typer.enableAudioMap()
        else:
            self.typer.disableAudioMap()

    @G.log
    def saveSettings(self):
        """
        Persists all project settings to the database.

        Saves core settings, visual settings, and creates a backup of the database.
        """
        S.LOCAL.saveAllSettings()

        self.saveVisibilitySettings()

        # making a backup of the current file
        S.LOCAL.backup()

    @G.log
    def saveVisibilitySettings(self):
        """
        Saves only the UI visibility and geometry settings.

        This is a lighter save operation intended for UI state changes (e.g., toggling panels)
        to ensure a seamless user experience.
        """
        S.LOCAL.position = self.typer.textCursor().position()
        S.LOCAL.summary = self.summary_view.isVisible()
        S.LOCAL.viewer = self.viewer_frame.isVisible()

        S.LOCAL.saveVisualSettings()

    def propagateFont(self):
        """
        Updates the application font across all UI components.

        Calls `propagateFont` on child widgets that support it to ensure consistency
        when the global font setting changes.
        """
        self.setFont(G.get_font())
        for fn in self.font_propagate:
            try:
                fn()
            except RuntimeError:
                pass

    def refreshUI(self):
        """
        Refreshes the entire UI to reflect changes in global settings.

        Updates fonts, stylesheets, toolbar sizes, and menu texts.
        """
        T.Regex.update()
        self.typer.document().setDefaultStyleSheet(T.QOperator.ApplyDefault.DocumentStyleSheet())
        self.propagateFont()
        self.toolbar.applySize(getattr(S.GLOBAL, 'toolbar_size', self.toolbar.height()))
        self.text_toolbar.applySize(getattr(S.GLOBAL, 'text_toolbar_size', self.text_toolbar.height()))
        self.buildMenuBar()
        self.update()

    # OTHER
    def applyBookUpdate(self, book: dict, current_page: int):
        """
        Apply bulk updates to the book and refresh the editor if needed.
        """
        if current_page in book:
            self.typer.setHtml(book[current_page])

        S.LOCAL.BOOK.update(book)

    def saveCurrentPage(self, page: int = -1):
        """
        Saves the content of the editor to the local book object in memory.

        Args:
            page (int, optional): The page number to save. Defaults to the current page (-1).
        """
        if page < 0:
            page = self.page_nb if S.LOCAL.connected else 0

        try:
            S.LOCAL.BOOK[page].content = self.typer.toHtml()
            S.LOCAL.BOOK[page].cursor = self.typer.textCursor().position()

        except KeyError:
            S.LOCAL.BOOK[page] = S.LOCAL.BOOK.Page(
                self.typer.toHtml(),
                self.typer.textCursor().position()
            )

    def setModified(self):
        """
        Marks the current project as modified.

        Compares the editor content with the stored content to determine modification status.
        Updates the save button state and status bar indicator.
        """

        try:
            assert S.LOCAL.BOOK[S.LOCAL.page].content != self.typer.toHtml()

        except KeyError:
            S.LOCAL.setModifiedFlag()

        except AssertionError:
            S.LOCAL.unsetModifiedFlag()

        else:
            S.LOCAL.setModifiedFlag()

        finally:
            state = S.LOCAL.isModified()
            # displaying the bullet to indicates file's state
            self.statusbar.updateSavedState(0 if state else 2)

            # save button now enabled
            self.toolbar.buttons['save'].setDisabled(not state)
            self.toolbar.buttons['saveas'].setDisabled(not state)

    @G.log
    def createNewFile(self, filename):
        """
        Initializes a new SQLite database for a project.

        Creates the necessary tables (book, dict, topics) and inserts the initial page.

        Args:
            filename (str): The path to the new database file.
        """

        # if we reached this point, means that user confirmed overwrite of file
        if os.path.isfile(filename):
            try:
                os.remove(filename)

            except PermissionError as e:
                G.exception(e)

                QMessageBox.critical(
                    None,
                    G.tr('typer.error.cant_override_title'),
                    G.tr('typer.error.cant_override_body', error=e.strerror),
                )

                return

        S.LOCAL.createSettings(filename)

        # adding the current page to the db
        S.LOCAL.BOOK[0].content = self.typer.toHtml()
        S.LOCAL.BOOK[0].cursor = self.typer.textCursor().position()
        
        S.LOCAL.BOOK.setModified(0)
        S.LOCAL.BOOK.savePage(0)

    @G.debug
    def checkChanges(self):
        """
        Checks for unsaved changes and prompts the user to save if necessary.

        Returns:
            bool: True if it's safe to proceed (changes saved or discarded), False if canceled.
        """
        # check the modified list
        if S.LOCAL.isModified():
            dialog = QMessageBox.critical(
                None,
                G.tr('typer.dialog.changes_not_saved_title'),
                G.tr('typer.dialog.changes_not_saved_body'),
                buttons=QMessageBox.StandardButton.Save | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel
            )

            # now we can ask for save
            if dialog in (QMessageBox.StandardButton.Save, QMessageBox.StandardButton.No):
                if dialog == QMessageBox.StandardButton.Save:
                    self.saveProject()

                return True

        else:
            return True

    def recordAudio(self):
        """
        Toggles audio recording.

        Starts or stops the audio recorder. When starting, inserts an audio marker
        into the text editor.
        """

        if not self.recording and S.GLOBAL.audio_input_device not in G.audio_input_devices:
            return

        # if the current file is saved and
        if not self.recording:
            if len(S.LOCAL.filename):
                filename = os.path.splitext(os.path.basename(S.LOCAL.filename))[0]
            else:
                filename = G.tr('typer.file.untitled_lower')
            self.updateStatus(0, G.tr('typer.status.start_recording'))

            # we define the audio file's name
            epoch_time = str(time.time()).replace('.', '_')
            epoch_data = f'<img src="audio_record_{epoch_time}" width="0" height="{int(self.typer.fontMetrics().height())}" />'
            # we extract the current file name
            self.audio_recorder.filename = str(epoch_time)

            # starting audio record
            self.audio_recorder.start()

            # and insert the marker in document
            # TODO: nice marker as icon and store data hidden (Paragraph User data ?)
            self.typer.insertPlainText(' ')
            self.typer.insertHtml(f'\u266A{epoch_data}')
            self.typer.insertPlainText(' ')

        # otherwise if it's already in record mode, we stop
        elif self.recording:
            self.updateStatus(0, G.tr('typer.status.record_stopped'))
            self.audio_recorder.stop()

        # else (means we aren't recording AND file is'nt saved
        else:
            return

        self.recording = not self.recording
        self.statusbar.setRecordingState(self.recording)

    def getFilesName(self):
        """
        Returns the display name of the current file.

        Returns:
            str: The filename without extension, or "Untitled".
        """
        if self._file:
            # getting the name of the file without ext
            return os.path.splitext(os.path.split(self._file)[1])[0]

        else:
            return G.tr('typer.file.untitled')

    def openTahsin(self):
        """
        Opens the Tahsin (AI correction/improvement) dialog.

        Saves the current page before opening.
        """
        self.saveCurrentPage()

        self.tahsin.show()
        self.refreshTahsin()

    def refreshTahsin(self):
        """
        Refreshes the content in the Tahsin dialog if it is visible.
        """
        if self.tahsin.isVisible() and not self.tahsin.refreshing:
            self.tahsin.refreshing = True
            self.tahsin.doc = self.typer.document()
            self.tahsin.refresh()
            self.tahsin.refreshing = False

    # UI

    def exportPDFDialog(self):
        """
        Opens the PDF export dialog.

        Passes necessary references (typer, viewer) to the exporter.
        """

        # We forward all wanted settings to the TyperExport module
        self.exporter.settings.update({
            'typer': self.typer,
            'viewer': self.viewer
        })

        # then display export's dialog
        self.exporter.show()

    def exportHTMLDialog(self):
        """
        Exports the entire book to a single HTML file.

        Opens a file dialog to choose the destination, then iterates through all pages
        and appends their content to the file.
        """
        import re
        dialog = QFileDialog(None, G.tr('typer.dialog.export_html_title'), S.GLOBAL.default_path)

        # we define some defaults settings used by all our file dialogs
        dialog.setFileMode(QFileDialog.FileMode.AnyFile)
        dialog.setDefaultSuffix('html')
        dialog.setNameFilter(G.tr('typer.dialog.html_name_filter'))
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)

        if dialog.exec():
            filename = dialog.selectedFiles()
            filename = filename[0]
            tc = self.typer.textCursor()
            bf = tc.blockFormat()
            bf.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tc.setBlockFormat(bf)
            s = 100 / len(S.LOCAL.BOOK)
            p = 0

            with open(filename, 'a', encoding='utf-8') as f:
                for page in S.LOCAL.BOOK:
                    self.updateStatus(int(p), G.tr('typer.status.page_exported', page=page))
                    content = S.LOCAL.BOOK[page].body
                    content = re.sub('<img.*?>', '', content)
                    content = content.replace('text-indent:10px;', '')
                    content = re.sub(r'-qt-block-indent:(?P<val>\d+);', r'text-indent: \g<val>0px;', content)
                    f.write(f'{content}\n')
                    p += s

    def navigatorDialog(self):
        """
        Opens the Navigator dialog to browse the document structure.
        """
        self.navigator = Navigator(self)
        self.navigator.buildMap()
        self.navigator.show()

    def lexiconDialog(self):
        """
        Opens the Lexicon dialog.

        If text is selected in the editor, it automatically searches for it in the lexicon.
        """
        if not S.GLOBAL.LEXICON.available:
            self.showMissingDataset('lexicon.db')
            return
        sel = self.typer.textCursor().selectedText()
        if len(sel):
            self.lexicon.search(T.Arabic.clean(sel))

        self.lexicon.show()

    def hadithDialog(self):
        """
        Opens the Hadith search dialog.

        If text is selected, it pre-fills the search field.
        """
        if not self.hadith_dialog.available:
            self.showMissingDataset('hadith.db')
            return
        sel = self.typer.textCursor().selectedText()
        if len(sel):
            self.hadith_dialog.search_field.setText(T.Arabic.clean(sel))
            self.hadith_dialog.searchResults()

        self.hadith_dialog.show()

    def QuranDialog(self):
        """
        Opens the Quran quote/insert dialog.
        """

        if not S.GLOBAL.QURAN.available:
            self.showMissingDataset('quran.db')
            return
        self.quran_quote.show()

    def quranSearchDialog(self):
        if not S.GLOBAL.QURAN.available:
            self.showMissingDataset('quran.db')
            return
        self.quran_search.show()

    def showMissingDataset(self, name: str):
        self.statusBar().showMessage(G.tr('typer.error.dataset_unavailable', name=name), 10000)

    def toggleWidgetDisplay(self, widget: QWidget):
        """
        Toggles the visibility of a specific widget (e.g., Viewer, Summary).

        Args:
            widget (QWidget): The widget to toggle.
        """
        if widget == self.viewer_frame and S.LOCAL.PDF or widget != self.viewer_frame:
            # toggle visibility
            widget.setVisible(not widget.isVisible())

            # just update few settings to keep seamless
            self.saveVisibilitySettings()

    def currentCursor(self) -> QTextCursor:
        """
        Returns the current text cursor from the editor.

        Returns:
            QTextCursor: The active cursor.
        """
        return self.typer.textCursor()

    def updateTextCursor(self, line: int):
        """
        Moves the editor cursor to a specific line number.

        Args:
            line (int): The target line number.
        """
        tc = QTextCursor(self.typer.document().findBlockByLineNumber(line))
        tc.movePosition(tc.MoveOperation.EndOfBlock)

        # update textCursor
        self.typer.setTextCursor(tc)

    @G.debug
    def updateStatus(self, val=0, msg=''):
        """
        Updates the status bar with progress and a message.

        Args:
            val (int, optional): Progress value (0-100). Defaults to 0.
            msg (str, optional): Status message. Defaults to ''.
        """
        self.statusbar.updateStatus(val, msg)

    def updateTitle(self):
        """
        Updates the main window title to show the current filename and version.
        """

        self.setWindowTitle(G.tr('typer.window.title_with_file', file=self.getFilesName(), title=self._title, ver=G.__ver__))

    def updateShortcutTexts(self):
        """
        Updates the text and tooltips of all registered shortcuts.

        This is useful when the language changes or shortcuts are reconfigured.
        """
        for name, action in G.SHORTCUT.items():
            base = G.tr(f'shortcut.{name}')
            if action._shortcut:
                text = f'{base} ({action._shortcut})'
            else:
                text = base
            action.hint = text
            action.setToolTip(text)
            action.setText(text)

        for name, button in self.toolbar.buttons.items():
            if name in G.SHORTCUT:
                button.setToolTip(G.SHORTCUT[name].text())

        for name, button in self.text_toolbar.buttons.items():
            if name in G.SHORTCUT:
                button.setToolTip(G.SHORTCUT[name].text())

    def formatBold(self):
        """
        Toggles bold formatting for the current selection/cursor.
        """
        self.typer.applyStyle(lambda x: x.bold(), lambda y: y.setBold)

    def formatItalic(self):
        """
        Toggles italic formatting for the current selection/cursor.
        """
        self.typer.applyStyle(lambda x: x.italic(), lambda y: y.setItalic)

    def formatUnderline(self):
        """
        Toggles underline formatting for the current selection/cursor.
        """
        self.typer.applyStyle(lambda x: x.underline(), lambda y: y.setUnderline)

    def formatStrike(self):
        """
        Toggles strike-through formatting for the current selection/cursor.
        """
        self.typer.applyStyle(lambda x: x.strikeOut(), lambda y: y.setStrikeOut)

    def formatClear(self):
        """
        Clears any character/paragraph formatting in the current selection.
        """
        self.typer.clearFormatting()
        self.typer.contentChanged.emit()

    def formatHeading(self, style):
        """
        Applies a heading style to the current block(s).

        Args:
            style: A style constant from `tools.styles.Styles`, or None for normal text.
        """
        self.typer.applyOverallBlock(partial(self.typer.toggleFormat, style))
        self.typer.contentChanged.emit()

    def formatAlign(self, alignment: Qt.AlignmentFlag):
        """
        Aligns the current paragraph block(s).

        Args:
            alignment (Qt.AlignmentFlag): Target alignment (left/center/right/justify).
        """
        self.typer.applyAlignment(alignment)

    def formatIndent(self, direction: int):
        """
        Indents or outdents the current paragraph block(s).

        Args:
            direction (int): Positive to indent, negative to outdent.
        """
        self.typer.applyOverallBlock(partial(self.typer.offsetIndent, direction))

    def formatList(self, list_style: QTextListFormat.Style):
        """
        Applies a list style to the current selection.

        Args:
            list_style (QTextListFormat.Style): Bullet/numbered list style.
        """
        self.typer.applyListStyle(list_style)

    def formatZoom(self, direction: int):
        """
        Zooms the editor in or out by one step.

        Args:
            direction (int): Positive to zoom in, negative to zoom out.
        """
        self.typer.zoom(direction)

    def formatZoomReset(self):
        """
        Resets editor zoom to the default font size from global settings.
        """
        self.typer.zoom_to(S.GLOBAL.defaults['font_size'])

    def _get_special_styles_list(self) -> list[dict]:
        raw = getattr(S.GLOBAL, 'special_styles', [])
        if isinstance(raw, str):
            try:
                data = json.loads(raw) if raw else []
            except (TypeError, json.JSONDecodeError):
                data = []
        elif isinstance(raw, dict):
            data = list(raw.values())
        elif isinstance(raw, list):
            data = raw
        else:
            data = []
        return [item for item in data if isinstance(item, dict)]

    def applySpecialStyle(self, item: dict):
        """
        Apply a special style action from settings.
        """
        action = str(item.get('action', 'style')).lower()
        if action == 'insert_html':
            html = item.get('html', '')
            self.typer._insert_special_html(html, item.get('smart_space', False))
            return

        toggle = str(item.get('toggle', '')).lower()
        style_map = {
            'bold': (lambda f: f.bold(), lambda f: f.setBold),
            'italic': (lambda f: f.italic(), lambda f: f.setItalic),
            'underline': (lambda f: f.underline(), lambda f: f.setUnderline),
        }
        check_fn, apply_fn = style_map.get(toggle, (None, None))
        color = None
        color_value = item.get('color')
        if isinstance(color_value, str) and color_value:
            color = QColor(color_value)
            if not color.isValid():
                color = None
        self.typer.applyStyle(check_fn, apply_fn, color)

    def buildMenuBar(self):
        """
        Constructs the main menu bar with all available actions and submenus.
        """
        menu_bar = self.menuBar()
        menu_bar.clear()
        self.updateShortcutTexts()

        def add_actions(menu: QMenu, *items: str):
            for item in items:
                if item == '-':
                    menu.addSeparator()
                    continue
                menu.addAction(G.SHORTCUT[item])

        project_menu = menu_bar.addMenu(G.tr('menu.project'))
        add_actions(project_menu, 'new', 'open', 'save', 'saveas', '-', 'ref')

        edit_menu = menu_bar.addMenu(G.tr('menu.edit'))
        add_actions(edit_menu, 'undo', 'redo', '-', 'cut', 'copy', 'paste', 'select_all', '-', 'find', 'book_search', 'note')

        export_menu = menu_bar.addMenu(G.tr('menu.export'))
        add_actions(export_menu, 'pdf', 'html')

        format_menu = menu_bar.addMenu(G.tr('menu.format'))
        format_text_menu = format_menu.addMenu(G.tr('menu.format_text'))
        add_actions(format_text_menu, 'bold', 'italic', 'underline', 'strike', '-', 'clear_format')

        format_heading_menu = format_menu.addMenu(G.tr('menu.format_headings'))
        add_actions(format_heading_menu, 'h1', 'h2', 'h3', 'h4')

        format_paragraph_menu = format_menu.addMenu(G.tr('menu.format_paragraph'))
        add_actions(format_paragraph_menu, 'aleft', 'acenter', 'aright', 'ajustify', '-', 'indent', 'outdent')

        format_list_menu = format_menu.addMenu(G.tr('menu.format_list'))
        add_actions(format_list_menu, 'list_bullet', 'list_number')

        format_zoom_menu = format_menu.addMenu(G.tr('menu.format_zoom'))
        add_actions(format_zoom_menu, 'zoom_in', 'zoom_out', 'zoom_reset')

        special_styles = self._get_special_styles_list()
        if special_styles:
            special_menu = format_menu.addMenu(G.tr('menu.special_styles'))
            for item in special_styles:
                label = str(item.get('name') or item.get('shortcut') or '').strip() or G.tr('menu.special_styles')
                action = QAction(label, self)
                shortcut = item.get('shortcut')
                if isinstance(shortcut, str) and shortcut:
                    action.setShortcut(QKeySequence(shortcut))
                action.triggered.connect(partial(self.applySpecialStyle, item))
                special_menu.addAction(action)

        view_menu = menu_bar.addMenu(G.tr('menu.view'))
        add_actions(view_menu, 'viewer', 'bookmark', 'navigator')

        tools_menu = menu_bar.addMenu(G.tr('menu.tools'))
        add_actions(
            tools_menu,
            'listen', 'tahsin', 'refresh_tahsin', '-',
            'hadith_search', 'lexicon', 'book_jumper', '-',
            'quran_search', 'quran_insert'
        )

        settings_menu = menu_bar.addMenu(G.tr('menu.settings'))
        add_actions(settings_menu, 'settings')

    def _apply_ai_generation(self, html: str):
        """
        Callback to insert AI-generated HTML content into the editor.

        Args:
            html (str): The HTML content to insert.
        """
        self.typer.textCursor().insertHtml(html)
        S.LOCAL.BOOK.setModified(S.LOCAL.page)
        S.LOCAL.BOOK.savePage(S.LOCAL.page)
        self.setModified()

        if self._ai_progress_dialog is not None:
            self._ai_progress_dialog.markDone()
        self._ai_generation_jobs.clear()

    def _update_ai_generation_progress(self, completed: int, total: int, snippet: str):
        """Update Gemini progress dialog from worker callbacks."""
        if self._ai_progress_dialog is not None:
            self._ai_progress_dialog.updateProgress(completed, total, snippet)

    @staticmethod
    def _ai_snippet_from_html(html: str, max_len: int = 90) -> str:
        """Extract a short plain-text snippet from HTML."""
        doc = QTextDocument()
        doc.setHtml(html)
        text = ' '.join(doc.toPlainText().split())
        if len(text) > max_len:
            return text[:max_len - 3].rstrip() + '...'
        return text

    def _cancel_ai_generation(self):
        """Cancel all running Gemini tasks and close progress dialog."""
        self._ai_generation_cancelled = True
        for job in self._ai_generation_jobs:
            try:
                job.terminate = True
            except Exception:
                pass
        self._ai_generation_jobs.clear()
        if self._ai_progress_dialog is not None:
            self._ai_progress_dialog.close()

    def _run_ai_generation(self, parts):
        """Create Gemini jobs without blocking the UI."""
        if self._ai_generation_cancelled:
            return

        def callback(place, response=None):
            done = False
            final_html = ''
            with QMutexLocker(self._ai_generation_mutex):
                if self._ai_generation_cancelled:
                    return
                if response is not None:
                    self.AI_Generation[place] = response

                self.AI_Generation_count += 1
                snippet = ''
                if 0 <= place < len(self._ai_progress_snippets):
                    snippet = self._ai_progress_snippets[place]
                self.ai_generation_progress.emit(self.AI_Generation_count, len(parts), snippet)

                if self.AI_Generation_count == len(parts):
                    done = True
                    final_html = ''.join(self.AI_Generation)

            if done:
                self.ai_generation_done.emit(final_html)

        for i, html_part in enumerate(parts):
            if self._ai_generation_cancelled:
                break

            payload = dict(
                step=i,
                parts=parts,
                html_part=html_part
            )

            generator = GeminiGeneration(payload, callback)
            self._ai_generation_jobs.append(generator)
            S.POOL.start(generator)

            if i % 5 == 0:
                QCoreApplication.processEvents()

    @staticmethod
    def defaultDialogContext(title='',
                             path=S.GLOBAL.default_path,
                             filemode=QFileDialog.FileMode.AnyFile,
                             acceptmode=QFileDialog.AcceptMode.AcceptSave) -> QFileDialog:
        """
        Creates a configured QFileDialog with default settings for the application.

        Args:
            title (str): Dialog title.
            path (str): Initial directory.
            filemode (QFileDialog.FileMode): File selection mode.
            acceptmode (QFileDialog.AcceptMode): Accept mode (Save/Open).

        Returns:
            QFileDialog: The configured dialog instance.
        """
        dialog = QFileDialog(None, title, path)

        # we define some defaults settings used by all our file dialogs
        dialog.setFileMode(filemode)
        dialog.setDefaultSuffix(G.__ext__)
        dialog.setNameFilter(G.tr('typer.dialog.typer_files_filter', ext=G.__ext__))
        dialog.setAcceptMode(acceptmode)

        return dialog

    @G.debug
    def bakeGeometry(self):
        """
        Saves the current window geometry and state (maximized) to local settings.
        """
        if not self.isMaximized():
            geo = self.geometry()
            S.LOCAL.geometry = (geo.left(), geo.top(), geo.width(), geo.height())

        S.LOCAL.maximized = self.isMaximized()

        if not self.viewer_frame.parent():
            vgeo = self.viewer_frame.geometry()

            S.LOCAL.viewer_geometry = (
                vgeo.left(),
                vgeo.top(),
                min(vgeo.width(), G.MAX_SCREEN_SIZE.width),
                min(vgeo.height(), G.MAX_SCREEN_SIZE.height)
            )

    def dockViewer(self, state: bool):
        """
        Docks or undocks the PDF viewer widget.

        Args:
            state (bool): True to dock (embed in splitter), False to undock (floating window).
        """
        self.viewer_frame.hide()
        self.viewer_frame.docked = state

        if state:
            self.splitter.insertWidget(0, self.viewer_frame)
        else:
            self.viewer_frame.setParent(None)
            self.viewer_frame.setGeometry(*S.LOCAL.viewer_geometry)
            self.viewer_frame.setMaximumWidth(QWIDGETSIZE_MAX)

        self.viewer_frame.show()

    def applicationStateChanged(self, state) -> None:
        """
        Handles application state changes (e.g., focus in/out).

        Ensures floating widgets are raised when the app regains focus.
        """
        # if focusIn we force the external widgets to also be raised
        if state == Qt.ApplicationState.ApplicationActive and S.LOCAL.viewer_external and S.LOCAL.viewer:
            self.viewer_frame.raise_()
            self.typer.setFocus()

    # INHERIT
    def showMaximized(self):
        """
        Overrides showMaximized to save geometry before maximizing.
        """
        # saving geometry state before maxizing
        self.bakeGeometry()
        super(TyperWIN, self).showMaximized()

        self.typer.graphAudioMap()

    def keyPressEvent(self, e: QKeyEvent):
        """
        Handles global key press events.

        Intercepts specific shortcuts (like navigation, AI generation) before they reach child widgets.
        """

        # we get the status of Ctrl Alt or Shift, etc
        modifiers = QApplication.keyboardModifiers()

        # All the Control modifiers
        if modifiers == Qt.KeyboardModifier.ControlModifier and e.key() == Qt.Key.Key_G:
            self.goTo()

        # All the Control modifiers
        elif modifiers == Qt.KeyboardModifier.ControlModifier and e.key() == Qt.Key.Key_S:
            self.saveProject()

        elif modifiers == Qt.KeyboardModifier.AltModifier and e.key() == Qt.Key.Key_S:
            self.jumper.show()

        elif modifiers == Qt.KeyboardModifier.AltModifier and e.key() == Qt.Key.Key_F:
            if not gemini_api_key():
                QMessageBox.information(self, 'Gemini', G.tr('typer.error.gemini_key_missing'))
                return
            raw_html = T.HTML.extractTextFragment(self.typer.textCursor().selection().toHtml())
            parts = GeminiGeneration.hadith_html_splitter.split(raw_html)
            self.AI_Generation = ['' for p in parts]
            self.AI_Generation_count = 0
            self._ai_generation_cancelled = False
            self._ai_generation_jobs = []

            self._ai_progress_snippets = [self._ai_snippet_from_html(p) for p in parts]
            if self._ai_progress_dialog is None:
                self._ai_progress_dialog = GeminiProgressDialog(self)
                self._ai_progress_dialog.cancelRequested.connect(self._cancel_ai_generation)
                
            self._ai_progress_dialog.reset(len(parts))
            self._ai_progress_dialog.show()
            self._ai_progress_dialog.raise_()
            self._ai_progress_dialog.activateWindow()
            self.ai_generation_progress.emit(0, len(parts), '')
            QCoreApplication.processEvents()
            QTimer.singleShot(0, lambda p=parts: self._run_ai_generation(p))
        
        # while self.AI_Generation_count < len(parts):
        #     time.sleep(1)
        #     print(f'waiting for final answer... {self.AI_Generation_count}/{len(parts)}')
        
        # self.typer.textCursor().insertHtml(self.AI_Generation)

        # Override the page_up and page_down to switch between project's pages
        elif e.key() == Qt.Key.Key_PageUp and S.LOCAL.BOOK:
            # if Shift modifier pressed, it will search for the closest filled page in book
            if modifiers == Qt.KeyboardModifier.ShiftModifier:
                keys = [i for i in S.LOCAL.BOOK if i < self.viewer.current_page]
                target = keys[-1] if len(keys) else self.viewer.current_page
            else:
                target = max(0, self.viewer.current_page - 1)

            S.LOCAL.page = target

        elif e.key() == Qt.Key.Key_PageDown and S.LOCAL.BOOK:
            # if Shift modifier pressed, it will search for the closest filled page in book
            if modifiers == Qt.KeyboardModifier.ShiftModifier:
                keys = [i for i in S.LOCAL.BOOK if i > self.viewer.current_page]
                target = keys[0] if len(keys) else self.viewer.current_page
            else:
                if self.viewer.doc:
                    max_page = self.viewer.doc.page_count - 1
                else:
                    max_page = S.LOCAL.BOOK.maxPageNumber()
                target = min(self.viewer.current_page + 1, max_page)

            S.LOCAL.page = target

        else:
            super().keyPressEvent(e)

    def closeEvent(self, e: QCloseEvent) -> None:
        """
        Handles the window close event.

        Checks for unsaved changes, saves settings, cleans up resources (PDF, temp files),
        and waits for background threads to finish.
        """

        if S.LOCAL.isModified() or (len(self.typer.toPlainText()) and not len(S.LOCAL.BOOK)):

            # we display a dialog to ask user choice
            res = QMessageBox.warning(
                None,
                G.tr('typer.dialog.file_not_saved_title'),
                G.tr('typer.dialog.file_not_saved_close_body'),
                buttons=QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Save,
                defaultButton=QMessageBox.StandardButton.Save
            )

            if res == QMessageBox.StandardButton.Save:
                self.saveProject()

            # if used wants to cancel we abort the save
            elif res == QMessageBox.StandardButton.Cancel:
                e.ignore()
                return

        self.updateStatus(20, G.tr('typer.status.saving_geometry'))
        self.bakeGeometry()
        S.LOCAL.saveVisualSettings()

        self.updateStatus(30, G.tr('typer.status.closing_elements'))
        if S.LOCAL.viewer_external:
            self.viewer_frame.close()

        if S.LOCAL.PDF:
            try:
                self.viewer.doc.close()
            except ValueError:
                pass
            finally:
                os.unlink(S.LOCAL.PDF)

        if self.lexicon.isVisible():
            self.lexicon.close()

        if self.hadith_dialog.isVisible():
            self.hadith_dialog.close()

        self.updateStatus(80, G.tr('typer.status.abording_tasks'))
        S.POOL.clear()
        S.POOL.waitForDone()


class TApp(QApplication):
    def __init__(self, *args, **kwargs):
        """
        Initializes the Qt application with platform-specific attributes.
        """
        super().__init__(*args, **kwargs)
        self.setAttribute(Qt.ApplicationAttribute.AA_NativeWindows, True)

    # FOR DEEP TIMING DEBUGGING
    # t = QElapsedTimer()
    #
    # def notify(self, receiver, event):
    #     self.t.start()
    #     ret = QApplication.notify(self, receiver, event)
    #     if self.t.elapsed() > 10:
    #         print(f"processing event type {event.type()} for object {receiver.objectName()} "
    #               f"took {self.t.elapsed()}ms")
    #     return ret


if __name__ == "__main__":
    # os.environ["QT_AUTO_SCREEN_SCALE_FACTOR"] = "0"
    # os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "1"
    # Set high-DPI policy before creating the application object.
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.RoundPreferFloor
    )
    # PyQt6 removed AA_UseHighDpiPixmaps; keep compatibility with older bindings if present.
    if hasattr(Qt.ApplicationAttribute, "AA_UseHighDpiPixmaps"):
        QGuiApplication.setAttribute(Qt.ApplicationAttribute.AA_UseHighDpiPixmaps, True)
    argv = list(sys.argv)
    if sys.platform.startswith("win") and "-platform" not in argv:
        argv += ["-platform", "windows:dpiawareness=1"]
    app = TApp(argv)

    desktop = app.primaryScreen()

    G.MAX_SCREEN_SIZE.width = desktop.size().width()
    G.MAX_SCREEN_SIZE.height = desktop.size().height()

    del desktop

    # checking if the current font is available in the system,
    # otherwise we load it from rsc/fonts folder
    # we also check for every additional fonts needed and listed in G.__additional_font__
    for font in G.__additional_fonts__:

        # checking if font is available
        if font not in QFontDatabase.families():
            G.warning(f'"{font}" font unavailable, loading from resource folder')
            # if not we load the ttf resource file
            path = G.rsc(f'{font}.ttf')
            if os.path.isfile(path):
                QFontDatabase.addApplicationFont(path)

        # we add the variants of the font if specified

    win = TyperWIN()
    app.applicationStateChanged.connect(win.applicationStateChanged)

    app.exec()
