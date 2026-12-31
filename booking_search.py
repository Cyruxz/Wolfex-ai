"""
Wolfex Assistant - Movie, travel and shopping search
Builds search links for booking and shop sites. Flight prices can also be shown in the
chat, with an optional key for Ignav (1,000 free searches, then paid).

Showtimes, trains, buses, hotels and shop prices have no open service for personal use, so
Wolfex sends you to the site's own search page and says so. It never guesses a price.

Wolfex never books or pays. You finish on the site itself, so nothing here handles
card details, passenger details or your accounts there.

Turned on in the Connectors panel: see connectors/search.py.
"""

import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from urllib.parse import quote, quote_plus, urlencode, urlsplit

import requests

import connectors
import device_control
import reminders
import web_lookup
from actions import ActionError, asked_from_phone

TIMEOUT = 25
MAX_SHOWN = 5
HOME_CITY = os.environ.get("WOLFEX_HOME_CITY", "").strip()   # used when you don't name a city

# Other names -> the name booking sites use.
CITY_NAMES = {
    "bangalore": "bengaluru", "blr": "bengaluru", "madras": "chennai", "bombay": "mumbai",
    "calcutta": "kolkata", "new delhi": "delhi", "cochin": "kochi", "trichy": "tiruchirappalli",
    "kovai": "coimbatore", "pondy": "puducherry", "pondicherry": "puducherry",
    "trivandrum": "thiruvananthapuram", "vizag": "visakhapatnam", "nellai": "tirunelveli",
    "mysore": "mysuru", "mangalore": "mangaluru", "calicut": "kozhikode", "baroda": "vadodara",
    "tuticorin": "thoothukudi", "tanjore": "thanjavur",
}
AIRPORTS = {
    "chennai": "MAA", "bengaluru": "BLR", "mumbai": "BOM", "delhi": "DEL", "hyderabad": "HYD",
    "kolkata": "CCU", "kochi": "COK", "coimbatore": "CJB", "madurai": "IXM",
    "tiruchirappalli": "TRZ", "thiruvananthapuram": "TRV", "kozhikode": "CCJ", "pune": "PNQ",
    "ahmedabad": "AMD", "jaipur": "JAI", "lucknow": "LKO", "visakhapatnam": "VTZ",
    "mangaluru": "IXE", "thoothukudi": "TCR", "salem": "SXV", "puducherry": "PNY",
    "tirupati": "TIR", "vijayawada": "VGA", "bhubaneswar": "BBI", "guwahati": "GAU",
    "patna": "PAT", "varanasi": "VNS", "srinagar": "SXR", "amritsar": "ATQ",
    "chandigarh": "IXC", "indore": "IDR", "nagpur": "NAG", "dubai": "DXB", "singapore": "SIN",
    "colombo": "CMB", "kuala lumpur": "KUL", "bangkok": "BKK",
}
# BookMyShow puts the whole Delhi area under one name.
BOOKMYSHOW_CITIES = {"delhi": "national-capital-region-ncr"}
BOOKMYSHOW_KNOWN = {"chennai", "bengaluru", "mumbai", "delhi", "hyderabad", "kolkata", "kochi",
                    "coimbatore", "madurai", "pune", "ahmedabad", "chandigarh"}
DISTRICT_KNOWN = {"chennai", "bengaluru", "madurai"}     # city pages checked to exist
LANGUAGES = ("tamil", "telugu", "hindi", "malayalam", "kannada", "english", "bengali", "marathi",
             "korean", "japanese")


@dataclass
class Option:
    label: str                 # e.g. "BookMyShow"
    url: str = ""
    detail: str = ""
    fare_id: str = ""          # Ignav fare whose booking page is looked up when opened
    amount: float = 0          # the fare as a number, to compare days
    currency: str = ""


_lock = threading.Lock()
_options = []                  # what "open 2" refers to


def _fare_key():
    """The Ignav key pasted into the Connectors panel, or "" if there is none."""
    return connectors.secret("search") if connectors.account("search") else ""


def _own_words(user_text, place):
    """The part of a combined request that is about this search, so that the day in
    "... and remind me tomorrow to pack" isn't taken for a return date."""
    pieces = re.split(r"\s*(?:,|\band\b|\bthen\b)\s*", user_text, flags=re.I)
    names = [place] + [other for other, name in CITY_NAMES.items() if name == place]
    for i, piece in enumerate(pieces):
        if any(re.search(rf"\b{re.escape(n)}\b", piece, re.I) for n in names if n):
            more = [p for p in pieces[i + 1:] if re.match(r"(?:back|return|coming back|come back|check)", p, re.I)]
            return " , ".join([piece] + more)
    return user_text


