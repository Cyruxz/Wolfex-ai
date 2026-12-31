"""Travel requests without the AI model, plain model errors, and web searches without approval."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_combined
import test_connectors
from test_actions import FakeClient, tool_reply

import action_agent as agent
import ai_model
import booking_search
import connectors
import movie_booking
import travel_request
import web_lookup
from actions import ActionError, Context


def error(kind, code, message):
    made = kind(f"{code} {message}")
    made.code = code
    return made


Quota = type("ClientError", (Exception,), {"__module__": "google.genai.errors"})


class Reading(unittest.TestCase):
    def setUp(self):
        travel_request.forget()
        movie_booking._booking.clear()

    def test_ways_to_ask(self):
        for text, kind, start, to in (
                ("search flight to delhi", "flight", None, "delhi"),
                ("bus tickets chennai to madurai", "bus", "chennai", "madurai"),
                ("flights to dubai from chennai", "flight", "chennai", "dubai"),
                ("i want to go to madurai by bus", "bus", None, "madurai"),
                ("i need to book a train ticket", "train", None, None),
                ("search online for bus from chennai to bangalore and show the cheapest price", "bus", "chennai", "bengaluru"),
                ("chennai la irundhu madurai ku bus", "bus", "chennai", "madurai"),
                ("சென்னையில இருந்து மதுரைக்கு பஸ்", "bus", "chennai", "madurai"),
                ("சேலத்துக்கு பஸ் வேணும்", "bus", None, "salem"),
                ("ticket from chennai to madurai", None, "chennai", "madurai")):
            with self.subTest(text):
                name, args = booking_search.parse_request(text)
                self.assertEqual((name, args.get("kind"), args.get("from"), args.get("to")),
                                 ("search_travel", kind, start, to))

    def test_other_things_go_to_the_model(self):
        for text in ("why is my flight late", "i want to train my dog", "is the bus strike over", "how do planes fly",
                     "i missed the train from chennai to delhi", "what is a bus", "search for train songs",
                     "bus from chennai to madurai and remind me to pack", "remind me to catch the bus to madurai"):
            with self.subTest(text):
                self.assertIsNone(travel_request.read(text))


class Errors(unittest.TestCase):
    def test_gemini_search_falls_back_then_explains(self):
        quota = error(Quota, 429, "RESOURCE_EXHAUSTED {'error': {}}")
        with patch.object(ai_model, "provider", return_value="gemini"):
            with patch.object(web_lookup, "_ask_gemini", side_effect=[quota, ("Rain today.", [], True)]) as ask:
                self.assertEqual(web_lookup.web_search({"question": "news"}, Context()), "Rain today.")
                self.assertEqual(ask.call_args.args[0], web_lookup.FREE_SEARCH_MODEL)
            with patch.object(web_lookup, "_ask_gemini", side_effect=[quota, quota]):
                with self.assertRaises(ActionError) as shown:
                    web_lookup.web_search({"question": "news"}, Context())
        self.assertIn("billing", str(shown.exception))
        self.assertNotIn("RESOURCE", str(shown.exception))

    def test_no_raw_gemini_errors(self):
        for code in (400, 401, 404, 429, 500):
            self.assertNotIn("{", ai_model.explain(error(Quota, code, "BAD {'error': 1}")))


class Chat(test_combined.RealBrain, test_connectors.ConnectorCase):
    def setUp(self):
        super().setUp()
        travel_request.forget()
        movie_booking._booking.clear()
        connectors.set_on("search", True)

    def say(self, text, *replies):
        self.brain.local_client = FakeClient(*replies)     # with no replies, using the model fails
        self.brain.take_links()
        return self.brain.ask_halo(text)

    def test_asks_for_what_is_missing(self):
        self.assertIn("from and to", self.say("i need to book a bus ticket"))
        self.assertTrue(travel_request.is_asking())
        self.assertIn("to Madurai from", self.say("madurai"))
        self.assertIn("Chennai to Madurai", self.say("chennai"))
        self.assertIn("Choose", self.say("tomorrow"))
        self.assertIn("redbus.in/bus-tickets/chennai-to-madurai", self.brain.take_links()[0]["url"])
        self.assertFalse(travel_request.is_asking())

    def test_which_vehicle_and_cancel(self):
        self.assertIn("bus, train or flight", self.say("ticket from chennai to madurai"))
        self.assertIn("Trains from Chennai to Madurai", self.say("train"))
        self.say("book a flight")
        self.assertIn("stopped", self.say("cancel"))
        self.assertFalse(travel_request.is_asking())

    def test_says_when_it_is_turned_off(self):
        connectors.set_on("search", False)
        self.assertIn("turned off", self.say("bus from chennai to madurai"))

    def test_works_and_explains_without_credit(self):
        quota = error(Quota, 429, "RESOURCE_EXHAUSTED {'error': {}}")
        with patch.object(ai_model, "provider", return_value="gemini"), \
                patch.object(ai_model, "gemini_client", side_effect=quota) as client:
            self.assertIn("Trains from Chennai to Delhi", self.say("search train from chennai to delhi"))
            client.assert_not_called()
            reply = self.say("tell me a joke")
            self.assertIn("Gemini limit", reply)
            self.assertNotIn("RESOURCE", reply)
            client.assert_called_once()

    def test_example_city_is_dropped_not_the_whole_request(self):
        reply = self.say("yaar, delhi flights machi pls sollen", tool_reply(
            ("search_travel", {"kind": "flight", "to": "delhi", "from": "erode"})), tool_reply())
        self.assertIn("travelling to Delhi from", reply)

    def test_web_search_needs_no_approval(self):
        agent._outside["github"] = 5
        self.addCleanup(agent._outside.clear)
        with patch.object(web_lookup, "web_search"), patch.object(ai_model, "provider", return_value="local"):
            turn = agent.Turn(context=Context(user_text="what's up in India"), outside={"github"})
            self.assertFalse(agent._maybe_not_the_users_idea(
                turn, agent.ACTIONS["web_search"], {"question": "India news right now"}))
            self.assertTrue(agent._maybe_not_the_users_idea(turn, agent.ACTIONS["search_open"], {"number": 2}))


if __name__ == "__main__":
    unittest.main()
