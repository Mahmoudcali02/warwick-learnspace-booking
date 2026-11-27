"""Analytics outputs checked against small hand worked examples."""
from datetime import date

import pandas as pd
import pytest

from backend import analytics as an
from backend.config import Rules
from backend.models import Resource

RULES = Rules()
MON, FRI = date(2026, 11, 23), date(2026, 11, 27)


def row(i, resource, status, start, end, course="MSc Applied AI", user=1, units=1, rtype="Study room"):
    return {"booking_id": i, "resource": resource, "resource_type": rtype, "department": "Library",
            "units": units, "status": status, "course": course, "user_id": user,
            "start_at": f"2026-11-{start}", "end_at": f"2026-11-{end}"}


@pytest.fixture
def frame():
    return an.to_frame([
        row(1, "Room A", "Completed", "23 10:00", "23 12:00"),           # Monday
        row(2, "Room A", "No show", "24 10:00", "24 11:00"),             # Tuesday
        row(3, "Room A", "Cancelled", "24 13:00", "24 14:00"),
        row(4, "Room B", "Completed", "23 10:30", "23 11:00", course="BSc Computer Science", user=2),
    ])


RESOURCES = [Resource(1, "Room A", "Study room", "Library", "L1", 4),
             Resource(2, "Room B", "Study room", "Library", "L1", 4),
             Resource(3, "Room C", "Study room", "Library", "L1", 4)]


def test_kpis(frame):
    k = an.kpis(frame)
    assert k["total"] == 4 and k["cancelled"] == 1
    assert k["cancellation_rate"] == pytest.approx(0.25)
    assert k["no_show_rate"] == pytest.approx(1 / 3)    # one no show out of three finished bookings


def test_kpis_on_empty_frame_do_not_divide_by_zero():
    k = an.kpis(an.to_frame([]))
    assert k["total"] == 0 and k["cancellation_rate"] == 0.0 and k["no_show_rate"] == 0.0


def test_most_booked_orders_by_count(frame):
    table = an.most_booked(frame)
    assert table["resource"].tolist() == ["Room A", "Room B"]
    assert table["bookings"].tolist() == [3, 1]


def test_utilisation_counts_held_hours_only_and_includes_unused(frame):
    util = an.utilisation(frame, RESOURCES, MON, FRI, RULES).set_index("resource")
    # Room A: 2 h completed + 1 h no show = 3 h of 50 open hours. The cancelled hour is ignored.
    assert util.loc["Room A", "booked_hours"] == 3
    assert util.loc["Room A", "utilisation"] == pytest.approx(3 / 50)
    assert util.loc["Room C", "booked_hours"] == 0 and util.loc["Room C", "band"] == "Underused"


def test_utilisation_scales_with_units():
    frame = an.to_frame([row(1, "Laptops", "Completed", "23 08:00", "23 18:00", units=2)])
    util = an.utilisation(frame, [Resource(1, "Laptops", "Equipment", "Library", "Desk", 1, units=2)],
                          MON, MON, RULES)
    assert util.loc[0, "utilisation"] == pytest.approx(0.5)


def test_report_hours_follow_each_resource_type(frame):
    assert an.report_hours_per_day("Study room", RULES) == 10        # open all night, counted 08:00 to 18:00
    assert an.report_hours_per_day("Support session", RULES) == 8    # 09:00 to 17:00
    util = an.utilisation(frame, [Resource(9, "Python help", "Support session", "Library", "L1", 1)],
                          MON, FRI, RULES)
    assert util.loc[0, "capacity_hours"] == 40


def test_no_show_rate_by_resource_type(frame):
    frame.loc[3, "resource_type"] = "Equipment"
    table = an.no_shows_by_type(frame).set_index("resource_type")
    assert table.loc["Study room", "no_show_rate"] == pytest.approx(0.5)     # 1 of 2 finished
    assert table.loc["Equipment", "no_show_rate"] == 0.0
    assert an.no_shows_by_type(an.to_frame([])).empty


