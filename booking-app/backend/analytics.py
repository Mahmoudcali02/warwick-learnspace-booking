"""Analytics layer built on pandas. Only the administrator can open it.

Every function returns totals only. The input rows hold no names, emails or university IDs,
and course groups smaller than the agreed minimum are merged into "Other" so that no single
student can be picked out of a report.
"""
from datetime import date, timedelta
from io import BytesIO

import pandas as pd

from .config import STATUS_CANCELLED, STATUS_COMPLETED, STATUS_CONFIRMED, STATUS_NO_SHOW, Rules

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"]
HELD = {STATUS_CONFIRMED, STATUS_COMPLETED, STATUS_NO_SHOW}   # the slot was reserved


def to_frame(rows: list) -> pd.DataFrame:
    cols = ["booking_id", "resource", "resource_type", "department", "units", "status", "course",
            "user_id", "start_at", "end_at"]
    df = pd.DataFrame(rows, columns=cols)
    df["start_at"] = pd.to_datetime(df["start_at"], format="%Y-%m-%d %H:%M")
    df["end_at"] = pd.to_datetime(df["end_at"], format="%Y-%m-%d %H:%M")
    df["hours"] = (df["end_at"] - df["start_at"]).dt.total_seconds() / 3600
    df["weekday"] = df["start_at"].dt.day_of_week
    return df


def in_period(df: pd.DataFrame, start: date, end: date) -> pd.DataFrame:
    mask = (df["start_at"] >= pd.Timestamp(start)) & (df["start_at"] < pd.Timestamp(end) + pd.Timedelta(days=1))
    return df.loc[mask]


def open_weekdays(start: date, end: date) -> list:
    days, d = [], start
    while d <= end:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def report_hours_per_day(type_name: str, rules: Rules) -> int:
    """Hours a resource is open inside the reporting day (08:00 to 18:00 by default).
    Study rooms are open all night in term time, but counting those empty night hours
    would make every room look underused, so reports measure the day when demand is real."""
    opens, closes = rules.opening(type_name, in_term=True)
    first, last = rules.report_hours
    return max(0, min(closes, last) - max(opens, first))


def kpis(df: pd.DataFrame) -> dict:
    total = len(df)
    attended = int((df["status"] == STATUS_COMPLETED).sum())
    no_show = int((df["status"] == STATUS_NO_SHOW).sum())
    cancelled = int((df["status"] == STATUS_CANCELLED).sum())
    finished = attended + no_show
    return {
        "total": total,
        "cancelled": cancelled,
        "cancellation_rate": cancelled / total if total else 0.0,
        "no_show": no_show,
        "no_show_rate": no_show / finished if finished else 0.0,
        "upcoming": int((df["status"] == STATUS_CONFIRMED).sum()),
    }


def most_booked(df: pd.DataFrame, n: int = 6) -> pd.DataFrame:
    counts = df.groupby("resource").size().sort_values(ascending=False).head(n)
    return counts.rename("bookings").reset_index()


def utilisation(df: pd.DataFrame, resources: list, start: date, end: date, rules: Rules) -> pd.DataFrame:
    """Booked hours divided by the hours the resource was open, for every active resource.

    Resources with no bookings still appear with 0, which is how underused spaces are found.
    """
    days = len(open_weekdays(start, end))
    held = df[df["status"].isin(HELD)].groupby("resource")["hours"].sum()
    out = pd.DataFrame([{"resource": r.name, "type": r.type_name, "department": r.department,
                         "capacity_hours": days * report_hours_per_day(r.type_name, rules) * r.units}
                        for r in resources])
    if out.empty:
        return out.assign(booked_hours=[], utilisation=[], band=[])
    out["booked_hours"] = out["resource"].map(held).fillna(0.0)
    out["utilisation"] = (out["booked_hours"] / out["capacity_hours"]).where(out["capacity_hours"] > 0, 0.0)
    out["band"] = pd.cut(out["utilisation"], [-0.01, rules.underused_threshold, 0.85, 10],
                         labels=["Underused", "Normal", "High demand"]).astype(str)
    return out.sort_values("utilisation").reset_index(drop=True)


def heatmap(df: pd.DataFrame, n_resource_units: int, start: date, end: date, rules: Rules) -> pd.DataFrame:
    """Share of all resource units booked for each weekday and opening hour (0 to 1).

    Works on whole columns at once (one step per hour of the day) instead of looping over every
    booking, which keeps the dashboard quick with thousands of bookings."""
    hours = list(range(*rules.report_hours))
    grid = pd.DataFrame(0.0, index=WEEKDAYS, columns=hours)
    held = df[df["status"].isin(HELD) & (df["weekday"] < 5)]
    if not held.empty:
        midnight = held["start_at"].dt.normalize()
        for h in hours:
            slot_start = midnight + pd.Timedelta(hours=h)
            slot_end = slot_start + pd.Timedelta(hours=1)
            inside_start = held["start_at"].where(held["start_at"] > slot_start, slot_start)
            inside_end = held["end_at"].where(held["end_at"] < slot_end, slot_end)
            overlap = ((inside_end - inside_start).dt.total_seconds() / 3600).clip(lower=0)
            by_day = overlap.groupby(held["weekday"]).sum().reindex(range(5), fill_value=0.0)
            grid[h] = by_day.values
    day_counts = pd.Series([d.weekday() for d in open_weekdays(start, end)]).value_counts()
    for i, name in enumerate(WEEKDAYS):
        available = day_counts.get(i, 0) * n_resource_units
        grid.loc[name] = grid.loc[name] / available if available else 0.0
    return grid.clip(upper=1.0)


