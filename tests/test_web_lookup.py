"""Tests for web answers. Claude, Gemini and Wikipedia are stand-ins: nothing here goes online."""
import os
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import action_agent
import ai_model
import booking_search
import connectors
import web_lookup as web
from actions import ACTIONS, ActionError, Context
from connectors.search import CONNECTOR as SEARCH
from connectors.web import CONNECTOR as WEB


def said(text, *cited):
    return NS(type="text", text=text, citations=[
        NS(type="web_search_result_location", url=u, title=t) for t, u in cited] or None)


FOUND = NS(type="web_search_tool_result", content=[NS(type="web_search_result", url="https://nse.example/tcs")])
FAILED = NS(type="web_search_tool_result", content=NS(type="web_search_tool_result_error", error_code="unavailable"))
SEARCHING = NS(type="server_tool_use", name="web_search", input={})


def reply(*blocks, stop="end_turn"):
    return NS(content=list(blocks), stop_reason=stop)


class WebCase(unittest.TestCase):
    provider = "claude"

    def setUp(self):
        self.claude = MagicMock()
        self.wiki = MagicMock(side_effect=AssertionError("went online"))
        for p in (patch.object(ai_model, "provider", lambda: self.provider),
                  patch.object(ai_model, "ask_claude", self.claude),
                  patch.object(requests, "get", self.wiki)):
            p.start()
            self.addCleanup(p.stop)

    def ask(self, question, words=None):
        self.context = Context(user_text=words or question)
        return web.web_search({"question": question}, self.context)

    def links(self):
        return [link["url"] for link in self.context.links]


class WithClaude(WebCase):
    def test_answer_has_its_sources_and_leaves_out_the_thinking_aloud(self):
        self.claude.return_value = reply(said("Let me search."), SEARCHING, FOUND, said("TCS is at "),
                                         said("₹3,210", ("NSE", "https://nse.example/tcs")), said("."))
        self.assertEqual(self.ask("TCS share price"), "TCS is at ₹3,210.")
        self.assertEqual(self.links(), [])
        for words in ("show the sources", "Where did you get that?"):
            self.assertEqual(web.parse_request(words), ("web_sources", {}))
        web.show_sources({}, self.context)
        self.assertEqual(self.links(), ["https://nse.example/tcs"])

    def test_web_addresses_are_taken_out_of_the_answer(self):
        self.claude.return_value = reply(FOUND, said("A [fund](https://a.example/x) pools money (https://b.example)."))
        self.assertEqual(self.ask("mutual fund meaning"), "A fund pools money.")

    def test_a_paused_search_is_continued(self):
        self.claude.side_effect = [reply(SEARCHING, FOUND, stop="pause_turn"), reply(said("Done looking."))]
        self.assertEqual(self.ask("q"), "Done looking.")
        self.assertEqual([m["role"] for m in self.claude.call_args.args[1]], ["user", "assistant"])

    def test_a_plan_gets_suggestions_with_links(self):
        self.claude.return_value = reply(FOUND, said("Three options.", ("Funds", "https://funds.example")))
        self.context = Context(user_text="I want to invest 5000 a month")
        web.web_search({"question": "ways to invest", "purpose": "suggest"}, self.context)
        self.assertIn("never promise a return", self.claude.call_args.args[0])
        self.assertEqual(self.links(), ["https://funds.example"])
        self.ask("mutual fund meaning")
        self.assertNotIn("never promise a return", self.claude.call_args.args[0])

    def test_says_so_when_nothing_was_found_live(self):
        for blocks in ((said("Probably 5."),), (SEARCHING, FAILED, said("Probably 5."))):
            with self.subTest(len(blocks)):
                self.claude.return_value = reply(*blocks)
                self.assertIn("general knowledge", self.ask("q"))

    def test_a_failure_gives_no_answer_no_links_and_no_old_sources(self):
        for problem in (RuntimeError("no internet"), [reply(stop="refusal")], [reply(SEARCHING, stop="pause_turn")] * 3):
            with self.subTest(problem), self.assertRaises(ActionError):
                self.claude.side_effect = problem
                web._sources[:] = [("Old", "https://old.example")]
                self.ask("q")
            self.assertEqual(self.links(), [])
            self.assertIsNone(web.parse_request("show the sources"))

    def test_the_search_sees_no_actions_and_no_history(self):
        self.claude.return_value = reply(FOUND, said("ok"))
        self.ask("Infosys share price", "avanga share price enna?")
        messages, tools = self.claude.call_args.args[1], self.claude.call_args.kwargs["tools"]
        self.assertEqual([t["name"] for t in tools], ["web_search"])
        self.assertIn("avanga share price enna?", messages[0]["content"])
        self.assertIn("Infosys share price", messages[0]["content"])


