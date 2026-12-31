"""
Wolfex Assistant - Timed Reminders
Understands "remind me to call mom at 5 pm" / "remind me in 20 minutes to stretch",
saves the due time with the task (tasks.py), and alerts once while Wolfex is running.
Reminders that came due while Wolfex was closed are reported at the next start.

Times are only read from the start or end of the request, so a time in the middle of
the description ("remind me to email the 5 pm crew") is left alone. Every confirmation
repeats the exact day and time, so a wrong guess is visible right away.
"""

import re
import threading
from datetime import datetime, timedelta

import tasks

# --- Guesses you can change ---
DEFAULT_HOUR = 9            # "remind me tomorrow to ..." with no time
PART_OF_DAY_HOURS = {"morning": 9, "afternoon": 15, "evening": 18, "night": 20}
LATE_AFTER_SECONDS = 120    # later than this counts as "missed" (app closed / PC asleep)
CHECK_EVERY_SECONDS = 1

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july",
          "august", "september", "october", "november", "december"]
NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty five": 45,
    "forty-five": 45, "fifty": 50, "sixty": 60, "ninety": 90,
}
UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}

_WORDS = "|".join(sorted(NUMBER_WORDS, key=len, reverse=True))
_NUM = rf"(?:\d+(?:\.\d+)?|{_WORDS})"
_UNIT = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)"
_AMOUNT = rf"(?:half an hour|{_NUM}\s*{_UNIT}(?: and a half)?)"
_DURATION = rf"{_AMOUNT}(?:(?:\s*,\s*|\s+and\s+|\s+){_AMOUNT})*"
_RELATIVE = rf"(?:(?:in|after)\s+{_DURATION}|{_DURATION}\s+from now)"

_AMPM = r"(?:\s*[ap]\.?m\b\.?)"
_HOUR_WORDS = "one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"
_CLOCK = (rf"(?:(?:(?:at|by|for)\s+)?(?:\d{{1,2}}(?:[:.\s]\d{{2}})?{_AMPM}|(?:{_HOUR_WORDS}){_AMPM}|"
          rf"\d{{1,2}}:\d{{2}}|noon|midnight)"
          rf"|at\s+(?:\d{{1,2}}(?:[:.]\d{{2}})?|{_HOUR_WORDS})(?:\s+o'?clock)?)")

_PART = r"(?:morning|afternoon|evening|night)"
_MONTH = "|".join(MONTHS + [m[:3] for m in MONTHS] + ["sept"])
_DAY = (rf"(?:(?:(?:on|for)\s+)?(?:day after tomorrow|the day after tomorrow|today|tonight|"
        rf"tomorrow(?:\s+{_PART})?|this\s+(?:morning|afternoon|evening)|"
        rf"(?:(?:this|next|coming)\s+)?(?:{'|'.join(WEEKDAYS)})(?:\s+{_PART})?|"
        rf"\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:{_MONTH})|"
        rf"(?:{_MONTH})\s+\d{{1,2}}(?:st|nd|rd|th)?)"
        rf"|in the\s+(?:morning|afternoon|evening))")

_WHEN = (rf"(?:{_RELATIVE}|{_DAY}(?:\s*,\s*|\s+){_CLOCK}|{_CLOCK}(?:\s*,\s*|\s+){_DAY}|"
         rf"{_DAY}|{_CLOCK})")

_POLITE = (r"(?:(?:hey|hi|ok|okay|please|wolfex|jarvis|also|and|can you|could you|"
           r"will you|would you)[\s,]+)*")
_REQUEST_RE = re.compile(
    rf"^\s*{_POLITE}(?:(?P<before>{_WHEN})[\s,]+{_POLITE})?"
    rf"(?P<verb>remind me|(?:set|create|add|make) (?:a |me a )?reminder)\b[\s,:]*(?P<body>.*)$",
    re.I | re.S)
_LEADING_WHEN_RE = re.compile(rf"^(?P<when>{_WHEN})(?=$|[\s,:.!?])[\s,:]*(?P<rest>.*)$", re.I | re.S)
_TRAILING_WHEN_RE = re.compile(rf"^(?P<rest>.*?)(?:^|[\s,]+)(?P<when>{_WHEN})[\s.!?]*$", re.I | re.S)
_TRAILING_POLITE_RE = re.compile(r"[\s,]+(?:please|thanks|thank you)[\s.!]*$", re.I)
_LINK_RE = re.compile(r"^(to|that|about|for|of)\b\s*", re.I)
_REPEAT_RE = re.compile(r"\b(every|each|daily|weekly|monthly|everyday)\b", re.I)
_LIST_RE = re.compile(
    r"^\s*(?:(?:what are|what're|show|show me|list|tell me)\s+)?(?:all\s+)?my reminders[\s.?!]*$"
    r"|^\s*(?:list|show)(?: me)?(?: all)?(?: the)? reminders[\s.?!]*$", re.I)


# ---------------------------------------------------------------- understanding times
def _number(word):
    word = word.lower()
    return float(NUMBER_WORDS[word]) if word in NUMBER_WORDS else float(word)


