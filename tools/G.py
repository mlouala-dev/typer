# بسم الله الرحمان الرحيم
"""
Global helpers, shared state, and app-wide utilities for Typer.

This module centralizes:
- App metadata and configuration defaults.
- Path helpers for resources, languages, and app data.
- Language loading and translation helpers.
- Resource loaders (icons, pixmaps, databases).
- Audio device discovery.
- Shortcut registration.
- Logging and timing decorators.

Most other modules import from here to stay consistent and avoid
duplicating low-level setup logic.
"""
import time as tm
import os
import logging
import traceback
import pyaudio
import socket
import sqlite3
from sys import argv
from os.path import dirname, join, splitext
from pathlib import Path
from functools import wraps

from PyQt6.QtGui import QPixmap, QFont, QIcon, QAction, QKeySequence, QPainter, QPalette
from PyQt6.QtCore import Qt
from PyQt6.QtSql import QSqlDatabase
from PyQt6.QtWidgets import QApplication, QStyle

# The application's core settings
__app__ = 'Typer'  # name
__ver__ = 2.9  # version
__ext__ = '786'  # extension
__debug_level__ = logging.WARNING

# the font(s) used by the app
__la_font__ = 'Arial'
__ar_font__ = 'Arial'

# language data loaded from lang/*.yaml
__lang__ = {}
__lang_meta__ = {}
__lang_loaded__ = ''


def get_font_size(size: float = 1.2):
    """
    Convert a font size expressed in "em" units to a Qt point size.

    The function keeps a single decimal place of precision and then
    returns an integer to satisfy QFont's expectations.
    """
    return int(int(size * 10 * 10) / 10.0)


__font_size__ = 12  # Default UI base font size (points).
__additional_fonts__ = ['Microsoft Uighur Bold', 'AGA Arabesque', 'ThanaaWaMadh']
__additional_fonts__.insert(0, __la_font__)


# the file extension of the app


def get_font(size: float = 1.2, *args, **kwargs) -> QFont:
    """
    Build a QFont configured for Typer's visual defaults.

    Converts the size from "em" format to Qt point size, applies the
    font family defined by __la_font__, and forwards additional params
    to QFont.

    :param size: size in "em" float format
    :param args: every non-named argument
    :param kwargs: every keyword named argument
    :return: the complete QFont object
    """
    font = QFont(__la_font__, *args, **kwargs)
    font.setPointSizeF(get_font_size(size))

    # Force antialiasing for smoother glyphs at small sizes.
    font.setStyleStrategy(QFont.StyleStrategy.PreferQuality)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)

    return font


# variables data used in the UserDatas
State_Default = 0
State_Correction = 1
State_Audio = 2
State_Reference = 3

InsertRole = 0
QuoteRole = 1


class MAX_SCREEN_SIZE:
    """
    Simple container for the maximum supported screen size.

    Used as a conservative upper bound for layout decisions and scaling.
    """
    width = 1920
    height = 1080


# PATH OPERATORS

def _resolve_app_root() -> str:
    """
    Resolve the application's root folder.

    Prefer the running script's directory, but fall back to the
    repository root (parent of tools/) when invoked from test runners.
    """
    # Primary: the running script directory (works for normal app runs).
    try:
        primary = Path(argv[0]).resolve().parent
        if (primary / 'lang' / 'en.yaml').is_file():
            return str(primary)
    except Exception:
        pass

    # Fallback: repository root (parent of this file's directory).
    try:
        fallback = Path(__file__).resolve().parents[1]
        if (fallback / 'lang' / 'en.yaml').is_file():
            return str(fallback)
    except Exception:
        pass

    # Last resort: current working directory.
    return str(Path.cwd().resolve())


# the absolute path of the app
__abs_path__ = _resolve_app_root()


def abs_path(file: str = '') -> str:
    """
    Return the absolute path for a file relative to the app root.

    :param file: file name or relative path inside the app directory.
    """
    return join(__abs_path__, file)


def user_path(file: str) -> str:
    """
    Return the absolute path inside the current user's home directory.

    :param file: file name or relative path within the home directory.
    """
    return join(Path.home(), file)


