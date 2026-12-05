"""The Ask Washington Space model: trained on Washington Space's own data.

It learns from the room list (names, types, places), from the booking rules and help text, and from
real chats that ended in a booking. It retrains by itself whenever that data changes, and reports its
accuracy on sentences it never saw while training."""
from datetime import datetime

import pytest

from backend.nlu import build_model
from backend.services import BookingError
from backend.repositories import ReferenceRepository

from .conftest import at, make


def model(world):
    return world["service"].assistant_model()


def ask(world, text, who="student", previous=None):
    return world["service"].ask(world["get"](who), text, previous)


# understanding what kind of space, and which one
@pytest.mark.parametrize("text, expected", [
    ("somewhere quiet to revise", "Study room"),
    ("a pc to do some coding", "Computer lab"),
    ("can i borrow a laptop", "Equipment"),
    ("room for our team to meet", "Group space"),
    ("someone to help me with python", "Support session"),
])
def test_it_learns_the_kind_of_space_from_new_wording(world, text, expected):
    label, confidence = model(world).read(text)["type"]
    assert label == expected and confidence > 0.5


def test_it_learns_each_room_by_name(world):
    label, confidence = model(world).read("is the wmg lab free tomorrow")["resource"]
    assert label == world["ids"]["lab"] and confidence > 0.5


def test_it_tells_questions_from_bookings(world):
    m = model(world)
    assert m.read("how long can i book a room for")["intent"][0] == "question"
    assert m.read("study room for 4 tomorrow 2 to 4")["intent"][0] == "book"
    assert m.read("thanks a lot")["intent"][0] == "chat"


def test_a_new_room_is_learned_without_changing_any_code(world):
    before = model(world)
    estates = ReferenceRepository(world["db"]).add_department("Estates")
    new_id = world["service"].resources.add("Learning Grid Pod 4", "Study room", estates, "Learning Grid", 2)
    after = model(world)
    assert after is not before                                              # retrained by itself
    assert after.read("pod 4 in the learning grid")["resource"][0] == new_id


def test_it_reports_accuracy_on_sentences_it_never_saw(world):
    report = model(world).report
    assert report["intent_accuracy"] >= 0.9 and report["type_accuracy"] >= 0.85
    assert report["sentences"] > 500 and report["learned_from_chats"] == 0


# learning from real chats
def test_a_chat_that_ends_in_a_booking_teaches_the_model(world):
    service, student = world["service"], world["get"]("student")
    service.learn_from_chat(student, "the comfy one by the window", world["ids"]["room2"])
    assert model(world).report["learned_from_chats"] == 1
    answer = ask(world, "the comfy one by the window wednesday 2 to 4")
    assert answer["results"][0]["resource"].name == "Study Room 2.06"


def test_a_room_mentioned_by_name_comes_first(world):
    answer = ask(world, "wmg lab wednesday 10 to 11:30", who="staff")
    assert answer["results"][0]["resource"].name == "WMG Lab"


# answering questions from the app's own rules and help
@pytest.mark.parametrize("text, words", [
    ("how long can I book for?", ["2 hours"]),
    ("what happens if I don't turn up", ["15 minutes", "no show"]),
    ("how do I check in", ["QR code"]),
    ("how far ahead can i book", ["30 days"]),
    ("who can see my data", ["administrator"]),
])
def test_questions_are_answered_from_the_rules(world, text, words):
    answer = ask(world, text)
    assert answer["kind"] == "answer" and answer["results"] == []
    for word in words:
        assert word in answer["reply"], (text, answer["reply"])
    assert answer["source"]


def test_a_question_about_a_room_uses_that_rooms_details(world):
    answer = ask(world, "how many people fit in study room 2.06?")
    assert answer["kind"] == "answer" and "Study Room 2.06" in answer["reply"] and "4" in answer["reply"]


def test_greetings_get_a_friendly_reply(world):
    answer = ask(world, "hello")
    assert answer["kind"] == "chat" and "quiet room for 4" in answer["reply"]


def test_a_follow_up_is_still_a_booking(world):
    first = ask(world, "study room for 3 wednesday 10 to 12")
    answer = ask(world, "what about 2 to 4?", previous=first["criteria"])
    assert answer["kind"] == "rooms" and answer["start"] == at("14:00")


# ranking: what this person and their course actually choose
def test_rooms_you_often_book_come_first(world):
    service, student = world["service"], world["get"]("student")
    for day in ("2026-11-26", "2026-11-27"):
        service.create(student, make(world, what="room", day=day, start="10:00", end="11:00"))
    answer = ask(world, "study room for 2 wednesday 14:00 to 15:00")
    assert answer["results"][0]["resource"].name == "Study Room 2.04"
    assert answer["results"][0]["why"] == "You often book this"


