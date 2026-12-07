"""The Ask Washington Space model, trained on Washington Space's own data.

What it learns from
    the room list: every room's name, number, type, building and department
    the booking rules and help text (the knowledge base below, built from config.Rules)
    real chats: a sentence typed into Ask Washington Space that ended in a booking

What it predicts
    intent    book a space, ask a question, or just chat (hello, thanks)
    type      the kind of space (Study room, Computer lab and so on) or none
    resource  one particular room or item, or none

How
    Sentences become TF-IDF vectors of words and three letter pieces of words, so "pc" and "pcs" or a
    small typo still look alike. Three multinomial logistic regression models (softmax, trained with
    gradient descent) learn from them. Questions are answered by finding the closest help entry
    (cosine similarity), and the answer always comes from that entry, so nothing is made up.

It retrains by itself whenever the rooms, the rules or the learned chats change. 20% of the generated
sentences are kept back for testing, and the accuracy on them is shown on the Analytics page."""
import hashlib
import random
import re
from collections import Counter
from datetime import datetime

import numpy as np

# how people describe each kind of space
TYPE_PHRASES = {
    "Study room": ["study room", "quiet room", "room to study", "somewhere quiet", "quiet space", "place to revise",
                   "revision room", "seminar room", "study space", "quiet pod", "silent room", "somewhere to work",
                   "room to work in", "somewhere to revise", "a desk to study", "quiet place to read"],
    "Computer lab": ["computer lab", "pc lab", "lab with computers", "computer room", "computers", "a pc",
                     "coding lab", "it suite", "pcs", "a computer", "machines to code on", "lab"],
    "Equipment": ["laptop", "a laptop", "vr headset", "headset", "equipment", "kit", "laptop loan",
                  "borrow a laptop", "borrow some equipment", "borrow a headset", "a device"],
    "Support session": ["python support", "stats help", "statistics drop in", "help session", "support session",
                        "a tutor", "drop in session", "one to one help", "coding help", "someone to help me",
                        "help with python", "help with my statistics"],
    "Group space": ["group space", "group room", "team room", "space for my group", "room for our group",
                    "collaboration space", "group study area", "meeting room", "somewhere for the team",
                    "room for our team", "space for a group project", "room for us to meet"],
    "Lecture room": ["lecture room", "lecture theatre", "teaching room", "classroom", "room for a lecture",
                     "room to teach in", "big room for teaching"],
    "none": ["a room", "somewhere", "a space", "anything", "any room", "a place", "anywhere free"],
}
OPENERS = ["", "i need ", "can i book ", "book me ", "is there ", "find me ", "looking for ", "any free ", "i want ",
           "we need ", "get me ", "reserve ", "id like ", "have you got "]
EXTRAS = ["", " tomorrow", " today at 2", " for 4 people", " on friday 10 to 12", " this afternoon",
          " next monday morning", " for 2 hours", " at 3pm", " for me and 3 friends", " wednesday 9 till 11",
          " later today", " on 9 dec", " please", " asap", " for 6 of us"]
FOLLOW_UPS = ["what about friday", "what about 2 to 4", "for 6 people instead", "and tomorrow", "how about monday",
              "any later", "for 3 people", "what about the afternoon", "earlier please", "make it 2 hours"]
PICKS = ["book it", "yes book it", "book the first one", "book the second one", "book the third one", "book that",
         "book this one", "reserve it", "book number 2", "grab the first one", "take the last one", "yes please book it",
         "book the top one", "ill take it", "book that room", "yes book the first", "go ahead and book it",
         "book the last one", "reserve the second", "book 2.04", "book g.12", "book the pod"]
