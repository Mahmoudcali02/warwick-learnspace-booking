# Washington Space

A booking system for learning resources at the University of Warwick: study rooms, computer labs, lecture rooms, group spaces, equipment loans and support sessions.

WM9QF Programming for Artificial Intelligence, group project.

## Overview

Washington Space is one Flask web application with three layers and a SQLite database.

| Part | Folder | What it does |
| --- | --- | --- |
| Web layer | `booking-app/backend/routes.py`, `auth.py`, `web.py` | Pages, sign in, roles, CSRF checks |
| Service layer | `booking-app/backend/services.py`, `analytics.py` | Booking rules, clash detection, permissions, reports |
| Data layer | `booking-app/backend/repositories.py`, `database.py`, `schema.sql` | All SQL, one repository per table group |
| Templates and styles | `booking-app/frontend/`, `booking-app/static/` | Jinja2 HTML and CSS. The pages contain no JavaScript |

Every page, chart and report is produced in Python. The browser receives plain HTML, CSS and SVG.

## Setup and Running

### Prerequisites

- Python 3.10 or newer (developed on 3.12)
- Git

Nothing else is needed. SQLite ships with Python, and the font is stored in the repository.

### 1. Get the code

```
git clone https://github.com/Mahmoudcali02/warwick-learnspace-booking.git
cd warwick-learnspace-booking
```

### 2. Create a virtual environment and install the packages

Windows (PowerShell):

