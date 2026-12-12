# بسم الله الرحمان الرحيم
"""
Qt dialog and widget implementations used across the application.

This module groups modal dialogs and helper widgets for tasks such as
topic management, global search/replace, settings, navigation, export,
lexicon viewing, and "Tahsin" (text refinement) workflows. The classes
here are tightly coupled with application state in `tools.S` and
configuration in `tools.G`, so most actions both update UI and mutate
shared state or documents.
"""
import copy
import json
import os
import shutil
import subprocess
import re
import html
import sqlite3
from typing import List

import win32api
import time
from logging import CRITICAL, ERROR, WARNING, INFO, DEBUG, NOTSET
from functools import partial
from difflib import SequenceMatcher
import ollama

from PyQt6.QtCore import *
from PyQt6.QtGui import *
from PyQt6.QtWidgets import *

from UI.BasicElements import LineLayout, ListWidget, HighlightModelItem, NumberModelItem, SearchField, \
    MultiLineModelItem, ArabicField, removeLayout
from tools import G, S, T
from tools.PDF import PDF_Exporter


class GeminiProgressDialog(QDialog):
    """
    Modal dialog to display Gemini processing progress.

    Shows a progress bar, a short snippet for the last completed block,
    and enables a Quit button once processing is finished.
    """
    cancelRequested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)

        self.total = 0

        self.setWindowTitle(G.tr('dialogs.gemini.title'))
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setModal(True)
        self.setFixedWidth(520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        self.statusLabel = QLabel(G.tr('dialogs.gemini.status_processing'))
        self.statusLabel.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.blockLabel = QLabel('')
        self.blockLabel.setWordWrap(True)

        self.progress = QProgressBar()
        self.progress.setFixedHeight(16)
        self.progress.setTextVisible(True)

        self.cancelButton = QPushButton(G.tr('dialogs.common.cancel'))
        self.cancelButton.clicked.connect(self._cancelClicked)

        self.quitButton = QPushButton(G.tr('dialogs.common.quit'))
        self.quitButton.setEnabled(False)
        self.quitButton.clicked.connect(self.close)

        layout.addWidget(self.statusLabel)
        layout.addWidget(self.blockLabel)
        layout.addWidget(self.progress)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(6)
        buttons.addStretch(1)
        buttons.addWidget(self.cancelButton)
        buttons.addWidget(self.quitButton)
        layout.addLayout(buttons)

        self.propagateFont()

    def propagateFont(self):
        """Apply the application font to the dialog."""
        self.setFont(G.get_font())

    def reset(self, total: int):
        """Reset progress state for a new run."""
        self.total = max(0, int(total))
        self.progress.setRange(0, max(1, self.total))
        self.progress.setValue(0)
        self.progress.setFormat(f'0/{self.total}')
        self.statusLabel.setText(G.tr('dialogs.gemini.status_processing'))
        self.blockLabel.setText('')
        self.cancelButton.setEnabled(True)
        self.quitButton.setEnabled(False)

    @pyqtSlot(int, int, str)
    def updateProgress(self, completed: int, total: int, snippet: str):
        """Update the progress bar and snippet text."""
        total = max(0, int(total))
        if total != self.total:
            self.total = total
            self.progress.setRange(0, max(1, self.total))

        completed = max(0, int(completed))
        self.progress.setValue(min(completed, max(1, self.total)))
        self.progress.setFormat(f'{completed}/{self.total}')

        if snippet:
            self.blockLabel.setText(snippet)
        else:
            self.blockLabel.setText('')

    def markDone(self):
        """Mark processing as done and enable Quit."""
        if self.total > 0:
            self.progress.setValue(self.progress.maximum())
            self.progress.setFormat(f'{self.total}/{self.total}')
        self.statusLabel.setText(G.tr('dialogs.gemini.status_done'))
        self.cancelButton.setEnabled(False)
        self.quitButton.setEnabled(True)

    def _cancelClicked(self):
        self.cancelRequested.emit()
        self.close()


class TopicsDialog(QDialog):
    """
    Dialog to manage topics linked with the current page.

    The dialog offers a search/add field, a list of existing topics, and
    per-topic domain assignment. Changes are persisted via
    `S.LOCAL.saveTopics` when validated.
    """
    class TopicFind(QLineEdit):
        """
        Search line edit that triggers topic updates on Enter.
        """
        def __init__(self, parent=None):
            """Create the search widget attached to the dialog."""
            super(TopicsDialog.TopicFind, self).__init__(parent)

        def keyPressEvent(self, e: QKeyEvent):
            """
            Handle Enter to add the selected/current topic.

            Any other key is delegated to the default QLineEdit behavior.
            """
            # if user valids by pressing Enter we add the currently highlighted topic,
            if e.key() == Qt.Key.Key_Return:
                self.parent().updateTopics()

            # otherwise we update the list
            else:
                super(TopicsDialog.TopicFind, self).keyPressEvent(e)

    def __init__(self, parent=None, reference=None):
        """
        Build the topics dialog UI and wire signals.

        Args:
            parent: Owning widget.
            reference: Controller providing page information and reload APIs.
        """
        super(TopicsDialog, self).__init__(parent)
        # internal process
        self.reference = reference
        self.original_topics = set()

        # UI
        self.fm = QFontMetrics(self.font())

        self.pointer_rect = QRect(0, 30, 1, 1)

        main_layout = QVBoxLayout()
        self.setLayout(main_layout)

        self.setContentsMargins(5, 5, 5, 5)
        self.setFixedWidth(600)
        self.setFixedHeight(400)
        self.find_field = TopicsDialog.TopicFind(self)
        self.find_field.textChanged.connect(self.filterTopics)
        main_layout.addLayout(LineLayout(self, G.tr('dialogs.topics.find_add'), self.find_field))

        self.model = MultiLineModelItem(font=G.get_font(1.4))
        self.topic_list = ListWidget(self, models=[self.model])
        self.topic_list.setColumnCount(2)
        self.topic_list.setHeaderLabels([G.tr('dialogs.topics.header_topic'), G.tr('dialogs.topics.header_domain')])
        self.topic_list.itemDoubleClicked.connect(self.addTopic)
        self.topic_list.setColumnWidth(0, self.width() // 3 * 2 - 20)
        self.topic_list.setColumnWidth(1, self.width() // 3)

        main_layout.addWidget(self.topic_list)
        main_layout.setContentsMargins(0, 0, 0, 0)

        self.ok = QPushButton(G.tr('dialogs.common.ok'))
        self.ok.pressed.connect(self.validForm)
        self.cancel = QPushButton(G.tr('dialogs.common.cancel'))
        self.cancel.pressed.connect(self.cancelForm)
        main_layout.addLayout(LineLayout(self, self.ok, self.cancel))

        self.propagateFont()

    def propagateFont(self):
        """Apply the application font to the dialog and list models."""
        self.setFont(G.get_font())
        self.model = MultiLineModelItem(font=G.get_font(1.4))
        self.topic_list.applyModels([self.model])

    def validForm(self):
        """
        Persist the topic changes and refresh the current page view.
        """
        # reloading the same page for the TopicsBar
        self.reference.changePage(self.reference.current_page)

        # making no duplicate list of the topics
        new = frozenset(S.LOCAL.TOPICS.pages[self.reference.current_page])    # the ones we need to add
        old = frozenset(self.original_topics)   # the ones we need to remove

        # updating signals
        S.LOCAL.saveTopics(list(new.difference(old)), list(old.difference(new)))
        super(TopicsDialog, self).close()

    def cancelForm(self):
        """
        Close the dialog without applying changes.
        """
        # revert to self.original_topics
        # self.reference.topics['pages'][self.reference.current_page] = self.original_topics

        # reloading the same page
        # self.reference.changePage(self.reference.current_page)
        super(TopicsDialog, self).close()

    def showTopics(self):
        """
        Load and show topics for the current page, then display the dialog.
        """
        self.find_field.setText("")

        # make a copy of the original topics from reference
        try:
            self.original_topics = copy.copy(S.LOCAL.TOPICS.pages[self.reference.current_page])
        except KeyError:
            pass

        # visual ops
        self.filterTopics()
        self.show()

        self.find_field.setFocus()

    def filterTopics(self, text_filter=''):
        """
        Rebuild the list of topics based on a text filter.

        Args:
            text_filter: Substring used to filter topic names.
        """

        # extending the res array with all the topics by page
        self.topic_list.clear()

        if text_filter == '':
            try:
                for topic in sorted(S.LOCAL.TOPICS.pages[S.LOCAL.page]):
                    self.addTopicItem(topic.name, topic.domain)

            except KeyError:
                S.LOCAL.TOPICS.pages[S.LOCAL.page] = set()

        else:
            for topic_name in filter(lambda x: text_filter in x, S.LOCAL.TOPICS.topics.keys()):
                topic = S.LOCAL.TOPICS.topics[topic_name]
                self.addTopicItem(topic.name, topic.domain)

        h = self.topic_list.topLevelItemCount()
        self.setFixedHeight(150 + h * self.fm.height())

    def addTopicItem(self, topic, domain):
        """
        Add a topic row with a domain selector to the list widget.

        Args:
            topic: Topic name to display.
            domain: Domain key for the topic.

        Returns:
            The created `QTreeWidgetItem` for the topic.
        """
        item = QTreeWidgetItem([topic])

        domain_applier = QComboBox(self.topic_list)
        domain_applier.setFixedWidth(self.topic_list.columnWidth(1))
        domain_applier.addItems(S.LOCAL.TOPICS.Domains.values())
        domain_applier.setCurrentIndex(list(S.LOCAL.TOPICS.Domains.keys()).index(domain))
        domain_applier.currentIndexChanged.connect(partial(self.changeDomain, topic))

        # adding the item
        self.topic_list.addTopLevelItem(item)
        self.topic_list.setItemWidget(item, 1, domain_applier)

        h = round((self.fm.horizontalAdvance(topic) + 20) / self.topic_list.columnWidth(0))

        item.setSizeHint(0, QSize(self.topic_list.columnWidth(0), h * self.fm.height()))

        return item

    def addTopic(self, item: QTreeWidgetItem, col: int):
        """
        Add the double-clicked topic to the current page topics.

        Args:
            item: Clicked list item.
            col: Column index; only column 0 triggers add behavior.
        """
        if col == 0:
            topic = S.LOCAL.TOPICS.getTopic(item.text(0))
            S.LOCAL.TOPICS.pages[S.LOCAL.page].add(topic)

            self.find_field.setText('')
            self.filterTopics()

    def changeDomain(self, topic: str, index: int):
        """
        Update the domain of a topic based on the combo box selection.

        Args:
            topic: Topic name to update.
            index: Selected domain index in the combo box.
        """
        new_domain = list(S.LOCAL.TOPICS.Domains.keys())[index]
        S.LOCAL.changeTopicDomain(topic, new_domain)

    def updateTopics(self):
        """
        Add or update a topic based on the search field or selection.
        """
        # determining the name of the topic we'll add
        try:
            item_text = self.topic_list.selectedItems()[0].text(0)
            domain = S.LOCAL.TOPICS.getTopic(item_text).domain

        # if there is no selection, setting the topic name based on the search field
        except IndexError:
            item_text = self.find_field.text()
            domain = list(S.LOCAL.TOPICS.Domains.keys())[0]

        # upgrading the lists
        S.LOCAL.TOPICS.addTopic(item_text, domain, S.LOCAL.page)

        self.find_field.clear()
        self.filterTopics()

    def keyPressEvent(self, e:QKeyEvent):
        """
        Handle Delete to remove a topic from the current page.
        """
        if e.key() == Qt.Key.Key_Delete:
            try:
                # getting the currently selected
                text = self.topic_list.selectedItems()[0].text(0)

                # updating the variables
                S.LOCAL.TOPICS.removeTopicFromPage(text, S.LOCAL.page)

            except IndexError:
                pass

            finally:
                self.find_field.clear()

                # now refresh the topics' list
                self.filterTopics()
                e.ignore()

        super(TopicsDialog, self).keyPressEvent(e)


class GlobalSearch(QDialog):
    """
    Global search/replace dialog for the current book.

    Supports regex, case sensitivity, whole-word matching, Arabic harakat
    stripping, and page-scoped searching. Results are displayed with
    highlighted excerpts to aid navigation.
    """
    bookUpdated = pyqtSignal(object, int)
    # arbitrary parameters to catch some characters before and after for visual feedback
    # in the list it will display results as "lorem <i>ipsum</i> dolor met" highlighting
    # the current match
    head_len = 20
    tail_len = 50

    re_harakat = re.compile("[" + "|".join("ًٌٍَُِّْ") + "]")

    def __init__(self, parent=None):
        """
        Build the search UI and initialize state.

        Args:
            parent: Owning widget, expected to provide access to the book.
        """
        # here we'll copy the current project to perform our search
        self._book = {}

        super(GlobalSearch, self).__init__(parent)

        self.setFixedSize(800, 600)
        self.setWindowTitle(G.SHORTCUT['find'].hint)
        self.setWindowIcon(G.icon(G.SHORTCUT['find'].icon_name))
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        widgets_layout = QVBoxLayout(self)
        widgets_layout.setContentsMargins(5, 5, 5, 5)

        self.setLayout(widgets_layout)
        self.find_field = QLineEdit()
        self.replace_check = QCheckBox(G.tr('dialogs.global_search.replace_label'))
        self.replace_field = QLineEdit()
        self.replace_check.stateChanged.connect(self.replace_field.setEnabled)
        self.replace_field.setDisabled(True)

        self.W_datetimePicker = QDateEdit(self)
        self.W_datetimePicker.setCalendarPopup(True)
        self.W_datetimePicker.setDateTime(QDateTime.currentDateTime())
        self.W_datetimePicker.setVisible(False)
        self.W_datetimePicker.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.MinimumExpanding)
        self.date_check = QCheckBox(G.tr('dialogs.global_search.date_search'))
        self.date_check.stateChanged.connect(self.switch_date_search)

        widgets_layout.addLayout(LineLayout(
            self,
            G.tr('dialogs.global_search.find_label'),
            self.find_field,
            self.replace_check,
            self.replace_field,
            self.W_datetimePicker,
            self.date_check
        ))

        self.regex_check = QCheckBox(G.tr('dialogs.global_search.regex'))
        self.word_check = QCheckBox(G.tr('dialogs.global_search.whole_word'))
        self.case_check = QCheckBox(G.tr('dialogs.global_search.case_sensitive'))
        self.harakat_check = QCheckBox(G.tr('dialogs.global_search.ignore_harakat'))
        self.page_search_check = QCheckBox(G.tr('dialogs.global_search.search_in_page'))
        self.code_search_check = QCheckBox(G.tr('dialogs.global_search.search_in_html'))

        self.search_options_layout = LineLayout(self, self.regex_check, self.word_check, self.case_check,
                                                self.harakat_check, self.page_search_check, self.code_search_check)
        widgets_layout.addLayout(self.search_options_layout)

        self.result_list = ListWidget(self)
        self.result_list.setHeaderLabels([G.tr('dialogs.global_search.header_text'), G.tr('dialogs.global_search.header_page')])
        self.result_list.setColumnCount(2)
        self.result_list.setColumnWidth(0, self.width() - 100)
        self.result_list.setColumnWidth(1, 100)
        self.result_list.itemClicked.connect(self.itemClicked)

        widgets_layout.addWidget(self.result_list, stretch=1)

        self.result_label = QLabel()
        widgets_layout.addWidget(self.result_label)

        self.search_button = QPushButton(G.icon('Search-Visual--Streamline-Core'),
                                         f" {G.tr('dialogs.global_search.search')}")
        self.search_button.clicked.connect(self.search)
        self.replace_button = QPushButton(G.icon('Scanner--Streamline-Core'), G.tr('dialogs.global_search.replace_button'))
        self.replace_button.clicked.connect(self.replace)

        widgets_layout.addLayout(LineLayout(self, self.search_button, self.replace_button))

        self.progress = QProgressBar()
        self.progress.setFixedHeight(5)
        self.progress.setTextVisible(False)
        main_layout.addLayout(widgets_layout, 1)
        main_layout.addWidget(self.progress, 0)

        self.propagateFont()

    def propagateFont(self):
        """Apply the application font and list models."""
        self.setFont(G.get_font())
        ayat_model_ar = HighlightModelItem(font=G.get_font(1.4))
        num_model = NumberModelItem()
        self.result_list.applyModels((ayat_model_ar, num_model))

    def get_page(self, page: str) -> str:
        """
        Normalize the page text for search operations.

        Args:
            page: Page HTML content.

        Returns:
            The plain-text version when "Search in HTML Code" is unchecked.
        """
        if not self.code_search_check.isChecked():
            # matching all tags between < />
            # TODO: update, maybe by loading a plainText version of the page ?
            page = re.sub(r"<.*?>", "", page)

        return page

    def get_needle(self, needle: str) -> str:
        """
        Build a regex pattern (or literal) based on UI options.

        Args:
            needle: Raw text entered by the user.

        Returns:
            Pattern string suited to the chosen options.
        """
        # Characters that delimit word boundaries for Arabic-aware matching.
        exit_chars = "|".join(T.Keys.NewWord.values())

        # if regex we just get it has it is
        if self.regex_check.isChecked():
            search_pattern = needle

        # if there is no replacement needed we convert the search needle to a regex one
        elif not self.replace_check.isChecked():

            # escaping all special characters
            needle = re.escape(needle)

            # Word boundary-aware pattern for contextual snippet display.
            if self.word_check.isChecked():
                search_pattern = fr"(^|.{{0,{self.head_len - 1}}}[{exit_chars}])({needle})([{exit_chars}].{{0,{self.tail_len - 1}}}|$)"

            # otherwise we make sure we get character before and after for visual feedback
            else:
                search_pattern = fr"(.{{0,{self.head_len}}})({needle})(.{{0,{self.tail_len}}})"

        # if replacement is active we only match the needed needle
        else:
            # escaping all special characters
            needle = re.escape(needle)

            # Head/tail boundaries to ensure complete-word replacement.
            if self.word_check.isChecked():
                search_pattern = fr"(^|{exit_chars})({needle})({exit_chars}|$)"

            else:
                search_pattern = fr"{needle}"

        return search_pattern

    def get_search_field(self):
        """
        Return the current search scope based on the "Search in Page" option.
        """
        if not self.page_search_check.isChecked():
            return self._book

        else:
            # getting the active page
            current_page = self.parent().page_nb
            return {current_page: self._book[current_page]}

    def search_in_doc(self, needle: str, replacement=None) -> [tuple]:
        """
        Perform a search using Qt's QTextDocument engine.

        Args:
            needle: Search text or regex.
            replacement: Replacement text when running a replace operation.

        Returns:
            List of tuples: (page, (head, match, tail), position).
        """
        results = list()
        new_book = {}
        total = 0

        try:
            perc = 100.0 / len(self._book)

        except ZeroDivisionError:
            perc = 100.0

        search_options = QTextDocument.FindFlag(0)

        # applies the flag to the QTextDocument
        for widget, flag in zip(
                [self.case_check, self.word_check],
                [QTextDocument.FindFlag.FindCaseSensitively, QTextDocument.FindFlag.FindWholeWords]
        ):
            if widget.isChecked():
                search_options |= flag

        # preparing the search needle
        search_needle = QRegularExpression(needle) if self.regex_check.isChecked() else needle

        # for every page in the current domain of research
        for page in self.get_search_field():
            pos = 0

            # Optionally strip harakat for Arabic-insensitive matching.
            page_content = self.re_harakat.sub("", self._book[page]) if self.harakat_check.isChecked() else self._book[page]

            # Use a QTextDocument to leverage Qt's find API on HTML.
            _doc = QTextDocument()
            _doc.setHtml(page_content)

            # while we find occurence
            while pos != -1:
                res = _doc.find(search_needle, pos, options=search_options)
                pos = res.position()

                # pos -1 means we hit the end of document
                if pos != -1:
                    # NOTE: this won't work with regex patterns because we use the literal needle length.
                    # getting the characters before, the match, and characters after
                    text = (
                        res.block().text()[max(0, res.positionInBlock() - self.head_len):res.positionInBlock()],
                        res.block().text()[res.positionInBlock(): res.positionInBlock() + len(needle)],
                        res.block().text()[res.positionInBlock() + len(needle):
                                           min(len(res.block().text()), res.positionInBlock() + self.tail_len)]
                    )

                    # if replacement text us provided
                    if replacement is not None:

                        # popping the old text
                        res.removeSelectedText()

                        # then insert the new one
                        res.insertText(replacement)

                        # and update the book
                        new_book[page] = res.document().toHtml()

                    # storing every match
                    results.append((page, text, res.position()))

            total += perc
            self.progress.setValue(int(total))

        # if replacement wanted we update the book
        if replacement is not None:
            self._book.update(new_book)

        return results

    def search_in_code(self, needle: str) -> [tuple]:
        """
        Perform a regex search on raw page HTML (or stripped text).

        Args:
            needle: Search text or regex.

        Returns:
            List of tuples: (page, regex_groups, position).
        """
        results = list()
        # Progress bar uses a simple percentage of pages processed.
        total, perc = 0, 100.0 / len(self._book)

        # Regex flags depend on case sensitivity.
        flags = re.M
        if not self.case_check.isChecked():
            flags |= re.I

        # for every page in the current domain of research
        for page in self.get_search_field():

            # Prepare the regex pattern from UI options.
            search_pattern = self.get_needle(needle)

            # Optionally strip harakat before searching.
            page_content = self.re_harakat.sub("", self._book[page]) if self.harakat_check.isChecked() else self._book[page]

            # perform the regex search
            match = re.findall(search_pattern, page_content, flags)

            if match:
                # append all the results to the results' list,
                # the regex pattern will return 3 groups
                for m in match:
                    results.append((page, m, None))

            total += perc
            self.progress.setValue(int(total))

        return results

    def replace_in_code(self, needle: str, replacement: str) -> (int, int):
        """
        Replace matches in the raw text/HTML using regex substitution.

        Args:
            needle: Search pattern.
            replacement: Replacement string.

        Returns:
            Tuple of (number_of_changes, number_of_pages_modified).
        """
        new_book = {}
        changes = 0
        total, perc = 0, 100.0 / len(self._book)

        # for every page of the book
        for page in self._book:
            total += perc
            self.progress.setValue(int(total))

            # returns the page updated and the changes operated
            new_book[page], change = re.subn(
                self.get_needle(needle),
                replacement,
                self.get_page(self._book[page])
            )
            changes += change

        # updating the book with the page modified
        self._book.update(new_book)

        return changes, len(new_book)

    def switch_date_search(self, state: bool):
        """
        Toggle the UI between text search and date search modes.

        Args:
            state: True to enable date search controls.
        """
        # Hide irrelevant controls when date search is enabled.
        for widget in self.search_options_layout.widgets:
            widget.setHidden(bool(state))
        self.find_field.setHidden(bool(state))
        self.replace_check.setHidden(bool(state))
        self.replace_field.setHidden(bool(state))
        self.replace_button.setDisabled(bool(state))

        self.W_datetimePicker.setVisible(bool(state))
        if state:
            self.search_button.setText(f" {G.tr('dialogs.global_search.search_date')}")
        else:
            self.search_button.setText(f" {G.tr('dialogs.global_search.search')}")

    def search_date(self, date: QDate) -> List[tuple]:
        """
        Search for paragraphs that contain a timestamp within a date.

        Args:
            date: Date to search for.

        Returns:
            List of tuples: (page, (time_prefix, text, tail), block_position).
        """
        # Collect results as (page, (time_prefix, text, tail), block_position).
        results = []
        total, perc = 0, 100.0 / len(S.LOCAL.BOOK)

        # Convert date to Unix epoch bounds for the full day.
        start = int(QDateTime(date, QTime(0, 0, 0)).toMSecsSinceEpoch() / 1000)
        end = int(QDateTime(date, QTime(23, 59, 59)).toMSecsSinceEpoch() / 1000)
        document = QTextDocument()

        for page in S.LOCAL.BOOK:
            page_text = S.LOCAL.BOOK[page].content
            # Find timestamp markers in paragraphs.
            for res in T.Regex.paragraph_time.finditer(page_text):
                s, t = res.start(), int(res.groups()[0])
                if t in range(start, end):
                    blocks = page_text.split('</p>')
                    blocks_length, block_id = 0, 0

                    # Map match index to paragraph block index.
                    while blocks_length < s:
                        blocks_length += len(blocks[min(block_id, len(blocks) - 1)])
                        block_id += 1

                    document.setHtml(page_text)
                    block = document.findBlockByNumber(block_id - 1)
                    text = block.text()
                    if len(text):
                        results.append((page, (time.strftime('(%H:%M:%S) - ', time.localtime(t)), text, ''), block.position()))

            total += perc
            self.progress.setValue(int(total))

        return results

    def format_result(self, result: list) -> str:
        """
        Format a result tuple into a single highlighted snippet string.

        Args:
            result: Tuple of (head, match, tail) parts.

        Returns:
            A concatenated snippet with trimmed head/tail when needed.
        """
        # extract results
        h, n, t = result

        # beginning of result
        head = ("..." + " ".join(h.split(" ")[1:])) if len(h) == self.head_len else h

        # ending of result
        tail = (" ".join(t.split(" ")[:-1]) + "...") if len(t) == self.tail_len else t

        return "".join([head, n, tail])

    def search(self):
        """
        Run a search based on the current UI options and show results.
        """
        # Track pages that contain at least one result for summary display.
        pages = set()

        # Highlight current needle in the result list.
        model = HighlightModelItem(font=G.get_font(1.4), highlight=self.find_field.text())
        model.setParent(self)
        self.result_list.setItemDelegateForColumn(0, model)

        # Start with a clean results list.
        self.result_list.clear()

        # Choose search mode based on UI toggles.
        if self.date_check.isChecked():
            results = self.search_date(self.W_datetimePicker.date())

        # if we need to search in the whole document including HTML code
        elif self.code_search_check.isChecked():
            results = self.search_in_code(self.find_field.text())

        # otherwise we just perform a QTextDocument search
        else:
            results = self.search_in_doc(self.find_field.text())

        # Format and render each result into the list widget.
        for page, result, obj in sorted(results, key=lambda x: x[0]):
            res = self.format_result(result)

            # if HTML code is going to be displayed we unescape it first
            if not self.code_search_check.isChecked():
                res = html.unescape(res)

            # Create a row with snippet and page number.
            item = QTreeWidgetItem([res, str(page)])
            item.setData(2, 0, obj)
            item.setSizeHint(0, QSize(self.result_list.columnWidth(0), 30))
            self.result_list.addTopLevelItem(item)

            # Remember that this page has at least one match.
            pages.add(page)

        # Display a short summary of the search.
        self.result_label.setText(G.tr(
            'dialogs.global_search.found_summary',
            needle=self.find_field.text(),
            count=len(results),
            pages=len(pages)
        ))

    def replace(self):
        """
        Run a replace operation based on current UI options and update the book.
        """

        # Clear existing results before replacing.
        self.result_list.clear()

        # Guard against replace without enabling the checkbox.
        if not self.replace_check.isChecked():
            self.result_label.setText(G.tr('dialogs.global_search.no_replacement_text'))
            self.progress.setValue(0)
            return

        else:
            # Gather needle and replacement strings from UI.
            needle, replacement = self.find_field.text(), self.replace_field.text()

            # Execute replace based on "search in code" flag.
            if self.code_search_check.isChecked():
                changes, pages = self.replace_in_code(needle, replacement)

            else:
                changes, pages = 0, set()

                # Count replacements manually when using QTextDocument search.
                for p, r, o in self.search_in_doc(needle, replacement):
                    pages.add(p)
                    changes += 1

                pages = len(pages)

            # Display a short summary of replacement results.
            self.result_label.setText(G.tr(
                'dialogs.global_search.replace_summary',
                needle=needle,
                replacement=replacement,
                count=changes,
                pages=pages
            ))

            # Update editor content and book cache via signal.
            self.bookUpdated.emit(self._book, S.LOCAL.page)

    def itemClicked(self, item: QTreeWidgetItem):
        """
        Navigate to the page and position for the selected result.
        """
        # Extract saved cursor position from the item.
        pos = item.data(2, 0)

        S.LOCAL.page = int(item.text(1))

        if pos:
            # Move cursor to the result position and select the word.
            tc = self.parent().typer.textCursor()
            tc.setPosition(pos, QTextCursor.MoveMode.MoveAnchor)
            tc.select(QTextCursor.SelectionType.WordUnderCursor)

            self.parent().typer.setTextCursor(tc)
            self.parent().typer.ensureCursorVisible()

    def show(self):
        """
        Refresh the working book snapshot before showing the dialog.
        """
        self._book = copy.copy(S.LOCAL.BOOK.getBook())
        self._book[S.LOCAL.page] = self.parent().typer.toHtml()

        super(GlobalSearch, self).show()
        self.find_field.setFocus()


class Settings(QDialog):
    """
    Settings dialog for global and document-level preferences.

    The dialog groups settings into global, local (document), and Tahsin
    sections. Changes are applied immediately to `S.GLOBAL` or `S.LOCAL`
    and reflected in the running UI where appropriate.
    """
    _win: QMainWindow
    _doc: QTextDocument
    _typer: QTextEdit
    verbose_eq = [CRITICAL, ERROR, WARNING, INFO, DEBUG, NOTSET]

    def __init__(self, parent=None, typer=None):
        """
        Build the settings dialog and wire all preference controls.

        Args:
            parent: Main window owning the dialog.
            typer: Active QTextEdit for the current document.
        """
        super(Settings, self).__init__(parent)

        self.setWindowTitle(G.SHORTCUT['settings'].hint)
        self.setWindowIcon(G.icon(G.SHORTCUT['settings'].icon_name))

        self._win = parent
        self._typer = typer
        self._doc = self._typer.document()
        self.setFixedWidth(600)

        self.content = QWidget()
        L_main = QVBoxLayout()
        L_main.setAlignment(Qt.AlignmentFlag.AlignTop)
        L_main.setSpacing(0)
        L_main.setContentsMargins(2, 2, 2, 2)
        self.content.setLayout(L_main)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setWidget(self.content)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)

        layout = QVBoxLayout()
        layout.setContentsMargins(2, 2, 2, 2)
        layout.addWidget(self.scroll_area)

        # GLOBAL SETTINGS
        self.G_global = QGroupBox(G.tr('settings.group_global'))
        self.L_global = QVBoxLayout()
        self.L_global.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.L_global.setSpacing(0)
        self.L_global.setContentsMargins(2, 2, 2, 2)
        self.G_global.setLayout(self.L_global)

        self.lang_label, self.lang = self.addOption(G.tr('settings.language'), self.L_global, QComboBox())
        self.langs = G.list_langs()
        if self.langs:
            self.lang_keys = [lang['short'] for lang in self.langs]
            self.lang.addItems([lang['full'] for lang in self.langs])
        else:
            self.lang_keys = [S.GLOBAL.lang]
            self.lang.addItem(S.GLOBAL.lang)
            self.lang.setEnabled(False)
        self.lang.currentIndexChanged.connect(partial(self.updateGlobalSettings, 'lang'))

        self.theme_label, self.theme = self.addOption(G.tr('settings.theme'), self.L_global, QComboBox())
        themes = [s for s in S.GLOBAL.themes.keys()]
        self.theme.addItems(themes)
        self.theme.currentIndexChanged.connect(partial(self.updateGlobalSettings, 'theme'))

        self.minimum_word_length_label, self.minimum_word_length = self.addOption(
            G.tr("settings.minimum_word_length"),
            self.L_global,
            QSpinBox()
        )
        self.minimum_word_length.valueChanged.connect(partial(self.updateGlobalSettings, 'minimum_word_length'))

        self.font_families = QFontDatabase.families()
        self.arabic_font_family_label, self.arabic_font_family = self.addOption(
            G.tr('settings.arabic_font_family'),
            self.L_global,
            QComboBox()
        )
        self.arabic_font_family.addItems(self.font_families)
        self.arabic_font_family.currentIndexChanged.connect(partial(self.updateGlobalSettings, 'arabic_font_family'))

        self.latin_font_family_label, self.latin_font_family = self.addOption(
            G.tr('settings.latin_font_family'),
            self.L_global,
            QComboBox()
        )
        self.latin_font_family.addItems(self.font_families)
        self.latin_font_family.currentIndexChanged.connect(partial(self.updateGlobalSettings, 'latin_font_family'))

        self.toolbar_size_label, self.toolbar_size = self.addOption(
            G.tr('settings.toolbar_size'),
            self.L_global,
            QSpinBox()
        )
        self.toolbar_size.setRange(20, 64)
        self.toolbar_size.setSingleStep(1)
        self.toolbar_size.valueChanged.connect(partial(self.updateGlobalSettings, 'toolbar_size'))

        self.text_toolbar_size_label, self.text_toolbar_size = self.addOption(
            G.tr('settings.text_toolbar_size'),
            self.L_global,
            QSpinBox()
        )
        self.text_toolbar_size.setRange(16, 48)
        self.text_toolbar_size.setSingleStep(1)
        self.text_toolbar_size.valueChanged.connect(partial(self.updateGlobalSettings, 'text_toolbar_size'))

        self.audio_record_path_label, self.audio_record_path, self.audio_record_path_browse = self.addOption(
            G.tr('settings.audio_record_path'),
            self.L_global,
            QLabel(),
            QPushButton(G.tr('dialogs.common.browse'))
        )
        self.audio_record_path.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.audio_record_path_browse.setFixedWidth(35)
        self.audio_record_path_browse.clicked.connect(partial(self.updateGlobalSettings, 'audio_record_path'))

        self.audio_devices_label, self.audio_devices = self.addOption(
            G.tr('settings.audio_input_devices'),
            self.L_global,
            QComboBox()
        )
        self.audio_devices.addItems(G.audio_input_devices_names)
        self.audio_devices.currentIndexChanged.connect(partial(self.updateGlobalSettings, 'audio_input_device'))

        self.audio_sample_rate_label, self.audio_sample_rate = self.addOption(
            G.tr('settings.audio_sample_rate'),
            self.L_global,
            QComboBox()
        )
        self.sample_rates = [8000, 16000, 24000, 48000]
        self.audio_sample_rate.addItems(map(str, self.sample_rates))
        self.audio_sample_rate.currentIndexChanged.connect(partial(self.updateGlobalSettings, 'audio_sample_rate'))

        self.update_default_path_box = self.addGlobalOption('update_default_path', G.tr('settings.update_default_path'))
        self.toolbar = self.addGlobalOption('toolbar', G.tr('settings.toolbar'))
        self.text_toolbar = self.addGlobalOption('text_toolbar', G.tr('settings.text_toolbar'))

        self.auto_load_box = self.addGlobalOption('auto_load', G.tr('settings.auto_load'))

        self.verbose_level_label, self.verbose_level = self.addOption(
            G.tr('settings.verbose_level'),
            self.L_global,
            QComboBox()
        )
        self.verbose_level.addItems([
            G.tr('settings.verbose_level.critical'),
            G.tr('settings.verbose_level.error'),
            G.tr('settings.verbose_level.warning'),
            G.tr('settings.verbose_level.info'),
            G.tr('settings.verbose_level.debug'),
            G.tr('settings.verbose_level.silent')
        ])
        self.verbose_level.setCurrentIndex(self.verbose_eq.index(G.__debug_level__))
        self.verbose_level.currentIndexChanged.connect(partial(self.updateGlobalSettings, 'verbose_level'))

        self.check_grammar_box = self.addGlobalOption('check_grammar', G.tr('settings.check_grammar'))
        self.check_fast_typing_box = self.addGlobalOption('check_fast_typing', G.tr('settings.check_fast_typing'))

        # GRAMMAR SETTINGS
        self.G_grammar = QGroupBox(G.tr('settings.group_grammar'))
        self.L_grammar = QVBoxLayout()
        self.L_grammar.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.L_grammar.setSpacing(0)
        self.L_grammar.setContentsMargins(2, 2, 2, 2)
        self.G_grammar.setLayout(self.L_grammar)

        self.grammar_provider_label, self.grammar_provider = self.addOption(
            G.tr('settings.grammar_provider'),
            self.L_grammar,
            QComboBox()
        )
        self.grammar_provider_keys = ['languagetool']
        self.grammar_provider.addItems([G.tr('settings.grammar_provider.languagetool')])
        self.grammar_provider.currentIndexChanged.connect(partial(self.updateGlobalSettings, 'grammar_provider'))

        self.grammar_autostart = QCheckBox()
        self.grammar_autostart.setText(G.tr('settings.grammar_autostart'))
        self.L_grammar.addLayout(LineLayout(None, self.grammar_autostart))
        self.grammar_autostart.clicked.connect(partial(self.updateGlobalSettings, 'grammar_autostart'))

        self.grammar_server_host_label, self.grammar_server_host = self.addOption(
            G.tr('settings.grammar_server_host'),
            self.L_grammar,
            QLineEdit()
        )
        self.grammar_server_host.editingFinished.connect(
            lambda: self.updateGlobalSettings('grammar_server_host', self.grammar_server_host.text())
        )

        self.grammar_server_port_label, self.grammar_server_port = self.addOption(
            G.tr('settings.grammar_server_port'),
            self.L_grammar,
            QSpinBox()
        )
        self.grammar_server_port.setRange(1, 65535)
        self.grammar_server_port.valueChanged.connect(partial(self.updateGlobalSettings, 'grammar_server_port'))

        self.languagetool_home_label, self.languagetool_home, self.languagetool_home_browse = self.addOption(
            G.tr('settings.languagetool_home'),
            self.L_grammar,
            QLineEdit(),
            QPushButton(G.tr('dialogs.common.browse'))
        )
        self.languagetool_home.editingFinished.connect(
            lambda: self.updateGlobalSettings('languagetool_home', self.languagetool_home.text())
        )
        self.languagetool_home_browse.setFixedWidth(35)
        self.languagetool_home_browse.clicked.connect(partial(self.updateGlobalSettings, 'languagetool_home'))

        self.grammar_http_timeout_label, self.grammar_http_timeout = self.addOption(
            G.tr('settings.grammar_http_timeout'),
            self.L_grammar,
            QDoubleSpinBox()
        )
        self.grammar_http_timeout.setDecimals(2)
        self.grammar_http_timeout.setRange(0.2, 60.0)
        self.grammar_http_timeout.setSingleStep(0.1)
        self.grammar_http_timeout.valueChanged.connect(partial(self.updateGlobalSettings, 'grammar_http_timeout'))

        self.grammar_ignored_rules_label, self.grammar_ignored_rules = self.addOption(
            G.tr('settings.grammar_ignored_rules'),
            self.L_grammar,
            QLineEdit()
        )
        self.grammar_ignored_rules.editingFinished.connect(
            lambda: self.updateGlobalSettings('grammar_ignored_rules', self.grammar_ignored_rules.text())
        )

        self.grammar_highlight_major_label, self.grammar_highlight_major = self.addOption(
            G.tr('settings.grammar_highlight_major'),
            self.L_grammar,
            QLineEdit()
        )
        self.grammar_highlight_major.editingFinished.connect(
            lambda: self.updateGlobalSettings('grammar_highlight_major', self.grammar_highlight_major.text())
        )

        self.grammar_highlight_minor_label, self.grammar_highlight_minor = self.addOption(
            G.tr('settings.grammar_highlight_minor'),
            self.L_grammar,
            QLineEdit()
        )
        self.grammar_highlight_minor.editingFinished.connect(
            lambda: self.updateGlobalSettings('grammar_highlight_minor', self.grammar_highlight_minor.text())
        )

        self.grammar_highlight_info_label, self.grammar_highlight_info = self.addOption(
            G.tr('settings.grammar_highlight_info'),
            self.L_grammar,
            QLineEdit()
        )
        self.grammar_highlight_info.editingFinished.connect(
            lambda: self.updateGlobalSettings('grammar_highlight_info', self.grammar_highlight_info.text())
        )

        self.grammar_underline_weight_label, self.grammar_underline_weight = self.addOption(
            G.tr('settings.grammar_underline_weight'),
            self.L_grammar,
            QDoubleSpinBox()
        )
        self.grammar_underline_weight.setDecimals(1)
        self.grammar_underline_weight.setRange(1.0, 3.0)
        self.grammar_underline_weight.setSingleStep(0.1)
        self.grammar_underline_weight.valueChanged.connect(
            partial(self.updateGlobalSettings, 'grammar_underline_weight')
        )

        self.grammar_min_block_len_label, self.grammar_min_block_len = self.addOption(
            G.tr('settings.grammar_min_block_len'),
            self.L_grammar,
            QSpinBox()
        )
        self.grammar_min_block_len.setRange(1, 10000)
        self.grammar_min_block_len.valueChanged.connect(partial(self.updateGlobalSettings, 'grammar_min_block_len'))

        self.grammar_max_block_len_label, self.grammar_max_block_len = self.addOption(
            G.tr('settings.grammar_max_block_len'),
            self.L_grammar,
            QSpinBox()
        )
        self.grammar_max_block_len.setRange(1, 20000)
        self.grammar_max_block_len.valueChanged.connect(partial(self.updateGlobalSettings, 'grammar_max_block_len'))

        self.grammar_use_document_lang = QCheckBox()
        self.grammar_use_document_lang.setText(G.tr('settings.grammar_use_document_lang'))
        self.L_grammar.addLayout(LineLayout(None, self.grammar_use_document_lang))
        self.grammar_use_document_lang.clicked.connect(
            partial(self.updateGlobalSettings, 'grammar_use_document_lang')
        )

        self.grammar_doc_detect_delay_ms_label, self.grammar_doc_detect_delay_ms = self.addOption(
            G.tr('settings.grammar_doc_detect_delay_ms'),
            self.L_grammar,
            QSpinBox()
        )
        self.grammar_doc_detect_delay_ms.setRange(0, 5000)
        self.grammar_doc_detect_delay_ms.valueChanged.connect(
            partial(self.updateGlobalSettings, 'grammar_doc_detect_delay_ms')
        )

        self.grammar_doc_detect_min_len_label, self.grammar_doc_detect_min_len = self.addOption(
            G.tr('settings.grammar_doc_detect_min_len'),
            self.L_grammar,
            QSpinBox()
        )
        self.grammar_doc_detect_min_len.setRange(0, 10000)
        self.grammar_doc_detect_min_len.valueChanged.connect(
            partial(self.updateGlobalSettings, 'grammar_doc_detect_min_len')
        )

        self.grammar_doc_detect_max_len_label, self.grammar_doc_detect_max_len = self.addOption(
            G.tr('settings.grammar_doc_detect_max_len'),
            self.L_grammar,
            QSpinBox()
        )
        self.grammar_doc_detect_max_len.setRange(0, 20000)
        self.grammar_doc_detect_max_len.valueChanged.connect(
            partial(self.updateGlobalSettings, 'grammar_doc_detect_max_len')
        )

        self.L_global.addWidget(self.G_grammar)

        # self.atom_server

        # TAHSIN SETTINGS
        self.G_tahsin = QGroupBox(G.tr('settings.group_tahsin'))
        self.L_tahsin = QVBoxLayout()
        self.L_tahsin.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.L_tahsin.setSpacing(0)
        self.L_tahsin.setContentsMargins(2, 2, 2, 2)
        self.G_tahsin.setLayout(self.L_tahsin)

        self.G_tahsin_general = QGroupBox(G.tr('settings.tahsin_general'))
        self.L_tahsin_general = QVBoxLayout()
        self.L_tahsin_general.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.L_tahsin_general.setSpacing(0)
        self.L_tahsin_general.setContentsMargins(2, 2, 2, 2)
        self.G_tahsin_general.setLayout(self.L_tahsin_general)

        self.tahsin_host_label, self.tahsin_host = self.addOption(
            G.tr('settings.tahsin_host'),
            self.L_tahsin_general,
            QLineEdit()
        )
        self.tahsin_host.editingFinished.connect(
            partial(self.updateTahsinSettingsFromWidget, 'General', 'host', self.tahsin_host)
        )

        self.tahsin_port_label, self.tahsin_port = self.addOption(
            G.tr('settings.tahsin_port'),
            self.L_tahsin_general,
            QSpinBox()
        )
        self.tahsin_port.setRange(1, 65535)
        self.tahsin_port.valueChanged.connect(partial(self.updateTahsinSettings, 'General', 'port'))

        self.tahsin_auto_correct_label, self.tahsin_auto_correct = self.addOption(
            G.tr('settings.tahsin_auto_correct'),
            self.L_tahsin_general,
            QCheckBox()
        )
        self.tahsin_auto_correct.clicked.connect(partial(self.updateTahsinSettings, 'General', 'auto_correct'))

        self.tahsin_temperature_inc_label, self.tahsin_temperature_inc = self.addOption(
            G.tr('settings.tahsin_temperature_inc'),
            self.L_tahsin_general,
            QDoubleSpinBox()
        )
        self.tahsin_temperature_inc.setDecimals(2)
        self.tahsin_temperature_inc.setRange(0.0, 5.0)
        self.tahsin_temperature_inc.setSingleStep(0.05)
        self.tahsin_temperature_inc.valueChanged.connect(
            partial(self.updateTahsinSettings, 'General', 'temperature_inc')
        )

        self.G_tahsin_llm = QGroupBox(G.tr('settings.tahsin_llm'))
        self.L_tahsin_llm = QVBoxLayout()
        self.L_tahsin_llm.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.L_tahsin_llm.setSpacing(0)
        self.L_tahsin_llm.setContentsMargins(2, 2, 2, 2)
        self.G_tahsin_llm.setLayout(self.L_tahsin_llm)

        self.tahsin_model_label, self.tahsin_model = self.addOption(
            G.tr('settings.tahsin_model'),
            self.L_tahsin_llm,
            QLineEdit()
        )
        self.tahsin_model.editingFinished.connect(
            partial(self.updateTahsinSettingsFromWidget, 'LLM', 'model', self.tahsin_model)
        )

        self.tahsin_system_label, self.tahsin_system = self.addOption(
            G.tr('settings.tahsin_system'),
            self.L_tahsin_llm,
            QLineEdit()
        )
        self.tahsin_system.editingFinished.connect(
            partial(self.updateTahsinSettingsFromWidget, 'LLM', 'system', self.tahsin_system)
        )

        self.tahsin_temperature_label, self.tahsin_temperature = self.addOption(
            G.tr('settings.tahsin_temperature'),
            self.L_tahsin_llm,
            QDoubleSpinBox()
        )
        self.tahsin_temperature.setDecimals(2)
        self.tahsin_temperature.setRange(0.0, 5.0)
        self.tahsin_temperature.setSingleStep(0.05)
        self.tahsin_temperature.valueChanged.connect(
            partial(self.updateTahsinSettings, 'LLM', 'temperature')
        )

        self.tahsin_use_previous_label, self.tahsin_use_previous = self.addOption(
            G.tr('settings.tahsin_use_previous'),
            self.L_tahsin_llm,
            QCheckBox()
        )
        self.tahsin_use_previous.clicked.connect(partial(self.updateTahsinSettings, 'LLM', 'use_previous'))

        self.G_tahsin_ollama = QGroupBox(G.tr('settings.tahsin_ollama'))
        self.L_tahsin_ollama = QVBoxLayout()
        self.L_tahsin_ollama.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.L_tahsin_ollama.setSpacing(0)
        self.L_tahsin_ollama.setContentsMargins(2, 2, 2, 2)
        self.G_tahsin_ollama.setLayout(self.L_tahsin_ollama)

        self.tahsin_mirostat_label, self.tahsin_mirostat = self.addOption(
            G.tr('settings.tahsin_mirostat'),
            self.L_tahsin_ollama,
            QSpinBox()
        )
        self.tahsin_mirostat.setRange(0, 2)
        self.tahsin_mirostat.valueChanged.connect(partial(self.updateTahsinSettings, 'OLLAMA_PARAMS', 'mirostat'))

        self.tahsin_num_ctx_label, self.tahsin_num_ctx = self.addOption(
            G.tr('settings.tahsin_num_ctx'),
            self.L_tahsin_ollama,
            QSpinBox()
        )
        self.tahsin_num_ctx.setRange(128, 65536)
        self.tahsin_num_ctx.setSingleStep(128)
        self.tahsin_num_ctx.valueChanged.connect(partial(self.updateTahsinSettings, 'OLLAMA_PARAMS', 'num_ctx'))

        self.L_tahsin.addWidget(self.G_tahsin_general)
        self.L_tahsin.addWidget(self.G_tahsin_llm)
        self.L_tahsin.addWidget(self.G_tahsin_ollama)

        # SPECIAL STYLES SETTINGS
        self.G_special_styles = QGroupBox(G.tr('settings.group_special_styles'))
        self.L_special_styles = QVBoxLayout()
        self.L_special_styles.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.L_special_styles.setSpacing(6)
        self.L_special_styles.setContentsMargins(2, 2, 2, 2)
        self.G_special_styles.setLayout(self.L_special_styles)

        self.special_styles_help = QLabel(G.tr('settings.special_styles_help'))
        self.special_styles_help.setWordWrap(True)
        self.L_special_styles.addWidget(self.special_styles_help)

        self.special_styles_header = QWidget()
        self.L_special_styles_header = QHBoxLayout()
        self.L_special_styles_header.setContentsMargins(0, 0, 0, 0)
        self.L_special_styles_header.setSpacing(6)
        self.special_styles_header.setLayout(self.L_special_styles_header)
        self.special_styles_header_labels = {
            'name': QLabel(G.tr('settings.special_styles_name')),
            'shortcut': QLabel(G.tr('settings.special_styles_shortcut')),
            'action': QLabel(G.tr('settings.special_styles_action')),
            'toggle': QLabel(G.tr('settings.special_styles_toggle')),
            'color': QLabel(G.tr('settings.special_styles_color')),
            'html': QLabel(G.tr('settings.special_styles_html')),
            'smart_space': QLabel(G.tr('settings.special_styles_smart_space')),
            'remove': QLabel(''),
        }
        for key in ('name', 'shortcut', 'action', 'toggle', 'color', 'html', 'smart_space', 'remove'):
            self.L_special_styles_header.addWidget(self.special_styles_header_labels[key])
        self.L_special_styles.addWidget(self.special_styles_header)

        self.special_styles_rows = []
        self.special_styles_rows_widget = QWidget()
        self.L_special_styles_rows = QVBoxLayout()
        self.L_special_styles_rows.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.L_special_styles_rows.setSpacing(4)
        self.L_special_styles_rows.setContentsMargins(0, 0, 0, 0)
        self.special_styles_rows_widget.setLayout(self.L_special_styles_rows)
        self.L_special_styles.addWidget(self.special_styles_rows_widget)

        self.special_styles_add = QPushButton(G.tr('settings.special_styles_add'))
        self.special_styles_add.clicked.connect(self.addSpecialStyleRow)
        self.special_styles_apply = QPushButton(G.tr('settings.special_styles_apply'))
        self.special_styles_apply.clicked.connect(self.updateSpecialStyles)
        self.L_special_styles.addLayout(LineLayout(None, self.special_styles_add, self.special_styles_apply))

        # SHORTCUTS SETTINGS
        self.G_shortcuts = QGroupBox(G.tr('settings.group_shortcuts'))
        self.L_shortcuts = QVBoxLayout()
        self.L_shortcuts.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.L_shortcuts.setSpacing(4)
        self.L_shortcuts.setContentsMargins(2, 2, 2, 2)
        self.G_shortcuts.setLayout(self.L_shortcuts)

        self.shortcut_labels = {}
        self.shortcut_edits = {}
        for name in G.SHORTCUT.keys():
            label = QLabel(G.tr(f'shortcut.{name}'))
            edit = QKeySequenceEdit()
            edit.setClearButtonEnabled(True)
            edit.keySequenceChanged.connect(partial(self.updateShortcutSetting, name))
            self.L_shortcuts.addLayout(LineLayout(None, label, edit))
            self.shortcut_labels[name] = label
            self.shortcut_edits[name] = edit

        # LOCAL SETTINGS
        self.G_local = QGroupBox(G.tr('settings.group_local'))
        self.L_local = QVBoxLayout()
        self.L_local.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.L_local.setSpacing(0)
        self.L_local.setContentsMargins(2, 2, 2, 2)
        self.G_local.setLayout(self.L_local)

        self.connected_box = self.addLocalOption('connected', G.tr('settings.connected'))
        self.audio_map = self.addLocalOption('audio_map', G.tr('settings.audio_map'))
        self.viewer_external_box = self.addLocalOption('viewer_external', G.tr('settings.viewer_external'))
        self.viewer_invert_box = self.addLocalOption('viewer_invert', G.tr('settings.viewer_invert'))

        self.tabs = QTabWidget()
        self.tab_global = self.tabs.addTab(self.G_global, G.tr('settings.group_global'))
        self.tab_tahsin = self.tabs.addTab(self.G_tahsin, G.tr('settings.group_tahsin'))
        self.tab_special_styles = self.tabs.addTab(self.G_special_styles, G.tr('settings.group_special_styles'))
        self.tab_shortcuts = self.tabs.addTab(self.G_shortcuts, G.tr('settings.group_shortcuts'))
        self.tab_local = self.tabs.addTab(self.G_local, G.tr('settings.group_local'))

        L_main.addWidget(self.tabs)
        self.setLayout(layout)

        self.applyLang()

    @staticmethod
    def addOption(nice_name: str, layout: QVBoxLayout, *objs):
        """
        Create a labeled option row and add it to a layout.

        Args:
            nice_name: User-facing label text.
            layout: Parent layout to append to.
            *objs: Widgets to place on the row.

        Returns:
            Tuple of (label, *objs) for convenient unpacking.
        """
        label = QLabel(nice_name)
        layout.addLayout(LineLayout(None, label, *objs))
        return (label, *objs)

    def addLocalOption(self, name: str, nice_name: str):
        """
        Create a local (document) boolean option bound to settings.

        Args:
            name: Local setting key.
            nice_name: User-facing label text.
        """
        checkbox = QCheckBox()
        checkbox.setText(nice_name)
        self.L_local.addLayout(LineLayout(None, checkbox))
        checkbox.clicked.connect(partial(self.updateLocalSettings, name))
        return checkbox

    def addGlobalOption(self, name: str, nice_name: str):
        """
        Create a global boolean option bound to settings.

        Args:
            name: Global setting key.
            nice_name: User-facing label text.
        """
        checkbox = QCheckBox()
        checkbox.setText(nice_name)
        self.L_global.addLayout(LineLayout(None, checkbox))
        checkbox.clicked.connect(partial(self.updateGlobalSettings, name))
        return checkbox

    def applyLang(self):
        """Apply the current translation strings to all labels."""
        self.G_global.setTitle(G.tr('settings.group_global'))
        self.G_local.setTitle(G.tr('settings.group_local'))
        self.G_special_styles.setTitle(G.tr('settings.group_special_styles'))
        self.G_shortcuts.setTitle(G.tr('settings.group_shortcuts'))
        self.tabs.setTabText(self.tab_global, G.tr('settings.group_global'))
        self.tabs.setTabText(self.tab_tahsin, G.tr('settings.group_tahsin'))
        self.tabs.setTabText(self.tab_special_styles, G.tr('settings.group_special_styles'))
        self.tabs.setTabText(self.tab_shortcuts, G.tr('settings.group_shortcuts'))
        self.tabs.setTabText(self.tab_local, G.tr('settings.group_local'))

        self.lang_label.setText(G.tr('settings.language'))
        self.theme_label.setText(G.tr('settings.theme'))
        self.minimum_word_length_label.setText(G.tr('settings.minimum_word_length'))
        self.arabic_font_family_label.setText(G.tr('settings.arabic_font_family'))
        self.latin_font_family_label.setText(G.tr('settings.latin_font_family'))
        self.toolbar_size_label.setText(G.tr('settings.toolbar_size'))
        self.text_toolbar_size_label.setText(G.tr('settings.text_toolbar_size'))
        self.audio_record_path_label.setText(G.tr('settings.audio_record_path'))
        self.audio_devices_label.setText(G.tr('settings.audio_input_devices'))
        self.audio_sample_rate_label.setText(G.tr('settings.audio_sample_rate'))
        self.verbose_level_label.setText(G.tr('settings.verbose_level'))

        self.update_default_path_box.setText(G.tr('settings.update_default_path'))
        self.toolbar.setText(G.tr('settings.toolbar'))
        self.text_toolbar.setText(G.tr('settings.text_toolbar'))
        self.auto_load_box.setText(G.tr('settings.auto_load'))
        self.check_grammar_box.setText(G.tr('settings.check_grammar'))
        self.check_fast_typing_box.setText(G.tr('settings.check_fast_typing'))
        self.G_grammar.setTitle(G.tr('settings.group_grammar'))
        self.grammar_provider_label.setText(G.tr('settings.grammar_provider'))
        self.grammar_provider.setItemText(0, G.tr('settings.grammar_provider.languagetool'))
        self.grammar_autostart.setText(G.tr('settings.grammar_autostart'))
        self.grammar_server_host_label.setText(G.tr('settings.grammar_server_host'))
        self.grammar_server_port_label.setText(G.tr('settings.grammar_server_port'))
        self.languagetool_home_label.setText(G.tr('settings.languagetool_home'))
        self.grammar_http_timeout_label.setText(G.tr('settings.grammar_http_timeout'))
        self.grammar_ignored_rules_label.setText(G.tr('settings.grammar_ignored_rules'))
        self.grammar_highlight_major_label.setText(G.tr('settings.grammar_highlight_major'))
        self.grammar_highlight_minor_label.setText(G.tr('settings.grammar_highlight_minor'))
        self.grammar_highlight_info_label.setText(G.tr('settings.grammar_highlight_info'))
        self.grammar_underline_weight_label.setText(G.tr('settings.grammar_underline_weight'))
        self.grammar_min_block_len_label.setText(G.tr('settings.grammar_min_block_len'))
        self.grammar_max_block_len_label.setText(G.tr('settings.grammar_max_block_len'))
        self.grammar_use_document_lang.setText(G.tr('settings.grammar_use_document_lang'))
        self.grammar_doc_detect_delay_ms_label.setText(G.tr('settings.grammar_doc_detect_delay_ms'))
        self.grammar_doc_detect_min_len_label.setText(G.tr('settings.grammar_doc_detect_min_len'))
        self.grammar_doc_detect_max_len_label.setText(G.tr('settings.grammar_doc_detect_max_len'))

        self.G_tahsin.setTitle(G.tr('settings.group_tahsin'))
        self.G_tahsin_general.setTitle(G.tr('settings.tahsin_general'))
        self.G_tahsin_llm.setTitle(G.tr('settings.tahsin_llm'))
        self.G_tahsin_ollama.setTitle(G.tr('settings.tahsin_ollama'))
        self.tahsin_host_label.setText(G.tr('settings.tahsin_host'))
        self.tahsin_port_label.setText(G.tr('settings.tahsin_port'))
        self.tahsin_auto_correct_label.setText(G.tr('settings.tahsin_auto_correct'))
        self.tahsin_temperature_inc_label.setText(G.tr('settings.tahsin_temperature_inc'))
        self.tahsin_model_label.setText(G.tr('settings.tahsin_model'))
        self.tahsin_system_label.setText(G.tr('settings.tahsin_system'))
        self.tahsin_temperature_label.setText(G.tr('settings.tahsin_temperature'))
        self.tahsin_use_previous_label.setText(G.tr('settings.tahsin_use_previous'))
        self.tahsin_mirostat_label.setText(G.tr('settings.tahsin_mirostat'))
        self.tahsin_num_ctx_label.setText(G.tr('settings.tahsin_num_ctx'))

        self.connected_box.setText(G.tr('settings.connected'))
        self.audio_map.setText(G.tr('settings.audio_map'))
        self.viewer_external_box.setText(G.tr('settings.viewer_external'))
        self.viewer_invert_box.setText(G.tr('settings.viewer_invert'))
        self.special_styles_help.setText(G.tr('settings.special_styles_help'))
        self.special_styles_apply.setText(G.tr('settings.special_styles_apply'))
        self.special_styles_add.setText(G.tr('settings.special_styles_add'))
        self.special_styles_header_labels['name'].setText(G.tr('settings.special_styles_name'))
        self.special_styles_header_labels['shortcut'].setText(G.tr('settings.special_styles_shortcut'))
        self.special_styles_header_labels['action'].setText(G.tr('settings.special_styles_action'))
        self.special_styles_header_labels['toggle'].setText(G.tr('settings.special_styles_toggle'))
        self.special_styles_header_labels['color'].setText(G.tr('settings.special_styles_color'))
        self.special_styles_header_labels['html'].setText(G.tr('settings.special_styles_html'))
        self.special_styles_header_labels['smart_space'].setText(G.tr('settings.special_styles_smart_space'))
        for row in self.special_styles_rows:
            self._applySpecialStyleRowTexts(row)
        for name, label in self.shortcut_labels.items():
            label.setText(G.tr(f'shortcut.{name}'))

    def updateSpecialStyles(self):
        """
        Persist special style shortcuts from the table editor.
        """
        data = self.serializeSpecialStyles()
        if not self._validateSpecialStyles(data):
            return
        S.GLOBAL.special_styles = data
        S.GLOBAL.saveSetting('special_styles')
        if self._win is not None:
            self._win.buildMenuBar()
        self.loadSpecialStyles()

    def _validateSpecialStyles(self, data: list) -> bool:
        static_shortcuts = {}
        for name, action in G.SHORTCUT.items():
            seqs = action.shortcuts() or []
            if not seqs:
                seq = action.shortcut()
                if not seq.isEmpty():
                    seqs = [seq]
            for seq in seqs:
                if not seq.isEmpty():
                    key = seq.toString()
                    static_shortcuts.setdefault(key, []).append(name)

        seen = {}
        duplicate_shortcuts = set()
        for item in data:
            shortcut = item.get('shortcut')
            if not shortcut:
                continue
            if shortcut in seen:
                duplicate_shortcuts.add(shortcut)
            else:
                seen[shortcut] = item

        app_conflicts = set(seen.keys()) & set(static_shortcuts.keys())
        if not duplicate_shortcuts and not app_conflicts:
            return True

        lines = []
        for shortcut in sorted(duplicate_shortcuts):
            lines.append(f"- {shortcut} ({G.tr('dialogs.settings.special_styles_conflict_special')})")
        for shortcut in sorted(app_conflicts):
            names = ", ".join(static_shortcuts.get(shortcut, []))
            suffix = G.tr('dialogs.settings.special_styles_conflict_app')
            if names:
                suffix = f"{suffix}: {names}"
            lines.append(f"- {shortcut} ({suffix})")

        details = "\n".join(lines)
        QMessageBox.critical(
            None,
            G.tr('dialogs.settings.special_styles_conflict_title'),
            G.tr('dialogs.settings.special_styles_conflict_body', details=details),
            defaultButton=QMessageBox.StandardButton.Ok
        )
        return False

    def _applySpecialStyleRowTexts(self, row):
        row['action'].setItemText(0, G.tr('settings.special_styles_action_style'))
        row['action'].setItemText(1, G.tr('settings.special_styles_action_insert_html'))
        row['toggle'].setItemText(0, G.tr('settings.special_styles_toggle_bold'))
        row['toggle'].setItemText(1, G.tr('settings.special_styles_toggle_italic'))
        row['toggle'].setItemText(2, G.tr('settings.special_styles_toggle_underline'))
        row['remove'].setText(G.tr('settings.special_styles_remove'))
        row['name'].setPlaceholderText(G.tr('settings.special_styles_name_placeholder'))
        row['color'].setPlaceholderText(G.tr('settings.special_styles_color_placeholder'))
        row['html'].setPlaceholderText(G.tr('settings.special_styles_html_placeholder'))

    def _updateSpecialStyleRowVisibility(self, row):
        is_style = row['action'].currentIndex() == 0
        row['toggle'].setVisible(is_style)
        row['color'].setVisible(is_style)
        row['html'].setVisible(not is_style)
        row['smart_space'].setVisible(not is_style)

    def addSpecialStyleRow(self, data=None):
        row_widget = QWidget()
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        row_widget.setLayout(layout)

        name = QLineEdit()
        name.setPlaceholderText(G.tr('settings.special_styles_name_placeholder'))
        shortcut = QKeySequenceEdit()
        shortcut.setClearButtonEnabled(True)
        action = QComboBox()
        action.addItems([
            G.tr('settings.special_styles_action_style'),
            G.tr('settings.special_styles_action_insert_html'),
        ])
        toggle = QComboBox()
        toggle.addItems([
            G.tr('settings.special_styles_toggle_bold'),
            G.tr('settings.special_styles_toggle_italic'),
            G.tr('settings.special_styles_toggle_underline'),
        ])
        color = QLineEdit()
        color.setPlaceholderText(G.tr('settings.special_styles_color_placeholder'))
        html = QLineEdit()
        html.setPlaceholderText(G.tr('settings.special_styles_html_placeholder'))
        smart_space = QCheckBox()
        remove = QPushButton(G.tr('settings.special_styles_remove'))
        remove.setFixedWidth(70)

        layout.addWidget(name, 1)
        layout.addWidget(shortcut, 1)
        layout.addWidget(action, 1)
        layout.addWidget(toggle, 1)
        layout.addWidget(color, 1)
        layout.addWidget(html, 2)
        layout.addWidget(smart_space, 0)
        layout.addWidget(remove, 0)

        row = {
            'widget': row_widget,
            'layout': layout,
            'name': name,
            'shortcut': shortcut,
            'action': action,
            'toggle': toggle,
            'color': color,
            'html': html,
            'smart_space': smart_space,
            'remove': remove,
        }
        self.special_styles_rows.append(row)
        self.L_special_styles_rows.addWidget(row_widget)

        def _remove_row():
            self.special_styles_rows.remove(row)
            row_widget.setParent(None)
            row_widget.deleteLater()

        remove.clicked.connect(_remove_row)
        action.currentIndexChanged.connect(lambda *_args: self._updateSpecialStyleRowVisibility(row))

        if isinstance(data, dict):
            name.setText(str(data.get('name', '')))
            shortcut.setKeySequence(QKeySequence(str(data.get('shortcut', ''))))
            action_value = str(data.get('action', 'style')).lower()
            action.setCurrentIndex(0 if action_value == 'style' else 1)
            toggle_value = str(data.get('toggle', 'bold')).lower()
            if toggle_value == 'italic':
                toggle.setCurrentIndex(1)
            elif toggle_value == 'underline':
                toggle.setCurrentIndex(2)
            else:
                toggle.setCurrentIndex(0)
            color.setText(str(data.get('color', '')))
            html.setText(str(data.get('html', '')))
            smart_space.setChecked(bool(data.get('smart_space', False)))

        self._updateSpecialStyleRowVisibility(row)
        return row

    def clearSpecialStyleRows(self):
        for row in list(self.special_styles_rows):
            row['widget'].setParent(None)
            row['widget'].deleteLater()
        self.special_styles_rows = []

    def loadSpecialStyles(self):
        self.clearSpecialStyleRows()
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
        if not data:
            self.addSpecialStyleRow()
            return
        for item in data:
            if isinstance(item, dict):
                self.addSpecialStyleRow(item)

    def serializeSpecialStyles(self) -> list:
        result = []
        for row in self.special_styles_rows:
            shortcut = row['shortcut'].keySequence().toString()
            if not shortcut:
                continue
            item = {
                'shortcut': shortcut,
            }
            name = row['name'].text().strip()
            if name:
                item['name'] = name
            if row['action'].currentIndex() == 0:
                item['action'] = 'style'
                toggle_idx = row['toggle'].currentIndex()
                item['toggle'] = ['bold', 'italic', 'underline'][toggle_idx]
                color = row['color'].text().strip()
                if color:
                    item['color'] = color
            else:
                item['action'] = 'insert_html'
                html_val = row['html'].text()
                if not html_val:
                    continue
                item['html'] = html_val
                if row['smart_space'].isChecked():
                    item['smart_space'] = True
            result.append(item)
        return result

    def updateLocalSettings(self, domain, state):
        """
        Apply a document-level setting change and update the UI.

        Args:
            domain: Local setting key to update.
            state: New value (bool or int depending on control).
        """
        # Normalize boolean values to int when coming from Qt widgets.
        if isinstance(state, bool):
            state = int(state)

        # Prevent enabling PDF-dependent settings when no reference is linked.
        if state and not S.LOCAL.PDF:
            QMessageBox.critical(
                None,
                G.tr('dialogs.settings.no_reference_title'),
                G.tr('dialogs.settings.no_reference_body'),
            )
            return

        # Switch connected mode (PDF-linked editing) and refresh views.
        if domain == 'connected':
            S.LOCAL.connected = state
            if state:
                self._win.changePage(S.LOCAL.page)

            elif not state:
                self._win.typer.document().setHtml(S.LOCAL.BOOK[0].content)
                tc = self._win.typer.textCursor()
                tc.setPosition(S.LOCAL.BOOK[0].cursor)
                self._win.typer.setTextCursor(tc)
                self._win.typer.ensureCursorVisible()

        # Toggle external viewer dock behavior.
        elif domain == 'viewer_external':
            S.LOCAL.viewer_external = state
            self._win.dockViewer(not state)

        # Enable or disable the audio map overlay.
        elif domain == 'audio_map':
            S.LOCAL.W_lineGraph = state
            if state:
                self._win.typer.enableAudioMap()
            else:
                self._win.typer.disableAudioMap()

        # Toggle inverted viewer palette.
        elif domain == 'viewer_invert':
            S.LOCAL.viewer_invert = state
            self._win.viewer.redrawPixmap(self._win.viewer.current_page)

        # Persist the updated local setting.
        S.LOCAL.saveSetting(domain)

    def updateGlobalSettings(self, domain, state):
        """
        Apply a global setting change and update dependent UI elements.

        Args:
            domain: Global setting key to update.
            state: New value (bool/int/string depending on control).
        """
        # Update logging verbosity and logger level.
        if domain == 'verbose_level':
            G.__debug_level__ = self.verbose_eq[state]
            G.logger.setLevel(self.verbose_eq[state])
            S.GLOBAL.verbose_level = self.verbose_eq[state]

        # Switch application theme and let UI refresh accordingly.
        elif domain == 'theme':
            S.GLOBAL.setTheme(self.theme.itemText(state))

        # Update localization and refresh all translated labels.
        elif domain == 'lang':
            if 0 <= state < len(self.lang_keys):
                S.GLOBAL.setLang(self.lang_keys[state])
                self.applyLang()
                self._win.refreshUI()

        # Toggle whether the default path updates after file operations.
        elif domain == 'update_default_path':
            S.GLOBAL.update_default_path = state

        # Toggle automatic project loading at startup.
        elif domain == 'auto_load':
            S.GLOBAL.auto_load = state

        # Update minimum word length used by dictionaries and analyzers.
        elif domain == 'minimum_word_length':
            # S.LOCAL.DICT.save()
            S.GLOBAL.minimum_word_length = state
            # S.LOCAL.DICT = S.LOCAL.Dict(S.LOCAL.db, S.LOCAL.cursor)

        # Update Arabic font family and refresh UI.
        elif domain == 'arabic_font_family':
            S.GLOBAL.arabic_font_family = self.arabic_font_family.itemText(state)
            self._win.refreshUI()

        # Update Latin font family and refresh UI.
        elif domain == 'latin_font_family':
            S.GLOBAL.latin_font_family = self.latin_font_family.itemText(state)
            self._win.refreshUI()

        # Apply toolbar icon size.
        elif domain == 'toolbar_size':
            S.GLOBAL.toolbar_size = int(state)
            self._win.toolbar.applySize(S.GLOBAL.toolbar_size)

        # Apply text toolbar icon size.
        elif domain == 'text_toolbar_size':
            S.GLOBAL.text_toolbar_size = int(state)
            self._win.text_toolbar.applySize(S.GLOBAL.text_toolbar_size)

        # Toggle main toolbar visibility.
        elif domain == 'toolbar':
            S.GLOBAL.toolbar = state
            self._win.toolbar.setVisible(state)

        # Toggle text toolbar visibility.
        elif domain == 'text_toolbar':
            S.GLOBAL.text_toolbar = state
            self._win.text_toolbar.setVisible(state)

        # Update the selected audio input device.
        elif domain == 'audio_input_device':
            S.GLOBAL.audio_input_device = self.audio_devices.itemText(state)

        # Update the sample rate, with device capability validation.
        elif domain == 'audio_sample_rate':
            sample_rate = int(self.audio_sample_rate.itemText(state))
            # Guard against device limits to avoid invalid capture settings.
            device = G.audio_input_devices.get(S.GLOBAL.audio_input_device)
            if device is not None and sample_rate > device['sample']:
                QMessageBox.critical(
                    None,
                    G.tr('dialogs.settings.sample_rate_title'),
                    G.tr(
                        'dialogs.settings.sample_rate_body',
                        sample_rate=sample_rate,
                        device=S.GLOBAL.audio_input_device
                    ),
                    defaultButton=QMessageBox.StandardButton.Ok
                )
                sample_rate = 16000

            S.GLOBAL.audio_sample_rate = sample_rate

        # Let user choose the audio recording folder.
        elif domain == 'audio_record_path':
            dialog = QFileDialog(None, G.tr('dialogs.settings.audio_record_path_title'), S.GLOBAL.audio_record_path)

            # we define some defaults settings used by all our file dialogs
            dialog.setFileMode(QFileDialog.FileMode.DirectoryOnly)
            dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen)

            if dialog.exec() == QFileDialog.Accepted:
                S.GLOBAL.setAudioRecordPath(dialog.selectedFiles()[0])
                self.audio_record_path.setText(S.GLOBAL.audio_record_path)

        # Grammar provider selection.
        elif domain == 'grammar_provider':
            if 0 <= state < len(self.grammar_provider_keys):
                S.GLOBAL.grammar_provider = self.grammar_provider_keys[state]

        # Grammar server host.
        elif domain == 'grammar_server_host':
            S.GLOBAL.grammar_server_host = self.grammar_server_host.text().strip()

        # Grammar server port.
        elif domain == 'grammar_server_port':
            S.GLOBAL.grammar_server_port = int(state)

        # Grammar server autostart.
        elif domain == 'grammar_autostart':
            S.GLOBAL.grammar_autostart = state

        # LanguageTool install directory.
        elif domain == 'languagetool_home':
            if isinstance(state, str) and state.strip():
                S.GLOBAL.languagetool_home = state.strip()
                self.languagetool_home.setText(S.GLOBAL.languagetool_home)
            else:
                dialog = QFileDialog(None, G.tr('dialogs.settings.languagetool_home_title'), S.GLOBAL.languagetool_home)
                dialog.setFileMode(QFileDialog.FileMode.DirectoryOnly)
                dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptOpen)
                if dialog.exec() == QFileDialog.Accepted:
                    S.GLOBAL.languagetool_home = dialog.selectedFiles()[0]
                    self.languagetool_home.setText(S.GLOBAL.languagetool_home)

        # Grammar HTTP timeout.
        elif domain == 'grammar_http_timeout':
            S.GLOBAL.grammar_http_timeout = float(state)

        # Grammar ignored rules list.
        elif domain == 'grammar_ignored_rules':
            S.GLOBAL.grammar_ignored_rules = str(state)

        # Grammar highlight colors.
        elif domain == 'grammar_highlight_major':
            S.GLOBAL.grammar_highlight_major = str(state)

        elif domain == 'grammar_highlight_minor':
            S.GLOBAL.grammar_highlight_minor = str(state)

        elif domain == 'grammar_highlight_info':
            S.GLOBAL.grammar_highlight_info = str(state)

        # Grammar underline weight.
        elif domain == 'grammar_underline_weight':
            S.GLOBAL.grammar_underline_weight = float(state)

        # Grammar block length limits.
        elif domain == 'grammar_min_block_len':
            S.GLOBAL.grammar_min_block_len = int(state)

        elif domain == 'grammar_max_block_len':
            S.GLOBAL.grammar_max_block_len = int(state)

        # Grammar language detection settings.
        elif domain == 'grammar_use_document_lang':
            S.GLOBAL.grammar_use_document_lang = state

        elif domain == 'grammar_doc_detect_delay_ms':
            S.GLOBAL.grammar_doc_detect_delay_ms = int(state)

        elif domain == 'grammar_doc_detect_min_len':
            S.GLOBAL.grammar_doc_detect_min_len = int(state)

        elif domain == 'grammar_doc_detect_max_len':
            S.GLOBAL.grammar_doc_detect_max_len = int(state)

        # Toggle fast-typing validation.
        elif domain == 'check_fast_typing':
            S.GLOBAL.check_fast_typing = state

        # Toggle grammar checking and (re)run analysis on current text.
        elif domain == 'check_grammar':
            S.GLOBAL.check_grammar = state
            if getattr(self._win.typer, "grammar_manager", None):
                self._win.typer.grammar_manager.on_document_edit()
            self._win.typer.W_syntaxHighlighter.rehighlight()
            self._win.typer.update()

        if domain in {
            'grammar_provider',
            'grammar_server_host',
            'grammar_server_port',
            'grammar_autostart',
            'languagetool_home',
            'grammar_http_timeout',
            'grammar_ignored_rules',
            'grammar_highlight_major',
            'grammar_highlight_minor',
            'grammar_highlight_info',
            'grammar_underline_weight',
            'grammar_min_block_len',
            'grammar_max_block_len',
            'grammar_use_document_lang',
            'grammar_doc_detect_delay_ms',
            'grammar_doc_detect_min_len',
            'grammar_doc_detect_max_len',
        } and getattr(self._win.typer, "grammar_manager", None):
            self._win.typer.grammar_manager.apply_settings()
            self._win.typer.W_syntaxHighlighter.applyGrammarStyles()
            self._win.typer.grammar_manager.on_document_edit()
            self._win.typer.W_syntaxHighlighter.rehighlight()

        # Persist global setting (verbose level handled explicitly).
        if domain == 'verbose_level':
            S.GLOBAL.saveSetting('verbose_level')
        else:
            S.GLOBAL.saveSetting(domain)

    def updateShortcutSetting(self, name: str, sequence: QKeySequence):
        """
        Update a shortcut mapping, apply it to the action, and persist to YAML.
        """
        if name not in G.SHORTCUT:
            return
        text = sequence.toString()
        G.SHORTCUT[name].update_shortcut(text)
        if not isinstance(S.GLOBAL.shortcuts, dict):
            S.GLOBAL.shortcuts = {}
        S.GLOBAL.shortcuts[name] = text
        S.GLOBAL.saveSetting('shortcuts')

    def saveTahsinSettings(self):
        """Persist Tahsin settings to the backing YAML config."""
        settings = S.GLOBAL._yaml_read()
        settings['tahsin'] = copy.deepcopy(S.GLOBAL.tahsin.sections)
        S.GLOBAL._yaml_write(settings)

    def updateTahsinSettings(self, section, key, value):
        """
        Update a Tahsin setting key and persist the change.

        Args:
            section: Settings section name (e.g., "General", "LLM").
            key: Setting key within the section.
            value: New value to store.
        """
        if section not in S.GLOBAL.tahsin.sections:
            S.GLOBAL.tahsin.sections[section] = {}
        S.GLOBAL.tahsin.sections[section][key] = value
        self.saveTahsinSettings()

    def updateTahsinSettingsFromWidget(self, section, key, widget):
        """
        Update a Tahsin setting using a widget's current text.

        Args:
            section: Settings section name.
            key: Setting key within the section.
            widget: Widget providing a `.text()` or `.toPlainText()` value.
        """
        if isinstance(widget, QLineEdit):
            value = widget.text()
        elif isinstance(widget, QTextEdit):
            value = widget.toPlainText()
        else:
            return
        self.updateTahsinSettings(section, key, value)

    @staticmethod
    def _is_ollama_installed() -> bool:
        if shutil.which("ollama"):
            return True

        local_appdata = os.environ.get("LOCALAPPDATA", "")
        program_files = os.environ.get("ProgramFiles", "")
        program_files_x86 = os.environ.get("ProgramFiles(x86)", "")

        candidates = [
            os.path.join(local_appdata, "Programs", "Ollama", "ollama.exe"),
            os.path.join(local_appdata, "Ollama", "ollama.exe"),
            os.path.join(program_files, "Ollama", "ollama.exe"),
            os.path.join(program_files_x86, "Ollama", "ollama.exe"),
        ]

        return any(path and os.path.isfile(path) for path in candidates)

    @staticmethod
    def _is_ollama_running() -> bool:
        try:
            result = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq ollama.exe"],
                capture_output=True,
                text=True,
                check=False
            )
        except (OSError, ValueError):
            return False

        output = (result.stdout or "").lower()
        return "ollama.exe" in output

    def updateTahsinAvailability(self):
        available = self._is_ollama_installed() and self._is_ollama_running()
        self.G_tahsin.setEnabled(available)
        self.tabs.setTabEnabled(self.tab_tahsin, available)

    def show(self):
        """Populate current settings values before showing the dialog."""
        self.updateTahsinAvailability()
        # Sync UI widgets with stored global values.
        if self.lang_keys and S.GLOBAL.lang in self.lang_keys:
            self.lang.setCurrentIndex(self.lang_keys.index(S.GLOBAL.lang))
        self.theme.setCurrentIndex(list(S.GLOBAL.themes.keys()).index(S.GLOBAL.theme))
        self.toolbar.setChecked(S.GLOBAL.toolbar)
        self.text_toolbar.setChecked(S.GLOBAL.text_toolbar)
        default_font = QApplication.font().family()
        for field, family in (
            (self.arabic_font_family, S.GLOBAL.arabic_font_family),
            (self.latin_font_family, S.GLOBAL.latin_font_family),
        ):
            index = field.findText(family)
            field.setCurrentIndex(index if index >= 0 else field.findText(default_font))
        self.toolbar_size.setValue(S.GLOBAL.toolbar_size)
        self.text_toolbar_size.setValue(S.GLOBAL.text_toolbar_size)
        self.audio_record_path.setText(S.GLOBAL.audio_record_path)
        self.audio_devices.setCurrentIndex(self.audio_devices.findText(S.GLOBAL.audio_input_device))
        self.audio_devices.setEnabled(bool(G.audio_input_devices_names))
        self.audio_sample_rate.setEnabled(bool(G.audio_input_devices_names))
        self.audio_sample_rate.setCurrentIndex(self.sample_rates.index(S.GLOBAL.audio_sample_rate))
        self.update_default_path_box.setChecked(S.GLOBAL.update_default_path)
        self.auto_load_box.setChecked(S.GLOBAL.auto_load)
        self.minimum_word_length.setValue(S.GLOBAL.minimum_word_length)
        self.check_grammar_box.setChecked(S.GLOBAL.check_grammar)
        self.check_fast_typing_box.setChecked(S.GLOBAL.check_fast_typing)
        if S.GLOBAL.grammar_provider in self.grammar_provider_keys:
            self.grammar_provider.setCurrentIndex(self.grammar_provider_keys.index(S.GLOBAL.grammar_provider))
        self.grammar_autostart.setChecked(S.GLOBAL.grammar_autostart)
        self.grammar_server_host.setText(str(S.GLOBAL.grammar_server_host))
        self.grammar_server_port.setValue(int(S.GLOBAL.grammar_server_port))
        self.languagetool_home.setText(str(S.GLOBAL.languagetool_home))
        self.grammar_http_timeout.setValue(float(S.GLOBAL.grammar_http_timeout))
        self.grammar_ignored_rules.setText(str(S.GLOBAL.grammar_ignored_rules))
        self.grammar_highlight_major.setText(str(S.GLOBAL.grammar_highlight_major))
        self.grammar_highlight_minor.setText(str(S.GLOBAL.grammar_highlight_minor))
        self.grammar_highlight_info.setText(str(S.GLOBAL.grammar_highlight_info))
        self.grammar_underline_weight.setValue(float(S.GLOBAL.grammar_underline_weight))
        self.grammar_min_block_len.setValue(int(S.GLOBAL.grammar_min_block_len))
        self.grammar_max_block_len.setValue(int(S.GLOBAL.grammar_max_block_len))
        self.grammar_use_document_lang.setChecked(bool(S.GLOBAL.grammar_use_document_lang))
        self.grammar_doc_detect_delay_ms.setValue(int(S.GLOBAL.grammar_doc_detect_delay_ms))
        self.grammar_doc_detect_min_len.setValue(int(S.GLOBAL.grammar_doc_detect_min_len))
        self.grammar_doc_detect_max_len.setValue(int(S.GLOBAL.grammar_doc_detect_max_len))

        # Populate Tahsin (LLM) configuration.
        self.tahsin_host.setText(str(S.GLOBAL.tahsin.General.get('host', '')))
        self.tahsin_port.setValue(int(S.GLOBAL.tahsin.General.get('port', 0)))
        self.tahsin_auto_correct.setChecked(bool(S.GLOBAL.tahsin.General.get('auto_correct', False)))
        self.tahsin_temperature_inc.setValue(float(S.GLOBAL.tahsin.General.get('temperature_inc', 0.0)))

        self.tahsin_model.setText(str(S.GLOBAL.tahsin.LLM.get('model', '')))
        self.tahsin_system.setText(str(S.GLOBAL.tahsin.LLM.get('system', '')))
        self.tahsin_temperature.setValue(float(S.GLOBAL.tahsin.LLM.get('temperature', 0.0)))
        self.tahsin_use_previous.setChecked(bool(S.GLOBAL.tahsin.LLM.get('use_previous', False)))

        # Populate OLLAMA parameter controls.
        self.tahsin_mirostat.setValue(int(S.GLOBAL.tahsin.OLLAMA_PARAMS.get('mirostat', 0)))
        self.tahsin_num_ctx.setValue(int(S.GLOBAL.tahsin.OLLAMA_PARAMS.get('num_ctx', 2048)))

        # Populate special styles editor.
        self.loadSpecialStyles()

        # Populate shortcuts.
        for name, edit in self.shortcut_edits.items():
            edit.blockSignals(True)
            edit.setKeySequence(QKeySequence(G.SHORTCUT[name].shortcut))
            edit.blockSignals(False)

        # Populate local (document) settings.
        self.audio_map.setChecked(S.LOCAL.audio_map)
        self.connected_box.setChecked(S.LOCAL.connected)
        self.connected_box.setEnabled(S.LOCAL.hasPDF())
        self.viewer_external_box.setChecked(S.LOCAL.viewer_external)
        self.viewer_external_box.setEnabled(S.LOCAL.hasPDF())

        super(Settings, self).show()


