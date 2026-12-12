"""
Unit tests for tools.S.

These tests build a minimal Qt environment and stub external dependencies
(`tools.G`, `tools.T`, and `tools.translitteration`) so settings, pools,
and data helpers can be exercised without the full application runtime.
"""
from __future__ import annotations

import importlib
import logging
import sqlite3
import sys
import types
from pathlib import Path

import pytest


pytest.importorskip("PyQt6")

from PyQt6.QtCore import QThreadPool
from PyQt6.QtWidgets import QApplication

from tools.G import open_data


@pytest.fixture(scope="session")
def qapp():
    """Provide a QApplication instance for Qt-related tests."""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _build_quran_db(path: Path) -> None:
    """Create a minimal Quran database used by GlobalSettings.Quran."""
    conn = sqlite3.connect(path)
    cur = conn.cursor()
    cur.execute('CREATE TABLE surats ("Order" INTEGER, Name TEXT, Arabic TEXT, Revelation INTEGER, Place INTEGER, Verses INTEGER)')
    cur.execute("CREATE TABLE quran (surat INTEGER, ayat INTEGER, text TEXT)")
    cur.execute("CREATE TABLE pages (page INTEGER, surat INTEGER, verse INTEGER)")

    cur.execute("INSERT INTO surats (Name, Arabic, Revelation, Place) VALUES ('Al-Fatiha', '???????', 1, 1)")
    cur.execute("INSERT INTO quran VALUES (1, 1, 'Ayat 1')")
    cur.execute("INSERT INTO quran VALUES (1, 2, 'Ayat 2')")
    cur.execute("INSERT INTO pages VALUES (1, 1, 2)")

    conn.commit()
    conn.close()


def _build_lexicon_db(path: Path) -> None:
    """Create a minimal lexicon database used by GlobalSettings.Lexicon."""
    conn = sqlite3.connect(path)
    cur = conn.cursor()
    cur.execute("CREATE TABLE entry (nodeid TEXT, root TEXT, word TEXT, bareword TEXT, xml TEXT)")
    cur.execute(
        "INSERT INTO entry VALUES ('1', 'root', 'word', 'word', '<entry><orth>word</orth></entry>')"
    )
    conn.commit()
    conn.close()


def _build_corpus_db(path: Path) -> None:
    """Create a minimal corpus database required by GlobalSettings.Corpus."""
    conn = sqlite3.connect(path)
    cur = conn.cursor()
    cur.execute("CREATE TABLE morphs (name TEXT)")
    cur.execute("CREATE TABLE dict (weight INTEGER)")
    cur.execute("CREATE TABLE predikt (w TEXT)")
    cur.execute("INSERT INTO morphs VALUES ('noun')")
    conn.commit()
    conn.close()


def _make_stub_modules(base_dir: Path, quran_db: Path, lexicon_db: Path, corpus_db: Path, tools_dir: Path):
    """Create stub tool modules with the minimum surface needed by tools.S."""
    g_mod = types.ModuleType("tools.G")
    g_mod.__debug_level__ = logging.INFO
    g_mod.__ver__ = "0.0.0"
    g_mod.__ar_font__ = ""
    g_mod.__la_font__ = ""
    g_mod.__font_size__ = 14
    g_mod.__emoji_scale__ = 1.0
    g_mod.__emoji_weight__ = 1
    g_mod.logger = logging.getLogger("stub-g")
    g_mod.audio_input_devices_names = ["default"]
    g_mod.audio_input_devices = {"default": {"sample": 48000}}
    g_mod.SHORTCUT_DEFAULTS = {
        "find": "Ctrl+F",
        "settings": "F3",
    }

    def rsc_path(rel: str) -> str:
        if rel.endswith("quran.db"):
            return str(quran_db)
        if rel.endswith("lexicon.db"):
            return str(lexicon_db)
        return str(base_dir / rel)

    def appdata_path(name: str) -> str:
        return str(base_dir / name)

    def abs_path(name: str | None = None) -> str:
        return str(base_dir if name is None else base_dir / name)

    def user_path(name: str) -> str:
        return str(base_dir / name)

    def load_lang(lang: str) -> None:
        return None

    def log(fn):
        def wrapper(*args, **kwargs):
            return fn(*args, **kwargs)
        return wrapper

    def error(msg):
        return None

    def exception(exc):
        return None

    g_mod.open_data = open_data
    g_mod.rsc_path = rsc_path
    g_mod.appdata_path = appdata_path
    g_mod.abs_path = abs_path
    g_mod.user_path = user_path
    g_mod.load_lang = load_lang
    g_mod.log = log
    g_mod.error = error
    g_mod.exception = exception
    g_mod.apply_shortcut_overrides = lambda _overrides: None

    t_mod = types.ModuleType("tools.T")

    class _Regex:
        space_pattern = __import__("re").compile(r"\s+")
        arabic_harakat = __import__("re").compile(r"[\u064B-\u0652]")

        @staticmethod
        def is_title(word: str) -> bool:
            return word.istitle()

        @staticmethod
        def is_digit(word: str) -> bool:
            return word.isdigit()

        @staticmethod
        def complete_page_filter(text: str) -> str:
            return text

    class _Arabic:
        @staticmethod
        def reformat_hamza(text: str) -> str:
            return text

        @staticmethod
        def clean_harakats(text: str) -> str:
            return text

        @staticmethod
        def clean_alif_lam(text: str) -> str:
            return text

        @staticmethod
        def wide_arabic_pattern(text: str) -> str:
            return __import__("re").escape(text)

    t_mod.Regex = _Regex
    t_mod.Arabic = _Arabic

    translit_mod = types.ModuleType("tools.translitteration")

    def translitterate(value, _reverse=False):
        return value

    translit_mod.translitterate = translitterate

    tools_pkg = types.ModuleType("tools")
    tools_pkg.__path__ = [str(tools_dir)]
    tools_pkg.G = g_mod
    tools_pkg.T = t_mod

    return tools_pkg, g_mod, t_mod, translit_mod


