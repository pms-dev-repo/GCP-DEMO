import socket
from datetime import datetime, time, timedelta
from unittest import TestCase
from unittest.mock import patch

from modules.guest_transportation.reports import NAMES, export, report
from services.demo import reservations, today
from services.dispatch import MIN, proposal, send, simulate
from services.reservation_dispatch import ReservationDispatch


class ReservationTest(TestCase):
    def setUp(self):
        connect = socket.socket.connect

        def loopback_only(sock, address):
            if address[0] not in ("127.0.0.1", "::1"):
                raise AssertionError(address)
            return connect(sock, address)

        self.enterContext(patch("socket.socket.connect", loopback_only))
        self.code = "harbor_demo"
        self.day = today(self.code)
        self.m = ReservationDispatch(self.code)
        self.g = reservations(self.code)[0]

    def draft(self, guest=None, kind="Pickup", car="", driver=""):
        guest = guest or self.g
        day = guest["stay"]["arrival_date" if kind == "Pickup" else "departure_date"]
        return self.m.draft(
            guest,
            kind,
            time(10),
            "JFK",
            "American Airlines",
            "AA100",
            start=datetime.combine(day, time(11)),
            location="Airport",
            destination="Hotel",
            type="Private Transfer",
            pax=2,
            bags=2,
            minutes=80,
            car=car,
            driver=driver,
            notes="Meet at arrivals",
            usd=180,
            provider="",
        )

    def test_source_filters_and_independence(self):
        m = self.m
        self.assertFalse(m.rows)
        self.assertEqual(
            m.guests(self.day, "Pickup", "maya", "VIP"),
            [dict(self.g, movement="Arrivals")],
        )
        self.assertFalse(m.guests(self.day, "Pickup", "203"))
        self.assertEqual(
            m.guests(self.day, "Drop-off", "203")[0]["id"],
            reservations(self.code)[2]["id"],
        )
        m.decline(self.g, "Pickup")
        self.assertFalse(m.rows)
        self.assertEqual(m.dashboard(self.day)["Pickups Not Required"], 1)
        r = m.save(self.draft())
        self.assertEqual(m.dashboard(self.day)["Pickups Assigned"], 1)
        with self.assertRaises(ValueError):
            m.save(self.draft())
        other = m.save(self.draft(kind="Drop-off"))
        self.assertEqual(other["reservation_id"], r["reservation_id"])
        m.transition(r, "Cancelled")
        self.assertEqual(m.status(self.g, "Drop-off"), "Assigned")
        self.assertEqual(m.status(self.g, "Pickup"), "Cancelled")
        with self.assertRaises(ValueError):
            m.transition(r, "In Progress")
        m.save(self.draft())
        self.assertEqual(len(m.rows), 3)

    def test_resource_checks_and_release(self):
        m = self.m
        d = self.draft(car="GCP-001", driver=m.drivers[0])
        for field in ("pax", "bags"):
            with self.assertRaisesRegex(ValueError, "capacity"):
                m.save(dict(d, **{field: 10}))
        r = m.save(d)
        guest = m.guests(self.day, "Drop-off")[0]
        for car, driver in [("GCP-002", m.drivers[0]), ("GCP-001", m.drivers[2])]:
            with self.assertRaisesRegex(ValueError, "conflict"):
                m.save(self.draft(guest, "Drop-off", car, driver))
        m.transition(r, "Cancelled")
        m.save(self.draft(guest, "Drop-off", "GCP-001", m.drivers[0]))
        self.assertEqual(list(m.fleet(self.day))[0]["Status"], "Reserved")

    def test_monitor_notify_export_sync(self):
        m = self.m
        r = m.save(self.draft())
        r = m.save(dict(self.draft(), usd=123.45), r)
        original = r["start"]
        simulate(m.flight(r), "Delayed")
        self.assertEqual(r["start"], original)
        m.update(r, "GCP-002", m.drivers[1], proposal(m, r), "Meet at gate")
        self.assertEqual(m.select(self.day)[0]["start"], original + 70 * MIN)
        self.assertEqual(proposal(m, r), r["start"])
        send(m, r, "SMS", True)
        self.assertIn("12:10", m.messages[0]["Message"])
        for state in ["Confirmed", "In Progress", "Completed"]:
            m.transition(r, state)
        m.sync()
        m.sync()
        self.assertEqual(m.dashboard(self.day)["Completed Transfers"], 1)
        self.assertEqual(len(m.rows), 1)
        self.assertEqual(report(m, self.day, [r], 6)[-1]["Booked USD"], 123.45)
        self.assertFalse(report(m, self.day, [r], 8))
        pdf, excel = export(NAMES[0], report(m, self.day, [r], 0))
        self.assertTrue(pdf.startswith(b"%PDF") and excel.startswith(b"PK"))
        other = ReservationDispatch(self.code)
        self.assertFalse(other.rows or other.messages or other.flights)

    def test_session_reset(self):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_string(
            "from modules.guest_transportation.workspace import render; render('harbor_demo')",
            default_timeout=30,
        ).run()

        def model():
            return app.session_state["demo_data"][self.code]["dispatch"]["model"]

        self.assertEqual(app.radio[0].value, "Timeline")
        baseline = ReservationDispatch.commercial(self.code)
        self.assertTrue(model().rows)
        self.assertEqual(model().rows, baseline.rows)
        self.assertIn("Assign Pickup", [b.label for b in app.button])
        # Cloud reloads can leave an earlier provider class in an active session.
        with patch(
            "modules.guest_transportation.workspace.ReservationDispatch",
            type("Reloaded", (), {}),
        ):
            app.run()
            self.assertIn("Pickups Assigned", [card.label for card in app.metric])
            app.radio[0].set_value("Arrivals").run()
            self.assertIn("Assign Pickup", [b.label for b in app.button])
        app.radio[0].set_value("Overview").run()
        r = model().save(self.draft())
        send(model(), r, "Email", False)
        model().sync()
        for label in ("Reset Demo", "Confirm"):
            next(b for b in app.button if b.label == label).click().run()
            self.assertFalse(app.exception)
        self.assertFalse(model().messages)
        self.assertEqual(model().rows, baseline.rows)
        self.assertEqual(model().flights, baseline.flights)
        self.assertEqual(len(model().log), 1)
        self.assertEqual(model().dashboard(self.day), baseline.dashboard(self.day))

    def test_daily_mix_and_empty_planner(self):
        for code in ("harbor_demo", "coral_demo"):
            m = ReservationDispatch(code)
            guests = reservations(code)
            for key in ("id", "confirmation_number"):
                self.assertEqual(len(guests), len({g[key] for g in guests}))
            occupied = set()
            for g in guests:
                stay = g["stay"]
                for night in range(stay["nights"]):
                    room_night = (
                        g["room"],
                        stay["arrival_date"] + timedelta(days=night),
                    )
                    self.assertNotIn(room_night, occupied)
                    occupied.add(room_night)
            for offset in range(-7, 8):
                day = today(code) + timedelta(days=offset)
                for kind in ("Pickup", "Drop-off"):
                    rows = m.guests(day, kind)
                    self.assertGreaterEqual(len(rows), 10)
                    self.assertTrue(any(g["vip_code"] for g in rows))
                    self.assertTrue(any(g["stay"]["children"] for g in rows))
                    self.assertTrue(
                        any(
                            g["market_code"] == "GROUP" and g["stay"]["adults"] >= 7
                            for g in rows
                        )
                    )
                    self.assertTrue(
                        all(m.status(g, kind) == "Not Assigned" for g in rows)
                    )
            m.sync()
            self.assertFalse(m.rows or m.flights)

    def test_group_stay_and_capacity(self):
        m = self.m
        group = next(
            g for g in m.guests(self.day, "Pickup") if g["stay"]["adults"] >= 7
        )
        draft = self.draft(group, car="GCP-001", driver=m.drivers[0])
        draft["pax"] = group["stay"]["adults"]
        with self.assertRaisesRegex(ValueError, "passenger"):
            m.save(draft)
        pickup = m.save(dict(draft, car="GCP-005"))
        departure = m.guests(
            group["stay"]["departure_date"], "Drop-off", group["confirmation_number"]
        )
        self.assertEqual([g["id"] for g in departure], [pickup["reservation_id"]])
        self.assertEqual(m.status(departure[0], "Drop-off"), "Not Assigned")

    def test_commercial_schedule(self):
        from modules.guest_transportation.timeline import movements, trip_block

        m = ReservationDispatch.commercial(self.code)
        for offset in range(-7, 8):
            day = m.day + timedelta(days=offset)
            eligible = list(movements(m, day, "All Reservations"))
            rows = m.select(day)
            self.assertEqual(len(rows), round(0.6 * len(eligible)))
            self.assertEqual(len(list(movements(m, day, "Assigned"))), len(rows))
            self.assertEqual(
                len(list(movements(m, day, "Not Assigned"))), len(eligible) - len(rows)
            )
            valid = {(g["id"], kind) for g, kind, _ in eligible}
            self.assertEqual({r["kind"] for r in rows}, {"Pickup", "Drop-off"})
            for r in rows:
                self.assertIn((r["reservation_id"], r["kind"]), valid)
                self.assertFalse(m.problem(r, r["car"], r["driver"], r["start"]))
        today_rows = m.select(m.day)
        self.assertTrue(
            {"Confirmed", "Completed", "Assigned", "In Progress"}
            <= {r["status"] for r in today_rows}
        )
        self.assertTrue(any(not r["car"] and r["driver"] for r in today_rows))
        self.assertTrue(any(r["car"] and not r["driver"] for r in today_rows))
        self.assertIn("Delayed", {trip_block(m, r)["mark"] for r in today_rows})
        self.assertNotIn(self.g["id"], {r["reservation_id"] for r in today_rows})
        before = len(today_rows)
        new = m.save(self.draft())
        self.assertEqual(len(m.select(m.day)), before + 1)
        self.assertEqual(trip_block(m, new)["car"], "")
        m.transition(new, "Cancelled")
        m.decline(self.g, "Pickup")
        self.assertEqual(len(list(movements(m, m.day, "Not Required"))), 1)

    def test_partial_resource_conflicts(self):
        m = self.m
        arrival = m.save(self.draft(driver=m.drivers[0]))
        departure = m.guests(self.day, "Drop-off")[0]
        draft = self.draft(departure, "Drop-off", driver=m.drivers[0])
        with self.assertRaisesRegex(ValueError, "conflict"):
            m.save(draft)
        other = m.save(dict(draft, driver="", car="GCP-001"))
        with self.assertRaisesRegex(ValueError, "conflict"):
            m.update(arrival, "GCP-001", m.drivers[0], arrival["start"], "")
        with self.assertRaisesRegex(ValueError, "driver"):
            m.transition(other, "Confirmed")
