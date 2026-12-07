"""End to end tests through the Flask test client, using the seeded demo database."""
import re
import shutil
from datetime import date, datetime
from urllib.parse import parse_qsl

import pytest

from backend import create_app
from backend.config import Settings
from backend.database import Database
from backend.seed import seed

TODAY = date(2026, 11, 23)
CLOCK = datetime(2026, 11, 23, 9, 0)
VOICE_TAG = '<script src="/static/voice.js" defer></script>'
DEMO_DAY = "2026-11-25"


@pytest.fixture(scope="module")
def db_file(tmp_path_factory):
    """Seed one database file for the whole module (slow part, done once)."""
    path = str(tmp_path_factory.mktemp("data") / "test.db")
    db = Database(path)
    db.init_schema()
    seed(db, today=TODAY, students=60)
    db.close()
    return path


@pytest.fixture
def client(db_file, tmp_path):
    """Each test gets its own copy of the database, so tests never affect each other."""
    copy = str(tmp_path / "copy.db")
    shutil.copy(db_file, copy)
    app = create_app(Settings(database=copy, secret_key="test"), clock=lambda: CLOCK)
    return app.test_client()


def token(client, path="/login"):
    page = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([0-9a-f]+)"', page).group(1)


def login(client, uid):
    return client.post("/login", data={"university_id": uid, "password": "demo123",
                                       "csrf_token": token(client)})


def test_pages_need_login(client):
    for path in ["/search", "/bookings", "/bookings/new", "/analytics"]:
        response = client.get(path)
        assert response.status_code == 302 and "/login" in response.headers["Location"]


def test_wrong_password_shows_one_generic_message(client):
    response = client.post("/login", data={"university_id": "staff01", "password": "nope",
                                           "csrf_token": token(client)})
    assert "The ID or password is not correct." in response.get_data(as_text=True)


def test_post_without_csrf_token_is_rejected(client):
    login(client, "u2100001")
    assert client.post("/bookings/new", data={"resource_id": 1}).status_code == 400


def test_login_ignores_outside_redirect(client):
    response = client.post("/login?next=//evil.example", data={
        "university_id": "u2100001", "password": "demo123", "csrf_token": token(client)})
    assert response.headers["Location"] == "/"


def test_student_search_shows_free_rooms(client):
    login(client, "u2100001")
    page = client.get(f"/search?type=Study+room&date={DEMO_DAY}&start=11:00&end=13:00").get_data(as_text=True)
    assert "Library Study Room 2.04" in page
    page = client.get(f"/search?type=Study+room&date={DEMO_DAY}&start=10:00&end=11:00").get_data(as_text=True)
    assert "Library Study Room 2.04" not in page        # booked 10:00 to 11:00 in the seed


def test_student_home_is_a_dashboard_of_their_own_bookings(client):
    login(client, "u2100001")
    page = client.get("/").get_data(as_text=True)
    assert "Hi, u2100001" in page and "theme.css" in page
    assert "Hours booked in November" in page and 'aria-label="November: bookings on the' in page
    assert "Attendance 67 percent" in page             # 2 attended, 1 no show in the seed
    assert "Group Space G.12" in page                   # the next booking
    assert "Lecture room" not in page                   # students cannot book lecture rooms, so no tile


def test_every_role_gets_the_same_theme(client):
    login(client, "staff01")
    page = client.get("/").get_data(as_text=True)          # staff get the home dashboard too
    assert "Hi, staff01" in page and "theme.css" in page and "Lecture room" in page
    client.post("/logout", data={"csrf_token": token(client, "/")})
    login(client, "admin01")
    assert client.get("/").headers["Location"] == "/bookings"     # the administrator starts on Manage bookings
    assert "theme.css" in client.get("/analytics").get_data(as_text=True)
    client.post("/logout", data={"csrf_token": token(client, "/bookings")})
    assert "theme.css" in client.get("/login").get_data(as_text=True)


def test_full_clash_demo_flow(client):
    """The live demo: clash, pick a free time, see it confirmed, then cancel it."""
    login(client, "u2100001")
    form = {"resource_id": "1", "date": DEMO_DAY, "start": "10:00", "end": "12:00",
            "reason": "Group project work", "notes": "", "csrf_token": token(client, "/bookings/new?resource_id=1")}
    page = client.post("/bookings/new", data=form).get_data(as_text=True)
    assert "Booking clash" in page and "Free alternatives" not in page
    form.update(start="11:00", end="13:00")
    page = client.post("/bookings/new", data=form, follow_redirects=True).get_data(as_text=True)
    booking_id = re.search(r"Booking #(\d+) confirmed", page).group(1)
    page = client.post(f"/bookings/{booking_id}/cancel", data={"csrf_token": token(client, "/bookings")},
                       follow_redirects=True).get_data(as_text=True)
    assert f"Booking #{booking_id} cancelled." in page