class Navigator(QDialog):
    """
    Summarize typed page ranges and allow quick navigation.

    The dialog scans the current book and builds contiguous blocks of
    non-empty pages, then provides buttons to jump to the start/end of
    each block.
    """
    color_sequence = ['CC99C9', '9EC1CF', '9EE09E', 'FDFD97', 'FEB144', 'FF6663']
    current_color = 0
    current_title = ''

    def __init__(self, parent):
        """
        Build the navigator UI.

        Args:
            parent: Main window owning the dialog.
        """
        super(Navigator, self).__init__(parent)

        # UI stuffs
        self.setFixedSize(550, 600)
        self.L_main = QVBoxLayout()
        self.L_main.setSpacing(0)
        self.setLayout(self.L_main)

        self.setWindowTitle(G.SHORTCUT['navigator'].hint)
        self.setWindowIcon(G.icon(G.SHORTCUT['navigator'].icon_name))

        self.WL_title = QLabel()
        self.WL_title.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum)
        self.WL_title.setFixedHeight(25)
        self.L_main.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.L_main.addWidget(self.WL_title, 1)

        self.propagateFont()

    def propagateFont(self):
        """Apply the application font to the dialog."""
        self.setFont(G.get_font())

    def evalCurrentColor(self, new_title=''):
        """
        Rotate through the color sequence when the title changes.

        Args:
            new_title: Section title used to decide color changes.
        """
        if new_title != self.current_title:
            self.current_color += 1
            self.current_title = new_title

        return self.color_sequence[self.current_color % len(self.color_sequence)]

    def addLine(self, start, end, start_title='', end_title=''):
        """
        Add a navigation row for a contiguous page block.

        Args:
            start: Start page number.
            end: End page number.
            start_title: Title/label for the start page.
            end_title: Title/label for the end page.
        """
        line = QHBoxLayout()
        line.setSpacing(0)
        line.setContentsMargins(0, 0, 0, 0)

        def goto_page(page):
            """Set the current page in the local state."""
            S.LOCAL.page = page

        # if page range is wider than 1
        if start != end:
            label = QLabel(G.tr('dialogs.navigator.page_range', start=start, end=end))

            # here we add to buttons, for beginning and end
            goto_start = QPushButton(G.tr('dialogs.navigator.start', title=start_title))
            goto_start.pressed.connect(partial(goto_page, start))
            goto_start.setStyleSheet(f"background:#{self.evalCurrentColor(start_title)};color:#222;")
            goto_end = QPushButton(G.tr('dialogs.navigator.end', title=end_title))
            goto_end.pressed.connect(partial(goto_page, end))
            goto_end.setStyleSheet(f"background:#{self.evalCurrentColor(end_title)};color:#222;")

            # ui stuff
            line.addWidget(label, 1)
            line.addWidget(goto_start, 0)
            line.addWidget(goto_end, 0)

        # if begin == end
        else:
            # then we just add one button to go to the corresponding page
            label = QLabel(G.tr('dialogs.navigator.single_page', page=start))
            goto = QPushButton(G.tr('dialogs.navigator.go_to', title=start_title))
            goto.pressed.connect(partial(goto_page, start))
            goto.setStyleSheet(f"background:#{self.evalCurrentColor(start_title)};color:#222;")

            # ui stuff
            line.addWidget(label, 1)
            line.addWidget(goto, 0)

        # adding the new line to the layout
        self.L_main.addLayout(line, 0)

    def buildMap(self):
        """
        Scan the book and build contiguous blocks of non-empty pages.
        """
        # abort if there is no page
        if not S.LOCAL.BOOK or not len(S.LOCAL.BOOK):
            return

        # Clear existing layouts (best-effort).
        # FIXME: QLabel artifacts
        # looping through all layout children
        for i in reversed(range(self.L_main.count())):
            try:
                self.L_main.itemAt(i).layout().setParent(None)

            except AttributeError:
                pass

        # Find surat headers to label blocks.
        header_matcher = re.compile(r'-state:(97|981|982);.*?ff;\">(.*?)<', re.MULTILINE)

        # Collect non-empty pages and their titles.
        pages = set()
        pages_title = {}

        # Use QTextDocument to extract visible text for empty-page detection.
        tmp_doc = QTextDocument()

        # for every page, we store to the temp doc
        for i in S.LOCAL.BOOK:
            tmp_doc.setHtml(S.LOCAL.BOOK[i].content)

            # Extract the last header in the page to use as a label.
            match_surat = header_matcher.findall(S.LOCAL.BOOK[i].content)

            # if ever we got one or more, adding the last in the page
            if match_surat:
                pages_title[i] = match_surat[-1][1]
            else:
                block = tmp_doc.firstBlock()
                while block.isValid():
                    if block.blockFormat().headingLevel() and block.text().strip():
                        pages_title[i] = block.text().strip()
                        break
                    block = block.next()

            # Consider a page "filled" if it has visible text.
            # TODO: improve empty page detection with the function in PDF library
            if tmp_doc.toPlainText().strip():
                pages.add(i)

        if not pages:
            return

        # Store contiguous blocks as [start, end, start_title, end_title].
        blocks = [[0, 0, '', '']]
        i = 0
        current_title = ''

        # Walk all page indices up to the last filled page.
        last_page = max(pages)
        while i <= last_page:

            # if page exists
            if i in pages:
                # and there is a surat in it
                if i in pages_title:
                    current_title = pages_title[i]

                # Start a new block when previous page was empty.
                if (i - 1) not in pages:
                    blocks[-1][0] = i
                    blocks[-1][2] = current_title

                # Extend the current block to this page.
                blocks[-1][1] = i
                blocks[-1][3] = current_title

            # Close a block when we hit an empty page.
            elif (i - 1) in pages:
                blocks.append([0, 0, '', ''])

            i += 1

        # Display a brief summary of the scan.
        self.WL_title.setText(G.tr('dialogs.navigator.summary', pages=len(pages), blocks=len(blocks)))

        # Expand the window height based on number of blocks.
        self.setFixedHeight(len(blocks) * 35 + 35)

        # Render each block row into the layout.
        for block in blocks:
            self.addLine(*block)

        self.setFixedSize(550, 38 * len(blocks) + 25)


