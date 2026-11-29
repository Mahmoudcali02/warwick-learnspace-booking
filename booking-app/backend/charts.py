"""Matplotlib charts for the dashboard, returned as PNG bytes so Flask can serve them."""
from io import BytesIO

import matplotlib

matplotlib.use("Agg")   # no screen on the server
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

# matches the site theme: violet for the main series, soft pink for comparisons, orange for warnings
BLUE, GREY, ORANGE, INK = "#7B4FD6", "#EBB0DA", "#E0700F", "#16181D"

plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.edgecolor": "#D5D9E4", "font.family": "sans-serif", "axes.labelcolor": INK, "xtick.color": INK,
                     "ytick.color": INK, "axes.titleweight": "bold"})


def _png(fig) -> bytes:
    buffer = BytesIO()
    fig.savefig(buffer, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    return buffer.getvalue()


def _empty(message: str = "No bookings in this period") -> bytes:
    fig, ax = plt.subplots(figsize=(6, 2))
    ax.axis("off")
    ax.text(0.5, 0.5, message, ha="center", va="center", color=INK)
    return _png(fig)


def most_booked_chart(table: pd.DataFrame) -> bytes:
    if table.empty:
        return _empty()
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    data = table.iloc[::-1]
    bars = ax.barh(data["resource"], data["bookings"], color=BLUE)
    ax.bar_label(bars, padding=3, fontsize=9)
    ax.set_xlabel("Bookings")
    ax.set_title("Most booked resources", loc="left")
    return _png(fig)


def heatmap_chart(grid: pd.DataFrame) -> bytes:
    fig, ax = plt.subplots(figsize=(6.4, 3.0))
    image = ax.imshow(grid.values * 100, cmap="RdPu", vmin=0, vmax=100, aspect="auto")
    ax.set_xticks(range(len(grid.columns)), [f"{h:02d}" for h in grid.columns])
    ax.set_yticks(range(len(grid.index)), grid.index)
    for (i, j), value in pd.DataFrame(grid.values).stack().items():
        ax.text(j, i, f"{value * 100:.0f}", ha="center", va="center", fontsize=8,
                color="white" if value > 0.55 else INK)
    ax.set_xlabel("Hour of day")
    ax.set_title("Share of resources booked (%)", loc="left")
    fig.colorbar(image, ax=ax, fraction=0.03, pad=0.02)
    return _png(fig)


def weekly_trend_chart(table: pd.DataFrame, deadline_weeks: tuple = (6, 10)) -> bytes:
    if table.empty:
        return _empty()
    fig, ax = plt.subplots(figsize=(6.4, 3.0))
    for week in [w for w in deadline_weeks if table["week"].min() <= w <= table["week"].max()]:
        ax.axvspan(week - 0.5, week + 0.5, color="#FBE1F5", zorder=0)
    ax.plot(table["week"], table["bookings"], color=BLUE, marker="o", linewidth=2)
    peak = table.loc[table["bookings"].idxmax()]
    ax.annotate(f"Peak {int(peak['bookings'])}", (peak["week"], peak["bookings"]),
                textcoords="offset points", xytext=(-30, 8), color=ORANGE, fontweight="bold")
    ax.set_xticks(table["week"])
    ax.set_xlabel("Week of term (shaded weeks hold coursework deadlines)")
    ax.set_ylabel("Bookings")
    ax.set_title("Bookings per week", loc="left")
    return _png(fig)


def fairness_chart(table: pd.DataFrame) -> bytes:
    if table.empty:
        return _empty()
    fig, ax = plt.subplots(figsize=(6.4, 3.2))
    y = range(len(table))
    ax.barh([i + 0.2 for i in y], table["booking_share"] * 100, height=0.4, color=BLUE, label="Share of bookings")
    ax.barh([i - 0.2 for i in y], table["student_share"] * 100, height=0.4, color=GREY, label="Share of students")
    ax.set_yticks(list(y), table["course"])
    ax.invert_yaxis()
    ax.set_xlabel("Percent")
    ax.legend(frameon=False, loc="lower right")
    ax.set_title("Fair access by course", loc="left")
    return _png(fig)


def utilisation_chart(table: pd.DataFrame, threshold: float) -> bytes:
    if table.empty:
        return _empty("No resources")
    fig, ax = plt.subplots(figsize=(6.4, 0.32 * len(table) + 1))
    colours = [ORANGE if u < threshold else BLUE for u in table["utilisation"]]
    ax.barh(table["resource"], table["utilisation"] * 100, color=colours)
    ax.axvline(threshold * 100, color=INK, linestyle="--", linewidth=1)
    ax.text(threshold * 100 + 1, len(table) - 0.6, "underused line", fontsize=8)
    ax.set_xlabel("Percent of open hours booked")
    ax.set_title("Utilisation by resource", loc="left")
    return _png(fig)