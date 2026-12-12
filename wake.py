"""Local microphone wake-name detection, direct-vs-about disambiguation, and short follow-up window."""
import json
import queue
import re
import threading
import time
from collections import deque
import numpy as np
import sounddevice as sd
import webrtcvad

from local_llm import chat_completion
from voice import resample_audio

NAME = re.compile(
    r"\b(?:(?:hey|hi|okay|ok|yo|oh)[\s,.!–—-]+)?(?:odette|o['’]dette|oh\s+debt|oh\s+dette|odet|odett|audette|adette|odetta|oded)\b|"
    r"\b(?:hey|hi|okay|ok|yo)[\s,.!–—-]+a\s+debt\b",
    re.I,
)
DIRECT_PREFIX = re.compile(r"^(?:hey|hi|okay|ok|yo|oh|excuse\s+me)\b", re.I)
LEAD_IN_FILLER = re.compile(r"^(?:um+|uh+|so|well|wait|excuse\s+me|alright|all\s+right)[\s,.!–—-]*$", re.I)
DIRECT_QUESTION_AFTER = re.compile(
    r"^(?:can|could|would|will|do|did|have)\s+you\b",
    re.I,
)
POSSESSIVE = re.compile(r"^['’]s\b", re.I)
ABOUT_BEFORE = re.compile(
    r"\b(?:about|for|on|with|of|from|to|like|make|making|give|giving|let|letting|allow|allowing|"
    r"want|wanting|build|building|create|creating|fix|fixing|test|testing|update|updating|teach|teaching|"
    r"name|named|call|called|use|using|ask|asking|tell|telling|if|when|that|whether|does|is|was|will|can|did|has|have)\s*$",
    re.I,
)
ABOUT_AFTER = re.compile(
    r"^(?:is|was|isn['’]t|wasn['’]t|has|had|hasn['’]t|does|doesn['’]t|did|didn['’]t|can['’]t|won['’]t|"
    r"should|shouldn['’]t|would|wouldn['’]t|needs|needed|uses|used|runs|ran|listens|listened|speaks|"
    r"spoke|works|worked|gets|got|looks|looked|sounds|sounded|remembers|remembered|knows|knew|will|could|might|may)\b",
    re.I,
)
KNOWN_DIRECT_COMMANDS = re.compile(
    r"^(?:clip\s+(?:that|this)|soundcheck|are\s+we\s+good|what\s+can\s+they\s+see|"
    r"i\s+need\s+a\s+minute|take\s+a\s+break|i['’]?m\s+back|i\s+am\s+back|return|"
    r"next\s+question|give\s+me\s+a\s+question|save\s+(?:a\s+|the\s+)?replay|"
    r"mute\b|unmute\b|be\s+quiet\b|quiet\b|stop\s+talking\b|shush\b|silence\b|"
    r"remember\b|save\s+to\s+(?:your\s+)?vault\b|note\s+in\s+(?:your\s+)?vault\b|"
    r"(?:can|could|would)\s+you\b|please\b|search\b|look\s+up\b|google\b|help\b|what\s+can\s+you\s+do\b)",
    re.I,
)
PUNCT = " \t,.:;!?–—-"
FRAME_SAMPLES = 480  # 30 ms at 16 kHz
FRAME_BYTES = FRAME_SAMPLES * 2

ADDRESS_PROMPT = (
    "You are classifying a live-stream voice transcript. The streamer is building and talking about an AI assistant named Odette. "
    "Determine whether the speaker is talking DIRECTLY TO Odette (expecting Odette to answer or act) "
    "or talking ABOUT Odette in the third person to themselves or viewers. "
    "Examples talking TO Odette (addressed=true): 'Odette, what time is it?', 'Odette tell me a joke', 'Can you hear me, Odette?', 'Thanks Odette'. "
    "Examples talking ABOUT Odette (addressed=false): 'I want Odette to be smart', 'So Odette uses Kokoro', 'Let us give Odette a vault', 'Odette was quiet earlier'. "
    'Return ONLY JSON: {"addressed": true} or {"addressed": false}.'
)


def llm_is_addressed(text):
    """Ask local Ollama whether an ambiguous mention is directed TO Odette vs ABOUT Odette."""
    try:
        res = chat_completion(
            [
                {"role": "system", "content": ADDRESS_PROMPT},
                {"role": "user", "content": text[:320]},
            ],
            options={"temperature": 0, "num_predict": 24},
            fmt="json",
            timeout=3.5,
        )
        data = json.loads(res["message"]["content"])
        if isinstance(data, dict) and isinstance(data.get("addressed"), bool):
            return data["addressed"]
    except (OSError, ValueError, KeyError):
        pass
    return True