class Exporter(QDialog):
    """
    Dialog to export the current document to PDF.

    Provides file selection, quality/zoom settings, range selection, and
    a live log of the export process.
    """
    def __init__(self, parent: QMainWindow):
        """
        Build the export dialog and wire exporter signals.

        Args:
            parent: Main window owning the dialog.
        """
        super(Exporter, self).__init__(parent)
        # getting an instance of the PDF Exporter
        self.PDF_exporter = PDF_Exporter()
        self.PDF_exporter.finished.connect(self.post_treatment)

        # the widget's settings, where we store book's datas, etc
        self.settings = {
            'previous_export': None
        }

        # UI stuffs
        self.setFixedSize(550, 620)
        self.L_main = QVBoxLayout()
        self.setContentsMargins(0, 0, 0, 0)
        self.setLayout(self.L_main)

        self.setWindowTitle(G.SHORTCUT['pdf'].hint)
        self.setWindowIcon(G.icon(G.SHORTCUT['pdf'].icon_name))

        self.WI_path = QLineEdit()
        if self.settings['previous_export']:
            self.WI_path.setText(self.settings['previous_export'])

        self.B_browse = QPushButton(G.tr('dialogs.common.browse'))
        self.B_browse.clicked.connect(self.pick_file)

        self.WC_quality = QCheckBox(G.tr('dialogs.exporter.high_quality'))

        self.W_zoomFactor = QDoubleSpinBox(minimum=0.5, value=1.1, maximum=4.0)

        self.W_header = QLineEdit()
        self.W_footer = QLineEdit()
        self.WC_pageNumbers = QCheckBox(G.tr('dialogs.exporter.show_page_numbers'))
        self.WC_pageNumbers.setChecked(True)

        self.WC_openAtFinish = QCheckBox(G.tr('dialogs.exporter.open_when_done'))
        self.WC_openAtFinish.setChecked(True)
        self.W_log = QPlainTextEdit()

        self.PDF_exporter.log.connect(self._append_log)

        self.W_pageModeAll = QRadioButton(G.tr('dialogs.exporter.page_mode_all'))
        self.W_pageModeRange = QRadioButton(G.tr('dialogs.exporter.page_mode_range'))
        self.W_pageModeList = QRadioButton(G.tr('dialogs.exporter.page_mode_list'))
        self.W_pageModeAll.setChecked(True)

        self.pageModeGroup = QButtonGroup(self)
        self.pageModeGroup.addButton(self.W_pageModeAll)
        self.pageModeGroup.addButton(self.W_pageModeRange)
        self.pageModeGroup.addButton(self.W_pageModeList)

        self.W_pageRangeStart = QSpinBox()
        self.W_pageRangeEnd = QSpinBox()
        self.W_pageRangeStart.setMinimum(0)
        self.W_pageRangeEnd.setMinimum(0)

        self.W_pageList = QLineEdit()
        self.W_pageList.setPlaceholderText(G.tr('dialogs.exporter.page_list_placeholder'))
        self.W_pageList.setEnabled(False)

        self.W_pageRangeTo = QLabel(G.tr('dialogs.exporter.page_range_to'))
        self.W_pageListHint = QLabel(G.tr('dialogs.exporter.page_list_hint'))
        self.W_pageListHint.setWordWrap(True)

        self.B_cancel = QPushButton(G.tr('dialogs.common.cancel'))
        self.B_cancel.clicked.connect(self.close)
        self.B_export = QPushButton(G.tr('dialogs.exporter.export'))
        self.B_export.clicked.connect(self.export)

        self.L_main.addLayout(LineLayout(self, G.tr('dialogs.exporter.path_label'), self.WI_path, self.B_browse))
        self.L_main.addLayout(LineLayout(self, self.WC_quality, G.tr('dialogs.exporter.zoom_factor_label'), self.W_zoomFactor))
        self.L_main.addLayout(LineLayout(self, G.tr('dialogs.exporter.header_label'), self.W_header))
        self.L_main.addLayout(LineLayout(self, G.tr('dialogs.exporter.footer_label'), self.W_footer))
        self.L_main.addLayout(LineLayout(self, self.WC_pageNumbers))

        page_group = QGroupBox(G.tr('dialogs.exporter.page_selection_label'))
        page_layout = QVBoxLayout(page_group)
        page_line_all = QHBoxLayout()
        page_line_all.addWidget(self.W_pageModeAll)
        page_line_all.addStretch(1)
        page_layout.addLayout(page_line_all)

        page_line_range = QHBoxLayout()
        page_line_range.addWidget(self.W_pageModeRange)
        page_line_range.addWidget(self.W_pageRangeStart)
        page_line_range.addWidget(self.W_pageRangeTo)
        page_line_range.addWidget(self.W_pageRangeEnd)
        page_line_range.addStretch(1)
        page_layout.addLayout(page_line_range)

        page_line_list = QHBoxLayout()
        page_line_list.addWidget(self.W_pageModeList)
        page_line_list.addWidget(self.W_pageList, stretch=1)
        page_layout.addLayout(page_line_list)
        page_layout.addWidget(self.W_pageListHint)

        self.L_main.addWidget(page_group)
        self.L_main.addWidget(self.W_log)
        self.L_main.setStretchFactor(self.W_log, 1)
        self.L_main.addLayout(LineLayout(self, self.WC_openAtFinish))
        self.L_main.addLayout(LineLayout(self, self.B_cancel, self.B_export))

        self.W_pageModeAll.toggled.connect(self._update_page_widgets)
        self.W_pageModeRange.toggled.connect(self._update_page_widgets)
        self.W_pageModeList.toggled.connect(self._update_page_widgets)
        self._update_page_widgets()

        self.propagateFont()

    def propagateFont(self):
        """Apply the application font to the dialog."""
        self.setFont(G.get_font())

    def export(self):
        """
        Start the export process for the configured range/settings.
        """

        # If the palette is dark, temporarily switch to light for PDF output.
        if S.GLOBAL.theme == 'dark':
            palette = QApplication.palette()
            palette.setColor(QPalette.ColorRole.Text, Qt.GlobalColor.black)
            QApplication.setPalette(palette)
            palette.setColor(QPalette.ColorRole.Text, QColor(169, 183, 198))
            self.setPalette(palette)

        # Reset log view for the new export session.
        self.W_log.clear()

        selected_pages = self._collect_selected_pages(S.LOCAL.BOOK)
        if selected_pages == []:
            return

        # Forward current UI settings to the exporter.
        self.PDF_exporter.settings.update({
            'path': self.WI_path.text(),
            'factor': self.W_zoomFactor.value(),
            'hq': self.WC_quality.isChecked(),
            'header': self.W_header.text(),
            'footer': self.W_footer.text(),
            'page_numbers': self.WC_pageNumbers.isChecked(),
            'pages': selected_pages
        })

        # Export the entire book as a single HTML document.
        self.PDF_exporter.export_book(S.LOCAL.BOOK)

        # Restore palette after export.
        if S.GLOBAL.theme == 'dark':
            QApplication.setPalette(palette)

    def pick_file(self):
        """
        Open a dialog to select the PDF output path.
        """
        # Use default path as the starting directory.
        dialog = QFileDialog(None, G.tr('dialogs.exporter.pick_pdf_title'), S.GLOBAL.default_path)
        dialog.setFileMode(dialog.FileMode.AnyFile)
        dialog.setDefaultSuffix("pdf")
        dialog.setNameFilter(G.tr('typer.dialog.pdf_name_filter'))
        dialog.setAcceptMode(dialog.AcceptMode.AcceptSave)

        # Commit the selected file path to UI and exporter settings.
        if dialog.exec() == QDialog.DialogCode.Accepted:
            filename = dialog.selectedFiles()
            self.WI_path.setText(filename[0])
            self.PDF_exporter.path = filename[0]

    def post_treatment(self):
        """
        Perform post-export actions and remember the last export path.
        """
        # Optionally open the exported file when done.
        if self.WC_openAtFinish.isChecked():
            win32api.ShellExecute(0, "open", self.WI_path.text(), '', None, 1)

        # Remember the last export path for convenience.
        self.settings['previous_export'] = self.WI_path.text()

    def show(self):
        """
        Reset the log output before displaying the dialog.
        """
        # Clear log output each time the dialog opens.
        self.W_log.clear()

        self._sync_page_range_bounds()
        self._update_page_widgets()

        super(Exporter, self).show()

    def _append_log(self, message: str):
        """
        Append a log line and keep the view scrolled to the end.
        """
        self.W_log.insertPlainText(f"{message}\n")
        self.W_log.ensureCursorVisible()

    def _sync_page_range_bounds(self):
        """
        Sync the range inputs with the current book page bounds.
        """
        try:
            pages = self._get_book_pages(S.LOCAL.BOOK)
            if pages:
                min_page, max_page = min(pages), max(pages)
            else:
                min_page, max_page = 0, 0
        except Exception:
            min_page, max_page = 0, 0

        if min_page > max_page:
            min_page, max_page = max_page, min_page

        self.W_pageRangeStart.setRange(min_page, max_page)
        self.W_pageRangeEnd.setRange(min_page, max_page)
        if not self.W_pageRangeStart.value():
            self.W_pageRangeStart.setValue(min_page)
        if not self.W_pageRangeEnd.value():
            self.W_pageRangeEnd.setValue(max_page)

    def _update_page_widgets(self):
        is_range = self.W_pageModeRange.isChecked()
        is_list = self.W_pageModeList.isChecked()
        self.W_pageRangeStart.setEnabled(is_range)
        self.W_pageRangeEnd.setEnabled(is_range)
        self.W_pageRangeTo.setEnabled(is_range)
        self.W_pageList.setEnabled(is_list)

    def _parse_custom_page_list(self, text: str) -> tuple[set[int], list[str]]:
        pages = set()
        invalid = []

        for part in text.split(';'):
            part = part.strip()
            if not part:
                continue

            if ':' in part:
                left, right = part.split(':', 1)
                left = left.strip()
                right = right.strip()
                if not left or not right:
                    invalid.append(part)
                    continue
                try:
                    start = int(left)
                    end = int(right)
                except ValueError:
                    invalid.append(part)
                    continue
                if start <= end:
                    rng = range(start, end + 1)
                else:
                    rng = range(end, start + 1)
                pages.update(rng)
            else:
                try:
                    pages.add(int(part))
                except ValueError:
                    invalid.append(part)

        return pages, invalid

    @staticmethod
    def _get_book_pages(book) -> list[int]:
        if book is None:
            return []
        if hasattr(book, "pages") and callable(getattr(book, "pages")):
            try:
                return list(book.pages())
            except Exception:
                return []
        if hasattr(book, "getBook") and callable(getattr(book, "getBook")):
            try:
                return list(book.getBook().keys())
            except Exception:
                return []
        if hasattr(book, "_pages"):
            try:
                return list(getattr(book, "_pages").keys())
            except Exception:
                return []
        try:
            return list(book)
        except Exception:
            return []

    def _collect_selected_pages(self, book):
        """
        Return the selected pages list or None for all pages.
        """
        all_pages = sorted(self._get_book_pages(book))
        if not all_pages:
            self._append_log('No pages available to export.')
            return []

        if self.W_pageModeAll.isChecked():
            return None

        if self.W_pageModeRange.isChecked():
            start = int(self.W_pageRangeStart.value())
            end = int(self.W_pageRangeEnd.value())
            if start > end:
                self._append_log('Start page is greater than end page; swapping the range.')
                start, end = end, start
            selected = [p for p in all_pages if start <= p <= end]
            if not selected:
                self._append_log('Selected range contains no valid pages.')
                return []
            return selected

        raw = self.W_pageList.text().strip()
        if not raw:
            self._append_log('Custom list is empty.')
            return []

        page_set, invalid = self._parse_custom_page_list(raw)
        if invalid:
            self._append_log(f'Ignored invalid entries: {", ".join(invalid)}')

        selected = [p for p in all_pages if p in page_set]
        if not selected:
            self._append_log('Custom list does not match any pages.')
            return []

        missing = sorted(page_set.difference(set(all_pages)))
        if missing:
            self._append_log(f'Pages not found in book: {", ".join(map(str, missing))}')

        return selected


