import csv
import io
import json
import re
from datetime import date, timedelta
from uuid import uuid4

from flask import Blueprint, Response, abort, current_app, request

from . import db, planner
from .catalog import GEAR

api = Blueprint("api", __name__, url_prefix="/api")


def today():
    return current_app.config["NOW"]().astimezone(current_app.config["ZONE"]).date()


def catalog():
    return current_app.extensions["exercises"]


def exercise(exercise_id):
    if not isinstance(exercise_id, str) or exercise_id not in catalog():
        abort(400, "Choose an exercise from the library.")
    return catalog()[exercise_id]


def payload():
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        abort(400, "Send an object with the requested fields.")
    return value


def integer(value, low, high, name):
    if type(value) is not int or not low <= value <= high:
        abort(400, f"{name} must be between {low} and {high}.")
    return value


def number(value, low, high, name):
    if type(value) not in (int, float) or not low <= value <= high:
        abort(400, f"{name} must be between {low} and {high}.")
    return round(value, 3)


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        abort(400, "The record identifier is invalid.")
    return value


def calendar_date(value):
    if isinstance(value, str):
        try:
            day = date.fromisoformat(value)
            if day.isoformat() == value:
                return day
        except ValueError:
            pass
    abort(400, "Choose a valid date.")


def preference_values(body):
    days = body.get("days")
    gear = body.get("gear", [])
    if not isinstance(days, dict) or not days or any(day not in "0123456" or len(day) != 1 for day in days):
        abort(400, "Choose at least one available weekday.")
    days = {day: integer(minutes, 1, 1440, "Time") for day, minutes in days.items()}
    if not isinstance(gear, list) or any(item not in GEAR for item in gear):
        abort(400, "Choose equipment from the list.")
    count = integer(body.get("count"), 1, planner.WEEKDAYS, "Sessions per week")
    recommended = planner.preferred_days({int(day): minutes for day, minutes in days.items()}, count)
    selected = body.get("selected")
    if selected is None:
        selected = recommended
    if (not isinstance(selected, list) or len(selected) > count
            or any(type(day) is not int or str(day) not in days
                   or days[str(day)] < planner.MINIMUM_MINUTES for day in selected)
            or len(selected) != len(set(selected))):
        abort(400, "Choose eligible workout days from your availability.")
    return {"days": days, "gear": list(dict.fromkeys(gear)), "count": count,
            "selected": sorted(selected), "recommended": recommended}


def items_from(body, *, allow_empty=False):
    items = body.get("items")
    if not isinstance(items, list) or len(items) > 20 or (not items and not allow_empty):
        abort(400, "Choose between one and twenty exercises.")
    result = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            abort(400, "Check your exercise list.")
        entry = exercise(item.get("exercise_id"))
        slot = identifier(item["slot"]) if "slot" in item else uuid4().hex
        if slot in seen:
            abort(400, "Exercise slots must be unique.")
        seen.add(slot)
        row = planner.target(entry, integer(item.get("sets", 2), 1, 10, "Sets"))
        row.update(slot=slot, skipped=item.get("skipped") is True)
        result.append(row)
    return result


def find(connection, table, record_id):
    queries = {
        "plans": "SELECT * FROM plans WHERE id = ?",
        "sessions": "SELECT * FROM sessions WHERE id = ?",
        "sets": "SELECT * FROM sets WHERE id = ?",
    }
    row = connection.execute(queries[table], (identifier(record_id),)).fetchone()
    if row is None:
        abort(404, "That record could not be found.")
    return db.as_record(row)


def conflict_day(connection, day, plan_id=None):
    return connection.execute(
        "SELECT 1 FROM plans WHERE day = ? AND status = 'planned' AND id != ?",
        (day, plan_id or ""),
    ).fetchone() is not None


def planning_rows(connection, preferences, *, extend=False):
    now = today()
    end = max(now + timedelta(days=27), date.fromisoformat(db.setting(
        connection, "horizon", now.isoformat())))
    if extend:
        saved_horizon = date.fromisoformat(db.setting(connection, "horizon", now.isoformat()))
        start = max(now, saved_horizon + timedelta(days=1))
        end = start + timedelta(days=27)
    else:
        start = now
    locked = connection.execute(
        """SELECT p.day, p.title FROM plans p LEFT JOIN sessions s ON s.plan_id = p.id
           WHERE p.status = 'skipped' OR s.id IS NOT NULL OR (? = 1) OR p.day < ?
           ORDER BY p.day, p.id""", (extend, start.isoformat()),
    ).fetchall()
    occupied = {row["day"]: row["title"] for row in locked}
    earlier = [row for row in locked if row["day"] < start.isoformat()]
    rows = planner.generate(preferences, start, end, occupied, catalog(),
                            previous_title=earlier[-1]["title"] if earlier else None)
    return rows, start, end