def test_search_hides_resources_the_student_may_not_book(client):
    login(client, "u2100001")                       # the demo student is on MSc Applied AI, a WMG course
    page = client.get(f"/search?type=Computer+lab&date={DEMO_DAY}&start=08:00&end=09:00").get_data(as_text=True)
    assert "Computer Lab IMC 1.10" in page and "Computer Lab CS 0.03" not in page
    page = client.get(f"/search?type=Lecture+room&date={DEMO_DAY}&start=08:00&end=09:00").get_data(as_text=True)
    assert "Lecture Theatre L0.01" not in page        # staff only


def test_student_taps_card_to_check_in(client):
    login(client, "u2100001")
    form = {"resource_id": "9", "date": "2026-11-23", "start": "09:00", "end": "10:00",     # Laptop loan, now
            "reason": "Individual study", "notes": "", "csrf_token": token(client, "/bookings/new")}
    page = client.post("/bookings/new", data=form, follow_redirects=True).get_data(as_text=True)
    booking_id = re.search(r"Booking #(\d+) confirmed", page).group(1)
    assert "Tap card" in page
    page = client.post(f"/bookings/{booking_id}/check-in", data={"csrf_token": token(client, "/bookings")},
                       follow_redirects=True).get_data(as_text=True)
    assert "Checked in to Laptop loan." in page and "Checked in 09:00" in page


def test_admin_sees_people_flagged_for_no_shows(client):
    login(client, "admin01")
    page = client.get("/bookings").get_data(as_text=True)
    assert "These people have more than 2 missed bookings" in page      # the sample data has some


def test_student_is_told_about_their_no_shows(client):
    login(client, "u2100001")
    assert "You have missed 1 booking without tapping your card." in client.get("/bookings").get_data(as_text=True)


def test_admin_runs_data_retention(client):
    login(client, "admin01")
    page = client.get("/bookings").get_data(as_text=True)
    assert "Data retention" in page
    page = client.post("/admin/retention", data={"csrf_token": token(client, "/bookings")},
                       follow_redirects=True).get_data(as_text=True)
    assert re.search(r"Removed personal details of \d+ people who graduated over a year ago", page)


def test_only_admin_can_run_data_retention(client):
    login(client, "staff01")
    assert client.post("/admin/retention", data={"csrf_token": token(client, "/bookings")}).status_code == 403


def test_university_login_mode_signs_in_from_the_sign_on_server(db_file, tmp_path):
    copy = str(tmp_path / "sso.db")
    shutil.copy(db_file, copy)
    app = create_app(Settings(database=copy, secret_key="test", login_mode="university"), clock=lambda: CLOCK)
    sso = app.test_client()
    response = sso.get("/login", environ_base={"REMOTE_USER": "u2100001"})
    assert response.status_code == 302 and response.headers["Location"] == "/"
    page = sso.get("/login").get_data(as_text=True)          # a new visitor without a sign on identity
    assert "Sign in with your Warwick account" in page and 'name="password"' not in page


def test_there_is_no_manager_account(client):
    response = client.post("/login", data={"university_id": "manager01", "password": "demo123",
                                           "csrf_token": token(client)})
    assert response.status_code == 200          # refused, nobody is signed in


def test_admin_has_analytics_in_the_menu_and_others_do_not(client):
    login(client, "admin01")
    assert 'href="/analytics"' in client.get("/bookings").get_data(as_text=True)
    client.post("/logout", data={"csrf_token": token(client, "/bookings")})
    login(client, "staff01")
    assert 'href="/analytics"' not in client.get("/bookings").get_data(as_text=True)


def test_students_and_staff_cannot_open_analytics(client):
    for uid in ("u2100001", "staff01"):
        login(client, uid)
        assert client.get("/analytics").status_code == 403
        assert client.get("/analytics/export.xlsx").status_code == 403
        client.post("/logout", data={"csrf_token": token(client, "/bookings")})


def test_analytics_page_charts_and_exports(client):
    login(client, "admin01")
    page = client.get("/analytics").get_data(as_text=True)
    assert "Resource usage analytics" in page and "Underused resources" in page
    assert "u2100001" not in page and "Sample Student" not in page          # totals only, no people
    for name in ("most_booked", "heatmap", "weekly", "fairness", "utilisation"):
        response = client.get(f"/analytics/chart/{name}.png")
        assert response.status_code == 200 and response.data[:4] == b"\x89PNG"
    assert client.get("/analytics/chart/unknown.png").status_code == 404
    csv = client.get("/analytics/export.csv")
    assert csv.status_code == 200 and b"# Utilisation" in csv.data and b"Sample Student" not in csv.data
    xlsx = client.get("/analytics/export.xlsx?period=term")
    assert xlsx.status_code == 200 and xlsx.data[:2] == b"PK"            # an Excel file is a zip
    assert client.get("/analytics/export.pdf").status_code == 404


def test_analytics_charts_reuse_one_calculation(client):
    login(client, "admin01")
    cache = client.application.extensions["report_cache"]
    client.get("/analytics")
    reports = len(cache)
    for name in ("most_booked", "heatmap", "weekly", "fairness", "utilisation"):
        client.get(f"/analytics/chart/{name}.png")
    assert len(cache) == reports + 5                    # five drawn charts kept, no new calculation
    client.get("/analytics?period=term")
    assert len(cache) == reports + 6                    # another period is a new report