def _offer(intro, options, words, context, notes=()):
    """Numbers the options, remembers them for "open 2", shows their links as cards, and
    opens the first site if you asked to book."""
    with _lock:
        _options[:] = options
    lines = [intro]
    for i, option in enumerate(options, 1):
        lines.append(f"{i}. {option.label}" + (f": {option.detail}" if option.detail else ""))
        if option.url:
            context.add_link(f"{i}. {option.label}", option.url, option.detail)
    lines += [n for n in notes if n]
    if asked_from_phone.get():
        lines.append("Tap OPEN on one of them. You choose and pay there." if any(o.url for o in options)
                     else 'Say "open 1" (or another number) to get its page. You choose and pay there.')
    elif re.search(r"\b(?:book|buy|order)\b", words, re.I) and not any(o.fare_id for o in options):
        opened = device_control.open_website(options[0].url)
        lines.append(f"Opening {options[0].label} on this PC. You choose and pay there; nothing is booked yet."
                     if opened.startswith("Opening") else opened)
    else:
        lines.append('Say "open 1" (or another number) to go to that page. You choose and pay there.')
    return "\n".join(lines)


def open_option(number, context):
    with _lock:
        options = list(_options)
    if not options:
        raise ActionError("There are no search results to open. Search for something first.")
    if not 1 <= number <= len(options):
        raise ActionError(f"I only have results 1 to {len(options)}.")
    option = options[number - 1]
    url, label = option.url, option.label
    if option.fare_id:
        label, url = _fare_page(option.fare_id)
    if urlsplit(url).scheme != "https":
        raise ActionError("That result has no page I can open.")
    if asked_from_phone.get():
        context.add_link(label, url, option.detail)
        return "Tap OPEN to go there. Check the price on the site. You choose and pay there; nothing is booked yet."
    opened = device_control.open_website(url)
    if not opened.startswith("Opening"):
        raise ActionError(opened)
    return f"Opening {label}. Check the price there. You choose and pay on the site; nothing is booked yet."


# ---------------------------------------------------------------- understanding the request

def city_name(text):
    """"Bangalore city" -> "bengaluru"."""
    text = re.sub(r"[^\w\s-]", " ", text or "").lower()
    text = " ".join(re.sub(r"\b(?:city|airport|station)\b", " ", text).split())
    return CITY_NAMES.get(text, text)


def _slug(city):
    return re.sub(r"[^a-z0-9]+", "-", city.lower()).strip("-")


def _day(d):
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B %Y')}"


DATE_PATTERN = (r"\b(\d{4})-(\d{2})-(\d{2})\b|\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})\b|"
                rf"\b{reminders._DAY}\b(?:,?\s+(20\d\d)\b)?")


def read_dates(text, today=None):
    """Every day named in the text, in order. Raises ActionError for past or impossible ones."""
    today = today or date.today()
    now = datetime(today.year, today.month, today.day)
    found = []
    text = re.sub(r"\bnaa?lai(?:k+u)?\b", "tomorrow", text or "", flags=re.I)      # Tanglish
    text = re.sub(r"\binn(?:ai|i)k+u\b", "today", text, flags=re.I)
    for m in re.finditer(DATE_PATTERN, text, re.I):
        try:
            if m.group(1):
                day = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            elif m.group(4):       # Indian order: day, month, year
                year = int(m.group(6))
                day = date(year + 2000 if year < 100 else year, int(m.group(5)), int(m.group(4)))
            else:
                day, _, kind = reminders._read_day(m.group(0).lower(), now)
                if day is None:
                    continue
                if m.group(7):
                    day = day.replace(year=int(m.group(7)))
                elif kind == "month" and day < today:
                    day = day.replace(year=day.year + 1)
        except ValueError:
            raise ActionError(f"\"{m.group(0)}\" isn't a date I can use. Which day do you mean?") from None
        if day < today:
            raise ActionError(f"{_day(day)} has already passed. Which day do you mean?")
        found.append(day)
    return found


# ---------------------------------------------------------------- movies

