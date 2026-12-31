"""
Wolfex Assistant - Understanding travel requests
Reads "search a bus to Madurai", "chennai la irundhu delhi ku flight" or "சென்னை டு மதுரை பஸ்"
without the AI model, so that travel links keep working when the model has no credit, has
reached its limit, or isn't running. When something is missing, Wolfex asks for it and
remembers the rest until you answer.

Used by search_travel and parse_request in booking_search.py.
"""

import re
import time

import booking_search as search

KEEP_SECONDS = 10 * 60     # an unanswered question is forgotten after this

_trip = {}     # kind, from, to, people, said (your own words so far), asking, until

# Tamil words -> the English ones read below. City names take endings such as "க்கு" (to).
_TAMIL = "\u0b80-\u0bff"
_TAMIL_CITIES = {
    "சென்னை": "chennai", "மதுரை": "madurai", "கோயம்புத்தூர்": "coimbatore", "கோவை": "coimbatore",
    "திருச்சி": "tiruchirappalli", "சேலம்": "salem", "ஈரோடு": "erode", "பெங்களூர்": "bengaluru",
    "பெங்களூரு": "bengaluru", "டெல்லி": "delhi", "மும்பை": "mumbai", "ஹைதராபாத்": "hyderabad",
    "கொச்சி": "kochi", "திருநெல்வேலி": "tirunelveli", "தூத்துக்குடி": "thoothukudi", "ஊட்டி": "ooty",
    "பாண்டிச்சேரி": "puducherry", "திருப்பதி": "tirupati", "வேலூர்": "vellore", "தஞ்சாவூர்": "thanjavur",
    "கன்னியாகுமரி": "kanyakumari", "ராமேஸ்வரம்": "rameswaram", "கொல்கத்தா": "kolkata", "கோவா": "goa",
}
_TAMIL_WORDS = {
    "பஸ்": "bus", "பேருந்து": "bus", "ட்ரெயின்": "train", "ட்ரைன்": "train", "டிரெயின்": "train", "ரயில்": "train",
    "ஃப்ளைட்": "flight", "பிளைட்": "flight", "ஃபிளைட்": "flight", "விமானம்": "flight", "டிக்கெட்": "ticket",
    "ஹோட்டல்": "hotel", "நாளைக்கு": "tomorrow", "நாளை": "tomorrow", "இன்னைக்கு": "today", "இன்று": "today",
    "வேணும்": "venum", "வேண்டும்": "venum", "தேடு": "search", "பாரு": "search", "டு": "to",
    "புக்": "book", "பண்ணு": "", "பண்ணணும்": "", "எனக்கு": "", "ஒரு": "a", "சொல்லு": "",
}
_KINDS = {"flight": "flight", "plane": "flight", "train": "train", "bus": "bus"}
_VEHICLE = re.compile(r"\b(flight|plane|train|bus)(?:s?es|s)?\b")

CITIES = {*search.CITY_NAMES, *search.CITY_NAMES.values(), *search.AIRPORTS, *_TAMIL_CITIES.values(),
          "hosur", "nagercoil", "dindigul", "karur", "tiruppur", "kanchipuram", "cuddalore", "theni", "karaikudi",
          "kumbakonam", "surat", "bhopal", "kanpur", "agra", "ranchi", "raipur", "munnar", "kodaikanal", "tirunelveli",
          "london", "paris", "new york", "abu dhabi", "doha", "tokyo", "male"}

# Words that are never part of a place name, so a name ends before them.
_NOT_PLACE = set("""a an the my our your his her me i we you us it there here this that these those next last coming
 on for in by at of from to via and or with without under below around about after before between
 is are was be any some all do does did can could will would should have has had get go going come coming reach visit
 travel travelling traveling trip journey book booking find search look looking check show see tell give want need
 needs like know help buy please pls today tonight tomorrow morning afternoon evening night day date week month
 weekend flight flights plane planes train trains bus buses ticket tickets seat seats price prices fare fares cost
 cheap cheapest best fastest lowest timing timings time times schedule list available availability option options
 online website web details detail info how much many what which when where who why now then also only just
 venum venumna vendum pannu podu iruka irukka irukku sollu da machi bro kudu paaru paru hotel hotels room rooms
 one way return round direct ac non sleeper seater class people person persons passengers adults than rs rupees
 none null unknown n/a""".split())
_ENDING = {"ku", "kku", "ukku"}

# Words that show the message is about something other than finding a ticket.
_ELSEWHERE = re.compile(
    r"\b(?:why|explain|mean(?:s|ing)?|remember|remind|forget|missed|bought|booked|took|came|went|caught|late|delay(?:ed)?|"
    r"status|pnr|strike|accident|crash(?:ed)?|driver|history|invented|news|movies?|films?|songs?|games?|station|stop|"
    r"cancel(?:led)?|refund|simulator|wifi|open|close|write|create|email|file|task|weather)\b"
    r"|\bhow (?:do|does|did|long|far|fast|old|many)\b"
    r"|\bto train\b|\btrain (?:a|an|my|me|him|her|them|with|hard)\b|\btrain (?:model|neural)|ஞாபக|நினைவ", re.I)
