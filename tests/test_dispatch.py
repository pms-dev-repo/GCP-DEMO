import unittest
from unittest.mock import patch
from io import BytesIO
from openpyxl import load_workbook
from services.dispatch import MockProvider, MIN, simulate, send, proposal
from modules.guest_transportation.reports import report, export, NAMES


class DispatchTest(unittest.TestCase):
    def setUp(self):
        import socket
        connect = socket.socket.connect

        def local(sock, address):
            if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1"):
                raise AssertionError(address)
            return connect(sock, address)

        self.enterContext(patch("socket.socket.connect", local))
        self.m = MockProvider()

    def test_fixture(self):
        m = self.m
        self.assertEqual(len(m.rows), 60)
        self.assertEqual(list(m.metrics(m.day).values())[:3], [18, 12, 30])
        self.assertEqual(len(m.select(m.day, vip_code=["VIP"], kind=["Pickup"])), 6)
        for r in m.rows.values():
            self.assertFalse(m.problem(r, r["car"], r["driver"], r["start"]))
            self.assertEqual(r["day"], r["stay"][r["movement"].lower() + "_date"])

    def test_dispatch(self):
        m = self.m
        for key, car, driver, error in [
            ("T111", 1, 6, "passenger"),
            ("T113", 2, 6, "luggage"),
            ("T110", 3, 6, "conflict"),
            ("T110", 1, 2, "conflict"),
        ]:
            r = m.rows[key]
            with self.assertRaisesRegex(ValueError, error):
                m.update(r, f"GCP-00{car}", m.drivers[driver], r["start"], "")
        other = MockProvider()
        r = m.rows["T111"]
        m.update(r, "GCP-002", m.drivers[1], r["start"], "Child seats")
        with self.assertRaises(ValueError):
            m.transition(r, "Completed")
        for status in ["Confirmed", "In Progress", "Completed"]:
            m.transition(r, status)
        m.sync()
        m.sync()
        self.assertEqual(len(m.rows), 60)
        self.assertEqual(m.metrics(m.day)["Completed Services"], 6)
        self.assertEqual(r["notes"], "Child seats")
        self.assertEqual(other.rows, MockProvider().rows)

    def test_flights_and_exports(self):
        m = self.m
        r = m.rows["T112"]
        simulate(m.flight(r), "Delayed")
        self.assertEqual(proposal(m, r) - r["start"], 70 * MIN)
        m.update(r, r["car"], r["driver"], proposal(m, r), "=test")
        send(m, r, "Email", True)
        self.assertEqual(len(m.messages), 2)
        self.assertIn("12:30", m.messages[0]["Message"])
        simulate(m.flight(r), "Restore")
        self.assertEqual(m.flight(r)["shift"], 0)
        for i, name in enumerate(NAMES):
            rows = report(m, m.day, m.select(m.day), i)
            pdf, xlsx = export(name, rows)
            self.assertTrue(pdf.startswith(b"%PDF"))
            sheet = load_workbook(BytesIO(xlsx)).active
            self.assertEqual(sheet.max_row, len(rows) + 2)
            self.assertFalse(any(c.data_type == "f" for row in sheet for c in row))

    def test_session_workspaces_and_reset(self):
        from streamlit.testing.v1 import AppTest
        from modules.guest_transportation.workspace import VIEWS, SCENARIOS

        app = AppTest.from_string(
            "from modules.guest_transportation.workspace import render; render('demo')",
            default_timeout=15,
        ).run()

        def click(name):
            next(b for b in app.button if b.label == name).click().run()
            self.assertFalse(app.exception)

        def model():
            return app.session_state["demo_data"]["demo"]["dispatch"]["model"]

        for view in VIEWS:
            app.radio[0].set_value(view).run()
            self.assertFalse(app.exception)
        for scenario in SCENARIOS:
            click(scenario)
        click("Sync with OPERA")
        self.assertEqual(len(model().log), 2)
        self.assertEqual(model().flight(model().rows["T112"])["shift"], 70)
        click("Reset Demo")
        click("Confirm")
        self.assertEqual(model().flights, self.m.flights)
        self.assertEqual(len(model().log), 1)


        for scenario, key, car, driver in [
            (0, "T110", "GCP-001", "Leo Hayes"),
            (3, "T111", "GCP-002", "Mia Bell"),
        ]:
            click(list(SCENARIOS)[scenario])
            app.selectbox[1].set_value(car)
            app.selectbox[2].set_value(driver).run()
            click("Save dispatch")
            click("Confirm")
            click("Confirm transportation")
            click("Confirm")
            self.assertEqual(model().rows[key]["status"], "Confirmed")
            app.radio[1].set_value("Transportation Confirmation").run()
            click("Simulate send")
            click("Confirm")
            self.assertEqual(model().messages[0]["ID"], key)

