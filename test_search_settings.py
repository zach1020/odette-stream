import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from studio import Desk
from web_search import results, search_reply

HIT = dict(title="Capybara habitat", excerpt="Capybaras live near water.", url="https://example.com/capybara")


class SearchFilter(TestCase):
    def test_streamer_choice_persists_for_both_routes(self):
        with TemporaryDirectory() as temp, patch("web_search.results",return_value=[HIT]) as search, patch("web_search.local_json",side_effect=OSError) as model:
            desk = Desk(Path(temp))
            self.assertIn("paused", desk.command("search for capybaras"))
            search.assert_not_called()
            desk.settings(search_pg13=False)
            desk = Desk(Path(temp))
            model.reset_mock()
            for answer in [desk.command("Hey, Odette, do a web search on capybaras"), desk.chat("Maya", "@Odette can you google capybaras?", "Odette")]:
                self.assertEqual(answer, "Search result: Capybara habitat Source: https://example.com/capybara")
            self.assertEqual(model.call_count, 2)
            self.assertTrue(all("results" in call.args[1] for call in model.call_args_list))
            self.assertTrue(all(call.args == ("capybaras", False) for call in search.call_args_list))
            desk.settings(search_pg13=True)
            self.assertIn("paused", desk.chat("Maya","@Odette look up capybaras","Odette"))

    def test_provider_filter_and_invalid_rating(self):
        for pg13, safe_search in [(True, "strict"), (False, "off")]:
            with patch("web_search.urlopen", return_value=io.BytesIO(b"<rss><channel/></rss>")) as get:
                results("capybaras", pg13)
                self.assertEqual(parse_qs(urlsplit(get.call_args.args[0]).query)["adlt"], [safe_search])
        with patch("web_search.local_json", return_value={"allowed":"maybe"}), patch("web_search.results") as search:
            self.assertIn("unavailable", search_reply("search for capybaras"))
            search.assert_not_called()
