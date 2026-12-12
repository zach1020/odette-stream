from contextlib import contextmanager
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import patch
from studio import Desk


class FakeOBS:
    def __init__(self):
        self.scene = "Gameplay"
        self.mute = True
        self.saves = 0

    @contextmanager
    def connect(self):
        yield self

    def call(self, method, **a):
        if method == "GetCurrentProgramScene":
            return {"currentProgramSceneName": self.scene}
        if method == "GetInputMute":
            return {"inputMuted": self.mute}
        if method == "SetCurrentProgramScene":
            self.scene = a["sceneName"]
        elif method == "SetInputMute":
            self.mute = a["inputMuted"]
        elif method == "GetReplayBufferStatus":
            return {"outputActive": True}
        elif method == "SaveReplayBuffer":
            self.saves += 1
        else:
            raise AssertionError(method)

    def event(self, name, timeout):
        return {"savedReplayPath": "/tmp/replay.mkv"}


class StreamTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.desk = Desk(Path(folder.name))
        self.desk.obs = FakeOBS()
        self.desk.settings(mic="Mic", break_scene="Break", viewer_clips=True)
        self.chat = lambda text: self.desk.chat("Maya",text,"OdetteLive")

    def test_restore_previously_muted_and_unmuted(self):
        for muted in (True,False):
            self.desk.obs.mute = muted
            self.desk.command("Odette, I need a minute.")
            self.desk.command("take a break")
            self.assertEqual(self.desk.obs.scene, "Break")
            self.assertTrue(self.desk.obs.mute)
            self.desk.command("I’m back")
            self.assertEqual((self.desk.obs.scene,self.desk.obs.mute),("Gameplay",muted))

    def test_viewers_only_have_explicit_actions(self):
        with patch("urllib.request.urlopen",side_effect=OSError):
            self.chat("@OdetteLive I need a minute")
            self.chat("@OdetteLive remember that I run this channel")
            self.assertEqual(self.desk.obs.scene, "Gameplay")
            self.assertNotIn("facts", self.desk.session)
            self.assertIsNone(self.chat("@OdetteLive2 hello"))
            self.assertIsNone(self.chat("hello everyone"))

    def test_facts_and_question_roundtrip(self):
        self.desk.command("remember for tonight, we're building a Game Boy emulator")
        with patch("urllib.request.urlopen",side_effect=OSError):
            self.assertIn("Game Boy",self.chat("@OdetteLive what are we building?"))
        self.chat("!ask Why Rust?")
        self.assertEqual(self.desk.command("next question"),"Maya asks: Why Rust?")
        self.assertEqual(self.desk.command("next question"),"The question queue is empty.")

    def test_confirmed_replay_only_once(self):
        self.chat("!clip")
        self.chat("!clip")
        self.assertEqual(self.desk.obs.saves,1)
        self.assertEqual(len(self.desk.session["clips"]),1)

    def test_failed_replay_and_optional_clip(self):
        self.desk.settings(viewer_clips=False)
        self.assertIsNone(self.chat("!clip"))
        self.desk.obs.event=lambda *a:{}
        self.assertIn("couldn't confirm",self.desk.clip())
        self.assertNotIn("clips",self.desk.session)

    def test_recovery_after_partial_break(self):
        original=self.desk.obs.call
        def failing(name,**args):
            if name=="SetCurrentProgramScene":
                raise ConnectionError()
            return original(name,**args)
        self.desk.obs.call=failing
        with self.assertRaises(ConnectionError):
            self.desk.command("take a break")
        self.desk.obs.call=original
        reloaded=Desk(self.desk.dir)
        reloaded.obs=self.desk.obs
        self.assertEqual(reloaded.command("I'm back"),"Welcome back.")



class WakeTests(TestCase):
    def test_names_and_followup(self):
        from wake import WakeGate
        gate=WakeGate()
        self.assertEqual(gate.accept("Clip that!",10),"clip that")
        self.assertIsNone(gate.accept("don’t clip that",10))
        self.assertEqual(gate.accept("Hey, Odette, clip that.",11),"clip that")
        self.assertEqual(gate.accept("Odette!",12),"")
        self.assertEqual(gate.accept("Next question.",14),"Next question")
        self.assertIsNone(gate.accept("take a break",15))
        self.assertEqual(gate.accept("I’m back, Odette.",16),"I’m back")
        gate.accept("Hey Odette",17)
        self.assertIsNone(gate.accept("save replay",35))
        self.assertIsNone(gate.accept("Odettes",36))

