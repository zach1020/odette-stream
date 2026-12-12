import io
import json
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np

import local_llm
from studio import Desk
from twitch import Twitch
from voice import normalize_for_stt, resample_audio
from wake import WakeGate


class ConsentedMemoryTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.desk = Desk(Path(tmp.name))

    def test_no_storage_without_explicit_consent(self):
        with patch("urllib.request.urlopen", side_effect=OSError):
            r1 = self.desk.chat("Maya", "@Odette remember that I love Hollow Knight", "Odette", user_id="u1")
            self.assertIn("permission", r1.casefold())
            self.assertIn("!rememberme", r1)
            self.assertFalse(self.desk.memory.has_consent("Maya", user_id="u1"))
            self.assertEqual(self.desk.memory.consented_viewers(), [])

            r2 = self.desk.chat("Maya", "@Odette do you remember me?", "Odette", user_id="u1")
            self.assertIn("!rememberme", r2)
            self.assertFalse(self.desk.memory.has_consent("Maya", user_id="u1"))

            # Normal chat without consent should not persist anything
            self.desk.chat("Maya", "@Odette hello!", "Odette", user_id="u1")
            self.assertEqual(self.desk.memory.consented_viewers(), [])
            self.assertNotIn("facts", self.desk.session)

    def test_opt_in_remembers_identity_notes_and_conversation_history(self):
        reply = self.desk.chat("Maya", "!rememberme", "Odette", user_id="u1")
        self.assertIn("Maya", reply)
        self.assertIn("!forgetme", reply)
        self.assertTrue(self.desk.memory.has_consent("Maya", user_id="u1"))

        note_reply = self.desk.chat("Maya", "@Odette remember that I love Hollow Knight", "Odette", user_id="u1")
        self.assertIn("remember", note_reply.casefold())
        # Viewer notes never leak into streamer tonight facts
        self.assertNotIn("facts", self.desk.session)

        seen_payloads = []

        def fake_urlopen(req, timeout=18):
            body = json.loads(req.data.decode())
            seen_payloads.append(body)
            return io.BytesIO(json.dumps({"message": {"content": "Hey Maya, Hollow Knight is awesome!"}}).encode())

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            ans1 = self.desk.chat("Maya", "@Odette what game do I love?", "Odette", user_id="u1")
            self.assertIn("Hollow Knight", ans1)
            ans2 = self.desk.chat("Maya", "@Odette what did I just ask?", "Odette", user_id="u1")
            self.assertIn("Maya", ans2)

        # Second turn includes prior conversation turn + saved note + identity
        self.assertEqual(len(seen_payloads), 2)
        second_messages = seen_payloads[1]["messages"]
        self.assertIn("Maya", second_messages[0]["content"])
        self.assertIn("Hollow Knight", second_messages[0]["content"])
        self.assertTrue(any(m["role"] == "user" and "what game do I love" in m["content"] for m in second_messages))
        self.assertTrue(any(m["role"] == "assistant" and "Hollow Knight" in m["content"] for m in second_messages))

        # Reload from disk and confirm persistence + inspection
        reloaded = Desk(self.desk.dir)
        summary = reloaded.chat("Maya", "!mymemory", "Odette", user_id="u1")
        self.assertIn("Maya", summary)
        self.assertIn("Hollow Knight", summary)
        self.assertIn("2 chats", summary)

    def test_viewer_memory_is_isolated_between_viewers(self):
        self.desk.chat("Maya", "@Odette remember me, I build synths", "Odette", user_id="u1")
        self.desk.chat("Alex", "@Odette remember me, I play chess", "Odette", user_id="u2")

        seen = []

        def fake_urlopen(req, timeout=18):
            seen.append(json.loads(req.data.decode()))
            return io.BytesIO(json.dumps({"message": {"content": "Sounds great!"}}).encode())

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            self.desk.chat("Alex", "@Odette hey!", "Odette", user_id="u2")

        sys_prompt = seen[0]["messages"][0]["content"]
        self.assertIn("Alex", sys_prompt)
        self.assertIn("chess", sys_prompt)
        self.assertNotIn("Maya", sys_prompt)
        self.assertNotIn("synths", sys_prompt)

    def test_revoke_consent_wipes_all_viewer_data_even_when_feature_off(self):
        self.desk.chat("Maya", "!rememberme I love synthwave", "Odette", user_id="u1")
        self.assertTrue(self.desk.memory.has_consent("Maya", user_id="u1"))

        # Even if streamer turns off viewer memory, !forgetme must still erase data
        self.desk.settings(viewer_memory=False)
        reply = self.desk.chat("Maya", "@Odette forget me", "Odette", user_id="u1")
        self.assertIn("erased", reply.casefold())
        self.assertFalse(self.desk.memory.has_consent("Maya", user_id="u1"))
        self.assertEqual(self.desk.memory.consented_viewers(), [])

    def test_bot_mode_accepts_both_bot_handle_and_at_odette(self):
        with patch("urllib.request.urlopen", side_effect=OSError):
            self.assertIsNotNone(self.desk.chat("Maya", "@Odette hello", "OdetteBot", user_id="u1"))
            self.assertIsNotNone(self.desk.chat("Maya", "@OdetteBot hello", "OdetteBot", user_id="u1"))
            self.assertIsNone(self.desk.chat("Maya", "@OdetteBot2 hello", "OdetteBot", user_id="u1"))

    def test_twitch_listener_passes_user_id_and_emits_chat_log_for_at_odette(self):
        self.desk.settings(client_id="fixture")
        logged = []
        chat = Twitch(self.desk, lambda msg: None, on_chat=lambda u, i, a: logged.append((u, i, a)))
        chat.tokens = {
            "channel": dict(id="chan", login="streamer", access_token="x", expires=time.time() + 5000),
            "bot": dict(id="bot", login="OdetteBot", access_token="x", expires=time.time() + 5000),
        }
        delivered = threading.Event()
        packets = iter([
            {"metadata": {"message_type": "session_welcome"}, "payload": {"session": {"id": "s1"}}},
            {
                "metadata": {"message_type": "notification"},
                "payload": {
                    "event": {
                        "chatter_user_id": "v42",
                        "chatter_user_name": "Maya",
                        "message_id": "m1",
                        "message": {"text": "@Odette remember me"},
                    }
                },
            },
        ])

        class FakeSocket:
            def recv(self):
                try:
                    return json.dumps(next(packets))
                except StopIteration:
                    delivered.wait(2)
                    chat.stop.set()
                    return json.dumps({"metadata": {"message_type": "session_keepalive"}, "payload": {}})

            def close(self):
                pass

        def api(url, data=None, headers=None):
            if url.endswith("/chat/messages"):
                delivered.set()
                return {"data": [{"is_sent": True}]}
            return {}

        with patch("twitch.request", side_effect=api), patch("twitch.websocket.create_connection", return_value=FakeSocket()):
            chat.listen()

        self.assertTrue(self.desk.memory.has_consent("Maya", user_id="v42"))
        self.assertEqual(len(logged), 1)
        self.assertEqual(logged[0][0], "Maya")
        self.assertEqual(logged[0][1], "@Odette remember me")