def test_bookings_are_shown_fifty_at_a_time(client):
    login(client, "admin01")
    page = client.get("/bookings").get_data(as_text=True)
    assert re.search(r"Showing 1 to 50 of [\d,]+", page) and page.count("<tr>") == 51    # header and 50 rows
    page = client.get("/bookings?page=2").get_data(as_text=True)
    assert re.search(r"Showing 51 to 100 of", page)
    assert client.get("/bookings?page=9999").status_code == 200       # past the end shows the last page


def test_analytics_periods(client):
    login(client, "admin01")
    for period in ("to_date", "term", "30", "nonsense"):
        assert client.get(f"/analytics?period={period}").status_code == 200


def test_analytics_shows_how_many_are_flagged_not_who(client):
    login(client, "admin01")
    page = client.get("/analytics").get_data(as_text=True)
    assert "with more than 2 no shows" in page and "See who on Manage bookings" in page
    assert "Sample Student" not in page                       # names stay on the admin bookings page


def test_admin_adds_edits_and_deactivates_a_resource(client):
    login(client, "admin01")
    page = client.get("/admin/resources").get_data(as_text=True)
    assert "Library Study Room 2.04" in page and "Add a resource" in page
    form = {"name": "Seminar Room 3.01", "type_name": "Study room", "department": "Library",
            "location": "Library, Floor 3", "capacity": "12", "units": "1", "accessible": "1",
            "audience": "all", "csrf_token": token(client, "/admin/resources/new")}
    page = client.post("/admin/resources/new", data=form, follow_redirects=True).get_data(as_text=True)
    assert "Seminar Room 3.01 added." in page
    resource_id = re.search(r'/admin/resources/(\d+)/edit">Edit<span class="sr-only"> Seminar Room 3.01', page).group(1)
    form.update(audience="staff", csrf_token=token(client, f"/admin/resources/{resource_id}/edit"))
    page = client.post(f"/admin/resources/{resource_id}/edit", data=form, follow_redirects=True).get_data(as_text=True)
    assert "Seminar Room 3.01 saved." in page and "Staff only" in page
    page = client.post(f"/admin/resources/{resource_id}/active", data={"active": "0",
                       "csrf_token": token(client, "/admin/resources")}, follow_redirects=True).get_data(as_text=True)
    assert "Seminar Room 3.01 is no longer bookable." in page


def test_resource_form_shows_errors(client):
    login(client, "admin01")
    page = client.post("/admin/resources/new", data={"name": "", "capacity": "0", "units": "1",
                       "type_name": "Study room", "department": "Library", "audience": "all",
                       "csrf_token": token(client, "/admin/resources/new")}).get_data(as_text=True)
    assert "Please enter a name." in page and "Capacity must be a whole number of 1 or more." in page


def test_admin_sets_a_graduation_date(client):
    login(client, "admin01")
    page = client.get("/admin/people?q=u2100001").get_data(as_text=True)
    assert "Aisha Khan" in page
    user_id = re.search(r'/admin/people/(\d+)/graduation', page).group(1)
    page = client.post(f"/admin/people/{user_id}/graduation", data={"graduated_on": "2026-07-15",
                       "csrf_token": token(client, "/admin/people")}, follow_redirects=True).get_data(as_text=True)
    assert "Graduation date saved for Aisha Khan." in page and "2026-07-15" in page


def test_only_admin_opens_the_admin_pages(client):
    for uid in ("u2100001", "staff01"):
        login(client, uid)
        for path in ("/admin/resources", "/admin/resources/new", "/admin/people"):
            assert client.get(path).status_code == 403
        client.post("/logout", data={"csrf_token": token(client, "/bookings")})


def test_new_resource_shows_in_analytics_straight_away(client):
    login(client, "admin01")
    client.get("/analytics")                                  # a report is now cached
    form = {"name": "Brand New Lab", "type_name": "Computer lab", "department": "WMG", "location": "IMC",
            "capacity": "20", "units": "1", "audience": "all", "csrf_token": token(client, "/admin/resources/new")}
    client.post("/admin/resources/new", data=form)
    assert "Brand New Lab" in client.get("/analytics").get_data(as_text=True)   # listed as underused


def test_student_cannot_delete_or_edit_others(client):
    login(client, "u2100001")
    assert client.get("/bookings/1/delete").status_code == 403
    assert client.get("/bookings/1/edit").status_code == 403     # booking 1 is another student's


def test_staff_never_see_student_records_but_admin_does(client):
    login(client, "staff01")
    page = client.get("/bookings").get_data(as_text=True)
    assert "Booked by" not in page and "No bookings match these filters." in page
    assert client.get("/bookings/1/edit").status_code == 403
    assert client.get("/bookings/1/delete").status_code == 403
    client.post("/logout", data={"csrf_token": token(client, "/bookings")})
    login(client, "admin01")
    page = client.get("/bookings").get_data(as_text=True)
    assert "Booked by" in page and "••••" not in page        # admin sees full IDs