def appdata_path(file: str = '') -> str:
    """
    Return the absolute path to the Local AppData folder for Typer.
    """
    base = os.getenv('LOCALAPPDATA')
    if not base:
        # Fallbacks for non-standard environments.
        home = Path.home()
        candidate = home / 'AppData' / 'Local'
        if candidate.is_dir():
            base = str(candidate)
        else:
            base = str(home / '.local' / 'share')
    return join(base, 'Typer', file)


def lang_path(file: str = '') -> str:
    """
    Return absolute path to the language folder or file.

    :param file: language filename (e.g., "en.yaml").
    """
    return abs_path(f'lang/{file}' if file else 'lang')


# Create the appdata folder and essential dictionaries on first run.
if not os.path.isdir(appdata_path()):
    os.mkdir(appdata_path())

    with open(appdata_path('dict.txt'), mode='a') as f:
        f.write('')

    with open(appdata_path('dict_alif_maqsuur.txt'), mode='a') as f:
        f.write('')


def rsc_path(file: str) -> str:
    """
    Return absolute path to a resource file inside the rsc folder.

    :param file: resource's name or path relative to rsc/.
    """
    return abs_path(f'rsc/{file}')


def open_data(path: str, schema: dict[str, tuple[str, ...]]) -> sqlite3.Connection | None:
    """Open an optional SQLite dataset when its required tables and columns are present."""
    location = Path(path)
    if not location.is_file():
        return None

    connection = None
    try:
        connection = sqlite3.connect(location.resolve().as_uri() + '?mode=ro', uri=True)
        for table, columns in schema.items():
            available = {row[1].casefold() for row in connection.execute(f'PRAGMA table_info("{table}")')}
            if not available or any(column.casefold() not in available for column in columns):
                raise sqlite3.DatabaseError(f'Missing expected schema for {table}')
        return connection
    except sqlite3.Error:
        if connection is not None:
            connection.close()
        warning(f'Could not open optional dataset {location.name}. Check its format and permissions.')
        return None


def _parse_lang_scalar(value: str):
    """
    Parse a simple YAML scalar used by our lightweight loader.

    Supports quoted strings, booleans, nulls, and plain text.
    """
    value = value.strip()
    if not value:
        return ''

    if value.startswith('"') and value.endswith('"'):
        try:
            import json
            return json.loads(value)
        except Exception:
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

    return value


def _read_lang_file(path: str) -> dict:
    """
    Read a language file into a fixed schema containing `main` and `strings`.

    The parser is intentionally minimal and only supports the subset
    of YAML used by this project.
    """
    data = {
        'main': {},
        'strings': {}
    }
    if not os.path.isfile(path):
        return data

    section = None
    with open(path, mode='r', encoding='utf-8') as f:
        for raw in f.readlines():
            line = raw.rstrip()
            stripped = line.strip()
            if not stripped or stripped.startswith('#'):
                continue

            if not line.startswith(' '):
                if stripped.endswith(':') and stripped.count(':') == 1:
                    section = stripped[:-1].strip()
                    continue
                section = None

            if section not in ('main', 'strings'):
                continue

            if ':' not in stripped:
                continue

            key, value = stripped.split(':', 1)
            key = key.strip()
            value = _parse_lang_scalar(value)
            if key:
                data[section][key] = value

    return data


def list_langs():
    """
    Return list of available language metadata from lang/*.yaml.
    """
    langs = []
    base = lang_path()
    if not os.path.isdir(base):
        return langs

    for filename in os.listdir(base):
        if not filename.lower().endswith('.yaml'):
            continue
        data = _read_lang_file(lang_path(filename))
        main = data.get('main', {})
        short = main.get('short') or os.path.splitext(filename)[0]
        langs.append({
            'short': short,
            'name': main.get('name', short),
            'full': main.get('full', main.get('name', short)),
            'file': filename
        })

    langs.sort(key=lambda x: (x['name'] or x['short']).lower())
    return langs