def _duration(text):
    total = 0.0
    for m in re.finditer(rf"(?P<half>half an hour)|(?P<n>{_NUM})\s*(?P<u>{_UNIT})(?P<extra> and a half)?",
                         text, re.I):
        if m.group("half"):
            total += 1800
        else:
            amount = _number(m.group("n")) + (0.5 if m.group("extra") else 0)
            total += amount * UNIT_SECONDS[m.group("u")[0].lower()]
    return timedelta(seconds=total)


def _read_when(text, now):
    """Splits a matched time phrase into {'at'} or {'day', 'part', 'clock'}."""
    low = re.sub(r"\s+", " ", text.lower().strip())
    if re.fullmatch(_RELATIVE, low):
        return {"at": now + _duration(low)}

    out = {}
    day_match = re.search(rf"\b{_DAY}\b", low)
    if day_match:
        phrase = day_match.group(0)
        out["day"], out["part"], out["day_name"] = _read_day(phrase, now)
        low = low.replace(phrase, " ", 1)
    clock_match = re.search(_CLOCK, low)
    if clock_match:
        out["clock"] = _read_clock(clock_match.group(0))
    return out


def _read_day(phrase, now):
    """Returns (date or None, part of day or None, kind)."""
    today = now.date()
    part = next((p for p in PART_OF_DAY_HOURS if re.search(rf"\b{p}\b", phrase)), None)
    if "day after tomorrow" in phrase:
        return today + timedelta(days=2), part, "date"
    if "tomorrow" in phrase:
        return today + timedelta(days=1), part, "date"
    if "tonight" in phrase:
        return today, "night", "today"
    if "today" in phrase or "this " in phrase and part and not any(d in phrase for d in WEEKDAYS):
        return today, part, "today"
    for i, name in enumerate(WEEKDAYS):
        if name in phrase:
            ahead = (i - today.weekday()) % 7
            if ahead == 0 and "next" in phrase:
                ahead = 7
            return today + timedelta(days=ahead), part, "weekday"
    m = re.search(rf"\b({_MONTH})\b", phrase)
    if m:
        month = next(i for i, name in enumerate(MONTHS, 1) if name.startswith(m.group(1)[:3]))
        day = int(re.search(r"\d+", phrase).group(0))
        # ValueError for "31 February" is handled by the caller
        date = datetime(now.year, month, day).date()
        return date, part, "month"
    return None, part, "next"   # "in the morning"


def _read_clock(text):
    """Returns (hour, minute, exact) - exact is False when am/pm wasn't said."""
    if "noon" in text:
        return 12, 0, True
    if "midnight" in text:
        return 24, 0, True
    m = re.search(rf"(\d{{1,2}}|{_HOUR_WORDS})(?:[:.\s](\d{{2}}))?\s*([ap])?", text.split(" ", 1)[1]
                  if re.match(r"(?:at|by|for) ", text) else text)
    raw, minute, half = m.group(1), int(m.group(2) or 0), m.group(3)
    hour = int(_number(raw))
    if minute > 59 or hour > 23 or (half and not 1 <= hour <= 12):
        raise ValueError("not a clock time")
    if half:
        return hour % 12 + (12 if half == "p" else 0), minute, True
    return hour, minute, hour > 12 or hour == 0 or raw.startswith("0")


def _resolve(when, now):
    """Turns the parts into a datetime. Raises ValueError if it's already past or impossible."""
    if "at" in when:
        return when["at"]

    day, part, kind = when.get("day"), when.get("part"), when.get("day_name")
    clock = when.get("clock")
    if clock is None:
        hour, minute, exact = PART_OF_DAY_HOURS.get(part, DEFAULT_HOUR), 0, True
    else:
        hour, minute, exact = clock

    def on(date, h):
        return datetime(date.year, date.month, date.day) + timedelta(hours=h, minutes=minute)

    if not exact and part:
        if part == "night" and (hour == 12 or hour < 5):
            hour = 24 if hour == 12 else hour + 24      # "tonight at 1" is after midnight
        elif part == "morning":
            hour %= 12
        else:
            hour = hour % 12 + 12
    elif not exact:
        choices = sorted({hour % 12, hour % 12 + 12})
        if day is None or day == now.date():
            coming = [on(now.date(), h) for h in choices if on(now.date(), h) > now]
            if coming:
                return coming[0]
        if day is None:
            return on(now.date() + timedelta(days=1), choices[0])
        hour = hour if 7 <= hour <= 12 else hour + 12   # another day: 7-11 am, 12-6 pm

    due = on(day or now.date(), hour)
    if due <= now:
        if day is None:
            due += timedelta(days=1)
        elif kind == "weekday":
            due += timedelta(days=7)
        elif kind == "month":
            due = due.replace(year=due.year + 1)
        else:
            raise ValueError(f"{describe_time(due, now)} has already passed")
    return due


def _usable(when):
    """'today' on its own doesn't say when to alert."""
    return bool(when) and ("at" in when or "clock" in when or when.get("part") is not None
                           or when.get("day_name") not in (None, "today"))