def save_plans(connection, rows):
    connection.executemany(
        "INSERT INTO plans (id, day, title, budget, items) VALUES (?, ?, ?, ?, ?)",
        [(uuid4().hex, row["day"], row["title"], row["budget"], json.dumps(row["items"])) for row in rows],
    )


@api.get("/state")
def state():
    connection = db.get_db()
    connection.execute("BEGIN")
    return {**db.workspace(connection), "today": today().isoformat(),
            "timezone": current_app.config["TIMEZONE"], "gear": GEAR}


@api.get("/exercises")
def exercises():
    return {"exercises": list(catalog().values())}


@api.post("/plan/preview")
def plan_preview():
    prefs = preference_values(payload())
    rows, start, end = planning_rows(db.get_db(), prefs)
    return {"preferences": prefs, "plans": rows, "start": start.isoformat(), "end": end.isoformat(),
            "minimum": planner.MINIMUM_MINUTES}


@api.post("/plan")
def plan_save():
    prefs = preference_values(payload())
    if not prefs["selected"]:
        abort(400, "Select at least one workout day with 20 minutes available.")
    with db.write() as connection:
        rows, start, end = planning_rows(connection, prefs)
        connection.execute(
            """DELETE FROM plans WHERE day >= ? AND status = 'planned'
               AND NOT EXISTS (SELECT 1 FROM sessions WHERE plan_id = plans.id)""",
            (start.isoformat(),),
        )
        save_plans(connection, rows)
        db.set_setting(connection, "preferences", prefs)
        db.set_setting(connection, "horizon", end.isoformat())
    return {"saved": len(rows), "end": end.isoformat()}


@api.post("/plan/extend")
def plan_extend():
    with db.write() as connection:
        prefs = db.setting(connection, "preferences")
        if not prefs:
            abort(400, "Save your availability first.")
        rows, _, end = planning_rows(connection, prefs, extend=True)
        save_plans(connection, rows)
        db.set_setting(connection, "horizon", end.isoformat())
    return {"saved": len(rows), "end": end.isoformat()}


@api.patch("/plans/<plan_id>")
def plan_update(plan_id):
    body = payload()
    with db.write() as connection:
        plan = find(connection, "plans", plan_id)
        if connection.execute("SELECT 1 FROM sessions WHERE plan_id = ?", (plan_id,)).fetchone():
            abort(409, "This workout has already started.")
        day = calendar_date(body["day"]).isoformat() if "day" in body else plan["day"]
        status = body.get("status", plan["status"])
        if status not in ("planned", "skipped"):
            abort(400, "Choose a valid workout status.")
        if ("day" in body and day < today().isoformat()) or (
                status == "planned" and conflict_day(connection, day, plan_id)):
            abort(409, "Choose an upcoming date without another planned workout.")
        items = items_from(body) if "items" in body else plan["items"]
        connection.execute("UPDATE plans SET day = ?, status = ?, items = ? WHERE id = ?",
                           (day, status, json.dumps(items), plan_id))
    return {"id": plan_id}


@api.post("/sessions")
def session_start():
    body = payload()
    session_id = identifier(body.get("id"))
    with db.write() as connection:
        existing = connection.execute("SELECT id FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if existing:
            return {"id": session_id}
        plan = None
        if body.get("plan_id"):
            plan = find(connection, "plans", body["plan_id"])
            started = connection.execute("SELECT id FROM sessions WHERE plan_id = ?", (plan["id"],)).fetchone()
            if started:
                return {"id": started["id"]}
            if plan["status"] != "planned":
                abort(409, "Restore this skipped workout before starting it.")
        active = connection.execute("SELECT id FROM sessions WHERE finished_at IS NULL").fetchone()
        if active:
            abort(409, "Finish your current workout before starting another.")
        items = plan["items"] if plan else []
        day = today()
        if not plan and body.get("day"):
            day = calendar_date(body["day"])
            if day > today():
                abort(400, "A logged workout needs a date on or before today.")
        connection.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, NULL)",
            (session_id, plan["id"] if plan else None, day.isoformat(),
             plan["title"] if plan else "Extra workout", json.dumps(items), db.timestamp()),
        )
    return {"id": session_id}, 201


