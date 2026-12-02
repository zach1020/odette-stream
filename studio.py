"""Odette's local production desk. Only the owner command path can operate the desk."""
import base64
import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
import threading
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import websocket
from web_search import search_reply
from reply_text import plain_reply

DATA = Path.home() / "Library/Application Support/Odette Stream"


def save(path, obj):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid4().hex)
    with open(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        json.dump(obj, f)
    temp.replace(path)


def read(path, default):
    return json.loads(path.read_text()) if path.exists() else default


class OBS:
    @contextmanager
    def connect(self):
        path = Path.home() / "Library/Application Support/obs-studio/plugin_config/obs-websocket/config.json"
        cfg = read(path, {})
        if not cfg.get("server_enabled"):
            raise ValueError("In OBS, open Tools → WebSocket Server Settings, enable the server and click Apply.")
        try:
            ws = websocket.create_connection(f"ws://127.0.0.1:{int(cfg.get('server_port', 4455))}", timeout=4)
        except OSError as e:
            raise ValueError("Open OBS and check that its WebSocket server is enabled.") from e
        try:
            hello = json.loads(ws.recv())["d"]
            identity = {"rpcVersion": 1, "eventSubscriptions": 64 | 65536}
            if "authentication" in hello:
                auth = hello["authentication"]
                def digest(value):
                    return base64.b64encode(hashlib.sha256(value.encode()).digest()).decode()
                identity["authentication"] = digest(digest(cfg["server_password"] + auth["salt"]) + auth["challenge"])
            ws.send(json.dumps(dict(op=1, d=identity)))
            if json.loads(ws.recv())["op"] != 2:
                raise ValueError("OBS pairing failed. Check WebSocket settings.")
            yield Link(ws)
        finally:
            ws.close()


class Link:
    def __init__(self, ws):
        self.ws = ws
        self.events = deque(maxlen=150)

    def call(self, name, **args):
        rid = uuid4().hex
        self.ws.send(json.dumps(dict(op=6, d=dict(requestType=name, requestId=rid, requestData=args))))
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            msg = json.loads(self.ws.recv())
            d = msg["d"]
            if msg["op"] == 5:
                self.events.append(d)
            if msg["op"] == 7 and d["requestId"] == rid:
                if not d["requestStatus"]["result"]:
                    raise ValueError(d["requestStatus"].get("comment", name + " failed"))
                return d.get("responseData", {})
        raise TimeoutError("OBS did not confirm " + name)

    def event(self, name, timeout, match=lambda d: True):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.events:
                event = self.events.popleft()
            else:
                self.ws.settimeout(max(.05, end - time.monotonic()))
                try:
                    packet = json.loads(self.ws.recv())
                except websocket.WebSocketTimeoutException:
                    break
                if packet["op"] != 5:
                    continue
                event = packet["d"]
            data = event.get("eventData", {})
            if event["eventType"] == name and match(data):
                return data
        return {}


class Desk:
    def __init__(self, directory=DATA):
        self.dir = directory
        self.lock = threading.RLock()
        self.settings_lock = threading.Lock()
        self.cfg = read(directory / "settings.json", {})
        self.session = read(directory / "session.json", {})
        self.obs = OBS()
        self.last_clip = -1e6
        self.last_moment = -1e6
        self.moment_lock = threading.Lock()
        self.twitch_clip = None

    def settings(self, **values):
        with self.settings_lock:
            self.cfg.update(values)
            save(self.dir / "settings.json", self.cfg)

    def persist(self):
        save(self.dir / "session.json", self.session)

    def setup(self):
        with self.obs.connect() as obs:
            scenes = obs.call("GetSceneList")["scenes"]
            inputs = obs.call("GetInputList")["inputs"]
            return [x["sceneName"] for x in scenes], [x["inputName"] for x in inputs]

    def prepare_replay(self, configure=False):
        with self.obs.connect() as obs:
            if configure:
                mode = obs.call("GetProfileParameter", parameterCategory="Output", parameterName="Mode")
                advanced = (mode.get("parameterValue") or mode.get("defaultParameterValue") or "").lower() == "advanced"
                obs.call("SetProfileParameter", parameterCategory="AdvOut" if advanced else "SimpleOutput",
                         parameterName="RecRB", parameterValue="true")
                self.settings(auto_replay=True)
            try:
                if obs.call("GetReplayBufferStatus")["outputActive"]:
                    return "OBS Replay Buffer is running."
                obs.call("StartReplayBuffer")
                if obs.call("GetReplayBufferStatus")["outputActive"] or obs.event(
                    "ReplayBufferStateChanged", 5, lambda d: d.get("outputActive")):
                    return "OBS Replay Buffer is running for future moments."
            except ValueError:
                pass
            return "OBS Replay Buffer is unavailable. Apply Replay Buffer in OBS Output settings or reopen OBS after the stream."

    def clip(self):
        with self.lock:
            if time.monotonic() - self.last_clip < 15:
                return "That moment was already saved."
            with self.obs.connect() as obs:
                try:
                    active = obs.call("GetReplayBufferStatus")["outputActive"]
                except ValueError:
                    if self.cfg.get("auto_replay"):
                        return "OBS replay unavailable. After the stream, reopen OBS to apply the buffer setting."
                    return "OBS replay unavailable. Use Prepare OBS replays in Connections."
                if not active:
                    obs.call("StartReplayBuffer")
                    return "OBS buffer start requested for future moments. There was no buffered replay to save."
                obs.call("SaveReplayBuffer")
                path = obs.event("ReplayBufferSaved", 10).get("savedReplayPath")
                if not path:
                    return "OBS received the request. I couldn't confirm the file."
                self.session.setdefault("clips", []).append(path)
                self.persist()
                self.last_clip = time.monotonic()
                return "Replay saved."

    def capture_moment(self):
        if not self.moment_lock.acquire(blocking=False):
            return "I’m already clipping that moment."
        try:
            if time.monotonic() - self.last_moment < 15:
                return "I just requested a clip for that moment."
            self.last_moment = time.monotonic()
            with ThreadPoolExecutor(max_workers=1) as worker:
                remote = worker.submit(self.twitch_clip) if self.twitch_clip else None
                try:
                    local = self.clip()
                except (OSError, ValueError, websocket.WebSocketException):
                    local = "OBS replay unconfirmed. Check the OBS connection and Replay Buffer."
                return local + " " + (remote.result() if remote else "Pair Twitch to create a Twitch clip.")
        finally:
            self.moment_lock.release()

    def command(self, phrase):
        phrase = re.sub(r"^(?:hey[ ,]+)?(?:odette|oh debt)\b[, .!]*", "", phrase.strip(), flags=re.I)
        if re.fullmatch(r"(?:(?:can|could|would) you\s+)?(?:please\s+)?clip (?:that|this)(?: moment)?(?:[, ]+please)?[.!?]*", phrase, re.I):
            return self.capture_moment()
        answer = search_reply(phrase, self.cfg.get("search_pg13", True))
        if answer is not None:
            return answer
        with self.lock:
            return self._command(phrase)

    def _command(self, phrase):
        key = phrase.casefold().replace("’", "'").strip(" .!?")
        if key.startswith("remember "):
            fact = re.sub(r"^remember\s+(?:(?:this|that)\s+)?(?:for tonight\b)?[ ,:.-]*", "", phrase, flags=re.I).strip()
            if not fact:
                return "What should I remember for tonight?"
            self.session.setdefault("facts", []).append(fact[:500])
            self.persist()
            return "I'll remember that for this session."
        if key in ("next question", "give me a question"):
            questions = self.session.get("questions", [])
            if not questions:
                return "The question queue is empty."
            q = questions.pop(0)
            self.persist()
            # Also handle questions saved by earlier builds.
            asker, sep, question = q.partition(" asks: ")
            return asker + sep + plain_reply(question) if sep else plain_reply(q)
        if key in ("save replay", "save a replay", "save the replay"):
            return self.clip()
        mic = self.cfg.get("mic")
        if key in ("help", "what can you do", "what can you do for me"):
            return "Ask for a soundcheck, a replay, a break, or the next question. You can also give me a fact to remember for tonight."
        if key not in ("soundcheck", "are we good", "are we good to go", "what can they see", "i need a minute", "take a break", "i'm back", "i am back", "return"):
            return public_answer(phrase, self.cfg.get("bio",""), self.session.get("facts",[]), owner=True)
        with self.obs.connect() as obs:
            current = obs.call("GetCurrentProgramScene")["currentProgramSceneName"]
            if key == "what can they see":
                return "The program scene is " + current + "."
            if key in ("soundcheck", "are we good", "are we good to go"):
                try:
                    ready = obs.call("GetReplayBufferStatus")["outputActive"]
                except ValueError:
                    ready = False
                signal = "Choose your OBS microphone in Connections."
                if mic:
                    muted = obs.call("GetInputMute", inputName=mic)["inputMuted"]
                    heard = not muted and obs.event("InputVolumeMeters", 2, lambda d: any(
                        i["inputName"] == mic and any(v[0] > .003 for v in i["inputLevelsMul"])
                        for i in d.get("inputs", [])))
                    signal = "Mic muted." if muted else ("Mic signal detected." if heard else "Mic unmuted. No signal detected during the check.")
                return f"{current} is on screen. {signal} Replays are {'ready' if ready else 'off'}."
            snapshot = self.session.get("break")
            if key in ("i need a minute", "take a break"):
                scene = self.cfg.get("break_scene")
                if snapshot:
                    return "Break state already saved. Say I'm back to restore it."
                if not scene or not mic:
                    return "Choose a break scene and microphone in Connections first."
                snapshot = dict(scene=current, mic=mic, muted=obs.call("GetInputMute", inputName=mic)["inputMuted"])
                self.session["break"] = snapshot
                self.persist()
                obs.call("SetInputMute", inputName=mic, inputMuted=True)
                obs.call("SetCurrentProgramScene", sceneName=scene)
                return "You're on break."
            if not snapshot:
                return "There is no break to return from."
            obs.call("SetCurrentProgramScene", sceneName=snapshot["scene"])
            obs.call("SetInputMute", inputName=snapshot["mic"], inputMuted=snapshot["muted"])
            del self.session["break"]
            self.persist()
            return "Welcome back."

    def chat(self, name, message, bot):
        """Viewer text has no route to owner commands, speech, or private memory."""
        message = message.strip()
        if message.lower() == "!clip" and self.cfg.get("viewer_clips", False):
            result = self.clip()
            return "Replay saved for the streamer." if result == "Replay saved." else result
        with self.lock:
            if message.lower().startswith("!ask ") and self.cfg.get("viewer_questions", True):
                q = f"{name} asks: {message[5:].strip()[:320]}"
                queue = self.session.setdefault("questions", [])
                if q in queue or len(queue) >= 40:
                    return "I already have a full queue or a copy of that question."
                queue.append(q)
                self.persist()
                return "I'll hold that question for the streamer."
            if message.casefold() == "!odette":
                commands = [f"@{bot} to talk to me", f"@{bot} search for a topic"]
                if self.cfg.get("viewer_questions", True):
                    commands.append("!ask followed by a question")
                if self.cfg.get("viewer_clips"):
                    commands.append("!clip to save a replay")
                return "Try " + ", ".join(commands) + "."
            mention = re.search(r"(?<!\w)@" + re.escape(bot) + r"\b", message, re.I)
            if not mention:
                return None
            prompt = (message[:mention.start()] + message[mention.end():]).strip(" ,.!?")
            facts = list(self.session.get("facts", []))
            bio = self.cfg.get("bio", "")
        answer = search_reply(prompt, self.cfg.get("search_pg13", True))
        return answer if answer is not None else public_answer(prompt, bio, facts)


def public_answer(prompt, bio, facts, owner=False):
    # A separate model request only receives public channel material.
    from urllib.request import Request, urlopen
    context = json.dumps(dict(bio=bio, tonight=facts), ensure_ascii=False)
    try:
        instruction = ("You are Odette answering the streamer in public Twitch chat. Answer naturally in one or two short sentences. You can help discuss a stream. You cannot claim to have run any action or seen the screen."
                       if owner else "You are Odette in Twitch text chat. Answer warmly in one or two short sentences. Use only the supplied public channel information for channel-specific facts. Admit missing details. You cannot perform actions.")
        body = dict(model="qwen3:4b-instruct", stream=False, options={"num_predict": 75},
                    messages=[dict(role="system", content=instruction + " Write plain text, without Markdown formatting. Public channel information: " + context),
                              dict(role="user", content=prompt or "Hello!")])
        req = Request("http://127.0.0.1:11439/api/chat", data=json.dumps(body).encode(), headers={"Content-Type":"application/json"})
        with urlopen(req, timeout=18) as r:
            answer = plain_reply(json.load(r)["message"]["content"])
            if answer:
                return answer[:430]
    except (OSError, ValueError, KeyError):
        pass
    words = lambda s: set(re.findall(r"[a-z0-9]+", s.casefold())) - set("the a an is are for what who how do does you your this that i in of at we he she they his her with".split())
    candidates = facts + ([bio] if bio else [])
    if candidates:
        best = max(candidates, key=lambda s: len(words(prompt) & words(s)))
        if words(prompt) & words(best):
            return plain_reply(best)[:430]
    if facts and re.search("tonight|miss|building|working|happening", prompt, re.I):
        return plain_reply(facts[-1])[:430]
    if bio and re.search("stream|channel|about|new here|bio", prompt, re.I):
        return plain_reply(bio)[:430]
    if not prompt or re.search(r"^(hi|hello|hey)\b", prompt, re.I):
        return "Hello! Ask me about the channel or what we're doing tonight."
    return "I don't have that detail from the streamer yet."