def busiest_slots(grid: pd.DataFrame, n: int = 3) -> list:
    stacked = grid.stack().sort_values(ascending=False).head(n)
    return [(day, f"{hour:02d}:00", float(share)) for (day, hour), share in stacked.items()]


def weekly_trend(df: pd.DataFrame, term_start: date) -> pd.DataFrame:
    week = ((df["start_at"] - pd.Timestamp(term_start)).dt.days // 7 + 1).rename("week")
    counts = df.groupby(week).size().rename("bookings").reset_index()
    return counts[counts["week"] >= 1].reset_index(drop=True)


def course_fairness(df: pd.DataFrame, courses: list, min_group: int) -> pd.DataFrame:
    """Compare each course's share of student bookings with its share of enrolled students.

    A gap of five points or more either way is flagged. Courses with fewer distinct bookers
    than the minimum group size are merged into "Other" before any share is shown.
    """
    students = df[df["course"] != "Staff"]
    bookers = students.groupby("course")["user_id"].nunique()
    enrol = {c["name"]: c["enrolled"] for c in courses}
    small = {name for name in set(enrol) | set(bookers.index) if bookers.get(name, 0) < min_group}
    label = students["course"].where(~students["course"].isin(small), "Other")
    book_share = label.value_counts(normalize=True)
    enrol_series = pd.Series({("Other" if n in small else n): v for n, v in enrol.items()})
    enrol_share = enrol_series.groupby(level=0).sum()
    enrol_share = enrol_share / enrol_share.sum() if enrol_share.sum() else enrol_share
    out = pd.DataFrame({"booking_share": book_share, "student_share": enrol_share}).fillna(0.0)
    out["gap_points"] = (out["booking_share"] - out["student_share"]) * 100
    out["flag"] = pd.cut(out["gap_points"], [-1000, -5, 5, 1000], right=False,
                         labels=["Under served", "Balanced", "High demand"]).astype(str)
    return out.rename_axis("course").reset_index().sort_values("booking_share", ascending=False)


def no_shows_by_type(df: pd.DataFrame) -> pd.DataFrame:
    """No show rate for each type of resource, out of bookings that have finished."""
    finished = df[df["status"].isin({STATUS_COMPLETED, STATUS_NO_SHOW})]
    if finished.empty:
        return pd.DataFrame(columns=["resource_type", "finished", "no_shows", "no_show_rate"])
    out = finished.groupby("resource_type").agg(finished=("status", "size"),
                                                no_shows=("status", lambda s: int((s == STATUS_NO_SHOW).sum())))
    out["no_show_rate"] = out["no_shows"] / out["finished"]
    return out.reset_index().sort_values("no_show_rate", ascending=False)


def by_department(df: pd.DataFrame) -> pd.DataFrame:
    return df.groupby("department").agg(bookings=("booking_id", "count"),
                                        hours=("hours", "sum")).reset_index().sort_values("bookings",
                                                                                          ascending=False)


def summary_tables(df, resources, courses, start, end, term_start, rules) -> dict:
    """Every report table in one dictionary, used by the dashboard and the exports."""
    units = sum(r.units for r in resources)
    k = kpis(df)
    util = utilisation(df, resources, start, end, rules)
    return {
        "Key figures": pd.DataFrame([
            {"measure": "Total bookings", "value": k["total"]},
            {"measure": "Cancellation rate (%)", "value": round(k["cancellation_rate"] * 100, 1)},
            {"measure": "No show rate (%)", "value": round(k["no_show_rate"] * 100, 1)},
            {"measure": "Average utilisation (%)", "value": round(util["utilisation"].mean() * 100, 1)
             if not util.empty else 0.0},
        ], dtype=object),
        "Most booked": most_booked(df, 10),
        "Utilisation": util.round(3),
        "Busiest hours": heatmap(df, units, start, end, rules).round(3).rename_axis("day").reset_index(),
        "Weekly trend": weekly_trend(df, term_start),
        "Course fairness": course_fairness(df, courses, rules.min_group_size).round(3),
        "By department": by_department(df).round(1),
        "No shows by type": no_shows_by_type(df).round(3),
    }


def to_excel(tables: dict) -> bytes:
    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, table in tables.items():
            table.to_excel(writer, sheet_name=name[:31], index=False)
    return buffer.getvalue()


def to_csv(tables: dict) -> str:
    parts = []
    for name, table in tables.items():
        parts.append(f"# {name}\n" + table.to_csv(index=False))
    return "\n".join(parts)


def period_label(start: date, end: date) -> str:
    return f"{start:%d %b %Y} to {end:%d %b %Y}"


class ReportCache:
    """Keeps finished reports and charts in memory, so the dashboard and its five charts share one
    calculation instead of six. The key includes a fingerprint of the bookings table, so any new,
    changed or deleted booking gives a new key and a fresh report."""

    def __init__(self, max_items: int = 40):
        self.max_items = max_items
        self._store = {}

    def get(self, key, build):
        if key not in self._store:
            if len(self._store) >= self.max_items:
                self._store.clear()            # simple and safe: old reports are rebuilt when asked for
            self._store[key] = build()
        return self._store[key]

    def __len__(self) -> int:
        return len(self._store)