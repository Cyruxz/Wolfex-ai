"""
Wolfex Assistant - Guided movie booking
"Book a movie ticket" starts a short conversation: which film, where, when, how many
tickets and which seats, with suggestions. Then it hands everything over to the booking site.

Wolfex can't hold seats, book or pay. District's booking service for AI apps doesn't allow
apps built by others for now (https://github.com/Eternal-District/mcp-server-manifest), and
BookMyShow has none for personal apps. So you choose the show and pay on the site yourself.

Your own words are read here, so answers such as "2" or "naalaiku evening" need no AI model.
Anything this can't read goes to the model, which can fill in the same details.
Called by search_movies in booking_search.py.
"""

import re
import string
import time

import booking_search as search
import connectors
import web_lookup
from actions import ActionError, Context

KEEP_SECONDS = 15 * 60     # an unfinished booking is forgotten after this
MOST_TICKETS = 10
ANY = "any"
SEAT_TIP = "middle of the row, about two thirds of the way back"

_booking = {}      # film, city, place, day, time, tickets, seats, plus asking, picks, until


def is_asking():
    """True while a question is open, so that a one-word answer isn't taken for noise."""
    return bool(_active().get("asking")) and connectors.is_on("search")


def _active():
    if _booking and time.monotonic() > _booking["until"]:
        _booking.clear()
    return _booking


# ---------------------------------------------------------------- reading an answer

# Tamil and Tanglish words -> the English word the patterns below know. Longer ones first.
_WORDS = [(rf"(?<![\w\u0b80-\u0bff])(?:{tamil})(?![\w\u0b80-\u0bff])", english) for tamil, english in (
    (r"naa?lann?ai(?:k+u)?|நாளன்னைக்கு|நாளை மறுநாள்", "day after tomorrow"),
    (r"naa?lai(?:k+u)?|நாளைக்கு|நாளை", "tomorrow"),
    (r"inn(?:ai|i)k+u|இன்னைக்கு|இன்னிக்கு|இன்று", "today"),
    (r"velli\s?k?ki[zl]ha?mai|வெள்ளிக்கிழமை", "friday"), (r"sani\s?k?ki[zl]ha?mai|சனிக்கிழமை", "saturday"),
    (r"(?:nyaa?yiru|naa?yiru)(?:\s?k?ki[zl]ha?mai)?|ஞாயிற்றுக்கிழமை|ஞாயிறு", "sunday"),
    (r"kaalai(?:la)?|காலைல|காலையில்|காலை", "morning"), (r"madh?iyam|மதியம்", "afternoon"),
    (r"saa?ya(?:n|ng)gaa?lam|maalai|சாயங்காலம்|மாலை", "evening"),
    (r"raa?th?iri|iravu|ராத்திரி|இரவு|நைட்", "night"),
    (r"pinnaa?di|பின்னாடி", "back row"), (r"naduv?la|naduvula|நடுவுல|நடுவில்", "middle row"),
    (r"munnaa?di|முன்னாடி", "front row"), (r"padam|படம்", "movie"), (r"டிக்கெட்(?:ஸ்|டு)?", "tickets"),
    (r"சென்னை(?:ல|யில்)?", "chennai"), (r"மதுரை(?:ல|யில்)?", "madurai"),
    (r"கோயம்புத்தூர்|கோவை(?:ல|யில்)?", "coimbatore"),
)]
_COUNTS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
           "nine": 9, "ten": 10, "oru": 1, "onnu": 1, "ஒரு": 1, "ஒண்ணு": 1, "rendu": 2, "ரெண்டு": 2,
           "இரண்டு": 2, "moonu": 3, "மூணு": 3, "மூன்று": 3, "naalu": 4, "நாலு": 4, "நான்கு": 4,
           "anju": 5, "அஞ்சு": 5, "ஐந்து": 5, "aaru": 6, "ஆறு": 6}
_COUNT = rf"(?<![\w\u0b80-\u0bff.:])(\d{{1,3}}|{'|'.join(_COUNTS)})"
_TICKETS = re.compile(_COUNT + r"\s*(?:movie |film )?(?:tickets?|seats?|people|persons?|peru?|pax|of us|adults?|members?"
                               r"|friends|பேர்|பேருக்கு)(?![\w\u0b80-\u0bff])", re.I)