def test_admin_edit_and_delete(client):
    login(client, "admin01")
    response = client.post("/bookings/1/edit", data={
        "resource_id": "1", "date": DEMO_DAY, "start": "10:00", "end": "11:00", "reason": "Other",
        "notes": "Checked", "status": "Confirmed", "csrf_token": token(client, "/bookings")},
        follow_redirects=True)
    assert "Booking #1 updated." in response.get_data(as_text=True)
    response = client.post("/bookings/1/delete", data={"csrf_token": token(client, "/bookings")},
                           follow_redirects=True)
    assert "Booking #1 deleted." in response.get_data(as_text=True)
    assert client.get("/bookings/1/edit").status_code == 404


def test_bookings_filters(client):
    login(client, "admin01")
    page = client.get("/bookings?status=Cancelled").get_data(as_text=True)
    assert "chip Confirmed" not in page and "chip Cancelled" in page
    page = client.get("/bookings?q=Laptop").get_data(as_text=True)
    assert "Laptop loan" in page and "Quiet Pod" not in page


# privacy and offline demo: every file a page needs comes from this app
def test_pages_load_nothing_from_other_websites(client):
    pages = [client.get("/login").get_data(as_text=True)]
    login(client, "u2100001")
    pages += [client.get(path).get_data(as_text=True) for path in ("/", "/search", "/bookings")]
    for page in pages:
        assert "https://" not in page and "http://" not in page
    assert client.get("/static/fonts/fonts.css").status_code == 200


def test_admin_analytics_loads_nothing_from_other_websites(client):
    login(client, "admin01")
    page = client.get("/analytics").get_data(as_text=True)
    assert "https://" not in page and "http://" not in page


def test_pages_are_python_html_and_css_only(client):
    """Everything is worked out in Python. Pages need no JavaScript: hover labels are native titles."""
    login(client, "u2100001")
    pages = [client.get(path).get_data(as_text=True) for path in ("/", "/search", "/bookings")]
    client.post("/logout", data={"csrf_token": token(client, "/bookings")})
    login(client, "admin01")
    pages += [client.get(path).get_data(as_text=True) for path in ("/analytics", "/bookings", "/admin/resources")]
    for page in pages:
        assert "<script" not in page.replace(VOICE_TAG, "")        # no inline script. Only the optional voice file
    assert 'title="Week ' in pages[3]                       # analytics bars still label themselves on hover



# phones: no page may be wider than the screen
def test_pages_fit_a_phone_screen(client):
    css = client.get("/static/style.css").get_data(as_text=True)
    assert "main > *, .row > * { min-width: 0; }" in css              # wide tables scroll inside their card, not the page
    assert "max-width: 100%" in css                          # form fields never spill out of their card
    login(client, "u2100001")
    page = client.get("/bookings").get_data(as_text=True)
    assert 'class="searchrow"' in page and "min-width:240px" not in page
    client.post("/logout", data={"csrf_token": token(client, "/bookings")})
    login(client, "admin01")
    assert 'class="card searchrow"' in client.get("/admin/people").get_data(as_text=True)


# waitlist: the live demo with two students
def test_waitlist_demo_flow(client):
    """Student A hits the clash and joins the waitlist. The owner cancels. A now holds the room."""
    login(client, "u2100001")
    form = {"resource_id": "1", "date": DEMO_DAY, "start": "10:00", "end": "11:00",
            "reason": "Group project work", "notes": "", "csrf_token": token(client, "/bookings/new?resource_id=1")}
    page = client.post("/bookings/new", data=form).get_data(as_text=True)
    assert "Booking clash" in page and "Join the waitlist" in page
    page = client.post("/waitlist", data=form, follow_redirects=True).get_data(as_text=True)
    assert "You are number 1 on the waitlist" in page and "Waiting for a space" in page

    client.post("/logout", data={"csrf_token": token(client, "/bookings")})
    login(client, "admin01")
    db = Database(client.application.config["BOOKING_SETTINGS"].database)
    owner_booking = db.one("SELECT booking_id FROM bookings WHERE resource_id = 1 AND start_at = ?",
                         (f"{DEMO_DAY} 10:00",))[0]
    db.close()
    page = client.post(f"/bookings/{owner_booking}/cancel", data={"csrf_token": token(client, "/bookings")},
                       follow_redirects=True).get_data(as_text=True)
    assert "offered to the first person on the waitlist" in page and 'class="toast success"' in page
    outbox = client.get("/admin/outbox").get_data(as_text=True)
    assert "aisha.khan@example.ac.uk" in outbox and "is free for you" in outbox

    client.post("/logout", data={"csrf_token": token(client, "/bookings")})
    login(client, "u2100001")
    page = client.get("/bookings").get_data(as_text=True)
    assert "is free for you" in page and "From the waitlist" not in page        # asked, not booked yet
    entry = re.search(r'action="/waitlist/(\d+)/accept"', page).group(1)
    assert "Accept" in client.get(f"/waitlist/{entry}/offer").get_data(as_text=True)    # the email link
    page = client.post(f"/waitlist/{entry}/accept", data={"csrf_token": token(client, "/bookings")},
                       follow_redirects=True).get_data(as_text=True)
    assert "From the waitlist" in page and "is free for you" not in page and "Waiting for a space" not in page


