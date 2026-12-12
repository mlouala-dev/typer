"""
Unit tests for tools.G.

These tests create a controlled Qt environment, stub PyAudio to avoid
hardware access, and use temporary files/folders to validate path helpers,
language parsing, resource loading, shortcuts, and logging utilities.
"""
from __future__ import annotations

import importlib
import socket
import sqlite3
import sys
import types
from pathlib import Path

import pytest


pytest.importorskip("PyQt6")

from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtSql import QSqlDatabase
from PyQt6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def qapp():
    """Provide a QApplication instance for Qt-related tests."""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_stub_pyaudio():
    """Create a minimal PyAudio stub with deterministic device info."""

    class _StubPyAudio:
        _devices = [
            {
                "hostApi": 1,
                "maxInputChannels": 1,
                "index": 0,
                "name": "MicA",
                "defaultSampleRate": 44100,
            },
            {
                "hostApi": 0,
                "maxInputChannels": 2,
                "index": 1,
                "name": "MicB",
                "defaultSampleRate": 48000,
            },
            {
                "hostApi": 0,
                "maxInputChannels": 0,
                "index": 2,
                "name": "OutputOnly",
                "defaultSampleRate": 48000,
            },
        ]

        def get_device_count(self):
            return len(self._devices)

        def get_device_info_by_index(self, idx):
            return self._devices[idx]

    pyaudio_mod = types.ModuleType("pyaudio")
    pyaudio_mod.PyAudio = _StubPyAudio
    return pyaudio_mod


@pytest.fixture()
def g_module(qapp, monkeypatch, tmp_path):
    """
    Import tools.G with a stubbed PyAudio module and temporary appdata.

    This prevents hardware access and file pollution outside the test
    workspace while keeping module-level initialization intact.
    """
    # Point LOCALAPPDATA to a temporary folder.
    appdata_base = tmp_path / "appdata"
    appdata_base.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("LOCALAPPDATA", str(appdata_base))

    # Ensure argv[0] points to the repo root so rsc/ is resolvable.
    repo_root = Path(__file__).resolve().parents[1]
    monkeypatch.setattr(sys, "argv", [str(repo_root / "Typer.py")])

    # Stub out PyAudio before importing tools.G.
    monkeypatch.setitem(sys.modules, "pyaudio", _make_stub_pyaudio())

    module = importlib.import_module("tools.G")
    module = importlib.reload(module)
    return module


def test_path_helpers_and_font_tools(qapp, g_module, tmp_path, monkeypatch):
    """Path helpers and font utilities should produce consistent outputs."""
    g = g_module

    # Verify font size conversion and QFont creation.
    assert g.get_font_size(1.0) == 10
    font = g.get_font(1.0)
    assert font.pointSizeF() > 0

    # Override app root for predictable path resolution.
    monkeypatch.setattr(g, "__abs_path__", str(tmp_path))
    assert g.abs_path("file.txt") == str(tmp_path / "file.txt")

    # User path should point to home directory.
    assert "file.txt" in g.user_path("file.txt")

    # Appdata path should land under the LOCALAPPDATA test folder.
    appdata = Path(g.appdata_path("test.txt"))
    assert "Typer" in str(appdata)

    # Language path should resolve under the configured app root.
    assert Path(g.lang_path("en.yaml")).parts[-2:] == ("lang", "en.yaml")


def test_language_parsing_and_loading(qapp, g_module, tmp_path, monkeypatch):
    """Language helpers should parse YAML, list languages, and translate strings."""
    g = g_module

    # Build a temporary lang directory and files.
    lang_dir = tmp_path / "lang"
    lang_dir.mkdir()
    (lang_dir / "en.yaml").write_text(
        "main:\n  short: en\n  name: English\nstrings:\n  hello: \"Hello\"\n",
        encoding="utf-8",
    )
    (lang_dir / "fr.yaml").write_text(
        "main:\n  short: fr\n  name: French\nstrings:\n  hello: \"Bonjour\"\n",
        encoding="utf-8",
    )

    # Redirect language path to the temp directory.
    monkeypatch.setattr(g, "__abs_path__", str(tmp_path))

    # Ensure the parser reads sections correctly.
    data = g._read_lang_file(str(lang_dir / "en.yaml"))
    assert data["main"]["short"] == "en"
    assert data["strings"]["hello"] == "Hello"

    langs = g.list_langs()
    assert {item["short"] for item in langs} == {"en", "fr"}

    # Loading a missing language should fall back to English.
    assert g.load_lang("zz") is True
    assert g.tr("hello") == "Hello"

    # Direct load should update translations.
    assert g.load_lang("fr") is True
    assert g.tr("hello") == "Bonjour"