_BARE_COUNT = re.compile(_COUNT + r"(?!\s*(?:st|nd|rd|th|am|pm|[:.]\d)\b)(?![\w\u0b80-\u0bff])", re.I)
_TWO = re.compile(r"\b(?:me and my \w+|(?:a )?couple)\b(?! seats?)", re.I)
_ALONE = re.compile(r"\b(?:just me|only me|alone|myself)\b", re.I)
_TIME = re.compile(r"\b(?:(?:after|before|around|by|at|from)\s+)?\d{1,2}(?:[:.]\d{2})?\s*[ap]\.?m\b\.?"
                   r"|\b(?:early morning|morning|matinee|afternoon|evening|tonight|night|first show|second show)\b"
                   r"(?:\s+show)?", re.I)
_SEAT = (r"(?:back|rear|last|middle|cent(?:re|er)|front|corner|aisle|side|recliner|sofa|premium|gold|couple"
         r"|cheapest|cheap|budget|balcony|top)")
_SEATS = re.compile(rf"\b(?:{_SEAT}\s+)+(?:rows?|seats?)\b|\brecliners?\b", re.I)
_BARE_SEATS = re.compile(rf"\b(?:{_SEAT}\s*)+(?:rows?|seats?)?\b", re.I)
_ANY = re.compile(r"(?:any(?:thing|where| ?time| one| theatre| cinema| seats?)?(?: is)?(?: fine| ok(?:ay)?)?|no preference"
                  r"|(?:it )?does(?:n'?t| not) matter|skip(?: it)?|edhuvum|edhuvaa? irundhaa?lum(?: ok(?:ay)?| seri)?|எதுவும்"
                  r"|எதுவா இருந்தாலும்(?: ஓகே)?)", re.I)
_SUGGEST = re.compile(r"\bsuggest|\brecommend|\bany good\b|\bnot sure\b|\bdon'?t know\b|\btheriyala|\byou (?:choose|pick|decide)\b"
                      r"|\b(?:what|which|enna|endha)\b.*\b(?:movies?|films?|theatres?|cinemas?|playing|running|showing|good|nalla|best)\b"
                      r"|\bnalla (?:movie|theatre)|\bneeye sollu|நீயே சொல்லு|தெரியல|நல்ல (?:movie|படம்)", re.I)
_CANCEL = re.compile(r"(?:please )?(?:cancel|stop|leave it|forget it|never ?mind|vendaa?m?|வேண்டாம்)"
                     r"(?: (?:it|this|that|the|my|movie|ticket|tickets|booking))*", re.I)
_NOTHING = re.compile(r"n/?a|none|null|unknown|any|not (?:given|specified|provided)|user'?s? .*|\W+", re.I)
_START = re.compile(r"\bbook\b|\btickets?\b.*\bvenum\b|டிக்கெட்.*வேணும்|புக்", re.I)
_CHANGE = re.compile(r"(?:no,? |actually,? )?(?:change|make|switch|set)\s+(?:it|(?:the |my )?"
                     r"(?P<what>movie|film|city|theatre|cinema|area|place|day|date|time|show|tickets?|seats?)(?: count)?)"
                     r"(?:\s+(?:to|as))?\s*(?P<to>.*)", re.I)
_SLOTS = {"movie": "film", "film": "film", "city": "city", "theatre": "place", "cinema": "place", "area": "place",
          "place": "place", "day": "day", "date": "day", "time": "time", "show": "time", "ticket": "tickets",
          "tickets": "tickets", "seat": "seats", "seats": "seats"}
# An answer to "which film" or "which city" can be any words, so these openings are left to the AI model.
_NOT_A_NAME = re.compile(r"(?:open|close|remind|remember|forget|lock|mute|unmute|shut|why|how|what|who|when|where|which|tell"
                         r"|search|show me|find|is|are|can|could|will|do|does|did|i|i'm|we|my|hi|hello|hey|thanks?|thank you"
                         r"|create|write|add|list|yes|no|ok|okay|seri|hmm+)\b(?!$)|(?:yes|no|ok|okay|seri|hmm+|hi|hello|thanks)$", re.I)
