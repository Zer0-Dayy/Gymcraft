from datetime import timedelta
from itertools import combinations
from math import ceil
from uuid import uuid4

from .catalog import compatible

WARMUP_SECONDS = 5 * 60
SETUP_SECONDS = 2 * 60
SET_SECONDS = 45
REST_SECONDS = 90
MINIMUM_MINUTES = 20

# Each position is ordered by the suitability of the movement for that day.
ROUTINES = (
    ("Full body A", (
        ("wg-371", "wg-203", "wg-1734", "air-squat"),
        ("wg-129", "wg-537", "incline-pushup", "wg-1551", "wall-pushup"),
        ("wg-355", "band-pullup", "wg-475", "wg-81", "wg-2669", "glute-bridge"),
    ), (
        ("wg-366", "wg-1652", "kettlebell-swing", "glute-bridge"),
        ("wg-458", "dead-bug"),
    )),
    ("Full body B", (
        ("wg-203", "wg-371", "wg-1734", "split-squat"),
        ("wg-543", "wg-567", "wg-537", "incline-pushup", "wg-1551", "wall-pushup"),
        ("wg-1117", "wg-81", "wg-2669", "band-pullup", "wg-475", "wg-355", "dead-bug"),
    ), (
        ("wg-1652", "wg-366", "kettlebell-swing", "glute-bridge"),
        ("wg-369", "wg-458"),
    )),
)


def target(exercise, sets=2):
    if exercise["tracking"] == "timed":
        low, high = 20, 30
    elif exercise["id"] == "wg-475":
        low, high = 4, 8
    else:
        low, high = 8, 12
    return {
        "slot": uuid4().hex, "exercise_id": exercise["id"], "sets": sets,
        "low": low, "high": high, "skipped": False,
    }


def estimate(items):
    return ceil((WARMUP_SECONDS + sum(
        SETUP_SECONDS + item["sets"] * SET_SECONDS + (item["sets"] - 1) * REST_SECONDS
        for item in items if not item.get("skipped")
    )) / 60)


def build_routine(index, gear, budget, catalog):
    title, core, accessories = ROUTINES[index % len(ROUTINES)]
    used = set()

    def pick(options):
        for exercise_id in options:
            exercise = catalog.get(exercise_id)
            if exercise and exercise_id not in used and compatible(exercise, gear):
                used.add(exercise_id)
                return target(exercise)

    items = [item for options in core if (item := pick(options))]
    if len(items) != len(core) or estimate(items) > budget:
        return None
    for item in items:
        item["sets"] = 3
        if estimate(items) > budget:
            item["sets"] = 2
    for options in accessories:
        if item := pick(options):
            if estimate([*items, item]) <= budget:
                items.append(item)
                item["sets"] = 3
                if estimate(items) > budget:
                    item["sets"] = 2
    return {"title": title, "budget": budget, "items": items, "minutes": estimate(items)}


def preferred_days(days, count):
    candidates = sorted(day for day, minutes in days.items() if minutes >= MINIMUM_MINUTES)
    count = min(count, len(candidates))
    if not count:
        return []

    def score(choice):
        spacing = min(b - a for a, b in zip(choice, (*choice[1:], choice[0] + 7)))
        return spacing, sum(days[day] for day in choice), tuple(-day for day in choice)

    return list(max(combinations(candidates, count), key=score))


def generate(preferences, start, end, occupied, catalog, sequence=0):
    schedule = []
    days = {int(day): minutes for day, minutes in preferences["days"].items()}
    selected = preferences["selected"]
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        if day.weekday() not in selected or day.isoformat() in occupied:
            continue
        routine = build_routine(sequence, preferences["gear"], days[day.weekday()], catalog)
        if routine:
            schedule.append({"day": day.isoformat(), **routine})
            sequence += 1
    return schedule