def _merge(first, second):
    """Combines 'tomorrow' + 'at 5 pm'. Returns None if they don't fit together."""
    if "at" in first or "at" in second:
        return None
    for a, b in ((first, second), (second, first)):
        if "clock" not in a and "clock" in b and "day" not in b:
            return {**a, **b}
    return None


def parse_request(user_text, now=None):
    """
    Returns None if this isn't a reminder request, otherwise
    {'description', 'due' (datetime or None), 'error' (str or None), 'repeats' (bool)}.
    """
    now = now or datetime.now()
    m = _REQUEST_RE.match(user_text)
    if not m:
        return None
    body = _TRAILING_POLITE_RE.sub("", m.group("body")).strip()
    result = {"due": None, "error": None, "repeats": bool(_REPEAT_RE.search(body))}
    due = None
    try:
        when = _read_when(m.group("before"), now) if m.group("before") else {}
        if not when:
            lead = _LEADING_WHEN_RE.match(body)
            if lead:
                when, body = _read_when(lead.group("when"), now), lead.group("rest")

        link = _LINK_RE.match(body)
        link_word = link.group(1).lower() if link else ""

        tail = _TRAILING_WHEN_RE.match(body)
        if tail:
            tail_when = _read_when(tail.group("when"), now)
            merged = _merge(when, tail_when) if when else tail_when
            if merged and _usable(merged):
                when, body = merged, tail.group("rest")

        if _usable(when):
            due = _resolve(when, now)
    except (ValueError, OverflowError) as e:
        passed = "already passed" in str(e)
        result["error"] = str(e) if passed else "I couldn't work out that time"
        result["description"] = ""
        return result

    # "remind me what we said" / "remind me about X" with no time is a question for the brain.
    if due is None and link_word != "to" and "reminder" not in m.group("verb").lower():
        return None

    description = _LINK_RE.sub("", body).strip(" \t\n,.!?")
    if due:   # "every monday at 7" leaves a dangling "every"
        description = re.sub(r"\s+(?:every|each)$", "", description, flags=re.I)
    result["description"] = description[:1].upper() + description[1:]
    result["due"] = due.replace(microsecond=0) if due else None
    return result


def is_request(user_text):
    return parse_request(user_text) is not None


# ---------------------------------------------------------------- talking to the user
def describe_time(due, now=None):
    now = now or datetime.now()
    clock = due.strftime("%I:%M %p").lstrip("0")
    days = (due.date() - now.date()).days
    if days in (-1, 0, 1):
        return f"{ {-1: 'yesterday', 0: 'today', 1: 'tomorrow'}[days] } at {clock}"
    year = f" {due.year}" if due.year != now.year else ""
    return f"{due.strftime('%A')} {due.day} {due.strftime('%B')}{year} at {clock}"


def handle_reminder_command(user_text):
    """Returns a reply if this was about reminders, otherwise None."""
    if _LIST_RE.match(user_text):
        return tasks.list_pending_tasks()
    now = datetime.now()
    request = parse_request(user_text, now)
    if request is None:
        return None
    if request["error"]:
        return f"{request['error'][:1].upper()}{request['error'][1:]}, so I haven't set a reminder. When should I remind you?"
    if not request["description"] and request["due"] is None:
        return "What should I remind you about, and when?"

    description = request["description"] or "Reminder"
    if request["due"] is None:
        tasks.add_task(description)
        return (f"I saved \"{description}\" to your tasks, but without a time I won't alert you. "
                f"To get an alert, ask again with a time, like \"at 5 pm\" or \"in 20 minutes\".")
    tasks.add_task(description, due_at=request["due"])
    reply = f"Okay, I'll remind you {describe_time(request['due'], now)}: {description}"
    if request["repeats"]:
        reply += "\nI can't repeat reminders yet, so this will alert only once."
    return reply


def alert_text(due_tasks, now=None):
    """One message for everything that just came due."""
    now = now or datetime.now()
    lines = []
    for t in due_tasks:
        due = datetime.fromisoformat(t["due_at"])
        if (now - due).total_seconds() > LATE_AFTER_SECONDS:
            lines.append(f"Missed reminder: {t['description']} (was due {describe_time(due, now)})")
        else:
            lines.append(f"Reminder: {t['description']}")
    return "\n".join(lines)


# ---------------------------------------------------------------- alerting
def check_once(on_alert, now=None):
    """Alerts for everything due. Each reminder is marked as alerted on disk BEFORE
    on_alert runs, so a restart can never alert for it twice."""
    now = now or datetime.now()
    due = tasks.claim_due_tasks(now)
    if due:
        on_alert(alert_text(due, now))
    return len(due)


def start_watcher(on_alert):
    """Checks for due reminders in the background. Returns an Event; set it to stop."""
    stop = threading.Event()

    def run():
        while not stop.is_set():
            try:
                check_once(on_alert)
            except Exception as e:
                print(f"[Reminder error, retrying]: {e}")
            stop.wait(CHECK_EVERY_SECONDS)

    threading.Thread(target=run, name="wolfex-reminders", daemon=True).start()
    return stop
