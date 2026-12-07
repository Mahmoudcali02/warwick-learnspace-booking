"""Login strategies: the demo login used now, and the university single sign on used later."""
import pytest
from flask import Flask

from backend.login import DemoLogin, UniversityLogin, make_login
from backend.repositories import UserRepository

app = Flask(__name__)          # only used to build fake requests


def form_request(university_id, password):
    return app.test_request_context("/login", method="POST",
                                    data={"university_id": university_id, "password": password})


def test_demo_login_checks_the_password_hash(world):
    users = UserRepository(world["db"])
    with form_request("u2100001", "pw") as ctx:
        assert DemoLogin().authenticate(ctx.request, users).university_id == "u2100001"
    with form_request("staff01", "wrong") as ctx:
        assert DemoLogin().authenticate(ctx.request, users) is None
    with form_request("nobody", "pw") as ctx:
        assert DemoLogin().authenticate(ctx.request, users) is None


def test_university_login_trusts_only_the_identity_set_by_the_sign_on_server(world):
    users = UserRepository(world["db"])
    with app.test_request_context("/login", environ_base={"REMOTE_USER": "u2100001"}) as ctx:
        assert UniversityLogin().authenticate(ctx.request, users).university_id == "u2100001"
    with app.test_request_context("/login", headers={"Remote-User": "u2100001"}) as ctx:
        assert UniversityLogin().authenticate(ctx.request, users) is None      # a header a browser can fake
    with app.test_request_context("/login") as ctx:
        assert UniversityLogin().authenticate(ctx.request, users) is None


def test_university_login_never_uses_a_password_form():
    assert DemoLogin().uses_form and not UniversityLogin().uses_form


def test_unknown_login_mode_is_refused():
    assert isinstance(make_login("demo"), DemoLogin)
    assert isinstance(make_login("university"), UniversityLogin)
    with pytest.raises(ValueError):
        make_login("facebook")

def test_university_id_format_is_lowercase_u_and_seven_digits():
    from backend.login import valid_university_id
    assert valid_university_id("u1234567") and valid_university_id("u0000000")
    for bad in ["U1234567", "u123456", "u12345678", "1234567", "u123456a", "u1234567\n", "", None]:
        assert not valid_university_id(bad)


def test_demo_login_signs_in_a_valid_new_id_and_creates_a_student(world):
    users = UserRepository(world["db"])
    with form_request("u7654321", "") as ctx:
        user = DemoLogin().authenticate(ctx.request, users)
    assert user.university_id == "u7654321" and user.role == "student"


def test_demo_login_refuses_a_badly_formed_new_id_and_creates_nothing(world):
    users = UserRepository(world["db"])
    with form_request("U7654321", "") as ctx:
        assert DemoLogin().authenticate(ctx.request, users) is None
    assert users.by_university_id("U7654321") is None


def test_demo_login_keeps_the_password_check_for_staff(world):
    users = UserRepository(world["db"])
    with form_request("staff01", "wrong") as ctx:
        assert DemoLogin().authenticate(ctx.request, users) is None
    with form_request("staff01", "pw") as ctx:
        assert DemoLogin().authenticate(ctx.request, users).role == "staff"


def test_test_mode_shortens_slots_only_when_the_environment_asks(monkeypatch):
    from backend.config import Settings
    monkeypatch.delenv("BOOKING_TEST_MODE", raising=False)
    assert (Settings().rules.slot_minutes, Settings().rules.min_hours) == (30, 1)
    monkeypatch.setenv("BOOKING_TEST_MODE", "1")
    assert (Settings().rules.slot_minutes, Settings().rules.min_hours) == (5, 0.25)
    monkeypatch.setenv("BOOKING_TEST_MODE", "0")
    assert (Settings().rules.slot_minutes, Settings().rules.min_hours) == (30, 1)
