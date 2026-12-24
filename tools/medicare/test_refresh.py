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

    def test_late_file_text_after_jan_20_then_weekly(self):
        st = {}; days = [D(2027, 1, 1) + datetime.timedelta(days=i) for i in range(40)]
        self.assertEqual([d.day for d in days if refresh.overdue(st, 2027, d)], [20, 27, 3])
        self.assertFalse(refresh.overdue({}, 2028, D(2027, 2, 1)))          # next year's file isn't due yet
    def test_a_text_that_did_not_go_out_is_kept_and_sent_next_time(self):
        keep = refresh.NOTIFY; st = {}
        try:
            refresh.NOTIFY = "exit 4"
            self.assertFalse(refresh.text_ryan("hello", st)); self.assertEqual(st["unsent"], ["hello"])
            refresh.NOTIFY = "cat >/dev/null"
            refresh.send_waiting(st); self.assertNotIn("unsent", st)
        finally: refresh.NOTIFY = keep
    def test_crash_is_reported(self):
        import json, tempfile
        keep = refresh.STATE, refresh.RUNLOG, refresh.NOTIFY, refresh.check
        with tempfile.TemporaryDirectory() as t:
            refresh.STATE, refresh.RUNLOG, refresh.NOTIFY = t + "/s.json", t + "/r.log", f"cat >> {t}/texts"
            refresh.check = lambda *a: 1 / 0
            try: self.assertEqual([refresh.main(), refresh.main()], [4, 4])
            finally: refresh.STATE, refresh.RUNLOG, refresh.NOTIFY, refresh.check = keep
            self.assertEqual(json.load(open(t + "/s.json"))["result"], "CRASHED")
            self.assertEqual(open(t + "/texts").read().count("stopped with an error"), 1)


class Publish(unittest.TestCase):
    """against a throwaway repository, never the real one"""
    def setUp(self):
        import subprocess, tempfile
        self.t = tempfile.TemporaryDirectory(); self.sh = lambda c: subprocess.run(c, shell=True, cwd=self.t.name, check=True, capture_output=True)
        self.sh("git init -q --bare far.git; git init -q -b b near; cd near; git config user.email t@example.com; git config user.name t; "
                "mkdir -p data/medicare; echo 1 > data/medicare/a; git add .; git commit -qm 1; git remote add origin ../far.git; git push -q origin b; echo 2 > data/medicare/a")
        self.keep, refresh.ROOT = refresh.ROOT, self.t.name + "/near"
    def tearDown(self): refresh.ROOT = self.keep; self.t.cleanup()
    def test_good(self): self.assertEqual(refresh.publish("m", "b"), ("pushed", ""))
    def test_push_refused_is_not_called_saved(self):
        self.sh("cd near; git remote set-url origin ../nowhere.git")
        done, why = refresh.publish("m", "b"); self.assertEqual(done, "committed on Pang"); self.assertIn("push", why)
    def test_commit_refused(self):
        self.sh("cd near; printf '#!/bin/sh\\nexit 1\\n' > .git/hooks/pre-commit; chmod +x .git/hooks/pre-commit")
        done, why = refresh.publish("m", "b"); self.assertEqual(done, ""); self.assertIn("commit failed", why)


if __name__ == "__main__":
    unittest.main()
