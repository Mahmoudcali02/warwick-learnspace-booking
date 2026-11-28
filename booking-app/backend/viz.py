"""Numbers and geometry for the analytics page charts.

Everything here is read from the same report (the bookings frame and the summary tables) that feeds
the Excel and CSV exports, so every chart agrees with the downloads. Only totals leave this module:
no names, emails or university IDs.
"""
import math
from datetime import date, timedelta

import pandas as pd

from .config import STATUS_CANCELLED, STATUS_COMPLETED, STATUS_CONFIRMED, STATUS_NO_SHOW

DEADLINE_WEEKS = (6, 10)           # weeks of term that hold coursework deadlines
NO_SHOW_TARGET = 0.05              # agreed target: fewer than 5% of finished bookings missed
HIGH_DEMAND = 0.85                 # above this share of open hours a resource counts as high demand

# Stacking order, bottom to top. Colours were checked for colour blind separation with the dataviz
# validator in this order, so keep the order and the colours together.
STATUSES = [(STATUS_COMPLETED, "Completed", "s-done"), (STATUS_NO_SHOW, "No show", "s-miss"),
            (STATUS_CANCELLED, "Cancelled", "s-cancel"), (STATUS_CONFIRMED, "Upcoming", "s-up")]
DEPARTMENT_SLOTS = 5               # five validated colours. Any further departments fold into "Other".


def nice_ticks(low: float, high: float, count: int = 4) -> list:
    """Round axis ticks (steps of 1, 2, 2.5 or 5 times a power of ten) covering low to high."""
    raw = max(high - low, 1e-9) / count
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    ticks = [math.floor(low / step) * step]
    while ticks[-1] < high - 1e-9:
        ticks.append(round(ticks[-1] + step, 10))
    return ticks


def _pct(part: float, whole: float) -> float:
    return round(part / whole * 100, 2) if whole else 0.0


def weekly_by_status(frame: pd.DataFrame, term_start: date) -> dict:
    """Bookings per week of term, split by status, for the stacked column chart."""
    if frame.empty:
        return {"weeks": [], "ticks": [0, 1], "max": 1}
    week = (frame["start_at"] - pd.Timestamp(term_start)).dt.days // 7 + 1
    table = frame.groupby([week.rename("week"), "status"]).size().unstack(fill_value=0)
    table = table[table.index >= 1]
    totals = table.sum(axis=1)
    ticks = nice_ticks(0, float(totals.max()) if len(totals) else 1)
    weeks = []
    for w, row in table.iterrows():
        total = int(row.sum())
        start = term_start + timedelta(weeks=int(w) - 1)
        parts = [{"label": label, "css": css, "count": int(row.get(status, 0)),
                  "share": _pct(row.get(status, 0), total)} for status, label, css in STATUSES]
        weeks.append({"week": int(w), "total": total, "height": _pct(total, ticks[-1]),
                      "starts": f"{start:%d %b}", "deadline": int(w) in DEADLINE_WEEKS,
                      "parts": [p for p in parts if p["count"]],
                      "tip": "\n".join(f"{p['label']}: {p['count']}" for p in parts if p["count"])})
    return {"weeks": weeks, "ticks": [{"v": f"{t:g}", "at": _pct(t, ticks[-1])} for t in ticks], "max": ticks[-1]}


def sparkline(values: list, width: int = 132, height: int = 40) -> dict | None:
    """A tiny line of weekly totals for the Total bookings tile."""
    if len(values) < 2:
        return None
    top, low = max(values), min(values)
    span = (top - low) or 1
    pts = [(round(i * width / (len(values) - 1), 1), round(4 + (height - 8) * (1 - (v - low) / span), 1))
           for i, v in enumerate(values)]
    line = "M" + " L".join(f"{x},{y}" for x, y in pts)
    return {"w": width, "h": height, "line": line, "area": f"{line} L{width},{height} L0,{height} Z",
            "last": pts[-1], "peak": pts[values.index(top)]}


