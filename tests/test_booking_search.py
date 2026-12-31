"""Tests for movie, travel and shopping search. The web services and the browser are
stand-ins: nothing here goes online or opens a page."""
from datetime import date, timedelta
import os
import sys
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import booking_search as search
import movie_booking
import connectors
import device_control
from actions import ACTIONS, ActionError, Context, check_args
from connectors.search import CONNECTOR

SOON = date.today() + timedelta(days=20)
LATER = SOON + timedelta(days=3)

CHEAPER_DAYS = search._cheaper_days


def segment(leave, land):
    return {"departure_time_local": leave, "arrival_time_local": land}


def fare(amount, fare_id, stops=0, **extra):
    parts = [segment("2027-01-20T06:10:00", "2027-01-20T09:00:00")] * (stops + 1)
    return {"price": {"amount": amount, "currency": "INR", "status": "verified"}, "ignav_id": fare_id,
            "outbound": {"carrier": "IndiGo", "duration_minutes": 170, "segments": parts}, **extra}


class SearchCase(unittest.TestCase):
    def setUp(self):
        self.key = ""
        self.browser = MagicMock(return_value=True)
        self.web = MagicMock(side_effect=AssertionError("went online"))
        for p in (patch.object(device_control.webbrowser, "open", self.browser),
                  patch.object(requests, "request", self.web),
                  patch.object(search, "HOME_CITY", ""),
                  patch.object(search, "_fare_key", lambda: self.key)):
            p.start()
            self.addCleanup(p.stop)
        search._options.clear()
        movie_booking._booking.clear()

    def answer(self, *bodies, status=200):
        self.web.side_effect = [MagicMock(status_code=status, json=MagicMock(return_value=b)) for b in bodies]

    def ask(self, name, args, words=""):
        """Runs an action the way Wolfex does, and keeps the links it showed."""
        action = next(a for a in CONNECTOR.actions if a.name == name)
        self.context = Context(user_text=words)
        return action.run(check_args(action, args), self.context)

    def urls(self):
        return [link["url"] for link in self.context.links]


class WithoutKeys(SearchCase):
    def test_movies_show_links_and_do_not_go_online(self):
        reply = self.ask("search_movies", {"city": "Bangalore"}, "movies in Bangalore")
        self.assertIn("can't see showtimes", reply)
        self.browser.assert_not_called()
        self.assertEqual(self.urls()[:2], ["https://www.district.in/movies/bengaluru-movie-tickets",
                                           "https://in.bookmyshow.com/explore/movies-bengaluru"])

    def test_unknown_city_gets_the_front_page(self):
        self.ask("search_movies", {"city": "Karur"}, "")
        self.assertEqual(self.urls()[:2], ["https://www.district.in/movies/", "https://in.bookmyshow.com/"])

    def test_flight_link_has_route_and_date(self):
        self.ask("search_travel", {"kind": "flight", "from": "madras", "to": "Delhi", "people": 2},
                             f"flights madras to delhi on {SOON.isoformat()}")
        query = parse_qs(urlsplit(self.urls()[0]).query)["q"][0]
        self.assertEqual(query, f"Flights from MAA to DEL on {SOON.isoformat()} one way for 2 adults")

    def test_train_and_bus(self):
        for kind, page in (("train", "https://www.confirmtkt.com/trains/chennai-to-bengaluru-train-tickets"),
                           ("bus", "https://www.redbus.in/bus-tickets/chennai-to-bengaluru")):
            with self.subTest(kind):
                self.assertIn("Choose your date", self.ask("search_travel", {"kind": kind, "from": "chennai", "to": "bangalore"}, "chennai to bangalore"))
                self.assertEqual(self.urls()[0], page)

    def test_hotel_dates(self):
        self.ask("search_travel", {"kind": "hotel", "to": "ooty"}, f"hotels in ooty {SOON.isoformat()} to {LATER.isoformat()}")
        query = parse_qs(urlsplit(self.urls()[0]).query)
        self.assertEqual((query["checkin"], query["checkout"]), ([SOON.isoformat()], [LATER.isoformat()]))

    def test_shop_named_by_the_user_comes_first(self):
        self.ask("search_shopping", {"product": "earbuds & case", "max_price": 2000}, "buy earbuds & case on flipkart")
        self.browser.assert_called_once_with("https://www.flipkart.com/search?q=earbuds+%26+case+under+2000")

    def test_missing_details_are_asked_for(self):
        for name, args in (("search_movies", {}), ("search_shopping", {}),
                           ("search_travel", {"kind": "bus", "from": "Madras", "to": "chennai"})):
            with self.subTest(args), self.assertRaises(ActionError):
                self.ask(name, args)

    def test_home_city_fills_in(self):
        with patch.object(search, "HOME_CITY", "Chennai"):
            self.assertIn("Chennai to Delhi", self.ask("search_travel", {"kind": "train", "to": "delhi"}, ""))


