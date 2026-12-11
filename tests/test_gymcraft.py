import csv
import io
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from gymcraft import create_app
from gymcraft.catalog import load_catalog
from gymcraft.planner import build_routine, estimate, preferred_days

CLOCK = datetime(2026, 12, 7, 7, 30, tzinfo=timezone.utc)


class PlanningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_catalog()

    def test_bundled_catalog_covers_equipment_and_has_real_assets(self):
        root = Path(__file__).resolve().parents[1] / "gymcraft" / "static" / "media"
        self.assertGreaterEqual(len(self.catalog), 200)
        names = {entry["name"].casefold() for entry in self.catalog.values()}
        self.assertTrue({"push-up", "pull-up", "dumbbell goblet squat", "leg press"}.issubset(names))
        families = set(gear for entry in self.catalog.values() for gear in entry["gear"])
        self.assertTrue({"Bodyweight", "Dumbbells", "Barbell", "Kettlebell", "Resistance band",
                         "Cable machine", "Pull-up bar", "Leg press machine"}.issubset(families))
        for entry in self.catalog.values():
            with self.subTest(exercise=entry["name"]):
                self.assertTrue(entry["directions"])
                self.assertTrue(entry["media"])
                for media in entry["media"]:
                    self.assertTrue(media["credit"] and media["license"])
                    self.assertGreater((root / media["file"]).stat().st_size, 100)
                    if media["kind"] == "video":
                        self.assertGreater((root / media["poster"]).stat().st_size, 100)

    def test_budgets_and_compatible_routines(self):
        gear_cases = [[], ["Dumbbells"], ["Dumbbells", "Leg press machine", "Chest press machine",
                                        "Lat pulldown machine", "Shoulder press machine", "Cable machine"]]
        for gear in gear_cases:
            for time in [20, 45, 60]:
                for routine_index in range(2):
                    with self.subTest(gear=gear, time=time, routine=routine_index):
                        routine = build_routine(routine_index, gear, time, self.catalog)
                        self.assertGreaterEqual(len(routine["items"]), 3)
                        self.assertLessEqual(routine["minutes"], time)
                        self.assertEqual(estimate(routine["items"]), routine["minutes"])
                        for item in routine["items"]:
                            self.assertTrue(set(self.catalog[item["exercise_id"]]["gear"]) <= {*gear, "Bodyweight"})
        with_bar = build_routine(0, ["Pull-up bar"], 20, self.catalog)
        with_band = build_routine(0, ["Pull-up bar", "Resistance band"], 20, self.catalog)
        self.assertIn("wg-475", [item["exercise_id"] for item in with_bar["items"]])
        self.assertIn("band-pullup", [item["exercise_id"] for item in with_band["items"]])
        self.assertIsNone(build_routine(0, [], 19, self.catalog))
        self.assertEqual(preferred_days({0: 45, 1: 25, 2: 30, 4: 45, 6: 10}, 3), [0, 2, 4])


class AppTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "gymcraft.sqlite3"
        self.config = {"TESTING": True, "DATABASE": self.path,
                       "NOW": lambda: CLOCK, "REQUIRE_LOGIN": False}
        self.app = create_app(self.config)
        self.client = self.app.test_client()
        self.client.get("/")
        with self.client.session_transaction() as session:
            self.csrf = session["csrf"]

    def request(self, method, endpoint, data=None, expected=200):
        response = self.client.open(
            "/api" + endpoint, method=method, json=data, headers={"X-CSRF-Token": self.csrf},
        )
        self.assertEqual(response.status_code, expected, response.get_data(as_text=True))
        return response.get_json()

    def test_four_day_schedule_uses_each_days_time_budget(self):
        preferences = {
            "days": {"0": 105, "2": 105, "4": 45, "6": 45}, "count": 4,
            "gear": ["Dumbbells", "Bench", "Incline bench", "Cable machine", "Leg press machine",
                     "Chest press machine", "Lat pulldown machine", "Shoulder press machine", "Leg curl machine"],
        }
        preview = self.request("POST", "/plan/preview", preferences)
        self.assertEqual(preview["preferences"]["selected"], [0, 2, 4, 6])
        self.assertEqual(len(preview["plans"]), 16)
        first_week = preview["plans"][:4]
        self.assertEqual([row["title"] for row in first_week], ["Upper body", "Lower body"] * 2)
        self.assertEqual([row["budget"] for row in first_week], [105, 105, 45, 45])
        for longer, shorter in zip(first_week[:2], first_week[2:]):
            self.assertGreater(longer["minutes"], shorter["minutes"])
            self.assertGreater(len(longer["items"]), len(shorter["items"]))
            self.assertLessEqual(longer["minutes"], longer["budget"])
            self.assertLessEqual(shorter["minutes"], shorter["budget"])
        self.request("POST", "/plan", preview["preferences"])
        saved = self.request("GET", "/state")["plans"]
        self.assertEqual([plan["budget"] for plan in saved[:4]], [105, 105, 45, 45])

    def test_every_weekday_can_be_scheduled_without_equipment(self):
        preferences = {"days": {str(day): 20 for day in range(7)}, "count": 7, "gear": []}
        preview = self.request("POST", "/plan/preview", preferences)
        self.assertEqual(preview["preferences"]["selected"], list(range(7)))
        self.assertEqual(len(preview["plans"]), 28)
        self.assertTrue(all(row["minutes"] == 20 for row in preview["plans"]))
        self.assertEqual(self.request("POST", "/plan", preferences)["saved"], 28)
        self.assertEqual(self.request("POST", "/plan/extend", {})["saved"], 28)
        titles = [row["title"] for row in self.request("GET", "/state")["plans"]]
        self.assertEqual(titles, ["Upper body", "Lower body"] * 28)

    def test_replanning_preserves_started_sessions_and_retry_does_not_duplicate_set(self):
        config = {"days": {"0": 45, "2": 20, "4": 60, "6": 15}, "gear": ["Dumbbells"], "count": 3}
        preview = self.request("POST", "/plan/preview", config)
        self.assertEqual(len(preview["plans"]), 12)
        self.assertEqual(preview["preferences"]["selected"], [0, 2, 4])
        self.request("POST", "/plan", config)
        plans = self.request("GET", "/state")["plans"]
        plan = plans[0]
        session_id = uuid4().hex
        self.request("POST", "/sessions", {"id": session_id, "plan_id": plan["id"]}, expected=201)
        self.assertEqual(self.request("POST", "/sessions", {"id": uuid4().hex, "plan_id": plan["id"]})["id"],
                         session_id)
        item = plan["items"][0]
        path = f"/sessions/{session_id}/sets/{uuid4().hex}"
        set_data = {"slot": item["slot"], "quantity": 12, "load": 15}
        self.request("PUT", path, set_data)
        self.request("PUT", path, set_data)
        self.request("POST", "/plan", {**config, "days": {"1": 45, "2": 20}})
        state = self.request("GET", "/state")
        self.assertIn(plan["id"], [row["id"] for row in state["plans"]])
        self.assertEqual(len(state["sessions"][0]["sets"]), 1)
        self.request("PATCH", f"/sessions/{session_id}", {"finish": True})
        self.request("PUT", path, {**set_data, "quantity": 10})
        self.request("PUT", f"/sessions/{session_id}/sets/{uuid4().hex}", set_data, expected=409)
        state = self.request("GET", "/state")
        self.assertTrue(state["sessions"][0]["finished_at"])
        self.assertEqual(state["sessions"][0]["sets"][0]["quantity"], 10)
        exported = self.client.get("/api/export/workouts.csv")
        rows = list(csv.reader(io.StringIO(exported.get_data(as_text=True))))
        self.assertEqual(rows[1][4:6], ["10", "15.0"])

    def test_ad_hoc_sessions_support_timed_banded_and_bodyweight_sets(self):
        session_id = uuid4().hex
        self.request("POST", "/sessions", {"id": session_id, "day": "2026-12-06"}, expected=201)
        items = [{"exercise_id": exercise_id, "slot": uuid4().hex}
                 for exercise_id in ("wg-458", "band-pullup", "wg-1551")]
        self.request("PATCH", f"/sessions/{session_id}", {"items": items})
        for item, value in zip(items, ({"quantity": 28}, {"quantity": 7, "band": "blue"},
                                       {"quantity": 12, "warmup": True})):
            self.request("PUT", f"/sessions/{session_id}/sets/{uuid4().hex}", {"slot": item["slot"], **value})
        self.request("PATCH", f"/sessions/{session_id}", {"items": items[1:]}, expected=409)
        state = self.request("GET", "/state")
        self.assertEqual(state["sessions"][0]["day"], "2026-12-06")
        self.assertTrue(any(row["band"] == "blue" for row in state["sessions"][0]["sets"]))
        self.request("PUT", "/notes/wg-1551", {"value": "Hands just outside shoulder width"})
        self.request("PUT", "/weigh-ins/2026-12-05", {"kg": 80})
        self.request("PUT", "/weigh-ins/2026-12-05", {"kg": 79.5})
        self.request("PUT", "/weigh-ins/2026-12-08", {"kg": 79}, expected=400)
        reopened = create_app(self.config).test_client().get("/api/state").get_json()
        self.assertEqual(reopened["weigh_ins"], [{"day": "2026-12-05", "kg": 79.5}])
        self.assertEqual(len(reopened["sessions"][0]["sets"]), 3)
        self.assertIn("wg-1551", reopened["notes"])

    def test_skip_move_and_plan_extension(self):
        self.request("POST", "/plan", {"days": {"0": 20}, "gear": [], "count": 1})
        state = self.request("GET", "/state")
        first = state["plans"][0]
        self.request("PATCH", f"/plans/{first['id']}", {"status": "skipped", "day": "2026-12-08"})
        self.request("PATCH", f"/plans/{first['id']}", {"status": "planned"})
        self.request("POST", "/plan/extend", {})
        state = self.request("GET", "/state")
        self.assertEqual(len(state["plans"]), 8)
        self.assertEqual(state["plans"][0]["day"], "2026-12-08")

    def test_first_run_accepts_short_password_and_cannot_replace_existing_owner(self):
        app = create_app({**self.config, "REQUIRE_LOGIN": True})
        client, other_browser = app.test_client(), app.test_client()
        self.assertEqual(client.get("/api/state").status_code, 401)
        self.assertIn(b"Set up your login", client.get("/", follow_redirects=True).data)
        self.assertEqual(client.post("/setup", data={"password": "x", "confirm_password": "x"}).status_code, 403)
        self.assertIn(b"Set up your login", other_browser.get("/login").data)
        with client.session_transaction() as session:
            csrf = session["csrf"]
        with other_browser.session_transaction() as session:
            stale_csrf = session["csrf"]

        invalid = client.post("/setup", data={"csrf": csrf, "password": "x", "confirm_password": "y"})
        self.assertEqual(invalid.status_code, 400)
        self.assertIn(b"The passwords did not match.", invalid.data)
        saved = client.post("/setup", data={"csrf": csrf, "password": "x", "confirm_password": "x"})
        self.assertEqual(saved.location, "/")
        self.assertEqual(client.get("/api/state").status_code, 200)

        stale = other_browser.post("/setup", data={"csrf": stale_csrf, "password": "y", "confirm_password": "y"})
        self.assertEqual(stale.location, "/login")
        self.assertEqual(other_browser.get("/api/state").status_code, 401)
        self.assertIn(b"Sign in", other_browser.get("/login").data)
        result = other_browser.post("/login", data={"csrf": stale_csrf, "password": "x"})
        self.assertEqual(result.location, "/")
        self.assertEqual(other_browser.get("/api/state").status_code, 200)

    def test_web_setup_and_sign_in_accept_long_password(self):
        app = create_app({**self.config, "REQUIRE_LOGIN": True})
        client = app.test_client()
        client.get("/login")
        with client.session_transaction() as session:
            csrf = session["csrf"]
        password = "a" * 300
        self.assertEqual(client.post("/setup", data={"csrf": csrf, "password": password,
                                                     "confirm_password": password}).location, "/")
        browser = app.test_client()
        browser.get("/login")
        with browser.session_transaction() as session:
            csrf = session["csrf"]
        self.assertEqual(browser.post("/login", data={"csrf": csrf, "password": password}).location, "/")

    def test_production_login_and_csrf(self):
        app = create_app({**self.config, "REQUIRE_LOGIN": True, "SESSION_COOKIE_SECURE": True})
        cli = app.test_cli_runner()
        result = cli.invoke(args=["owner-password", "--password", "test-only-password"])
        self.assertEqual(result.exit_code, 0, result.output)
        client = app.test_client()
        self.assertEqual(client.get("/api/state").status_code, 401)
        client.get("/login", base_url="https://gymcraft.test")
        with client.session_transaction(base_url="https://gymcraft.test") as session:
            csrf = session["csrf"]
        response = client.post("/login", data={"csrf": csrf, "password": "test-only-password"},
                               base_url="https://gymcraft.test")
        self.assertEqual(response.status_code, 302)
        self.assertIn("Secure", response.headers["Set-Cookie"])
        self.assertEqual(client.get("/api/state", base_url="https://gymcraft.test").status_code, 200)
        self.assertEqual(client.put("/api/weigh-ins/2026-12-06", json={"kg": 80},
                                    base_url="https://gymcraft.test").status_code, 403)
        cli.invoke(args=["owner-password", "--password", "test-only-rotation"])
        self.assertEqual(client.get("/api/state", base_url="https://gymcraft.test").status_code, 401)

    def test_session_cookies_match_lan_http_and_tailscale_https(self):
        app = create_app({**self.config, "SESSION_COOKIE_SECURE": False})
        lan = app.test_client().get("/", base_url="http://home-server.local:3004")
        self.assertIn("HttpOnly", lan.headers["Set-Cookie"])
        self.assertNotIn("; Secure", lan.headers["Set-Cookie"])
        proxy = app.test_client().get("/", base_url="http://home-server.example.ts.net:8443",
                                      headers={"X-Forwarded-Proto": "https"})
        self.assertIn("; Secure", proxy.headers["Set-Cookie"])

    def test_public_access_requires_configuration_and_an_owner(self):
        self.assertEqual(self.client.get("/", headers={"Tailscale-Funnel-Request": "?1"}).status_code, 403)
        config = {**self.config, "PUBLIC_ORIGIN": "https://gymcraft.example:10000"}
        app = create_app(config)
        client = app.test_client()
        proxy = {"X-Forwarded-Proto": "https", "X-Forwarded-Host": "gymcraft.example:10000"}
        hostname = "http://gymcraft.example:10000"
        self.assertEqual(client.get("/health").status_code, 200)
        self.assertEqual(client.get("/login", base_url=hostname).status_code, 421)
        self.assertEqual(client.get("/login", base_url="http://other.example", headers=proxy).status_code, 421)
        self.assertEqual(client.get("/login", base_url=hostname, headers=proxy).status_code, 503)
        self.assertEqual(client.post("/setup", base_url=hostname, headers=proxy).status_code, 404)
        self.assertEqual(client.get("/api/state", base_url=hostname, headers=proxy).status_code, 401)
        self.assertEqual(client.get("/api/export/workouts.csv", base_url=hostname, headers=proxy).status_code, 401)
        cli = app.test_cli_runner()
        self.assertNotEqual(cli.invoke(args=["owner-password", "--password", "x"]).exit_code, 0)
        self.assertEqual(cli.invoke(args=["owner-password", "--generate"]).exit_code, 0)
        self.assertIn(b"Sign in", client.get("/login", base_url=hostname, headers=proxy).data)

    def test_public_owner_can_choose_a_password_at_the_prompt(self):
        origin = "https://gymcraft.example"
        app = create_app({**self.config, "PUBLIC_ORIGIN": origin})
        runner = app.test_cli_runner()
        short = runner.invoke(args=["owner-password"], input="too short\ntoo short\n")
        self.assertIn("Use at least 16 characters", short.output)
        self.assertNotEqual(short.exit_code, 0)
        password = "sample private phrase"
        saved = runner.invoke(args=["owner-password"], input=f"{password}\n{password}\n")
        self.assertEqual(saved.exit_code, 0, saved.output)
        self.assertNotIn(password, saved.output)
        client = app.test_client()
        client.get("/login", base_url=origin)
        with client.session_transaction(base_url=origin) as data:
            csrf = data["csrf"]
        response = client.post("/login", base_url=origin, data={"password": password, "csrf": csrf})
        self.assertEqual(response.location, "/")
        self.assertEqual(client.get("/api/state", base_url=origin).status_code, 200)

    def test_public_sessions_expire_and_logout_revokes_the_cookie(self):
        origin = "https://gymcraft.example"
        config = {**self.config, "PUBLIC_ORIGIN": origin}
        app = create_app(config)
        result = app.test_cli_runner().invoke(args=["owner-password", "--generate"])
        self.assertEqual(result.exit_code, 0, result.output)
        password = result.output.splitlines()[0].removeprefix("Owner password: ")
        self.assertEqual(len(password), 32)
        client = app.test_client()
        client.get("/login", base_url=origin)
        with client.session_transaction(base_url=origin) as data:
            csrf = data["csrf"]
        response = client.post("/login", base_url=origin, data={"password": password, "csrf": csrf})
        cookie = response.headers["Set-Cookie"]
        self.assertTrue(cookie.startswith("__Host-gymcraft="))
        for attribute in ("Secure", "HttpOnly", "SameSite=Lax", "Path=/", "Expires="):
            self.assertIn(attribute, cookie)
        self.assertIn("max-age=", response.headers["Strict-Transport-Security"])

        client.get("/", base_url=origin)
        saved = client.get_cookie("__Host-gymcraft", domain="gymcraft.example").value
        restarted = create_app(config).test_client()
        restarted.set_cookie("__Host-gymcraft", saved, domain="gymcraft.example")
        self.assertEqual(restarted.get("/api/state", base_url=origin).status_code, 200)
        expired = create_app({**config, "NOW": lambda: CLOCK + timedelta(days=31)}).test_client()
        expired.set_cookie("__Host-gymcraft", saved, domain="gymcraft.example")
        self.assertEqual(expired.get("/api/state", base_url=origin).status_code, 401)

        with client.session_transaction(base_url=origin) as data:
            csrf = data["csrf"]
        self.assertEqual(client.post("/logout", base_url=origin, data={"csrf": csrf}).status_code, 302)
        self.assertEqual(restarted.get("/api/state", base_url=origin).status_code, 401)

    def test_public_login_throttles_one_client_without_blocking_another(self):
        origin = "https://gymcraft.example"
        app = create_app({**self.config, "PUBLIC_ORIGIN": origin})
        result = app.test_cli_runner().invoke(args=["owner-password", "--generate"])
        self.assertEqual(result.exit_code, 0, result.output)
        password = result.output.splitlines()[0].removeprefix("Owner password: ")
        client = app.test_client()
        client.get("/login", base_url=origin)
        with client.session_transaction(base_url=origin) as data:
            csrf = data["csrf"]
        alice = {"X-Forwarded-For": "192.0.2.1"}
        for _ in range(8):
            rejected = client.post("/login", base_url=origin, headers=alice, data={"password": "wrong", "csrf": csrf})
            self.assertEqual(rejected.status_code, 401)
        limited = client.post("/login", base_url=origin, headers=alice, data={"password": password, "csrf": csrf})
        self.assertEqual(limited.status_code, 429)
        allowed = client.post("/login", base_url=origin, headers={"X-Forwarded-For": "192.0.2.2"},
                              data={"password": password, "csrf": csrf})
        self.assertEqual(allowed.status_code, 302)


if __name__ == "__main__":
    unittest.main()
