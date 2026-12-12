# بسم الله الرحمان الرحيم
"""
Settings and data managers.

This module centralizes:
- Global configuration and shared resources (themes, Quran DB, lexicon).
- Local/project settings and persisted state (book pages, topics, PDF metadata).
- Utilities for background jobs and parsing helpers used across the app.
"""
import json
import sqlite3
import html
import tempfile
import os
import re
import math
import logging
from contextlib import closing
from functools import partial
from html.parser import HTMLParser
import numpy as np

from PyQt6.QtWidgets import QApplication, QStyleFactory, QMessageBox
from PyQt6.QtGui import QPalette, QColor
from PyQt6.QtCore import Qt, pyqtSignal, QObject, QThreadPool, QRunnable, QDir, QThread, QSemaphore, QMutex

from tools import G, T
from tools.translitteration import translitterate

QDir.addSearchPath('icons', G.rsc_path('images/icons'))
QDir.addSearchPath('typer', G.rsc_path('images/typer'))


class _Pool(QThreadPool):
    """
    Thread pool with lightweight job tracking.

    Tracks queued job names and emits a state signal when the active count changes.
    Supports optional uniqueness keys to avoid duplicate jobs.
    """
    state = pyqtSignal(int)

    def __init__(self):
        self._count = 0
        self.jobs = []
        self.uniqids = []
        super().__init__()

    @property
    def count(self):
        """
        Number of running jobs tracked by this pool.
        """
        return self._count

    @count.setter
    def count(self, val):
        """
        Update internal count and emit the state signal.
        """
        self._count = val
        self.state.emit(self._count)

    def start(self, job, uniq=None, priority=0, weight=1):
        """
        Start a QRunnable and track it.

        :param job: QRunnable instance with a `name` attribute.
        :param uniq: optional uniqueness key to skip duplicates.
        :param priority: Qt priority (unused here but kept for API parity).
        :param weight: increments count by this value.
        """
        if uniq and uniq in self.uniqids:
            return
        elif uniq:
            self.uniqids.append(uniq)
            job.done = partial(self.uniqJobDone, uniq)
        else:
            job.done = self.jobDone

        self.count += weight
        self.jobs.append(job.name)

        super().start(job)

    def jobDone(self, name: str):
        """
        Callback for non-unique jobs completion.
        """
        self.jobs.remove(name)
        self.count -= 1

    def uniqJobDone(self, uniqid, name):
        """
        Callback for unique jobs completion; clears uniqid tracking.
        """
        self.jobs.remove(name)
        self.uniqids.remove(uniqid)
        self.count -= 1


POOL = _Pool()


class _Settings(QObject):
    """
    Base settings wrapper backed by a SQLite database.

    Subclasses should populate `defaults` and call `loadCoreSettings()`
    to ensure required keys are present.
    """
    db: sqlite3.Connection
    cursor: sqlite3.Cursor
    defaults = {}

    def __init__(self):
        super().__init__()

        self.db = None
        self.cursor = None
        self.filename = ''

    def create_db_link(self):
        """
        Open or re-open the SQLite connection for the current filename.
        """
        if self.db:
            self.db.close()

        self.db = sqlite3.connect(self.filename)
        self.cursor = self.db.cursor()

    def buildCoreSettings(self):
        """
        Create the core settings table and populate it with defaults.
        """
        creation_query = '''
        DROP TABLE IF EXISTS "settings";
        CREATE TABLE "settings" (
            "field"	TEXT,
            "value"	BLOB
        );
        '''

        try:
            self.cursor.executescript(creation_query)

        except sqlite3.OperationalError:
            return False

        for field, default_value in self.defaults.items():
            self.cursor.execute('INSERT INTO settings ("field", "value") VALUES (?, ?)', (field, default_value))

        self.db.commit()
        return self.loadCoreSettings()
    
    def loadCoreSettings(self) -> dict:
        """
        Load settings from the database, inserting any missing defaults.

        Retrieves all settings from the 'settings' table. If the table is missing
        or inaccessible, it triggers a rebuild via buildCoreSettings().
        Also verifies that all keys in `self.defaults` exist in the loaded settings,
        inserting default values for any that are missing.
        """
        # If this settings instance is backed by a YAML config, update it directly.
        if (
            getattr(self, "filename", "")
            and os.path.splitext(self.filename)[1].lower() in (".yaml", ".yml")
            and hasattr(self, "_yaml_read")
            and hasattr(self, "_yaml_write")
        ):
            settings = self._yaml_read()

            if not settings:
                settings = dict(self.defaults)
                self._yaml_write(settings)

            changed = False
            for key, setting in self.defaults.items():
                if key not in settings:
                    G.error(f'Core setting "{key}" not found, updating the file')
                    settings[key] = setting
                    changed = True

            if changed:
                self._yaml_write(settings)

            return settings

        try:
            # Attempt to fetch all key-value pairs from the settings table
            settings = {key: stg for key, stg in self.cursor.execute('SELECT * FROM settings').fetchall()}

        except sqlite3.OperationalError:
            G.error('Inconsistent config file, rebuild')
            settings = self.buildCoreSettings()

        # Check for missing keys defined in defaults and add them if necessary
        for key, setting in self.defaults.items():
            if key not in settings:
                G.error(f'Core setting "{key}" not found, updating the file')

                self.cursor.execute('INSERT INTO settings ("field", "value") VALUES (?, ?)', (key, setting))
                self.db.commit()

                # Update the local dictionary
                settings[key] = setting

        return settings

    def saveSetting(self, setting):
        """
        Persist a single setting key from the instance attribute to the DB.
        """
        self.cursor.execute('UPDATE settings SET value=? WHERE field=?', (self.__dict__[setting], setting))
        self.db.commit()


