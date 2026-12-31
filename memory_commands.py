"""
Wolfex Assistant - Memory command detection
Decides whether a message is a clear request to save, delete or correct a long-term
memory. Everything else (questions, small talk) returns None and goes to the normal
conversation, which already looks up relevant memories.

The rule throughout: a request has to be phrased as a request. "Remember that ..." saves,
"do you remember ...?" does not. "Forget that ..." deletes, "there is no ..." does not.
Tanglish is covered too: "... nyabagam vechuko", "... marandhudu", "... remember pannu".
"""

import re

import memory

# Words people put before or after a request without changing its meaning.
_LEAD = (r"(?:(?:hey|hi|ok|okay|so|and|also|now|well|seri|dei|please|pls|kindly|just|"
         r"wolfex|jarvis|machi|machan|da|bro)\b[\s,.!:]*)*")
_TAIL = r"(?:[\s,]+(?:please|pls|da|di|dei|machi|machan|bro|ok|okay|seri|wolfex|thanks))*[\s.!]*"

# "can you remember ..." can be a request or a question, so it is checked separately.
_ASKING = r"(?P<asking>(?:can|could|would|will) you\s+(?:please\s+|kindly\s+)?)"
_TELLING = (r"(?:(?:i want|i need|i'd like|i would like) you to|make sure (?:that )?you|"
            r"(?:you )?(?:should|must)(?: always)?|always)\s+")

_THING_POINTERS = {"it", "this", "that", "them", "these", "those", "me", "us",
                   "idha", "idhu", "adha", "adhu", "itha", "ithu", "atha", "athu",
                   "naan solradha", "naan sonnadha"}

_SAVE = re.compile(
    rf"^{_LEAD}(?:{_ASKING}|{_TELLING})?(?:please\s+)?remember\b(?P<rest>.*)$", re.I | re.S)
_SAVE_AFTER_CLAUSE = re.compile(
    r"[.!;,]\s*(?:(?:and|so|also|please|but)\s+)*remember that\s+(?P<rest>\S.*)$", re.I | re.S)
_SAVE_PREVIOUS = re.compile(
    rf"^(?P<fact>.+?)\s*[.!;,]\s*(?:(?:and|so|please)\s+)*remember (?:that|this|it){_TAIL}$",
    re.I | re.S)
_DONT_FORGET = re.compile(
    rf"^{_LEAD}(?:do not|don't|dont|never)\s+(?:ever\s+)?forget\s+"
    r"(?P<rest>(?:that|my|our|i|i'm|en)\b.*)$", re.I | re.S)

_FORGET = re.compile(
    rf"^{_LEAD}(?:{_ASKING}|{_TELLING})?(?:please\s+)?(?:"
    r"forget (?:that|about)\s+(?P<a>.+)|"
    r"forget (?P<b>(?:my|our|en|ennoda)\s+.+)|"
    r"forget (?P<d>(?:the|what i (?:said|told you) about)\s+.+)|"
    r"(?:remove|delete|erase) (?:the |my |that )?memory\s+(?:(?:about|of|that)\s+)?(?P<c>.+)"
    r")$", re.I | re.S)
_FORGET_ALL = re.compile(
    rf"^{_LEAD}(?:forget everything you know about me|forget all my memories|wipe your memory)"
    rf"{_TAIL}$", re.I)
_FORGET_EVERYTHING = re.compile(rf"^{_LEAD}forget (?:about )?everything{_TAIL}$", re.I)

# Statements that may mean a memory is out of date. These never delete anything.
_NO_LONGER = re.compile(rf"^{_LEAD}there(?:'s| is) no (?:more )?(?P<topic>.+)$", re.I | re.S)
_THATS_WRONG = re.compile(
    rf"^{_LEAD}(?:that's|thats|that is) (?:wrong|not right|incorrect)[,:.]?\s+(?P<topic>.+)$",
    re.I | re.S)

_CORRECTION = re.compile(
    rf"^{_LEAD}(?:actually|correction)[,:]?\s+(?P<new>.+?),?\s+not\s+(?P<old>.+)$", re.I | re.S)
_CORRECTION_INSTEAD = re.compile(
    rf"^{_LEAD}(?:actually|correction)[,:]?\s+(?P<topic>.+?)\s+instead is\s+(?P<value>.+)$",
    re.I | re.S)