def load_lang(short_name: str):
    """
    Load a language file by short name (filename without extension).

    Updates the global language dictionaries and returns True on success.
    """
    global __lang__, __lang_meta__, __lang_loaded__
    if not short_name:
        short_name = 'en'

    filename = f'{short_name}.yaml'
    path = lang_path(filename)

    if not os.path.isfile(path):
        # fallback to english if missing
        fallback = lang_path('en.yaml')
        if os.path.isfile(fallback):
            path = fallback
            short_name = 'en'
        else:
            __lang__ = {}
            __lang_meta__ = {}
            __lang_loaded__ = ''
            return False

    data = _read_lang_file(path)
    __lang_meta__ = data.get('main', {})
    __lang__ = data.get('strings', {})
    __lang_loaded__ = short_name
    return True


def tr(key: str, default: str | None = None, **kwargs) -> str:
    """
    Translate a string key from the active language.

    Supports `str.format` placeholders via kwargs.
    """
    if default is None:
        default = key
    text = __lang__.get(key, default)
    if kwargs:
        try:
            text = str(text).format(**kwargs)
        except Exception:
            text = str(text)
    return str(text)


def rsc(file: str):
    """
    Return a resource object based on file extension.

    - `.db` returns a QSqlDatabase connection.
    - `.png` / `.jpg` returns a QPixmap.
    - `.ttf` / `.otf` returns a font file path.
    - otherwise returns the absolute path to the resource.

    :param file: file path relative to rsc/
    :rtype: QSqlDatabase | QPixmap | str
    """
    # get absolute path of file
    file_path = rsc_path(file)
    file_ext = splitext(file_path)[1][1:]

    if file_ext == 'db':
        return new_connection(file_path)

    # Check if file is an image.
    elif file_ext in ('png', 'jpg'):
        return QPixmap(file_path)

    elif file_ext in ('ttf', 'otf'):
        return rsc_path(f'fonts/{file}')

    return file_path


def pixmap(name: str, size: int = 32) -> QPixmap:
    """
    Return a scaled pixmap of the given name.

    :param name: file's basename (including any resource prefix)
    :param size: requested size in pixels, default 32px.
    """
    # Load the pixmap as-is; name may contain a Qt resource prefix.
    res = QPixmap(name)
    if res.isNull() and name.startswith('icons:'):
        return icon(Path(name.removeprefix('icons:')).stem).pixmap(size, size)
    if res.isNull():
        return res
    return res.scaledToHeight(size, Qt.TransformationMode.SmoothTransformation)


def icon(name: str, action: str = '') -> QIcon:
    """Return a local icon or a Qt fallback for the action it represents."""
    if QApplication.instance() is None:
        return QIcon()
    image = QPixmap(f'icons:{name}.png') if name else QPixmap()
    if not image.isNull():
        return QIcon(image)

    standard = QStyle.StandardPixmap
    standard_icons = {
        'new': standard.SP_FileIcon, 'open': standard.SP_DialogOpenButton,
        'save': standard.SP_DialogSaveButton, 'saveas': standard.SP_DriveHDIcon,
        'ref': standard.SP_FileLinkIcon, 'viewer': standard.SP_DesktopIcon,
        'navigator': standard.SP_DirOpenIcon, 'bookmark': standard.SP_FileDialogDetailedView,
        'settings': standard.SP_FileDialogContentsView, 'book_jumper': standard.SP_ArrowRight,
        'Warning-Triangle': standard.SP_MessageBoxWarning, 'Check-Square': standard.SP_DialogApplyButton,
        'Link-Chain': standard.SP_FileLinkIcon, 'Threat-Document': standard.SP_BrowserReload,
        'Arrow-Reload-Horizontal-1': standard.SP_BrowserReload,
        'Arrow-Reload-Horizontal-2': standard.SP_BrowserReload,
        'Arrow-Up-Dashed-Square': standard.SP_ArrowUp,
    }
    key = action or name.partition('--')[0]
    if key in standard_icons:
        return QApplication.style().standardIcon(standard_icons[key])

    labels = {
        'find': '⌕', 'quran_search': 'Q', 'quran_insert': 'Q+', 'hadith_search': 'H',
        'listen': '●', 'note': '✎', 'tahsin': 'Aa', 'pdf': 'PDF', 'html': '</>',
        'bold': 'B', 'italic': 'I', 'underline': 'U', 'strike': 'S', 'clear_format': 'Tx',
        'h1': 'H1', 'h2': 'H2', 'h3': 'H3', 'h4': 'H4',
        'aleft': '≡‹', 'acenter': '≡', 'aright': '›≡', 'ajustify': '▤',
        'indent': '→', 'outdent': '←', 'list_bullet': '•☰', 'list_number': '1☰',
        'zoom_in': '+', 'zoom_out': '−', 'zoom_reset': '1:1',
    }
    label = labels.get(action)
    if label is None:
        return QIcon()
    image = QPixmap(32, 32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    font = QFont(QApplication.font())
    font.setPixelSize(13 if len(label) >= 3 else 17)
    font.setBold(action == 'bold')
    font.setItalic(action == 'italic')
    font.setUnderline(action == 'underline')
    font.setStrikeOut(action == 'strike')
    painter.setFont(font)
    painter.setPen(QApplication.palette().color(QPalette.ColorRole.ButtonText))
    painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, label)
    painter.end()
    return QIcon(image)