class LocalLLMAndVoiceTests(TestCase):
    def test_ollama_discovery_falls_back_to_11434_and_installed_model(self):
        local_llm._CACHED_URL = local_llm.DEFAULT_URLS[0]
        local_llm._CACHED_MODEL = local_llm.DEFAULT_MODEL
        local_llm._CACHED_AT = 0.0

        calls = []

        def fake_urlopen(req, timeout=18):
            url = req.full_url if hasattr(req, "full_url") else req
            calls.append(url)
            if url == "http://127.0.0.1:11439/api/chat":
                raise OSError("connection refused")
            if url == "http://127.0.0.1:11439/api/tags":
                raise OSError("connection refused")
            if url == "http://127.0.0.1:11434/api/tags":
                return io.BytesIO(json.dumps({"models": [{"name": "qwen2.5-coder:7b"}]}).encode())
            if url == "http://127.0.0.1:11434/api/chat":
                body = json.loads(req.data.decode())
                self.assertEqual(body["model"], "qwen2.5-coder:7b")
                return io.BytesIO(json.dumps({"message": {"content": "Hello from 11434!"}}).encode())
            raise AssertionError(url)

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = local_llm.chat_completion([{"role": "user", "content": "hi"}])
            self.assertEqual(res["message"]["content"], "Hello from 11434!")
            self.assertIn("http://127.0.0.1:11434/api/chat", calls)

    def test_voice_resampling_normalization_and_wake_aliases(self):
        src = np.linspace(-0.02, 0.02, 4410, dtype=np.float32)
        res = resample_audio(src, 44100, 16000)
        self.assertEqual(len(res), 1600)
        boosted = normalize_for_stt(res)
        self.assertGreater(float(np.max(np.abs(boosted))), 0.2)
        self.assertLessEqual(float(np.max(np.abs(boosted))), 1.0)

        gate = WakeGate()
        self.assertEqual(gate.accept("Hey Audette, soundcheck", 1), "soundcheck")
        self.assertEqual(gate.accept("Adette, clip that", 2), "clip that")
        self.assertIsNone(gate.accept("Odettes", 3))