class OnThisPC(WebCase):
    provider = "local"

    def pages(self, *pages):
        self.wiki.side_effect = None
        self.wiki.return_value = MagicMock(json=MagicMock(return_value={"query": {"pages": list(pages)}}))

    def test_wikipedia_best_match_first(self):
        self.pages({"index": 2, "title": "Other", "extract": "No.", "fullurl": "https://en.wikipedia.org/wiki/O"},
                   {"index": 1, "title": "Chola", "extract": "A dynasty.", "fullurl": "https://en.wikipedia.org/wiki/C"})
        self.assertIn("A dynasty.", self.ask("tell me about the chola dynasty"))
        self.assertEqual(self.links(), [])
        self.assertEqual(web._sources, [("Chola - Wikipedia", "https://en.wikipedia.org/wiki/C")])
        self.assertEqual(self.wiki.call_args.kwargs["params"]["gsrsearch"], "chola dynasty")

    def test_tamil_uses_tamil_wikipedia(self):
        self.pages({"index": 1, "title": "சோழர்", "extract": "ஒரு வம்சம்.", "fullurl": "https://ta.wikipedia.org/wiki/x"})
        self.ask("விக்கிபீடியாவில் சோழர் பற்றி பாரு")
        self.assertIn("//ta.wikipedia.org", self.wiki.call_args.args[0])
        self.assertEqual(self.wiki.call_args.kwargs["params"]["gsrsearch"], "சோழர்")

    def test_live_things_are_never_guessed(self):
        for words in ("tcs share price", "today news", "டிசிஎஸ் பங்கு விலை"):
            with self.subTest(words):
                self.assertIn("won't guess", self.ask(words))
                self.assertEqual(self.links(), [])

    def test_your_own_words_are_searched_unless_they_lean_on_the_chat(self):
        page = {"index": 1, "title": "Zoho", "extract": "A company.", "fullurl": "https://en.wikipedia.org/wiki/Z"}
        self.pages(page)
        self.ask("who founded zoho", "who is the ceo of zoho")
        self.assertEqual(self.wiki.call_args.kwargs["params"]["gsrsearch"], "ceo zoho")
        self.ask("zoho founder", "who started it")
        self.assertEqual(self.wiki.call_args.kwargs["params"]["gsrsearch"], "zoho founder")

    def test_nothing_found_or_offline(self):
        self.pages()
        with self.assertRaises(ActionError):
            self.ask("zzzz")
        self.wiki.side_effect = requests.ConnectionError()
        with self.assertRaises(ActionError):
            self.ask("chola")