@api.patch("/sessions/<session_id>")
def session_update(session_id):
    body = payload()
    with db.write() as connection:
        workout = find(connection, "sessions", session_id)
        if "items" in body:
            if workout["finished_at"]:
                abort(409, "This workout is already finished.")
            items = items_from(body, allow_empty=True)
            known = {item["slot"]: item["exercise_id"] for item in items}
            logged = connection.execute(
                "SELECT DISTINCT slot, exercise_id FROM sets WHERE session_id = ?", (session_id,)
            )
            if any(known.get(row["slot"]) != row["exercise_id"] for row in logged):
                abort(409, "Exercises with logged sets keep their history. Add another exercise instead.")
            connection.execute("UPDATE sessions SET items = ? WHERE id = ?", (json.dumps(items), session_id))
        if body.get("finish") is True and not workout["finished_at"]:
            connection.execute("UPDATE sessions SET finished_at = ? WHERE id = ?", (db.timestamp(), session_id))
    return {"id": session_id}


@api.put("/sessions/<session_id>/sets/<set_id>")
def set_save(session_id, set_id):
    body = payload()
    identifier(set_id)
    with db.write() as connection:
        workout = find(connection, "sessions", session_id)
        existing = connection.execute("SELECT * FROM sets WHERE id = ?", (set_id,)).fetchone()
        slot = identifier(body.get("slot"))
        item = next((item for item in workout["items"] if item["slot"] == slot), None)
        if (not item or (existing and (existing["session_id"] != session_id or existing["slot"] != slot))
                or (not existing and workout["finished_at"])):
            abort(409, "This set could not be saved in the selected workout.")
        exercise_id = item["exercise_id"]
        tracking = exercise(exercise_id)["tracking"]
        quantity = integer(body.get("quantity"), 1, 7200 if tracking == "timed" else 500,
                           "Seconds" if tracking == "timed" else "Reps")
        load = None
        band = None
        if body.get("load") is not None and tracking in ("weighted", "assisted", "reps"):
            load = number(body["load"], 0, 2000, "Weight")
        if tracking in ("weighted", "assisted") and load is None:
            abort(400, "Enter a weight in kilograms.")
        if tracking == "band":
            band = body.get("band")
            if not isinstance(band, str) or not 1 <= len(band.strip()) <= 48:
                abort(400, "Enter a band color or resistance level.")
            band = band.strip()
        connection.execute(
            """INSERT INTO sets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET quantity = excluded.quantity, load = excluded.load,
               band = excluded.band, warmup = excluded.warmup""",
            (set_id, session_id, slot, exercise_id, quantity, load, band,
             int(body.get("warmup") is True), db.timestamp()),
        )
    return {"id": set_id}


@api.delete("/sessions/<session_id>/sets/<set_id>")
def set_delete(session_id, set_id):
    with db.write() as connection:
        connection.execute("DELETE FROM sets WHERE id = ? AND session_id = ?",
                           (identifier(set_id), identifier(session_id)))
    return {"deleted": True}


@api.put("/weigh-ins/<day>")
def weigh_in(day):
    day = calendar_date(day)
    if day > today():
        abort(400, "Choose a date on or before today.")
    kg = number(payload().get("kg"), 1, 700, "Body weight")
    with db.write() as connection:
        connection.execute("INSERT INTO weigh_ins VALUES (?, ?) ON CONFLICT(day) DO UPDATE SET kg = excluded.kg",
                           (day.isoformat(), kg))
    return {"day": day.isoformat(), "kg": kg}


@api.put("/notes/<exercise_id>")
def note(exercise_id):
    exercise(exercise_id)
    value = payload().get("value")
    if not isinstance(value, str) or len(value) > 1000:
        abort(400, "Keep your setup note within 1,000 characters.")
    with db.write() as connection:
        connection.execute("INSERT INTO notes VALUES (?, ?) ON CONFLICT(exercise_id) DO UPDATE SET value = excluded.value",
                           (exercise_id, value.strip()))
    return {"saved": True}


@api.get("/export/<kind>.csv")
def export(kind):
    connection = db.get_db()
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    if kind == "body-weight":
        writer.writerow(["date", "kg"])
        writer.writerows(connection.execute("SELECT day, kg FROM weigh_ins ORDER BY day"))
    elif kind == "workouts":
        writer.writerow(["date", "workout", "exercise", "measurement", "quantity", "kg", "band", "warmup"])
        for row in connection.execute(
                """SELECT s.day, s.title, l.* FROM sets l JOIN sessions s ON s.id = l.session_id
                   ORDER BY s.day, l.created_at, l.id"""):
            entry = catalog().get(row["exercise_id"], {"name": row["exercise_id"], "tracking": "reps"})
            band = row["band"] or ""
            if band.startswith(("=", "+", "-", "@", "\t", "\r", "\n")):
                band = "'" + band
            writer.writerow([row["day"], row["title"], entry["name"], entry["tracking"],
                             row["quantity"], row["load"], band, bool(row["warmup"])])
    else:
        abort(404)
    return Response(output.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="gymcraft-{kind}.csv"'})
