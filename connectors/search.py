"""
Wolfex Assistant - Movies, travel and shopping connector
The searches themselves are in booking_search.py. Wolfex only finds and opens pages:
you choose and pay on the site, so there is no action here that books or buys.
"""

import booking_search as search
from actions import Action
from connectors import Connector, SignIn


def _text(description):
    return {"type": "string", "description": description}


CONNECTOR = Connector(
    id="search",
    name="Movies, travel and shopping",
    description="Plan a movie booking step by step, find flights, trains, buses, hotels and products, and open the "
                "booking or shop page. You choose and pay there. It works without the flight price key.",
    actions=(
        Action("search_movies", "Find or book cinema tickets. It asks the user for missing details itself, so call it "
               "straight away, and again with each answer they give.", search.search_movies,
               {"city": _text("City, as the user said it"), "film": _text("Film name, only if the user gave one"),
                "place": _text("Theatre or area, only if the user gave one"),
                "time": _text("Time of day, only if the user gave one"),
                "tickets": _text("Number of tickets, only if the user said so"),
                "seats": _text("Where they like to sit, only if the user said so")},
               optional=("city", "film", "place", "time", "tickets", "seats"), outside=True, harmless=True),
        Action("search_travel", "Find flights, trains, buses or hotels. It asks the user for "
               "missing details itself, so call it straight away and never fill in a place they didn't name.", search.search_travel,
               {"kind": {"type": "string", "enum": ["flight", "train", "bus", "hotel"]},
                "to": _text("Destination city, or the hotel's city, only if the user gave one"),
                "from": _text("Starting city, only if the user gave one"),
                "people": {"type": "integer", "description": "Number of people, only if the user said so"}},
               optional=("kind", "to", "from", "people"), outside=True, harmless=True),
        Action("search_shopping", "Find a product to buy in online shops. Only for things sold in a shop. Never for "
               "company shares, markets, news, people or facts.", search.search_shopping,
               {"product": _text("The product, in the user's words"),
                "max_price": {"type": "integer", "description": "Highest price in rupees, only if the user gave one"}},
               optional=("max_price",), outside=True, harmless=True),
        Action("search_open", "Open one numbered result of the last movie, travel or shopping search.",
               lambda args, context: search.open_option(args["number"], context),
               {"number": {"type": "integer", "description": "Number in the list of results"}}),
    ),
    examples='"madurai la enna padam odudhu?" -> search_movies(city=madurai)\n'
             '"I need a train to salem from erode" -> search_travel(kind=train, to=salem, from=erode)\n'
             '"find me a cheap mixer" -> search_shopping(product=mixer)',
    sign_in=SignIn(
        label="Flight price key (optional)",
        help="Shows live flight prices in the chat. Make a free Ignav account and copy its API key: "
             "1,000 free searches, no card needed. Everything else here works without it.",
        url="https://ignav.com/",
        check=search.check_ignav_key),
    match=search.parse_request)
