import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from studio import Desk
from web_search import decide_web_search, detect_news_intent, results, search_reply, smart_search_reply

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

    def test_smart_news_and_auto_web_search_routing(self):
        self.assertEqual(detect_news_intent("What's in the news?"), (True, ""))
        self.assertEqual(detect_news_intent("What's the news of the day?"), (True, ""))
        self.assertEqual(detect_news_intent("What's the latest news on Nintendo?"), (True, "Nintendo"))
        self.assertEqual(detect_news_intent("Hello Odette!"), (False, ""))

        # Greetings & identity skip the LLM router completely
        with patch("web_search.local_json") as model:
            self.assertEqual(decide_web_search("Hey, how are you?"), (None, ""))
            self.assertEqual(decide_web_search("What is your name?"), (None, ""))
            model.assert_not_called()

        # Natural news query fetches news and filters out graphic violence when PG-13 is on
        fake_news = [
            dict(title="Shooter kills 2 in incident", excerpt="...", publisher="NewsA", url="https://a.example"),
            dict(title="Senate passes funding bill", excerpt="...", publisher="Reuters", url="https://reuters.com"),
        ]
        with patch("web_search.news_results", return_value=fake_news), patch("web_search.local_json") as model:
            model.side_effect = [
                {"answer": "The Senate passed a funding bill today.", "sources": ["Reuters"]},
                {"allowed": True},
            ]
            ans = smart_search_reply("What's in the news?", pg13=True, include_url=False)
            self.assertIn("Senate passed a funding bill", ans)
            self.assertIn("Reuters", ans)
            # First LLM call (summarizer) should NOT have received the filtered violent headline
            summarizer_headlines = model.call_args_list[0].args[1]["headlines"]
            self.assertEqual(len(summarizer_headlines), 1)
            self.assertEqual(summarizer_headlines[0]["publisher"], "Reuters")

        # Natural factual question routed to web search via Desk.command
        with TemporaryDirectory() as temp, patch("web_search.results", return_value=[HIT]) as web, patch("web_search.local_json") as model:
            model.side_effect = [
                {"search": True, "kind": "web", "query": "capybara habitat"},
                {"allowed": True},
                {"answer": "Capybaras live near water.", "source": 0},
                {"allowed": True},
            ]
            desk = Desk(Path(temp))
            ans = desk.command("Where do capybaras live?")
            self.assertIn("Capybaras live near water.", ans)
            web.assert_called_once_with("capybara habitat", True)
