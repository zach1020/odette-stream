from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from studio import Desk
from twitch import Twitch
from test_stream import FakeOBS


class ClipCommands(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.desk = Desk(Path(tmp.name))
        self.desk.obs = FakeOBS()
        self.twitch = Twitch(self.desk, Mock())
        self.addCleanup(self.twitch.close)
        self.twitch.tokens = {"channel":{"id":"channel", "scope":["clips:edit"]}}
        self.desk.twitch_clip = self.twitch.create_clip

    def test_both_then_duplicate(self):
        url = "https://clips.twitch.tv/Test"
        responses = [{"data":[{"id":"Test","edit_url":"private editor URL"}]},
                     {"data":[{"id":"Test","broadcaster_id":"channel","url":url}]}]
        with patch.object(self.twitch,"headers",return_value={}), patch("twitch.request", side_effect=responses) as api:
            reply = self.desk.command("Hey Odette, could you clip that, please?")
            self.assertEqual(reply, f"Replay saved. Twitch clip: {url}")
            self.desk.command("clip that")
            self.assertEqual(api.call_count, 2)
            self.assertEqual(self.desk.obs.saves, 1)

    def test_unavailable_obs_still_attempts_twitch(self):
        self.desk.obs.call = Mock(side_effect=ValueError("Replay buffer is not available."))
        self.desk.twitch_clip = Mock(return_value="Twitch clip: https://clips.twitch.tv/Test")
        result = self.desk.command("clip that")
        self.assertIn("OBS replay unavailable", result)
        self.assertIn("Twitch clip:", result)
        self.desk.twitch_clip.assert_called_once()

    def test_offline_twitch_still_saves_obs(self):
        with patch.object(self.twitch,"headers",return_value={}), patch("twitch.request",side_effect=HTTPError("",404,"",{},None)):
            reply = self.desk.command("clip that")
            self.assertIn("Replay saved", reply)
            self.assertIn("live broadcast", reply)

    def test_viewer_clip_remains_local(self):
        self.desk.twitch_clip = Mock()
        self.desk.settings(viewer_clips=True)
        self.assertEqual(self.desk.chat("Maya","!clip","Odette"),"Replay saved for the streamer.")
        self.desk.twitch_clip.assert_not_called()