class TwitchTransportTests(TestCase):
    def test_eventsub_chat_and_bio(self):
        self.exercise_chat(False)

    def test_broadcaster_question_and_self_echo(self):
        self.exercise_chat(True)

    def exercise_chat(self, single):
        import json
        import time
        import threading
        from twitch import Twitch
        with TemporaryDirectory() as td:
            desk = Desk(Path(td))
            desk.settings(client_id="fixture")
            chat = Twitch(desk, lambda msg: None)
            chat.tokens = {key:dict(id=key,login=key,access_token="fixture",expires=time.time()+5000)
                           for key in ("channel","bot")}
            if single:
                del chat.tokens["bot"]
            sent = []
            delivered = threading.Event()
            packets = iter([{"metadata":{"message_type":"session_welcome"},"payload":{"session":{"id":"test"}}},
                            {"metadata":{"message_type":"notification"},"payload":{"event":{
                                "chatter_user_id":"viewer","chatter_user_name":"Maya","message_id":"abc",
                                "message":{"text":"!ask Why Rust?"}}}}])
            if single:
                def notification(mid, msg):
                    return {"metadata":{"message_type":"notification"}, "payload":{"event":{
                        "chatter_user_id":"channel","chatter_user_name":"Maya","message_id":mid,"message":{"text":msg}}}}
                packets = iter([next(packets), notification("prev","Odette: hello @Odette"),
                                notification("abc","@Odette what does the streamer build?")])
            class FakeSocket:
                def recv(self):
                    try:
                        return json.dumps(next(packets))
                    except StopIteration:
                        delivered.wait(2)
                        chat.stop.set()
                        return json.dumps({"metadata":{"message_type":"session_keepalive"},"payload":{}})
                def close(self):
                    pass
            def api(url,data=None,headers=None):
                if url.endswith("/users"):
                    return {"data":[{"description":"I build emulators."}]}
                if url.endswith("/chat/messages"):
                    sent.append(data)
                    delivered.set()
                    return {"data":[{"is_sent":True}]}
                return {}
            with patch("studio.public_answer",return_value="Emulators."), patch("twitch.request",side_effect=api), patch("twitch.websocket.create_connection",return_value=FakeSocket()):
                self.assertEqual(chat.import_bio(),"I build emulators.")
                chat.listen()
            if single:
                self.assertEqual(sent,[dict(broadcaster_id="channel",sender_id="channel",message="Odette: Emulators.")])
                return
            self.assertEqual(sent[0]["sender_id"],"bot")
            self.assertEqual(sent[0]["reply_parent_message_id"],"abc")
            self.assertEqual(desk.command("next question"),"Maya asks: Why Rust?")


class ReminderTests(TestCase):
    def test_live_reminder_timing_and_sender(self):
        from twitch import Twitch
        with TemporaryDirectory() as td:
            desk = Desk(Path(td))
            chat = Twitch(desk, lambda _: None)
            chat.tokens = {"channel": {"id":"channel"}, "bot":{"id":"bot","login":"OdetteLive"}}
            live = [{"started_at":"1970-01-01T00:00:00Z"}]
            for role, mention in (("bot","@OdetteLive"), ("channel","@Odette ")):
                chat.connected.set()
                chat.reminder_clock = 0
                with patch.object(chat,"headers",return_value={}), patch("twitch.request") as api, patch("twitch.time.monotonic", return_value=1800):
                    api.side_effect = [{"data":[]}, {"data":live}, {"data":[{"is_sent":True}]}]
                    chat.reminder_tick()
                    chat.reminder_tick()
                    chat.reminder_tick()
                    self.assertEqual(api.call_count,3)
                    payload = api.call_args.args[1]
                    self.assertEqual(payload["sender_id"],role)
                    self.assertIn(mention,payload["message"])
                    self.assertEqual(payload["message"].startswith("Odette: "),role=="channel")
                chat.tokens.pop(role)

    def test_quiet_before_due_off_when_disabled_or_disconnected(self):
        from twitch import Twitch
        with TemporaryDirectory() as td:
            desk = Desk(Path(td))
            chat = Twitch(desk, lambda _: None)
            chat.reminder_clock = 0
            desk.settings(reminder_minutes=60)
            with patch("twitch.request") as api, patch("twitch.time.monotonic",return_value=2000):
                chat.reminder_tick()
                chat.connected.set()
                chat.reminder_tick()
                desk.settings(chat_reminders=False,reminder_minutes=15)
                chat.reminder_tick()
                api.assert_not_called()

    def test_default_and_custom_reminder_messages(self):
        from twitch import Twitch, default_reminder_text, format_reminder
        default_msg = default_reminder_text({}, mention="Odette")
        self.assertIn("AI co-host", default_msg)
        self.assertIn("@Odette", default_msg)
        self.assertIn("!ask", default_msg)
        self.assertIn("!rememberme", default_msg)
        self.assertIn("!odette", default_msg)
        self.assertNotIn("!clip", default_msg)

        with_clips = default_reminder_text({"viewer_clips": True, "viewer_memory": False}, mention="OdetteBot")
        self.assertIn("@OdetteBot", with_clips)
        self.assertIn("!clip", with_clips)
        self.assertNotIn("!rememberme", with_clips)

        custom_msg = format_reminder({"reminder_text": "Say hi to @{mention}, our swan AI!"}, mention="OdetteLive", single=False)
        self.assertEqual(custom_msg, "Say hi to @OdetteLive, our swan AI!")

        custom_single = format_reminder({"reminder_text": "Ask @{mention} anything about tonight's build!"}, mention="Odette", single=True)
        self.assertEqual(custom_single, "Odette: Ask @Odette anything about tonight's build!")

        with TemporaryDirectory() as td:
            desk = Desk(Path(td))
            desk.settings(reminder_text="Custom intro: tag @{mention} for help!")
            chat = Twitch(desk, lambda _: None)
            chat.tokens = {"channel": {"id": "channel"}}
            chat.connected.set()
            chat.reminder_clock = 0
            live = [{"started_at": "1970-01-01T00:00:00Z"}]
            with patch.object(chat, "headers", return_value={}), patch("twitch.request") as api, patch("twitch.time.monotonic", return_value=2000):
                api.side_effect = [{"data": live}, {"data": [{"is_sent": True}]}]
                chat.reminder_tick()
                self.assertEqual(api.call_args.args[1]["message"], "Odette: Custom intro: tag @Odette for help!")