def test_student_leaves_the_waitlist_from_my_bookings(client):
    login(client, "u2100001")
    form = {"resource_id": "1", "date": DEMO_DAY, "start": "10:00", "end": "11:00",
            "reason": "Group project work", "notes": "", "csrf_token": token(client, "/bookings/new?resource_id=1")}
    client.post("/waitlist", data=form)
    page = client.get("/bookings").get_data(as_text=True)
    entry = re.search(r'action="/waitlist/(\d+)/leave"', page).group(1)
    page = client.post(f"/waitlist/{entry}/leave", data={"csrf_token": token(client, "/bookings")},
                       follow_redirects=True).get_data(as_text=True)
    assert "You left the waitlist." in page and "Waiting for a space" not in page


def test_messages_show_as_toasts_that_can_be_closed_without_javascript(client):
    login(client, "u2100001")
    form = {"resource_id": "1", "date": DEMO_DAY, "start": "10:00", "end": "11:00",
            "reason": "Group project work", "notes": "", "csrf_token": token(client, "/bookings/new?resource_id=1")}
    page = client.post("/waitlist", data=form, follow_redirects=True).get_data(as_text=True)
    assert 'class="toast success"' in page and 'class="toast-close"' in page and "<script" not in page.replace(VOICE_TAG, "")


def test_check_availability_shows_the_chosen_day_without_booking(client):
    """No JavaScript, so the timeline redraws when the person presses Check availability."""
    login(client, "u2100001")
    form = {"resource_id": "1", "date": "2026-11-27", "start": "10:00", "end": "11:00",
            "reason": "Group project work", "notes": "", "action": "check",
            "csrf_token": token(client, "/bookings/new?resource_id=1")}
    page = client.post("/bookings/new", data=form).get_data(as_text=True)
    assert "Library Study Room 2.04 on Fri 27 Nov" in page
    assert "could not be saved" not in page and "class=\"toast" not in page
    assert client.get("/bookings").get_data(as_text=True).count("Library Study Room 2.04") == 0


def test_editing_can_check_another_day_too(client):
    login(client, "u2100001")
    page = client.get("/bookings").get_data(as_text=True)
    booking_id = re.search(r"/bookings/(\d+)/edit", page).group(1)
    form = {"resource_id": "1", "date": "2026-11-27", "start": "10:00", "end": "11:00",
            "reason": "Group project work", "notes": "", "status": "Confirmed", "action": "check",
            "csrf_token": token(client, f"/bookings/{booking_id}/edit")}
    page = client.post(f"/bookings/{booking_id}/edit", data=form).get_data(as_text=True)
    assert "Library Study Room 2.04 on Fri 27 Nov" in page and "updated" not in page


# profile
def test_profile_needs_login(client):
    assert client.get("/profile").status_code == 302


def test_student_sees_their_own_profile(client):
    login(client, "u2100001")
    page = client.get("/profile").get_data(as_text=True)
    for text in ("Aisha Khan", "aisha.khan@example.ac.uk", "u2100001", "MSc Applied AI",
                 "No graduation date is set yet", "Download my data"):
        assert text in page
    assert 'href="/profile"' in client.get("/bookings").get_data(as_text=True)     # the avatar opens it


def test_admin_has_a_profile_too(client):
    login(client, "admin01")
    page = client.get("/profile").get_data(as_text=True)
    assert "Sarah Mitchell" in page and "Administrator" in page


def test_download_my_data_holds_only_my_own_records(client):
    login(client, "u2100001")
    response = client.get("/profile/my-data.csv")
    text = response.get_data(as_text=True)
    assert response.mimetype == "text/csv" and "attachment" in response.headers["Content-Disposition"]
    assert "University ID,u2100001" in text and "Booking,Resource,Start,End,Reason,Status,Notes" in text
    mine = client.get("/bookings").get_data(as_text=True).count("/edit")
    assert len(text.split("Booking,Resource,Start,End,Reason,Status,Notes")[1].strip().splitlines()) == mine
    assert "u1900000" not in text


# sorting my bookings by date
def test_bookings_can_be_sorted_earliest_or_latest_first(client):
    login(client, "u2100001")
    ids = lambda page: re.findall(r'<td style="color:#4A5566">#(\d+)</td>', page)
    latest = ids(client.get("/bookings").get_data(as_text=True))
    earliest_page = client.get("/bookings?sort=asc").get_data(as_text=True)
    assert len(latest) > 2 and ids(earliest_page) == latest[::-1]
    assert 'sort=asc' in earliest_page.split('aria-label="Filter by status"')[1].split("</nav>")[0]   # tabs keep it
    assert '<option value="asc" selected>Earliest first</option>' in earliest_page