def ticket_sites(city, query=""):
    """The pages that sell cinema tickets, for a city if one is given."""
    if city in DISTRICT_KNOWN:
        options = [Option("District", f"https://www.district.in/movies/{city}-movie-tickets")]
    else:
        options = [Option("District", "https://www.district.in/movies/", "choose your city there")]
    if city in BOOKMYSHOW_KNOWN:
        slug = BOOKMYSHOW_CITIES.get(city, _slug(city))
        options.append(Option("BookMyShow", f"https://in.bookmyshow.com/explore/movies-{slug}"))
    else:
        options.append(Option("BookMyShow", "https://in.bookmyshow.com/", "choose your city there"))
    if query:
        options.append(Option("Google showtimes", "https://www.google.com/search?" + urlencode({"q": " ".join(query.split())})))
    return options


def search_movies(args, context):
    import movie_booking
    if movie_booking.wants(context.user_text, args):
        return movie_booking.step(args, context)
    city = city_name(args.get("city")) or city_name(HOME_CITY)
    film = re.sub(r"\b(?:movies?|films?|padam|tickets?|any|good)\b", "", args.get("film", ""), flags=re.I).strip()
    language = next((w for w in LANGUAGES if re.search(rf"\b{w}\b", context.user_text, re.I)), "")
    if not city:
        raise ActionError("Which city do you want to watch it in?")
    words = _own_words(context.user_text, city)
    query = f"{film or (language + ' movies').strip()} {city} showtimes"
    options = ticket_sites(city, query)
    days = read_dates(words)
    notes = [f"Choose {_day(days[0])} there." if days else "",
             "I can't see showtimes, seats or ticket prices myself. The sites above show them."]
    return _offer(f"Movie tickets for {film or 'films'} in {city.title()}:", options, words, context, notes)


# ---------------------------------------------------------------- travel

def search_travel(args, context):
    import travel_request as trips
    more = trips.answer(context.user_text)
    if more and more.get("stop"):
        trips.forget()
        return "Okay, I've stopped. Nothing was booked."
    kind = args.get("kind")
    to = trips.place(args.get("to"))
    people = max(1, min(9, args.get("people") or 1))
    if kind == "hotel":
        if not to:
            raise ActionError("Which city do you need the hotel in?")
        words = _own_words(context.user_text, to)
        return _hotels(to, read_dates(words), people, words, context)
    start = trips.place(args.get("from")) or city_name(HOME_CITY)
    continued = more is not None
    said = trips.words_so_far(context.user_text) if continued else trips.english(context.user_text)
    trip = {"kind": kind, "from": start, "to": to, "people": args.get("people")}
    if not to:
        return trips.ask(f"Where do you want to go from {start.title()}?" if start else
                         "Where are you travelling from and to? For example \"Chennai to Madurai tomorrow\".",
                         "place", trip, said)
    if not start:
        return trips.ask(f"Where are you travelling to {to.title()} from?", "place", trip, said)
    if not kind:
        return trips.ask("Do you want to go by bus, train or flight?", "kind", trip, said)
    trips.forget()
    words = said if continued else _own_words(said, to)
    days = read_dates(words)
    if start == to:
        raise ActionError("The start and the destination are the same. Where are you travelling from and to?")
    if len(days) > 1 and days[1] < days[0]:
        raise ActionError("The return date is before the departure date. Which days do you mean?")
    if not days:       # a date said next completes this same trip
        trips.ask("", "day", trip, said)
    route = f"{start.title()} to {to.title()}"
    choose = f"Choose {_day(days[0])} there." if days else "Choose your date there."
    if kind == "train":
        return _offer(f"Trains from {route}:", [
            Option("ConfirmTkt", f"https://www.confirmtkt.com/trains/{_slug(start)}-to-{_slug(to)}-train-tickets",
                   "times and availability for this route"),
            Option("IRCTC", "https://www.irctc.co.in/nget/train-search", "the official site; enter the route there"),
        ], words, context, [choose, "I can't see seats or fares myself. The sites above show them."])
    if kind == "bus":
        return _offer(f"Buses from {route}:", [
            Option("redBus", f"https://www.redbus.in/bus-tickets/{_slug(start)}-to-{_slug(to)}"),
        ], words, context, [choose, "I can't see seats or fares myself. redBus shows them."])
    return _flights(start, to, days, people, route, words, context)


def _google_flights(start, to, days, people):
    words = f"Flights from {AIRPORTS.get(start, start)} to {AIRPORTS.get(to, to)}"
    if days:
        words += f" on {days[0].isoformat()}"
        words += f" through {days[1].isoformat()}" if len(days) > 1 else " one way"
    if people > 1:
        words += f" for {people} adults"
    return Option("Google Flights", "https://www.google.com/travel/flights?" + urlencode({"q": words, "curr": "INR", "gl": "IN"}),
                  "compares airlines")