class Dates(SearchCase):
    TODAY = date(2026, 12, 28)

    def test_forms(self):
        for text, expected in (("tomorrow", date(2026, 12, 29)), ("naalaiku", date(2026, 12, 29)), ("on 20 jan", date(2027, 1, 20)),
                               ("January 5th", date(2027, 1, 5)), ("05/01/2027", date(2027, 1, 5)),
                               ("20 january 2028", date(2028, 1, 20)), ("friday", date(2027, 1, 1)),
                               ("2027-02-03", date(2027, 2, 3))):
            with self.subTest(text):
                self.assertEqual(search.read_dates(text, self.TODAY), [expected])

    def test_bad_dates_are_refused(self):
        for text in ("31 february", "01/01/2026", "2026-13-01"):
            with self.subTest(text), self.assertRaises(ActionError):
                search.read_dates(text, self.TODAY)

    def test_another_request_does_not_set_the_return_date(self):
        words = f"flights chennai to delhi on {SOON.isoformat()} and remind me on {LATER.isoformat()} to pack"
        self.ask("search_travel", {"kind": "flight", "from": "chennai", "to": "delhi"}, words)
        self.assertIn("one+way", self.urls()[0])
        words = f"flights chennai to delhi on {SOON.isoformat()} and back on {LATER.isoformat()}"
        self.ask("search_travel", {"kind": "flight", "from": "chennai", "to": "delhi"}, words)
        self.assertIn(f"through+{LATER.isoformat()}", self.urls()[0])

    def test_no_date_named(self):
        reply = self.ask("search_travel", {"kind": "train", "from": "chennai", "to": "delhi"},
                                     "train from chennai to delhi")
        self.assertIn("Choose your date", reply)


class LiveFares(SearchCase):
    def setUp(self):
        super().setUp()
        self.key = "secret-key"
        nearby = patch.object(search, "_cheaper_days", return_value="")
        nearby.start()
        self.addCleanup(nearby.stop)
        self.trip = {"kind": "flight", "from": "chennai", "to": "delhi"}
        self.words = f"book flights chennai to delhi on {SOON.isoformat()}"

    def test_cheapest_first_and_nothing_opens_by_itself(self):
        self.answer({"itineraries": [fare(7200, "b", stops=1), fare(5450.4, "a")]})
        reply = self.ask("search_travel", self.trip, self.words)
        self.assertIn("1. ₹5,450, IndiGo: 06:10 to 09:00, non-stop, 2h 50m", reply)
        self.assertIn("2. ₹7,200, IndiGo: 06:10 to 09:00, 1 stop", reply)
        self.browser.assert_not_called()
        sent = self.web.call_args_list[0].kwargs["json"]
        self.assertEqual((sent["origin"], sent["destination"], sent["departure_date"], sent["market"]),
                         ("MAA", "DEL", SOON.isoformat(), "IN"))

    def test_a_cheaper_day_nearby_is_suggested(self):
        search._cheaper_days.side_effect = CHEAPER_DAYS
        prices = {SOON - timedelta(days=1): 6100, SOON: 5450, SOON + timedelta(days=1): 4900}

        def send(method, url, **request):
            amount = prices[date.fromisoformat(request["json"]["departure_date"])]
            return MagicMock(status_code=200, json=MagicMock(return_value={"itineraries": [fare(amount, "a")]}))
        self.web.side_effect = send
        reply = self.ask("search_travel", self.trip, self.words)
        self.assertIn(f"fly on {search._day(SOON + timedelta(days=1))} instead, it starts at ₹4,900", reply)
        prices[SOON + timedelta(days=1)] = 5450
        self.assertNotIn("Suggestion", self.ask("search_travel", self.trip, self.words))

    def test_open_uses_the_airlines_own_page(self):
        self.answer({"itineraries": [fare(5450, "a")]}, {"booking_options": [{"links": [
            {"provider_name": "Agent", "provider_type": "third_party", "url": "https://agent.example/x"},
            {"provider_name": "IndiGo", "provider_type": "airline", "url": "https://airline.example/x"}]}]})
        self.ask("search_travel", self.trip, self.words)
        self.assertIn("IndiGo's booking page", self.ask("search_open", {"number": 1}))
        self.browser.assert_called_once_with("https://airline.example/x")

    def test_unsafe_booking_link_is_not_opened(self):
        self.answer({"itineraries": [fare(5450, "a")]}, {"booking_options": [{"links": [
            {"provider_name": "X", "url": "file:///C:/Windows/system32/calc.exe"}]}]})
        self.ask("search_travel", self.trip, self.words)
        with self.assertRaises(ActionError):
            self.ask("search_open", {"number": 1})
        self.browser.assert_not_called()

    def test_failures_still_give_a_link_and_no_price_or_key(self):
        broken = {"itineraries": [{"price": {}}]}
        for body, status in (({}, 402), ({}, 401), ({}, 500), (broken, 200), ({"itineraries": []}, 200)):
            with self.subTest(status=status, body=body):
                self.answer(body, status=status)
                reply = self.ask("search_travel", self.trip, self.words)
                self.assertIn("Google Flights", reply)
                self.assertNotIn("₹", reply)
                self.assertNotIn("secret-key", reply)
        self.web.side_effect = requests.ConnectionError("https://x/?api_key=secret-key")
        self.assertNotIn("secret-key", self.ask("search_travel", self.trip, self.words))