class Conjugate(QDialog):
    """
    Dialog showing the conjugation table for a given verb.
    """
    def __init__(self, parent, database: sqlite3.Connection):
        """
        Build the conjugation dialog and load reference tables.

        Args:
            parent: Owning widget.
            database: SQLite connection containing conjugation tables.
        """
        super(Conjugate, self).__init__(parent)
        self.temps = []
        self.modes = []
        self.heads = []

        # original general ressource for the conjugation, temps, modes, etc
        # TODO: update with the current wrapper in G.SQLConnection ?? or at least G.new_connection
        self.database = database
        self.cursor = database.cursor()
        temps = self.cursor.execute(f'SELECT value FROM ref WHERE field="temps" ORDER BY id ASC').fetchall()

        for t in temps:
            self.temps.extend([tmp.replace(' ', '<br>') for tmp in t])

        modes = self.cursor.execute(f'SELECT value FROM ref WHERE field="mode" ORDER BY id ASC').fetchall()
        for m in modes:
            self.modes.extend(m)

        heads = self.cursor.execute(f'SELECT value FROM ref WHERE field="head" ORDER BY id ASC').fetchall()
        for h in heads:
            self.heads.extend(h)

        # the current text cursor in the document
        self.textCursor = QTextCursor()

        # UI stuffs
        self.L_main = QVBoxLayout()
        self.setLayout(self.L_main)

        self.WL_subContent = QLabel(self)
        self.WL_subContent.linkActivated.connect(self.setWord)

        self.W_scrollArea = QScrollArea(self)
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.addWidget(self.WL_subContent)
        self.W_scrollArea.setWidget(widget)
        self.W_scrollArea.setWidgetResizable(True)

        self.L_main.addWidget(self.W_scrollArea)

        self.setMinimumSize(1200, 500)

    def setWord(self, word):
        """
        Insert the selected conjugated form into the document.

        Args:
            word: HTML string representing the conjugated form.
        """
        self.textCursor.insertHtml(word)

        self.hide()
        self.close()

    def load(self, cursor, verb):
        """
        Load and render the conjugation table for a verb.

        Args:
            cursor: QTextCursor positioned where insertion will occur.
            verb: Verb to display in the conjugation table.
        """
        # Store the cursor so we can insert the chosen form later.
        self.textCursor = cursor

        html_text = ''  # where we'll insert the final html code
        # Build an HTML table organized by mode and tense.
        h1 = -1         # the current mode level : Indicatif, Subjonctif, etc
        h2 = -1         # the current temps level : Présent, Passé...
        modes = {}

        # Query all conjugation rows for the requested verb.
        req = self.cursor.execute(f'SELECT forme, head, mode, temps, id FROM conjugaison WHERE source="{verb}"')

        # Group conjugations by mode and tense.
        for forme, head, mode, temps, i in req.fetchall():
            # if we changed the mode
            if mode != h1:
                h1 = mode
                modes[h1] = {}

            # if we changed the temps
            if temps != h2:
                h2 = temps
                modes[h1][h2] = {
                    'head_lines': {},
                    'lines': {}
                }

            modes[h1][h2]['head_lines'][i] = head
            modes[h1][h2]['lines'][i] = forme

        # Render each mode table.
        for mode, conjugation_table in modes.items():
            # we add a main header for the temps
            html_text += f'<h2 style="padding:3px;margin:3px">{self.modes[mode]}</h2>'

            # Compute max number of rows to align all tenses.
            m = 0
            for t in conjugation_table:
                mx = max(conjugation_table[t]['lines'].keys())
                if mx > m:
                    m = mx

            # Prepare row buffers (header + conjugation rows).
            lines = {i: '' for i in range(m + 2)}

            sub_html = '<table>\n'

            # Append columns for each tense.
            for temps in conjugation_table:

                # adding a header for the temps
                lines[0] += f'<td style="padding:10px 0 0 0;">'
                lines[0] += f'<h3 style="padding:10px 0 0 0;">{self.temps[temps]}</h3></td>'
                lines[0] += "<td>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;</td>"

                # Append each conjugated form if present.
                for line in range(m + 1):
                    try:
                        lines[line + 1] += f"<td>{self.heads[conjugation_table[temps]['head_lines'][line]]}"
                        lines[line + 1] += f"<a href='{conjugation_table[temps]['lines'][line]}'>"
                        lines[line + 1] += f"{conjugation_table[temps]['lines'][line]}</a></td>"

                    except KeyError:
                        lines[line + 1] += "<td></td>"

                    lines[line + 1] += "<td></td>"

            # Finalize the HTML table for this mode.
            sub_html += "<tr>" + "</tr>\n<tr>".join([lines[a] for a in lines]) + "</tr>\n</table><br>"
            html_text += sub_html

        # Render the complete conjugation table.
        self.WL_subContent.setText(html_text)


