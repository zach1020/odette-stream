import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from reply_text import plain_reply
from studio import Desk


class PlainReplies(TestCase):
    def test_markup_links_and_literals(self):
        text = "# **Tonight**\n> Play *Super Mario* with @Berniece_Anders and @_Odette_.\n- Try `!ask` or [the guide](https://example.com/a_(b))."
        self.assertEqual(plain_reply(text), "Tonight Play Super Mario with @Berniece_Anders and @_Odette_. Try !ask or the guide (https://example.com/a_(b)).")
        for text in ["2 * 3 = 6, C#, snake_case, #gaming", "Source: https://example.com/_a_/b", "Hello 👋!"]:
            self.assertEqual(plain_reply(text), text)
        self.assertEqual(plain_reply("~~old~~\n\n```text\nnew\n```"), "old new")

    def test_owner_chat_and_legacy_queued_questions(self):
        with TemporaryDirectory() as td:
            desk = Desk(Path(td))
            desk.settings(bio="My alias is **Capybara Watanabe**.")
            for respond in [lambda: desk.command("What's in the bio?"), lambda: desk.chat("Maya", "@Odette what's in the bio?", "Odette")]:
                payload = json.dumps({"message":{"content":"**Capybara** _Watanabe_!"}}).encode()
                with patch("urllib.request.urlopen", return_value=io.BytesIO(payload)):
                    self.assertEqual(respond(), "Capybara Watanabe!")
                with patch("urllib.request.urlopen", side_effect=OSError):
                    self.assertEqual(respond(), "My alias is Capybara Watanabe.")
            desk.session["questions"] = ["Maya asks: **When** do we play?"]
            self.assertEqual(desk.command("next question"), "Maya asks: When do we play?")