def test_unknown_sort_falls_back_to_latest_first(client):
    login(client, "u2100001")
    ids = lambda page: re.findall(r'<td style="color:#4A5566">#(\d+)</td>', page)
    assert ids(client.get("/bookings?sort=sideways").get_data(as_text=True)) == \
           ids(client.get("/bookings").get_data(as_text=True))


# QR check in and Free now
def test_admin_prints_a_qr_code_for_each_room(client):
    login(client, "admin01")
    page = client.get("/admin/resources/1/qr").get_data(as_text=True)
    assert "<svg" in page and "Scan to check in" in page and "/scan/1?k=" in page


def test_students_cannot_open_the_qr_poster(client):
    login(client, "u2100001")
    assert client.get("/admin/resources/1/qr").status_code == 403


def test_a_made_up_room_code_is_refused(client):
    login(client, "u2100001")
    assert client.get("/scan/1?k=guess").status_code == 404


def test_scanning_signed_out_goes_to_sign_in_and_comes_back(client):
    login(client, "admin01")
    link = re.search(r'(/scan/1\?k=[0-9a-f]+)', client.get("/admin/resources/1/qr").get_data(as_text=True)).group(1)
    client.post("/logout", data={"csrf_token": token(client, "/bookings")})
    response = client.get(link)
    assert response.status_code == 302 and "/login?next=" in response.headers["Location"]
    assert "k%3D" in response.headers["Location"] or "k=" in response.headers["Location"]


def test_scanning_with_no_booking_explains(client):
    login(client, "admin01")
    link = re.search(r'(/scan/1\?k=[0-9a-f]+)', client.get("/admin/resources/1/qr").get_data(as_text=True)).group(1)
    client.post("/logout", data={"csrf_token": token(client, "/bookings")})
    login(client, "u2300002")
    page = client.get(link).get_data(as_text=True)
    assert "You have no booking for Library Study Room 2.04 at the moment." in page


def test_free_now_page(client):
    login(client, "u2100001")
    page = client.get("/free-now").get_data(as_text=True)
    assert "Free now" in page and "Free until" in page
    assert 'href="/free-now"' in client.get("/bookings").get_data(as_text=True)


# Ask Washington Space, study summary and calendar
def chat(client, message, back="/bookings"):
    return client.post("/ask", data={"message": message, "back": back, "csrf_token": token(client, "/bookings")})


def test_the_chat_floats_on_every_page_and_answers_where_you_are(client):
    login(client, "u2100001")
    page = client.get("/bookings").get_data(as_text=True)
    assert 'id="ask-chat"' in page and 'class="chat-fab"' in page and 'name="back" value="/bookings"' in page
    response = chat(client, f"quiet room for 4 on {DEMO_DAY} 2 to 4")
    assert response.headers["Location"].endswith("/bookings#ask-chat")                  # stays on your page
    page = client.get("/bookings").get_data(as_text=True)
    assert "quiet room for 4" in page and "free for 4" in page
    assert re.search(r'href="/bookings/new\?resource_id=\d+&amp;date=' + DEMO_DAY +
                     '&amp;start=14:00&amp;end=16:00&amp;from_chat=1"', page)
    chat(client, "what about 4 to 6?")
    page = client.get("/bookings").get_data(as_text=True)
    assert "16:00 to 18:00" in page and "what about 4 to 6?" in page                   # remembers the rest
    client.post("/ask/clear", data={"back": "/bookings", "csrf_token": token(client, "/bookings")})
    assert "what about 4 to 6?" not in client.get("/bookings").get_data(as_text=True)


def test_the_chat_answers_questions_from_the_rules(client):
    login(client, "u2100001")
    chat(client, "how long can I book for?")
    assert "2 hours" in client.get("/bookings").get_data(as_text=True)


def test_the_chat_only_returns_to_pages_on_this_site(client):
    login(client, "u2100001")
    response = chat(client, "hello", back="https://example.com/steal")
    assert response.headers["Location"].endswith("/#ask-chat")


def test_the_old_ask_page_opens_the_floating_chat(client):
    login(client, "u2100001")
    response = client.get("/ask")
    assert response.status_code == 302 and response.headers["Location"].endswith("#ask-chat")


def test_find_a_space_has_the_ask_box(client):
    login(client, "u2100001")
    page = client.get("/search").get_data(as_text=True)
    assert 'action="/ask"' in page and 'name="back" value="/search"' in page


def test_booking_from_the_chat_teaches_the_model(client):
    login(client, "u2100001")
    chat(client, f"the comfy one by the window on {DEMO_DAY} 2 to 4")
    page = client.get("/bookings").get_data(as_text=True)
    link = re.search(r'href="(/bookings/new\?[^"]*from_chat=1)"', page).group(1).replace("&amp;", "&")
    form = client.get(link).get_data(as_text=True)
    assert 'name="from_chat" value="1"' in form
    values = {k: v for k, v in parse_qsl(link.split("?", 1)[1]) if k in ("resource_id", "date", "start", "end")}
    client.post("/bookings/new", data={**values, "reason": "Individual study", "notes": "", "from_chat": "1",
                                        "csrf_token": token(client, link)})
    db = Database(client.application.config["BOOKING_SETTINGS"].database)
    learned = db.query("SELECT text FROM chat_examples")
    db.close()
    assert [row[0] for row in learned] == [f"the comfy one by the window on {DEMO_DAY} 2 to 4"]