# --- Tanglish. Spelling varies a lot, so each word accepts its common forms. ---
_MEMORY_WORD = r"(?:(?:gny|gn|ny|nj|n)y?a{1,2}[bpv]h?a{1,2}gam(?:a{1,2})?|ninaivu?(?:la|le)?)"
_DO = r"pann(?:u|unga|idu|idunga|iru|irunga|[iu]kk?o(?:nga)?|i\s+v[ae]c?ch[iu]kk?o(?:nga)?)"
_DONT_DO = r"pann(?:i)?(?:adh?a|atha|aadha|aatha|idadh?a|idatha)(?:nga|dhinga|thinga)?"
_TA_SAVE = (rf"(?:{_MEMORY_WORD}\s+v[ae]c?ch[iu]kk?[oa](?:nga)?|remember\s+{_DO}|"
            rf"forget\s+{_DONT_DO}|"
            r"mara(?:kk?a|ndh?u(?:da|ra)|nthu(?:da|ra))(?:dha|tha|dhe|the|dhinga|thinga))")
_TA_FORGET = (rf"(?:mara(?:ndh?|nth)(?:udu|uru|idu|iru)(?:nga)?|forget\s+{_DO}|"
              rf"memory\s*(?:ya|la irundhu|la irunthu)?\s*(?:delete|remove|erase)\s+{_DO})")
_TA_SAVE_END = re.compile(rf"^(?P<fact>.*?)[\s,.:;]*\b{_TA_SAVE}{_TAIL}$", re.I | re.S)
_TA_SAVE_START = re.compile(rf"^{_LEAD}{_TA_SAVE}\b[\s,.:;]+(?P<fact>.+)$", re.I | re.S)
_TA_FORGET_END = re.compile(rf"^(?P<topic>.*?)[\s,.:;]*\b{_TA_FORGET}{_TAIL}$", re.I | re.S)
_TA_JOINER = re.compile(r"\s+(?:nu|nnu|enru|endru|-?a{1,2}|pathi|patti|idha|adha|itha|atha)$", re.I)

_QUESTION_WORD = re.compile(
    r"^(?:what|when|where|who|whose|why|how|which|if|whether|enna|eppo|enga|yaaru?|epdi|eppadi)"
    r"(?:'s)?\b", re.I)
_QUESTION_START = re.compile(
    r"^(?:do|does|did|don't you|didn't you|have|has|is|are|was|were|what|when|where|who|why|how|"
    r"which)\b", re.I)
_TAG_QUESTION = re.compile(r"\s*,?\s*(?:ok|okay|alright|right|seri|can you|will you)(?:\s+va)?\s*\?+$",
                           re.I)
_STATEMENT = re.compile(
    r"^(?:i|i'm|im|i've|we|we're|he|she|they|it's|there's|naan|today|tomorrow)\s+\S"
    r"|\S\s*(?:'s|\b(?:is|are|was|were|am|has|have|will|likes?|lives?|works?))\s+\S", re.I)


def _is_bare_topic(fact: str) -> bool:
    """'my birthday' names something without saying anything about it."""
    return re.fullmatch(r"(?:my|our|en|ennoda|the)\s+[\w']+", fact.strip(" .!?"), re.I) is not None


def _save(fact: str):
    fact = fact.strip(" ,:;")
    bare = fact.strip(" .!?")
    if not bare or bare.lower() in _THING_POINTERS:
        return "What should I remember?"
    if _is_bare_topic(bare):
        if memory.find_matches(bare):
            return None  # already known, so let the conversation look it up
        return f"What should I remember about {bare}?"
    return memory.remember(fact)


def _handle_save(text: str):
    m = _SAVE_PREVIOUS.match(text)
    if m and not _QUESTION_START.match(m.group("fact")):
        return _save(m.group("fact"))

    without_tag = _TAG_QUESTION.sub("", text)
    m = _SAVE.match(without_tag)
    if m:
        rest = m.group("rest").strip(" ,:")
        that = re.match(r"(?:that|this)(?=[\s:,]|$)[\s:,]*", rest, re.I)
        body = rest[that.end():] if that else rest
        if that and not body.strip(" .!?"):
            return None if "?" in rest else "What should I remember?"
        if body.strip(" .!?").lower() in ("me", "us"):
            return None
        if not that and _QUESTION_WORD.match(body):
            return None  # "remember where I parked" asks for something
        if m.group("asking"):
            # "can you remember that my birthday is March 3?" saves,
            # "can you remember my birthday?" asks.
            if not _STATEMENT.search(body) or _QUESTION_WORD.match(body):
                return None
            return _save(body.rstrip(" ?"))
        if body.rstrip().endswith("?"):
            return None
        return _save(body)

    m = _DONT_FORGET.match(without_tag)
    if m and not without_tag.endswith("?"):
        return _save(re.sub(r"^that\s+", "", m.group("rest"), flags=re.I))

    m = _SAVE_AFTER_CLAUSE.search(text)
    if m and not text.endswith("?") and not _QUESTION_START.match(text):
        return _save(m.group("rest"))
    return None