def test_heatmap_hand_example(frame):
    grid = an.heatmap(frame, n_resource_units=3, start=MON, end=FRI, rules=RULES)
    # Monday 10:00 to 11:00: Room A full hour + Room B half hour = 1.5 of 3 units
    assert grid.loc["Mon", 10] == pytest.approx(0.5)
    assert grid.loc["Mon", 11] == pytest.approx(1 / 3)
    assert grid.loc["Tue", 13] == 0.0            # cancelled booking does not count
    assert grid.values.max() <= 1.0


def test_busiest_slots(frame):
    grid = an.heatmap(frame, 3, MON, FRI, RULES)
    assert an.busiest_slots(grid, 1) == [("Mon", "10:00", pytest.approx(0.5))]


def test_weekly_trend_numbers_weeks_from_term_start(frame):
    trend = an.weekly_trend(frame, term_start=date(2026, 11, 16))
    assert trend.to_dict("records") == [{"week": 2, "bookings": 4}]


def test_in_period_filters_by_start(frame):
    assert len(an.in_period(frame, MON, MON)) == 2


def test_course_fairness_flags_gaps_and_merges_small_groups():
    rows = [row(i, "Room A", "Completed", "23 10:00", "23 11:00", course="MSc Applied AI", user=i)
            for i in range(1, 9)]
    rows += [row(10 + i, "Room A", "Completed", "24 10:00", "24 11:00", course="BSc Engineering", user=10 + i)
             for i in range(5)]
    rows += [row(30, "Room A", "Completed", "25 10:00", "25 11:00", course="MSc Tiny", user=30)]
    courses = [{"name": "MSc Applied AI", "enrolled": 40}, {"name": "BSc Engineering", "enrolled": 50},
               {"name": "MSc Tiny", "enrolled": 10}]
    table = an.course_fairness(an.to_frame(rows), courses, min_group=5).set_index("course")
    assert "MSc Tiny" not in table.index and "Other" in table.index      # one booker is hidden
    assert table.loc["MSc Applied AI", "flag"] == "High demand"          # 8/14 bookings, 40% of students
    assert table.loc["BSc Engineering", "flag"] == "Under served"        # 5/14 bookings, 50% of students
    assert table["booking_share"].sum() == pytest.approx(1.0)


def test_staff_bookings_are_left_out_of_fairness(frame):
    frame.loc[0, "course"] = "Staff"
    table = an.course_fairness(frame, [{"name": "MSc Applied AI", "enrolled": 1}], min_group=1)
    assert "Staff" not in set(table["course"])


def test_exports_contain_every_table_and_no_personal_columns(frame):
    tables = an.summary_tables(frame, RESOURCES, [{"name": "MSc Applied AI", "enrolled": 10}],
                               MON, FRI, MON, RULES)
    csv = an.to_csv(tables)
    for name in tables:
        assert f"# {name}" in csv
    assert "user_id" not in csv
    sheets = pd.read_excel(__import__("io").BytesIO(an.to_excel(tables)), sheet_name=None)
    assert set(sheets) == set(tables)


# speed: one calculation shared by the page and its five charts
def test_report_cache_builds_once_per_key():
    cache, calls = an.ReportCache(), []
    def build():
        calls.append(1)
        return "report"
    assert cache.get(("term", 1), build) == "report"
    assert cache.get(("term", 1), build) == "report"
    assert len(calls) == 1                                   # the second call reused the first result
    cache.get(("term", 2), build)                            # a new key, for example after a new booking
    assert len(calls) == 2


def test_report_cache_does_not_grow_without_limit():
    cache = an.ReportCache(max_items=2)
    for key in range(5):
        cache.get(key, lambda: key)
    assert len(cache) <= 2


def test_heatmap_on_a_large_frame_is_quick():
    import time
    rows = [row(i, f"Room {i % 9}", "Completed", f"{23 + i % 5} {8 + i % 9:02d}:00", f"{23 + i % 5} {9 + i % 9:02d}:00",
                user=i) for i in range(3000)]
    big, started = an.to_frame(rows), time.perf_counter()
    an.heatmap(big, 9, MON, FRI, RULES)
    assert time.perf_counter() - started < 0.5                # the old loop took several seconds here