class SmartAddressAndVaultTests(TestCase):
    def test_distinguishes_talking_to_odette_vs_about_odette(self):
        gate = WakeGate(smart=True)
        # Talking ABOUT Odette while building her -> ignored
        for about in [
            "I want Odette to be smart.",
            "Odette's voice was sounding clippy earlier.",
            "So Odette uses Kokoro for text to speech.",
            "I am working on Odette right now.",
            "Let's give Odette her own Obsidian vault.",
            "Odette wasn't listening earlier.",
            "Does Odette have Twitch connected yet?",
        ]:
            self.assertIsNone(gate.accept(about, 10), f"Should ignore: {about}")
            self.assertTrue(gate.last_ignored_about, f"Should flag ignored_about: {about}")

        # Talking DIRECTLY TO Odette -> accepted
        self.assertEqual(gate.accept("Hey Odette, are we good?", 11), "are we good")
        self.assertEqual(gate.accept("Odette, clip that!", 12), "clip that")
        self.assertEqual(gate.accept("Odette!", 13), "")
        self.assertEqual(gate.accept("I'm back, Odette.", 14), "I'm back")
        self.assertEqual(gate.accept("Odette, save to your vault that we use Kokoro.", 15), "save to your vault that we use Kokoro")
        self.assertEqual(gate.accept("Um, hey Odette", 16), "")
        self.assertEqual(gate.accept("Oh, Odette, what's in the news?", 17), "what's in the news")
        self.assertEqual(gate.accept("Odette, could you check the news?", 18), "could you check the news")
        self.assertEqual(gate.accept("Odette, did you hear me?", 19), "did you hear me")
        self.assertEqual(gate.accept("Odette, is vaping bad for you?", 20), "is vaping bad for you")

    def test_ambiguous_mention_uses_smart_classifier(self):
        called = []

        def fake_classifier(text):
            called.append(text)
            return "tell me" in text.lower()

        gate = WakeGate(smart=True, classifier=fake_classifier)
        self.assertIsNone(gate.accept("Odette, cool project right?", 1))
        self.assertTrue(gate.last_ignored_about)
        self.assertEqual(gate.accept("Odette, tell me a swan fact?", 2), "tell me a swan fact")
        self.assertEqual(len(called), 2)

    def test_odette_vault_syncs_notes_sessions_and_consented_viewers_only(self):
        with TemporaryDirectory() as td:
            desk = Desk(Path(td))
            vault_root = desk.vault.root
            self.assertTrue((vault_root / "Home.md").is_file())
            self.assertTrue((vault_root / "Identity.md").is_file())

            # Unconsented viewer creates NO vault file
            with patch("urllib.request.urlopen", side_effect=OSError):
                desk.chat("Alex", "@Odette hello", "Odette", user_id="u2")
            self.assertFalse((vault_root / "Viewers" / "Alex.md").exists())

            # Consented viewer creates Viewers/Maya.md and updates it
            desk.chat("Maya", "!rememberme I love Hollow Knight", "Odette", user_id="u1")
            maya_note = vault_root / "Viewers" / "Maya.md"
            self.assertTrue(maya_note.is_file())
            self.assertIn("Hollow Knight", maya_note.read_text(encoding="utf-8"))

            # Revoking consent deletes Viewers/Maya.md immediately
            desk.chat("Maya", "!forgetme", "Odette", user_id="u1")
            self.assertFalse(maya_note.exists())

            # Saving a permanent vault note & recalling it
            reply = desk.command("Odette, save to your vault we are building a Game Boy synth")
            self.assertIn("Odette Vault", reply)
            hits = desk.vault.search_notes("Game Boy synth")
            self.assertTrue(any("Game Boy synth" in h for h in hits))

    def test_mute_interrupts_playback_and_voice_commands_work(self):
        from voice import Voice
        voice = Voice(100)
        written = []

        def fake_write(block):
            written.append(len(block))
            voice.stop()

        with patch.object(voice, "render", return_value=(np.ones(100, dtype=np.float32), 1000)), patch("voice.sd.OutputStream") as stream:
            stream.return_value.__enter__.return_value.write.side_effect = fake_write
            voice.say("Interruptible test.")
        self.assertEqual(len(written), 1)

        gate = WakeGate(smart=True)
        self.assertEqual(gate.accept("Odette, mute", 1), "mute")
        self.assertEqual(gate.accept("Hey Odette, unmute", 2), "unmute")

    def test_odette_knows_her_own_name_separate_from_streamer_bio(self):
        with TemporaryDirectory() as td:
            desk = Desk(Path(td))
            desk.settings(bio="Lmao, capybaras can't type! AKA Capybara Watanabe")
            with patch("urllib.request.urlopen", side_effect=OSError):
                ans = desk.chat("Maya", "@Odette what is your name?", "Odette", user_id="u1")
                self.assertIn("Odette", ans)
                self.assertNotIn("Capybara Watanabe", ans)
                who = desk.chat("Maya", "@Odette who are you?", "Odette", user_id="u1")
                self.assertIn("Odette", who)
                self.assertNotIn("Capybara Watanabe", who)

            seen = []

            def fake_urlopen(req, timeout=18):
                seen.append(json.loads(req.data.decode()))
                return io.BytesIO(json.dumps({"message": {"content": "I'm Odette!"}}).encode())

            with patch("urllib.request.urlopen", side_effect=fake_urlopen):
                desk.chat("Maya", "@Odette what is your name?", "Odette", user_id="u1")
            sys_prompt = seen[0]["messages"][0]["content"]
            self.assertIn("streamer_channel_bio", sys_prompt)
            self.assertIn("Your name is always Odette", sys_prompt)


