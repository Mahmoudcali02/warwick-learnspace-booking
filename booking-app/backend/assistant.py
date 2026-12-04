"""Ask Washington Space: turns a typed sentence into a room search.

understand() tries an AI model first when one is set up (ANTHROPIC_API_KEY), then checks every value it
returns. Anything missing or not believable is filled in by parse(), a built in reader that needs no
internet. The free rooms themselves always come from BookingService, never from the model."""
import json
import os
import re
import urllib.request
from datetime import date, datetime, time, timedelta

from .config import RESOURCE_TYPES

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
           "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
PLACES = ["learning grid", "library", "wmg", "engineering", "computer science", "makerspace", "imc"]
PARTS_OF_DAY = {"morning": (10, 12), "afternoon": (14, 16), "evening": (18, 20), "lunchtime": (12, 13)}

# words that point to a type of space, checked in this order
TYPE_WORDS = [
    (("laptop", "vr", "headset", "equipment", "borrow"), "Equipment"),
    (("computer", "lab", "pc", "pcs"), "Computer lab"),
    (("lecture", "theatre"), "Lecture room"),
    (("support", "help with", "drop in", "tutor"), "Support session"),
    (("group", "team", "us", "we"), "Group space"),
    (("study", "quiet", "seminar", "revise", "revision", "pod"), "Study room"),
]
FIELDS = ("type_name", "people", "day", "start", "end", "place", "accessible", "quiet", "room_code")


def _words(text: str) -> str:
    text = re.sub(r"\b(?:noon|midday)\b", "12pm", text.lower())          # but not "afternoon"
    for word, number in NUMBERS.items():
        text = re.sub(rf"\b{word}\b", str(number), text)
    return text


def _hour(h: int, m: int, suffix: str | None, assume_pm: bool) -> time | None:
    if suffix == "pm" and h < 12:
        h += 12
    elif suffix == "am" and h == 12:
        h = 0
    elif suffix is None and assume_pm and 1 <= h <= 7:
        h += 12                                   # "2 to 4" means the afternoon
    return time(h, m) if 0 <= h <= 23 and 0 <= m <= 59 else None


def _day(text: str, today: date) -> date | None:
    if "day after tomorrow" in text:
        return today + timedelta(days=2)
    if "tomorrow" in text:
        return today + timedelta(days=1)
    if "today" in text or "tonight" in text:
        return today
    for i, name in enumerate(WEEKDAYS):
        if re.search(rf"\b{name[:3]}(?:s|{name[3:]})?\b", text):
            ahead = (i - today.weekday()) % 7 or 7                           # the next one coming
            if re.search(rf"\bnext\s+{name[:3]}", text) and ahead < 7 and i > today.weekday() and today.weekday() >= 4:
                ahead += 7                                                       # said late in the week
            return today + timedelta(days=ahead)
    match = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    if match:
        return date(*map(int, match.groups()))
    match = (re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(MONTHS) + r")[a-z]*", text)
             or re.search(r"\b(" + "|".join(MONTHS) + r")[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?\b", text))
    if match:
        a, b = match.groups()
        day, month = (int(a), MONTHS.index(b) + 1) if a.isdigit() else (int(b), MONTHS.index(a) + 1)
    else:
        match = re.search(r"\b(\d{1,2})/(\d{1,2})\b", text)
        if not match:
            return None
        day, month = map(int, match.groups())
    try:
        found = date(today.year, month, day)
    except ValueError:
        return None
    return found if found >= today else date(today.year + 1, month, day)


def _times(text: str) -> tuple:
    clock = r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?"
    match = re.search(rf"\b{clock}\s*(?:to|-|until|till)\s*{clock}\b", text)
    if match:
        h1, m1, s1, h2, m2, s2 = match.groups()
        end = _hour(int(h2), int(m2 or 0), s2, assume_pm=True)
        start = _hour(int(h1), int(m1 or 0), s1 or (s2 if s2 == "am" else None), assume_pm=True)
        if start and end and start >= end and s1 is None and start.hour < 12:
            start = time(start.hour + 12, start.minute) if start.hour + 12 < end.hour else start
        if start and end and end <= start and end.hour < 12:
            end = time(end.hour + 12, end.minute)       # "11-1" means 11am to 1pm
        return start, end
    not_a_time = r"(?!\s*(?:hours?|hrs?|h\b|mins?|minutes|people|persons|students|friends|mates|of us|ppl|seats))"
    match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", text) or re.search(r"\b(\d{1,2}):(\d{2})()\b", text) \
        or re.search(rf"\b(?:at|from|after|around)\s+{clock}\b{not_a_time}", text)
    if match:
        h, m, suffix = match.groups()
        start = _hour(int(h), int(m or 0), suffix or None, assume_pm=True)
        if start is None:
            return None, None
        length = re.search(r"(\d+(?:\.5)?)\s*(?:hours?|hrs?|h\b)", text)
        minutes = re.search(r"(\d+)\s*(?:mins?|minutes)", text)
        span = timedelta(hours=float(length.group(1))) if length else \
            timedelta(minutes=int(minutes.group(1))) if minutes else timedelta(hours=1)
        end = (datetime.combine(date.today(), start) + span).time()
        return start, end
    for part, (a, b) in PARTS_OF_DAY.items():
        if part in text:
            return time(a), time(b)
    return None, None