def get_steps(length: int, maximum=100):
    """
    Return a safe step size for progress updates.

    Ensures a minimum of 1 to avoid division by zero or no-op loops.
    """
    return max(1, length / maximum)


class SQLConnection(object):
    """
    A simple class to handle the with statement working like :
        with SQLConnection('quran.db') as db:
    or
        with SQLConnection(rsc('quran.db')) as db:
    """

    def __init__(self, c: QSqlDatabase | str):
        """
        Create a context-managed database connection wrapper.

        Accepts either a QSqlDatabase instance or a path-like string.
        """
        # Try to resolve the db path if arg is a string.
        if isinstance(c, str):
            if os.path.isfile(c):
                path = c
            elif os.path.isfile(rsc_path(c)):
                path = rsc_path(c)
            else:
                path = abs_path(c)
            self.connection = new_connection(path)

        # Otherwise assume it's a QSqlDatabase instance.
        else:
            self.connection = c

        self.database = None

    def __enter__(self):
        """Open and return the shared Qt database connection."""
        self.database = QSqlDatabase.database()
        return self.database

    def __exit__(self, *args, **kwargs):
        """Close both the database and the underlying connection."""
        self.database.close()
        self.connection.close()


def new_connection(db: str = None) -> QSqlDatabase:
    """
    Create a new QSqlDatabase connection with project defaults.

    If db is provided, it will be used as the database file path.
    """

    connection = QSqlDatabase.addDatabase("QSQLITE")
    options = ['QSQLITE_ENABLE_REGEXP']

    # if specified open the file
    if db is not None:
        connection.setDatabaseName(db)
        if Path(db).resolve().parent == Path(rsc_path('')).resolve():
            options.append('QSQLITE_OPEN_READONLY')

    connection.setConnectOptions(';'.join(options))
    return connection


# AUDIO DEVICE DETECTION

def get_audio_inputs():
    """
    Enumerate available audio input devices using PyAudio.

    Returns a mapping of device name to metadata such as id, channels,
    and default sample rate.
    """
    pa = None
    try:
        pa = pyaudio.PyAudio()
        devices = []

        for a in range(pa.get_device_count()):
            devices.append(pa.get_device_info_by_index(a))

        if not devices:
            return {}

        # Use the lowest host API index as a proxy for "best" / default.
        max_api = min([d['hostApi'] for d in devices])

        filtered_devices = filter(
            lambda x: x['hostApi'] == max_api and x['maxInputChannels'] != 0,
            devices
        )

        return {d['name']: {
            'id': d['index'],
            'channels': d['maxInputChannels'],
            'sample': d['defaultSampleRate']
        } for d in filtered_devices}
    except Exception:
        return {}
    finally:
        if pa is not None:
            try:
                pa.terminate()
            except Exception:
                pass


