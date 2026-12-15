import unittest
from datetime import date
from services import demo_dashboard as d


class PerformanceTest(unittest.TestCase):
    day = date(2024, 2, 29)

    def test_today(self):
        _, _, s, yesterday, ly = d.report(self.day, "Today")
        self.assertEqual(
            [s["total"], s["occupancy"], round(s["adr"], 2), s["revpar"]],
            [65550, 82.5, 295.45, 243.75],
        )
        self.assertEqual(s["spa"] + s["other"], 4320)
        self.assertEqual(yesterday, d.report(self.day, "Yesterday")[2])
        self.assertEqual(ly, d.summarize([d.daily(date(2023, 2, 28), self.day)]))

    def test_periods(self):
        for period, n in zip(d.PERIODS, [1, 1, 29, 60]):
            a, b, s, _, _ = d.report(self.day, period)
            self.assertEqual((b - a).days + 1, n)
            self.assertEqual(s["total"], sum(s[k] for k in d.DEPARTMENTS))
            self.assertAlmostEqual(s["adr"] * s["sold"], s["rooms"])
            self.assertAlmostEqual(s["revpar"] * 200 * n, s["rooms"])
            self.assertAlmostEqual(s["occupancy"] * 2 * n, s["sold"])
            self.assertEqual(s["variance"], s["total"] - s["budget"])
            self.assertAlmostEqual(s["achievement"], 100 * s["total"] / s["budget"])
            self.assertEqual(s, d.report(self.day, period)[2])

    def test_forecast_and_empty(self):
        rows = d.forecast(self.day)
        self.assertEqual(len(rows), 7)
        for i, r in enumerate(rows):
            sold, adr = d.DATA["properties"]["coral_demo"]["forecast_sold_adr"][i]
            self.assertEqual(r["day"], self.day + (i + 1) * d.DAY)
            self.assertEqual(r["rooms"], sold * adr)
            self.assertTrue(0 <= sold <= 200)
        f = d.summarize(rows)
        self.assertAlmostEqual(f["adr"] * 14 * f["occupancy"], f["rooms"])
        self.assertFalse(any(d.summarize([]).values()))

    def test_property_switch(self):
        for period in d.PERIODS:
            coral = d.report(self.day, period, "coral_demo")
            harbor = d.report(self.day, period, "harbor_demo")
            for a, b in zip(coral[2:], harbor[2:]):
                self.assertNotEqual(a["total"], b["total"])
                self.assertEqual(b["total"], sum(b[k] for k in d.DEPARTMENTS))
            self.assertEqual(coral, d.report(self.day, period, "coral_demo"))
        self.assertNotEqual(d.forecast(self.day), d.forecast(self.day, "harbor_demo"))