class GlobalSettings(_Settings):
    """
    Application-wide settings and resources.

    This includes Quran data access, UI styles, lexicon search, and corpus tools.
    """
    class Quran:
        """
        Quran data loader backed by the bundled SQLite database.
        """
        class Page:
            """
            Container for ayats belonging to a specific Quran page.
            """
            def __init__(self, page: int):
                self.num = page
                self.ayats = []

            def __repr__(self):
                return f'[PAGE:{self.num} == {",".join(map(repr, self.ayats))}'

        class Ayat:
            """
            Represents a single ayat, linked to its surat and page.
            """
            def __init__(self, num: int, text: str):
                self.num = num
                self.text = text
                self.surat = None
                self.page = 0

            def __repr__(self):
                return f'[{self.num}:{self.surat.num}@{self.page.num}]'

        class Surat:
            """
            Represents a surat and its metadata and ayats.
            """
            def __init__(self, num: int, name: str, name_ar: str, rev: int, place: int):
                self.num = num
                self.name = name
                self.arabic = name_ar
                self.rev = rev
                self.place = place

                self.ayats = []
                self.pages = []

            def __repr__(self):
                return f'[SURAT:{self.num} == {",".join(map(repr, self.ayats))}'

        def __init__(self):
            """
            Load the Quran DB and build surat/ayat/page mappings.
            """
            self.db = G.open_data(G.rsc_path('quran.db'), {
                'surats': ('Order', 'Name', 'Arabic', 'Revelation', 'Place', 'Verses'),
                'quran': ('Surat', 'Ayat', 'Text'),
                'pages': ('page', 'surat', 'verse'),
            })
            self.available = self.db is not None

            self.ayats = []
            self.surats = {}
            self.pages = {}
            if not self.available:
                return

            self.cursor = self.db.cursor()

            i = 1
            for name, arabic, revelation, place in self.cursor.execute(
                    'SELECT Name, Arabic, Revelation, Place FROM surats').fetchall():
                self.surats[i] = self.Surat(i, name, arabic, revelation, place)
                i += 1

            for surat, ayat, txt in self.cursor.execute('SELECT * FROM quran').fetchall():
                ayat = self.Ayat(ayat, txt)
                ayat.surat = self.surats[surat]
                self.surats[surat].ayats.append(ayat)
                self.ayats.append(ayat)

            prev_verse, prev_surat = 1, 1
            for num, surat, verse in self.cursor.execute('SELECT * FROM pages ORDER BY page ASC, surat ASC').fetchall():
                if surat != prev_surat:
                    prev_verse = 0

                if num in self.pages:
                    page = self.pages[num]
                else:
                    page = self.Page(num)
                    self.pages[num] = page

                for ayat in self.surats[surat].ayats[prev_verse:verse]:
                    page.ayats.append(ayat)
                    ayat.page = page

                self.surats[surat].pages.append(page)

                prev_verse = verse
                prev_surat = surat

        def getPageContent(self, num: int):
            """
            Group a page's ayats by surat boundaries.
            """
            page_content = [[]]
            page = self.pages[num].ayats
            previous_surat = page[0].surat.num

            for ayat in page:
                if ayat.surat.num != previous_surat:
                    page_content.append([])
                    previous_surat = ayat.surat.num

                page_content[-1].append(ayat)

            return page_content

        def getSuratContent(self, num: int):
            """
            Return a list of ayat text for a given surat number.
            """
            return [x.text for x in self.surats[num].ayats]

    class Style:
        """
        Base UI style helper; subclasses set palette and name.
        """
        name = 'Empty'
        palette = QPalette()

        def apply(self):
            """
            Apply this style to the running QApplication.
            """
            app = QApplication.instance()
            if app is None:
                return
            style = QStyleFactory.create("Fusion")
            try:
                if style is not None:
                    QApplication.setStyle(style)
                QApplication.setPalette(self.palette)
            except (SystemError, RuntimeError):
                # Guard against sporadic Qt style/palette errors in headless tests.
                return

    class Dark(Style):
        name = 'Dark Theme'
        palette = QPalette()

        darkColor = QColor(45, 45, 45)
        disabledColor = QColor(127, 127, 127)
        whiteText = QColor(169, 183, 198)
        highlight = QColor(42, 130, 218)
        palette.setColor(QPalette.ColorRole.Window, darkColor)
        palette.setColor(QPalette.ColorRole.WindowText, whiteText)
        palette.setColor(QPalette.ColorRole.Base, QColor(28, 28, 28))

        palette.setColor(QPalette.ColorRole.AlternateBase, darkColor)
        palette.setColor(QPalette.ColorRole.ToolTipBase, darkColor)
        palette.setColor(QPalette.ColorRole.ToolTipText, whiteText)
        palette.setColor(QPalette.ColorRole.Text, whiteText)

        palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Button, disabledColor)
        palette.setColor(QPalette.ColorRole.Button, darkColor)
        palette.setColor(QPalette.ColorRole.ButtonText, whiteText)
        palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabledColor)
        palette.setColor(QPalette.ColorRole.BrightText, Qt.GlobalColor.white)
        palette.setColor(QPalette.ColorRole.Link, highlight)

        palette.setColor(QPalette.ColorRole.Highlight, highlight)
        palette.setColor(QPalette.ColorRole.HighlightedText, darkColor)
        palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.HighlightedText, disabledColor)

    class Light(Style):
        name = 'Light Theme'
        palette = QPalette()
        palette.setColor(QPalette.ColorRole.Button, QColor(215, 221, 232))
        palette.setColor(QPalette.ColorRole.Highlight, QColor(42, 130, 218))
        palette.setColor(QPalette.ColorRole.HighlightedText, QColor(42, 130, 218))
        palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(255, 255, 255))
        palette.setColor(QPalette.ColorRole.ToolTipText, QColor(30, 30, 30))
        pass

    class Lexicon:
        """
        Lexicon search and HTML formatting for dictionary entries.
        """
        match_parenthesis = re.compile(r'(\(.*?\))')
        match_square_brackets = re.compile(r'(\[.*?])')

        class EntryContent:
            """
            A formatted content block for a lexicon entry.
            """
            indent = {
                '': 0,
                'a': 1,
                'b': 2
            }

            def __init__(self, type: str = '', num: str = '', content: str = ''):
                self.type = type.lower()
                self.num = num
                self._content = content

            def post_treatment(self):
                """
                Apply formatting to bracketed content and return HTML.
                """
                content = ''
                splitted_content = GlobalSettings.Lexicon.match_square_brackets.split(self._content)
                for part in splitted_content:
                    if part.startswith('['):
                        part = f'<i>{part}</i>'
                        part = part.replace('<em>', '<em class="sub">')
                    content += part
                return content.strip()

            @property
            def content(self):
                """
                Render the entry content as HTML with indentation.
                """
                return f'''<p align="justify" dir="ltr" style="margin-left:{pow(self.indent[self.type], 2) * 7}px;margin-right:10px;">
                {self.post_treatment()}
                </p>'''

            @content.setter
            def content(self, value: str):
                self._content = value

            def add_content(self, value: str):
                self._content += value

        class Entry(HTMLParser):
            """
            HTMLParser that converts lexicon XML entries into HTML snippets.
            """
            needle = -1
            ignore = None

            def __init__(self, nid: str, root: str, word: str, bword: str):
                super().__init__()

                self.nodeid = nid
                self.root = root
                self.word = word
                self.bareword = bword

                self.contents = [
                    GlobalSettings.Lexicon.EntryContent()
                ]

            def add_content(self, value):
                """
                Append normalized content to the current entry section.
                """
                nice_value = value.replace('\n', '')
                nice_value = T.Regex.space_pattern.sub(' ', nice_value)
                self.contents[-1].add_content(nice_value)

            def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
                if self.ignore:
                    return

                attrs = {a: b for a, b in attrs}
                if tag == 'sense':
                    self.contents.append(GlobalSettings.Lexicon.EntryContent(attrs['type'], attrs['n']))
                elif tag == 'hi' and attrs['rend'] == 'ital':
                    self.add_content('<em>')
                elif tag == 'ref':
                    self.add_content(f'<a href="{attrs["cref"]}">{attrs["target"]}</a> ')
                elif tag == 'foreign' and attrs['lang'] == 'ar':
                    self.add_content(f'<dfn>')
                elif tag == 'itype':
                    self.add_content('<code>')
                elif tag == 'orth' and not 'orig' in attrs:
                    self.ignore = tag
                elif tag == 'orth':
                    self.add_content('<cite>')
                elif tag == 'assumedtropical':
                    self.add_content('<samp>')
                elif tag == 'tropical':
                    self.add_content('<samp>')
                # else:
                #     print(tag, attrs)

            def handle_endtag(self, tag: str) -> None:
                if self.ignore and self.ignore == tag:
                    self.ignore = None
                    return

                if tag == 'hi':
                    self.add_content('</em>')
                elif tag == 'foreign':
                    self.add_content('</dfn>')
                elif tag == 'itype':
                    self.add_content('</code>')
                elif tag == 'orth':
                    self.add_content('</cite>')
                elif tag == 'assumedtropical':
                    self.add_content('</samp>')
                elif tag == 'tropical':
                    self.add_content('</samp>')

            def handle_data(self, data: str) -> None:
                if not self.ignore:
                    self.add_content(GlobalSettings.Lexicon.match_parenthesis.sub(r'<tt>\1</tt>', data))

            def __str__(self):
                res = ''
                for r in [T.Regex.space_pattern.sub(" ", c.content) for c in self.contents]:
                    res += f'<p align="justify" dir="ltr">{r}</p>'
                return res

        def __init__(self):
            """
            Open the lexicon DB and cache barewords/roots lists.
            """
            self.db = G.open_data(G.rsc_path('lexicon.db'), {
                'entry': ('nodeid', 'root', 'word', 'bareword', 'xml'),
            })
            self.available = self.db is not None
            self.barewords = []
            self.roots = []
            if self.available:
                self.cursor = self.db.cursor()
                self.barewords = self.fetchall_results('SELECT bareword FROM entry')
                self.roots = self.fetchall_results('SELECT DISTINCT root FROM entry')

        def fetchall_results(self, *args):
            """
            Execute a query and flatten results into a list.
            """
            res = []
            for p in self.cursor.execute(*args).fetchall():
                res.extend(p)
            return res

        def bare_search(self, needle):
            return self.fetchall_results('SELECT nodeid FROM entry WHERE bareword=?', (needle,))

        def search(self, needle):
            return self.fetchall_results('SELECT nodeid FROM entry WHERE word=?', (needle,))

        def wide_search(self, needle):
            return self.fetchall_results(f'SELECT nodeid FROM entry WHERE word LIKE "%{needle}%"')

        def wide_bare_search(self, needle):
            return self.fetchall_results(f'SELECT nodeid FROM entry WHERE bareword LIKE "%{needle}%"')

        def get_results(self, result_id: list):
            if len(result_id):
                res = []
                for node_id in result_id:
                    nid, root, word, bword, xml = \
                    self.cursor.execute('SELECT nodeid, root, word, bareword, xml FROM entry WHERE nodeid=?',
                                        (node_id,)).fetchall()[0]
                    bword = T.Arabic.reformat_hamza(bword)
                    new_entry = GlobalSettings.Lexicon.Entry(nid, root, word, bword)
                    new_entry.feed(xml)
                    res.append(str(new_entry))
                return '\n<hr/>\n'.join(res), root
            else:
                return None, None

        def find(self, needle):
            """
            Find a lexicon entry with progressively broader search strategies.
            """
            if T.Regex.arabic_harakat.findall(needle):
                res = self.search(needle)
            else:
                res = None
            if not res:
                res = self.bare_search(needle)

            no_harakat = T.Arabic.clean_harakats(needle)
            if not res and len(no_harakat) > 4:
                sub_needle = T.Arabic.clean_alif_lam(no_harakat)
                sub_needle = T.Arabic.reformat_hamza(sub_needle)
                res = self.bare_search(sub_needle)

            if not res:
                res = self.wide_search(needle)

            if not len(res):
                res = self.wide_bare_search(needle)
            return self.get_results(res)

        def find_by_root(self, needle):
            needle = T.Arabic.clean_harakats(needle)

            if needle in self.roots:
                return self.get_results(self.fetchall_results('SELECT nodeid FROM entry WHERE root=?', (needle,)))
            return None, None

        def find_deep(self, needle):
            needle = T.Arabic.reformat_hamza(needle)
            pat = re.compile(T.Arabic.wide_arabic_pattern(needle))

            def matched(value):
                return pat.search(T.Arabic.reformat_hamza(value)) is not None

            self.db.create_function('REGEXP', 1, matched)

            res = self.fetchall_results('SELECT nodeid FROM entry WHERE REGEXP(xml)')
            return self.get_results(res)

    class Corpus(QRunnable):
        """
        Background corpus processing and tagging helpers.

        Provides tokenization, scoring, and predictive parsing utilities.
        """
        name = 'Corpus'
        db_path = G.appdata_path(r"corpus.db")
        grammar_loaded = False
        predikt_loaded = False

        size = 0
        level = 5

        class Solution:
            """
            Candidate solution for a word's role/position in the corpus.
            """
            def __init__(self, word='', score=.0, role=0, pos=0, x1=0, x2=0, z=0):
                self.word = word
                self.score = score
                self.role = role
                self.position = pos
                self.x1 = x1
                self.x2 = x2
                self.z = z

                try:
                    self.id = GLOBAL.CORPUS.words_id[word][GLOBAL.CORPUS.roles[word].index(role)]
                    self.lemma = GLOBAL.CORPUS.words[self.id][2]
                except (ValueError, KeyError):
                    self.id, self.lemma = 0, ''

            def __repr__(self):
                ret = f'{self.word} ({GLOBAL.CORPUS.renote(self.score * 100)}) [{self.position}] :: '
                if isinstance(self.x1, GlobalSettings.Corpus.Solution):
                    ret += f'{self.x1.role} '
                else:
                    ret += f'{self.x1} '
                if isinstance(self.x2, GlobalSettings.Corpus.Solution):
                    ret += f'{self.x2.role} '
                else:
                    ret += f'{self.x2} '
                ret += f'{self.role}'
                if isinstance(self.z, GlobalSettings.Corpus.Solution):
                    ret += f' {self.z.role} '
                else:
                    ret += f' {self.z} '
                return ret

            def to_notify(self):
                """
                Whether this solution should be flagged as low confidence.
                """
                return GLOBAL.CORPUS.renote(self.score * 100) < 30

            def normalized_score(self):
                """
                Map raw score to a discrete severity bucket.
                """
                score = int(GLOBAL.CORPUS.renote(self.score * 100))
                if score in range(0, 16):
                    return 4
                elif score in range(16, 50):
                    return 3
                elif score in range(50, 80):
                    return 2
                elif score in range(80, 95):
                    return 1
                else:
                    return 0

        class Word:
            """
            Lightweight word representation with ancestry context.
            """
            def __init__(self, word, ancestors=('', ''), tag='', _weight=1):
                self.word = str(word)
                self.tag = tag
                self._ancestors = []
                self.tail = ''

                self.weight = _weight

                self.first_ancestor = ''
                self.last_ancestor = ''

                self.ancestors = list(ancestors)

            @property
            def ancestors(self):
                return self._ancestors

            @ancestors.setter
            def ancestors(self, value: [str]):
                self._ancestors = value
                self.first_ancestor, self.last_ancestor = value
                self.tail = ' '.join(value)

            def __repr__(self):
                res = f'"{self.word}" ({self.weight}) [{", ".join(map(str, self.ancestors))}]'
                res += f' #{hash(self)}'

                return res

            def __hash__(self):
                return hash(' '.join(self.ancestors) + self.word)

            def __eq__(self, other):
                if isinstance(other, GlobalSettings.Corpus.Word):
                    return (' '.join(self.ancestors) + self.word) == (' '.join(other.ancestors) + other.word)

                return False

        class Analyze(QRunnable):
            name = 'Analyze'

            def __init__(self, iterator, root, callback):
                self.root = root
                self.iterator = iterator

                self.cb = callback

                super().__init__()

            @staticmethod
            def log_compare(a, b):
                return math.log10(a) / math.log10(b)

            def run(self):
                # if not GLOBAL.check_grammar or not GLOBAL.CORPUS.grammar_loaded:
                self.done(self.name)
                return

                recorded = {}
                solutions = {}
                previous_word = None
                i = 0
                for pos, a2, word, n in self.iterator:
                    try:
                        recorded[(previous_word, a2, word, n)]
                        continue
                    except KeyError:
                        pass

                    if not a2 and previous_word:
                        previous_word = None

                    if (T.Regex.is_title(word) and word not in self.root.words_id) or T.Regex.is_digit(word):
                        continue

                    y, word_ids = self.root.get_word_infos(word)
                    x1, w1 = self.root.get_word_infos(previous_word)
                    x2o, w2o = x2, w2 = self.root.get_word_infos(a2)
                    if i > 0:
                        try:
                            x2, w2 = zip(*filter(lambda a: a[0] in [s.role for s in solutions[i - 1]],
                                                 zip(x2, w2)))
                        except ValueError:
                            pass

                    z, wz = self.root.get_word_infos(n)

                    solutions[i] = [self.root.Solution(word, pos=i, role=y[-1])]
                    fail = True

                    for a in x1:
                        for b in x2:

                            for d in z:
                                best_suggestion_idx = np.argsort(self.root.grammar[a, b, :, d])[::-1][0]
                                best_suggestion_score = self.root.grammar[a, b, best_suggestion_idx, d]
                                best_current_score = 0

                                for c in y:
                                    best_current_score = max(self.root.grammar[a, b, c, d], best_current_score)
                                    if self.root.grammar[a, b, c, d]:
                                        if best_suggestion_score:
                                            note = self.log_compare(self.root.grammar[a, b, c, d], best_suggestion_score)
                                            if note > solutions[i][-1].score:
                                                solutions[i].append(self.root.Solution(
                                                    word, score=note, role=c,
                                                    pos=i, x1=a, x2=b, z=d
                                                ))
                                            if note == 1:
                                                fail = False
                                    else:
                                        fail = True

                    progress_factor = 1.5
                    degress_factor = 0.95
                    if fail:
                        # print(f'{word} : FALLBACK...')
                        for d in z:
                            for b in x2o:
                                for c in y:
                                    u, j = np.amax(self.root.grammar[:, b, c, d]), np.amax(self.root.grammar[:, b, :, d], axis=(0, 1))
                                    if j:
                                        if u:
                                            res = self.log_compare(u, j)
                                            if res > solutions[i][-1].score:
                                                solutions[i].append(self.root.Solution(
                                                    word, score=res, role=c,
                                                    pos=i, x1=np.argmax(self.root.grammar[:, b, c, d]), x2=b, z=d
                                                ))
                        for sc in word_ids:
                            for sb in w2o:
                                if (sb, sc) in self.root.predict_ancestors:
                                    # print('found', word)
                                    solutions[i][-1].score = min(solutions[i][-1].score * progress_factor, 1)
                                elif sb in w2:
                                    solutions[i][-1].score *= degress_factor
                                    break
                            else:
                                continue
                            break

                    if i > 0:
                        solutions[i][-1].x2 = solutions[i - 1][-1]
                        solutions[i - 1][-1].z = solutions[i][-1]
                        if i > 1:
                            solutions[i][-1].x1 = solutions[i - 2][-1]

                    bests = [t for t in sorted(solutions[i], key=lambda x: x.score, reverse=True)]
                    recorded[(previous_word, a2, word, n)] = bests[0]
                    previous_word = a2

                    i += 1

                self.cb(recorded)
                self.done(self.name)

        class Loader:
            @staticmethod
            def read_rows(semaphore, db_path, *queries):
                semaphore.acquire()
                try:
                    connector = G.open_data(db_path, {})
                    if connector is not None:
                        with closing(connector):
                            return [connector.execute(query).fetchall() for query in queries]
                except sqlite3.Error:
                    G.warning('Could not read the optional legacy corpus.')
                finally:
                    semaphore.release()

            class Words(QRunnable):
                name = 'CorpusLoaderWords'

                def __init__(self, semaphore, db_path, callback):
                    self.semaphore = semaphore
                    self.db_path = db_path
                    self.cb = callback

                    super().__init__()

                def run(self):
                    rows = GlobalSettings.Corpus.Loader.read_rows(
                        self.semaphore, self.db_path,
                        'SELECT * FROM dict ORDER BY weight ASC',
                        f'SELECT * FROM predikt WHERE w>{GlobalSettings.Corpus.level} ORDER BY w ASC',
                    )
                    if rows is None:
                        self.done(self.name)
                        return
                    data, predikt_data = rows

                    words = {'': (0, 0, '', 0)}
                    lemmas = {}
                    roles = {}
                    words_id = {}

                    words.update({word_id: (word, role, lemma, weight) for word_id, word, role, lemma, weight in data})
                    for word_id, word, role, lemma, weight in data:
                        try:
                            new_lemma = word if lemma in ('', 0) else (lemma if isinstance(lemma, str) else words[lemma][0])
                            lemmas[new_lemma][role] = word_id
                        except KeyError:
                            lemmas[new_lemma] = {role: word_id}

                        try:
                            roles[word].append(role)
                            words_id[word].append(word_id)
                        except KeyError:
                            roles[word] = [role]
                            words_id[word] = [word_id]

                    self.cb(predikt_data, words, lemmas, roles, words_id,
                            {word_id: word for word_id, word, role, lemma, weight in data})

                    self.done(self.name)

            class Grammar(QRunnable):
                name = 'CorpusLoaderGrammar'

                def __init__(self, semaphore, db_path, grammar, callback):
                    self.semaphore = semaphore
                    self.db_path = db_path
                    self.grammar = grammar
                    self.cb = callback

                    super().__init__()

                def run(self):
                    self.semaphore.acquire()
                    connector = sqlite3.connect(self.db_path)
                    cursor = connector.cursor()

                    data = cursor.execute(f'SELECT * FROM grammar WHERE w>{GlobalSettings.Corpus.level}').fetchall()
                    connector.close()
                    self.semaphore.release()

                    for x1, x2, y, z, w in data:
                        self.grammar[x1, x2, y, z] = w

                    self.done(self.name)

            class PrediktAncestor(QRunnable):
                name = 'CorpusLoaderPrediktAncestor'

                def __init__(self, semaphore, db_path, callback):
                    self.semaphore = semaphore
                    self.db_path = db_path
                    self.cb = callback

                    super().__init__()

                def run(self):
                    rows = GlobalSettings.Corpus.Loader.read_rows(
                        self.semaphore, self.db_path,
                        f'SELECT * FROM predikt WHERE w>{GlobalSettings.Corpus.level} ORDER BY w ASC',
                    )
                    if rows is None:
                        self.done(self.name)
                        return
                    data, = rows

                    res = {}

                    for x1, x2, word_id, w in data:
                        try:
                            res[(x1, x2)].append(word_id)
                        except KeyError:
                            res[(x1, x2)] = [word_id]

                    self.cb(res)
                    self.done(self.name)

            class Predikt(QRunnable):
                name = 'CorpusLoaderPredikt'

                def __init__(self, predikt_data, words, callback):
                    self.predikt_data = predikt_data
                    self.words = words
                    self.cb = callback

                    super().__init__()

                def run(self):
                    words_tail_last_word = {}
                    wide_range = {}

                    for x1, x2, word_id, w in self.predikt_data:
                        try:
                            w1, w2, y = self.words[x1][0], self.words[x2][0], self.words[word_id][0]
                            word = GlobalSettings.Corpus.Word(y, ancestors=[w1, w2], _weight=w)
                        except KeyError:
                            continue

                        try:
                            if word.last_ancestor in words_tail_last_word:
                                words_tail_last_word[word.last_ancestor].append(word)
                            else:
                                words_tail_last_word[word.last_ancestor] = [word]

                        except IndexError:
                            # no ancestor
                            pass

                        try:
                            if len(word.word) <= 2:
                                raise IndexError

                            for chr in range(1, len(word.word)):
                                if word.word[:chr] in wide_range:
                                    wide_range[word.word[:chr]].append(word)
                                else:
                                    wide_range[word.word[:chr]] = [word]

                        except IndexError:
                            pass

                    self.cb(words_tail_last_word, wide_range)
                    self.done(self.name)

        def __init__(self):
            self.words = {}
            self.lemmas = {}
            self.roles = {}
            self.words_id = {}

            self.unique_words = {}

            con = G.open_data(self.db_path, {
                'morphs': ('name',),
                'dict': ('weight',),
                'predikt': ('w',),
            })
            self.available = con is not None
            self.morphs = []
            if self.available:
                self.morphs = [name for (name,) in con.execute('SELECT name FROM morphs')]
                con.close()
            self.size = len(self.morphs)

            # self.grammar = np.zeros(shape=(self.size, self.size, self.size, self.size), dtype=np.int32)
            self.grammar = None

            self.predict_ancestors = {}
            self.predict_after = {}
            self.predict_roles = {}

            self.predikt_words_tail = {}
            self.predikt_wide = {}

            self.recorded = {}

            super().__init__()
            self.setAutoDelete(False)

        def get_words_data(self, predikt_data, words, lemmas, roles, words_id, unique_words):
            self.words.update(words)
            self.lemmas.update(lemmas)
            self.roles.update(roles)
            self.words_id.update(words_id)
            self.unique_words.update(unique_words)

            self.predict_roles.update({
                (x1, x2, self.words[word_id][1]): word_id
                for x1, x2, word_id, w in predikt_data
            })

            for x1, x2, word_id, w in predikt_data:
                try:
                    self.predict_after[(x1, self.words[word_id][1])].append(x2)
                except KeyError:
                    self.predict_after[(x1, self.words[word_id][1])] = [x2]

            POOL.start(
                self.Loader.Predikt(
                    predikt_data[::-1],
                    words,
                    self.get_predikt_data
                ),
                priority=5
            )

            self.recorded.clear()
            self.grammar_loaded = True

        def get_grammar_data(self, data):
            self.grammar = data

        def get_predikt_ancestors_data(self, data):
            self.predict_ancestors.update(data)

        def get_predikt_data(self, words_tail, wide_range):
            self.predikt_words_tail.update(words_tail)
            self.predikt_wide.update(wide_range)

            self.predikt_loaded = True

        def init(self):
            if not self.available:
                return
            semaphore = QSemaphore(1)

            POOL.start(
                self.Loader.Words(
                    semaphore,
                    self.db_path,
                    self.get_words_data
                ),
                priority=5
            )

            # POOL.start(
            #     self.Loader.Grammar(
            #         semaphore,
            #         self.db_path,
            #         self.grammar,
            #         self.get_grammar_data
            #     ),
            #     priority=5
            # )

            POOL.start(
                self.Loader.PrediktAncestor(
                    semaphore,
                    self.db_path,
                    self.get_predikt_ancestors_data
                ),
                priority=5
            )

        def get_word_infos(self, word):
            try:
                x = self.roles[word]
                w = self.words_id[word]
            except KeyError:
                x, w = [0], [0]
            return x, w

        def get_solutions(self, record):
            self.recorded.update(record)

        def get_solution(self, a1, a2, word, n) -> Solution:
            try:
                assert GLOBAL.check_grammar
                return self.recorded[(a1, a2, word, n)]
            except (KeyError, AssertionError):
                pass

        def upvote_grammar(self, x1, x2, y, z):
            return
            # self.grammar[x1, x2, y, z] += np.amax(self.grammar[x1, x2, :, z])
            # connector = sqlite3.connect(self.db_path)
            # cursor = connector.cursor()
            # cursor.execute('UPDATE grammar SET w=? WHERE x1=? AND x2=? AND y=? AND z=?',
            #                (int(self.grammar[x1, x2, y, z]), x1, x2, y, z))
            # connector.commit()
            # connector.close()

        @staticmethod
        def renote(n):
            ramp = 1.75
            return (pow(n, ramp) / (pow(100, ramp) / 100)) * (1 - n / 100) + \
                (1 - math.cos(pow(n, pow(n, .5) / 10) / (100 / math.pi))) * 50 * (n / 100)

        def solve(self, x1, x2, y, z):
            s = self.get_solution(x1, x2, y, z)

            if not s:
                return

            scale = 3
            lemma = self.words[s.lemma][0]
            if lemma:
                lemmas = self.lemmas[lemma]
            else:
                lemmas = {}

            candidates = {
                'lemma': [],
                'roles': [],
                'ancestors': []
            }

            x1 = s.x1 if isinstance(s.x1, self.Solution) else self.Solution(role=s.x1)
            x2 = s.x2 if isinstance(s.x2, self.Solution) else self.Solution(role=s.x2)
            z = s.z if isinstance(s.z, self.Solution) else self.Solution(role=s.z)

            lems = set()
            try:
                for word_id in self.words_id[s.word]:
                    lems.add(self.words[self.words[word_id][2]][0])
            except KeyError:
                pass
            if 0 in lems:
                lems.remove(0)
                lems.add(s.word)
            for lem in lems:
                try:
                    lemmas.update(self.lemmas[lem])
                except KeyError:
                    pass

            suggestions = [s.word]

            cnt = 1
            for alt in filter(lambda x: self.grammar[x1.role, x2.role, x, z.role],
                              reversed(np.argsort(self.grammar[x1.role, x2.role, :, z.role]))):
                if alt in lemmas:
                    if cnt > 3:
                        break
                    word = self.words[lemmas[alt]][0].lower()
                    if word not in suggestions:
                        candidates['lemma'].append(word)
                        suggestions.append(word)
                        cnt += 1

            try:
                w1 = self.words_id[x1.word][self.roles[x1.word].index(x1.role)]
            except (ValueError, KeyError):
                w1 = ''
            try:
                w2 = self.words_id[x2.word][self.roles[x2.word].index(x2.role)]
            except (ValueError, KeyError):
                w2 = ''

            cnt = 1
            for alt in filter(lambda x: x, reversed(np.argsort(self.grammar[x1.role, x2.role, :, z.role]))):
                if (w1, w2, alt) in self.predict_roles:
                    if cnt > scale:
                        break
                    word = self.words[self.predict_roles[(w1, w2, alt)]][0].lower()
                    if word not in suggestions:
                        candidates['roles'].append(word)
                        suggestions.append(word)
                        cnt += 1

            ancestors = []

            try:
                if (w1, w2) in self.predict_ancestors:
                    for alt in reversed(self.predict_ancestors[(w1, w2)]):
                        word = self.words[alt][0].lower()
                        if word not in suggestions:
                            ancestors.append(word)
            except KeyError:
                pass

            successors = []
            valids = set([alt for alt in filter(lambda x: self.grammar[x1.role, x2.role, x, z.role], reversed(np.argsort(self.grammar[x1.role, x2.role, :, z.role])))])
            try:
                if (w2, z.role) in self.predict_after:
                    for pre in sorted(self.predict_after[(w2, z.role)], key=lambda x: self.words[x][3], reverse=True):
                        if self.words[pre][1] in valids:
                            word = self.words[pre][0]
                            if word not in suggestions:
                                successors.append(word)
            except KeyError:
                pass

            matching = []
            for a in ancestors:
                if a in successors:
                    matching.append(a)
                    if a not in suggestions:
                        suggestions.append(a)

            candidates['ancestors'] = matching[:scale]

            if not len(candidates['lemma']) and not len(candidates['roles']) and not len(candidates['ancestors']):
                return None

            return candidates

        def predict(self, w1, w2, word, greedy=True):
            if not self.predikt_loaded:
                return ''

            res = ''
            tail = ' '.join((w1, w2,))

            # print(f'trying to predict... "{tail}"..."{word}"')

            try:
                candidates = self.predikt_wide[word]
                # sort_by_tense(candidates)
                results = filter(lambda x: x.tail.endswith(tail), candidates)

                try:
                    res = next(results).word

                except StopIteration:
                    if not greedy:
                        raise KeyError

            except KeyError:
                # print("= CANT FIND WORD AND TAIL")
                # both word first letter and tail can't be found

                try:
                    target = self.Word(word, (w1, w2))
                    candidates = self.predikt_words_tail[target.last_ancestor]
                    # sort_by_tense(candidates)
                    results = filter(lambda x: x.word.startswith(word), candidates)

                    try:
                        res = next(results).word

                    except StopIteration:
                        res = self.predikt_wide[word][0].word
                        raise KeyError

                except (IndexError, KeyError):
                    pass
                    # print('CANT FIND LAST ANCESTOR ONLY')

            return res

    themes = {
        'dark': Dark(),
        'light': Light()
    }

    defaults = {
        'lang': 'en',
        'theme': 'light',
        'verbose_level': G.__debug_level__,
        'toolbar': True,
        'text_toolbar': False,
        'toolbar_size': 35,
        'text_toolbar_size': 20,
        'last_file': '',
        'default_path': G.abs_path(),
        'update_default_path': True,
        'auto_load': False,
        'audio_input_device': G.audio_input_devices_names[0] if G.audio_input_devices_names else '',
        'audio_record_path': G.user_path('Music/.typer_records'),
        'audio_sample_rate': 16000,
        'minimum_word_length': 2,
        'arabic_font_family': 'Arial',
        'latin_font_family': 'Arial',
        'font_size': 14,
        'check_grammar': False,
        'check_fast_typing': True,
        'grammar_provider': 'languagetool',
        'grammar_autostart': True,
        'grammar_server_host': '127.0.0.1',
        'grammar_server_port': 8081,
        'grammar_http_timeout': 2.5,
        'grammar_ignored_rules': '',
        'grammar_highlight_major': '#2F7BFF',
        'grammar_highlight_minor': '#26C281',
        'grammar_highlight_info': '#9AA0A6',
        'grammar_underline_weight': 2.0,
        'grammar_min_block_len': 20,
        'grammar_max_block_len': 4000,
        'grammar_use_document_lang': True,
        'grammar_doc_detect_delay_ms': 800,
        'grammar_doc_detect_min_len': 200,
        'grammar_doc_detect_max_len': 2000,
        'languagetool_home': G.abs_path('tools/LanguageTool'),
        'shortcuts': json.loads(json.dumps(G.SHORTCUT_DEFAULTS)),
        'special_styles': [],
        'tahsin': {
            'General': {
                'host': 'localhost',
                'port': 11434,
                'auto_correct': True,
                'temperature_inc': 0.2
            },
            'LLM': {
                'model': 'gemma3',
                'system': 'You answer the best you can in french. Never add english translation to your answer.',
                'temperature': 0.0,
                'use_previous': True
            },
            'OLLAMA_PARAMS': {
                'mirostat': 2,
                'num_ctx': 2048
            }
        }
    }

    yaml_sections = [
        ('general', (
            'lang',
            'theme',
            'verbose_level',
        )),
        ('ui', (
            'toolbar',
            'text_toolbar',
            'toolbar_size',
            'text_toolbar_size',
            'arabic_font_family',
            'latin_font_family',
            'font_size',
        )),
        ('files', (
            'last_file',
            'default_path',
            'update_default_path',
            'auto_load',
        )),
        ('audio', (
            'audio_input_device',
            'audio_record_path',
            'audio_sample_rate',
        )),
        ('typing', (
            'minimum_word_length',
            'check_grammar',
            'check_fast_typing',
        )),
        ('grammar', (
            'grammar_provider',
            'grammar_autostart',
            'grammar_server_host',
            'grammar_server_port',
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
            'languagetool_home',
        )),
    ]

    step = pyqtSignal(int, str)
    loaded = pyqtSignal()

    def create_db_link(self):
        # Global settings are stored in a YAML file, not in sqlite
        return

    def _yaml_read(self) -> dict:
        if not os.path.isfile(self.filename):
            return {}

        def parse_value(value: str):
            if value.startswith('"') and value.endswith('"'):
                try:
                    return json.loads(value)
                except json.JSONDecodeError:
                    return value[1:-1]

            if value.startswith("'") and value.endswith("'"):
                return value[1:-1].replace("''", "'")

            lower = value.lower()
            if lower in ('true', 'yes', 'on'):
                return True
            if lower in ('false', 'no', 'off'):
                return False
            if lower in ('null', 'none', '~'):
                return None

            if re.fullmatch(r'[-+]?\d+', value):
                return int(value)
            if re.fullmatch(r'[-+]?(?:\d*\.\d+|\d+\.\d*)(?:[eE][-+]?\d+)?|[-+]?\d+[eE][-+]?\d+', value):
                return float(value)

            return value

        def strip_comment(line: str) -> str:
            in_single = False
            in_double = False
            for i, ch in enumerate(line):
                if ch == "'" and not in_double:
                    in_single = not in_single
                elif ch == '"' and not in_single:
                    in_double = not in_double
                elif ch == '#' and not in_single and not in_double:
                    return line[:i]
            return line

        tree = {}
        section = None
        subsection = None
        with open(self.filename, mode='r', encoding='utf-8') as f:
            for raw in f.readlines():
                cleaned = strip_comment(raw).rstrip()
                if not cleaned:
                    continue

                indent = len(raw) - len(raw.lstrip(' '))
                line = cleaned.strip()

                if line.endswith(':') and line.count(':') == 1:
                    key = line[:-1].strip()
                    if not key:
                        continue

                    if indent == 0:
                        section = key
                        subsection = None
                        tree.setdefault(section, {})
                    elif indent == 2 and section:
                        subsection = key
                        if isinstance(tree.get(section), dict):
                            tree[section].setdefault(subsection, {})
                    continue

                if ':' not in line:
                    continue

                key, value = line.split(':', 1)
                key = key.strip()
                value = value.strip()

                if not key:
                    continue

                parsed = parse_value(value)

                if indent == 0:
                    tree[key] = parsed
                    section = None
                    subsection = None
                elif indent == 2 and section:
                    if isinstance(tree.get(section), dict):
                        tree[section][key] = parsed
                elif indent == 4 and section and subsection:
                    if isinstance(tree.get(section), dict) and isinstance(tree[section].get(subsection), dict):
                        tree[section][subsection][key] = parsed

        settings = {}
        section_keys = {name: keys for name, keys in self.yaml_sections}
        for section_name, keys in self.yaml_sections:
            if section_name in tree and isinstance(tree[section_name], dict):
                for key in keys:
                    if key in tree[section_name]:
                        settings[key] = tree[section_name][key]

        for key, value in tree.items():
            if key in self.defaults and key != 'tahsin':
                settings[key] = value

        if isinstance(tree.get('tahsin'), dict):
            settings['tahsin'] = tree['tahsin']

        if isinstance(tree.get('special_styles'), dict):
            styles = []
            for _, style in tree['special_styles'].items():
                if isinstance(style, dict):
                    styles.append(style)
            settings['special_styles'] = styles

        for key, value in tree.items():
            if key not in section_keys and key not in self.defaults and key not in ('tahsin', 'misc'):
                settings[key] = value

        # Merge misc section keys into top-level settings.
        if isinstance(tree.get('misc'), dict):
            for key, value in tree['misc'].items():
                if key not in settings:
                    settings[key] = value

        return settings

    def _yaml_write(self, settings: dict):
        def format_value(val):
            if isinstance(val, bool):
                return 'true' if val else 'false'
            if val is None:
                return 'null'
            if isinstance(val, (int, float)):
                return str(val)
            return json.dumps(str(val))

        section_map = {}
        for section, keys in self.yaml_sections:
            for key in keys:
                section_map[key] = section

        lines = []
        handled = set()

        for section, keys in self.yaml_sections:
            section_lines = []
            for key in keys:
                if key in settings:
                    section_lines.append(f'  {key}: {format_value(settings[key])}')
                    handled.add(key)

            if section_lines:
                lines.append(f'{section}:')
                lines.extend(section_lines)
                lines.append('')

        tahsin = settings.get('tahsin')
        tahsin_defaults = self.defaults.get('tahsin', {})
        if isinstance(tahsin, dict):
            lines.append('tahsin:')
            handled.add('tahsin')

            if isinstance(tahsin_defaults, dict) and tahsin_defaults:
                section_order = list(tahsin_defaults.keys())
            else:
                section_order = list(tahsin.keys())

            for subsec in section_order:
                if subsec not in tahsin:
                    continue
                subdata = tahsin.get(subsec, {})
                if isinstance(subdata, dict):
                    lines.append(f'  {subsec}:')
                    if isinstance(tahsin_defaults, dict) and isinstance(tahsin_defaults.get(subsec), dict):
                        key_order = list(tahsin_defaults[subsec].keys())
                    else:
                        key_order = list(subdata.keys())
                    for key in key_order:
                        if key in subdata:
                            lines.append(f'    {key}: {format_value(subdata[key])}')
                else:
                    lines.append(f'  {subsec}: {format_value(subdata)}')

            for subsec, subdata in tahsin.items():
                if subsec in section_order:
                    continue
                if isinstance(subdata, dict):
                    lines.append(f'  {subsec}:')
                    for key, val in subdata.items():
                        lines.append(f'    {key}: {format_value(val)}')
                else:
                    lines.append(f'  {subsec}: {format_value(subdata)}')

            lines.append('')

        shortcuts = settings.get('shortcuts')
        shortcuts_defaults = self.defaults.get('shortcuts', {})
        if isinstance(shortcuts, dict):
            lines.append('shortcuts:')
            handled.add('shortcuts')

            if isinstance(shortcuts_defaults, dict) and shortcuts_defaults:
                shortcut_order = list(shortcuts_defaults.keys())
            else:
                shortcut_order = list(shortcuts.keys())

            for key in shortcut_order:
                if key in shortcuts:
                    lines.append(f'  {key}: {format_value(shortcuts[key])}')

            for key, val in shortcuts.items():
                if key in shortcut_order:
                    continue
                lines.append(f'  {key}: {format_value(val)}')

            lines.append('')

        special_styles = settings.get('special_styles')
        if isinstance(special_styles, list):
            lines.append('special_styles:')
            handled.add('special_styles')
            for idx, item in enumerate(special_styles, start=1):
                if not isinstance(item, dict):
                    continue
                key = f'item_{idx}'
                lines.append(f'  {key}:')
                for field in ('name', 'shortcut', 'action', 'toggle', 'color', 'html', 'smart_space'):
                    if field not in item:
                        continue
                    value = item.get(field)
                    if value is None:
                        continue
                    if isinstance(value, str) and not value:
                        continue
                    lines.append(f'    {field}: {format_value(value)}')
            lines.append('')

        extra_items = {key: settings[key] for key in settings.keys() if key not in handled and key != 'misc'}
        if isinstance(settings.get('misc'), dict):
            for key, value in settings['misc'].items():
                if key not in handled and key not in extra_items:
                    extra_items[key] = value

        if extra_items:
            lines.append('misc:')
            for key in sorted(extra_items.keys()):
                lines.append(f'  {key}: {format_value(extra_items[key])}')
            lines.append('')

        if lines and lines[-1] == '':
            lines.pop()

        tmp_fd, tmp_name = tempfile.mkstemp(prefix='config_', suffix='.yaml', dir=os.path.dirname(self.filename))
        try:
            with os.fdopen(tmp_fd, mode='w', encoding='utf-8') as f:
                f.write('\n'.join(lines))
                f.write('\n')
            os.replace(tmp_name, self.filename)
        finally:
            if os.path.isfile(tmp_name):
                os.remove(tmp_name)

    def _read_legacy_db(self) -> dict:
        if not os.path.isfile(self.legacy_filename):
            return {}

        try:
            db = sqlite3.connect(self.legacy_filename)
            cursor = db.cursor()
            settings = {key: stg for key, stg in cursor.execute('SELECT * FROM settings').fetchall()}
            db.close()
            return settings
        except sqlite3.Error:
            return {}

    def _read_legacy_tahsin_cfg(self) -> dict:
        legacy_path = G.abs_path('tahsin.cfg')
        if not os.path.isfile(legacy_path):
            return {}

        try:
            import configparser
            config = configparser.ConfigParser()
            config.read(legacy_path)
            result = {}
            for section in config.sections():
                options = {}
                for option in config.options(section):
                    raw = config.get(section, option)
                    try:
                        options[option] = int(raw)
                        continue
                    except ValueError:
                        pass
                    try:
                        options[option] = float(raw)
                        continue
                    except ValueError:
                        pass
                    lower = raw.lower()
                    if lower in ('true', 'yes', 'on'):
                        options[option] = True
                    elif lower in ('false', 'no', 'off'):
                        options[option] = False
                    else:
                        options[option] = raw
                result[section] = options
            return result
        except Exception:
            return {}

    def buildCoreSettings(self):
        settings = dict(self.defaults)
        self._yaml_write(settings)
        return settings

    def loadCoreSettings(self) -> dict:
        settings = self._yaml_read()

        if not settings:
            legacy = self._read_legacy_db()
            if legacy:
                settings = legacy
                self._yaml_write(settings)
            else:
                settings = dict(self.defaults)
                self._yaml_write(settings)

        changed = False
        for key, default_value in self.defaults.items():
            if key == 'tahsin':
                if not isinstance(settings.get('tahsin'), dict):
                    legacy_tahsin = self._read_legacy_tahsin_cfg()
                    if legacy_tahsin:
                        settings['tahsin'] = legacy_tahsin
                    else:
                        G.error('Core setting "tahsin" not found, updating the file')
                        settings['tahsin'] = json.loads(json.dumps(default_value))
                    changed = True
                else:
                    for section, section_defaults in default_value.items():
                        if section not in settings['tahsin'] or not isinstance(settings['tahsin'][section], dict):
                            settings['tahsin'][section] = json.loads(json.dumps(section_defaults))
                            changed = True
                            continue
                        for opt_key, opt_value in section_defaults.items():
                            if opt_key not in settings['tahsin'][section]:
                                settings['tahsin'][section][opt_key] = opt_value
                                changed = True
                continue
            if key == 'shortcuts':
                if not isinstance(settings.get('shortcuts'), dict):
                    G.error('Core setting "shortcuts" not found, updating the file')
                    settings['shortcuts'] = json.loads(json.dumps(default_value))
                    changed = True
                else:
                    for shortcut_key, shortcut_val in default_value.items():
                        if shortcut_key not in settings['shortcuts']:
                            settings['shortcuts'][shortcut_key] = shortcut_val
                            changed = True
                continue
            if key == 'special_styles':
                raw_styles = settings.get('special_styles')
                if isinstance(raw_styles, str):
                    try:
                        parsed = json.loads(raw_styles)
                    except (TypeError, json.JSONDecodeError):
                        parsed = []
                    raw_styles = parsed
                if isinstance(raw_styles, dict):
                    raw_styles = list(raw_styles.values())
                if not isinstance(raw_styles, list):
                    raw_styles = []
                settings['special_styles'] = raw_styles
                continue

            if key not in settings:
                G.error(f'Core setting "{key}" not found, updating the file')
                settings[key] = default_value
                changed = True

        audio_devices = G.audio_input_devices_names
        if settings.get('audio_input_device') not in audio_devices:
            settings['audio_input_device'] = audio_devices[0] if audio_devices else ''
            changed = True

        if changed:
            self._yaml_write(settings)

        return settings

    def __init__(self):
        self.QURAN = GlobalSettings.Quran()
        self.LEXICON = None
        self.CORPUS = GlobalSettings.Corpus()

        super().__init__()
        self.filename = G.appdata_path('config.yaml')
        self.legacy_filename = G.appdata_path('config.db')

        self.lang = self.defaults['lang']
        self.theme = self.defaults['theme']
        self.verbose_level = self.defaults['verbose_level']
        self.toolbar = self.defaults['toolbar']
        self.text_toolbar = self.defaults['text_toolbar']
        self.toolbar_size = self.defaults['toolbar_size']
        self.text_toolbar_size = self.defaults['text_toolbar_size']
        self.last_file = self.defaults['last_file']
        self.default_path = self.defaults['default_path']
        self.auto_load = self.defaults['auto_load']
        self.update_default_path = self.defaults['update_default_path']

        self.audio_input_device = self.defaults['audio_input_device']
        self.audio_record_path = self.defaults['audio_record_path']
        self.audio_sample_rate = self.defaults['audio_sample_rate']
        self.audio_record_epoch = 0

        self.minimum_word_length = self.defaults['minimum_word_length']

        self.arabic_font_family = self.defaults['arabic_font_family']
        self.latin_font_family = self.defaults['latin_font_family']
        self.font_size = self.defaults['font_size']
        self.check_grammar = self.defaults['check_grammar']
        self.check_fast_typing = self.defaults['check_fast_typing']
        self.grammar_provider = self.defaults['grammar_provider']
        self.grammar_autostart = self.defaults['grammar_autostart']
        self.grammar_server_host = self.defaults['grammar_server_host']
        self.grammar_server_port = self.defaults['grammar_server_port']
        self.grammar_http_timeout = self.defaults['grammar_http_timeout']
        self.grammar_ignored_rules = self.defaults['grammar_ignored_rules']
        self.grammar_highlight_major = self.defaults['grammar_highlight_major']
        self.grammar_highlight_minor = self.defaults['grammar_highlight_minor']
        self.grammar_highlight_info = self.defaults['grammar_highlight_info']
        self.grammar_underline_weight = self.defaults['grammar_underline_weight']
        self.grammar_min_block_len = self.defaults['grammar_min_block_len']
        self.grammar_max_block_len = self.defaults['grammar_max_block_len']
        self.grammar_use_document_lang = self.defaults['grammar_use_document_lang']
        self.grammar_doc_detect_delay_ms = self.defaults['grammar_doc_detect_delay_ms']
        self.grammar_doc_detect_min_len = self.defaults['grammar_doc_detect_min_len']
        self.grammar_doc_detect_max_len = self.defaults['grammar_doc_detect_max_len']
        self.languagetool_home = self.defaults['languagetool_home']
        self.shortcuts = json.loads(json.dumps(self.defaults['shortcuts']))
        self.special_styles = json.loads(json.dumps(self.defaults['special_styles']))

        self.tahsin = ConfigObject(self.defaults['tahsin'])

        # Avoid importing tools.Audio here to prevent circular imports during
        # module initialization. This will be set when audio paths are configured.
        self.AUDIOMAP = None

    def setTheme(self, theme):
        self.theme = theme
        self.themes[self.theme].apply()

        self.step.emit(100, f'Theme "{self.theme}" loaded')

    def setLang(self, lang: str):
        self.lang = lang
        G.load_lang(lang)
        self.step.emit(100, f'Lang "{self.lang}" loaded')

    def setLastFile(self, filename: str):
        self.last_file = filename
        self.saveSetting('last_file')

        self.setDefaultPath(filename)

    def setDefaultPath(self, filename: str):
        if self.update_default_path:
            self.default_path = os.path.dirname(filename)
            self.saveSetting('default_path')

    def setAudioRecordPath(self, path: str):
        self.audio_record_path = path

        if os.path.isdir(self.audio_record_path):
            self.audio_record_epoch = int(os.stat(self.audio_record_path).st_ctime)
            # Lazy import to avoid circular import with tools.Audio.
            from tools import Audio as _Audio
            self.AUDIOMAP = _Audio.AudioMap(self.audio_record_path)

    def loadSettings(self):
        settings = self.loadCoreSettings()

        self.setTheme(settings['theme'])

        self.lang = settings['lang']
        G.load_lang(self.lang)
        self.LEXICON = GlobalSettings.Lexicon()

        raw_verbose = settings.get('verbose_level', self.defaults['verbose_level'])
        if isinstance(raw_verbose, str):
            level_map = {
                'critical': logging.CRITICAL,
                'error': logging.ERROR,
                'warning': logging.WARNING,
                'info': logging.INFO,
                'debug': logging.DEBUG,
                'silent': logging.NOTSET,
            }
            raw_verbose = level_map.get(raw_verbose.lower(), self.defaults['verbose_level'])
        self.verbose_level = int(raw_verbose)
        G.__debug_level__ = self.verbose_level
        G.logger.setLevel(self.verbose_level)

        self.default_path = settings['default_path']

        self.auto_load = bool(settings['auto_load'])
        self.last_file = settings['last_file']

        if self.auto_load and not os.path.isfile(self.last_file):
            self.last_file = ''

        self.update_default_path = bool(settings['update_default_path'])
        self.toolbar = bool(settings['toolbar'])
        self.text_toolbar = bool(settings['text_toolbar'])
        self.toolbar_size = int(settings.get('toolbar_size', self.defaults['toolbar_size']))
        self.text_toolbar_size = int(settings.get('text_toolbar_size', self.defaults['text_toolbar_size']))

        self.setAudioRecordPath(settings['audio_record_path'])
        audio_device = settings.get('audio_input_device', '')
        if audio_device not in G.audio_input_devices:
            audio_device = G.audio_input_devices_names[0] if G.audio_input_devices_names else ''
        self.audio_input_device = audio_device
        self.audio_sample_rate = settings['audio_sample_rate']

        self.minimum_word_length = int(settings['minimum_word_length'])

        self.arabic_font_family = settings['arabic_font_family']
        self.latin_font_family = settings['latin_font_family']
        G.__ar_font__ = self.arabic_font_family
        G.__la_font__ = self.latin_font_family

        self.font_size = int(settings['font_size'])
        G.__font_size__ = self.font_size

        self.CORPUS.init()
        self.check_grammar = bool(settings['check_grammar'])
        self.check_fast_typing = bool(settings['check_fast_typing'])
        self.grammar_provider = settings.get('grammar_provider', self.defaults['grammar_provider'])
        self.grammar_autostart = bool(settings.get('grammar_autostart', self.defaults['grammar_autostart']))
        self.grammar_server_host = str(settings.get('grammar_server_host', self.defaults['grammar_server_host']))
        self.grammar_server_port = int(settings.get('grammar_server_port', self.defaults['grammar_server_port']))
        self.grammar_http_timeout = float(settings.get('grammar_http_timeout', self.defaults['grammar_http_timeout']))
        self.grammar_ignored_rules = settings.get('grammar_ignored_rules', self.defaults['grammar_ignored_rules'])
        self.grammar_highlight_major = settings.get('grammar_highlight_major', self.defaults['grammar_highlight_major'])
        self.grammar_highlight_minor = settings.get('grammar_highlight_minor', self.defaults['grammar_highlight_minor'])
        self.grammar_highlight_info = settings.get('grammar_highlight_info', self.defaults['grammar_highlight_info'])
        self.grammar_underline_weight = float(settings.get('grammar_underline_weight', self.defaults['grammar_underline_weight']))
        self.grammar_min_block_len = int(settings.get('grammar_min_block_len', self.defaults['grammar_min_block_len']))
        self.grammar_max_block_len = int(settings.get('grammar_max_block_len', self.defaults['grammar_max_block_len']))
        self.grammar_use_document_lang = bool(settings.get('grammar_use_document_lang', self.defaults['grammar_use_document_lang']))
        self.grammar_doc_detect_delay_ms = int(settings.get('grammar_doc_detect_delay_ms', self.defaults['grammar_doc_detect_delay_ms']))
        self.grammar_doc_detect_min_len = int(settings.get('grammar_doc_detect_min_len', self.defaults['grammar_doc_detect_min_len']))
        self.grammar_doc_detect_max_len = int(settings.get('grammar_doc_detect_max_len', self.defaults['grammar_doc_detect_max_len']))
        self.languagetool_home = settings.get('languagetool_home', self.defaults['languagetool_home'])
        self.shortcuts = settings.get('shortcuts', json.loads(json.dumps(self.defaults['shortcuts'])))
        G.apply_shortcut_overrides(self.shortcuts)
        self.special_styles = settings.get('special_styles', json.loads(json.dumps(self.defaults['special_styles'])))

        self.tahsin = ConfigObject(settings.get('tahsin', self.defaults['tahsin']))

        self.loaded.emit()

    def saveSetting(self, setting):
        """
        Since the file is opened by multiple instance, we open and close it when needed
        :param setting:
        :return:
        """
        settings = self._yaml_read()
        settings[setting] = self.__dict__[setting]
        self._yaml_write(settings)