def _flights(start, to, days, people, route, words, context):
    site = _google_flights(start, to, days, people)
    key = _fare_key()
    when = f" on {_day(days[0])}" if days else ""
    when += f", back on {_day(days[1])}" if len(days) > 1 else ""
    intro = f"Flights from {route}{when}" + (f", {people} people" if people > 1 else "")
    if not key:
        return _offer(intro + ":", [site], words, context, [
            "" if days else "Choose your date there.",
            "I can't see live fares without a flight price key (see CONNECTORS at the top), so Google Flights will show them."])
    if not days:
        return _offer(intro + ":", [site], words, context, ["Tell me the date and I'll look up live fares."])
    try:
        fares = _live_fares(key, start, to, days, people)
    except ActionError as error:
        return _offer(intro + ":", [site], words, context, [f"I couldn't get live fares: {error}"])
    if not fares:
        return _offer(intro + ":", [site], words, context, ["I found no fares for that day."])
    return _offer(f"{intro}, cheapest first:", fares + [site], words, context, [
        _cheaper_days(key, start, to, days, people, fares[0]),
        f"Prices are {'for all ' + str(people) + ' people' if people > 1 else 'for one person'}, "
        f"checked at {datetime.now().strftime('%I:%M %p').lstrip('0')} through Ignav. They can change before you book."])


def _airport(key, city):
    if city in AIRPORTS:
        return AIRPORTS[city]
    found = _get_json("GET", "https://ignav.com/api/airports", {"X-Api-Key": key}, params={"q": city, "limit": 1})
    if not isinstance(found, list) or not found or not found[0].get("code"):
        raise ActionError(f"I don't know the airport for {city.title()}.")
    return found[0]["code"]


def check_ignav_key(key):
    _get_json("GET", "https://ignav.com/api/airports", {"X-Api-Key": key}, params={"q": "MAA", "limit": 1})
    return "Ignav"


def _live_fares(key, start, to, days, people):
    body = {"origin": _airport(key, start), "destination": _airport(key, to),
            "departure_date": days[0].isoformat(), "adults": people, "market": "IN"}
    path = "one-way"
    if len(days) > 1:
        path, body["return_date"] = "round-trip", days[1].isoformat()
    data = _get_json("POST", f"https://ignav.com/api/fares/{path}", {"X-Api-Key": key}, json=body)
    try:
        flights = sorted((f for f in data["itineraries"] if f["price"]["amount"] > 0),
                         key=lambda f: f["price"]["amount"])
        return [_fare_option(f) for f in flights[:MAX_SHOWN]]
    except (KeyError, TypeError, IndexError, ValueError):
        raise ActionError("the flight service sent an answer I couldn't read.") from None


def _cheaper_days(key, start, to, days, people, best):
    """Suggests the day before or after when a one-way flight costs less then. Uses two more of
    the free searches. A problem here only means no suggestion."""
    if len(days) > 1 or not best.amount:
        return ""

    def lowest(day):
        try:
            return _live_fares(key, start, to, [day], people)[0]
        except (ActionError, IndexError):
            return None

    near = [d for d in (days[0] - timedelta(days=1), days[0] + timedelta(days=1)) if d >= date.today()]
    with ThreadPoolExecutor(2) as pool:
        found = list(zip(near, pool.map(lowest, near)))
    cheaper = [(d, f) for d, f in found
               if f and f.currency == best.currency and f.amount < best.amount]
    if not cheaper:
        return ""
    day, fare = min(cheaper, key=lambda c: c[1].amount)
    return f"Suggestion: if you can fly on {_day(day)} instead, it starts at {fare.label}."


def _fare_option(fare):
    money = fare["price"]
    amount = f"{money['amount']:,.0f}"
    price = f"₹{amount}" if money["currency"] == "INR" else f"{_clean(money['currency'])} {amount}"
    legs = [_leg(fare["outbound"])]
    if fare.get("inbound"):
        legs.append("back " + _leg(fare["inbound"]))
    level = (fare.get("price_context") or {}).get("level")
    detail = "; ".join(legs) + (f" ({level} price for this route)" if level in ("low", "high") else "")
    return Option(f"{price}, {_clean(fare['outbound'].get('carrier')) or 'airline not given'}", detail=detail,
                  fare_id=str(fare["ignav_id"]), amount=money["amount"], currency=money["currency"])