```
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

macOS or Linux:

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Start the app

```
cd booking-app
python run.py
# Runs on http://127.0.0.1:5000
```

On the first run `run.py` creates `booking-app/instance/booking.db` and fills it with synthetic sample data: about 160 students, staff, 14 resources and a term of past and future bookings. The terminal prints the date of the clash demo day.

To start again with fresh data, stop the app, delete the `booking-app/instance` folder and run `python run.py` again.

### 4. Sign in with a demo account

All demo accounts use the password `demo123`.

| Role | University ID | What this account can do |
| --- | --- | --- |
| Student | `u2100001` | Search and book resources, manage own bookings, check in |
| Staff | `staff01` | As a student, plus staff only rooms such as lecture theatres |
| Administrator | `admin01` | Everything, plus analytics, exports, resources, people and attendance |

### 5. Configuration

Settings are read from environment variables, so nothing secret is stored in the code.

| Variable | Default | Purpose |
| --- | --- | --- |
| `BOOKING_DB` | `booking-app/instance/booking.db` | Path to the SQLite database file |
| `BOOKING_SECRET` | `dev-only-change-me` | Secret key that signs the session cookie. Set a long random value outside development |
| `BOOKING_LOGIN` | `demo` | `demo` uses university ID and password. `university` uses Warwick single sign on |
| `PORT` | `5000` | Port the app listens on |

Example in PowerShell:

```
$env:BOOKING_SECRET = "a-long-random-value"
python run.py
```

The booking rules (opening hours, longest booking, how far ahead people can book and so on) live in the `Rules` class in `booking-app/backend/config.py`.

### 6. Data retention job

Personal details are removed one year after a student graduates. The administrator can run this from the People page, or it can be scheduled to run daily:

```
cd booking-app
flask --app run retention
```

## Running the Tests

From the repository folder:

```
python -m pytest
```

All 176 tests should pass. `pytest.ini` points pytest at `booking-app/test`, so the command also works from inside `booking-app`.

Coverage report:

```
coverage run -m pytest
coverage report -m
```

| Test file | What it covers |
| --- | --- |
| `test_rules.py` | Time rules, opening hours, the overlap rule, shared equipment units |
| `test_service.py` | Create, update, cancel and delete, clash detection, booking limits, permissions, audit trail |
| `test_concurrency.py` | Two people booking the same slot at the same moment: exactly one succeeds |
| `test_repositories.py` | SQL queries and the database constraints |
| `test_database.py` | Schema creation, lookup tables, transactions |
| `test_routes.py` | Every page, role access, CSRF, the live clash demo flow, no outside scripts or fonts |
| `test_login.py` | Demo login and the university single sign on strategy |
| `test_admin.py` | Managing resources, access rules and graduation dates |
| `test_analytics.py` | Key figures, utilisation, heatmap, fairness, exports, the report cache |
| `test_seed.py` | The sample data generator |

Tests use an in-memory database and a fixed clock, so they never depend on today's date or touch the real database.

## Features

### Students and staff

- Search free resources by type, date, time, capacity and accessibility
- Book a slot, with the day's timetable showing Free, Booked, Your booking and Clash
- When a slot clashes, the form explains why and the timetable beside it shows the free times that day
- View, change and cancel their own bookings
- Check in by card tap from 15 minutes before the start until 15 minutes after it
- Staff can also book staff only rooms. Some labs are limited to students of one department

### Administrator

- View, change and delete any booking, and record attendance
- Analytics dashboard: key figures, most booked resources, utilisation, a busy hours heatmap, weekly trend, course fairness and no shows by type
- Filter reports by period and export them as Excel or CSV
- Add and edit resources, set who may book them and take them out of use
- Manage people, set graduation dates and run the retention job
- See people flagged for repeated no shows

### Booking rules

| Rule | Value |
| --- | --- |
| Slot length | Bookings start and end on the half hour |
| Shortest booking | 1 hour |
| Longest booking | 2 hours (4 hours for equipment, 1.5 hours for computer labs) |
| Booking window | Up to 30 days ahead (no limit for the administrator) |
| Bookings per resource | At most 2 upcoming bookings per person on one resource |
| Clash | A resource cannot be booked twice for overlapping times. Shared equipment clashes only when every unit is taken |
| Personal clash | A person cannot hold two bookings at the same time |
| No show | No check in by 15 minutes after the start. More than 2 no shows flags the person |
| Opening hours | Differ by resource type and between term time and vacation |

## How a Booking is Checked

1. The student submits the booking form. `web.py` checks the CSRF token and that the person is signed in.
2. `routes.py` reads the form and calls `BookingService.create` in `services.py`.
3. The service opens a transaction with SQLite's write lock (`BEGIN IMMEDIATE`). A second request for the same moment waits here until the first has finished.
4. Inside that lock it checks permissions, the time rules, the booking window, resource clashes, personal clashes and the booking limit.
5. If every check passes, `BookingRepository.add` saves the booking and `AuditRepository` records who made it. Both are committed together.
6. If any check fails, nothing is saved. Every reason is shown on the form, next to the day's timetable so a free time can be picked.

## Database

SQLite, created from `booking-app/backend/schema.sql`. Foreign keys are switched on for every connection.

| Table | Holds |
| --- | --- |
| `departments`, `courses` | Organisational structure and course sizes (used for fairness reports) |
| `roles` | student, staff, admin |
| `users` | University ID, name, email, role, course, password hash, graduation date |
| `resource_types`, `resources` | What can be booked, where it is, capacity, units and audience |
| `resource_access` | Departments allowed to book a restricted resource |
| `booking_statuses`, `booking_reasons` | Lookup tables (Confirmed, Completed, Cancelled, No show) |
| `bookings` | Who booked what, when, why, and the check in time |
| `audit_log` | Every create, update, cancel, delete, check in and no show, with the person who did it |
| `app_meta` | Term dates and other settings |

An index on `bookings(resource_id, start_at, end_at)` keeps the clash check fast.

## Security and Privacy

- Passwords are stored as salted hashes (Werkzeug), never as plain text
- Every form carries a CSRF token, checked on each POST
- Session cookies are HTTP only and SameSite Lax
- Role checks run in the service layer as well as on the pages, so a hidden button is never the only protection
- University IDs are masked for everyone except the administrator
- Reports merge groups smaller than 5 people so no individual can be picked out
- Personal details are removed one year after graduation
- The pages load nothing from other websites. Fonts are served by the app itself
- The login is behind one small interface (the strategy pattern). Setting `BOOKING_LOGIN=university` switches to Warwick single sign on through Shibboleth, and the app never sees the university password

## Tech Stack

| Layer | Technology | Version | Purpose |
| --- | --- | --- | --- |
| Language | Python | 3.10+ | Whole application |
| Web | Flask | 3.0+ | Routing, sessions, application factory |
| Web | Jinja2 | with Flask | HTML templates |
| Web | Werkzeug | with Flask | Password hashing, development server |
| Data | SQLite | with Python | Relational database |
| Analysis | pandas | 2.0+ | Utilisation, heatmap, trends and fairness reports |
| Charts | Python SVG geometry (`viz.py`) | own code | Dashboard charts drawn as inline SVG |
| Charts | Matplotlib | 3.7+ | PNG versions of the report charts |
| Export | openpyxl | 3.1+ | Excel report export |
| Testing | pytest | 8.0+ | Unit and integration tests |
| Testing | coverage | 7.0+ | Test coverage report |
| Styling | CSS | own code | Layout and theme. No JavaScript |
| Font | Plus Jakarta Sans | bundled | Typography (SIL Open Font License) |

## Project Structure

```
warwick-learnspace-booking/
|
+-- booking-app/
|   +-- run.py                       # Starts the app. Creates and seeds the database on the first run
|   |
|   +-- backend/
|   |   +-- __init__.py              # Application factory (create_app) and the retention command
|   |   +-- config.py                # Rules, Settings, roles, statuses and resource types
|   |   +-- models.py                # Dataclasses: User, Resource, Booking
|   |   +-- schema.sql               # Tables, keys, checks and indexes
|   |   +-- database.py              # SQLite connection and locked transactions
|   |   +-- repositories.py          # All SQL: users, resources, bookings, audit log
|   |   +-- services.py              # Business rules, clash detection, permissions, retention
|   |   +-- analytics.py             # pandas reports, Excel and CSV export, report cache
|   |   +-- viz.py                   # Chart geometry for the dashboard (SVG)
|   |   +-- charts.py                # Matplotlib PNG charts
|   |   +-- login.py                 # Login strategies: demo and Warwick single sign on
|   |   +-- auth.py                  # Sign in and sign out pages
|   |   +-- web.py                   # Per request database, current user, role checks, CSRF
|   |   +-- routes.py                # Booking, search, analytics and admin pages
|   |   +-- seed.py                  # Synthetic sample data (no real student data)
|   |
|   +-- frontend/                    # Jinja2 templates
|   |   +-- base.html                # Shared layout and navigation
|   |   +-- login.html
|   |   +-- student_home.html
|   |   +-- search.html
|   |   +-- booking_form.html        # Booking form with the day's timetable
|   |   +-- bookings.html
|   |   +-- confirm_delete.html
|   |   +-- analytics.html
|   |   +-- admin_resources.html
|   |   +-- resource_form.html
|   |   +-- admin_people.html
|   |   +-- error.html
|   |
|   +-- static/
|   |   +-- style.css
|   |   +-- theme.css
|   |   +-- analytics.css
|   |   +-- fonts/                   # Plus Jakarta Sans, served locally
|   |
|   +-- test/                        # pytest suite (176 tests)
|   +-- instance/                    # booking.db, created by run.py (not committed)
|
+-- tools/
|   +-- fetch_fonts.py               # Downloads the font into static/fonts
|
+-- requirements.txt
+-- pytest.ini
+-- README.md
```

## Development Process

- Work is planned on the GitHub project board (Warwick-Washington Space), with one issue per requirement
- Each feature is built on its own branch and merged into `main` through a pull request
- Features are written tests first: a failing test, then the code that makes it pass, then a commit
- Stakeholder feedback from the mock interviews led to the three roles, the retention rule, the check in rules and the single sign on design.