"""Tests for the guided movie booking. The browser and the web search are stand-ins."""
from datetime import date, timedelta
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import booking_search as search
import connectors
import device_control
import movie_booking
import web_lookup
from actions import ActionError, Context, asked_from_phone, check_args
from connectors.search import CONNECTOR

TOMORROW = search._day(date.today() + timedelta(days=1))
MOVIES = next(a for a in CONNECTOR.actions if a.name == "search_movies")
FILMS = "1. **Leo Two**: Tamil, liked by critics\n2. Coolie Again (Tamil): fun\n3. Third Film - Hindi, slow"


class BookingCase(unittest.TestCase):
    def setUp(self):
        self.browser = MagicMock(return_value=True)
        self.lookup = MagicMock(return_value=FILMS)
        self.on = {"search", "web"}
        for p in (patch.object(device_control.webbrowser, "open", self.browser),
                  patch.object(web_lookup, "web_search", self.lookup),
                  patch.object(web_lookup.ai_model, "provider", lambda: "claude"),
                  patch.object(search, "HOME_CITY", ""), patch.object(connectors, "_on", self.on)):
            p.start()
            self.addCleanup(p.stop)
        movie_booking._booking.clear()
        search._options.clear()

    def say(self, text):
        """Returns None if the message would go to the AI model."""
        found = search.parse_request(text)
        if not found or found[0] != "search_movies":
            return None
        return self.model(text, **found[1])

    def model(self, text, **args):
        self.context = Context(user_text=text)
        return MOVIES.run(check_args(MOVIES, args), self.context)

    def talk(self, *lines):
        for line in lines:
            reply = self.say(line)
        return reply


class Conversation(BookingCase):
    def test_asks_for_each_detail_then_gives_the_plan(self):
        for line, asks in (("book a movie ticket", "Which movie"), ("Jailer 2", "Which city"),
                           ("chennai", "theatre or area in Chennai"), ("PVR Central", "Which day"),
                           ("tomorrow evening", "How many tickets"), ("2", "Where do you like to sit")):
            with self.subTest(line):
                self.assertIn(asks, self.say(line))
                self.browser.assert_not_called()
        reply = self.say("back row")
        for part in ("Movie: Jailer 2", "Where: PVR Central, Chennai", f"When: {TOMORROW}, evening", "Tickets: 2",
                     "Seats: back row", "nothing is booked yet"):
            self.assertIn(part, reply)
        self.browser.assert_called_once_with("https://www.district.in/movies/chennai-movie-tickets")
        self.assertEqual([link["title"] for link in self.context.links],
                         ["1. District", "2. BookMyShow", "3. Google showtimes"])

    def test_several_details_at_once(self):
        reply = self.say("book movie tickets for Leo at PVR Central Chennai tomorrow evening for 2 people")
        self.assertIn("Where do you like to sit", reply)
        self.assertIn("Where: Pvr Central, Chennai", self.say("aisle"))

    def test_tamil_and_tanglish(self):
        for lines in (("padam ticket book pannu", "ஜெயிலர் 2", "சென்னை", "any", "நாளைக்கு சாயங்காலம்", "ரெண்டு பேர்", "பின்னாடி"),
                      ("book a movie ticket", "ஜெயிலர் 2", "chennai, any", "naalaiku saayangaalam", "rendu peru, pinnadi")):
            movie_booking._booking.clear()
            reply = self.talk(*lines)
            for part in ("ஜெயிலர் 2", "Where: Chennai", f"{TOMORROW}, evening", "Tickets: 2", "back row"):
                self.assertIn(part, reply)

    def test_corrections_do_not_open_the_page_again(self):
        self.talk("book a movie ticket", "Leo", "chennai, any", "tomorrow night", "2, middle")
        self.browser.reset_mock()
        self.assertIn("Tickets: 3", self.say("make it 3 tickets"))
        self.assertIn("morning", self.say("change the time to morning"))
        self.assertIn("Movie: Coolie", self.say("change the movie to coolie"))
        self.assertIn("Which theatre", self.say("change the city to madurai"))
        self.browser.assert_not_called()

    def test_bad_answers_are_asked_again(self):
        self.talk("book a movie ticket", "Leo", "chennai, any")
        with self.assertRaises(ActionError):
            self.say("31 february")
        self.assertIn("How many", self.say("tomorrow 7 pm"))
        with self.assertRaises(ActionError):
            self.say("20")
        self.assertIn("sit", self.say("me and my wife"))

    def test_cancel_and_a_new_start(self):
        self.say("book a movie ticket")
        self.assertIn("Nothing was booked", self.say("cancel"))
        self.assertIsNone(self.say("2"))
        self.talk("book a movie ticket", "Leo")
        self.assertIn("Which movie", self.say("book a movie ticket"))

    def test_forgotten_after_a_while(self):
        self.say("book a movie ticket")
        self.assertTrue(movie_booking.is_asking())
        movie_booking._booking["until"] = 0
        self.assertFalse(movie_booking.is_asking())
        self.assertIsNone(self.say("Leo"))

    def test_other_requests_are_left_alone(self):
        self.say("book a movie ticket")
        for text in ("open notepad", "what is the weather?", "how are you", "remind me to call mom", "ok"):
            with self.subTest(text):
                self.assertIsNone(self.say(text))
        self.assertIn("Which city", self.say("Leo"))

    def test_on_a_phone_nothing_opens_on_the_pc(self):
        asked_from_phone.set(True)
        self.addCleanup(asked_from_phone.set, False)
        self.assertIn("Tap OPEN", self.talk("book a movie ticket", "Leo", "chennai, any", "tomorrow night", "2 back row"))
        self.browser.assert_not_called()