def _leg(leg):
    parts = leg["segments"]
    leave = datetime.fromisoformat(parts[0]["departure_time_local"])
    land = datetime.fromisoformat(parts[-1]["arrival_time_local"])
    later = (land.date() - leave.date()).days
    stops = len(parts) - 1
    minutes = leg.get("duration_minutes") or 0
    text = f"{leave:%H:%M} to {land:%H:%M}" + (f" (+{later} day)" if later else "")
    text += ", non-stop" if not stops else f", {stops} stop{'s' if stops > 1 else ''}"
    return text + (f", {minutes // 60}h {minutes % 60:02d}m" if minutes else "")


def _fare_page(fare_id):
    key = _fare_key()
    data = _get_json("POST", "https://ignav.com/api/fares/booking-links", {"X-Api-Key": key},
                     json={"ignav_id": fare_id, "market": "IN"})
    try:
        links = [link for choice in data["booking_options"] for link in choice["links"]
                 if urlsplit(link["url"]).scheme == "https"]
        link = min(links, key=lambda l: (l.get("provider_type") != "airline",
                                         l.get("specificity") != "exact_flight"))
        return f"{_clean(link['provider_name'])}'s booking page", link["url"]
    except (KeyError, TypeError, ValueError):
        raise ActionError("I couldn't find a booking page for that flight. Try Google Flights in the list.") from None


def _hotels(city, days, people, words, context):
    params = {"ss": city.title(), "group_adults": people, "no_rooms": 1}
    if days:
        leave = days[1] if len(days) > 1 else days[0] + timedelta(days=1)
        if leave <= days[0]:
            raise ActionError("Check-out must be after check-in. Which days do you mean?")
        params |= {"checkin": days[0].isoformat(), "checkout": leave.isoformat()}
        when = f" from {_day(days[0])} to {_day(leave)}"
    else:
        when = ""
    query = f"hotels in {city}" + (f" {days[0].isoformat()} to {leave.isoformat()}" if days else "")
    return _offer(f"Hotels in {city.title()}{when}:", [
        Option("Booking.com", "https://www.booking.com/searchresults.html?" + urlencode(params)),
        Option("Google Hotels", "https://www.google.com/travel/search?" + urlencode({"q": query, "gl": "IN", "curr": "INR"}),
               "compares booking sites"),
    ], words, context, ["" if days else "Choose your dates there.",
                   "I can't see rooms or prices myself. The sites above show them."])


# ---------------------------------------------------------------- shopping

def search_shopping(args, context):
    if connectors.is_on("web") and web_lookup.is_web_topic(context.user_text):
        # The model took a question about shares or facts for shopping.
        return web_lookup.web_search({"question": context.user_text}, context)
    product = " ".join(args.get("product", "").split())[:120]
    if not product:
        raise ActionError("What do you want to shop for?")
    limit = args.get("max_price")
    words = product
    if limit and limit > 0 and str(limit) not in product.replace(",", ""):
        words += f" under {limit}"
    options = [
        Option("Google Shopping", "https://www.google.com/search?" + urlencode({"tbm": "shop", "q": words, "gl": "IN"}),
               "compares shops"),
        Option("Amazon.in", "https://www.amazon.in/s?k=" + quote_plus(words)),
        Option("Flipkart", "https://www.flipkart.com/search?q=" + quote_plus(words)),
    ]
    asked = [o for o in options if re.search(rf"\b{o.label.split('.')[0].lower()}\b", context.user_text, re.I)]
    options = asked + [o for o in options if o not in asked]     # the shop you named comes first
    return _offer(f"Shopping for {words}:", options, context.user_text, context,
                  ["I can't see live shop prices myself. The pages above show them."])


# ---------------------------------------------------------------- requests that don't need the AI model

_PLACE = r"[a-z][a-z .]*?"
_END = r"(?=\s*(?:[?.!,]|$)|\s+(?:on|for|in|by|from|this|next|today|tonight|tomorrow|day after|under|below|please|\d)\b)"
ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6}


