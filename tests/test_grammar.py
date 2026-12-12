from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("PyQt6")

from PyQt6.QtGui import QTextDocument

import tools.Grammar as Grammar


@pytest.mark.parametrize("platform, windowless_java", [("nt", "javaw.exe"), ("nt", None), ("posix", None)])
def test_languagetool_starts_without_console_or_inherited_streams(monkeypatch, platform, windowless_java):
    server = Grammar.LanguageToolServer("", "127.0.0.1", 8081)
    jar = Grammar.os.path.join("LanguageTool", "languagetool-server.jar")
    monkeypatch.setattr(server, "_resolve_server_jar", lambda: jar)
    running = iter([False, True])
    monkeypatch.setattr(server, "is_running", lambda: next(running))
    monkeypatch.setattr(Grammar, "os", SimpleNamespace(name=platform, path=Grammar.os.path))
    monkeypatch.setattr(Grammar.shutil, "which", lambda executable: windowless_java)
    # Also exercise the Windows branch when tests run on another OS.
    monkeypatch.setattr(Grammar.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    calls = []
    process = SimpleNamespace(poll=lambda: None)

    def fake_popen(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return process

    monkeypatch.setattr(Grammar.subprocess, "Popen", fake_popen)

    assert server.start() is True
    assert server.process is process
    assert server._starting is False
    assert len(calls) == 1
    cmd, options = calls[0]
    assert cmd == [windowless_java or "java", "-cp", jar, "org.languagetool.server.HTTPServer",
                   "--port", "8081", "--allow-origin", "*"]
    assert options["cwd"] == Grammar.os.path.dirname(jar)
    for stream in ("stdin", "stdout", "stderr"):
        assert options[stream] == Grammar.subprocess.DEVNULL
    assert options["creationflags"] == (0x08000000 if platform == "nt" else 0)


def test_languagetool_slow_start_does_not_spawn_duplicate_servers(monkeypatch):
    server = Grammar.LanguageToolServer("", "127.0.0.1", 8081)
    monkeypatch.setattr(server, "_resolve_server_jar", lambda: "languagetool-server.jar")
    monkeypatch.setattr(server, "is_running", lambda: False)
    monkeypatch.setattr(Grammar.time, "sleep", lambda _seconds: None)
    calls = []
    process = SimpleNamespace(poll=lambda: None)

    def fake_popen(*args, **kwargs):
        calls.append((args, kwargs))
        return process

    monkeypatch.setattr(Grammar.subprocess, "Popen", fake_popen)

    assert server.ensure_running() is False
    for _ in range(5):
        assert server.ensure_running() is False
    assert len(calls) == 1
    assert server.process is process

    monkeypatch.setattr(server, "is_running", lambda: True)
    assert server.ensure_running() is True
    assert len(calls) == 1


def test_languagetool_restarts_after_process_exits(monkeypatch):
    server = Grammar.LanguageToolServer("", "127.0.0.1", 8081)
    server.process = SimpleNamespace(poll=lambda: 1)
    monkeypatch.setattr(server, "_resolve_server_jar", lambda: "languagetool-server.jar")
    running = iter([False, True])
    monkeypatch.setattr(server, "is_running", lambda: next(running))
    process = SimpleNamespace(poll=lambda: None)
    monkeypatch.setattr(Grammar.subprocess, "Popen", lambda *args, **kwargs: process)

    assert server.start() is True
    assert server.process is process


class _DummyPool:
    def start(self, runnable, **_kwargs):
        if hasattr(runnable, "run"):
            runnable.run()


class _DummyGlobal:
    check_grammar = True
    grammar_provider = "languagetool"
    grammar_autostart = False
    grammar_server_host = "127.0.0.1"
    grammar_server_port = 8081
    grammar_http_timeout = 0.1
    grammar_min_block_len = 1
    grammar_max_block_len = 4000
    grammar_use_document_lang = False
    grammar_doc_detect_delay_ms = 1
    grammar_doc_detect_min_len = 0
    grammar_doc_detect_max_len = 2000
    languagetool_home = ""
    grammar_ignored_rules = ""

    def saveSetting(self, *_args, **_kwargs):
        return None


def test_grammar_manager_caches_results(monkeypatch):
    dummy_global = _DummyGlobal()
    monkeypatch.setattr(Grammar.S, "GLOBAL", dummy_global, raising=False)
    monkeypatch.setattr(Grammar.S, "POOL", _DummyPool(), raising=False)

    calls = {"count": 0}

    def fake_check(_text, language="auto", mother_tongue=None):
        calls["count"] += 1
        return {
            "matches": [
                {
                    "offset": 0,
                    "length": 4,
                    "message": "Demo message",
                    "rule": {"id": "RULE1", "issueType": "grammar", "category": {"id": "grammar"}},
                    "replacements": [{"value": "These"}],
                }
            ],
            "language": {"code": "en"},
        }

    doc = QTextDocument()
    doc.setPlainText("This are wrong.")

    manager = Grammar.GrammarManager(doc)
    manager._client.check = fake_check

    block = doc.firstBlock()
    issues_first = manager.issues_for_block(block, block.text())
    issues_second = manager.issues_for_block(block, block.text())

    assert calls["count"] == 1
    assert issues_first or issues_second


@pytest.mark.parametrize("checking,detect_language", [(False, True), (True, False)])
def test_document_language_detection_requires_opt_in(monkeypatch, checking, detect_language):
    settings = _DummyGlobal()
    settings.check_grammar = checking
    settings.grammar_use_document_lang = detect_language
    monkeypatch.setattr(Grammar.S, "GLOBAL", settings)
    pool = SimpleNamespace(start=lambda *_args, **_kwargs: pytest.fail("document text was queued"))
    monkeypatch.setattr(Grammar.S, "POOL", pool)

    document = QTextDocument()
    document.setPlainText("The configured endpoint should never see this sample.")
    manager = Grammar.GrammarManager(document)
    manager.on_document_edit()
    assert not manager._doc_lang_timer.isActive()
    manager._update_document_language()


def test_grammar_worker_respects_ignored_rules(monkeypatch):
    dummy_global = _DummyGlobal()
    dummy_global.grammar_ignored_rules = "RULE_SKIP"
    monkeypatch.setattr(Grammar.S, "GLOBAL", dummy_global, raising=False)

    worker = Grammar.GrammarWorker(None, None, 0, "Test", 0, 0, "en")
    issues, lang = worker._parse_issues({
        "matches": [
            {
                "offset": 0,
                "length": 4,
                "message": "Demo message",
                "rule": {"id": "RULE_SKIP", "issueType": "grammar", "category": {"id": "grammar"}},
                "replacements": [{"value": "Demo"}],
            }
        ],
        "language": {"code": "en"},
    })

    assert lang == "en"
    assert issues == []