def _handle_tanglish(text: str, forget):
    if text.endswith("?"):
        return None
    for pattern in (_TA_SAVE_START, _TA_SAVE_END):
        m = pattern.match(text)
        if m:
            fact = re.sub(rf"^{_LEAD}", "", m.group("fact"), flags=re.I)
            return _save(_TA_JOINER.sub("", fact))
    m = _TA_FORGET_END.match(text)
    if m:
        topic = _TA_JOINER.sub("", re.sub(rf"^{_LEAD}", "", m.group("topic"), flags=re.I)).strip(" ,.")
        if not topic or topic.lower() in _THING_POINTERS:
            return None  # "adha marandhudu" is just "never mind"
        return forget(topic)
    return None


def is_forget_all(user_text: str) -> bool:
    """True for a clear request to delete every memory."""
    return _FORGET_ALL.match(user_text.strip().replace("\u2019", "'")) is not None


_ASKS_OR_RECALLS = re.compile(
    r"\b(?:do|did|don't|didn't|does)\s+(?:you|u)\s+(?:still\s+)?remember\b"
    r"|\bwhat (?:do|did) you remember\b"
    rf"|^{_LEAD}you\s+(?:still\s+)?remember\b"
    r"|\bi\s+(?:(?:still|always|just)\s+)?(?:(?:don't|dont|can't|cant|cannot|didn't|couldn't)\s+)?remember\b", re.I)
_SAVE_WORD = re.compile(rf"\b(?:remember|forget|keep in mind|note|save)\b|\b{_MEMORY_WORD}", re.I)


def is_recall_question(user_text: str) -> bool:
    """
    True for messages that only ask about a memory, such as "do you remember my birthday?" or
    "en birthday nyabagam irukka?". They need an answer, never an action.
    """
    text = _TAG_QUESTION.sub("", user_text.strip().replace("\u2019", "'"))
    if re.search(r"\b(?:and|then|also)\b|[.;]\s+\S", text, re.I):
        return False    # may also ask for something else, so the model decides
    if _ASKS_OR_RECALLS.search(text):
        return True
    asks = text.endswith("?") or re.search(r"\birukk?a\W*$", text, re.I)
    names_memory = re.search(rf"\bremember\b|\b{_MEMORY_WORD}", text, re.I)
    return bool(asks and names_memory and not _STATEMENT.search(text.partition("remember")[2]))


def reason_not_to_save(user_text: str, fact: str):
    """
    Checks a save chosen by the AI model, which may mistake "do you remember my birthday?"
    for a request to save. Returns what to say instead, or None if saving is fine.
    """
    if _is_bare_topic(fact):
        return f"I haven't saved anything. What should I remember about {fact.strip(' .!?')}?"
    text = user_text.strip().replace("\u2019", "'")
    if _ASKS_OR_RECALLS.search(text):
        return "I haven't saved anything, because that was not a request to remember something."
    without_tag = _TAG_QUESTION.sub("", text)
    if without_tag.endswith("?") and not (_SAVE_WORD.search(text) and _STATEMENT.search(fact)):
        return "I haven't saved anything, because that was a question."
    return None


def handle_memory_command(user_text: str, forget=None, update=None):
    """
    Returns a reply if the message was a clear memory request, otherwise None.
    forget(topic) and update(new_fact, old_detail) carry out deletions and corrections.
    brain.py passes versions that ask for approval first.
    """
    forget = forget or memory.forget_matching
    update = update or memory.update_matching
    text = user_text.strip().replace("\u2019", "'")

    if _FORGET_ALL.match(text):
        return memory.forget_all()
    if _FORGET_EVERYTHING.match(text):
        return ('I haven\'t removed anything. To clear all of it, say '
                '"forget everything you know about me".')

    reply = _handle_tanglish(text, forget)
    if reply is not None:
        return reply

    m = _FORGET.match(text)
    if m and not m.group("asking") and text.endswith("?"):
        m = None
    if m and not m.group("d"):
        topic = (m.group("a") or m.group("b") or m.group("c")).strip()
        if re.match(rf"^{_LEAD}.*\babout\s+(?:it|this|that|them)\W*$", text, re.I):
            return None  # "forget about it"
        return forget(topic)
    if m and m.group("d"):
        # "forget the meeting" may be a request or just talk ("forget the traffic"), so it
        # only counts when a memory matches.
        topic = re.sub(r"^what i (?:said|told you) about\s+", "", m.group("d"), flags=re.I)
        return forget(topic) if memory.find_matches(topic) else None

    if not text.endswith("?"):
        m = _CORRECTION_INSTEAD.match(text)
        if m:
            topic = m.group("topic").strip()
            return update(f"{topic} is {m.group('value').strip()}", topic)
        m = _CORRECTION.match(text)
        if m:
            return update(m.group("new").strip(), m.group("old").strip())
        m = _NO_LONGER.match(text)
        if m:
            return memory.offer_to_forget(m.group("topic"))
        m = _THATS_WRONG.match(text)
        if m:
            return memory.offer_to_forget(m.group("topic"), loose=True)

    return _handle_save(text)