CHAT = ["hi", "hello", "hey", "thanks", "thank you", "cheers", "thanks a lot", "good morning", "who are you",
        "what can you do", "help", "hiya", "ok great", "perfect thanks", "bye", "you are great",
        # everyday English: agreeing, thanking, saying goodbye, small talk, not wanting anything
        "ok", "okay", "alright", "all right", "cool", "fine", "great", "sure", "got it", "i see", "understood",
        "no worries", "no problem", "that is fine", "sounds good", "nice one", "brilliant", "lovely", "awesome",
        "thanks mate", "thank you so much", "many thanks", "much appreciated", "great thanks", "ok thanks",
        "okay thank you", "cheers mate", "ta", "ta very much", "good afternoon", "good evening", "hey there",
        "hello there", "hi there", "howdy", "see you", "see you later", "goodbye", "good night", "have a nice day",
        "take care", "talk later", "never mind", "forget it", "it is fine", "that will do", "that is all",
        "nothing else", "no thanks", "not now", "maybe later", "yes", "yeah", "yep", "no", "nope", "hmm", "oh",
        "oh ok", "oh right", "i know", "makes sense", "fair enough", "good to know", "interesting", "wow", "lol",
        "haha", "nice", "well done", "good bot", "how are you", "how is it going", "whats up", "what's up",
        "are you a robot", "are you a bot", "are you real", "who made you", "tell me a joke", "you are helpful",
        "thank you very much", "perfect", "excellent", "wonderful", "fantastic", "sorry", "my bad", "excuse me",
        "pardon", "one moment", "wait", "hold on", "just checking", "just looking", "testing", "test",
        # compliments about the app
        "i love washington", "i love washington space", "i love this app", "i love this", "i like this app",
        "i like washington", "this app is great", "this app is brilliant", "washington is great",
        "washington space is great", "washington space is brilliant", "you are amazing", "you are awesome",
        "you are so helpful", "this is so cool", "i love the pink theme", "i love the design", "i like the colours",
        "great app", "love it", "love this", "best app ever", "this is brilliant", "well done washington",
        "i like it", "amazing", "this is amazing", "this is great", "this is awesome", "i am impressed",
        "good job", "nice app", "the app looks great", "i love the chatbot", "the chatbot is great",
        # not about booking at all
        "what is the weather", "what is the weather like", "tell me a joke", "who won the football",
        "what is the capital of france", "how old are you", "what is your name", "what is the time",
        "play some music", "i am bored", "i am tired", "how was your day", "what is the meaning of life",
        "do you like pizza", "what is your favourite colour", "sing me a song", "what day is it",
        "who is the prime minister", "where do you live"]
ROOM_QUESTIONS = ["is {r} step free", "how many people fit in {r}", "where is {r}", "how big is {r}",
                  "what is {r}", "does {r} have wheelchair access", "which building is {r} in",
                  "how many seats does {r} have", "tell me about {r}", "is {r} accessible"]


def _hours_text(table: dict) -> str:
    """Opening hours in plain words: "study rooms ... are open all day, support sessions 9:00 to 17:00 ..."."""
    names = {"default": "study rooms, computer labs, group spaces and equipment"}
    parts = []
    for type_name, (opens, closes) in table.items():
        name = names.get(type_name, type_name.lower() + "s")
        parts.append(f"{name} are open all day" if (opens, closes) == (0, 24) else f"{name} {opens}:00 to {closes}:00")
    return ", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else parts[0]


