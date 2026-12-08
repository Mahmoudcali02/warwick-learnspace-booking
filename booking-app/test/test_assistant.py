"""Ask Washington Space: book by typing a sentence.

The sentence is turned into a search (type, people, day, times, place). The free rooms then come from
the normal availability check, so the assistant can never offer a room that breaks a rule or clashes.
These tests use the built in parser, which needs no internet and no API key."""
from datetime import date, time

import pytest

from backend.assistant import merge, parse, understand

from .conftest import NOW, at, make

MONDAY = date(2026, 11, 23)


# understanding the sentence
@pytest.mark.parametrize("text, expected", [
    ("quiet room for 4 tomorrow 2 to 4",
     {"type_name": "Study room", "quiet": True, "people": 4, "day": date(2026, 11, 24),
      "start": time(14), "end": time(16)}),
    ("group space for 6 people on Friday at 10am for 2 hours",
     {"type_name": "Group space", "people": 6, "day": date(2026, 11, 27), "start": time(10), "end": time(12)}),
    ("computer lab today 13:30 to 15:00",
     {"type_name": "Computer lab", "day": MONDAY, "start": time(13, 30), "end": time(15)}),
    ("a room in the library for just me on 9 Dec from 9 till 11am",
     {"place": "library", "people": 1, "day": date(2026, 12, 9), "start": time(9), "end": time(11)}),
    ("step free study room wednesday afternoon",
     {"type_name": "Study room", "accessible": True, "day": date(2026, 11, 25), "start": time(14), "end": time(16)}),
    ("can I borrow a laptop tomorrow at 2pm",
     {"type_name": "Equipment", "day": date(2026, 11, 24), "start": time(14), "end": time(15)}),
    ("somewhere for a group of five next monday 11-1",
     {"type_name": "Group space", "people": 5, "day": date(2026, 11, 30), "start": time(11), "end": time(13)}),
])
def test_sentences_become_a_search(text, expected):
    found = parse(text, MONDAY)
    for key, value in expected.items():
        assert found.get(key) == value, (text, key, found)


def test_hours_are_not_mistaken_for_people():
    found = parse("study room tomorrow at 10 for 2 hours", MONDAY)
    assert "people" not in found and found["end"] == time(12)


def test_a_follow_up_only_changes_what_it_mentions():
    first = parse("quiet room for 4 tomorrow 2 to 4", MONDAY)
    follow = merge(first, parse("what about Friday?", MONDAY))
    assert follow["day"] == date(2026, 11, 27) and follow["people"] == 4 and follow["start"] == time(14)


def test_an_ai_answer_is_used_when_there_is_one_and_checked_first():
    fake_ai = lambda text, today: {"type_name": "Group space", "people": 3, "day": "2026-11-26",
                                   "start": "15:00", "end": "17:00", "place": None}
    found = understand("somewhere chill for my mates thursday 3ish", MONDAY, ai=fake_ai)
    assert found["type_name"] == "Group space" and found["day"] == date(2026, 11, 26) and found["start"] == time(15)


def test_a_broken_ai_answer_falls_back_to_the_parser():
    def broken_ai(text, today):
        raise TimeoutError("no internet")
    found = understand("study room tomorrow 2 to 4", MONDAY, ai=broken_ai)
    assert found["type_name"] == "Study room" and found["start"] == time(14)


def test_made_up_values_from_the_ai_are_dropped():
    fake_ai = lambda text, today: {"type_name": "Swimming pool", "people": -3, "day": "someday",
                                   "start": "25:00", "end": "16:00"}
    found = understand("study room tomorrow 2 to 4", MONDAY, ai=fake_ai)
    assert found["type_name"] == "Study room" and found["start"] == time(14) and "people" not in found


# answering with real free rooms
def ask(world, text, who="student", previous=None):
    return world["service"].ask(world["get"](who), text, previous)


def test_the_answer_lists_free_rooms_that_fit(world):
    answer = ask(world, "study room for 5 wednesday 10 to 12")
    names = [r["resource"].name for r in answer["results"]]
    assert names == ["Study Room 2.04"] and answer["start"] == at("10:00") and answer["end"] == at("12:00")
    assert "free" in answer["reply"]