class Jumper(QDialog):
    """
    A new class to handle the navigation within the PDF, if data 'book.db' is provided it will be able to
    insert / jump / reference a given data in formats :
        {kitab}:{bab}:{hadith} : insert the given hadith (in local format, ie : the 6th hadith of the given bab)
        {kitab}:{bab} : insert the name of the bab
        {kitab} : just insert the name of the kitab
        {bab} : just insert the name of the bab
        {hadith} : by absolute numeration insert the hadith
    the {kitab} and {bab} can be typed as integer or translitterated arabic or arabic with or without harakat
    """

    result_insert = pyqtSignal(object)
    result_ref = pyqtSignal(object)

    def __init__(self, parent):
        """
        Build the jumper dialog and wire search preview signals.

        Args:
            parent: Main window owning the dialog.
        """
        # UI
        super(Jumper, self).__init__(parent)
        self.setWindowTitle(G.SHORTCUT['book_jumper'].hint)
        self.setWindowIcon(G.icon(G.SHORTCUT['book_jumper'].icon_name))

        self.setFixedWidth(400)
        self.WI_searchField = SearchField(self)
        self.WI_searchField.keyPressed.connect(self.preview)

        self.WL_result = QLabel(self)

        self.L_main = QVBoxLayout(self)
        self.L_main.addWidget(self.WI_searchField)
        self.L_main.addWidget(self.WL_result)
        self.L_main.setSpacing(0)

        self.propagateFont()

    def propagateFont(self):
        """Apply the application font to the search field and result label."""
        self.WI_searchField.setFont(G.get_font(2))
        self.WL_result.setFont(G.get_font(2))

    def preview(self):
        """Update the preview label based on the current query."""
        self.WL_result.setText(S.LOCAL.BOOKMAP.getTextResult(self.WI_searchField.text()))

    def keyPressEvent(self, e: QKeyEvent) -> None:
        """
        Emit the appropriate signal when Enter is pressed.
        """
        if e.key() == Qt.Key.Key_Return:

            # Finalize the input and resolve it to a book object.
            cmd = self.WI_searchField.text()

            # Determine which modifier is held to choose action.
            modifiers = QApplication.keyboardModifiers()

            # TODO: isnert adress
            # if modifiers == Qt.KeyboardModifier.AltModifier:
            #     self.result_reference.emit(*res[2].split(':'))

            # Ctrl: jump to page. Alt: emit reference. Default: insert object.
            if modifiers == Qt.KeyboardModifier.ControlModifier:
                S.LOCAL.page = S.LOCAL.BOOKMAP.getPageResult(cmd).page - 1
            elif modifiers == Qt.KeyboardModifier.AltModifier:
                self.result_ref.emit(S.LOCAL.BOOKMAP.getObjectResult(cmd))
            else:
                self.result_insert.emit(S.LOCAL.BOOKMAP.getObjectResult(cmd))

            self.close()

        super(Jumper, self).keyPressEvent(e)