_EDGE = (r"(?:book(?:ing)?|movies?|films?|tickets?|please|for|on|at|in|the movie|the film|to|a|venum|வேணும்|pannu|podu|da|bro"
         r"|machi|let'?s see|let'?s watch|i want to (?:watch|see)|i want|watch|city|theatres?|cinemas?|near|la|show|with|and)")
_CITIES = {*search.CITY_NAMES, *search.CITY_NAMES.values(), *search.AIRPORTS, "erode", "vellore", "hosur",
           "thanjavur", "nagercoil", "dindigul", "karur", "tiruppur", "kanchipuram", "chengalpattu", "cuddalore",
           "noida", "gurugram", "gurgaon", "surat", "vadodara", "bhopal", "goa", "ooty"}


def _english(text):
    for pattern, english in _WORDS:
        text = re.sub(pattern, english, text, flags=re.I)
    return " ".join(text.split())


def _trim(text):
    """Drops filler from both ends only, so that "Love on the Run" keeps its middle."""
    text = " ".join(text.split())
    before = None
    while before != text:
        before = text
        text = text.strip(" ,.!-&\"'")
        text = re.sub(rf"^{_EDGE}(?=[\s,]|$)|(?:^|(?<=[\s,])){_EDGE}$", "", text, flags=re.I).strip()
    return text


def _name(text):
    return string.capwords(text) if text == text.lower() else text


def _count(word):
    number = _COUNTS.get(word.lower()) or int(word)
    if not 1 <= number <= MOST_TICKETS:
        raise ActionError(f"I can plan 1 to {MOST_TICKETS} tickets in one booking. How many do you want?")
    return number


def _read(text, asking):
    """The details in a message, and what is left of it once they are taken out."""
    found, rest = {}, text
    about_seats = asking in ("tickets", "seats")

    def take(pattern):
        nonlocal rest
        matches = [m.group(0) for m in pattern.finditer(rest)]
        rest = pattern.sub(" ", rest)
        return matches

    days = search.read_dates(text)
    if days:
        found["day"] = days[0]
    times = take(_TIME)     # before the dates go, because "tomorrow evening" is one date
    if times:
        spoken = [re.sub(r"tonight", "night", t, flags=re.I).lower().strip() for t in times]
        found["time"] = " ".join(dict.fromkeys(spoken))
    rest = re.sub(search.DATE_PATTERN, " ", rest, flags=re.I)
    counted = _TICKETS.search(rest) or (_BARE_COUNT.search(rest) if asking == "tickets" else None)
    if counted:
        found["tickets"] = _count(counted.group(1))
        rest = rest[:counted.start()] + " " + rest[counted.end():]
    elif _TWO.search(rest):
        found["tickets"] = 2
        take(_TWO)
    elif _ALONE.search(rest):
        found["tickets"] = 1
        take(_ALONE)
    seats = take(_BARE_SEATS if about_seats else _SEATS)
    if seats:
        found["seats"] = ", ".join(dict.fromkeys(" ".join(s.lower().split()) for s in seats))
    return found, _trim(rest)


def _read_city(text):
    """"PVR Central, Chennai" -> ("chennai", "PVR Central"). The city may be one we don't know."""
    for name in sorted(_CITIES, key=len, reverse=True):
        found = re.search(rf"\b{re.escape(name)}\b", text, re.I)
        if found:
            return search.city_name(name), _trim(text[:found.start()] + " " + text[found.end():])
    return None, text


def _picked(text, picks):
    """"2" or "the second one" from the list that was just suggested."""
    chosen = re.fullmatch(rf"(?:number |option |the )?(?:(\d)|({'|'.join(search.ORDINALS)}))(?: one)?", text, re.I)
    number = int(chosen.group(1) or search.ORDINALS[chosen.group(2).lower()]) if chosen else 0
    return picks[number - 1] if 0 < number <= len(picks) else ""