_ASKS = re.compile(
    r"\b(?:book|booking|find|search|look|check|show|get|need|want|tickets?|seats?|venum|vendum|fares?|prices?|timings?|"
    r"schedule|cheap(?:est)?|available|iruka|irukka|tell|give|how much|any|list)\b")
# "... and show the cheapest price" is still one request. Any other "and" may be a second one.
_SAME_REQUEST = re.compile(
    r"\b(?:and|then|also)\s+(?:then |also |please )?(?:can you |could you )?"
    r"(?:show|tell|find|give|get|compare|check|see|suggest|sort)(?: me)?(?: (?:the|its|their|all))?"
    r"(?: (?:best|cheapest|lowest|cheap|good|better|ticket|live))*(?: (?:prices?|fares?|options?|timings?|times|ones?|costs?|rates?|deals?))?"
    r"(?= (?:for|from|to|on|in)\b|[?.!, ]*$)")
_CANCEL = re.compile(r"(?:please )?(?:cancel|stop|leave it|forget it|never ?mind|vendaa?m?|வேண்டாம்)"
                     r"(?: (?:it|this|that|the|my|trip|ticket|tickets|search))*", re.I)


# ---------------------------------------------------------------- reading a message

def english(text):
    """Lowercase, with Tamil city names, endings and travel words in English."""
    text = " ".join(text.lower().replace("இருந்து", " irundhu ").split())
    for tamil, english in sorted(_TAMIL_CITIES.items(), key=lambda c: -len(c[0])):
        # The last sign of a name changes before an ending, as in சேலம் -> சேலத்துக்கு.
        stem = tamil[:-2] if tamil.endswith(("்", "ு")) else tamil

        def swap(found, english=english):
            ending = found.group(1)
            if "ருந்து" in ending:
                return f"{english} irundhu"
            return f"{english} ku" if "க்கு" in ending else english
        text = re.sub(rf"(?<![{_TAMIL}]){stem}([{_TAMIL}]*)", swap, text)
    for tamil, english in _TAMIL_WORDS.items():
        text = re.sub(rf"(?<![{_TAMIL}]){tamil}(?![{_TAMIL}])", english, text)
    return " ".join(text.split())


def _plain(text):
    """Without dates, times and head counts, which are read separately."""
    text = re.sub(r"\bnaa?lai(?:k+u)?\b|\binn(?:ai|i)k+u\b", " ", text)
    text = re.sub(search.DATE_PATTERN, " | ", text, flags=re.I)
    text = re.sub(r"\b\d{1,2}(?:[:.]\d{2})?\s*[ap]\.?m\b", " | ", text)
    text = re.sub(r"\b\d+\s*(?:people|persons?|peru?|adults?|passengers?|tickets?|seats?)\b", " | ", text)
    return re.sub(r"[?!,.;:]+(?=\s|$)|[()\"]", " | ", text)


def _is_word(word):
    return re.fullmatch(r"[a-z][a-z.'-]*", word) is not None and word not in _NOT_PLACE


def _after(words, i):
    """The place name that starts at words[i]: up to three words, up to the first that can't be one."""
    name = []
    for word in words[i:i + 3]:
        if not _is_word(word) or word in _ENDING or word in ("irundhu", "irunthu"):
            break
        name.append(word)
    return _known_part(name, from_start=True)


def _before(words, i):
    """The place name that ends just before words[i]."""
    name = []
    for word in reversed(words[max(0, i - 2):i]):
        if not _is_word(word):
            break
        name.insert(0, word)
    return _known_part(name, from_start=False)


def _known_part(name, from_start):
    """"madurai pogalam" -> "madurai". A name that isn't known is kept as you said it."""
    for size in range(len(name), 0, -1):
        part = " ".join(name[:size] if from_start else name[-size:])
        if part in CITIES:
            return search.city_name(part)
    return " ".join(name)


def _route(text):
    """(from, to), each "" if it isn't said."""
    text = re.sub(r"\b([a-z]{3,}?)\s*(?:la |le |l)?(?:irundhu|irunthu|erundhu|lendhu|lerndhu|ilirundhu)\b", r"\1 irundhu", text)
    text = re.sub(r"\b([a-z]{4,}?)\s*-?\s*(?:u?kku|(?<=\s)ku|-ku)\b", r"\1 ku", text)
    words = _plain(re.sub(r"\s*(?:->|→|–)\s*", " to ", text)).split()
    start = to = ""
    for i, word in enumerate(words):
        if word == "from":
            start = start or _after(words, i + 1)
        elif word == "to":
            place = _after(words, i + 1)
            if place and not to:
                to = place
                start = start or _before(words, i)
        elif word == "irundhu":
            start = start or _before(words, i)
        elif word == "ku":
            to = to or _before(words, i)
    return start, to