def knowledge(rules) -> list:
    """The help entries, written from the live booking rules so the answers stay true if a rule changes."""
    hours = lambda t: "{:g} hours".format(rules.max_hours_by_type.get(t, rules.max_hours))
    opening = f"In term time, {_hours_text(rules.term_hours)}. In the vacation, {_hours_text(rules.vacation_hours)}."
    return [
        ("Booking length", f"Bookings last from {rules.min_hours:g} hour up to {rules.max_hours:g} hours, on the half "
         f"hour. Computer labs allow up to {hours('Computer lab')} and equipment up to {hours('Equipment')}.",
         ["how long can i book for", "how long can i book a room for", "maximum booking length",
          "how many hours can i book", "can i book for 3 hours", "minimum booking time", "longest booking",
          "can i book all day"]),
        ("Booking ahead", f"You can book up to {rules.max_days_ahead} days ahead.",
         ["how far ahead can i book", "can i book next month", "how early can i book", "book in advance",
          "how many days in advance"]),
        ("Booking limit", f"You can hold up to {rules.max_bookings_per_resource} upcoming bookings for the same space.",
         ["how many bookings can i have", "is there a limit on bookings", "can i book the same room every day",
          "maximum number of bookings"]),
        ("Checking in", f"Scan the QR code on the door when you arrive. Check in opens {rules.check_in_opens_minutes} "
         f"minutes before the start and closes {rules.check_in_grace_minutes} minutes after it.",
         ["how do i check in", "what is the qr code for", "when can i check in", "how do i scan in",
          "where do i scan", "do i need to check in"]),
        ("No shows", f"If nobody checks in within {rules.check_in_grace_minutes} minutes of the start, the booking "
         f"becomes a no show and the room is released on Free now for someone else. More than "
         f"{rules.no_show_flag_limit} no shows flags your account for review.",
         ["what happens if i dont turn up", "what if im late", "what is a no show", "will i get in trouble for missing",
          "what happens if i miss my booking", "i cant make it", "what happens if i do not turn up"]),
        ("Cancelling", "Cancel or change a booking from My bookings. If someone is waiting for that space, it is "
         "offered to them straight away.",
         ["how do i cancel", "can i cancel my booking", "how to change my booking", "move my booking",
          "how do i delete a booking", "edit a booking"]),
        ("Waitlist", "If a space is taken, join the waitlist. When it frees up, the first person waiting gets an "
         "email and an offer on the site, held for 30 minutes. Accept it or say no thanks, and it passes on.",
         ["how does the waitlist work", "what is the waiting list", "the room is taken what can i do",
          "can i wait for a room", "how do i join the waitlist"]),
        ("Opening hours", opening,
         ["when does the library open", "opening hours", "what time do rooms close", "is it open on sunday",
          "how late can i book", "when do labs open", "what are the opening times"]),
        ("Your data", "Washington Space stores your ID, name, email, course, bookings and check ins. Only you and the "
         "administrator see them, staff never see student records, and reports only show totals. Your details are "
         "removed one year after graduation. Download my data is on your profile page.",
         ["what data do you store", "who can see my bookings", "who can see my data", "is my data safe", "gdpr",
          "do staff see my bookings", "how do i download my data", "when is my data deleted"]),
        ("Calendar", "Press Add to calendar on any booking in My bookings. It opens in Google, Outlook and Apple "
         "calendars with a reminder 30 minutes before.",
         ["add to google calendar", "can i sync with outlook", "put my booking in my calendar",
          "calendar reminder", "export to calendar"]),
        ("Study streaks", "Hours count when you scan in with the QR code. Study at least once a week to keep your "
         "streak. Add friends by university ID on your profile, and you both appear once each has added the other.",
         ["how do streaks work", "how do i add friends", "what is the friends board", "how are hours counted",
          "how do i keep my streak", "compare with friends"]),
        ("Who can book what", "Students can book study rooms, computer labs, group spaces, equipment and support "
         "sessions. Lecture rooms are for staff. Some labs are only for students on that department's courses.",
         ["can students book lecture rooms", "who can book", "what can i book", "why cant i book this room",
          "can i book a lecture theatre"]),
    ]


def room_facts(r) -> str:
    return (f"{r.name} is a {r.type_name.lower()} at {r.location} ({r.department}). It seats {r.capacity}"
            f"{'' if r.units == 1 else f' and there are {r.units} of them'}, and it is "
            f"{'step free' if r.accessible else 'not step free'}.")