def test_without_history_the_smallest_room_that_fits_comes_first(world):
    answer = ask(world, "study room for 2 wednesday 14:00 to 15:00")
    assert answer["results"][0]["resource"].name == "Study Room 2.06"


def test_the_model_builds_quickly(world):
    started = datetime.now()
    build_model(world["service"].resources.all(), world["service"].rules, [])
    assert (datetime.now() - started).total_seconds() < 5


# booking straight from the chat, always with a confirm step
def search_then(world, follow_up, first_text="study room for 2 wednesday 14:00 to 15:00"):
    first = ask(world, first_text)
    return first, ask(world, follow_up, previous=first["criteria"])


def test_book_the_first_one_asks_to_confirm_first(world):
    first, answer = search_then(world, "book the first one")
    pending = answer["pending"]
    assert answer["kind"] == "confirm" and pending["resource_id"] == first["results"][0]["resource"].resource_id
    assert pending["start"] == at("14:00") and pending["end"] == at("15:00")
    assert answer["reply"].startswith("Book Study Room 2.06, Wed 25 Nov, 14:00 to 15:00")
    assert world["service"].list_for(world["get"]("student")) == []                 # nothing booked yet


def test_book_a_room_from_the_list_by_its_number(world):
    _, answer = search_then(world, "book 2.04")
    assert answer["kind"] == "confirm" and answer["pending"]["resource_id"] == world["ids"]["room"]


def test_book_it_works_when_there_is_only_one_room(world):
    first, answer = search_then(world, "yes book it", first_text="study room for 5 wednesday 14:00 to 15:00")
    assert answer["kind"] == "confirm" and answer["pending"]["resource_id"] == world["ids"]["room"]


def test_it_asks_which_one_when_it_cannot_tell(world):
    _, answer = search_then(world, "book it")
    assert answer["kind"] == "rooms" and "Which one" in answer["reply"] and len(answer["results"]) == 2


def test_confirming_books_it_through_the_normal_rules(world):
    _, answer = search_then(world, "book the first one")
    booking = world["service"].book_from_chat(world["get"]("student"), answer["pending"], "study room for 2")
    assert (booking.status, booking.resource_name, booking.start_at) == ("Confirmed", "Study Room 2.06", at("14:00"))
    assert booking.notes == "Booked with Ask Washington Space."
    assert world["service"].assistant_model().report["learned_from_chats"] == 1      # and it learned from it


def test_a_slot_taken_before_confirming_is_refused(world):
    _, answer = search_then(world, "book the first one")
    world["service"].create(world["get"]("student2"), make(world, who="student2", what="room2", start="14:00",
                                                           end="15:00"))
    with pytest.raises(BookingError):
        world["service"].book_from_chat(world["get"]("student"), answer["pending"], "study room for 2")


def test_an_unknown_room_is_said_plainly(world):
    first, answer = search_then(world, "book room 4 for washington")
    assert answer["kind"] == "unknown" and "room 4" in answer["reply"]
    assert answer["criteria"] == first["criteria"]                                    # the search is kept


def test_book_with_nothing_searched_yet_asks_what_you_need(world):
    answer = ask(world, "book it")
    assert answer["kind"] == "rooms" and "What would you like to book" in answer["reply"]


# answers stay readable and requests that break a rule are fixed before booking
def test_opening_hours_are_said_in_plain_words(world):
    answer = ask(world, "What time does the library open?")
    assert answer["kind"] == "answer" and "default" not in answer["reply"]
    assert "open all day" in answer["reply"] and "lecture rooms 8:00 to 21:00" in answer["reply"]


def test_a_request_longer_than_allowed_is_shortened_and_said(world):
    answer = ask(world, "study room for 2 wednesday 12 to 4")
    assert "at most 2 hours" in answer["reply"]
    assert (answer["start"], answer["end"]) == (at("12:00"), at("14:00")) and answer["results"]


def test_book_the_first_one_checks_the_rules_before_asking_to_confirm(world):
    first = ask(world, "study room for 2 wednesday 12 to 2")
    too_far = dict(first["criteria"], day=at("10:00", "2027-03-01").date())                  # beyond 30 days
    answer = ask(world, "book the first one", previous=too_far)
    assert answer["kind"] != "confirm" and "30 days" in answer["reply"]