def test_admin_sees_how_accurate_the_chat_model_is(client):
    login(client, "admin01")
    page = client.get("/analytics").get_data(as_text=True)
    assert "Ask Washington Space model" in page and "sentences it never saw" in page


def test_profile_shows_the_study_summary_and_friends(client):
    login(client, "u2100001")
    page = client.get("/profile").get_data(as_text=True)
    assert "Your study" in page and "week streak" in page and "Friends board" in page
    page = client.post("/profile/friends", data={"university_id": "u1900000", "csrf_token": token(client, "/profile")},
                       follow_redirects=True).get_data(as_text=True)
    assert "once they add you back" in page and "u1900000" in page


def test_add_a_booking_to_your_calendar(client):
    login(client, "u2100001")
    page = client.get("/bookings").get_data(as_text=True)
    booking_id = re.search(r'href="/bookings/(\d+)/calendar.ics"', page).group(1)
    response = client.get(f"/bookings/{booking_id}/calendar.ics")
    text = response.get_data(as_text=True)
    assert response.mimetype == "text/calendar" and "attachment" in response.headers["Content-Disposition"]
    for part in ("BEGIN:VCALENDAR", "BEGIN:VEVENT", "DTSTART;TZID=Europe/London:", "SUMMARY:", "LOCATION:",
                 f"UID:washingtonspace-booking-{booking_id}@", "END:VCALENDAR"):
        assert part in text
    assert "\r\n" in text                                                             # calendars expect CRLF


def test_you_cannot_download_someone_elses_booking(client):
    login(client, "admin01")
    everyone = re.findall(r'href="/bookings/(\d+)/calendar.ics"', client.get("/bookings").get_data(as_text=True))
    client.post("/logout", data={"csrf_token": token(client, "/bookings")})
    login(client, "u2300002")
    mine = set(re.findall(r'href="/bookings/(\d+)/calendar.ics"', client.get("/bookings").get_data(as_text=True)))
    other = next(b for b in everyone if b not in mine)
    assert client.get(f"/bookings/{other}/calendar.ics").status_code in (403, 404)


def test_booking_straight_from_the_chat_with_a_confirm_button(client):
    login(client, "u2100001")
    chat(client, f"quiet room for 4 on {DEMO_DAY} 2 to 4")
    chat(client, "book the first one")
    page = client.get("/bookings").get_data(as_text=True)
    assert 'action="/ask/confirm"' in page and "Confirm booking" in page
    response = client.post("/ask/confirm", data={"back": "/bookings", "csrf_token": token(client, "/bookings")})
    assert response.headers["Location"].endswith("/bookings#ask-chat")
    page = client.get("/bookings").get_data(as_text=True)
    assert re.search(r"Booked #\d+", page) and 'action="/ask/confirm"' not in page


def test_saying_no_to_the_confirm_keeps_looking(client):
    login(client, "u2100001")
    chat(client, f"quiet room for 4 on {DEMO_DAY} 2 to 4")
    chat(client, "book the first one")
    client.post("/ask/cancel", data={"back": "/bookings", "csrf_token": token(client, "/bookings")})
    page = client.get("/bookings").get_data(as_text=True)
    assert 'action="/ask/confirm"' not in page and "Not booked" in page


def test_booking_form_redraws_the_timeline_when_the_date_changes(client):
    """One small local script, only on the booking form. Without it, Check availability does the same job."""
    login(client, "u2100001")
    page = client.get("/bookings/new?resource_id=1").get_data(as_text=True)
    assert '<script src="/static/booking.js" defer></script>' in page
    assert page.replace(VOICE_TAG, "").count("<script") == 1 and 'value="check"' in page                   # nothing inline, button kept
    script = client.get("/static/booking.js").get_data(as_text=True)
    assert 'name="date"' in script and 'name="resource_id"' in script and "requestSubmit" in script


# the name: Washington Space, WS for short, like WMG
def test_every_page_is_called_washington_space(client):
    assert "Washington Space" in client.get("/login").get_data(as_text=True)
    login(client, "u2100001")
    for path in ("/", "/search", "/bookings", "/free-now", "/profile"):
        page = client.get(path).get_data(as_text=True)
        assert "Washington Space" in page and "LearnSpace" not in page, path
        assert '<span class="logo" aria-hidden="true">WS</span>' in page, path


def test_study_streaks_and_friends_are_for_students_only(client):
    login(client, "admin01")
    page = client.get("/profile").get_data(as_text=True)
    assert "Friends board" not in page and "Your study" not in page
    response = client.post("/profile/friends", data={"university_id": "u2100001", "csrf_token": token(client, "/profile")})
    assert response.status_code == 403