def room_names(r) -> list:
    """The ways people refer to one room: its name, its number, and its name without the type words."""
    name = r.name.lower()
    names = {name, f"the {name}", f"{name} in {r.location.lower()}"}
    code = re.search(r"\d+\.\d+", name)
    if code:
        names |= {code.group(0), f"room {code.group(0)}", f"{r.location.lower()} {code.group(0)}"}
    short = re.sub(r"\b(study|room|space|session|lab|loan|kit)\b", " ", name).strip()
    short = re.sub(r"\s+", " ", short)
    if short and short != name and len(short) > 2:
        names |= {short, f"the {short}", f"{short} {r.type_name.lower()}"}
    return sorted(names)


# features
def _tokens(text: str) -> list:
    words = re.findall(r"[a-z0-9.]+", text.lower())
    pieces = [f"w:{w}" for w in words]
    for w in words:
        padded = f"<{w}>"
        pieces += [f"c:{padded[i:i + 3]}" for i in range(len(padded) - 2)]
    pieces += [f"b:{a}_{b}" for a, b in zip(words, words[1:])]
    return pieces


class Vectorizer:
    """TF-IDF over words, word pairs and three letter pieces, each sentence scaled to length 1."""

    def __init__(self, sentences: list, max_features: int = 2000):
        df = Counter(t for s in sentences for t in set(_tokens(s)))
        kept = [t for t, _ in df.most_common(max_features)]
        self.index = {t: i for i, t in enumerate(kept)}
        n = len(sentences)
        self.idf = np.array([np.log((1 + n) / (1 + df[t])) + 1 for t in kept], dtype=np.float32)

    def transform(self, sentences: list) -> np.ndarray:
        X = np.zeros((len(sentences), len(self.index)), dtype=np.float32)
        for row, s in enumerate(sentences):
            for t, count in Counter(_tokens(s)).items():
                col = self.index.get(t)
                if col is not None:
                    X[row, col] = 1 + np.log(count)
        X *= self.idf
        norms = np.linalg.norm(X, axis=1, keepdims=True)
        return X / np.where(norms == 0, 1, norms)


class Softmax:
    """Multinomial logistic regression trained with gradient descent and a small L2 penalty."""

    def __init__(self, X: np.ndarray, labels: list, weights=None, steps: int = 100, rate: float = 15.0,
                 penalty: float = 1e-4):
        self.classes = sorted(set(labels), key=str)
        y = np.array([self.classes.index(label) for label in labels])
        Y = np.eye(len(self.classes), dtype=np.float32)[y]
        w = np.ones(len(labels), dtype=np.float32) if weights is None else np.asarray(weights, dtype=np.float32)
        w = (w / w.sum())[:, None]
        self.W = np.zeros((X.shape[1], len(self.classes)), dtype=np.float32)
        self.b = np.zeros(len(self.classes), dtype=np.float32)
        for _ in range(steps):
            P = self._probs(X)
            G = (P - Y) * w
            self.W -= rate * (X.T @ G + penalty * self.W)
            self.b -= rate * G.sum(axis=0)

    def _probs(self, X):
        Z = X @ self.W + self.b
        Z -= Z.max(axis=1, keepdims=True)
        E = np.exp(Z)
        return E / E.sum(axis=1, keepdims=True)

    def predict(self, X) -> list:
        P = self._probs(X)
        return [(self.classes[i], float(P[row, i])) for row, i in enumerate(P.argmax(axis=1))]


class Model:
    def __init__(self, vectorizer, heads: dict, kb: list, kb_vectorizer, kb_matrix, report: dict):
        self.vectorizer, self.heads, self.kb = vectorizer, heads, kb
        self.kb_vectorizer, self.kb_matrix, self.report = kb_vectorizer, kb_matrix, report

    def read(self, text: str) -> dict:
        X = self.vectorizer.transform([text])
        return {name: head.predict(X)[0] for name, head in self.heads.items()}

    def answer(self, text: str) -> tuple:
        """The help entry closest to the question, and how close it is (0 to 1)."""
        scores = self.kb_matrix @ self.kb_vectorizer.transform([text])[0]
        best = int(scores.argmax())
        return self.kb[best], float(scores[best])


