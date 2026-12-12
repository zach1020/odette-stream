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


def resample_audio(samples, src_rate, dst_rate=16000):
    """Resample mono float32 audio from src_rate to dst_rate."""
    samples = np.asarray(samples, dtype=np.float32).reshape(-1)
    if src_rate == dst_rate or len(samples) == 0:
        return samples
    out_len = max(1, int(round(len(samples) * dst_rate / src_rate)))
    x_old = np.linspace(0.0, 1.0, len(samples), endpoint=False)
    x_new = np.linspace(0.0, 1.0, out_len, endpoint=False)
    return np.interp(x_new, x_old, samples).astype(np.float32)


def normalize_for_stt(samples):
    """Boost quiet microphone captures gently before Whisper without clipping."""
    audio = np.asarray(samples, dtype=np.float32).reshape(-1)
    if len(audio) == 0:
        return audio
    peak = float(np.max(np.abs(audio)))
    if 0.003 < peak < 0.25:
        gain = min(12.0, 0.35 / peak)
        audio = np.clip(audio * gain, -1.0, 1.0)
    return audio


class Voice:
    MAX_VOLUME = 200

    def __init__(self, volume=50):
        self.volume = max(0, min(self.MAX_VOLUME, int(volume)))
        self.tts = self.stt = self.stream = None
        self.frames = []
        self.capture_rate = 16000
        self.device = None
        self.lock = threading.Lock()
        self.recognizer = threading.Lock()
        self.speaking = threading.Event()
        self.stop_speaking = threading.Event()
        self.echo_text = ""
        self.echo_start = self.echo_end = 0

    def stop(self):
        """Immediately interrupt any speech currently playing."""
        self.stop_speaking.set()

    def start(self):
        if self.stream is not None:
            return
        self.frames = []
        self.count = 0
        self.capture_rate = 16000

        def open_stream(rate):
            max_samples = int(rate * 45)
            def collect(data, frames, timing, status):
                if self.count < max_samples:
                    self.frames.append(data.copy())
                    self.count += frames
            stream = sd.InputStream(device=self.device, samplerate=rate, channels=1, dtype="float32", callback=collect)
            try:
                stream.start()
            except Exception:
                stream.close()
                raise
            self.capture_rate = rate
            return stream

        try:
            self.stream = open_stream(16000)
        except sd.PortAudioError:
            info = sd.query_devices(self.device, "input")
            native_rate = int(round(info.get("default_samplerate", 44100) or 44100))
            self.stream = open_stream(native_rate)

    def finish(self):
        if self.stream is None:
            return None
        try:
            self.stream.stop()
        finally:
            self.stream.close()
            self.stream = None
        if not self.frames:
            return None
        audio = np.concatenate(self.frames).reshape(-1)
        return resample_audio(audio, self.capture_rate, 16000)

    def hear(self, samples):
        with self.recognizer:
            return self._hear(samples)

    def _hear(self, samples):
        if self.stt is None:
            from faster_whisper import WhisperModel
            bundled = MODELS / "whisper"
            if bundled.exists():
                self.stt = WhisperModel(str(bundled), device="cpu", compute_type="int8", cpu_threads=3, local_files_only=True)
            else:
                try:
                    self.stt = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=3, local_files_only=True)
                except Exception:
                    self.stt = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=3, local_files_only=False)
        audio = normalize_for_stt(samples)
        parts, _ = self.stt.transcribe(
            audio,
            language="en",
            beam_size=1,
            temperature=0.0,
            vad_filter=True,
            vad_parameters=dict(threshold=0.25, min_speech_duration_ms=80, speech_pad_ms=400),
            max_new_tokens=96,
            no_speech_threshold=0.6,
            initial_prompt="Odette. Hey, Odette.",
            condition_on_previous_text=False,
            without_timestamps=True,
        )
        return " ".join(
            s.text.strip()
            for s in parts
            if getattr(s, "no_speech_prob", 0.0) <= 0.65
        ).strip()

    def render(self, text):
        from kokoro_onnx import Kokoro
        if self.tts is None:
            fp32 = MODELS / "kokoro-v1.0.onnx"
            model_path = fp32 if fp32.is_file() else (MODELS / "kokoro-v1.0.int8.onnx")
            self.tts = Kokoro(str(model_path), str(MODELS / "voices-v1.0.bin"))
        return self.tts.create(text, voice="ff_siwis", speed=.96, lang="en-gb")

    def is_echo(self, text, stamp):
        normalize = lambda s: " ".join(re.findall(r"[a-z0-9]+", s.casefold()))
        norm_text = normalize(text)
        if not norm_text:
            return False
        return self.echo_start <= stamp <= self.echo_end + 1.2 and norm_text in normalize(self.echo_text)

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
            samples = np.asarray(samples, dtype=np.float32).reshape(-1)
            real_audio = rate >= 8000 and len(samples) >= rate // 10
            if real_audio:
                # Remove any DC offset and apply gentle 6 ms cosine fade-in/out to prevent clicks.
                samples = samples - float(np.mean(samples))
                fade = min(len(samples) // 4, max(1, int(rate * 0.006)))
                if fade > 1:
                    ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fade, dtype=np.float32)))
                    samples[:fade] *= ramp
                    samples[-fade:] *= ramp[::-1]
            self.echo_text = text
            self.echo_start = time.monotonic()
            self.echo_end = self.echo_start + (len(samples) / rate if rate else 0)
            # Use a 120 ms buffer so 20 ms volume-tracking chunks never starve CoreAudio/PortAudio.
            frames = max(1, rate // 50)
            previous = self.volume / 100
            self.stop_speaking.clear()
            self.speaking.set()
            try:
                with sd.OutputStream(samplerate=rate, channels=1, dtype="float32", latency=0.12) as output:
                    for offset in range(0, len(samples), frames):
                        if self.stop_speaking.is_set():
                            break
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
                        elif real_audio:
                            # Soft-limit any unexpected transient above 0.96 so CoreAudio never hard-clips.
                            peaks = np.abs(scaled) > 0.96
                            if np.any(peaks):
                                loud = scaled[peaks]
                                scaled[peaks] = np.sign(loud) * (0.96 + 0.03 * np.tanh((np.abs(loud) - 0.96) / 0.03))
                        output.write(np.asarray(scaled, dtype=np.float32))
                        previous = gain
                    if real_audio and not self.stop_speaking.is_set():
                        # Drain the audio buffer cleanly before closing the stream so the final syllable isn't clipped.
                        output.write(np.zeros(int(rate * 0.10), dtype=np.float32))
            finally:
                self.echo_end = time.monotonic()
                self.speaking.clear()