class NotShopping(WebCase):
    def test_questions_no_longer_become_shopping(self):
        for text in ("show me the price of tcs stock", "search for reliance share price online",
                     "find the best price for infosys shares", "get the price of tata motors",
                     "search for the film leo on wikipedia", "search elon musk online",
                     "search gold rate under 10000", "find tcs shares under 4000"):
            with self.subTest(text):
                self.assertIsNone(booking_search.parse_request(text))

    def test_shopping_and_tickets_still_work(self):
        for text, name in (("find earbuds under 2000", "search_shopping"), ("buy a mixer online", "search_shopping"),
                           ("find the best price for iphone 17", "search_shopping"),
                           ("search shoes on flipkart", "search_shopping"),
                           ("book movie tickets in chennai", "search_movies"),
                           ("trains from chennai to delhi", "search_travel")):
            with self.subTest(text):
                self.assertEqual(booking_search.parse_request(text)[0], name)
                self.assertIsNone(web.parse_request(text))

    def test_clear_questions_go_straight_to_the_web(self):
        for text in ("TCS share price enna?", "show me the price of tcs stock price", "nifty innaiku epdi irukku",
                     "wikipedia la chola dynasty pathi paaru", "latest news in chennai",
                     "mutual fund meaning enna", "what does IPO mean?",
                     "மியூச்சுவல் ஃபண்ட் மீனிங் என்ன", "விக்கிபீடியால சோழர் பத்தி பாரு", "இன்னைக்கு ஸ்டாக் மார்க்கெட் எப்படி இருக்கு"):
            with self.subTest(text):
                self.assertEqual(web.parse_request(text), ("web_search", {"question": text}))

    def test_a_plan_to_invest_asks_for_suggestions(self):
        for text in ("I want to invest 5000 a month", "naan maasam 5000 invest pannanum nu iruken",
                     "நான் இன்வெஸ்ட் பண்ணலாம்னு இருக்கேன்", "where can I invest 10000"):
            with self.subTest(text):
                self.assertEqual(web.parse_request(text)[1].get("purpose"), "suggest")
        for text in ("remind me that I want to invest on friday", "Zoho invested in robots"):
            with self.subTest(text):
                self.assertIsNone(web.parse_request(text))

    def test_the_rest_is_left_to_the_model(self):
        for text in ("what about their share price?", "avanga share price enna", "remind me to check nifty at 5 pm",
                     "check nifty and open notepad", "create a file about the stock market", "open wikipedia",
                     "I bought stocks today", "hello", "what do you mean", "what does that mean", "அந்த கம்பெனி பங்கு விலை என்ன", "share this file"):
            with self.subTest(text):
                self.assertIsNone(web.parse_request(text))

    def test_a_model_that_picks_shopping_for_shares_is_corrected(self):
        self.claude.return_value = reply(FOUND, said("TCS is at ₹3,210."))
        shopping = next(a for a in SEARCH.actions if a.name == "search_shopping")
        with patch.object(connectors, "_on", {"web", "search"}):
            context = Context(user_text="avanga share price paaru")
            self.assertEqual(shopping.run({"product": "tcs share"}, context), "TCS is at ₹3,210.")


class InTheAgent(WebCase):
    def test_done_is_not_shown(self):
        action = next(iter(WEB.actions))
        chat = NS(asked=0, add_results=lambda results: None)
        answers = iter([("", [action_agent.Call("web_search", {"question": "tcs"}, "1")]), ("DONE.", [])])
        chat.ask = lambda: next(answers)
        self.claude.return_value = reply(FOUND, said("TCS is at ₹3,210."))
        with patch.dict(ACTIONS, {"web_search": action}), patch.object(action_agent, "_outside", {}):
            self.assertEqual(action_agent.start(chat, Context(user_text="tcs")), "TCS is at ₹3,210.")

    def test_starts_on_and_can_be_turned_off(self):
        with patch.dict(ACTIONS), patch.object(connectors, "_on", set()), \
                patch.object(connectors, "_connectors", {}):
            for saved, on in (({}, True), ({"web": {"on": False}}, False)):
                with self.subTest(saved), patch.object(connectors, "_read_settings", lambda: saved):
                    connectors._on.clear()
                    connectors.load()
                    self.assertEqual(connectors.is_on("web"), on)
                    self.assertFalse(connectors.is_on("search"))


if __name__ == "__main__":
    unittest.main()