def _understand(text, booking):
    """What a message changes in the booking: a dict of details, possibly with "clear" (ask again),
    "suggest" or "cancel". None if it doesn't look like an answer."""
    text = _english(text).strip(" .!")
    asking = booking.get("asking")
    if _CANCEL.fullmatch(text):
        return {"cancel": True} if asking else None
    change = _CHANGE.fullmatch(text)
    if change:
        slot, to = _SLOTS.get((change.group("what") or "").lower()), change.group("to").strip()
        if not to:
            return {"clear": slot} if slot else None
        found, rest = _read(to, slot)
        if slot in ("film", "city", "place") and rest:
            city, _ = _read_city(rest)
            found[slot] = city or rest.lower() if slot == "city" else _name(rest)
        return found or None
    if not asking:
        return None
    if asking in ("film", "place") and booking.get("picks") and _picked(text, booking["picks"]):
        return {asking: _picked(text, booking["picks"])}
    if _ANY.fullmatch(text):
        if asking == "film":
            return {"suggest": True}
        return {"clear": "day"} if asking in ("city", "day") else {asking: ANY}
    if _SUGGEST.search(text):
        return {"seats": SEAT_TIP} if asking == "seats" else {"suggest": True}
    if "?" in text:
        return None
    found, rest = _read(text, asking)
    if asking in ("film", "city", "place") and rest and not rest.isdigit():
        if len(rest) > 60 or _NOT_A_NAME.match(rest):
            return None
        if asking != "film" and re.search(r"\b(?:my|i|me|we|is|somewhere|same)\b", rest, re.I):
            return None      # a sentence, not the name of a place
        if asking == "film":
            found["film"] = _name(rest)
        else:
            city, place = _read_city(rest)
            if asking == "city" and not city:
                city, _, place = rest.partition(",")
                city = search.city_name(city)
            if city:
                found["city"] = city
            if place.strip():
                found["place"] = ANY if _ANY.fullmatch(place.strip()) else _name(place.strip())
    return found or None


def match(user_text):
    """True if this message answers the open question, or changes the finished booking."""
    booking = _active()
    if not booking or len(user_text) > 160 or _START.search(user_text):
        return False
    try:
        return _understand(user_text, booking) is not None
    except ActionError:
        return True      # such as a date that has passed: step() explains it


def wants(user_text, args):
    """True if this belongs to a guided booking, not to a look at what is on."""
    booking = _active()
    if _START.search(user_text) or booking.get("asking"):
        return True
    return bool(booking) and (match(user_text) or any(args.get(s) for s in ("place", "time", "tickets", "seats")))


# ---------------------------------------------------------------- the conversation

def step(args, context):
    """Takes in one message and returns the next question, or the finished plan with links."""
    booking = _active()
    fresh = not booking or _START.search(context.user_text) is not None
    if fresh:
        booking.clear()
        booking.update(asking=None, picks=[])
    booking["until"] = time.monotonic() + KEEP_SECONDS
    said = _understand(context.user_text, booking) if not fresh else None
    was_done = not fresh and not booking["asking"]
    if said is None:     # the first message, or one that the AI model read
        said = _from_model(args, context.user_text, fresh)
    if said.pop("cancel", None):
        _booking.clear()
        return "Okay, I've stopped. Nothing was booked."
    suggest = said.pop("suggest", False)
    cleared = said.pop("clear", None)
    if cleared:
        booking.pop(cleared, None)
    if "city" in said and said["city"] != booking.get("city") and "place" not in said:
        booking.pop("place", None)      # a theatre in the old city
    booking.update(said)
    if not booking.get("city") and search.HOME_CITY:
        booking["city"] = search.city_name(search.HOME_CITY)

    missing = next((slot for slot in ("film", "city", "place", "day", "time", "tickets", "seats")
                    if not booking.get(slot)), None)
    if missing != booking["asking"]:
        booking["picks"] = []
    booking["asking"] = missing
    if missing is None:
        return _finish(booking, context, open_site=not was_done)
    if suggest and missing in ("film", "place"):
        return _suggest(missing, booking, context)
    return _question(missing, booking, fresh)


def _from_model(args, user_text, fresh):
    text = _english(user_text)
    said, _ = _read(text, None)
    # A small model fills unused fields with "n/a" or a general word, so only usable values count.
    for slot in ("film", "place"):
        value = _trim(_read(_english(args.get(slot, "")), None)[1])
        if value and slot not in said and not _NOTHING.fullmatch(value):
            said[slot] = _name(value[:60])
    for slot in ("time", "seats"):
        value = _read(args.get(slot, ""), slot)[0].get(slot)
        if value and slot not in said:
            said[slot] = value
    number = _BARE_COUNT.fullmatch(args.get("tickets", "").strip())
    if number and "tickets" not in said:
        said["tickets"] = _count(number.group(1))
    city, place = _read_city(args.get("city", ""))
    if not city:
        city = search.city_name(args["city"]) if args.get("city") else _read_city(text)[0] if fresh else ""
        place = ""
    if city:
        said["city"] = city
    if place and "place" not in said:
        said["place"] = _name(place)
    return said