def test_rooms_only_show_under_a_room_search_not_under_a_question(client):
    login(client, "u2100001")
    chat(client, f"quiet room for 4 on {DEMO_DAY} 2 to 4")
    assert 'aria-label="Free spaces"' in client.get("/bookings").get_data(as_text=True)
    chat(client, "what time does the library open?")
    assert 'aria-label="Free spaces"' not in client.get("/bookings").get_data(as_text=True)



def test_the_word_demo_appears_nowhere_on_the_site(client):
    pages = [client.get("/login").get_data(as_text=True)]
    login(client, "u2100001")
    pages += [client.get(path).get_data(as_text=True) for path in ("/", "/search", "/bookings", "/profile")]
    client.post("/logout", data={"csrf_token": token(client, "/bookings")})
    login(client, "admin01")
    pages += [client.get(path).get_data(as_text=True) for path in ("/admin/people", "/analytics", "/admin/outbox")]
    for page in pages:
        assert "demo" not in page.lower().replace("demo_day", "")


def test_greetings_use_the_signed_in_university_id(client):
    login(client, "u2100001")
    page = client.get("/").get_data(as_text=True)
    assert "Hi, u2100001" in page and "Hi u2100001. Tell me what you need" in page


def test_friend_requests_appear_for_the_other_student(client):
    login(client, "u2100001")
    client.post("/profile/friends", data={"university_id": "u1900000", "csrf_token": token(client, "/profile")})
    client.post("/logout", data={"csrf_token": token(client, "/profile")})
    login(client, "u1900000")
    page = client.get("/").get_data(as_text=True)
    assert 'class="avatar student has-request"' in page                                # a dot on every page
    page = client.get("/profile").get_data(as_text=True)
    assert "Friend requests" in page and "u2100001 wants to add you" in page
    page = client.post("/profile/friends/accept", data={"university_id": "u2100001", "csrf_token": token(client, "/profile")},
                       follow_redirects=True).get_data(as_text=True)
    assert "Friend requests" not in page and "Aisha Khan" in page


def test_home_screen_icon_and_short_name(client):
    """Adding the site to a phone home screen shows the WS icon and the short name WS."""
    page = client.get("/login").get_data(as_text=True)
    assert 'rel="apple-touch-icon"' in page
    assert 'name="apple-mobile-web-app-title" content="WS"' in page
    assert 'rel="manifest"' in page
    icon = client.get("/static/icons/apple-touch-icon.png")
    assert icon.status_code == 200 and icon.data[:8] == b"\x89PNG\r\n\x1a\n"
    manifest = client.get("/static/manifest.webmanifest").get_json(force=True)
    assert manifest["short_name"] == "WS" and manifest["name"] == "Warwick Washington Space"


# ---- sign in with a real university ID: a lowercase u and 7 digits, no separate sign up page ----

def sign_in(client, uid, password=""):
    return client.post("/login", data={"university_id": uid, "password": password, "csrf_token": token(client)})


def test_new_student_signs_in_with_only_a_valid_university_id(client):
    response = sign_in(client, "u1234567")
    assert response.status_code == 302
    assert "Hi u1234567" in client.get("/").get_data(as_text=True)


def test_same_student_signs_in_again_to_the_same_account(client):
    sign_in(client, "u1234567")
    client.post("/logout", data={"csrf_token": token(client, "/")})
    assert sign_in(client, "u1234567").status_code == 302


@pytest.mark.parametrize("bad_id", ["U1234567", "u123456", "u12345678", "1234567", "u12345a7", "u1234567x", "nobody"])
def test_ids_that_are_not_lowercase_u_and_seven_digits_are_refused(client, bad_id):
    response = sign_in(client, bad_id)
    assert response.status_code == 200
    assert "lowercase u followed by 7 digits" in response.get_data(as_text=True)


def test_there_is_no_separate_sign_up_page(client):
    assert client.get("/register").status_code == 404


def test_staff_and_admin_still_need_their_password(client):
    assert "The ID or password is not correct." in sign_in(client, "staff01").get_data(as_text=True)
    assert sign_in(client, "staff01", "demo123").status_code == 302


def test_a_new_id_never_becomes_staff_or_admin(client):
    sign_in(client, "u7654321")
    assert client.get("/analytics").status_code in (302, 403)


def test_time_boxes_step_in_thirty_minutes_by_default(client):
    login(client, "u2100001")
    assert 'step="1800"' in client.get("/bookings/new").get_data(as_text=True)


# ---- voice input in the chat ----

def test_chat_has_an_optional_microphone_button_and_a_privacy_note(client):
    login(client, "u2100001")
    page = client.get("/").get_data(as_text=True)
    assert 'id="chat-mic"' in page and 'aria-label="Speak your request"' in page
    assert "voice.js" in page
    assert "Voice is optional" in page and "Washington Space never stores your voice" in page


def test_microphone_button_starts_hidden_and_the_script_is_served(client):
    login(client, "u2100001")
    page = client.get("/").get_data(as_text=True)
    assert re.search(r'<button[^>]*id="chat-mic"[^>]*hidden', page)          # only shown when the browser can listen
    script = client.get("/static/voice.js")
    assert script.status_code == 200 and b"SpeechRecognition" in script.data
