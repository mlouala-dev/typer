# بسم الله الرحمان الرحيم
"""
Audio-related background workers.

This module groups the QThread/QRunnable helpers used by the app to:
- record audio in the background,
- convert WAV recordings to OGG/Opus,
- build an audio time map from files on disk,
- map rich-text blocks to audio timestamps,
- and open an external player at a computed seek time.
"""
import re
import os
import shutil
import win32api

import soundfile
import wave
import pyaudio
from id3parse import ID3, ID3TextFrame
from time import localtime, strftime

from PyQt6.QtCore import QThread, pyqtSignal, QRunnable
from PyQt6.QtGui import QTextDocument

from tools import G, S, T


class AudioWorker(QThread):
    """
    QThread for asynchronous audio recording.

    Emits:
    - finished: when recording is done and the file is saved.
    - progress: elapsed seconds (approximate).
    - audio_pike: normalized volume (0-100) for UI meters.
    """
    finished = pyqtSignal()
    progress = pyqtSignal(int)
    audio_pike = pyqtSignal(int)
    filename = ''
    running = False

    def run(self):
        """
        Record audio until `stop()` is called, then persist the WAV file.

        The recording uses PyAudio with the user-selected input device.
        Volume is normalized against a sliding window to provide a stable
        UI meter signal via `audio_pike`.
        """
        chunk = 1024
        sample_format = pyaudio.paInt16
        channels = G.audio_input_devices[S.GLOBAL.audio_input_device]['channels']
        index = G.audio_input_devices[S.GLOBAL.audio_input_device]['id']
        sample_rate = S.GLOBAL.audio_sample_rate

        # We store the file in the configured audio record path.
        filename = os.path.join(S.GLOBAL.audio_record_path, f'{self.filename}.wav')

        # Specify the recording settings and open the input stream.
        pa = pyaudio.PyAudio()
        stream = pa.open(format=sample_format,
                         channels=channels,
                         rate=sample_rate,
                         input=True,
                         frames_per_buffer=chunk,
                         input_device_index=index)

        # Start recording until the user asks to stop.
        self.running = True

        i, frames = 0, []
        zero = 0
        last_pikes = list(range(10))
        while self.running:
            data = stream.read(chunk)

            # Roughly normalize volume to a 0-100 scale using recent values.
            volume = max(0, sum(list(data)) - zero)
            if not i:
                zero = volume
                volume = 0

            last_pikes.insert(0, volume)
            last_pikes = last_pikes[:9]
            mn = min(last_pikes)
            mx = max(last_pikes) - mn
            volume -= mn

            try:
                volume /= mx

            except ZeroDivisionError:
                pass

            finally:
                volume *= 100

            self.audio_pike.emit(int(volume))
            self.progress.emit(int(float(i) * chunk // sample_rate))

            # Store raw frame data to write to disk at the end.
            frames.append(data)
            i += 1

        # Stop the recording and save the file.
        stream.stop_stream()
        stream.close()
        pa.terminate()

        # Persist the WAV file with the original settings.
        sf = wave.open(filename, 'wb')
        sf.setnchannels(channels)
        sf.setsampwidth(pa.get_sample_size(sample_format))
        sf.setframerate(sample_rate)
        sf.writeframes(b''.join(frames))
        sf.close()

        # Signal that the recording is done.
        self.finished.emit()

    def stop(self):
        """Stop the recording loop."""
        self.running = False


class AudioConverter(QRunnable):
    """Convert a recorded WAV file to OGG/Opus and kick off probing."""
    name = 'AudioConverter'

    def __init__(self, filepath):
        """
        Args:
            filepath: Base name of the WAV file (without extension).
        """
        super().__init__()
        self.filepath = os.path.join(S.GLOBAL.audio_record_path, f'{filepath}.wav')

    def run(self):
        """Convert to OGG/Opus, remove the WAV, then probe metadata."""
        new_path = self.filepath.replace('.wav', '.ogg')

        data, samplerate = soundfile.read(self.filepath)
        soundfile.write(new_path, data, samplerate, format='OGG', subtype='OPUS')

        os.remove(self.filepath)
        S.POOL.start(AudioMap.FileProbe(new_path, S.GLOBAL.AUDIOMAP.digest))

        self.done(self.name)


class AudioMap(QRunnable):
    """
    Build and query a time map of audio recordings in a folder.

    The map keys by "max" (end timestamp) and stores time ranges and metadata
    used to align text blocks with audio segments.
    """
    name = 'AudioMap'

    class FileProbe(QRunnable):
        """Probe a single audio file to extract duration and timestamps."""
        name = 'FileProbe'

        def __init__(self, file, callback_fn):
            """
            Args:
                file: Full path to the OGG file to probe.
                callback_fn: Function to receive the extracted metadata dict.
            """
            self.filepath = file
            self.callback_fn = callback_fn
            super().__init__()

        def run(self):
            """Extract duration and timestamps, then call back with metadata."""
            path, file = os.path.split(self.filepath)
            file = os.path.splitext(file)[0]
            id3 = ID3.from_file(self.filepath)

            try:
                # Duration is stored in a text frame (TPE1) as seconds.
                duration = int(id3.find_frame_by_name('TPE1').text)

            except ValueError:
                G.warning(f'duration not found for "{file}", searching')

                try:
                    # Fallback to reading the file and computing duration.
                    data, samplerate = soundfile.read(self.filepath)
                    duration = len(data) / float(samplerate)

                except (soundfile.SoundFileError, soundfile.SoundFileRuntimeError, soundfile.LibsndfileError):
                    duration = 0

                # Persist duration for future probes.
                id3.add_frame(ID3TextFrame.from_scratch('TPE1', str(int(duration))))

            finally:
                id3.to_file()

            # Filenames are expected to start with a unix timestamp.
            real_time = int(file.split('_')[0])
            time_str = strftime('%Y-%m-%d %H:%M:%S', localtime(real_time))

            self.callback_fn({
                'path': self.filepath,
                'min': real_time - duration,
                'max': real_time,
                'time': time_str,
                'duration': duration
            })

            self.done(self.name)

    def __init__(self, folder):
        """
        Args:
            folder: Root directory containing OGG recordings.
        """
        self.folder = folder
        self.map = {}
        super().__init__()

    def run(self):
        """Scan the folder for OGG files and start probes for each."""
        joblist = set()
        for dirpath, dirnames, filenames in os.walk(self.folder):
            for file in filter(lambda x: x.endswith('.ogg'), filenames):
                joblist.add(os.path.join(dirpath, file))

        S.POOL.count += len(joblist)

        # Probe each file asynchronously; weight 0 to avoid UI bias.
        for path in joblist:
            S.POOL.start(self.FileProbe(path, self.digest), weight=0)

        self.done(self.name)

    def digest(self, obj):
        """Store a probe result by its end timestamp."""
        self.map[obj['max']] = obj

    def find(self, realtime) -> int:
        """
        Find the map key whose time range includes `realtime`.

        Returns:
            The map key (end timestamp) if found; otherwise -1.
        """
        for t in sorted(self.map.keys()):
            if t > realtime:
                break
        else:
            return -1

        if realtime > self.map[t]['min']:
            return t

        return -1

    def play(self, index, realtime):
        """
        Open the external player at the computed seek time.

        Note: This currently targets PotPlayer directly. A settings-driven
        player choice would be preferable.
        """
        # Manual adjustment: seek 5 seconds earlier.
        time = realtime - self.map[index]['min'] - 5

        player = shutil.which('PotPlayerMini64.exe') or shutil.which('PotPlayerMini.exe')
        if player is None:
            for variable in ('ProgramW6432', 'ProgramFiles', 'ProgramFiles(x86)'):
                if root := os.getenv(variable):
                    folder = os.path.join(root, 'DAUM', 'PotPlayer')
                    player = shutil.which(os.path.join(folder, 'PotPlayerMini64.exe'))
                    player = player or shutil.which(os.path.join(folder, 'PotPlayerMini.exe'))
                    if player is not None:
                        break
        if player is None:
            G.warning('Install PotPlayer or add its executable to PATH to play recordings.')
            return

        win32api.ShellExecute(0, "open", player, f'"{self.map[index]["path"]}" /seek={int(time)}', None, 1)


class graphBlockMap(QRunnable):
    """Map QTextDocument block positions to y/height values for UI layouts."""
    name = 'graphBlockMap'

    def __init__(self, document: QTextDocument, callback_fn):
        """
        Args:
            document: QTextDocument to read block geometry from.
            callback_fn: Function to receive the map dict.
        """
        self.callback_fn = callback_fn
        self.doc = document.clone()

        super().__init__()

    def run(self):
        """Compute per-block layout positions and report them."""
        self.doc.size()
        map = {}

        for block_id in range(self.doc.blockCount()):
            block = self.doc.findBlockByNumber(block_id)
            map[block_id] = (block.layout().position().y() + 1, block.layout().boundingRect().height() - 2)

        self.callback_fn(map)
        self.done(self.name)


class solveAudioMapping(QRunnable):
    """Associate text blocks with the nearest audio segment."""
    name = 'solveAudioMapping'

    def __init__(self, html: str, callback_fn):
        """
        Args:
            html: Full HTML content to parse.
            callback_fn: Function to receive the block->audio map.
        """
        self.callback_fn = callback_fn
        self.html = re.split('<body.*?>', html)[-1].split('\n')

        super().__init__()

    def run(self):
        """Resolve block indices to audio timestamps using paragraph markers."""
        blocks = {}

        for i, html_block in enumerate(self.html):
            if T.HTML.hasParagraphTime(html_block):
                solve = S.GLOBAL.AUDIOMAP.find(T.HTML.paragraphTime(html_block))
                blocks[i - 1] = solve
                
            else:
                blocks[i - 1] = -2

        self.callback_fn(blocks)
        self.done(self.name)