def is_host_reachable(ip: str, port=80):
    """
    Quick TCP reachability check for a given host and port.

    Returns True if a socket connection can be established.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.connect((ip, int(port)))
        s.shutdown(2)
        return True
    except:
        return False


audio_input_devices = get_audio_inputs()  # Cached device list at import time.
audio_input_devices_names = list(audio_input_devices.keys())

# Load default language at import time.
load_lang('en')


# SHORTCUTS

class Shortcut(QAction):
    def __init__(self, shortcut, hint='', name='', icon_name='', default_state=True):
        """
        Define a shortcut action with metadata for UI and registration.

        :param shortcut: key sequence string (e.g., "Ctrl+S")
        :param hint: tooltip / display text
        :param name: internal name used in Shortcut_Bank
        :param icon_name: base icon name in resource collection
        :param default_state: enabled state on creation
        """
        self._shortcut = shortcut or ''
        self.hint_base = hint
        self.hint = self._format_hint(self._shortcut)
        self.name = name
        self.icon_name = icon_name

        self.default_state = default_state
        self._registered = False

    def _format_hint(self, shortcut: str) -> str:
        if shortcut:
            return f'{self.hint_base} ({shortcut})'
        return self.hint_base

    def register(self, parent=None, action=None):
        """
        Register the shortcut with Qt and optionally bind a callback.
        """
        super().__init__(parent)
        if self._shortcut:
            self.setShortcut(self._shortcut)
            self.setShortcutContext(Qt.ShortcutContext.WindowShortcut)

        self.setToolTip(self.hint)
        self.setText(self.hint)
        self.setObjectName(self.name)

        self.setIcon(icon(self.icon_name, self.name))

        self.setEnabled(self.default_state)
        self._registered = True

        if action:
            self.triggered.connect(action)

    @property
    def shortcut(self) -> str:
        return self._shortcut

    def update_shortcut(self, shortcut: str):
        """
        Update the shortcut key sequence and refresh display text.
        """
        self._shortcut = shortcut or ''
        self.hint = self._format_hint(self._shortcut)
        if self._registered:
            if self._shortcut:
                self.setShortcut(self._shortcut)
                self.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            else:
                self.setShortcut(QKeySequence())
            self.setToolTip(self.hint)
            self.setText(self.hint)


class Shortcut_Bank(dict):
    """
    Convenience registry for storing and building Shortcut objects.
    """
    def add(self, *args, **kwargs):
        self[kwargs['name']] = Shortcut(*args, **kwargs)


SHORTCUT_DEFAULTS = {
    'new': 'Ctrl+N',
    'open': 'Ctrl+O',
    'save': 'Ctrl+S',
    'saveas': 'Ctrl+Shift+S',
    'ref': 'Ctrl+R',
    'tahsin': 'Ctrl+T',
    'refresh_tahsin': 'Ctrl+Shift+T',
    'undo': 'Ctrl+Z',
    'redo': 'Ctrl+Y',
    'cut': 'Ctrl+X',
    'copy': 'Ctrl+C',
    'paste': 'Ctrl+V',
    'select_all': 'Ctrl+A',
    'find': 'Ctrl+F',
    'navigator': 'Alt+E',
    'listen': 'Alt+A',
    'note': 'Alt+Z',
    'pdf': 'Alt+V',
    'html': 'Alt+V',
    'viewer': 'F2',
    'settings': 'F3',
    'lexicon': 'F4',
    'bookmark': 'F6',
    'quran_search': 'Ctrl+Alt+C',
    'quran_insert': 'Alt+C',
    'book_search': 'Ctrl+Alt+S',
    'book_jumper': 'Alt+S',
    'hadith_search': 'F5',
    'bold': 'Ctrl+Shift+B',
    'italic': 'Ctrl+Shift+I',
    'underline': 'Ctrl+Shift+U',
    'strike': 'Ctrl+Shift+K',
    'clear_format': 'Ctrl+Shift+0',
    'h1': 'Ctrl+Shift+1',
    'h2': 'Ctrl+Shift+2',
    'h3': 'Ctrl+Shift+3',
    'h4': 'Ctrl+Shift+4',
    'aleft': 'Ctrl+Shift+L',
    'acenter': '',
    'aright': 'Ctrl+Shift+R',
    'ajustify': 'Ctrl+Shift+J',
    'indent': 'Ctrl+]',
    'outdent': 'Ctrl+[',
    'list_bullet': 'Ctrl+Shift+8',
    'list_number': 'Ctrl+Shift+7',
    'zoom_in': 'Ctrl+=',
    'zoom_out': 'Ctrl+-',
    'zoom_reset': 'Ctrl+0',
}


SHORTCUT = Shortcut_Bank()  # Global shortcut registry used across the UI.
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['new'], name='new', hint=tr('shortcut.new'), icon_name='New-File--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['open'], name='open', hint=tr('shortcut.open'), icon_name='Download-File--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['save'], name='save', hint=tr('shortcut.save'), icon_name='Floppy-Disk--Streamline-Core', default_state=False)
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['saveas'], name='saveas', hint=tr('shortcut.saveas'), icon_name='Hard-Drive-1--Streamline-Core',
             default_state=False)
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['ref'], name='ref', hint=tr('shortcut.ref'), icon_name='File-Add-Alternate--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['tahsin'], name='tahsin', hint=tr('shortcut.tahsin'), icon_name='Ai-Edit-Spark--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['refresh_tahsin'], name='refresh_tahsin', hint=tr('shortcut.refresh_tahsin'), icon_name='Ai-Redo-Spark--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['undo'], name='undo', hint=tr('shortcut.undo'), icon_name='Arrow-Reload-Horizontal-1--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['redo'], name='redo', hint=tr('shortcut.redo'), icon_name='Arrow-Reload-Horizontal-2--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['cut'], name='cut', hint=tr('shortcut.cut'), icon_name='Cut--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['copy'], name='copy', hint=tr('shortcut.copy'), icon_name='Empty-Clipboard--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['paste'], name='paste', hint=tr('shortcut.paste'), icon_name='Clipboard-Add--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['select_all'], name='select_all', hint=tr('shortcut.select_all'), icon_name='Check-Square--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['find'], name='find', hint=tr('shortcut.find'), icon_name='Magnifying-Glass--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['navigator'], name='navigator', hint=tr('shortcut.navigator'), icon_name='Hand-Held--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['listen'], name='listen', hint=tr('shortcut.listen'), icon_name='Voice-Mail--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['note'], name='note', hint=tr('shortcut.note'), icon_name='Receipt-Add--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['pdf'], name='pdf', hint=tr('shortcut.pdf'), icon_name="Convert-Pdf-2--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['html'], name='html', hint=tr('shortcut.html'), icon_name="File-Code-1--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['viewer'], name='viewer', hint=tr('shortcut.viewer'), icon_name="Orientation-Portrait--Streamline-Core", default_state=False)
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['settings'], name='settings', hint=tr('shortcut.settings'), icon_name="Vertical-Slider-Square--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['lexicon'], name='lexicon', hint=tr('shortcut.lexicon'), icon_name="Dictionary-Language-Book--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['bookmark'], name='bookmark', hint=tr('shortcut.bookmark'), icon_name="Task-List--Streamline-Core")

SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['quran_search'], name='quran_search', hint=tr('shortcut.quran_search'), icon_name='Definition-Search-Book--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['quran_insert'], name='quran_insert', hint=tr('shortcut.quran_insert'), icon_name='Script-2--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['book_search'], name='book_search', hint=tr('shortcut.book_search'), icon_name='Multiple-File-2--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['book_jumper'], name='book_jumper', hint=tr('shortcut.book_jumper'), icon_name='Tag--Streamline-Core')
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['hadith_search'], name='hadith_search', hint=tr('shortcut.hadith_search'), icon_name='Manual-Book--Streamline-Core')

SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['bold'], name='bold', hint=tr('shortcut.bold'), icon_name="Text-Style--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['italic'], name='italic', hint=tr('shortcut.italic'), icon_name="Pen-3--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['underline'], name='underline', hint=tr('shortcut.underline'), icon_name="Underline-Text-1--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['strike'], name='strike', hint=tr('shortcut.strike'), icon_name="Cut--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['clear_format'], name='clear_format', hint=tr('shortcut.clear_format'), icon_name="Delete-1--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['h1'], name='h1', hint=tr('shortcut.h1'), icon_name="Heading-1-Paragraph-Styles-Heading--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['h2'], name='h2', hint=tr('shortcut.h2'), icon_name="Heading-2-Paragraph-Styles-Heading--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['h3'], name='h3', hint=tr('shortcut.h3'), icon_name="Heading-3-Paragraph-Styles-Heading--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['h4'], name='h4', hint=tr('shortcut.h4'), icon_name="Paragraph--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['aleft'], name='aleft', hint=tr('shortcut.aleft'), icon_name="Align-Left--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['acenter'], name='acenter', hint=tr('shortcut.acenter'), icon_name="Align-Center--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['aright'], name='aright', hint=tr('shortcut.aright'), icon_name="Align-Right--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['ajustify'], name='ajustify', hint=tr('shortcut.ajustify'), icon_name="Text-Flow-Rows--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['indent'], name='indent', hint=tr('shortcut.indent'), icon_name="Move-Right--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['outdent'], name='outdent', hint=tr('shortcut.outdent'), icon_name="Move-Left--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['list_bullet'], name='list_bullet', hint=tr('shortcut.list_bullet'), icon_name="Bullet-List--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['list_number'], name='list_number', hint=tr('shortcut.list_number'), icon_name="Ascending-Number-Order--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['zoom_in'], name='zoom_in', hint=tr('shortcut.zoom_in'), icon_name="Add-1--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['zoom_out'], name='zoom_out', hint=tr('shortcut.zoom_out'), icon_name="Subtract-1--Streamline-Core")
SHORTCUT.add(shortcut=SHORTCUT_DEFAULTS['zoom_reset'], name='zoom_reset', hint=tr('shortcut.zoom_reset'), icon_name="Magnifying-Glass--Streamline-Core")


def apply_shortcut_overrides(overrides: dict | None):
    """
    Apply shortcut overrides to the global registry.
    """
    if not isinstance(overrides, dict):
        return
    for name, shortcut in overrides.items():
        if name in SHORTCUT:
            SHORTCUT[name].update_shortcut(str(shortcut) if shortcut is not None else '')

# LOGGING ROUTINES

logger = logging.getLogger(__name__)
logger.setLevel(__debug_level__)

# Create formatters and add them to handlers.
log_file = appdata_path('app.log')
with open(log_file, 'wb') as lf:
    lf.flush()

log_handler = logging.FileHandler(log_file)
stream_handler = logging.StreamHandler()
log_handler.setFormatter(logging.Formatter("%(asctime)s - [%(levelname)s] : %(message)s"))
stream_handler.setFormatter(logging.Formatter("%(asctime)s - [%(levelname)s] : %(message)s"))

# Add handlers to the logger.
logger.addHandler(log_handler)
logger.addHandler(stream_handler)


def function_info(func, *args, **kwargs):
    """
    Return a compact, human-readable summary of a function call.

    :param func: target function
    :return: string summary including module and formatted args
    """
    # representing the args
    formatted_args = ", ".join(map(repr, args))

    # and the keyword args
    for key, value in kwargs.items():
        formatted_args += f" [{key}: '{value}']"

    return f'{func.__name__} in [{func.__module__}] :: {formatted_args}'


def log(func):
    """
    Decorator that logs a function call at info level.
    """

    @wraps(func)
    def wrapper(*args, **kwargs):
        logger.info(function_info(func, *args, **kwargs))
        result = func(*args, **kwargs)
        return result

    return wrapper


def debug(func):
    """
    Decorator that logs a function call at debug level.
    """

    @wraps(func)
    def wrapper(*args, **kwargs):
        logger.debug(function_info(func, *args, **kwargs))
        result = func(*args, **kwargs)
        return result

    return wrapper


def warning(*msgs):
    """Log a warning message composed of arbitrary parts."""
    logger.warning(" ".join(map(repr, msgs)))


def error(*msgs):
    """Log an error message composed of arbitrary parts."""
    logger.error(" ".join(map(repr, msgs)))


def exception(e: Exception):
    """
    Log a compact exception summary at warning level.
    """
    logger.warning(f'Exception ({e.__class__.__name__}) with context : "{e}"')


def error_exception(e, tb):
    """
    Log an advanced traceback for the provided exception.

    :param e: exception instance
    :param tb: traceback object for the exception
    """
    logger.error(''.join(traceback.format_tb(tb)) + repr(e))


def time(func):
    """
    Decorator that prints the runtime in milliseconds.
    """

    @wraps(func)
    def wrapper(*args, **kwargs):
        s = tm.time()
        result = func(*args, **kwargs)
        e = tm.time() - s
        print(f'{e}ms for {function_info(func)}')
        return result

    return wrapper