class DateTimePickerDialog(QDialog):
    """
    Modal dialog that lets the user pick a date/time.
    """
    def __init__(self, parent=None):
        """
        Build the date/time picker dialog UI.

        Args:
            parent: Owning widget.
        """
        super().__init__(parent=parent)
        self.setSizePolicy(QSizePolicy.Policy.MinimumExpanding, QSizePolicy.Policy.Minimum)
        self.setModal(True)
        L_main = QVBoxLayout()

        self.W_datetimePicker = QDateTimeEdit(self)
        self.W_datetimePicker.setCalendarPopup(True)
        self.W_datetimePicker.setDateTime(QDateTime.currentDateTime())

        W_buttonBox = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)

        W_buttonBox.accepted.connect(self.accept)
        W_buttonBox.rejected.connect(self.reject)

        L_main.addWidget(self.W_datetimePicker)
        L_main.addWidget(W_buttonBox)
        self.setLayout(L_main)

    def dateTime(self):
        """Return the currently selected QDateTime."""
        return self.W_datetimePicker.dateTime()

    @staticmethod
    def getDateTime(parent=None, t: int = 0):
        """
        Show a modal picker and return the chosen timestamp and result code.

        Args:
            parent: Parent widget for the dialog.
            t: Optional epoch seconds to prefill the picker.

        Returns:
            Tuple of (epoch_seconds, dialog_result).
        """
        dialog = DateTimePickerDialog(parent)
        if t:
            dialog.W_datetimePicker.setDateTime(QDateTime.fromSecsSinceEpoch(t))

        result = dialog.exec()
        date = dialog.dateTime()

        return date.toMSecsSinceEpoch() / 1000, result