def _named_cities(text):
    """Every known city in the text, in order."""
    names = "|".join(re.escape(c) for c in sorted(CITIES, key=len, reverse=True))
    return list(dict.fromkeys(search.city_name(m) for m in re.findall(rf"\b(?:{names})\b", text)))


def _people(text):
    found = re.search(r"\b(\d)\s*(?:people|persons?|peru?|adults?|passengers?|tickets?|seats?)\b", text)
    return int(found.group(1)) if found else None


def read(user_text):
    """The trip a message asks for, as arguments for search_travel, or None to leave it to the model."""
    text = english(user_text)
    if len(text) > 200 or _ELSEWHERE.search(text):
        return None
    if re.search(r"\b(?:and|then|also)\b", _SAME_REQUEST.sub(" ", text)):
        return None
    vehicles = list(dict.fromkeys(_KINDS[v] for v in _VEHICLE.findall(text)))
    start, to = _route(text)
    known = {start, to} <= CITIES and bool(start and to)
    if len(vehicles) != 1 and not (known and re.search(r"\btickets?\b|\btravel\b", text)):
        return None
    if re.match(r"(?:i|we|my)\b(?! (?:want|need|would like|have to|am going|are going|plan|must))", text):
        return None        # "I like the train to ooty"
    if vehicles and not start and not to:
        named = _named_cities(text)
        if named and _ASKS.search(text):
            start, to = (named[0], named[1]) if len(named) > 1 else ("", named[0])
    if not start and not to:
        # "book a bus ticket": only if nothing else is said, since it could be about anything.
        rest = [w for w in re.sub(r"[|']", " ", _plain(_VEHICLE.sub(" ", text))).split() if w not in _NOT_PLACE]
        if rest or not _ASKS.search(text):
            return None
    elif not (start and to) and not _ASKS.search(text) and not {start, to} & CITIES:
        return None
    trip = {"kind": vehicles[0] if len(vehicles) == 1 else "", "from": start, "to": to, "people": _people(text)}
    return {name: value for name, value in trip.items() if value}


# ---------------------------------------------------------------- questions and answers

def _open():
    if _trip and time.monotonic() > _trip["until"]:
        _trip.clear()
    return _trip


def is_asking():
    """True while a question is open, so that a one-word answer isn't taken for noise."""
    return _open().get("asking") in ("place", "kind")


def forget():
    _trip.clear()


def ask(question, asking, trip, said):
    """Remembers the trip so far and returns the question. asking is "place", "kind" or "day"."""
    _trip.clear()
    _trip.update({k: v for k, v in trip.items() if v}, asking=asking, said=said,
                 until=time.monotonic() + KEEP_SECONDS)
    return question


def words_so_far(user_text):
    """Your own words about this trip, including the ones before the question."""
    return " ".join(w for w in (_open().get("said"), english(user_text)) if w)


def answer(user_text):
    """The completed arguments if this message answers the open question, or {"stop": True},
    or None if it's about something else."""
    trip = _open()
    if not trip or len(user_text) > 80:
        return None
    text = english(user_text)
    if _CANCEL.fullmatch(text.strip(" .!")):
        return {"stop": True} if is_asking() else None
    known = {k: trip[k] for k in ("kind", "from", "to", "people") if trip.get(k)}
    if trip["asking"] == "day":      # the links were already shown, so only a bare date belongs here
        rest = [w for w in _plain(text).replace("|", " ").split() if w not in _NOT_PLACE]
        changed = re.sub(search.DATE_PATTERN, "", text, flags=re.I) != text
        return known if changed and not rest else None
    if _ELSEWHERE.search(text) or re.match(r"(?:what|who|how|when|where|which|tell|i'm|yes|no|ok|okay|thanks?|hi|hello)\b", text):
        return None
    found = _VEHICLE.findall(text)
    if len(found) == 1:
        known["kind"] = _KINDS[found[0]]
    start, to = _route(text)
    if not start and not to:
        named = _named_cities(text)
        if not named and trip["asking"] == "place" and not found:
            words = _plain(text).replace("|", " ").split()
            named = [" ".join(words)] if words and len(words) <= 2 and all(map(_is_word, words)) else []
        if len(named) > 1:
            start, to = named[:2]
        elif named:
            start, to = ("", named[0]) if not known.get("to") else (named[0], "")
    if not (start or to or found):
        return None
    if start:
        known["from"] = start
    if to:
        known["to"] = to
    if _people(text):
        known["people"] = _people(text)
    return known


def place(value):
    """A place given by the AI model, or "" if it filled the field with something else."""
    name = search.city_name(value)
    return "" if not name or all(w in _NOT_PLACE for w in name.split()) else name