class ClearPhrases(SearchCase):
    def test_understood_without_the_model(self):
        for text, expected in (
                ("Book movie tickets in Chennai tomorrow", ("search_movies", {"city": "chennai"})),
                ("book movie tickets for avengers in chennai", ("search_movies", {"city": "chennai", "film": "avengers"})),
                ("madurai la padam ticket venum", ("search_movies", {"city": "madurai"})),
                ("flights from chennai to delhi on 20 jan", ("search_travel", {"kind": "flight", "from": "chennai", "to": "delhi"})),
                ("chennai to bangalore train tickets", ("search_travel", {"kind": "train", "from": "chennai", "to": "bengaluru"})),
                ("chennai la irundhu delhi ku flight book pannu", ("search_travel", {"kind": "flight", "from": "chennai", "to": "delhi"})),
                ("hotels in ooty from 20 january to 22 january", ("search_travel", {"kind": "hotel", "to": "ooty"})),
                ("find wireless earbuds under 2,000 on amazon", ("search_shopping", {"product": "wireless earbuds", "max_price": 2000})),
                ("buy a phone under 15k", ("search_shopping", {"product": "phone", "max_price": 15000})),
                ("find the best price for iphone 17", ("search_shopping", {"product": "iphone 17"}))):
            with self.subTest(text):
                self.assertEqual(search.parse_request(text), expected)

    def test_everything_else_is_left_to_the_model(self):
        for text in ("I missed the train from chennai to delhi", "I like movies", "buy milk", "find my keys",
                     "buy me some time", "why are flights from chennai to delhi late", "open 2",
                     "remind me to book movie tickets in chennai", "book movie tickets in chennai and open notepad"):
            with self.subTest(text):
                self.assertIsNone(search.parse_request(text))

    def test_open_number_only_after_a_search(self):
        self.ask("search_shopping", {"product": "earbuds"}, "")
        for words in ("open 2", "Open the second one"):
            self.assertEqual(search.parse_request(words), ("search_open", {"number": 2}))
        self.assertIn("Amazon.in", self.ask("search_open", {"number": 2}))
        with self.assertRaises(ActionError):
            self.ask("search_open", {"number": 9})


class AsConnector(SearchCase):
    def test_loads_starts_off_and_has_nothing_that_books(self):
        with patch.object(connectors, "SETTINGS_FILE", "no-such-folder/connectors.json"), \
                patch.object(connectors, "_problems", {}):
            connectors.load()
            self.assertNotIn("search", connectors._problems)
        self.assertFalse(connectors.is_on("search"))
        self.assertNotIn("search_movies", ACTIONS)
        self.assertEqual({a.name for a in CONNECTOR.actions},
                         {"search_movies", "search_travel", "search_shopping", "search_open"})


if __name__ == "__main__":
    unittest.main()