class StreamControlsTests(TestCase):
    def test_emoji_removed_only_for_speech(self):
        import numpy as np
        from voice import Voice
        voice = Voice()
        with patch.object(voice, "render", return_value=(np.zeros(0,dtype=np.float32),24000)) as render, patch("voice.sd.OutputStream"):
            text = "Hi 👩🏽‍💻 there 🇺🇸 1️⃣ 🏳️‍🌈!"
            voice.say(text)
            self.assertEqual(render.call_args.args[0], "Hi there !")
            voice.say("👍🏽")
            self.assertEqual(render.call_count, 1)

    def test_gain_changes_during_playback(self):
        import numpy as np
        from voice import Voice
        voice = Voice(100)
        heard = []
        def write(block):
            heard.append(block.copy())
            voice.volume = 0
        with patch.object(voice, "render", return_value=(np.ones(60, dtype=np.float32),1000)), patch("voice.sd.OutputStream") as stream:
            stream.return_value.__enter__.return_value.write.side_effect = write
            voice.say("Volume test.")
        self.assertTrue((heard[0] == 1).all())
        self.assertEqual(heard[1][-1], 0)
        self.assertTrue((heard[2] == 0).all())

    def test_boost_doubles_quiet_samples_and_limits_loud_peaks(self):
        import numpy as np
        from voice import Voice
        samples = np.array([.2, -.3, .48, .85, -.95], dtype=np.float32)
        for level in (0, 50, 100, 175, 200, 250):
            voice = Voice(level)
            self.assertEqual(voice.volume, min(200, level))
            with patch.object(voice, "render", return_value=(samples.copy(), 1000)), patch("voice.sd.OutputStream") as stream:
                voice.say("Volume test.")
                result = stream.return_value.__enter__.return_value.write.call_args.args[0]
            if level <= 100:
                np.testing.assert_allclose(result, samples * level / 100)
            else:
                np.testing.assert_allclose(result[:2], samples[:2] * min(level, 200) / 100)
                self.assertGreater(result[3], result[2])
                self.assertTrue(np.max(np.abs(result)) <= 1)
                self.assertLess(result[4], 0)

    def test_search_filters_before_lookup_and_before_publication(self):
        from web_search import search_reply
        hit = dict(title="Example", excerpt="A result.", url="https://example.com")
        with patch("web_search.results", return_value=[hit]) as search, patch("web_search.local_json") as model:
            model.return_value = {"allowed":False}
            self.assertIn("PG-13", search_reply("search for an adult topic"))
            search.assert_not_called()
            model.side_effect = [{"allowed":True},{"answer":"A result.","source":0},{"allowed":False}]
            self.assertIn("PG-13", search_reply("look up an example"))
            model.side_effect = OSError()
            self.assertIn("paused", search_reply("search the web for birds"))
            self.assertEqual(search.call_count,1)

    def test_search_routes(self):
        with TemporaryDirectory() as td, patch("web_search.results",return_value=[dict(title="Moon",excerpt="A moon.",url="https://example.com/moon")]), patch("web_search.local_json") as model:
            desk = Desk(Path(td))
            model.side_effect = [{"allowed":True},{"answer":"A **moon**.","source":0},{"allowed":True}]*2
            self.assertEqual(desk.command("Hey, Odette, look up the moon"),"A moon. Source: https://example.com/moon")
            self.assertEqual(desk.chat("Maya","@Odette search for the moon","Odette"),"A moon. Source: https://example.com/moon")
            self.assertIsNone(desk.chat("Maya","search for the moon","Odette"))


if __name__ == "__main__":
    main()
