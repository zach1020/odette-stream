"""Twitch public-client device pairing and EventSub chat transport."""
import json
import queue
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import websocket

from studio import read, save

AUTH = "https://id.twitch.tv/oauth2/"
API = "https://api.twitch.tv/helix/"
SCOPES = {"channel": "user:read:chat user:write:chat clips:edit", "bot": "user:read:chat user:write:chat"}


def default_reminder_text(cfg=None, mention="Odette"):
    """Build an informative default Twitch chat reminder explaining what Odette is and how to use her."""
    cfg = cfg or {}
    handle = f"@{mention}"
    extras = []
    if cfg.get("viewer_questions", True):
        extras.append("!ask to queue a question for the streamer")
    if cfg.get("viewer_memory", True):
        extras.append("!rememberme so I remember our chats (!forgetme anytime)")
    if cfg.get("viewer_clips", False):
        extras.append("!clip to save a replay")
    extras.append("!odette for all commands")
    if len(extras) > 1:
        cmds = ", ".join(extras[:-1]) + ", or " + extras[-1]
    else:
        cmds = extras[0]
    return (
        f"Hi! I'm Odette, this stream's AI co-host. "
        f"Tag {handle} to chat, ask about tonight's stream, or look things up ({handle} search ...). "
        f"Use {cmds}."
    )


def format_reminder(cfg, mention="Odette", single=False):
    """Render either the streamer's custom reminder (with {mention} substitution) or the default."""
    custom = " ".join(str((cfg or {}).get("reminder_text", "")).split())
    if custom:
        text = custom.replace("{mention}", mention)
    else:
        text = default_reminder_text(cfg, mention=mention)
    if single and not text.casefold().startswith("odette:"):
        text = "Odette: " + text
    return text[:480]


def request(url, data=None, headers=None, form=False):
    headers = dict(headers or {})
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        data = (urlencode(data) if form else json.dumps(data)).encode()
    with urlopen(Request(url, data=data, headers=headers), timeout=12) as res:
        return json.load(res)