class Suggestions(BookingCase):
    def test_pick_a_film_by_number(self):
        self.say("book a movie ticket")
        self.assertIn("Coolie Again", self.say("suggest tamil movies"))
        self.assertIn("Tamil", self.lookup.call_args.args[0]["question"].title())
        self.assertIn("Which city", self.say("the second one"))
        self.assertEqual(movie_booking._booking["film"], "Coolie Again (Tamil)")

    def test_without_a_web_model_it_links_to_the_listing(self):
        self.on.discard("web")
        self.say("book movie tickets in chennai")
        self.assertIn("can't look that up", self.say("suggest"))
        self.assertEqual(self.context.links[0]["site"], "www.district.in")
        self.lookup.assert_not_called()

    def test_seat_suggestion_is_taken(self):
        reply = self.talk("book a movie ticket", "Leo", "chennai, any", "tomorrow night", "2", "suggest")
        self.assertIn(f"Seats: {movie_booking.SEAT_TIP}", reply)


class ThroughTheModel(BookingCase):
    def test_model_fills_in_what_the_words_do_not_say(self):
        self.model("I'd like to book Leo with my two sisters tomorrow night", film="Leo", tickets=3)
        self.assertEqual((movie_booking._booking["film"], movie_booking._booking["tickets"]), ("Leo", 3))
        self.assertIn("Which theatre", self.model("somewhere in my home town madurai", city="Madurai"))

    def test_empty_values_from_a_small_model_are_asked_for(self):
        reply = self.model("I want to book tickets for Jailer 2 in chennai", film="Jailer 2", city="chennai",
                           place="cinema", time="n/a", tickets="n/a", seats="n/a")
        self.assertIn("Which theatre", reply)
        self.assertEqual({k for k in ("time", "tickets", "seats") if movie_booking._booking.get(k)}, set())

    def test_looking_at_what_is_on_is_not_a_booking(self):
        self.assertIn("Movie tickets for films in Madurai", self.model("any movies in madurai?", city="madurai"))
        self.assertFalse(movie_booking._booking)


if __name__ == "__main__":
    unittest.main()
