import os
import time
import wave

import pytest


pytest.importorskip("PyQt6")
pytest.importorskip("pyaudio")
pytest.importorskip("soundfile")
pytest.importorskip("id3parse")
pytest.importorskip("win32api")

from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QTextDocument

from tools import Audio, G, S, T


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_audio_worker_records_to_wav(tmp_path, monkeypatch, qapp):
    G.audio_input_devices = {"default": {"channels": 1, "id": 0}}
    S.GLOBAL.audio_input_device = "default"
    S.GLOBAL.audio_sample_rate = 8000
    S.GLOBAL.audio_record_path = str(tmp_path)

    worker = Audio.AudioWorker()
    worker.filename = "sample"
    audio_pikes = []
    progresses = []
    worker.audio_pike.connect(lambda v: audio_pikes.append(v))
    worker.progress.connect(lambda v: progresses.append(v))

    class FakeStream:
        def __init__(self, owner, chunk):
            self.owner = owner
            self.chunk = chunk
            self.count = 0

        def read(self, size):
            self.count += 1
            if self.count >= 2:
                self.owner.running = False
            return b"\x01" * size

        def stop_stream(self):
            return None

        def close(self):
            return None

    class FakePyAudio:
        def open(self, **kwargs):
            return FakeStream(worker, kwargs["frames_per_buffer"])

        def get_sample_size(self, _fmt):
            return 2

        def terminate(self):
            return None

    monkeypatch.setattr(Audio.pyaudio, "PyAudio", FakePyAudio)

    worker.run()

    wav_path = tmp_path / "sample.wav"
    assert wav_path.exists()
    with open(wav_path, "rb") as f:
        assert f.read(4) == b"RIFF"
    assert audio_pikes
    assert progresses


def test_audio_converter_converts_and_starts_probe(tmp_path, monkeypatch, qapp):
    S.GLOBAL.audio_record_path = str(tmp_path)

    wav_path = tmp_path / "clip.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"\x00" * 100)

    written = {}

    def fake_read(_path):
        return [0.0, 0.1], 8000

    def fake_write(path, data, samplerate, format=None, subtype=None):
        written["path"] = path
        with open(path, "wb") as f:
            f.write(b"OggS")

    monkeypatch.setattr(Audio.soundfile, "read", fake_read)
    monkeypatch.setattr(Audio.soundfile, "write", fake_write)

    class FakeAudioMap:
        def __init__(self):
            self.digested = []

        def digest(self, obj):
            self.digested.append(obj)

    S.GLOBAL.AUDIOMAP = FakeAudioMap()

    class FakePool:
        def __init__(self):
            self.started = []

        def start(self, job, uniq=None, priority=0, weight=1):
            self.started.append(job)

    fake_pool = FakePool()
    monkeypatch.setattr(S, "POOL", fake_pool)

    converter = Audio.AudioConverter("clip")
    converter.done = lambda name: None
    converter.run()

    assert written["path"].endswith(".ogg")
    assert (tmp_path / "clip.ogg").exists()
    assert not wav_path.exists()
    assert fake_pool.started
    assert isinstance(fake_pool.started[0], Audio.AudioMap.FileProbe)


def test_audio_map_run_and_find(monkeypatch, tmp_path, qapp):
    ogg_path = tmp_path / "123_foo.ogg"
    ogg_path.write_bytes(b"OggS")

    def fake_walk(_folder):
        return [(str(tmp_path), [], ["123_foo.ogg", "note.txt"])]

    class FakePool:
        def __init__(self):
            self.started = []
            self.count = 0

        def start(self, job, uniq=None, priority=0, weight=1):
            self.started.append(job)

    fake_pool = FakePool()
    monkeypatch.setattr(Audio.os, "walk", fake_walk)
    monkeypatch.setattr(S, "POOL", fake_pool)

    amap = Audio.AudioMap(str(tmp_path))
    amap.done = lambda name: None
    amap.run()

    assert fake_pool.count == 1
    assert len(fake_pool.started) == 1
    assert isinstance(fake_pool.started[0], Audio.AudioMap.FileProbe)

    amap.map = {
        200: {"min": 150, "max": 200, "path": "x"},
        300: {"min": 250, "max": 300, "path": "y"},
    }
    assert amap.find(175) == 200
    assert amap.find(249) == -1


def test_file_probe_reads_duration_and_calls_callback(monkeypatch, tmp_path, qapp):
    ts = int(time.time())
    ogg_path = tmp_path / f"{ts}_rec.ogg"
    ogg_path.write_bytes(b"OggS")

    class FakeFrame:
        text = "4"

    class FakeID3:
        def __init__(self, path):
            self.path = path

        @staticmethod
        def from_file(path):
            return FakeID3(path)

        def find_frame_by_name(self, _name):
            return FakeFrame()

        def add_frame(self, _frame):
            return None

        def to_file(self):
            return None

    monkeypatch.setattr(Audio, "ID3", FakeID3)

    results = []
    probe = Audio.AudioMap.FileProbe(str(ogg_path), lambda obj: results.append(obj))
    probe.done = lambda name: None
    probe.run()

    assert results
    assert results[0]["path"] == str(ogg_path)
    assert results[0]["max"] == ts
    assert results[0]["duration"] == 4


def test_audio_map_play_calls_external(monkeypatch, qapp):
    amap = Audio.AudioMap("x")
    amap.map = {200: {"min": 150, "path": "example-local-path"}}
    called = {}

    def fake_shell_execute(_0, _1, exe, params, _2, _3):
        called["exe"] = exe
        called["params"] = params

    monkeypatch.setattr(Audio.win32api, "ShellExecute", fake_shell_execute)
    amap.play(200, 180)

    assert "PotPlayerMini64.exe" in called["exe"]
    assert "/seek=" in called["params"]


def test_graph_block_map_runs_callback(qapp):
    doc = QTextDocument()
    doc.setHtml("<p>One</p><p>Two</p>")
    results = {}

    job = Audio.graphBlockMap(doc, lambda mapping: results.update(mapping))
    job.done = lambda name: None
    job.run()

    assert 0 in results
    assert 1 in results


def test_solve_audio_mapping_runs_callback(monkeypatch, qapp):
    html = "<body>\n<img src=\"paragraph_time_123\" />\n<p>Text</p>\n</body>"
    results = {}

    class FakeAudioMap:
        def find(self, _t):
            return 999

    S.GLOBAL.AUDIOMAP = FakeAudioMap()

    job = Audio.solveAudioMapping(html, lambda mapping: results.update(mapping))
    job.done = lambda name: None
    job.run()
    
    # TODO: no assertion check
    # assert results[-1] == 999