def classify_address(text, match, smart=True, classifier=None):
    """Decide whether a mention of Odette is directed TO her (True) or ABOUT her (False)."""
    if not smart:
        return True
    before = text[:match.start()]
    matched_text = match.group(0)
    after_raw = text[match.end():]
    after = after_raw.strip(PUNCT)
    before_clean = before.strip(PUNCT)

    # Possessive ("Odette's voice is clippy") is always talking ABOUT her.
    if POSSESSIVE.match(after_raw):
        return False

    # Explicit greeting right before her name ("Hey Odette", "Okay Odette", "Um, hey Odette", "Oh, Odette").
    if DIRECT_PREFIX.match(matched_text) and (
        not before_clean
        or before.rstrip().endswith((".", "!", "?", ";", ","))
        or LEAD_IN_FILLER.match(before_clean)
    ):
        return True

    # Standalone name ("Odette!", "Hey Odette", "Um, Odette") -> direct wake.
    if (not before_clean or LEAD_IN_FILLER.match(before_clean)) and not after:
        return True

    # Direct comma vocative at start ("Odette, is vaping bad?", "Odette, could you check the news?", "Odette, did you hear me?").
    has_comma_after = after_raw.startswith((",", ":", "!", "?"))
    if (not before_clean or LEAD_IN_FILLER.match(before_clean)) and after:
        if KNOWN_DIRECT_COMMANDS.match(after) or DIRECT_QUESTION_AFTER.match(after):
            return True
        if has_comma_after and ABOUT_AFTER.match(after):
            if classifier is not None:
                return bool(classifier(text))
            return True

    # Clear third-person verb right after her name WITHOUT vocative comma ("Odette is ...", "Odette should ...", "Odette uses ...").
    if after and not has_comma_after and ABOUT_AFTER.match(after):
        return False

    # Clear third-person lead-in right before her name ("talking about Odette", "want Odette to ...", "fix Odette").
    if before_clean and not LEAD_IN_FILLER.match(before_clean) and ABOUT_BEFORE.search(before_clean):
        return False

    # Name at start followed by a clear direct command or question.
    if (not before_clean or LEAD_IN_FILLER.match(before_clean)) and after:
        if after_raw.startswith(",") or after.endswith("?"):
            if classifier is not None:
                return bool(classifier(text))
            return True

    # Name at the very end ("I'm back, Odette.", "Clip that, Odette", "Thanks, Odette").
    if before_clean and not after:
        if KNOWN_DIRECT_COMMANDS.match(before_clean) or before.rstrip().endswith(","):
            return True
        if classifier is not None:
            return bool(classifier(text))
        return True

    # Mid-sentence or ambiguous phrasing -> use smart classifier if provided.
    if classifier is not None:
        return bool(classifier(text))
    return not bool(before_clean)