def _examples(resources, learned: list, rng) -> list:
    """(sentence, intent, type, resource) rows, generated from the room list and the learned chats."""
    rows = []
    for type_name, phrases in TYPE_PHRASES.items():
        for phrase in phrases:
            for _ in range(6):
                rows.append((rng.choice(OPENERS) + phrase + rng.choice(EXTRAS), "book", type_name, "none"))
    for r in resources:
        for name in room_names(r):
            for _ in range(4):
                rows.append((rng.choice(OPENERS) + name + rng.choice(EXTRAS), "book", r.type_name, r.resource_id))
            for template in rng.sample(ROOM_QUESTIONS, 3):
                rows.append((template.format(r=name), "question", r.type_name, r.resource_id))
    for text in FOLLOW_UPS + PICKS:
        rows += [(text, "book", "none", "none")] * 3
    for text in CHAT:
        rows += [(text, "chat", "none", "none")] * 3
    for text, type_name, resource_id in learned:
        rows += [(text.lower(), "book", type_name, resource_id)] * 12          # real chats count for more
    return rows


def build_model(resources: list, rules, learned: list) -> Model:
    rng = random.Random(42)
    kb = knowledge(rules) + [(r.name, room_facts(r), []) for r in resources if r.is_active]
    rows = _examples([r for r in resources if r.is_active], learned, rng)
    for title, _, questions in kb:
        for q in questions:
            rows += [(q, "question", "none", "none"), (q + "?", "question", "none", "none")]
    rng.shuffle(rows)
    cut = int(len(rows) * 0.8)
    train, test = rows[:cut], rows[cut:]

    def fit(data):
        vec = Vectorizer([r[0] for r in data])
        X = vec.transform([r[0] for r in data])
        heads = {"intent": Softmax(X, [r[1] for r in data])}
        asking = [r for r in data if r[1] != "chat"]            # small talk says nothing about what space is wanted
        Xa = vec.transform([r[0] for r in asking])
        for i, name in ((2, "type"), (3, "resource")):
            heads[name] = Softmax(Xa, [r[i] for r in asking])
        return vec, heads

    vec, heads = fit(train)                                   # first: measure on the 20% it never saw
    Xt = vec.transform([r[0] for r in test])
    accuracy = {}
    for i, (name, head) in enumerate(heads.items(), start=1):
        pairs = [(p, r) for p, r in zip(head.predict(Xt), test) if name == "intent" or r[1] != "chat"]
        accuracy[name] = float(np.mean([p[0] == r[i] for p, r in pairs]))
    vec, heads = fit(rows)                                    # then: learn from everything for real use
    kb_vec = Vectorizer([f"{t} {text} {' '.join(q)}" for t, text, q in kb])
    kb_matrix = kb_vec.transform([f"{t} {text} {' '.join(q)}" for t, text, q in kb])
    report = {"intent_accuracy": accuracy["intent"], "type_accuracy": accuracy["type"],
              "resource_accuracy": accuracy["resource"], "sentences": len(rows), "test_sentences": len(test),
              "learned_from_chats": len(learned), "help_entries": len(kb),
              "trained_at": datetime.now().strftime("%d %b %Y %H:%M")}
    return Model(vec, heads, kb, kb_vec, kb_matrix, report)


_CACHE = {}


def signature(resources: list, rules, learned: list) -> str:
    """Changes whenever anything the model learns from changes, which triggers a retrain."""
    parts = [repr((r.resource_id, r.name, r.type_name, r.location, r.department, r.capacity, r.units,
                   r.accessible, r.is_active)) for r in resources]
    parts += [repr(rules), repr(learned)]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def get_model(resources: list, rules, learned: list) -> Model:
    key = signature(resources, rules, learned)
    if key not in _CACHE:
        _CACHE.clear()                                        # keep only the latest model in memory
        _CACHE[key] = build_model(resources, rules, learned)
    return _CACHE[key]