def _people(text: str) -> int | None:
    if re.search(r"\b(just me|myself|on my own|alone|by myself)\b", text):
        return 1
    friends = re.search(r"\bwith\s+(\d+)\s*(?:friends|mates|others|people|classmates)\b", text)
    if friends:
        return int(friends.group(1)) + 1                  # "me and 3 friends" is 4 people
    for pattern in (r"\b(\d+)\s*(?:people|persons|students|of us|ppl|seats)\b", r"\bgroup of\s*(\d+)\b",
                    r"\bfor\s+(\d+)\b(?!\s*(?:hours?|hrs?|h\b|mins?|minutes|am|pm|:|\.|to\b|-))"):
        match = re.search(pattern, text)
        if match:
            return int(match.group(1))
    return None


def parse(text: str, today: date) -> dict:
    """Everything the sentence says, and nothing it does not. Missing parts are left out."""
    text = _words(text)
    found = {}
    ref = re.search(r"\b(room|pod|space|lab|theatre)\s+([a-z]?\d+(?:\.\d+)?)\b"
                    r"(?!\s*(?:people|persons|of us|students|ppl|seats|hours?|friends|mates))", text)
    if ref:
        found["room_ref"] = f"{ref.group(1)} {ref.group(2)}"           # checked against the real room list
    code = re.search(r"\b([a-z]{1,3}\s?)?(\d{1,2}\.\d{2})\b", text)
    if code:
        found["room_code"] = code.group(2)
        text = text.replace(code.group(0), " ")
    for words, type_name in TYPE_WORDS:
        if any(re.search(rf"\b{w}\b", text) for w in words):
            found["type_name"] = type_name
            break
    if re.search(r"\bquiet\b", text):
        found["quiet"] = True
    if re.search(r"step free|wheelchair|accessible|\blift\b", text):
        found["accessible"] = True
    for place in PLACES:
        if place in text:
            found["place"] = "learning grid" if place == "learning grid" else place
            break
    day = _day(text, today)
    if day:
        found["day"] = day
    people = _people(text)
    if people:
        found["people"] = people                          # the seat count then picks rooms big enough
    months = "|".join(MONTHS)
    no_dates = re.sub(rf"\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b\d{{1,2}}/\d{{1,2}}\b|\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{months})[a-z]*"
                      rf"|\b(?:{months})[a-z]*\s+\d{{1,2}}(?:st|nd|rd|th)?\b", " ", text)   # so 11-25 is not a time
    start, end = _times(no_dates)
    if start and end and end > start:
        found["start"], found["end"] = start, end
    return found


def merge(previous: dict, new: dict) -> dict:
    """A follow up such as "what about Friday?" keeps everything else from before."""
    merged = dict(previous or {})
    merged.update({k: v for k, v in new.items() if v is not None})
    return merged


# the optional AI model
PROMPT = """You turn a request to book a university space into JSON. Today is {today} ({weekday}).
Return only a JSON object with these keys, using null when the person did not say:
type_name: one of {types}
people: whole number of people
day: YYYY-MM-DD
start: HH:MM (24 hour)
end: HH:MM (24 hour). If only a start is given, one hour later.
place: one of {places}
accessible: true if they need step free access
quiet: true if they want somewhere quiet"""


def claude(text: str, today: date) -> dict:
    """Asks Claude to read the sentence. Only the sentence is sent, never who is asking."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise LookupError("no API key")
    body = {"model": os.environ.get("BOOKING_AI_MODEL", "claude-haiku-5-5"), "max_tokens": 200,
            "system": PROMPT.format(today=today.isoformat(), weekday=today.strftime("%A"),
                                    types=", ".join(RESOURCE_TYPES), places=", ".join(PLACES)),
            "messages": [{"role": "user", "content": text[:300]}]}
    request = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(body).encode(),
                                     headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                                              "content-type": "application/json"})
    with urllib.request.urlopen(request, timeout=8) as response:
        reply = json.loads(response.read())["content"][0]["text"]
    return json.loads(reply[reply.index("{"): reply.rindex("}") + 1])


def _checked(raw: dict, today: date) -> dict:
    """Keeps only values that make sense. A model can be wrong, so nothing is trusted blindly."""
    found = {}
    if raw.get("type_name") in RESOURCE_TYPES:
        found["type_name"] = raw["type_name"]
    if isinstance(raw.get("people"), int) and 1 <= raw["people"] <= 300:
        found["people"] = raw["people"]
    try:
        day = date.fromisoformat(str(raw.get("day")))
        if today <= day <= today + timedelta(days=365):
            found["day"] = day
    except ValueError:
        pass
    try:
        start, end = time.fromisoformat(str(raw.get("start"))), time.fromisoformat(str(raw.get("end")))
        if start < end:
            found["start"], found["end"] = start, end
    except ValueError:
        pass
    if raw.get("place") in PLACES:
        found["place"] = raw["place"]
    for flag in ("accessible", "quiet"):
        if raw.get(flag) is True:
            found[flag] = True
    return found


def understand(text: str, today: date, ai=None) -> dict:
    """The AI reading when there is one, with the built in reading filling any gaps."""
    rules = parse(text, today)
    if ai is None and os.environ.get("ANTHROPIC_API_KEY"):
        ai = claude
    if ai is None:
        return rules
    try:
        from_ai = _checked(ai(text, today), today)
    except Exception:                                  # no internet, no credit, a bad reply: carry on
        return rules
    return merge(rules, from_ai)


def save_criteria(criteria: dict) -> dict:
    """The search so far, written as text so it fits in the signed session cookie."""
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in criteria.items()}


def load_criteria(saved: dict) -> dict:
    loaded = dict(saved or {})
    if isinstance(loaded.get("day"), str):
        loaded["day"] = date.fromisoformat(loaded["day"])
    for key in ("start", "end"):
        if isinstance(loaded.get(key), str):           # a time (10:00) or, for a pending booking, a date and time
            text = loaded[key]
            loaded[key] = datetime.fromisoformat(text) if "T" in text else time.fromisoformat(text)
    return loaded