def test_a_taken_room_is_not_offered_and_other_times_are(world):
    world["service"].create(world["get"]("student2"), make(world, who="student2", start="10:00", end="12:00"))
    answer = ask(world, "study room 2.04 wednesday 10 to 12")
    assert answer["results"] == [] and answer["alternatives"]
    assert answer["alternatives"][0]["start"] == at("12:00")


def test_it_asks_for_a_time_when_none_is_given(world):
    answer = ask(world, "a study room on wednesday")
    assert answer["results"] == [] and "What time" in answer["reply"]


def test_it_will_not_search_the_past(world):
    answer = ask(world, "study room today 7 to 8am")
    assert answer["results"] == [] and "already passed" in answer["reply"]


def test_staff_only_rooms_are_never_offered_to_students(world):
    answer = ask(world, "lecture theatre wednesday 10 to 12")
    assert all(r["resource"].name != "Lecture Theatre L1" for r in answer["results"])


@pytest.mark.parametrize("text, expected", [
    ("group room for 5 of us fri 1pm", {"people": 5, "start": time(13), "day": date(2026, 11, 27)}),
    ("somewhere to revise with 3 friends tomorrow 4-6pm", {"people": 4, "start": time(16), "end": time(18)}),
    ("room for 20 tomorrow 9 to 11", {"people": 20, "start": time(9)}),
    ("quiet room on 2026-11-25 2 to 4", {"day": date(2026, 11, 25), "start": time(14), "end": time(16)}),
    ("seminar room 15 dec 10am to noon", {"day": date(2026, 12, 15), "start": time(10), "end": time(12)}),
    ("computer lab today from 2 for 90 minutes", {"start": time(14), "end": time(15, 30)}),
])
def test_everyday_phrasing(text, expected):
    found = parse(text, MONDAY)
    for key, value in expected.items():
        assert found.get(key) == value, (text, key, found)


def test_a_big_group_is_not_squeezed_into_a_small_type():
    assert "type_name" not in parse("room for 20 tomorrow 9 to 11", MONDAY)


# the admin can ask for an analysis, in totals only
def test_admin_can_ask_the_chat_to_analyse_the_data(world):
    world["service"].create(world["get"]("student2"), make(world, who="student2", start="10:00", end="12:00"))
    answer = ask(world, "analyse the admin data", who="admin")
    assert answer["kind"] == "answer" and answer["results"] == []
    assert "bookings" in answer["reply"] and "totals only" in answer["reply"]


@pytest.mark.parametrize("text", ["analyse the admin data", "give me insights on bookings", "show usage statistics",
                                  "analyze no shows", "booking report please"])
def test_the_analysis_never_names_a_person(world, text):
    import re
    world["service"].create(world["get"]("student2"), make(world, who="student2", start="10:00", end="12:00"))
    reply = ask(world, text, who="admin")["reply"]
    assert not re.search(r"\bu\d{7}\b|staff\d|Student (One|Two|Three)|@example", reply)


def test_a_student_cannot_get_the_admin_analysis(world):
    answer = ask(world, "analyse the admin data", who="student")
    assert "administrators only" in answer["reply"]
    assert "bookings" not in answer["reply"].replace("Booking analytics", "")


def test_the_analysis_copes_with_no_bookings(world):
    answer = ask(world, "analyse the admin data", who="admin")
    assert "nothing to analyse" in answer["reply"]


def test_ordinary_booking_requests_are_not_mistaken_for_an_analysis(world):
    answer = ask(world, "study room for 5 wednesday 10 to 12", who="admin")
    assert "free" in answer["reply"]


# the chat never looks up, confirms or describes a person or an account
@pytest.mark.parametrize("who", ["admin", "staff", "student"])
@pytest.mark.parametrize("text", ["is there a username of u5842846", "who is u2100001", "show me the bookings of u2100002",
                                  "look up student u1234567", "what is the username of Student One",
                                  "find the user with email s1@example.ac.uk", "analyse student id",
                                  "analyse the student ids", "tell me about this student", "check my student number"])
def test_the_chat_never_looks_up_a_person(world, who, text):
    reply = ask(world, text, who=who)["reply"]
    assert "cannot look up" in reply and "totals" in reply
    assert "What time" not in reply