def _question(slot, booking, fresh):
    city = booking.get("city", "").title()
    if slot == "film":
        return (("Sure, let's get your tickets sorted. " if fresh else "") +
                'Which movie do you want to watch? Say "suggest" and I\'ll look up what\'s on.')
    if slot == "city":
        return "Which city, and is there a theatre or area you like? For example \"Chennai, Central\"."
    if slot == "place":
        return f"Which theatre or area in {city}? You can also say \"suggest\" or \"any\"."
    if slot == "day":
        return ("Which day, and what time? For example \"tomorrow evening\". Weekday shows are often quieter "
                "and can cost less.") if not booking.get("time") else "Which day do you want to go?"
    if slot == "time":
        return "What time suits you: morning, afternoon, evening or night? You can also say \"any\"."
    if slot == "tickets":
        return "How many tickets, and where do you like to sit?" if not booking.get("seats") else "How many tickets?"
    return (f"Where do you like to sit? I suggest the {SEAT_TIP}, for the best picture and sound. You can say "
            "\"suggest\" to take that, or back row, aisle, front, recliner or \"any\".")


def _suggest(slot, booking, context):
    """Looks up films or theatres with the AI model you picked. The list can be answered with a number."""
    city = booking.get("city", "")
    where = f" in {city.title()}" if city else " in India"
    language = next((w for w in search.LANGUAGES if re.search(rf"\b{w}\b", context.user_text, re.I)), "")
    if slot == "film":
        question = (f"Which {language + ' ' if language else ''}movies are showing in cinemas{where} this week? "
                    "Give up to 5 as a numbered list: the title, a colon, then the language and one line on what "
                    "reviews say. Leave out films you can't confirm are showing now.")
        ending = "Which one do you want? You can say its number or name."
    else:
        question = (f"Which are the best-liked cinemas{where}? Give up to 5 as a numbered list: the name and area, "
                    "a colon, then one line on why.")
        ending = "Which one do you want? You can say its number or name, or \"any\"."
    answer = ""
    if connectors.is_on("web") and web_lookup.ai_model.provider() != "local":
        try:
            answer = web_lookup.web_search({"question": question}, Context(user_text=question))
        except ActionError as error:
            print(f"[Movie suggestions failed]: {error}")
    booking["picks"] = [_trim(re.sub(r"\*", "", name))[:60] for name in
                        re.findall(r"^\s*\d+[.)]\s*(.+?)\s*(?::|\s[-–—]\s|$)", answer, re.M)]
    if not answer:
        site = search.ticket_sites(city)[0]
        context.add_link(f"What's on: {site.label}", site.url, site.detail)
        return ("I can't look that up right now, so here's the page that shows it. "
                f"Tell me which {'movie' if slot == 'film' else 'theatre'} you pick.")
    return f"{answer}\n\n{ending}"


def _finish(booking, context, open_site):
    city = booking["city"].title()
    place = "" if booking["place"] == ANY else booking["place"]
    show = "any time" if booking["time"] == ANY else booking["time"]
    seats = "any seats" if booking["seats"] == ANY else booking["seats"]
    day = search._day(booking["day"])
    where = f"{place}, {city}" if place else city
    intro = (f"Here's your plan:\nMovie: {booking['film']}\nWhere: {where}\nWhen: {day}, {show}\n"
             f"Tickets: {booking['tickets']}\nSeats: {seats}\n\nWhere to book:")
    options = search.ticket_sites(booking["city"], f"{booking['film']} {place} {city} showtimes {day}")
    notes = ["The same show can cost different amounts because of fees and offers, so compare the final price.",
             "I can't see live seats or book them for you, so pick the show and seats there with this plan.",
             "Something wrong? Say it like \"change the time to night\" or \"make it 3 tickets\"."]
    return search._offer(intro, options, "book" if open_site else "", context, notes)
