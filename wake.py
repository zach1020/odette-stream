"""Local microphone wake-name detection and short follow-up window."""
import queue
import re
import threading
import time
from collections import deque
import numpy as np
import sounddevice as sd
import webrtcvad

NAME = re.compile(r"\b(?:hey[\s,.!–—-]+)?(?:odette|o['’]dette|oh\s+debt|oh\s+dette|odet)\b", re.I)
PUNCT = " \t,.:;!?–—-"


class WakeGate:
    def __init__(self):
        self.until = 0

    def accept(self, text, when):
        match = NAME.search(text)
        if match:
            command = text[match.end():].strip(PUNCT)
            if not command and match.start():
                command = text[:match.start()].strip(PUNCT)
            if not command:
                self.until = when + 12
                return ""
            self.until = 0
            return command
        if text.strip(PUNCT).casefold() == "clip that":
            self.until = 0
            return "clip that"
        if self.until and when <= self.until and text.strip(PUNCT):
            self.until = 0
            return text.strip(PUNCT)
        return None


class Listener:
    def __init__(self, voice, callback, report):
        self.voice = voice
        self.callback = callback
        self.report = report
        self.closed = threading.Event()
        self.manual = threading.Event()
        self.frames = queue.Queue(maxsize=1200)
        self.stream = None
        self.gate = WakeGate()

    def start(self):
        def capture(data, frames, timing, status):
            if not self.manual.is_set():
                try:
                    self.frames.put_nowait((time.monotonic(),bytes(data)))
                except queue.Full:
                    pass
        self.stream = sd.RawInputStream(device=self.voice.device,samplerate=16000,blocksize=480,channels=1,dtype="int16",callback=capture)
        self.stream.start()
        threading.Thread(target=self.listen,daemon=True).start()

    def close(self):
        self.closed.set()
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()
            self.stream = None

    def listen(self):
        vad = webrtcvad.Vad(2)
        prior = deque(maxlen=7)
        speech = []
        silent = voiced = 0
        last_time = 0
        while not self.closed.is_set():
            try:
                stamp,frame = self.frames.get(timeout=.3)
            except queue.Empty:
                continue
            if self.manual.is_set() or stamp-last_time > .4 or time.monotonic()-stamp > 20:
                speech.clear()
                prior.clear()
                silent = voiced = 0
            last_time = stamp
            if self.manual.is_set() or time.monotonic()-stamp > 20:
                continue
            active = vad.is_speech(frame,16000)
            if not speech:
                prior.append(frame)
                if not active:
                    continue
                speech.extend(prior)
                prior.clear()
            else:
                speech.append(frame)
            voiced += int(active)
            silent = 0 if active else silent + 1
            if silent < 18 and len(speech) < 420:
                continue
            audio = np.frombuffer(b"".join(speech),np.int16).astype(np.float32)/32768
            speech.clear()
            enough = voiced >= 5
            silent = voiced = 0
            if not enough:
                continue
            try:
                text = self.voice.hear(audio)
                if self.closed.is_set() or self.manual.is_set() or self.voice.is_echo(text,stamp):
                    continue
                command = self.gate.accept(text,stamp)
                if command is not None:
                    self.callback(command)
            except Exception as exc:
                self.report("Listening paused · " + str(exc))
                self.closed.set()