class WakeGate:
    def __init__(self, smart=True, classifier=None):
        self.until = 0
        self.smart = smart
        self.classifier = classifier
        self.last_ignored_about = False

    def accept(self, text, when):
        self.last_ignored_about = False
        match = NAME.search(text)
        if match:
            if not classify_address(text, match, smart=self.smart, classifier=self.classifier):
                self.last_ignored_about = True
                return None
            command = text[match.end():].strip(PUNCT)
            if not command and match.start():
                candidate = text[:match.start()].strip(PUNCT)
                if not LEAD_IN_FILLER.match(candidate):
                    command = candidate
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
    def __init__(self, voice, callback, report, on_heard=None, smart_address=True, classifier=None):
        self.voice = voice
        self.callback = callback
        self.report = report
        self.on_heard = on_heard
        self.closed = threading.Event()
        self.manual = threading.Event()
        self.frames = queue.Queue(maxsize=1200)
        self.utterances = queue.Queue(maxsize=2)
        self.stream = None
        self.gate = WakeGate(smart=smart_address, classifier=classifier)
        self._capture_rate = 16000
        self._pcm_buf = np.empty(0, dtype=np.int16)
        self._last_callback = 0.0
        self._stream_lock = threading.Lock()

    def _enqueue_pcm16(self, pcm16, stamp):
        if len(pcm16) == 0:
            return
        if len(self._pcm_buf):
            pcm16 = np.concatenate((self._pcm_buf, pcm16))
        total = len(pcm16)
        usable = (total // FRAME_SAMPLES) * FRAME_SAMPLES
        for offset in range(0, usable, FRAME_SAMPLES):
            chunk = pcm16[offset:offset + FRAME_SAMPLES].tobytes()
            try:
                self.frames.put_nowait((stamp, chunk))
            except queue.Full:
                try:
                    self.frames.get_nowait()
                    self.frames.put_nowait((stamp, chunk))
                except queue.Empty:
                    pass
        self._pcm_buf = pcm16[usable:].copy()

    def _open_stream(self):
        self._pcm_buf = np.empty(0, dtype=np.int16)

        def open_at(rate):
            blocksize = max(1, int(round(rate * 0.03)))

            def capture(data, frames, timing, status):
                now = time.monotonic()
                self._last_callback = now
                if self.closed.is_set() or self.manual.is_set() or self.voice.speaking.is_set():
                    return
                samples = np.asarray(data[:, 0], dtype=np.float32)
                if rate != 16000:
                    samples = resample_audio(samples, rate, 16000)
                pcm16 = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16)
                self._enqueue_pcm16(pcm16, now)

            stream = sd.InputStream(
                device=self.voice.device,
                samplerate=rate,
                blocksize=blocksize,
                channels=1,
                dtype="float32",
                callback=capture,
            )
            try:
                stream.start()
            except Exception:
                stream.close()
                raise
            self._capture_rate = rate
            self._last_callback = time.monotonic()
            return stream

        try:
            return open_at(16000)
        except sd.PortAudioError:
            info = sd.query_devices(self.voice.device, "input")
            native_rate = int(round(info.get("default_samplerate", 44100) or 44100))
            return open_at(native_rate)

    def _close_stream(self):
        with self._stream_lock:
            stream = self.stream
            self.stream = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

    def _reopen_stream(self):
        self._close_stream()
        with self._stream_lock:
            if self.closed.is_set():
                return False
            self.stream = self._open_stream()
            return True

    def start(self):
        with self._stream_lock:
            self.stream = self._open_stream()
        threading.Thread(target=self.listen, daemon=True).start()
        threading.Thread(target=self._transcribe_loop, daemon=True).start()

    def close(self):
        self.closed.set()
        self._close_stream()

    def _transcribe_loop(self):
        while not self.closed.is_set():
            try:
                stamp, audio = self.utterances.get(timeout=0.3)
            except queue.Empty:
                continue
            if self.closed.is_set() or self.manual.is_set() or time.monotonic() - stamp > 8.0:
                continue
            try:
                text = self.voice.hear(audio)
            except Exception as exc:
                self.report("Listening paused · " + str(exc))
                self.closed.set()
                return
            if not text or self.closed.is_set() or self.manual.is_set() or self.voice.is_echo(text, stamp):
                continue
            command = self.gate.accept(text, stamp)
            if self.on_heard:
                try:
                    label = f"{text} (talking about me — ignored)" if self.gate.last_ignored_about else text
                    self.on_heard(label)
                except Exception:
                    pass
            if command is not None:
                self.callback(command)

    def listen(self):
        vad = webrtcvad.Vad(1)
        prior = deque(maxlen=10)
        speech = []
        silent = voiced = 0
        last_time = 0.0
        reopen_backoff = 1.0
        while not self.closed.is_set():
            try:
                stamp, frame = self.frames.get(timeout=0.3)
            except queue.Empty:
                # Recover automatically if CoreAudio drops the stream (e.g. device change / !obj error).
                if (
                    not self.closed.is_set()
                    and not self.manual.is_set()
                    and not self.voice.speaking.is_set()
                    and self._last_callback
                    and time.monotonic() - self._last_callback > 3.5
                ):
                    try:
                        if self._reopen_stream():
                            reopen_backoff = 1.0
                            self.report("Microphone reconnected. Listening for “Odette”.")
                    except Exception:
                        self.closed.wait(reopen_backoff)
                        reopen_backoff = min(8.0, reopen_backoff * 2)
                continue
            if (
                self.manual.is_set()
                or self.voice.speaking.is_set()
                or (last_time and stamp - last_time > 0.6)
                or time.monotonic() - stamp > 20
            ):
                speech.clear()
                prior.clear()
                silent = voiced = 0
            last_time = stamp
            if self.manual.is_set() or self.voice.speaking.is_set() or time.monotonic() - stamp > 20:
                continue
            if len(frame) != FRAME_BYTES:
                continue
            samples = np.frombuffer(frame, np.int16)
            rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2))) / 32768.0
            active = (vad.is_speech(frame, 16000) and rms >= 0.0015) or rms >= 0.02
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
            if silent < 15 and len(speech) < 260:
                continue
            audio = np.frombuffer(b"".join(speech), np.int16).astype(np.float32) / 32768.0
            speech.clear()
            enough = voiced >= 3
            silent = voiced = 0
            if not enough:
                continue
            try:
                self.utterances.put_nowait((stamp, audio))
            except queue.Full:
                try:
                    self.utterances.get_nowait()
                    self.utterances.put_nowait((stamp, audio))
                except queue.Empty:
                    pass