def ring(share: float, marker: float | None = None, ticks: int = 60) -> list:
    """Tick marks around a circle. The first share of them are filled; one can mark a threshold."""
    filled = round(min(max(share, 0), 1) * ticks)
    mark = round(marker * ticks) if marker is not None else None
    return [{"i": i, "angle": i * 360 / ticks, "on": i < filled, "mark": i == mark,
             "hue": 285 - i * 60 // ticks} for i in range(ticks)]


def departments(table: pd.DataFrame) -> dict:
    """Share of bookings by department for the donut. Small departments past the five colours fold into Other."""
    rows = table.sort_values("bookings", ascending=False).to_dict("records")
    if len(rows) > DEPARTMENT_SLOTS:
        rest = rows[DEPARTMENT_SLOTS - 1:]
        rows = rows[:DEPARTMENT_SLOTS - 1] + [{"department": "Other", "bookings": sum(r["bookings"] for r in rest),
                                               "hours": sum(r["hours"] for r in rest)}]
    total = sum(r["bookings"] for r in rows)
    offset, out = 0.0, []
    for slot, r in enumerate(rows):
        share = _pct(r["bookings"], total)
        gap = 0.6 if len(rows) > 1 else 0
        out.append({"name": r["department"], "bookings": int(r["bookings"]), "hours": float(r["hours"]),
                    "share": share, "slot": slot + 1, "len": max(share - gap, 0.2), "off": round(offset, 2)})
        offset += share
    return {"total": total, "segments": out}


def heat_dots(grid: pd.DataFrame, busiest: list) -> dict:
    """Weekday by hour dot matrix. Dot area and colour both grow with the share of resources booked."""
    top = float(grid.values.max()) if grid.size else 0.0
    ranks = {(d, h): n for n, (d, h, _s) in enumerate(busiest, start=1)}
    rows = []
    day_means = grid.mean(axis=1)
    top_mean = float(day_means.max()) or 1.0
    for day in grid.index:
        cells = []
        for h in grid.columns:
            share = float(grid.loc[day, h])
            rel = share / top if top else 0.0
            cells.append({"hour": f"{h:02d}:00", "pct": round(share * 100), "size": round(18 + 82 * math.sqrt(rel), 1),
                          "tone": round(15 + 85 * rel, 1), "rank": ranks.get((day, f"{h:02d}:00"))})
        mean = float(day_means[day])
        rows.append({"day": day, "cells": cells, "mean": round(mean * 100), "mean_w": _pct(mean, top_mean)})
    return {"rows": rows, "hours": [f"{h:02d}" for h in grid.columns], "top": round(top * 100)}


def leaderboard(most: pd.DataFrame, util: pd.DataFrame, total: int) -> list:
    types = dict(zip(util["resource"], util["type"])) if not util.empty else {}
    top = int(most["bookings"].max()) if not most.empty else 1
    return [{"rank": n, "resource": r["resource"], "type": types.get(r["resource"], ""),
             "bookings": int(r["bookings"]), "share": _pct(r["bookings"], total), "width": _pct(r["bookings"], top)}
            for n, r in enumerate(most.to_dict("records"), start=1)]


def utilisation_bars(util: pd.DataFrame, threshold: float) -> dict:
    rows = util.sort_values("utilisation", ascending=False).to_dict("records")
    ticks = nice_ticks(0, max([r["utilisation"] for r in rows] + [threshold, 0.01]))
    top = ticks[-1]
    bars = [{"resource": r["resource"], "type": r["type"], "pct": round(r["utilisation"] * 100),
             "booked": round(float(r["booked_hours"])), "open": round(float(r["capacity_hours"])),
             "width": _pct(r["utilisation"], top),
             "band": "low" if r["utilisation"] < threshold else ("high" if r["utilisation"] > HIGH_DEMAND else "mid")}
            for r in rows]
    return {"bars": bars, "ticks": [{"v": f"{t * 100:g}%", "at": _pct(t, top)} for t in ticks],
            "low_at": _pct(threshold, top), "high_at": _pct(HIGH_DEMAND, top) if top > HIGH_DEMAND else None,
            "threshold": round(threshold * 100)}


def dumbbells(fair: pd.DataFrame) -> dict:
    rows = fair.to_dict("records")
    ticks = nice_ticks(0, max([max(r["booking_share"], r["student_share"]) for r in rows] + [0.05]))
    top = ticks[-1]
    out = []
    for r in rows:
        b, s = r["booking_share"], r["student_share"]
        out.append({"course": r["course"], "flag": r["flag"], "gap": round(float(r["gap_points"]), 1),
                    "b": round(b * 100, 1), "s": round(s * 100, 1),
                    "b_at": _pct(b, top), "s_at": _pct(s, top),
                    "lo": _pct(min(b, s), top), "len": _pct(abs(b - s), top)})
    return {"rows": out, "ticks": [{"v": f"{t * 100:g}%", "at": _pct(t, top)} for t in ticks]}


def no_show_bars(table: pd.DataFrame) -> dict:
    rows = table.to_dict("records")
    ticks = nice_ticks(0, max([float(r["no_show_rate"]) for r in rows] + [NO_SHOW_TARGET]) * 1.1)
    top = ticks[-1]
    bars = [{"type": r["resource_type"], "pct": round(float(r["no_show_rate"]) * 100, 1), "finished": int(r["finished"]),
             "missed": int(r["no_shows"]), "width": _pct(r["no_show_rate"], top),
             "over": float(r["no_show_rate"]) > NO_SHOW_TARGET} for r in rows]
    return {"bars": bars, "ticks": [{"v": f"{t * 100:g}%", "at": _pct(t, top)} for t in ticks],
            "target_at": _pct(NO_SHOW_TARGET, top), "target": round(NO_SHOW_TARGET * 100)}


def build(report: dict, rules, k: dict, avg_util: float, busiest: list) -> dict:
    """Everything the analytics page draws, in one dictionary."""
    tables, frame = report["tables"], report["frame"]
    weekly = weekly_by_status(frame, report["term_start"])
    cancel_dots = round(k["cancellation_rate"] * 100)
    no_show_top = nice_ticks(0, max(k["no_show_rate"], NO_SHOW_TARGET) * 1.3)[-1]
    return {
        "weekly": weekly,
        "spark": sparkline([w["total"] for w in weekly["weeks"]]),
        "util_ring": ring(avg_util, rules.underused_threshold),
        "cancel_dots": [i < cancel_dots for i in range(100)],
        "no_show_bullet": {"width": _pct(k["no_show_rate"], no_show_top), "target_at": _pct(NO_SHOW_TARGET, no_show_top),
                           "top": f"{no_show_top * 100:g}%", "target": round(NO_SHOW_TARGET * 100)},
        "departments": departments(tables["By department"]),
        "heat": heat_dots(report["grid"], busiest),
        "leaders": leaderboard(tables["Most booked"].head(6), tables["Utilisation"], k["total"]),
        "util": utilisation_bars(tables["Utilisation"], rules.underused_threshold),
        "fair": dumbbells(tables["Course fairness"]),
        "no_shows": no_show_bars(tables["No shows by type"]),
        "no_show_target": NO_SHOW_TARGET,
    }