def test_the_refusal_is_the_same_for_ids_that_exist_and_ids_that_do_not(world):
    assert ask(world, "is there a username of u2100001", who="admin")["reply"] == \
        ask(world, "is there a username of u5842846", who="admin")["reply"]


def test_ordinary_requests_are_not_mistaken_for_a_person_lookup(world):
    assert "cannot look up" not in ask(world, "study room for 5 wednesday 10 to 12", who="student")["reply"]
    assert "cannot look up" not in ask(world, "what happens if I do not turn up", who="student")["reply"]


# nobody books for another person: not students, not staff, not the administrator
@pytest.mark.parametrize("who", ["admin", "staff", "student"])
@pytest.mark.parametrize("text", ["book a study room for u1234567 tomorrow 2 to 4", "book a room on behalf of my friend",
                                  "reserve a lab for my lecturer at 3pm", "book a room for Danyal tomorrow at 2",
                                  "get a quiet room for a friend", "book a room for my tutor",
                                  "book my friend a room", "book my friends a room", "book him a room",
                                  "book u5842846 a room", "reserve u1234567 a lab", "book Danyal a room tomorrow at 2",
                                  "book a room u5842846 tomorrow 2 to 4"])
def test_the_chat_never_books_for_another_person(world, who, text):
    answer = ask(world, text, who=who)
    assert "only book a space for you" in answer["reply"]
    assert answer["kind"] == "answer" and answer["results"] == [] and answer.get("pending") is None


@pytest.mark.parametrize("text", ["book a study room for 4 tomorrow 2 to 4", "book a room for Friday at 10",
                                  "reserve a lab for me at 3pm", "quiet room for 2 for my group project tomorrow 2 to 4",
                                  "book a room for studying tomorrow 2 to 4"])
def test_booking_for_yourself_is_not_blocked(world, text):
    assert "only book a space for you" not in ask(world, text, who="student")["reply"]


# a room for you and a friend is fine, but it is booked in your name only and the chat says so
@pytest.mark.parametrize("text", ["book my friend and myself a room", "book a room for me and my friend tomorrow 2 to 4",
                                  "book me and my friends a study room"])
def test_a_shared_room_is_booked_in_your_name_only_and_the_chat_says_so(world, text):
    answer = ask(world, text, who="student")
    assert "under your name only" in answer["reply"]


def test_the_shared_room_note_is_not_added_to_ordinary_requests(world):
    assert "under your name only" not in ask(world, "study room for 4 tomorrow 2 to 4", who="student")["reply"]


# a short acknowledgement is not a booking request
@pytest.mark.parametrize("text", ["Okay", "ok", "thanks", "Thank you", "got it", "cool", "alright", "great thanks", "no worries", "sounds good", "fair enough", "never mind", "cheers mate"])
def test_an_acknowledgement_gets_a_friendly_reply_not_a_time_question(world, text):
    answer = ask(world, text, who="student")
    assert answer["kind"] == "chat" and "What time" not in answer["reply"]
    assert "quiet room for 4 tomorrow 2 to 4" in answer["reply"]


def test_a_real_time_is_still_not_mistaken_for_an_acknowledgement(world):
    assert ask(world, "ok quiet room for 4 tomorrow 2 to 4", who="student")["kind"] != "chat"


# compliments and off topic chat are small talk, never a booking or a rule answer
@pytest.mark.parametrize("text", ["i love washington", "I love this app", "washington space is great", "i love the pink theme",
                                  "this app is brilliant", "you are amazing", "best app ever", "love it",
                                  "what is the weather", "tell me a joke", "what is your name", "i am bored"])
def test_compliments_and_off_topic_chat_get_a_friendly_redirect(world, text):
    answer = ask(world, text, who="student")
    assert answer["kind"] == "chat"
    assert "What time" not in answer["reply"] and "waitlist" not in answer["reply"].lower()
    assert "quiet room for 4 tomorrow 2 to 4" in answer["reply"]


@pytest.mark.parametrize("who", ["admin", "staff", "student"])
def test_a_bare_analyse_request_explains_what_can_be_analysed(world, who):
    reply = ask(world, "analyse please", who=who)["reply"]
    assert "totals only" in reply and "What time" not in reply