class LexiconView(QWidget):
    """
    Dictionary/lexicon viewer with search, history, and highlighting.
    """
    class View(QTextEdit):
        """QTextEdit with custom behavior for lexicon navigation."""
        def __init__(self, parent=None):
            """
            Initialize the text view and enable external links.

            Args:
                parent: Parent LexiconView.
            """
            self._parent = parent
            super().__init__()

            for child in self.children():
                if child.metaObject().className() == 'QWidgetTextControl':
                    child.setProperty('openExternalLinks', True)

        def mouseDoubleClickEvent(self, e: QMouseEvent) -> None:
            """On double-click, search the selected word."""
            tc = self.cursorForPosition(e.pos())
            tc.select(QTextCursor.SelectionType.WordUnderCursor)
            self._parent.search(tc.selectedText())

    class History(list):
        """Simple back/forward history stack for searches."""
        def __init__(self):
            """Initialize an empty history with a cursor index."""
            super().__init__()
            self.cursor = 0

        def move(self, direction=1):
            """Move the cursor in history, clamped to valid range."""
            temp_cursor = self.cursor + direction
            self.cursor = max(0, min(temp_cursor, len(self) - 1))

        def next(self):
            """Advance to the next history entry."""
            self.move(1)

        def previous(self):
            """Move back to the previous history entry."""
            self.move(-1)

        def add_squash(self, value: str):
            """
            Add a new entry, dropping any "forward" history.

            Args:
                value: The search term to append.
            """
            for i in range(len(self)-1, self.cursor, -1):
                self.pop(i)
            self.append(value)
            self.cursor = len(self) - 1

        def current(self):
            """Return the current history entry."""
            return self[self.cursor]

    def __init__(self, parent):
        """
        Build the lexicon viewer UI and connect signals.

        Args:
            parent: Main window owning the dialog.
        """
        super().__init__()
        self.setWindowTitle(G.SHORTCUT['lexicon'].hint)
        self.setWindowIcon(G.icon(G.SHORTCUT['lexicon'].icon_name))

        self.setMinimumWidth(700)
        self.setMinimumHeight(700)

        L_main = QVBoxLayout()
        self.history = self.History()
        self.W_search = ArabicField()
        self.completer = QCompleter()
        self.W_search.setCompleter(self.completer)
        self.W_search.returnPressed.connect(self.search)
        self.C_by_root = QCheckBox()
        self.C_by_root.setText(G.tr('dialogs.lexicon.by_root'))

        def update_string_list(state):
            """Swap completer data based on root/word mode."""
            model = QStringListModel()
            if state:
                model.setStringList(S.GLOBAL.LEXICON.roots)
            else:
                model.setStringList(S.GLOBAL.LEXICON.barewords)
            self.completer.setModel(model)

        self.C_by_root.stateChanged.connect(update_string_list)
        self.W_highlight = ArabicField()
        self.W_highlight.textChanged.connect(self.highlight)

        self.WL_root = QLabel()
        self.B_root = QPushButton(G.tr('dialogs.lexicon.go_to_root'))
        self.B_root.keyPressEvent = None
        self.B_root.clicked.connect(self.goToRoot)

        self.W_view = self.View(self)
        self.W_syntaxHighlighter = self.Highlighter(self.W_view.document())

        L_main.addLayout(LineLayout(
            None,
            G.tr('dialogs.lexicon.search_label'),
            self.W_search,
            self.C_by_root,
            G.tr('dialogs.lexicon.sub_highlight'),
            self.W_highlight,
            G.tr('dialogs.lexicon.root_label'),
            self.WL_root,
            self.B_root
        ))
        L_main.addWidget(self.W_view)
        self.setLayout(L_main)

        self.setDocumentStyleSheet()

    def search(self, needle='', silent=False):
        """
        Search the lexicon for a word or root and render the result.

        Args:
            needle: Search term. Defaults to current input value.
            silent: When True, do not push to history.
        """
        # Default to current search field when no explicit needle provided.
        needle = self.W_search.text() if needle == '' else needle
        if len(needle) and T.Arabic.is_arabic(needle):
            self.W_syntaxHighlighter.needle = needle

            # Choose root-based or direct search strategy.
            if self.C_by_root.isChecked():
                res, root = S.GLOBAL.LEXICON.find_by_root(needle)
            else:
                res, root = S.GLOBAL.LEXICON.find(needle)

            # If not found, prompt to do deep search.
            if not res:
                r = QMessageBox.warning(
                    None,
                    G.tr('dialogs.lexicon.cant_find_root_title'),
                    G.tr('dialogs.lexicon.cant_find_root_body', needle=needle),
                    defaultButton=QMessageBox.StandardButton.Ok,
                    buttons=QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel
                )
                if r == QMessageBox.StandardButton.Ok:
                    # Deep search across the lexicon for approximate results.
                    res, root = S.GLOBAL.LEXICON.find_deep(needle)
                    if res and len(res):
                        self.W_view.setHtml(res)
                        needle = T.Arabic.clean_harakats(needle)
                        needle = T.Arabic.reformat_hamza(needle)
                        self.W_highlight.setText(needle)
                        self.W_syntaxHighlighter.rehighlight()
            else:
                if len(res):
                    # Push to history unless this is a silent navigation.
                    if not silent:
                        self.history.add_squash(needle)
                    self.W_view.setHtml(res)
                    self.WL_root.setText(root)

            # Bring the dialog to the front for visibility.
            self.raise_()

    def goToRoot(self):
        """Jump the search to the current root value."""
        if self.W_search.hasFocus():
            return
        # Preserve current root-search toggle state.
        state = self.C_by_root.isChecked()
        self.C_by_root.setChecked(True)

        # Run a root-based search using the root label.
        self.search(self.WL_root.text())

        # Restore the original toggle state.
        self.C_by_root.setChecked(state)

    def mousePressEvent(self, e: QMouseEvent) -> None:
        """Use mouse back/forward buttons to traverse search history."""
        if e.button() == Qt.MouseButton.XButton2:
            self.history.next()
            self.W_search.setText(self.history.current())
            self.search(self.history.current(), silent=True)
        elif e.button() == Qt.MouseButton.XButton1:
            self.history.previous()
            self.W_search.setText(self.history.current())
            self.search(self.history.current(), silent=True)
        super().mousePressEvent(e)

    def highlight(self, needle=''):
        """Highlight the provided sub-needle in the current view."""
        if len(needle):
            self.W_syntaxHighlighter.highlight_needle = needle
            self.W_syntaxHighlighter.rehighlight()

    def setDocumentStyleSheet(self):
        """Apply the dynamic stylesheet to the lexicon document."""
        # Use theme colors and configured fonts to style lexicon HTML.
        self.W_view.document().setDefaultStyleSheet(f'''
        body {{
            margin-left:5px;
            margin-top:5px;
            margin-right:5px;
            margin-bottom:5px;
            text-indent:5px;
        }}
        cite {{ 
            font-weight:600;
            font-size:30px;
            font-style: normal;
        }}
        em {{
            color:#56cb6c;
            font-weight:600;
        }}
        em.sub {{
            color:#169b4c;
        }}
        samp, tt, code, dfn {{
            font-family:'{S.GLOBAL.latin_font_family}'; 
            font-size:{S.GLOBAL.font_size + 5}px;
            font-style: normal;
        }}
        samp {{ 
            font-size:{S.GLOBAL.font_size}px;
            font-style: italic;
        }}
        tt {{
            color:{self.palette().shadow().color().name()};
        }}
        dfn {{
            color:{self.palette().highlight().color().name()};
        }}
        code {{
            font-size:30px;
            font-weight: 600;
            color:#267dff;
        }}
        ''')

    def show(self) -> None:
        """Prepare completer data and focus before showing the dialog."""
        self.W_search.setFocus()
        model = QStringListModel()
        model.setStringList(S.GLOBAL.LEXICON.barewords)
        self.completer.setModel(model)
        super(LexiconView, self).show()

    def propagateFont(self):
        """Apply the application font and refresh styles."""
        self.setFont(G.get_font())
        self.W_search.setFont(self.font())

        self.setDocumentStyleSheet()

    class Highlighter(QSyntaxHighlighter):
        """
        Syntax highlighter for lexicon results.
        """
        # defining some formats
        highlight = QTextCharFormat()
        highlight.setFontWeight(600)
        highlight.setForeground(QBrush(QColor(68, 156, 205)))

        subhighlight = QTextCharFormat()
        subhighlight.setBackground(S.GLOBAL.themes[S.GLOBAL.theme].palette.highlight())
        subhighlight.setForeground(S.GLOBAL.themes[S.GLOBAL.theme].palette.brightText())

        def __init__(self, *args):
            """Initialize the highlighter with empty regex patterns."""
            self.re_needle = re.compile('^$')
            self.re_sub = re.compile('^$')
            super().__init__(*args)

        @property
        def needle(self):
            """Placeholder property getter for the highlight needle."""
            pass

        @needle.setter
        def needle(self, value):
            """Set the main highlight regex pattern."""
            self.re_needle = re.compile(T.Arabic.wide_arabic_pattern(value))

        @property
        def highlight_needle(self):
            """Placeholder getter for the sub-highlight needle."""
            pass

        @highlight_needle.setter
        def highlight_needle(self, value):
            """Set the secondary highlight regex pattern."""
            self.re_sub = re.compile(T.Arabic.wide_arabic_pattern(value))

        def highlightBlock(self, text):
            """
            Apply highlighting to the current text block.
            """
            if not T.SPELL.loaded:
                return

            def tokenize(body_text: str) -> (int, str):
                """
                Tokenize a block into words and their start indices.

                Args:
                    body_text: The text to tokenize.

                Yields:
                    Tuples of (start_index, word).
                """
                index = 0
                # TODO: this split regex should be an re.unescape(''.join(G.escape...) ???
                for word_match in T.Regex.highlight_split.split(body_text):
                    yield index, word_match

                    # increments the current text's index
                    index += len(word_match) + 1

            for idx, word in tokenize(text):
                word = T.Arabic.reformat_hamza(word)
                if len(self.re_needle.findall(word)):
                    self.setFormat(idx, len(word), self.highlight)

                if len(self.re_sub.findall(word)):
                    self.setFormat(idx, len(word), self.subhighlight)

                pass


TahsinMemory = {}
TahsinMutex = QMutex()


class TahsinProcess(QRunnable):
    """
    Background worker that refines a sentence using the configured LLM.

    Emits granular progress and diff chunks so the UI can present
    accept/reject controls per change.
    """
    name = 'tahsinProcess'

    arabic = re.compile(r'(\s*[\u0600-\u06FF]+\s*)')
    repeat = re.compile(r'(.+)\1{5,}$')
    premature = re.compile(r'`{2,}$')

    def __init__(self, text: str, temperature: float, previous=None):
        """
        Initialize the process with the text to refine.

        Args:
            text: Original sentence text.
            temperature: LLM sampling temperature.
            previous: Previous sentence for context, if enabled.
        """
        self.text = text
        self.previous = previous
        self.temperature = temperature
        self.ratio = 1.0

        self.signals = WorkerSignals()
        self.terminate = False

        super().__init__()

    def finalize(self, result):
        """
        Compute diffs between original and result, emit UI chunks.

        Args:
            result: LLM-refined text.
        """
        # Compute a diff between original and LLM result.
        differ = SequenceMatcher()
        differ.set_seqs(self.text, result)
        self.ratio = differ.ratio()
        op_codes = differ.get_opcodes()

        # Identify Arabic chunks to avoid "fixing" Arabic tokens.
        arabic_chunks = [range(c.start(), c.end() - 1) for c in self.arabic.finditer(self.text)]

        arabic = True
        arabic_word = ''
        arabic_word_chunk = None

        # Emit diff chunks while preserving Arabic segments.
        for tpe, i_start, i_end, o_start, o_end in op_codes:
            for chunk in arabic_chunks:
                if i_start in chunk or i_end in chunk:
                    arabic_word_chunk = chunk
                    break
            else:
                arabic = False

            if arabic:
                arabic_word += self.text[i_start:i_end]
            elif len(arabic_word):
                # Flush buffered Arabic chunk as "equal".
                self.signals.append.emit(arabic_word, 'equal', arabic_word_chunk.start, arabic_word_chunk.stop)
                arabic_word = ''

            if not arabic:
                # Non-Arabic tokens use the diff opcodes.
                if tpe in ('equal', 'delete'):
                    self.signals.append.emit(self.text[i_start:i_end], tpe, i_start, i_end)
                else:
                    self.signals.append.emit(result[o_start:o_end], tpe, i_start, i_end)

        # Cache the result for identical future requests.
        TahsinMutex.lock()
        try:
            TahsinMemory[self.text] = result
        finally:
            TahsinMutex.unlock()

        self.signals.finished.emit()
        self.done(self.name)

    def prompt(self):
        """
        Build the prompt sent to the LLM based on settings.

        Returns:
            Prompt string tailored to model configuration.
        """
        if self.previous is not None and bool(S.GLOBAL.tahsin.LLM['use_previous']):
            prompt = f'''Correct punctuation, conjugation, grammar and casing issues in this french sentence : ```{self.text}```.
Take in account the following previous sentence to correct the sentence : ```{self.previous.strip()}```. Never repeat this previous sentence in your answer.
Do NOT comment your answer
'''
        else:
            prompt = f'''Correct punctuation, conjugation, grammar and casing issues in this french sentence : ```{self.text}```.
Do NOT comment your answer
'''

        if S.GLOBAL.tahsin.LLM['model'] == 'llama':
            inprefix = f"<|im_start>system\n<|im_end|>\n<|im_start>user\n"
            insuffix = "\n<|im_end|>\n<|im_start>assistant"
            return f'{inprefix}{prompt}{insuffix}'

        else:
            return prompt

    def run(self):
        """
        Execute the LLM call, stream updates, and finalize diffs.
        """
        # Reuse cached output to avoid duplicate LLM calls.
        TahsinMutex.lock()
        try:
            cached = TahsinMemory.get(self.text)
        finally:
            TahsinMutex.unlock()
        if cached is not None:
            self.finalize(cached)
            return

        # Stream a response so we can update progress as tokens arrive.
        result = ''
        response = ollama.chat(
            model=S.GLOBAL.tahsin.LLM['model'],  # Replace with your desired model
            keep_alive='10s',
            messages=[
                {"role": "system", "content": S.GLOBAL.tahsin.LLM['system']},
                {"role": "user", "content": self.prompt()}
            ],
            options={
                'temperature': self.temperature,
                **S.GLOBAL.tahsin.OLLAMA_PARAMS
            },
            stream=True  # Enable streaming
        )

        for chunk in response:
            result += chunk.message.content

            # Progress is proportional to output length vs input length.
            progress = max(0, len(result))
            denom = max(1, len(self.text))
            progress /= denom
            self.signals.progress.emit(int(progress * 100))

            # Allow cooperative cancellation.
            if self.terminate:
                self.done(self.name)
                return

        # Finalize and compute diff chunks once streaming ends.
        self.finalize(result)


class WorkerSignals(QObject):
    """Signals used by Tahsin background workers."""
    progress = pyqtSignal(int)
    append = pyqtSignal(str, str, int, int)
    finished = pyqtSignal()
    error = pyqtSignal()