def test_resources_pixmaps_and_icons(qapp, g_module, tmp_path, monkeypatch):
    """Resource helpers should return correct types for known extensions."""
    g = g_module

    # Build resource files in a temporary rsc folder.
    rsc_dir = tmp_path / "rsc"
    rsc_dir.mkdir()
    image_path = rsc_dir / "sample.png"
    img = QImage(5, 5, QImage.Format.Format_ARGB32)
    img.fill(0xFFFF0000)
    img.save(str(image_path))

    # Override app root so rsc_path resolves to temp.
    monkeypatch.setattr(g, "__abs_path__", str(tmp_path))

    # rsc for png should return a QPixmap.
    pix = g.rsc("sample.png")
    assert isinstance(pix, QPixmap)

    # rsc for font should return a path string.
    font_path = g.rsc("font.ttf")
    assert Path(font_path).parts[-3:] == ("rsc", "fonts", "font.ttf")

    # pixmap and icon should produce Qt objects without errors.
    scaled = g.pixmap(str(image_path), 10)
    assert isinstance(scaled, QPixmap)
    assert g.icon("Any-Icon-Name") is not None


def test_open_optional_dataset_read_only(g_module, tmp_path):
    module = g_module
    path = tmp_path / "optional.sqlite"
    schema = {"entries": ("word",)}

    assert module.open_data(path, schema) is None
    assert not path.exists()

    database = sqlite3.connect(path)
    try:
        database.execute("CREATE TABLE entries (word TEXT)")
        database.execute("INSERT INTO entries VALUES ('sample')")
        database.commit()
    finally:
        database.close()

    assert module.open_data(path, {"entries": ("unknown",)}) is None
    database = module.open_data(path, schema)
    assert database is not None
    try:
        assert database.execute("SELECT word FROM entries").fetchall() == [("sample",)]
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            database.execute("INSERT INTO entries VALUES ('change')")
    finally:
        database.close()


def test_sql_connections_and_rsc_db(qapp, g_module, tmp_path, monkeypatch):
    """SQL helpers should create connections and context-managed access."""
    g = g_module

    # Create a dummy sqlite db file.
    db_path = tmp_path / "db.db"
    db_path.write_bytes(b"")

    # Override app root for rsc_path resolution.
    monkeypatch.setattr(g, "__abs_path__", str(tmp_path))
    (tmp_path / "rsc").mkdir()
    (tmp_path / "rsc" / "db.db").write_bytes(b"")

    # rsc('.db') should return a QSqlDatabase connection.
    db = g.rsc("db.db")
    assert isinstance(db, QSqlDatabase)

    # new_connection should produce a configured QSqlDatabase.
    connection = g.new_connection(str(db_path))
    assert isinstance(connection, QSqlDatabase)

    # SQLConnection should open and close without raising.
    with g.SQLConnection(str(db_path)) as conn:
        assert isinstance(conn, QSqlDatabase)


def test_audio_inputs_and_host_reachable(qapp, g_module, monkeypatch):
    """Audio device enumeration and reachability checks should behave predictably."""
    g = g_module

    # Audio inputs should reflect the stubbed PyAudio device list.
    inputs = g.get_audio_inputs()
    assert "MicB" in inputs
    assert inputs["MicB"]["channels"] == 2

    # Start a local socket server to validate reachability.
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    host, port = server.getsockname()

    assert g.is_host_reachable(host, port) is True
    server.close()

    # Force a failure path by stubbing socket to raise on connect.
    class _FailSocket:
        def connect(self, *_args, **_kwargs):
            raise OSError("connect failed")

        def shutdown(self, *_args, **_kwargs):
            return None

    monkeypatch.setattr(g.socket, "socket", lambda *_args, **_kwargs: _FailSocket())
    assert g.is_host_reachable("127.0.0.1", port) is False


def test_shortcut_bank_and_registration(qapp, g_module, monkeypatch):
    """Shortcut and Shortcut_Bank should build actions and trigger callbacks."""
    g = g_module

    # Ensure pixmap returns a valid image to build icons.
    monkeypatch.setattr(g, "pixmap", lambda *_args, **_kwargs: QPixmap(1, 1))

    triggered = {"count": 0}

    def _cb():
        triggered["count"] += 1

    # Register a shortcut and trigger it.
    shortcut = g.Shortcut("Ctrl+K", hint="Test", name="test", icon_name="Test", default_state=True)
    shortcut.register(parent=None, action=_cb)
    shortcut.trigger()

    assert triggered["count"] == 1
    assert shortcut.objectName() == "test"

    # Shortcut_Bank should store shortcuts by name.
    bank = g.Shortcut_Bank()
    bank.add(shortcut="Ctrl+Q", name="quit", hint="Quit", icon_name="Quit")
    assert "quit" in bank


def test_logging_helpers_and_decorators(qapp, g_module):
    """Logging helpers should wrap functions and accept messages without errors."""
    g = g_module

    # Basic logging utilities.
    g.warning("warn", 1)
    g.error("err", 2)
    g.exception(ValueError("boom"))
    try:
        raise ValueError("boom")
    except ValueError as exc:
        g.error_exception(exc, exc.__traceback__)

    # Decorator wrappers should return original results.
    @g.log
    def _log_fn(x):
        return x + 1

    @g.debug
    def _dbg_fn(x):
        return x + 2

    @g.time
    def _time_fn(x):
        return x + 3

    assert _log_fn(1) == 2
    assert _dbg_fn(1) == 3
    assert _time_fn(1) == 4
