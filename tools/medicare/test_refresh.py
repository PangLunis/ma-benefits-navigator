"""Offline tests for the "is there a new file?" half of refresh.py. Run: python3 tools/medicare/test_refresh.py"""
import datetime, os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build, refresh

T = "Quarterly Prescription Drug Plan Formulary, Pharmacy Network, and Pricing Information : "
def cat(*names):
    return {"dataset": [{"title": "Something else", "distribution": [{"downloadURL": "https://x/SPUF_2027_20270101.zip"}]}]
            + [{"title": T + str(i), "distribution": [{"downloadURL": f"https://x/{n}.zip"}]} for i, n in enumerate(names)]}
D = datetime.date


class Spuf(unittest.TestCase):
    def test_reads_every_quarter_not_just_the_first(self):          # the October to December 2026 fault
        c = cat("SPUF_2019_20190227", "SPUF_2026_20260701", "SPUF_2026_20261007")
        self.assertIn("SPUF_2026_20261007", build.pick_spuf(c, 2026))
    def test_not_posted_yet(self):
        with self.assertRaises(build.NotPosted): build.pick_spuf(cat("SPUF_2026_20261007"), 2027)
    def test_empty_or_changed_catalog_is_not_a_no(self):
        for c in ({}, {"dataset": []}, cat("renamed_2026_q3"), cat("SPUF_2019_20190227")):
            with self.assertRaises(build.CannotTell): build.pick_spuf(c, 2027)


class Landscape(unittest.TestCase):
    def test_all(self):
        h = '<a href="/files/zip/cy2026-landscape-202609.zip"><a href="/files/zip/cy2027-landscape-202610.zip"><a href="/files/zip/cy2027-landscape-202612.zip">'
        self.assertEqual(build.pick_landscape(h, 2027)[1], "202612")
        with self.assertRaises(build.NotPosted): build.pick_landscape(h, 2028)
        with self.assertRaises(build.CannotTell): build.pick_landscape("<h1>Access denied</h1>", 2027)


class Refresh(unittest.TestCase):
    def setUp(self): self.keep = build.landscape_url, build.spuf_url
    def tearDown(self): build.landscape_url, build.spuf_url = self.keep
    def test_a_year_we_already_built_cannot_be_not_posted(self):
        def gone(y): raise build.NotPosted("no file")
        build.landscape_url = gone
        self.assertEqual(refresh.sources_changed(2026)[0], "CANNOT TELL")
        self.assertEqual(refresh.sources_changed(2031)[0], "NOT POSTED")
    def test_network_trouble(self):
        keep, build.get = build.get, lambda *a: (_ for _ in ()).throw(OSError("offline"))
        try: self.assertEqual(refresh.sources_changed(2027)[0], "CANNOT TELL")
        finally: build.get = keep
    def test_years(self):
        self.assertEqual(refresh.years_to_check(D(2026, 12, 7)), [2026, 2027])
        self.assertEqual(refresh.years_to_check(D(2026, 12, 8)), [2027])
        self.assertEqual(refresh.years_to_check(D(2027, 1, 1)), [2027, 2028])
    def test_blind_days_text_on_day_3_then_weekly(self):
        st, told = {}, []
        for i in range(12):
            n, tell = refresh.blind_days(st, ["x"], D(2027, 1, 1) + datetime.timedelta(days=i))
            if tell: told.append(n)
        self.assertEqual(told, [3, 10])
        self.assertEqual(refresh.blind_days(st, [], D(2027, 1, 20)), (0, False)); self.assertEqual(st, {})


if __name__ == "__main__":
    unittest.main()