class TahsinBlock(QWidget):
    """
    UI block representing a single sentence in the Tahsin workflow.

    Displays the original text, progress, and suggested changes with
    per-chunk acceptance controls.
    """
    font = G.get_font(1)
    fontmetrics = QFontMetrics(font)
    label_color = {
        True: 'color: #3290D0;',
        False: 'color: #777;'
    }
    strip_space = re.compile(r'^\s+')
    applyChange = pyqtSignal(int, int, int, str, str, int, int)
    finished = pyqtSignal(int)

    colors = {
        'equal': '#9F9F9F',
        'delete': '#F42',
        'insert': '#83FF76',
        'replace': '#337CFF',
    }

    def __init__(self, block_id: int, sentence: int, pos_in_block: int, block_text: str, previous: str = None):
        """
        Build the sentence widget and start initial processing.

        Args:
            block_id: Document block index.
            sentence: Sentence index within the block.
            pos_in_block: Character offset within the block.
            block_text: Full block text.
            previous: Previous sentence text for context.
        """
        super().__init__()
        # self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self.block_id = block_id
        self.sentence_id = sentence
        self.address = self.block_id * 100 + self.sentence_id
        self.pos_in_block = pos_in_block
        self.previous = previous

        self.process = None
        self.conform = False
        self.error = False
        self.done = False
        self.stripped = 0
        self.temperature = float(S.GLOBAL.tahsin.LLM['temperature'])

        self.referenceLabel = QLabel(f'{block_id}.{sentence}')
        self.referenceLabel.setFont(self.font)
        self.referenceLabel.setStyleSheet(self.label_color[False])
        self.referenceLabel.setFixedWidth(25)

        self.full_text = block_text
        self.source_text = ''
        self.text = ''

        self.mainLayout = QHBoxLayout()
        self.mainLayout.setSpacing(0)
        self.setLayout(self.mainLayout)

        self.layout = QGridLayout()
        self.layout.setSpacing(0)

        self.sourceLabel = QLabel(f'\u200E{self.text}')

        self.sourceLabel.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.sourceLabel.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.sourceLabel.setFont(self.font)
        self.sourceLabel.setWordWrap(True)

        self.layout.addWidget(self.sourceLabel, 0, 0, alignment=Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.layout.setRowStretch(0, 0)

        self.progressBar = QProgressBar()
        self.progressBar.setTextVisible(False)
        self.progressBar.setMaximumWidth(25)

        self.validChanges = QPushButton()
        self.validChanges.setIcon(G.icon('Flash-1--Streamline-Core'))
        self.validChanges.pressed.connect(self.changeAllPressed)
        self.validChanges.setFlat(True)
        self.validChanges.setMaximumWidth(25)
        self.validChanges.setVisible(False)

        self.retry = QPushButton()
        self.retry.setIcon(G.icon('Ai-Redo-Spark--Streamline-Core'))
        self.retry.pressed.connect(self.retryProcess)
        self.retry.setFlat(True)
        self.retry.setMaximumWidth(25)
        self.retry.setVisible(False)

        self.mainLayout.addWidget(self.referenceLabel, 0, Qt.AlignmentFlag.AlignTop)
        self.mainLayout.addLayout(self.layout, 1)
        self.mainLayout.addWidget(self.progressBar, 0, Qt.AlignmentFlag.AlignTop)
        self.mainLayout.addWidget(self.validChanges, 0, Qt.AlignmentFlag.AlignTop)
        self.mainLayout.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignTop)

        self.removeList = {
            'widgets': [],
            'layouts': []
        }

        self.textChunks = []
        self.redrawing = False

        self.initialize()

    @property
    def contentWidth(self):
        """Compute available width based on visible controls."""
        width = self.width() - 50
        if self.progressBar.isVisible():
            width -= 25
        if self.validChanges.isVisible():
            width -= 25
        if self.retry.isVisible():
            width -= 25
        return width

    @staticmethod
    def cleanSentence(text):
        """
        Normalize a sentence by removing non-breaking spaces and audio markers.

        Args:
            text: Raw sentence text.

        Returns:
            Cleaned sentence text.
        """
        chars = (('\xa0', ' '), (chr(T.TextOperator.audio_char), ''))
        for char, rep in chars:
            text = text.replace(char, rep)

        return text

    def updateSourceLabel(self):
        """Update the label width and color based on current state."""
        self.sourceLabel.setFixedWidth(self.contentWidth)

        if self.conform:
            self.sourceLabel.setStyleSheet(f'''color: #7498fe;''')
        elif self.error:
            self.sourceLabel.setStyleSheet(f'''color: #ff7500;''')
        else:
            self.sourceLabel.setStyleSheet(f'''color: #AAA;''')

    def initialize(self):
        """Clear UI state and re-create the base layout for text chunks."""
        for id_w in reversed(range(len(self.removeList['widgets']))):
            widget = self.removeList['widgets'][id_w]
            widget.hide()
            widget.deleteLater()
            self.removeList['widgets'].pop(id_w)

        for id_l in reversed(range(len(self.removeList['layouts']))):
            layout = self.removeList['layouts'][id_l]
            self.layout.removeItem(layout)
            removeLayout(layout)
            self.removeList['layouts'].pop(id_l)

        self.line = self.addLine()
        self.line_count = 1

        self.sourceLabel.setText(f'\u200E{self.text}')
        self.updateSourceLabel()

        self.layout.addLayout(self.line, self.line_count, 0, alignment=Qt.AlignmentFlag.AlignLeft)
        self.last_line_width = 0

    def setText(self, text=None):
        """
        Set or reset the sentence text and start processing if needed.

        Args:
            text: Optional new sentence text. If None, reuse `source_text`.
        """
        self.error = False
        self.done = False

        self.retry.setVisible(False)
        if not text:
            text = self.source_text
        else:
            self.source_text = text

        # Preserve leading whitespace for position offsets.
        strip = self.strip_space.match(text)
        if strip:
            self.stripped = len(strip.group(0))
            text = self.strip_space.sub('', text, 1)

        self.text = text
        self.conform = False
        self.textChunks.clear()
        self.initialize()

        self.progressBar.setValue(0)
        self.progressBar.setVisible(True)

        # If there is no Latin text, auto-conform without LLM processing.
        if not re.search(r'[A-Za-z]', text):
            self.forceConform()
            self.finished.emit(self.address)

        else:
            # Spawn the LLM process for refinement.
            self.process = TahsinProcess(text, temperature=self.temperature, previous=self.previous)
            self.process.signals.progress.connect(self.progressBar.setValue)
            self.process.signals.append.connect(self.addTextBlock)
            self.process.signals.finished.connect(self.processingFinished)
            self.process.signals.error.connect(self.processError)
            S.POOL.start(self.process)

    def killProcess(self):
        """Signal any running worker to terminate."""
        if self.process is not None:
            self.process.terminate = True

    def retryProcess(self):
        """Retry processing with a higher temperature and reset caches."""
        next_temperature = self.temperature + float(S.GLOBAL.tahsin.General['temperature_inc'])

        TahsinMutex.lock()
        try:
            if self.text in TahsinMemory:
                TahsinMemory.pop(self.text)
        finally:
            TahsinMutex.unlock()

        if next_temperature <= 1.0:
            self.temperature = next_temperature

        self.setText()

    def processingFinished(self):
        """Handle worker completion and update UI controls."""
        self.progressBar.setVisible(False)

        if len(self.textChunks) > 0:
            firstChunk, state, start, end = self.textChunks[0]

            if len(self.textChunks) == 1 and firstChunk == self.text or (state == 'equal' and start == 0 and len(self.text) == end):
                self.forceConform()

        if self.process.ratio <= 1.0:
            self.retry.setVisible(True)

        self.validChanges.setVisible(True)

        self.done = True
        self.error = False

        self.updateSourceLabel()
        self.finished.emit(self.address)

    def processError(self):
        """Handle worker errors and update UI state."""
        self.error = True
        self.done = False

        self.sourceLabel.setStyleSheet(f'''color: #ff7500;''')

        self.retry.setVisible(True)
        self.validChanges.setVisible(False)
        self.progressBar.setVisible(False)

        self.updateSourceLabel()
        self.finished.emit(self.address)

        if bool(S.GLOBAL.tahsin.General['auto_correct']) and self.temperature < 1.0:
            self.retryProcess()

    def forceConform(self):
        """Mark the sentence as conform (no changes needed)."""
        self.conform = True
        self.done = True
        self.error = False

        self.textChunks.clear()
        self.initialize()
        self.progressBar.setVisible(False)
        self.validChanges.setVisible(False)

    def createButton(self, text: str, mode: str, width: int, start: int, end: int):
        """
        Create a button representing a diff chunk.

        Args:
            text: Chunk text.
            mode: Diff mode ("equal", "insert", "delete", "replace").
            width: Button width in pixels.
            start: Start index within the sentence.
            end: End index within the sentence.
        """
        # print(f'createButton: {text}, {mode}, {start}, {end}')
        button = QPushButton(text)
        button.setFont(self.font)
        button.setStyleSheet(f'''background: {self.colors[mode]}; color: black;''')
        button.setFixedWidth(width)

        if not self.redrawing:
            self.textChunks.append((text, mode, start, end))

        if mode != 'equal':
            button.pressed.connect(partial(self.changePressed, start, end, text, mode))
        else:
            button.setDisabled(True)

        return button

    def addLine(self):
        """Create and register a new line layout for chunk buttons."""
        line = QHBoxLayout()
        line.setSpacing(0)
        line.setContentsMargins(0, 0, 0, 0)
        self.removeList['layouts'].append(line)

        return line

    def applyTextChange(self, original, text, mode, start, end):
        """
        Apply a diff chunk to the original text and return the updated text.

        Args:
            original: Original sentence text.
            text: Replacement/insert text.
            mode: Diff mode.
            start: Start index.
            end: End index.
        """
        if mode in ('insert', 'replace'):
            newText = original[:start] + text + original[end:]
        elif mode == 'delete':
            newText = original[:start] + original[end:]
        else:
            newText = original

        return newText, len(newText) - len(original)

    def changeAllPressed(self):
        """Apply all pending changes in reverse order to preserve indices."""
        newText = self.text
        for text, mode, start, end in reversed(self.textChunks):
            newText, offset = self.applyTextChange(newText, text, mode, start, end)
            if mode != 'equal':
                self.applyChange.emit(
                    self.block_id,
                    self.pos_in_block + self.stripped + start,
                    self.pos_in_block + self.stripped + end,
                    text,
                    mode,
                    self.block_id * 100 + self.sentence_id,
                    offset
                )

        self.textChunks.clear()
        self.text = newText
        self.forceConform()

        self.finished.emit(self.address)

    def changePressed(self, start, end, text, mode):
        """
        Apply a single change and emit the corresponding update signal.

        Args:
            start: Start index of the change.
            end: End index of the change.
            text: Replacement/insert text.
            mode: Diff mode.
        """
        newText, offset = self.applyTextChange(self.text, text, mode, start, end)

        self.applyChange.emit(
            self.block_id,
            self.pos_in_block + self.stripped + start,
            self.pos_in_block + self.stripped + end,
            text,
            mode,
            self.block_id * 100 + self.sentence_id,
            offset
        )
        self.setText(newText)

        if len(self.textChunks) == 1:
            self.forceConform()

    def addTextBlock(self, text, mode='', start: int = 0, end: int = -1):
        """
        Add a text chunk as a button, wrapping to new lines as needed.
        """
        inc = 5
        width = self.fontmetrics.horizontalAdvance(text) + inc

        # If the chunk doesn't fit on the current line, split by words.
        if (self.last_line_width + width) > self.contentWidth:
            words = text.split()
            idx = len(words)

            # Reduce the word count until it fits.
            while (self.last_line_width + width) > self.contentWidth:
                if idx == 0:
                    break
                idx -= 1
                width = self.fontmetrics.horizontalAdvance(' '.join(words[:idx])) + inc

            button = self.createButton(' '.join(words[:idx]), mode, width, start, end)

            self.last_line_width += width
            self.line.addWidget(button)

            # If the remainder still doesn't fit, wrap to a new line.
            if (self.last_line_width + self.fontmetrics.horizontalAdvance(' '.join(words[idx:])) + inc) > self.contentWidth:
                self.line = self.addLine()
                self.line_count += 1
                self.layout.addLayout(self.line, self.line_count, 0, alignment=Qt.AlignmentFlag.AlignLeft)
                self.last_line_width = 0
                self.addTextBlock(' '.join(words[idx:]), mode, start, end)
            else:
                pass

        else:
            # The chunk fits on the current line; add it directly.
            button = self.createButton(text, mode, width, start, end)
            self.last_line_width += width
            self.line.addWidget(button)

    def fullRedraw(self):
        """Rebuild the button layout from the stored chunk list."""
        self.redrawing = True
        self.initialize()

        for textBlock in self.textChunks:
            self.addTextBlock(*textBlock)

        self.redrawing = False

    def setSelected(self, state: bool):
        """Visually mark the block as selected or not."""
        self.referenceLabel.setStyleSheet(self.label_color[state])


class TahsinDialog(QDialog):
    """
    Dialog that manages the Tahsin refinement workflow over a document.

    Splits the document into sentences, spawns `TahsinBlock` widgets for
    each sentence, and tracks progress and visibility.
    """
    widgets: List[TahsinBlock]
    sentence_splitter = re.compile(r'(?<! [p|pp])([.!?…]+)(?!")')
    blockUpdated = pyqtSignal(int, int, int, str, str)

    def __init__(self, parent=None):
        """
        Build the Tahsin dialog UI and initialize containers.

        Args:
            parent: Owning widget.
        """
        super().__init__(parent)
        self.isOnline = self.is_tahsin_server_reachable()

        self.setWindowTitle(G.tr('dialogs.tahsin.title'))
        self.setMinimumHeight(400)
        self.setMinimumWidth(600)
        self.setWindowFlags(Qt.WindowType.Window)

        self.doc = QTextDocument()
        self.blocks = {}
        self.widgets = {}

        self.container = QWidget()
        self.container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.mainLayout = QVBoxLayout()
        self.mainLayout.setSpacing(0)
        self.mainLayout.setContentsMargins(0, 0, 0, 0)

        spacer = QSpacerItem(40, 20, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.mainLayout.addSpacerItem(spacer)
        self.container.setLayout(self.mainLayout)

        self.scrollArea = QScrollArea()
        self.scrollArea.setWidgetResizable(True)
        self.scrollArea.setWidget(self.container)

        layout = QVBoxLayout()
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)

        self.offlineLabel = QLabel(G.tr(
            'dialogs.tahsin.offline',
            host=S.GLOBAL.tahsin.General["host"],
            port=S.GLOBAL.tahsin.General["port"]
        ))

        self.offlineLabel.setStyleSheet('color: red;')
        self.offlineLabel.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.offlineLabel.setVisible(not self.isOnline)

        refreshButton = QPushButton(G.tr('dialogs.tahsin.refresh'))
        refreshButton.pressed.connect(self.refresh)
        refreshButton.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.showConform = QCheckBox(G.tr('dialogs.tahsin.show_conform'))
        self.showConform.stateChanged.connect(self.showConformChanged)
        self.showConform.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum)

        topLine = LineLayout(None, refreshButton, self.showConform)
        topLine.setSpacing(5)

        self.progressBar = QProgressBar()
        self.progressBar.setFixedHeight(15)

        layout.addWidget(self.offlineLabel)
        layout.addLayout(topLine)
        layout.addWidget(self.scrollArea)
        layout.addWidget(self.progressBar)

        self.resizing = False
        self.refreshing = False

        self.oldSize = self.size()
        self.setLayout(layout)

    def propagateFont(self):
        """Apply the application font to the dialog and child blocks."""
        self.setFont(G.get_font(1))
        TahsinBlock.font = self.font()
        TahsinBlock.fontmetrics = QFontMetrics(self.font())

    @staticmethod
    def is_tahsin_server_reachable():
        """Return True if the Tahsin server is reachable."""
        return G.is_host_reachable(S.GLOBAL.tahsin.General['host'], S.GLOBAL.tahsin.General['port'])

    @staticmethod
    def isSameBlock(block_id: int, address: int) -> bool:
        """Check whether an address belongs to a given block id."""
        return -100 < (block_id * 100 - address) <= 0

    def deleteWidget(self, address: int):
        """Remove a block widget safely and stop its worker."""
        widget = self.widgets.pop(address)
        widget.killProcess()
        widget.hide()
        widget.deleteLater()

    def cursorChanged(self, block: int):
        """Update selection state based on the current text block."""
        for widget in self.widgets.values():
            widget.setSelected(widget.block_id == block)

    def getByBlock(self, block_id: int) -> List[TahsinBlock]:
        """Return widget addresses that belong to a given block."""
        return [b for b in filter(partial(self.isSameBlock, block_id), self.widgets.keys())]

    def refresh(self):
        """Re-scan the document and refresh the list of sentence widgets."""
        self.isOnline = self.is_tahsin_server_reachable()
        if not self.isOnline:
            self.offlineLabel.setVisible(True)
            return
        else:
            self.offlineLabel.setVisible(False)

        self.refreshing = True
        new_map = set()

        # Identify blocks that are new or changed.
        for b_id in range(self.doc.blockCount()):
            new_map.add(b_id)
            block = self.doc.findBlockByNumber(b_id)
            existing_blocks = self.getByBlock(b_id)

            if len(existing_blocks):
                # If the block text changed, remove all its widgets.
                if self.widgets[existing_blocks[0]].full_text != block.text():
                    for w in existing_blocks:
                        self.deleteWidget(w)
                    new_map.add(b_id)
            else:
                new_map.add(b_id)

        # Remove widgets for blocks that no longer exist.
        for address in [k for k in reversed(self.widgets.keys())]:
            if not self.widgets[address].block_id in new_map:
                self.deleteWidget(address)

        # Build or rebuild widgets for each remaining block.
        for b_id in sorted(new_map):
            self.updateBlock(b_id)

        self.refreshing = False

    def updateBlock(self, block_id: int):
        """
        (Re)create widgets for all sentences in a given document block.

        Args:
            block_id: QTextDocument block number.
        """
        # Resolve the QTextBlock and split into sentences.
        block = self.doc.findBlockByNumber(block_id)
        block_text = block.text()
        sentences = self.sentence_splitter.split(block_text)
        pos = 0

        previous_sentence = None

        # Iterate sentence text + punctuation pairs.
        for s_id in range(0, len(sentences), 2):
            sentence = TahsinBlock.cleanSentence(sentences[s_id])
            address = block_id * 100 + s_id // 2

            if s_id + 1 < len(sentences):
                punctuation = sentences[s_id + 1]
            else:
                punctuation = ''

            full_sentence = f'{sentence}{punctuation}'

            # Replace widget only if the source sentence changed.
            if address in self.widgets:
                if self.widgets[address].source_text != full_sentence:
                    self.deleteWidget(address)
                else:
                    pos += len(full_sentence)
                    continue

            # Skip empty sentences.
            if len(sentence) == 0:
                pos += len(full_sentence)
                continue

            # Create and insert a new TahsinBlock widget.
            self.widgets[address] = blockWidget = TahsinBlock(
                block_id=block_id,
                sentence=s_id // 2,
                pos_in_block=pos,
                block_text=block_text,
                previous=previous_sentence
            )

            blockWidget.applyChange.connect(self.blockModified)
            blockWidget.finished.connect(self.blockFinished)

            blockWidget.setFixedWidth(self.width() - 5)
            blockWidget.setText(full_sentence)

            # Insert in address order to preserve document flow.
            insertionPoint = len([w for w in filter(lambda x: x < address, self.widgets.keys())])
            self.mainLayout.insertWidget(insertionPoint, blockWidget)

            pos += len(full_sentence)
            previous_sentence = full_sentence

    def blockModified(self, block_id, start, end, text, mode, address, offset):
        """
        Propagate modifications from a block widget to following positions.

        Args:
            block_id: Block index where the change occurred.
            start: Start index in block.
            end: End index in block.
            text: Replacement/insert text.
            mode: Diff mode.
            address: Widget address.
            offset: Length delta caused by the change.
        """
        # Shift subsequent sentence positions by the delta.
        for i, adr in enumerate(filter(lambda x: x > address, self.getByBlock(block_id))):
            self.widgets[adr].pos_in_block += offset

            # Update the "previous sentence" context for the next widget only.
            if i == 0:
                self.widgets[adr].previous = text

        self.blockUpdated.emit(block_id, start, end, text, mode)

    def blockFinished(self, address: int):
        """Handle completion of a sentence block and update progress."""
        self.updateProgress()

        widget = self.widgets[address]
        state = True

        # Hide conform sentences if the toggle is disabled.
        if not self.showConform.isChecked():
            state = not widget.conform

        widget.setVisible(state)

    def showConformChanged(self):
        """Toggle visibility of conform (no-change) sentences."""
        for widget in self.widgets.values():
            state = True
            if not self.showConform.isChecked():
                state = not widget.conform
            widget.setVisible(state)

    def updateProgress(self):
        """Update the progress bar with completed/error counts."""
        # Completed and errored counts are shown as p/e/total.
        p = sum([int(w.done) for w in self.widgets.values()])
        e = sum([int(w.error) for w in self.widgets.values()])

        total = len(self.widgets.values())

        # Compute completion ratio across processed sentences.
        t = p + e
        t /= total
        t *= 100

        self.progressBar.setValue(int(t))
        self.progressBar.setFormat(f'{p}/{e}/{total}')

    def propagateResize(self):
        """Resize child widgets and trigger reflow on width changes."""
        widget: TahsinBlock
        for widget in self.widgets.values():
            widget.setFixedWidth(self.width() - 5)
            widget.fullRedraw()

    def resizeEvent(self, a0: QResizeEvent) -> None:
        """Handle width changes by reflowing sentence widgets."""
        if self.width() != self.oldSize.width():
            self.propagateResize()

        self.oldSize = self.size()

    # def changeEvent(self, event: QEvent) -> None:
    #     if event.type() == QEvent.Type.WindowStateChange:
    #         if self.isMaximized():
    #             print('maximizing', self.oldSize, self.size())
    #             self.propagateResize()
    #             self.oldSize = self.size()
    #
    #     super().changeEvent(event)

    def closeEvent(self, a0):
        """Terminate any running workers before closing."""
        for widget in self.widgets.values():
            widget.killProcess()
        super().closeEvent(a0)