class LocalSettings(_Settings):
    """
    Project-specific settings and persisted data.

    Handles book pages, topics, PDF metadata, and visual state for a project file.
    """
    defaults = {
        'version': 0.0,
        'pdf_name': '',
        'pdf_data': b'',
        'position': 0,
        'page': 0,
        'geo_x': 50,
        'geo_y': 50,
        'geo_w': 650,
        'geo_h': 350,
        'maximized': False,
        'connected': False,
        'summary_visibility': False,
        'viewer_visibility': False,
        'viewer_external': False,
        'viewer_invert': False,
        'viewer_x': 0,
        'viewer_y': 0,
        'viewer_w': 100,
        'viewer_h': 300,
        'audio_map': False
    }

    step = pyqtSignal(int, str)
    pageChanged = pyqtSignal(int)

    class Book:
        class Page:
            def __init__(self, content: str, cursor: int = -1):
                self._content = content
                self.cursor = cursor if cursor is not None else 0

            @property
            def content(self):
                return self._content

            @content.setter
            def content(self, new_content):
                self._content = T.Regex.complete_page_filter(new_content)

            @property
            def head(self):
                return self.content.split('<hr />')[0]

            @property
            def body(self):
                return self.content.split('<hr />')[-1]

            def __repr__(self):
                return self.content

            def __str__(self):
                return self.content

        def __init__(self, db: sqlite3.Connection = None, cursor: sqlite3.Cursor = None):
            self._mod = set()
            self._book = {0: LocalSettings.Book.Page('')}
            self._db = db
            self._cursor = cursor

            if self._cursor:
                try:
                    self._cursor.execute('SELECT cursor FROM book').fetchone()
                except sqlite3.OperationalError:
                    G.error('Inconsistent database (missing cursor column), updating')
                    self._cursor.execute('ALTER TABLE book ADD cursor INTEGER')
                    self._db.commit()
                finally:
                    for p, text, cur in self._cursor.execute('SELECT page, text, cursor FROM book').fetchall():
                        self._book[p] = self.Page(html.unescape(text), cur)

        def getBook(self) -> dict:
            return {a: b.content for a, b in self._book.items()}

        def savePage(self, page: int):
            clean_page = html.escape(self[page].content)

            try:
                self._cursor.execute('INSERT INTO book ("page", "text", "cursor") VALUES (?, ?, ?)',
                                     (page, clean_page, self[page].cursor))

            except sqlite3.IntegrityError:
                self._cursor.execute(f'UPDATE book SET text=?, cursor=? WHERE page={page}',
                                     (clean_page, self[page].cursor))

            self._db.commit()
            self._mod.remove(page)

        def removePage(self, page: int):
            self._book.pop(page)
            self.unsetModified(page)
            self._cursor.execute('DELETE FROM book WHERE page=?', (page,))
            self._db.commit()

        @G.log
        def saveAllPage(self):
            for page in self._mod.intersection(set(self._book.keys())):
                self.savePage(page)

            self._mod.clear()

        @G.log
        def setModified(self, page: int):
            self._mod.add(page)

        def unsetModified(self, page: int):
            try:
                self._mod.remove(page)
            except KeyError:
                pass

        def isModified(self):
            return bool(len(self._mod))

        def modified(self):
            return self._mod

        def update(self, new_book: dict):
            for key, value in new_book.items():
                self[key].content = value
                self.setModified(key)

        def minPageNumber(self) -> int:
            return int(min(self._book.keys()))

        def maxPageNumber(self) -> int:
            return int(max(self._book.keys()))

        def pages(self) -> list:
            return list(self._book.keys())

        def __getitem__(self, item):
            return self._book[item]

        def __setitem__(self, key, value):
            if isinstance(value, self.Page):
                self._book[key] = value

            else:
                try:
                    assert self._book[key].content != value

                except AssertionError:
                    return

                except KeyError:
                    pass

                finally:
                    self._mod.add(key)
                    self._book[key].content = value

        def __contains__(self, item):
            return item in self._book

        def __iter__(self):
            for i in self._book:
                yield i

        def __len__(self):
            return len(self._book)

    class BookMap:

        class Kitab:
            def __init__(self, name='', kid=0, page=None):
                """
                :type page: Jumper.Page
                """
                self.id = kid
                self._name = name
                self.page = page
                self.abwab = list()
                self.ahadith = list()

            @property
            def name(self):
                return self._name

            def getBab(self, bid: int):
                """
                :rtype: Jumper.Bab
                """
                for bab in self.abwab:
                    if bab.id == bid:
                        return bab
                else:
                    raise KeyError

            def getHadith(self, hid: int):
                """
                :rtype: Jumper.Hadith
                """
                for hadith in self.ahadith:
                    if hadith.sub_id == hid:
                        return hadith
                else:
                    raise KeyError

        class Bab:
            def __init__(self, name='', bid=0, kid=0, page=None):
                """
                :type page: Jumper.Page
                """
                self.id = bid
                self.kid = kid
                self._name = name
                self.page = page
                self.ahadith = list()

            @property
            def name(self):
                return self._name

            def getHadith(self, hid: int):
                """
                :rtype: Jumper.Hadith
                """
                # print('jumping in baab...', hid)
                for hadith in self.ahadith:
                    if hadith.sub_id == hid:
                        # print('HADITH', hadith)
                        return hadith
                else:
                    raise KeyError

        class Hadith:
            def __init__(self, hid=0, sub_id=0, bid=0, kid=0, content='', grade=''):
                self.id = hid
                self.sub_id = sub_id
                self.bid = bid
                self.kid = kid
                self.content = content
                self.grade = grade

            def toHtml(self):
                h = re.sub(r"« (.*?) »", r'<b>"\1"</b>', self.content)
                h = re.sub(r"\{ (.*) \}", r'''<span style="font-weight:600; color:#169b4c;">﴾ \1 ﴿</span>''', h)
                h = re.sub(r"\{\( (.*) \)\}", r'''<span style="font-weight:600; color:#169b4c;">﴾ \1 ﴿</span>''', h)
                n = f'<span style="font-weight:600; color:#9b6a28;">{self.id}</span>'
                n += f' <span style="font-weight:600; color:#bb9a48;"><i>[{self.sub_id}]</i></span>'
                return f'''{n} {h} <i>({self.grade})</i>'''

            def __contains__(self, item):
                return T.Arabic.clean_harakats(item) in T.Arabic.clean_harakats(self.content)

        class Page:
            def __init__(self, page=0, kid=0, bid=0, previous_hid=1, hid=1):
                self.page = page
                self.kid = kid
                self.bid = bid
                self.hids = frozenset(range(previous_hid, hid))

            def __int__(self):
                return self.page

            def __contains__(self, item):
                return item in self.hids

            def __repr__(self):
                return str(self.page)

        kutub: {Kitab}
        abwab: [Bab]
        datas: [Hadith]
        pages: [Page]

        def __init__(self):
            self.active = False
            self.kutub = {}
            self.abwab = list()
            self.datas = list()
            self.pages = [LocalSettings.BookMap.Page()]

        def getKitab(self, kid: int) -> Kitab:
            return self.kutub[kid]

        def getBab(self, bid: int, kid: int) -> Bab:
            return self.kutub[kid].getBab(bid)

        def getHadith(self, hid: int) -> Hadith:
            for hadith in self.datas:
                if hadith.id == hid:
                    return hadith
            else:
                raise KeyError

        def getPage(self, page: int) -> Page:
            for p in self.pages:
                if int(p) == page:
                    return p

        def getHadithPage(self, hid: int) -> Page:
            """
            returns the page for the given id
            :param hid: the id of the searched object
            """
            for page in self.pages:
                if hid in page:
                    return page

        def getHadithByPage(self, page: int) -> [Hadith]:
            return [h for h in self.datas if h.id in self.pages[page].hids]

        def findKitab(self, needle: str) -> Kitab:
            for index, kitab in self.kutub.items():
                if needle in T.Arabic.reformat_hamza(kitab.name):
                    return kitab

        def findBab(self, needle: str, scope: int = None) -> Bab:
            if scope is not None:
                scoped = self.kutub[scope].abwab
            else:
                scoped = self.abwab

            for bab in scoped:
                if needle in T.Arabic.reformat_hamza(bab.name):
                    return bab

        def findScopedBab(self, needle: int | str, scope: int = None) -> Bab | Hadith:
            try:
                idx = int(needle)
            except ValueError:
                needle = translitterate(needle, True)

                return self.findBab(needle, scope)
            else:

                return self.getBab(idx, scope)

        def _search(self, cmd: str, scope: int = None) -> Kitab | Bab | Hadith:
            try:
                idx = int(cmd)
                assert idx in self.kutub
                return self.kutub[idx]

            # we didn't find this ID in the kutubs' index
            except AssertionError:
                return self.getHadith(idx)

            # this means this is invalid literal for int()
            # so we try to transliterate
            except ValueError:
                needle = translitterate(cmd, True)
                kitab = self.findKitab(needle)
                if kitab:
                    return kitab

                else:
                    bab = self.findScopedBab(needle, scope)
                    if bab:
                        return bab

        def _query(self, cmd=''):
            if not len(cmd):
                raise KeyError

            if cmd.endswith(':'):
                cmd += '1'

            if cmd.startswith('@'):
                return self.getHadith(int(cmd[1:]))

            exploded_command = cmd.split(':')

            if len(exploded_command) == 3:
                k, b, h = exploded_command
                kitab = self._search(k)

                if len(b):
                    bab = self.findScopedBab(b, kitab.id)
                    return bab.getHadith(int(h))
                else:
                    return kitab.getHadith(int(h))

            # looking for {kitab}:{bab}
            elif len(exploded_command) == 2:
                k, b = exploded_command
                first = self._search(k)

                if isinstance(first, LocalSettings.BookMap.Kitab):
                    if not len(b):
                        return first
                    else:
                        return self.findScopedBab(b, first.id)
                elif isinstance(first, LocalSettings.BookMap.Bab):
                    return first.getHadith(int(b))

            elif len(exploded_command) == 1:
                return self._search(exploded_command[0])

        def getTextResult(self, cmd=''):
            try:
                result = self._query(cmd)
            except (KeyError, ValueError):
                return ''

            if isinstance(result, LocalSettings.BookMap.Kitab):
                return result.name
            elif isinstance(result, LocalSettings.BookMap.Bab):
                return result.name
            elif isinstance(result, LocalSettings.BookMap.Hadith):
                return result.content

        def getPageResult(self, cmd=''):
            try:
                result = self._query(cmd)
            except KeyError:
                return 1

            if isinstance(result, LocalSettings.BookMap.Kitab):
                return result.page
            elif isinstance(result, LocalSettings.BookMap.Bab):
                return result.page
            elif isinstance(result, LocalSettings.BookMap.Hadith):
                return self.getHadithPage(result.id)

        def getObjectResult(self, cmd=''):
            return self._query(cmd)

    class Topics:
        Domains = {
            'prophet': 'Prophètes',
            'person': 'Personnalités',
            'place': 'Lieux',
            'theme': 'Thèmes',
            'fiqh': 'Questions jurisprudencielles',
            'nahw': 'Grammaire',
            'lugha': 'Linguistique'
        }

        class Topic:
            def __init__(self, name: str = '', domain: str = ''):
                self.name = name
                self.domain = domain

            def __lt__(self, other):
                return self.name < other

            def __gt__(self, other):
                return self.name > other

            def __eq__(self, other):
                return self.name == other.name and self.domain == other.domain

            def __str__(self):
                return self.name

            def __repr__(self):
                return self.name

            def __hash__(self):
                return hash(repr(self))

        def __init__(self):
            self.pages = {}
            self.domains = {dom: set() for dom in self.Domains}
            self.topics = {}

        def addTopic(self, name: str = '', domain: str = '', page: int = 0):
            try:
                topic = self.topics[name]
            except KeyError:
                self.topics[name] = topic = self.Topic(name, domain)

            self.domains[domain].add(topic)

            try:
                self.pages[page].add(topic)
            except KeyError:
                self.pages[page] = {topic}

        def removeTopic(self, name: str = ''):
            for page in self.pages:
                self.removeTopicFromPage(name, page)

            topic = self.getTopic(name)

            for domain in self.domains.values():
                if topic in domain:
                    domain.remove(topic)

            self.topics.pop(name)

        def updateTopicDomain(self, name: str = '', domain_name: str = ''):
            topic = self.getTopic(name)

            for domain in self.domains.values():
                if topic in domain:
                    domain.remove(topic)

            self.domains[domain_name].add(topic)
            topic.domain = domain_name

        def getTopic(self, name: str = ''):
            return self.topics[name]

        def removeTopicFromPage(self, name: str = '', page: int = 0):
            for item in reversed(list(self.pages[page])):
                if item.name == name:
                    self.pages[page].remove(item)

    BOOK: Book

    def __init__(self):
        self.BOOK = LocalSettings.Book()

        self.TOPICS = LocalSettings.Topics()
        self.BOOKMAP = LocalSettings.BookMap()
        self.PDF = None

        self._page = self.defaults['page']
        self.version = self.defaults['version']
        self.pdf_name = self.defaults['pdf_name']
        self.pdf_data = self.defaults['pdf_data']
        self.position = self.defaults['position']
        self.connected = self.defaults['connected']
        self.geometry = (
            self.defaults['geo_x'],
            self.defaults['geo_y'],
            self.defaults['geo_w'],
            self.defaults['geo_h']
        )
        self.maximized = self.defaults['maximized']

        self.summary = self.defaults['summary_visibility']
        self.viewer = self.defaults['viewer_visibility']
        self.audio_map = self.defaults['audio_map']
        self.viewer_external = self.defaults['viewer_external']
        self.viewer_invert = self.defaults['viewer_invert']
        self.viewer_geometry = (
            self.defaults['viewer_x'],
            self.defaults['viewer_y'],
            self.defaults['viewer_w'],
            self.defaults['viewer_h']
        )

        super(LocalSettings, self).__init__()

    @staticmethod
    def _parse_version(value: str) -> tuple[float, ...]:
        """
        Parse a version string into a comparable tuple of integers.
        """
        if not isinstance(value, str):
            return (0,)
        parts = re.findall(r'\d+\.\d+', value)
        if not parts:
            return (0,)
        return tuple(float(p) for p in parts)

    @classmethod
    def _version_lt(cls, left: str, right: str) -> bool:
        """
        Compare version strings using numeric tuple comparison.
        """
        return cls._parse_version(left) < cls._parse_version(right)

    def _get_db_version(self) -> str | None:
        """
        Read the stored version from the settings table, if present.
        """
        if not self.cursor:
            return None
        try:
            row = self.cursor.execute(
                "SELECT value FROM settings WHERE field=?",
                ("version",),
            ).fetchone()
        except sqlite3.OperationalError:
            return None
        if not row:
            return None
        return row[0]

    def _set_db_version(self, version: str) -> None:
        """
        Persist the given version to the settings table.
        """
        if not self.cursor:
            return
        try:
            self.cursor.execute(
                "UPDATE settings SET value=? WHERE field=?",
                (version, "version"),
            )
            self.db.commit()
            self.version = version
        except sqlite3.OperationalError:
            return

    def _migrate_headings_to_html_tags(self) -> bool:
        """
        Convert legacy heading paragraphs into <h#> tags based on user-state.
        """
        try:
            from tools.styles import Styles
        except Exception:
            # Fallback to default IDs if styles are unavailable.
            class _Fallback:
                Header = type("S", (), {"id": 1})
                Title = type("S", (), {"id": 2})
                Subtitle = type("S", (), {"id": 3})
                Heading4 = type("S", (), {"id": 4})
            Styles = _Fallback

        state_to_level = {
            Styles.Header.id: 1,
            Styles.Title.id: 2,
            Styles.Subtitle.id: 3,
            Styles.Heading4.id: 4,
        }

        pattern = re.compile(
            r'<p(?P<attrs>[^>]*-qt-user-state:(?P<state>\d+)\b[^>]*)>(?P<content>.*?)</p>',
            flags=re.IGNORECASE | re.DOTALL,
        )

        changed = False
        for page in self.BOOK:
            content = self.BOOK[page].content

            def _replace(match: re.Match) -> str:
                state = int(match.group('state'))
                level = state_to_level.get(state)
                if not level:
                    return match.group(0)
                return f'<h{level}{match.group("attrs")}>{match.group("content")}</h{level}>'

            migrated = pattern.sub(_replace, content)
            if migrated != content:
                self.BOOK[page] = migrated
                changed = True

        return changed

    def _warn_migration_dialog(self, from_version: str) -> None:
        """
        Warn the user when a project needs migration.
        """
        if QApplication.instance() is None:
            return

        tr = getattr(G, "tr", None)
        safe_from = from_version or "unknown"

        if tr:
            title = tr("typer.dialog.migration_title")
            body = tr(
                "typer.dialog.migration_body",
                from_version=safe_from,
                to_version=G.__ver__,
            )
        else:
            title = "Typer - Project migration"
            body = (
                f"This project was created with version {safe_from}. "
                f"It will be migrated to {G.__ver__}. "
                "Consider backing up the file before continuing."
            )

        try:
            QMessageBox.warning(
                None,
                title,
                body,
                defaultButton=QMessageBox.StandardButton.Ok,
            )
        except Exception:
            return

    def _migrate_to_current(self, from_version: str) -> None:
        """
        Run migrations required to upgrade a document to the current version.
        """
        self._warn_migration_dialog(from_version)
        changed = self._migrate_headings_to_html_tags()

        # Persist changes and update version marker.
        if changed:
            self.BOOK.saveAllPage()

        self._set_db_version(G.__ver__)

    @property
    def page(self):
        return self._page

    @page.setter
    def page(self, value):
        """
        Light function to only update current page in project settings
        :param value: page settings to update
        """
        self._page = value
        self.pageChanged.emit(value)

        if self.cursor:
            self.cursor.execute('UPDATE settings SET value=? WHERE field=?', (value, 'page'))
            self.db.commit()

    # global settings

    def createSettings(self, filename: str = ''):
        """
        Initialize a new project database and core settings.
        """
        self.filename = filename
        self.create_db_link()

        creation_query = '''
        PRAGMA auto_vacuum = '1';
        CREATE TABLE "book" (
            "page"	INTEGER UNIQUE,
            "text"	BLOB,
            PRIMARY KEY("page" AUTOINCREMENT)
        );
        CREATE TABLE "dict" (
			"word"	TEXT,
			"count"	INTEGER,
			"before"	TEXT,
			CONSTRAINT "unique" UNIQUE("word","before")
		);
        CREATE TABLE "topics" (
            "name"	TEXT,
            "page"	INTEGER,
            "domain"	TEXT    DEFAULT 'theme'
        );
        '''

        # try:
        self.cursor.executescript(creation_query)

        # except sqlite3.OperationalError:
        #     return False

        self.db.commit()
        self.buildCoreSettings()
        self._set_db_version(G.__ver__)

        self.BOOK = LocalSettings.Book(self.db, self.cursor)

    def loadSettings(self, filename: str = ''):
        """
        Load an existing project database and hydrate runtime state.
        """
        self.step.emit(0, f'Loading "{self.filename}"')

        self.filename = filename
        self.create_db_link()

        GLOBAL.setLastFile(filename)

        self.step.emit(10, f'Loading book')
        self.BOOK = LocalSettings.Book(self.db, self.cursor)

        self.step.emit(25, f'Loading words dictionnary')

        self.step.emit(50, f'Loading topics')
        for name, page, domain in self.cursor.execute('SELECT * FROM topics').fetchall():
            self.TOPICS.addTopic(name, domain, int(page))

        self.step.emit(65, f'Loading core settings')
        stored_version = self._get_db_version()
        settings = self.loadCoreSettings()

        self.position = settings['position']
        self._page = settings['page']
        self.pdf_name = settings['pdf_name']
        self.connected = bool(settings['connected'])
        self.version = settings.get('version', 0.0)

        if len(settings['pdf_data']):
            self.step.emit(80, f'Unpacking PDF...')
            self.PDF = self.createPDF(settings['pdf_data'])

            try:
                previous_hid = 1

                self.step.emit(90, f'Reading pdf book\'s map')
                # if we have some PDF data we look after a book's map
                for page, kitab, bab, hid, subid in self.cursor.execute('SELECT * FROM bm_pages').fetchall():
                    page = LocalSettings.BookMap.Page(
                        page=page,
                        kid=kitab,
                        bid=bab,
                        previous_hid=previous_hid,
                        hid=hid,
                    )
                    previous_hid = hid
                    self.BOOKMAP.pages.append(page)

                for kid, name, page in self.cursor.execute('SELECT * FROM bm_kutub').fetchall():
                    kitab = self.BOOKMAP.kutub[kid] = LocalSettings.BookMap.Kitab(
                        name=T.Arabic.clean_harakats(name),
                        kid=kid,
                        page=self.BOOKMAP.getPage(page)
                    )
                    for bid, bname, bpage in self.cursor.execute(
                            f'SELECT id, name, page FROM bm_abwab WHERE kitab={kid}').fetchall():
                        if bname:
                            bab = LocalSettings.BookMap.Bab(
                                name=T.Arabic.clean_harakats(bname),
                                bid=bid,
                                kid=kid,
                                page=self.BOOKMAP.getPage(bpage)
                            )

                            self.BOOKMAP.abwab.append(bab)
                            kitab.abwab.append(bab)

                for hid, subid, kitab, bab, hadith, grade in self.cursor.execute('SELECT * FROM bm_ahadith').fetchall():
                    # print(hid, subid, kitab, bab)
                    hadith = LocalSettings.BookMap.Hadith(
                        hid=hid,
                        sub_id=subid,
                        bid=bab,
                        kid=kitab,
                        content=html.unescape(hadith),
                        grade=grade
                    )

                    try:
                        self.BOOKMAP.kutub[hadith.kid].ahadith.append(hadith)
                        self.BOOKMAP.kutub[hadith.kid].getBab(hadith.bid).ahadith.append(hadith)

                    except KeyError:
                        pass

                    self.BOOKMAP.datas.append(hadith)

                # if everything went fine we can set the BOOKMAP as active
                self.BOOKMAP.active = True

            # this means we have no bookmap_datas
            except sqlite3.OperationalError:
                pass

        self.geometry = (
            settings['geo_x'],
            settings['geo_y'],
            settings['geo_w'],
            settings['geo_h']
        )

        self.maximized = settings['maximized']

        self.summary = bool(settings['summary_visibility'])

        self.viewer = bool(settings['viewer_visibility'])
        self.audio_map = bool(settings['audio_map'])
        self.viewer_external = bool(settings['viewer_external'])
        self.viewer_invert = bool(settings['viewer_invert'])
        self.viewer_geometry = (
            settings['viewer_x'],
            settings['viewer_y'],
            settings['viewer_w'],
            settings['viewer_h']
        )

        file_version = stored_version if stored_version is not None else self.version
        if self._version_lt(str(file_version or ''), str(G.__ver__)):
            self.step.emit(75, 'Migrating document to current version')
            self._migrate_to_current(str(file_version or ''))

        self.step.emit(100, f'"{self.filename}" loaded')

    @G.log
    def saveAllSettings(self):
        """
        Persist all settings, book pages, and visual state to disk.
        """
        if not self.db:
            return

        self.step.emit(5, f'Saving file')
        self.cursor.executemany('UPDATE settings SET value=? WHERE field=?',
                                [
                                    (self.position, 'position'),
                                    (self.page, 'page'),
                                    (int(self.connected), 'connected'),
                                    (self.version, 'version'),
                                ])

        self.db.commit()

        self.step.emit(30, 'Saving book')
        self.BOOK.saveAllPage()

        self.step.emit(90, 'Saving visual settings')
        self.saveVisualSettings()

        self.step.emit(100, 'Project saved')

    @G.log
    def saveVisualSettings(self):
        """
        Persist only the visual/UI settings to disk.
        """
        if not self.cursor:
            return
        self.cursor.executemany('UPDATE settings SET value=? WHERE field=?',
                                [
                                    (self.position, 'position'),
                                    (int(self.summary), 'summary_visibility'),
                                    (int(self.viewer), 'viewer_visibility'),
                                    (self.geometry[0], 'geo_x'),
                                    (self.geometry[1], 'geo_y'),
                                    (self.geometry[2], 'geo_w'),
                                    (self.geometry[3], 'geo_h'),
                                    (int(self.maximized), 'maximized'),
                                    (int(self.viewer_external), 'viewer_external'),
                                    (self.viewer_geometry[0], 'viewer_x'),
                                    (self.viewer_geometry[1], 'viewer_y'),
                                    (self.viewer_geometry[2], 'viewer_w'),
                                    (self.viewer_geometry[3], 'viewer_h'),
                                    (int(self.audio_map), 'audio_map')
                                ])

        self.db.commit()

    def backup(self):
        """
        make a vacuum of the current file into backup.db, in case of crash of fail at save
        TODO: autosave of the current page ?
        """

        cwd = G.appdata_path('backup.db')
        # we first try to remove the old backup file
        try:
            os.remove(cwd)

        except FileNotFoundError as e:
            G.exception(e)

        # now we vacuum our file in it
        self.cursor.execute(f"VACUUM main INTO ?;", (cwd,))
        self.db.commit()

    def setModifiedFlag(self):
        if len(self.BOOK):
            self.BOOK.setModified(self.page if self.connected else 0)

    def unsetModifiedFlag(self):
        if len(self.BOOK):
            self.BOOK.unsetModified(self.page if self.connected else 0)

    # Topics
    def saveTopics(self, topic_add: list, topic_delete: list):
        """
        Update the topics for the current page
        :param topic_add: list of topics to be added
        :param topic_delete: list of topics to be deleted
        """
        # loop to remove all topics from list
        self.cursor.executemany(f"DELETE FROM topics WHERE name=? AND page=?",
                                [(topic.name, self.page) for topic in topic_delete])

        # loop to add all topics from list
        for topic in topic_add:
            self.cursor.execute('''INSERT INTO topics (name, domain, page) VALUES (?, ?, ?)''',
                                (topic.name, topic.domain, self.page))

        self.db.commit()

    def changeTopicDomain(self, topic: str = '', domain: str = ''):
        self.TOPICS.updateTopicDomain(topic, domain)
        self.cursor.execute('''UPDATE topics SET domain=? WHERE name=?''', (domain, topic))

        self.db.commit()

    # PDF
    @staticmethod
    def createPDF(data: bytes):
        """
        Write raw PDF bytes to a temporary file and return its path.
        """
        fd, fp = tempfile.mkstemp(prefix='typer_pdf_', suffix='.pdf')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(data)
        except Exception:
            try:
                os.close(fd)
            except Exception:
                pass
            if os.path.isfile(fp):
                os.remove(fp)
            raise

        return fp

    def digestPDF(self, pdf_file: str):
        """
        Load PDF data from a file and persist it in project settings.
        """
        with open(pdf_file, 'rb') as f:
            self.pdf_data = f.read()

        self.pdf_name = os.path.basename(pdf_file)

        self.saveSetting('pdf_name')
        self.saveSetting('pdf_data')

        self.PDF = self.createPDF(self.pdf_data)

    # Responses
    def isModified(self):
        return self.BOOK and self.BOOK.isModified()

    def isSummaryVisible(self):
        return self.summary

    def isViewerVisible(self):
        return self.viewer

    def hasPDF(self):
        return bool(self.PDF)


class ConfigObject(object):
    """
    Lightweight configuration container built from dictionaries.
    """
    def __init__(self, data=None):
        self.sections = {}

        if isinstance(data, dict):
            self.load_from_dict(data)

    def display(self):
        """
        Return a human-readable string for the current config contents.
        """
        result = ['Configuration File']
        for section in self.sections:
            result.append(f'[{section}]')
            for option in self.sections[section]:
                result.append(f'  {option} : {self.sections[section][option]}')
        return '\n'.join(result)

    def load_from_dict(self, data: dict):
        """
        Populate sections from a nested dictionary structure.
        """
        for section, options in data.items():
            if not isinstance(options, dict):
                continue
            self.__setattr__(section, options)
            self.sections[section] = options


GLOBAL = GlobalSettings()
LOCAL = LocalSettings()


if __name__ == "__main__":
    d = LOCAL.Dict()
    d.digest('''

    ''')
    print(len(d.words), d.words)
