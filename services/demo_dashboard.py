"""Deterministic USD scenario. Each occupied room is a paid room."""

import json
from datetime import date, timedelta
from pathlib import Path
from random import Random

DATA = json.loads(Path(__file__).with_name("dashboard.json").read_text())
DAY = timedelta(days=1)
PERIODS = ("Today", "Yesterday", "MTD", "YTD")
DEPARTMENTS = ("rooms", "food", "spa", "other")


def business_date(default):
    return (
        date.fromisoformat(DATA["business_date"]) if DATA["business_date"] else default
    )


def ratio(a, b):
    return a / b if b else 0


def daily(day, anchor, code="coral_demo"):
    profile = DATA["properties"][code]
    if day in (anchor, anchor - DAY):
        return profile["today" if day == anchor else "yesterday"]
    rng = Random(day.toordinal() if code == "coral_demo" else f"{code}-{day}")
    demand = (
        profile["monthly_sold"][day.month - 1]
        + profile["weekly_adjustment"][day.weekday()]
    )
    rate = profile["base_adr"] + demand - 160
    prior = day.year < anchor.year
    sold = demand + rng.randint(-9, 8) - 4 * prior
    return dict(
        sold=sold,
        rooms=sold * (rate + rng.randint(-12, 12) - 10 * prior),
        food=sold * rng.randint(62, 84),
        spa=sold * rng.randint(12, 21),
        other=sold * rng.randint(6, 12),
        budget=demand * (rate + 96),
    )


def summarize(rows):
    s = {k: sum(r.get(k, 0) for r in rows) for k in (*DEPARTMENTS, "sold", "budget")}
    available = len(rows) * DATA["rooms"]
    total = sum(s[k] for k in DEPARTMENTS)
    return dict(
        **s,
        total=total,
        occupancy=100 * ratio(s["sold"], available),
        adr=ratio(s["rooms"], s["sold"]),
        revpar=ratio(s["rooms"], available),
        variance=total - s["budget"],
        achievement=100 * ratio(total, s["budget"]),
    )


def last_year(day):
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return day.replace(year=day.year - 1, day=28)


def report(anchor, period, code="coral_demo"):
    end = anchor - DAY if period == "Yesterday" else anchor
    start = {"MTD": end.replace(day=1), "YTD": end.replace(month=1, day=1)}.get(
        period, end
    )

    def aggregate(a, b):
        return summarize(
            [daily(a + i * DAY, anchor, code) for i in range((b - a).days + 1)]
        )

    ly = aggregate(last_year(start), last_year(end))
    previous = aggregate(start - DAY, end - DAY) if period in PERIODS[:2] else ly
    return start, end, aggregate(start, end), previous, ly


def forecast(anchor, code="coral_demo"):
    return [
        dict(day=anchor + i * DAY, sold=n, rooms=n * adr)
        for i, (n, adr) in enumerate(DATA["properties"][code]["forecast_sold_adr"], 1)
    ]