def parse_request(user_text):
    """Returns (action name, args) for a clear single request, or None to leave it to the model."""
    import movie_booking
    import travel_request
    asked_for = travel_request.read(user_text)
    if asked_for is None and movie_booking.match(user_text):
        return "search_movies", {}      # an answer in a guided booking, which reads your own words
    trip = asked_for or travel_request.answer(user_text)
    if trip is not None:
        return "search_travel", trip
    text = " ".join(user_text.lower().split())
    if web_lookup.is_web_topic(text):
        return None        # "show me the price of tcs shares" isn't shopping
    if len(text) > 160 or re.search(r"\b(?:and|then|also|why|how|explain|remember|remind)\b", text):
        return None
    if re.match(r"(?:i|we|my)\b(?! (?:want|need|would like))", text):
        return None        # "I missed the train from chennai to delhi"

    opening = re.fullmatch(rf"(?:please )?open (?:(?:number |option |result |no\.? ?)?(\d{{1,2}})"
                           rf"|the ({'|'.join(ORDINALS)})(?: one| option| result)?)(?: please)?[.!]?", text)
    if opening:
        number = int(opening.group(1) or ORDINALS[opening.group(2)])
        return ("search_open", {"number": number}) if _options else None

    hotel = re.search(rf"\b(?:hotels?|rooms?) (?:in|at) ({_PLACE}){_END}", text)
    if hotel and re.search(r"\b(?:book|find|search|show|hotels)\b", text):
        return "search_travel", {"kind": "hotel", "to": hotel.group(1)}

    if re.search(r"\b(?:movies?|films?|cinema|padam)\b", text) and re.search(
            r"\b(?:tickets?|book|showtimes?|showing|running|near me|search|find|theatres?)\b", text):
        place = re.search(rf"\b(?:in|at) (?!{'|'.join(LANGUAGES)}\b)({_PLACE}){_END}", text)
        place = place.group(1) if place and not re.search(r"theat|cinema|my city|town", place.group(1)) else ""
        tanglish = re.match(r"([a-z]+)\s?la\b", text)      # "madurai la padam ticket venum"
        place = place or (tanglish.group(1) if tanglish else "")
        args = {"city": place} if place else {}
        film = re.search(rf"\btickets? (?:for|to) (?!{'|'.join(LANGUAGES)}\b)(.+?){_END}", text)
        if film and not re.search(r"\b(?:movies?|films?|today|tonight|tomorrow|\d+ people)\b", film.group(1)):
            args["film"] = film.group(1)
        return "search_movies", args

    shop = re.fullmatch(r"(?:please |can you |could you |i want to |i need to )*"
                        r"(?P<verb>(?:find|search|get|show|compare)(?: for)?(?: me)?(?: the)?(?: best| cheapest| lowest)? prices? (?:for|of)|"
                        r"shop for|(?:search|find|look|buy|order)(?: for)?(?: me)?)"
                        r"\s+(?P<what>.+?)[?.!]*", text)
    if shop:
        product, sites = re.subn(r"\s+(?:on|from|in) (?:amazon|flipkart|google shopping)\b(?:\.in)?|\s+online$", "",
                                 shop.group("what"))
        product = re.sub(r"^(?:an?|the|some)\s+", "", product)
        args = {"product": product}
        limit = re.search(r"\s+(?:under|below|less than|within)\s+(?:rs\.?|₹|inr|rupees)?\s*([\d,]*\d)(k?)"
                          r"\s*(?:rs|rupees)?$", product)
        if limit:
            args["product"] = product[:limit.start()]
            args["max_price"] = int(limit.group(1).replace(",", "")) * (1000 if limit.group(2) else 1)
        verb = shop.group("verb")
        online = re.search(r"\s+online$", shop.group("what")) and re.match(r"(?:buy|order)\b", verb)
        named_shop = sites and not re.search(r"\s+online$", shop.group("what"))
        best_price = "price" in verb and re.search(r"\b(?:best|cheapest|lowest|compare)\b", verb)
        if not (named_shop or online or limit or best_price or "shop" in verb):
            return None    # "buy milk" may be a task, and "price of tata motors" may be about shares
        return "search_shopping", args
    return None


# ---------------------------------------------------------------- web requests

def _clean(value):
    """Text from a service, kept to one short line."""
    return " ".join(str(value or "").split())[:80]


def _get_json(method, url, headers, **request):
    """Never shows the address or headers in an error, because they can contain your key."""
    try:
        reply = requests.request(method, url, headers=headers, timeout=TIMEOUT, allow_redirects=False, **request)
    except requests.RequestException:
        raise ActionError("the service couldn't be reached.") from None
    if reply.status_code in (401, 403):
        raise ActionError("the service didn't accept the key.")
    if reply.status_code == 402:
        raise ActionError("the free searches are used up.")
    if reply.status_code != 200:
        raise ActionError(f"the service answered with error {reply.status_code}.")
    try:
        return reply.json()
    except ValueError:
        raise ActionError("the service sent an answer I couldn't read.") from None
