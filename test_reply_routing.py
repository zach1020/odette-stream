from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from app import Window
from studio import Desk
from twitch import Twitch


class ReplyRouting(TestCase):
    def window(self):
        window = Mock()
        window.busy = False
        window.work.side_effect = lambda fn, ok, *args: ok(fn())
        return window

    def test_streamer_reply_stays_local_and_never_posts_to_chat(self):
        for spoken in (True, False):
            window = self.window()
            window.spoken.isChecked.return_value = spoken
            answer = "The program scene is Gameplay."
            window.desk.command.return_value = answer
            Window.owner(window, "what can they see")
            window.twitch.post_reply.assert_not_called()
            self.assertEqual(window.voice.say.call_count, int(spoken))
            window.output.setText.assert_called_once_with(answer)

    def test_wake_cue_and_rehearsal_stay_local(self):
        window = self.window()
        Window.woken(window, "")
        cue = window.output.setText.call_args.args[0]
        window.twitch.post_reply.assert_not_called()
        window.voice.say.assert_called_once_with(cue)
        window.sample.text.return_value = "@Odette hello"
        window.desk.chat.return_value = "Hello!"
        Window.preview(window)
        window.twitch.post_reply.assert_not_called()
        Window.hear_odette(window)
        window.twitch.post_reply.assert_not_called()

    def test_twitch_chat_replies_vocalized_when_toggle_on_and_unmuted(self):
        for speak_chat, muted, expected in [
            (True, False, True),
            (False, False, False),
            (True, True, False),
        ]:
            window = self.window()
            window.muted = muted
            window.speak_chat.isChecked.return_value = speak_chat
            Window.on_twitch_chat(window, "Maya", "@Odette hi!", "Hello Maya!")
            if expected:
                window.speak_chat_reply.assert_called_once_with("Hello Maya!")
            else:
                window.speak_chat_reply.assert_not_called()

    def test_paired_sends_in_order_even_while_receiver_reconnects(self):
        with TemporaryDirectory() as temp:
            chat = Twitch(Desk(Path(temp)), Mock())
            chat.tokens = {"channel":{"id":"streamer"}}
            accepted = {"data":[{"is_sent": True}]}
            with patch.object(chat, "headers", return_value={}), patch("twitch.request", side_effect=[accepted, accepted, TimeoutError()]) as send:
                for reply in ("Yes?", "Hello!", "Goodbye."):
                    chat.post_reply(reply)
                chat.close()
                chat.outbox.shutdown(wait=True)
            self.assertEqual([r.args[1]["message"] for r in send.call_args_list], ["Odette: Yes?", "Odette: Hello!", "Odette: Goodbye."])
            self.assertIn("unconfirmed", chat.delivery_issue)