@pytest.fixture(scope="module")
def s_module(tmp_path_factory):
    """Import tools.S with stubbed dependencies and temp databases."""
    base_dir = tmp_path_factory.mktemp("s_module_data")
    quran_db = base_dir / "quran.db"
    lexicon_db = base_dir / "lexicon.db"
    corpus_db = base_dir / "corpus.db"

    _build_quran_db(quran_db)
    _build_lexicon_db(lexicon_db)
    _build_corpus_db(corpus_db)

    tools_dir = Path(__file__).resolve().parents[1] / "tools"
    tools_pkg, g_mod, t_mod, translit_mod = _make_stub_modules(
        base_dir,
        quran_db,
        lexicon_db,
        corpus_db,
        tools_dir,
    )

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setitem(sys.modules, "tools", tools_pkg)
        monkeypatch.setitem(sys.modules, "tools.G", g_mod)
        monkeypatch.setitem(sys.modules, "tools.T", t_mod)
        monkeypatch.setitem(sys.modules, "tools.translitteration", translit_mod)
        monkeypatch.delitem(sys.modules, "tools.S", raising=False)
        try:
            yield importlib.import_module("tools.S"), g_mod, base_dir
        finally:
            sys.modules.pop("tools.S", None)


def test_pool_tracks_jobs(qapp, s_module):
    """_Pool should track running jobs, emit counts, and clear uniq ids."""
    module, _g, _tmp = s_module

    pool = module._Pool()
    states = []
    pool.state.connect(states.append)

    class _Job(module.QRunnable):
        name = "job"

        def run(self):
            # Mark job done when executed.
            self.done(self.name)

    pool.start(_Job(), uniq="unique")
    QThreadPool.waitForDone(pool, 1000)

    assert pool.count == 0
    assert pool.jobs == []
    assert pool.uniqids == []
    assert states[0] >= 1


def test_settings_build_and_save(s_module, tmp_path):
    """_Settings should build defaults and persist updated values."""
    module, _g, _tmp = s_module

    class _TestSettings(module._Settings):
        defaults = {"alpha": 1, "beta": "two"}

    stg = _TestSettings()
    stg.filename = str(tmp_path / "settings.db")
    stg.create_db_link()

    stg.buildCoreSettings()

    stg.alpha = 42
    stg.saveSetting("alpha")

    cur = stg.cursor.execute("SELECT value FROM settings WHERE field='alpha'").fetchone()[0]
    assert int(cur) == 42


def test_global_settings_yaml_and_theme_lang(qapp, s_module, tmp_path):
    """GlobalSettings should read/write YAML and apply theme/lang changes."""
    module, g_mod, _tmp = s_module

    settings = module.GLOBAL
    settings.filename = str(tmp_path / "config.yaml")

    settings._yaml_write({"lang": "en", "theme": "light"})
    loaded = settings._yaml_read()
    assert loaded["lang"] == "en"

    settings.setTheme("light")
    settings.setLang("en")

    # Ensure default-path helpers run without errors.
    sample = str(tmp_path / "file.typer")
    settings.setDefaultPath(sample)
    settings.setLastFile(sample)


def test_quran_and_lexicon_access(qapp, s_module):
    """Quran and Lexicon should provide basic accessors."""
    module, _g, _tmp = s_module

    quran = module.GLOBAL.QURAN
    page = quran.getPageContent(1)
    assert page and page[0]

    assert quran.getSuratContent(1) == ["Ayat 1", "Ayat 2"]

    # Load Lexicon and ensure a lookup works.
    module.GLOBAL.filename = str(_tmp / "config.yaml")
    module.GLOBAL._yaml_write({"lang": "en", "theme": "light"})
    # Avoid background corpus initialization during tests.
    module.GLOBAL.CORPUS.init = lambda: None
    module.GLOBAL.loadSettings()

    res, root = module.GLOBAL.LEXICON.find("word")
    assert res is not None
    assert root == "root"


def test_local_settings_create_and_topics(qapp, s_module, tmp_path):
    """LocalSettings should create project DB, manage topics, and handle PDFs."""
    module, _g, _tmp = s_module

    local = module.LocalSettings()
    db_path = tmp_path / "project.db"
    local.createSettings(str(db_path))

    # Update a page, mark modified, and save.
    local.page = 1
    local.BOOK[1] = local.BOOK.Page("<p>hello</p>")
    local.BOOK.setModified(1)
    local.BOOK.saveAllPage()

    assert local.BOOK.isModified() is False

    # Topics management.
    topic = local.TOPICS.Topic("alpha", "theme")
    local.TOPICS.addTopic("alpha", "theme", page=1)
    local.saveTopics([topic], [])
    local.changeTopicDomain("alpha", "theme")

    # Visual settings persistence.
    local.saveVisualSettings()

    # PDF handling.
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4")
    local.digestPDF(str(pdf_path))
    assert local.pdf_name == "sample.pdf"
    assert local.PDF


def test_config_object_sections(s_module):
    """ConfigObject should load sections from nested dictionaries."""
    module, _g, _tmp = s_module

    cfg = module.ConfigObject({"a": {"x": 1}, "b": {"y": 2}})
    assert "a" in cfg.sections
    assert cfg.sections["b"]["y"] == 2