class Twitch:
    def __init__(self, desk, report, on_chat=None):
        self.desk = desk
        self.report = report
        self.on_chat = on_chat
        self.path = desk.dir / "twitch.json"
        self.tokens = read(self.path, {})
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.running = False
        self.connected = threading.Event()
        self.outbox = ThreadPoolExecutor(max_workers=1, thread_name_prefix="odette-chat")
        self.delivery_issue = ""
        self.connection_issue = ""
        self.reminder_clock = time.monotonic()

    @property
    def client(self):
        return self.desk.cfg.get("client_id", "").strip()

    def grant(self, role):
        if not self.client:
            raise ValueError("Enter the public Twitch application client ID first.")
        return request(AUTH + "device", dict(client_id=self.client, scopes=SCOPES[role]), form=True)

    def pair(self, role, grant, expected_id=None):
        interval = max(2, grant["interval"])
        end = time.monotonic() + grant["expires_in"]
        while time.monotonic() < end and not self.stop.wait(interval):
            try:
                token = request(AUTH + "token", dict(client_id=self.client, scopes=SCOPES[role],
                    device_code=grant["device_code"], grant_type="urn:ietf:params:oauth:grant-type:device_code"), form=True)
            except HTTPError as exc:
                reason = json.loads(exc.read()).get("message", "")
                if reason == "authorization_pending":
                    continue
                if reason == "slow_down":
                    interval += 5
                    continue
                raise ValueError("Twitch pairing failed. Start again.") from exc
            info = request(AUTH + "validate", headers={"Authorization":"OAuth " + token["access_token"]})
            if expected_id and expected_id != info["user_id"]:
                raise ValueError("Approve the currently connected broadcaster to add clip access.")
            if role == "channel" and "clips:edit" not in info["scopes"]:
                raise ValueError("Clip access was not granted.")
            with self.lock:
                previous_id = self.tokens.get(role, {}).get("id")
                other = self.tokens.get("bot" if role == "channel" else "channel", {})
                if other.get("id") == info["user_id"]:
                    raise ValueError("Use different accounts for the broadcaster and Odette's chat identity.")
                token["scope"] = info["scopes"]
                token.update(id=info["user_id"], login=info["login"], expires=time.time()+token["expires_in"])
                self.tokens[role] = token
                save(self.path, self.tokens)
            if role == "channel" and previous_id != info["user_id"]:
                self.import_bio()
            return info["login"]
        raise ValueError("Pairing expired or cancelled.")

    def headers(self, role):
        with self.lock:
            token = self.tokens.get(role)
            if not token:
                raise ValueError("Pair the " + role + " account first.")
            if time.time() + 120 >= token["expires"]:
                fresh = request(AUTH+"token", dict(client_id=self.client, grant_type="refresh_token",
                    refresh_token=token["refresh_token"]), form=True)
                token.update(fresh, expires=time.time()+fresh["expires_in"])
                save(self.path, self.tokens)
            return {"Client-Id":self.client, "Authorization":"Bearer " + token["access_token"]}

    def import_bio(self):
        data = request(API + "users", headers=self.headers("channel"))["data"][0]
        self.desk.settings(bio=data["description"])
        return data["description"]

    def create_clip(self):
        token = self.tokens.get("channel", {})
        if "clips:edit" not in token.get("scope", []):
            return "Choose Pair broadcaster in Connections to allow Twitch clips."
        try:
            headers = self.headers("channel")
            created = request(API + "clips?" + urlencode({"broadcaster_id":token["id"]}), {}, headers)
            clip_id = created["data"][0]["id"]
        except HTTPError as error:
            return {401:"Pair broadcaster again to renew Twitch clip access.",
                    403:"Twitch blocked clipping. Check the channel’s clip settings.",
                    404:"Twitch couldn’t find a live broadcast to clip.",
                    429:"Twitch is rate-limiting clips. Try again shortly."}.get(error.code, "Twitch could not confirm the clip request.")
        except (OSError, KeyError, IndexError, ValueError):
            return "Twitch could not confirm the clip request."
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and not self.stop.is_set():
            try:
                clips = request(API + "clips?" + urlencode({"id":clip_id}), headers=headers)["data"]
                for clip in clips:
                    if clip.get("id") == clip_id and clip.get("broadcaster_id") == token["id"]:
                        return "Twitch clip: " + clip["url"]
            except HTTPError as error:
                if error.code < 500:
                    break
            except (OSError, ValueError, KeyError):
                break
            if self.stop.wait(2):
                break
        return "Twitch accepted the request. Publication is unconfirmed."

    def start(self):
        if self.running:
            return
        if "channel" not in self.tokens:
            raise ValueError("Pair your broadcaster account in Connections.")
        if "bot" not in self.tokens and "user:write:chat" not in self.tokens["channel"].get("scope", []):
            raise ValueError("Click Pair broadcaster again to enable sending chat replies.")
        self.running = True
        threading.Thread(target=self.listen, daemon=True).start()

    def send_reply(self, text, parent=None, role=None):
        """Send once. Retrying an unconfirmed POST can duplicate a public message."""
        role = role or ("bot" if "bot" in self.tokens else "channel")
        single = role == "channel"
        payload = dict(broadcaster_id=self.tokens["channel"]["id"], sender_id=self.tokens[role]["id"],
                       message=(("Odette: " if single else "") + text)[:480])
        if parent and not single:
            payload["reply_parent_message_id"] = parent
        try:
            result = request(API + "chat/messages", payload, self.headers(role))
            self.delivery_issue = "" if result["data"][0]["is_sent"] else "Twitch declined the last reply."
        except Exception:
            self.delivery_issue = "Last chat delivery unconfirmed. Check the Twitch connection."
        if self.delivery_issue:
            self.report(self.delivery_issue)

    def post_reply(self, text, parent=None, role=None):
        if text and "channel" in self.tokens and not self.stop.is_set():
            self.outbox.submit(self.send_reply, text, parent, role)

    def close(self):
        self.stop.set()
        self.outbox.shutdown(wait=False)

    def reminder_tick(self):
        now = time.monotonic()
        if not self.desk.cfg.get("chat_reminders", True):
            self.reminder_clock = now
            return
        interval = self.desk.cfg.get("reminder_minutes", 30) * 60
        if not self.connected.is_set() or now - self.reminder_clock < interval:
            return
        role = "bot" if "bot" in self.tokens else "channel"
        channel = self.tokens["channel"]["id"]
        streams = request(API + "streams?" + urlencode({"user_id": channel}), headers=self.headers(role))["data"]
        if not streams:
            return
        started = datetime.fromisoformat(streams[0]["started_at"].replace("Z", "+00:00")).timestamp()
        if time.time() - started < interval:
            return
        if self.stop.is_set() or not self.connected.is_set() or not self.desk.cfg.get("chat_reminders", True):
            return
        mention = "Odette" if role == "channel" else self.tokens[role]["login"]
        text = format_reminder(self.desk.cfg, mention=mention, single=(role == "channel"))
        # Space attempts even if Twitch accepts the post but the response is lost.
        self.reminder_clock = now
        result = request(API + "chat/messages", dict(broadcaster_id=channel,
                         sender_id=self.tokens[role]["id"], message=text), self.headers(role))
        if not result["data"][0]["is_sent"]:
            self.report("Twitch declined the chat reminder.")

    def remind(self):
        while not self.stop.wait(30):
            try:
                self.reminder_tick()
            except Exception as exc:
                self.report("Chat reminder failed. Check the Twitch connection.")

    def listen(self):
        inbox = queue.Queue(maxsize=30)
        seen = OrderedDict()
        role = "bot" if "bot" in self.tokens else "channel"
        single = role == "channel"
        channel = self.tokens["channel"]["id"]
        bot = self.tokens[role]["id"]
        mention = "Odette" if single else self.tokens[role]["login"]
        def respond():
            while not self.stop.is_set():
                try:
                    event = inbox.get(timeout=1)
                except queue.Empty:
                    continue
                try:
                    chatter = event["chatter_user_name"]
                    incoming = event["message"]["text"]
                    answer = self.desk.chat(
                        chatter,
                        incoming,
                        mention,
                        user_id=event.get("chatter_user_id"),
                    )
                    if answer:
                        if self.on_chat:
                            try:
                                self.on_chat(chatter, incoming, answer)
                            except Exception:
                                pass
                        self.post_reply(answer, event["message_id"], role)
                except Exception as exc:
                    self.report("Chat reply failed. Check the Twitch connection.")
        threading.Thread(target=respond, daemon=True).start()
        threading.Thread(target=self.remind, daemon=True).start()
        url = "wss://eventsub.wss.twitch.tv/ws"
        resume = False
        delay = 2
        while not self.stop.is_set():
            ws = None
            try:
                headers = self.headers(role)
                request(AUTH+"validate", headers={"Authorization":headers["Authorization"]})
                validated = time.monotonic()
                ws = websocket.create_connection(url, timeout=20)
                while not self.stop.is_set():
                    data = json.loads(ws.recv())
                    if time.monotonic() - validated >= 3600:
                        request(AUTH+"validate", headers=self.headers(role))
                        validated = time.monotonic()
                    kind, payload = data["metadata"]["message_type"], data["payload"]
                    if kind == "session_welcome":
                        keepalive = payload.get("session", {}).get("keepalive_timeout_seconds")
                        if isinstance(keepalive, (int, float)) and keepalive > 0 and hasattr(ws, "settimeout"):
                            ws.settimeout(max(20, keepalive + 15))
                        if not resume:
                            request(API+"eventsub/subscriptions", dict(type="channel.chat.message", version="1",
                                condition=dict(broadcaster_user_id=channel, user_id=bot),
                                transport=dict(method="websocket", session_id=payload["session"]["id"])), self.headers(role))
                        resume = False
                        delay = 2
                        self.connection_issue = ""
                        self.connected.set()
                        self.report("Chat connected · mention @" + mention)
                    elif kind == "session_reconnect":
                        url = payload["session"]["reconnect_url"]
                        resume = True
                        break
                    elif kind == "revocation":
                        raise ValueError("Chat authorization revoked. Pair the account again.")
                    elif kind == "notification":
                        e = payload["event"]
                        mid = e["message_id"]
                        msg = e["message"]["text"].lower()
                        is_odette_reply = e["chatter_user_id"] == bot and (not single or msg.startswith("odette:"))
                        if mid in seen or is_odette_reply:
                            continue
                        seen[mid] = True
                        if len(seen) > 1000:
                            seen.popitem(last=False)
                        if msg.startswith("!") or "@" + mention.lower() in msg or "@odette" in msg:
                            if not inbox.full():
                                inbox.put(e)
            except Exception as exc:
                self.connected.clear()
                detail = str(exc).strip().splitlines()[0][:120] if str(exc).strip() else type(exc).__name__
                self.connection_issue = detail
                self.report(f"Reconnecting to Twitch chat… ({detail})")
                url, resume = "wss://eventsub.wss.twitch.tv/ws", False
                self.stop.wait(delay)
                delay = min(60, delay*2)
            finally:
                self.connected.clear()
                if ws:
                    ws.close()
