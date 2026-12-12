"""
Grammar checking and highlighting support using LanguageTool.

This module provides a background manager that:
- Detects language per block (with document-level fallback).
- Calls a LanguageTool HTTP server for grammar suggestions.
- Caches results per text block and exposes issues for highlighting.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from collections import deque
import atexit
import json
import os
import shutil
import time
import subprocess
import urllib.parse
import urllib.request
import urllib.error

from PyQt6.QtCore import QObject, pyqtSignal, QRunnable, QTimer, Qt
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QInputDialog,
    QMessageBox,
    QProgressDialog,
)

from tools import G, S, T


def parse_ignored_rules(raw) -> set[str]:
    if not raw:
        return set()
    if isinstance(raw, (set, tuple, list)):
        return {str(item).strip() for item in raw if str(item).strip()}
    if isinstance(raw, str):
        parts = []
        for token in raw.replace("\n", ",").replace(";", ",").split(","):
            token = token.strip()
            if token:
                parts.append(token)
        return set(parts)
    return set()


@dataclass
class GrammarIssue:
    start: int
    length: int
    message: str
    replacements: list[str] = field(default_factory=list)
    rule_id: str = ""
    severity: int = 2
    lang: str = ""
    source: str = "languagetool"


@dataclass
class BlockState:
    text_hash: int
    revision: int
    issues: list[GrammarIssue] = field(default_factory=list)
    lang: str = ""
    pending: bool = False
    updated_at: float = 0.0


class LanguageToolServer:
    """
    Lightweight controller for a local LanguageTool HTTP server.
    """
    def __init__(self, home: str, host: str, port: int, autostart: bool = True):
        self.home = home
        self.host = host
        self.port = port
        self.autostart = autostart
        self.process = None
        self._starting = False
        atexit.register(self.stop)

    def _resolve_server_jar(self) -> str | None:
        if not self.home:
            return None

        # If user provided a direct jar path, use it.
        if self.home.lower().endswith(".jar") and os.path.isfile(self.home):
            return self.home

        # Search for the server jar inside the provided folder.
        direct = os.path.join(self.home, "languagetool-server.jar")
        if os.path.isfile(direct):
            return direct

        try:
            for root, _dirs, files in os.walk(self.home):
                if "languagetool-server.jar" in files:
                    return os.path.join(root, "languagetool-server.jar")
        except OSError:
            return None

        return None

    def _base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def is_running(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self._base_url()}/v2/languages", timeout=0.25) as resp:
                return resp.status == 200
        except Exception:
            return False

    def start(self) -> bool:
        if self.is_running():
            return True
        if self._starting:
            return False
        # Java can take longer than the readiness wait to initialize. Keep the
        # existing process instead of spawning another server on every check.
        if self.process is not None and self.process.poll() is None:
            return False
        self._starting = True

        jar = self._resolve_server_jar()
        if not jar:
            G.error("LanguageTool server jar not found.")
            self._starting = False
            return False

        # Prefer Java's windowless launcher on Windows. Some PATH-provided
        # java.exe launchers spawn another process that can open a console.
        java = (shutil.which("javaw") or "java") if os.name == "nt" else "java"
        cmd = [
            java,
            "-cp",
            jar,
            "org.languagetool.server.HTTPServer",
            "--port",
            str(self.port),
            "--allow-origin",
            "*",
        ]

        try:
            self.process = subprocess.Popen(
                cmd,
                cwd=os.path.dirname(jar),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                # Redirecting output alone still creates a console when the
                # parent is a windowed Windows executable.
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except Exception as exc:
            G.exception(exc)
            self._starting = False
            return False

        # Wait briefly for the server to become available.
        for _ in range(10):
            if self.is_running():
                self._starting = False
                return True
            time.sleep(0.2)
        self._starting = False
        return False

    def ensure_running(self) -> bool:
        if self.is_running():
            return True
        if not self.autostart:
            return False
        return self.start()

    def stop(self):
        if self.process and self.process.poll() is None:
            try:
                self.process.terminate()
            except Exception:
                return


class LanguageToolClient:
    def __init__(self, server: LanguageToolServer, timeout: float = 2.5):
        self.server = server
        self.timeout = timeout

    def _base_url(self) -> str:
        return f"http://{self.server.host}:{self.server.port}"

    def check(self, text: str, language: str = "auto", mother_tongue: str | None = None) -> dict:
        if not self.server.ensure_running():
            raise RuntimeError("LanguageTool server unavailable")

        payload = {
            "text": text,
            "language": language or "auto",
        }
        if mother_tongue:
            payload["motherTongue"] = mother_tongue

        data = urllib.parse.urlencode(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self._base_url()}/v2/check",
            data=data,
            method="POST",
        )
        req.add_header("Content-Type", "application/x-www-form-urlencoded")

        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            body = resp.read()
            return json.loads(body.decode("utf-8"))


class _GrammarResultEmitter(QObject):
    result = pyqtSignal(object)


class GrammarWorker(QRunnable):
    name = "GrammarWorker"

    def __init__(self, emitter: _GrammarResultEmitter, client: LanguageToolClient, block_number: int,
                 text: str, text_hash: int, revision: int, language: str, offset_shift: int = 0):
        super().__init__()
        self.emitter = emitter
        self.client = client
        self.block_number = block_number
        self.text = text
        self.text_hash = text_hash
        self.revision = revision
        self.language = language
        self.offset_shift = offset_shift

    @staticmethod
    def _severity_for(match: dict) -> int:
        rule = match.get("rule", {}) if isinstance(match, dict) else {}
        issue_type = str(rule.get("issueType", "")).lower()
        category = str(rule.get("category", {}).get("id", "")).lower()

        if issue_type in ("grammar", "misspelling", "typographical"):
            return 3
        if issue_type in ("style", "locale-violation"):
            return 2
        if category in ("style", "typos"):
            return 2
        return 1

    def _parse_issues(self, result: dict) -> tuple[list[GrammarIssue], str]:
        issues: list[GrammarIssue] = []
        detected_lang = ""
        ignored_rules = parse_ignored_rules(getattr(S.GLOBAL, "grammar_ignored_rules", ""))
        if isinstance(result, dict):
            lang = result.get("language", {}) or {}
            if isinstance(lang, dict):
                detected_lang = str(lang.get("code", "") or "")

        for match in result.get("matches", []) if isinstance(result, dict) else []:
            rule = match.get("rule", {}) if isinstance(match, dict) else {}
            issue_type = str(rule.get("issueType", "")).lower()
            if issue_type == "misspelling":
                continue
            rule_id = str(rule.get("id", "") or "")
            if rule_id and rule_id in ignored_rules:
                continue

            offset = int(match.get("offset", 0) or 0)
            length = int(match.get("length", 0) or 0)
            if length <= 0 or offset < 0 or offset + length > len(self.text):
                continue

            replacements = []
            for repl in match.get("replacements", []) if isinstance(match, dict) else []:
                value = repl.get("value") if isinstance(repl, dict) else None
                if value:
                    replacements.append(value)

            issues.append(GrammarIssue(
                start=offset + self.offset_shift,
                length=length,
                message=str(match.get("message", "") or ""),
                replacements=replacements,
                rule_id=rule_id,
                severity=self._severity_for(match),
                lang=detected_lang,
            ))

        return issues, detected_lang

    def run(self):
        payload = {
            "block_number": self.block_number,
            "text_hash": self.text_hash,
            "revision": self.revision,
            "issues": [],
            "lang": "",
            "error": "",
        }

        try:
            result = self.client.check(self.text, language=self.language or "auto")
            issues, detected_lang = self._parse_issues(result)
            payload["issues"] = issues
            payload["lang"] = detected_lang
        except Exception as exc:
            payload["error"] = str(exc)

        self.emitter.result.emit(payload)


class GrammarManager(QObject):
    """
    Coordinates background grammar analysis and caching per QTextBlock.
    """
    updated = pyqtSignal(int)

    def __init__(self, document, parent=None):
        super().__init__(parent)
        self.document = document

        self._cache: dict[int, BlockState] = {}
        self._queue = deque()
        self._queued = set()
        self._active = 0
        self._max_active = 2
        self._cooldown_until = 0.0
        self._prompted_for_lt = False

        self._document_lang = ""
        self._doc_lang_timer = QTimer(self)
        self._doc_lang_timer.setSingleShot(True)
        self._doc_lang_timer.timeout.connect(self._update_document_language)

        self._emitter = _GrammarResultEmitter()
        self._emitter.result.connect(self._on_result)

        self._server = LanguageToolServer(
            home=self._resolve_languagetool_home(),
            host=getattr(S.GLOBAL, "grammar_server_host", "127.0.0.1"),
            port=int(getattr(S.GLOBAL, "grammar_server_port", 8081)),
            autostart=bool(getattr(S.GLOBAL, "grammar_autostart", True)),
        )
        self._client = LanguageToolClient(
            self._server,
            timeout=float(getattr(S.GLOBAL, "grammar_http_timeout", 2.5)),
        )

    @staticmethod
    def _hash_text(text: str) -> int:
        return hash(text)

    def _resolve_languagetool_home(self) -> str:
        env_home = os.environ.get("LANGUAGETOOL_HOME") or ""
        if env_home:
            return env_home

        home = getattr(S.GLOBAL, "languagetool_home", "") or ""
        if home:
            return home

        return G.abs_path("tools/LanguageTool")

    def _ensure_languagetool_home(self) -> bool:
        # If we don't auto-start the LT server, we don't need a local jar.
        # This allows using an externally managed LT instance (or test stubs).
        if not getattr(self._server, "autostart", True):
            return True

        if self._server._resolve_server_jar():
            return True

        if self._prompted_for_lt:
            return False

        # Avoid UI prompts if no Qt application is running (e.g. unit tests).
        if QApplication.instance() is None:
            return False

        self._prompted_for_lt = True
        home = self._prompt_languagetool_home()
        if home:
            self._server.home = home
            try:
                S.GLOBAL.languagetool_home = home
                S.GLOBAL.saveSetting("languagetool_home")
            except Exception:
                pass

            if self._server._resolve_server_jar():
                self._prompted_for_lt = False
                return True

        return False

    def _prompt_languagetool_home(self) -> str:
        parent = self.parent() if isinstance(self.parent(), QObject) else None
        message = (
            "LanguageTool was not found.\n\n"
            "Choose an existing installation folder or download it now."
        )
        dialog = QMessageBox(parent)
        dialog.setWindowTitle("LanguageTool")
        dialog.setText(message)
        dialog.setIcon(QMessageBox.Icon.Information)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        browse_btn = dialog.addButton("Browse...", QMessageBox.ButtonRole.ActionRole)
        download_btn = dialog.addButton("Download", QMessageBox.ButtonRole.AcceptRole)
        dialog.addButton(QMessageBox.StandardButton.Cancel)
        dialog.exec()

        clicked = dialog.clickedButton()
        if clicked == browse_btn:
            chosen = QFileDialog.getExistingDirectory(
                parent,
                "Select LanguageTool directory",
                getattr(S.GLOBAL, "languagetool_home", "") or G.abs_path(),
            )
            return chosen or ""

        if clicked == download_btn:
            target = getattr(S.GLOBAL, "languagetool_home", "") or G.abs_path("tools/LanguageTool")
            return self._download_languagetool(target)

        return ""

    def _download_languagetool(self, target_dir: str) -> str:
        os.makedirs(target_dir, exist_ok=True)
        default_url = "https://languagetool.org/download/snapshots/LanguageTool-latest-snapshot.zip"
        url = default_url

        while True:
            try:
                self._download_zip(url, target_dir)
                return target_dir
            except Exception as exc:
                prompt = (
                    f"Failed to download LanguageTool from:\n{url}\n\n"
                    f"Error: {exc}\n\n"
                    "Enter a new URL:"
                )
                new_url, ok = QInputDialog.getText(
                    self.parent() if isinstance(self.parent(), QObject) else None,
                    "LanguageTool Download",
                    prompt,
                    text=url,
                )
                if not ok or not new_url.strip():
                    return ""
                url = new_url.strip()

    def _download_zip(self, url: str, target_dir: str):
        zip_path = os.path.join(target_dir, "LanguageTool-latest-snapshot.zip")
        parent = self.parent() if isinstance(self.parent(), QObject) else None

        try:
            # Some servers block Python's default urllib UA and return 403.
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Typer/1.0",
                    "Accept": "*/*",
                },
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                total = int(resp.headers.get("Content-Length", 0) or 0)
                progress = QProgressDialog("Downloading LanguageTool...", "Cancel", 0, total if total else 0, parent)
                progress.setWindowTitle("LanguageTool")
                progress.setWindowModality(Qt.WindowModality.ApplicationModal)
                progress.setMinimumDuration(0)
                progress.show()

                downloaded = 0
                with open(zip_path, "wb") as f:
                    while True:
                        chunk = resp.read(1024 * 64)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total:
                            progress.setValue(downloaded)
                        QApplication.processEvents()
                        if progress.wasCanceled():
                            raise RuntimeError("Download canceled.")
                progress.setValue(total if total else 0)

            # Extract with progress
            import zipfile

            with zipfile.ZipFile(zip_path, "r") as zf:
                members = zf.infolist()
                progress = QProgressDialog("Extracting LanguageTool...", "Cancel", 0, len(members), parent)
                progress.setWindowTitle("LanguageTool")
                progress.setWindowModality(Qt.WindowModality.ApplicationModal)
                progress.setMinimumDuration(0)
                progress.show()

                for idx, member in enumerate(members, start=1):
                    zf.extract(member, target_dir)
                    progress.setValue(idx)
                    QApplication.processEvents()
                    if progress.wasCanceled():
                        raise RuntimeError("Extraction canceled.")
        finally:
            try:
                if os.path.isfile(zip_path):
                    os.remove(zip_path)
            except OSError:
                pass

    def apply_settings(self):
        new_home = self._resolve_languagetool_home()
        new_host = getattr(S.GLOBAL, "grammar_server_host", "127.0.0.1")
        new_port = int(getattr(S.GLOBAL, "grammar_server_port", 8081))
        new_autostart = bool(getattr(S.GLOBAL, "grammar_autostart", True))
        new_timeout = float(getattr(S.GLOBAL, "grammar_http_timeout", 2.5))

        if (new_home, new_host, new_port) != (self._server.home, self._server.host, self._server.port):
            self._server.stop()

        self._server.home = new_home
        self._server.host = new_host
        self._server.port = new_port
        self._server.autostart = new_autostart
        self._client.timeout = new_timeout
        self._prompted_for_lt = False
        self._doc_lang_timer.stop()
        if self._enabled():
            self._ensure_languagetool_home()
            self.on_document_edit()
        else:
            self._queue.clear()
            self._queued.clear()
            self._cache.clear()
            self._document_lang = ""

    @staticmethod
    def _enabled() -> bool:
        return (
            getattr(S.GLOBAL, "check_grammar", False)
            and str(getattr(S.GLOBAL, "grammar_provider", "languagetool")).lower() == "languagetool"
        )

    def _document_detection_enabled(self) -> bool:
        return self._enabled() and getattr(S.GLOBAL, "grammar_use_document_lang", True)

    def on_document_edit(self):
        if not self._document_detection_enabled():
            self._doc_lang_timer.stop()
            return
        delay = int(getattr(S.GLOBAL, "grammar_doc_detect_delay_ms", 800))
        self._doc_lang_timer.start(delay)

    def _update_document_language(self):
        if not self._document_detection_enabled() or not self.document:
            return

        min_len = int(getattr(S.GLOBAL, "grammar_doc_detect_min_len", 200))
        max_len = int(getattr(S.GLOBAL, "grammar_doc_detect_max_len", 2000))
        text = self.document.toPlainText()
        sample = text.replace(chr(T.TEXT.audio_char), "")[:max_len].strip()
        if len(sample) < min_len:
            return

        if not self._ensure_languagetool_home():
            return

        worker = GrammarWorker(
            self._emitter,
            self._client,
            block_number=-1,
            text=sample,
            text_hash=self._hash_text(sample),
            revision=self.document.revision() if hasattr(self.document, "revision") else 0,
            language="auto",
        )
        S.POOL.start(worker, weight=0)

    @staticmethod
    def _strip_leading_audio_char(text: str) -> tuple[str, int]:
        if not text:
            return text, 0
        audio = chr(T.TEXT.audio_char)
        shift = 0
        while text.startswith(audio):
            text = text[1:]
            shift += 1
        return text, shift

    def issues_for_block(self, block, text: str) -> list[GrammarIssue]:
        if not self._enabled():
            return []

        if time.time() < self._cooldown_until:
            return []

        if not self._ensure_languagetool_home():
            return []

        if not text or not text.strip():
            return []

        cleaned_text, offset_shift = self._strip_leading_audio_char(text)
        if not cleaned_text.strip():
            return []

        max_len = int(getattr(S.GLOBAL, "grammar_max_block_len", 4000))
        min_len = int(getattr(S.GLOBAL, "grammar_min_block_len", 20))
        if len(cleaned_text) < min_len or len(cleaned_text) > max_len:
            return []

        block_number = block.blockNumber() if block is not None else -1
        revision = block.revision() if block is not None else 0
        text_hash = self._hash_text(text)
        state = self._cache.get(block_number)

        if state and state.text_hash == text_hash and state.revision == revision and not state.pending:
            return state.issues

        language = "auto"
        if getattr(S.GLOBAL, "grammar_use_document_lang", True) and self._document_lang:
            language = self._document_lang

        self._cache[block_number] = BlockState(
            text_hash=text_hash,
            revision=revision,
            issues=state.issues if state and state.text_hash == text_hash else [],
            lang=state.lang if state else "",
            pending=True,
        )

        self._enqueue(block_number, cleaned_text, text_hash, revision, language, offset_shift)
        return self._cache[block_number].issues

    def issue_at(self, block_number: int, pos: int) -> GrammarIssue | None:
        state = self._cache.get(block_number)
        if not state:
            return None
        for issue in state.issues:
            if issue.start <= pos < issue.start + issue.length:
                return issue
        return None

    def issue_for_range(self, block_number: int, start: int, end: int) -> GrammarIssue | None:
        state = self._cache.get(block_number)
        if not state:
            return None
        if start > end:
            start, end = end, start
        for issue in state.issues:
            issue_end = issue.start + issue.length
            if start <= issue_end and end >= issue.start:
                return issue
        return None

    def _enqueue(self, block_number: int, text: str, text_hash: int, revision: int, language: str, offset_shift: int):
        key = (block_number, text_hash)
        if key in self._queued:
            return
        self._queued.add(key)
        self._queue.append((block_number, text, text_hash, revision, language, offset_shift))
        self._drain()

    def _drain(self):
        if not self._enabled():
            return
        while self._active < self._max_active and self._queue:
            block_number, text, text_hash, revision, language, offset_shift = self._queue.popleft()
            key = (block_number, text_hash)
            if key in self._queued:
                self._queued.remove(key)
            self._active += 1
            worker = GrammarWorker(
                self._emitter,
                self._client,
                block_number=block_number,
                text=text,
                text_hash=text_hash,
                revision=revision,
                language=language,
                offset_shift=offset_shift,
            )
            S.POOL.start(worker, weight=0)

    def _on_result(self, payload: dict):
        try:
            block_number = payload.get("block_number")
            text_hash = payload.get("text_hash")
            revision = payload.get("revision")
            issues = payload.get("issues", [])
            lang = payload.get("lang", "")
            error = payload.get("error", "")
        except Exception:
            self._active = max(0, self._active - 1)
            self._drain()
            return

        if block_number == -1:
            if lang and self._document_detection_enabled():
                self._document_lang = lang
            return

        self._active = max(0, self._active - 1)
        if not self._enabled():
            return

        state = self._cache.get(block_number)
        if not state or state.text_hash != text_hash or state.revision != revision:
            self._drain()
            return

        if error:
            G.warning("Grammar check failed:", error)
            self._cooldown_until = time.time() + 5.0
            state.pending = False
            self._drain()
            return

        if lang:
            self._document_lang = lang
            state.lang = lang

        state.issues = issues if isinstance(issues, list) else []
        state.pending = False
        state.updated_at = time.time()
        self.updated.emit(block_number)
        self._drain()
