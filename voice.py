import sys
import threading
import time
import re
from pathlib import Path
import numpy as np
import sounddevice as sd
import emoji

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
MODELS = ROOT / "models"
if not MODELS.is_dir() and not getattr(sys, "frozen", False):
    MODELS = ROOT.parent / "voices/kokoro"


class Voice:
    MAX_VOLUME = 200

    def __init__(self, volume=50):
        self.volume = max(0, min(self.MAX_VOLUME, int(volume)))
        self.tts = self.stt = self.stream = None
        self.frames = []
        self.device = None
        self.lock = threading.Lock()
        self.recognizer = threading.Lock()
        self.echo_text = ""
        self.echo_start = self.echo_end = 0

    def start(self):
        if self.stream is not None:
            return
        self.frames = []
        self.count = 0
        def collect(data, frames, timing, status):
            if self.count < 16000 * 45:
                self.frames.append(data.copy())
                self.count += frames
        self.stream = sd.InputStream(device=self.device,samplerate=16000, channels=1, dtype="float32", callback=collect)
        try:
            self.stream.start()
        except Exception:
            self.stream.close()
            self.stream = None
            raise

    def finish(self):
        if self.stream is None:
            return None
        self.stream.stop()
        self.stream.close()
        self.stream = None
        return np.concatenate(self.frames).reshape(-1) if self.frames else None

    def hear(self, samples):
        with self.recognizer:
            return self._hear(samples)

    def _hear(self, samples):
        if self.stt is None:
            from faster_whisper import WhisperModel
            model = str(MODELS / "whisper") if (MODELS / "whisper").exists() else "small"
            self.stt = WhisperModel(model, device="cpu", compute_type="int8", cpu_threads=3, local_files_only=True)
        parts, _ = self.stt.transcribe(samples, language="en", beam_size=1, initial_prompt="Odette. Hey, Odette.", condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in parts).strip()

    def render(self, text):
        from kokoro_onnx import Kokoro
        if self.tts is None:
            self.tts = Kokoro(str(MODELS / "kokoro-v1.0.int8.onnx"), str(MODELS / "voices-v1.0.bin"))
        return self.tts.create(text, voice="ff_siwis", speed=.96, lang="en-gb")

    def is_echo(self, text, stamp):
        normalize = lambda s: " ".join(re.findall(r"[a-z0-9]+",s.casefold()))
        return self.echo_start <= stamp <= self.echo_end + 1 and normalize(text) in normalize(self.echo_text)

    def say(self, text):
        # Keep the original reply for chat and the screen. Normalize only its spoken copy.
        text = " ".join(emoji.replace_emoji(text, replace=" ").split())
        if not text:
            return
        with self.lock:
            if " Source: https://" in text:
                from urllib.parse import urlsplit
                answer, url = text.rsplit(" Source: ", 1)
                text = f"{answer} Source: {urlsplit(url).hostname}."
            text = re.sub(r"Twitch clip: https://\S+", "The Twitch clip is ready.", text)
            samples, rate = self.render(text)
            self.echo_text = text
            self.echo_start = time.monotonic()
            self.echo_end = self.echo_start + len(samples)/rate
            # Apply the current gain to each short block, including speech already in progress.
            frames = max(1, rate // 50)
            previous = self.volume / 100
            with sd.OutputStream(samplerate=rate, channels=1, dtype="float32", latency="low") as output:
                for offset in range(0, len(samples), frames):
                    block = samples[offset:offset + frames]
                    gain = self.volume / 100
                    if previous != gain:
                        scaled = block * np.linspace(previous, gain, len(block), dtype=np.float32)
                    else:
                        scaled = block * gain
                    if max(previous, gain) > 1:
                        # Round off boosted peaks near full scale while quieter speech gets the full gain.
                        peaks = np.abs(scaled) > .9
                        loud = scaled[peaks]
                        scaled[peaks] = np.sign(loud) * (.9 + .1 * np.tanh((np.abs(loud) - .9) / .1))
                    output.write(np.asarray(scaled, dtype=np.float32))
                    previous = gain
