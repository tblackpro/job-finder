"""A whole plan mode run, end to end: fetch, context, batch, merge, record.
Fetchers return canned postings; nothing leaves the machine."""
import csv
import json
import unittest

from tests.sandbox import Sandbox


def setUpModule():
    global SB
    SB = Sandbox()


def tearDownModule():
    SB.close()


def feeds_run1():
    p = SB.posting
    return {
        "Northwind Pay": [
            p("Northwind Pay", "Director of Product, Money Movement", lo=200000, hi=240000),
            p("Northwind Pay", "Director of Product, Money Movement", "United States (Remote)", lo=200000, hi=240000,
              url="https://example.com/jobs/mirror"),                       # same role, second listing
            p("Northwind Pay", "Senior Software Engineer", lo=200000, hi=240000),        # title
            p("Northwind Pay", "Product Manager, Payments", lo=190000, hi=230000),       # senior by pay
            p("Northwind Pay", "Product Manager", lo=140000, hi=160000),                 # junior by pay
            p("Northwind Pay", "Director of Product, EMEA", "London, United Kingdom", lo=200000, hi=240000),
            p("Northwind Pay", "Director of Product, Claims", days_ago=200, lo=200000, hi=230000),  # old but open
        ],
        "Brightledger": [
            p("Brightledger", "Head of Product", lo=120000, hi=150000, source="ashby"),  # pay floor
            p("Brightledger", "Senior Product Manager, Treasury", "Denver, CO (Hybrid)", source="ashby"),
            p("Brightledger", "Group Product Manager", "Austin, TX", lo=200000, hi=230000, source="ashby"),
        ],
        "Northbeam Payments": [p("Northbeam Payments", "Director of Product", lo=200000, hi=240000)],  # in history
        "Quillstone": [p("Quillstone", "Principal Product Manager", lo=190000, hi=220000, source="workday")],
    }


KEPT = {
    "northwind pay|director of product money movement|remote",
    "northwind pay|product manager payments|remote",
    "northwind pay|director of product claims|remote",
    "brightledger|senior product manager treasury|denver co hybrid",
    "quillstone|principal product manager|remote",
}


def score_all(rec="apply"):
    """What the batch helpers do: one evaluation per candidate, in batch files."""
    cands = SB.read_json("out/candidates.json")["candidates"]
    evs = [SB.evaluation(c["dedup_key"], rec=rec, cold=5 + i / 10) for i, c in enumerate(cands)]
    SB.write_json("out/evals/batch_1.json", evs)
    return cands


def roles():
    with open(SB.data / "roles.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def runs():
    with open(SB.data / "run_log.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def full_run(feeds, failing=None, *fetch_args, note=None):
    with SB.feeds(feeds, failing):
        rc, out = SB.cli("fetch", *fetch_args)
    assert rc == 0, out
    cands = SB.read_json("out/candidates.json")["candidates"]
    if cands:
        score_all()
        rc, out = SB.cli("merge")
        assert rc == 0, out
        rc, out = SB.cli("record")
    else:
        rc, out = SB.cli("record", "--note", note or "no new postings")
    assert rc == 0, out
    return cands, out


class FirstRun(unittest.TestCase):
    def setUp(self):
        SB.reset()

    def test_fetch_filters_and_dedups(self):
        with SB.feeds(feeds_run1(), {"Fernhill Bank": "HTTP 503 Service Unavailable"}):
            rc, out = SB.cli("fetch")
        self.assertEqual(rc, 0, out)
        run = SB.read_json("out/candidates.json")
        keys = {c["dedup_key"] for c in run["candidates"]}
        self.assertEqual(keys, KEPT)
        by = {c["dedup_key"]: c for c in run["candidates"]}
        self.assertEqual(by["northwind pay|director of product money movement|remote"]["also_seen_on"],
                         ["https://example.com/jobs/mirror"])
        self.assertIn("senior_by_pay", by["northwind pay|product manager payments|remote"]["flags"])
        self.assertIn("no_salary_signal", by["brightledger|senior product manager treasury|denver co hybrid"]["flags"])
        reasons = {d["title"]: d["reason"] for d in run["dropped"]}
        self.assertEqual(reasons["Director of Product, EMEA"], "outside US")
        self.assertEqual(reasons["Head of Product"], "pay tops out at $150,000")
        self.assertEqual(reasons["Group Product Manager"], "onsite or hybrid outside commute area")
        self.assertEqual([a["title"] for a in run["already_worked"]], ["Director of Product"])
        self.assertEqual(run["failed_sources"], ["Fernhill Bank (lever): HTTP 503 Service Unavailable"])
        self.assertNotIn("Fernhill Bank", run["source_ok"])
        self.assertEqual(run["new_company_windows"]["Northwind Pay"], "all", "a first search takes every open role")
        self.assertEqual(run["new_company_windows"]["Quillstone"], 30, "Workday keeps its day window")
        self.assertEqual(run["stats"]["new"], 5)

    def test_context_and_batches(self):
        with SB.feeds(feeds_run1()):
            SB.cli("fetch")
        rc, out = SB.cli("context")
        self.assertEqual(rc, 0)
        ctx = (SB.out / "evaluator_context.md").read_text(encoding="utf-8")
        self.assertIn("Job Posting Evaluation Rubric", ctx)
        self.assertIn('"recommendation"', ctx, "the output schema is included")
        self.assertIn((SB.profile / "profile.md").read_text(encoding="utf-8").strip()[:60], ctx)
        rc, out = SB.cli("batch", "0")
        self.assertIn("5 candidates in 1 batches of 15", out)
        rc, out = SB.cli("batch", "1", "--size", "2")
        self.assertIn("Batch 1 of 3 (2 postings, 5 in all)", out)
        self.assertEqual(out.count("=" * 70), 2)

    def test_record_writes_tracker_and_sheet_rows(self):
        cands, out = full_run(feeds_run1(), {"Fernhill Bank": "HTTP 503"})
        self.assertIn("Run Done. Recorded 5 evaluated roles (5 new)", out)
        rs = roles()
        self.assertEqual({r["Dedup Key"] for r in rs}, KEPT)
        self.assertTrue(all(r["Status"] == "New" for r in rs))
        self.assertEqual([float(r["Cold Score"]) for r in rs],
                         sorted((float(r["Cold Score"]) for r in rs), reverse=True), "best cold odds first")
        mm = next(r for r in rs if "money movement" in r["Dedup Key"])
        self.assertEqual(mm["Salary"], "$200,000 to $240,000")
        self.assertEqual(mm["Work Setup"], "Remote")
        self.assertEqual(mm["Also Seen On"], "https://example.com/jobs/mirror")
        [log] = runs()
        self.assertEqual((log["Result"], log["Added"], log["Evaluated"], log["Mode"]), ("Done", "5", "5", "plan"))
        self.assertIn("Skipped, already applied: Northbeam Payments Director of Product", log["Notes"])
        self.assertIn("Fernhill Bank", log["Failed Sources"])
        rows = SB.read_json("out/sheet_rows.json")
        self.assertEqual(len(rows["roles"]), 5)
        for r in rows["roles"]:
            self.assertEqual(len(r), 22)
            self.assertEqual(r[0], "New")
            self.assertEqual(r[6], "Apply", "recommendation as the Sheet's label")
            self.assertTrue(r[15].startswith("'"), "Run Slot kept as text")
        self.assertEqual(len(rows["run_log"]), 13)
        state = SB.read_json("data/source_state.json")
        self.assertEqual(set(state), {"Northwind Pay", "Brightledger", "Northbeam Payments", "Quillstone"})
        self.assertEqual(SB.read_json("data/source_failures.json")["Fernhill Bank"]["count"], 1)


class LaterRuns(unittest.TestCase):
    def setUp(self):
        SB.reset()
        full_run(feeds_run1(), {"Fernhill Bank": "HTTP 503"})

    def test_second_run_adds_only_new_roles_and_keeps_user_columns(self):
        rs = roles()
        for r in rs:
            if "money movement" in r["Dedup Key"]:
                r["Status"], r["My Notes"] = "Applied", "Called the recruiter"
        with open(SB.data / "roles.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rs[0]))
            w.writeheader()
            w.writerows(rs)
        feeds = feeds_run1()
        feeds["Brightledger"].append(SB.posting("Brightledger", "VP, Product", days_ago=0, lo=230000, hi=280000))
        # Fernhill failed last time, so this is its first search: every open role counts
        feeds["Fernhill Bank"] = [SB.posting("Fernhill Bank", "Head of Digital Banking Product", "Denver, CO",
                                             days_ago=20, lo=190000, hi=230000, source="lever")]
        cands, out = full_run(feeds)
        self.assertEqual({c["title"] for c in cands}, {"VP, Product", "Head of Digital Banking Product"})
        rs = roles()
        self.assertEqual(len(rs), 7)
        mm = next(r for r in rs if "money movement" in r["Dedup Key"])
        self.assertEqual((mm["Status"], mm["My Notes"]), ("Applied", "Called the recruiter"))
        self.assertNotIn("Fernhill Bank", SB.read_json("data/source_failures.json"), "a success clears the count")

    def test_wide_lookback_counts_known_roles_without_adding_them(self):
        with SB.feeds(feeds_run1()):
            SB.cli("fetch", "--lookback-hours", "72")
        run = SB.read_json("out/candidates.json")
        self.assertEqual(run["candidates"], [])
        self.assertEqual(run["stats"]["known"], 5)
        rc, out = SB.cli("record", "--note", "no new postings")
        self.assertIn("Recorded 0 evaluated roles (0 new)", out)
        self.assertTrue(runs()[-1]["Notes"].startswith("no new postings; Skipped, already applied"))

    def test_catchup_searches_listed_companies_in_full_once(self):
        SB.write_json("data/catchup.json", {"due": "2026-01-01T00:00:00+00:00", "pending": ["Brightledger"]})
        feeds = feeds_run1()
        feeds["Brightledger"].append(SB.posting("Brightledger", "Director of Product, Lending", days_ago=60,
                                                lo=200000, hi=240000, source="ashby"))
        cands, out = full_run(feeds)
        self.assertEqual([c["title"] for c in cands], ["Director of Product, Lending"])
        self.assertIn("Catch-up: 1 companies searched in full, done", out)
        self.assertTrue(SB.read_json("data/catchup.json")["done_at"])
        with SB.feeds(feeds):
            SB.cli("fetch")
        self.assertEqual(SB.read_json("out/candidates.json")["catchup_due"], [], "done means done")


class Failures(unittest.TestCase):
    def setUp(self):
        SB.reset()

    def test_run_that_reached_no_source_is_failed_and_keeps_windows(self):
        names = ["Northwind Pay", "Brightledger", "Fernhill Bank", "Northbeam Payments", "Quillstone"]
        full_run({}, {n: "timed out" for n in names})
        self.assertEqual(runs()[-1]["Result"], "Failed")
        self.assertFalse(SB.exists("data/source_state.json"), "no window moved forward")

    def test_run_cap_keeps_windows_of_cut_companies(self):
        SB.set_filter("search", "max_new_per_run", "2")
        with SB.feeds(feeds_run1()):
            rc, out = SB.cli("fetch")
        run = SB.read_json("out/candidates.json")
        self.assertEqual(len(run["candidates"]), 2)
        self.assertIn("Capping 5 new postings to 2", out)
        cut = {c["company"] for c in run["candidates"]}
        kept_out = {"Northwind Pay", "Brightledger", "Quillstone"} - cut
        self.assertTrue(kept_out)
        for name in kept_out:
            self.assertNotIn(name, run["source_ok"], f"{name} must be searched again next run")

    def test_merge_reports_missing_and_bad_evaluations(self):
        with SB.feeds(feeds_run1()):
            SB.cli("fetch")
        cands = SB.read_json("out/candidates.json")["candidates"]
        good = SB.evaluation(cands[0]["dedup_key"])
        broken = SB.evaluation(cands[1]["dedup_key"])
        del broken["scores"]
        SB.write_json("out/evals/batch_1.json", [good, broken, SB.evaluation("made up|key|remote")])
        rc, out = SB.cli("merge")
        self.assertEqual(rc, 1)
        self.assertIn("is missing scores", out)
        self.assertIn("unknown dedup_key 'made up|key|remote'", out)
        self.assertIn("Missing 4, in batch 1", out)
        self.assertFalse(SB.exists("out/evaluations.json"))

    def test_fetch_clears_last_runs_batch_files(self):
        SB.write_json("out/evals/batch_9.json", [])
        with SB.feeds({}):
            SB.cli("fetch")
        self.assertFalse(SB.exists("out/evals/batch_9.json"))


class EvaluatePageQueue(unittest.TestCase):
    """Roles and companies queued on the Evaluate a Posting page reach the tracker."""

    def setUp(self):
        SB.reset()

    def test_queued_role_is_recorded_with_the_run(self):
        role = {"company": "Sparrow Commerce", "title": "Director, Merchant Experience", "location": "Remote (US)",
                "work_setup": "Remote", "salary": "$195,000 to $225,000", "posted": "2026-12-03",
                "link": "https://example.com/sparrow", "overall": 7.9, "cold": 6.5, "warm": 8.3,
                "recommendation": "apply", "fit_summary": "Merchant onboarding fits.", "gap_note": "",
                "status": "Reviewing", "found": "2026-12-07", "slot": "15:20"}
        box = {"roles": [role, dict(role, company="Director, Merchant Experience")],   # company equals title: refused
               "companies": [{"name": "Kestrel Labs", "link": "https://jobs.example.com/kestrel"}],
               "changes": [{"name": "Quillstone", "action": "pause"}]}
        # Runs with a tracker Sheet keep a Companies tab snapshot; queued pauses apply against it
        SB.write_json("data/companies_sheet.json", {"rows": [
            {"row": i + 2, "name": n, "searched": True, "ats": None, "board": None}
            for i, n in enumerate(["Northwind Pay", "Brightledger", "Fernhill Bank", "Northbeam Payments", "Quillstone"])],
            "seen": ["brightledger", "fernhill bank", "northbeam payments", "northwind pay", "quillstone"]})
        (SB.out).mkdir(parents=True, exist_ok=True)
        (SB.out / "inbox.txt").write_text("Queue for the next run.\n<<<JOBFINDER_INBOX\n" + json.dumps(box)
                                          + "\nJOBFINDER_INBOX>>>\n", encoding="utf-8")
        rc, out = SB.cli("inbox")
        self.assertIn("Inbox: 1 roles, 1 companies and 1 company changes queued", out)
        self.assertIn("1 entries skipped as incomplete", out)
        with SB.feeds({}):
            rc, out = SB.cli("fetch")
        self.assertIn("Searching 4 companies", out, "a queued pause counts in the same run")
        rc, out = SB.cli("record", "--note", "no new postings")
        [r] = roles()
        self.assertEqual((r["Company"], r["Source"], r["Status"], r["Run Slot"]),
                         ("Sparrow Commerce", "Evaluated by hand", "Reviewing", "15:20"))
        self.assertIn("1 added from the evaluate page", runs()[-1]["Notes"])
        self.assertFalse(SB.exists("out/inbox.txt"), "the inbox is used once")


class WorkdayCache(unittest.TestCase):
    """Workday is read on a home PC into data/workday_cache.json; cloud runs use the file."""

    def setUp(self):
        SB.reset()
        SB.set_filter("search", "workday_source", '"cache"')

    def refresh(self, posts=None, error=None):
        from unittest import mock
        W = SB.jf.workday_cache

        def fetch(co, terms, since_days=None):
            if error:
                raise SB.jf.http.FetchError(error)
            return posts or []
        with mock.patch.object(W, "fetch_workday", fetch), mock.patch.object(W, "workday_detail", lambda p, co: None):
            return SB.cli("workday")

    def test_home_refresh_feeds_the_next_cloud_run(self):
        rc, out = self.refresh([SB.posting("Quillstone", "Principal Product Manager", lo=190000, hi=220000, source="workday"),
                                SB.posting("Quillstone", "Payroll Specialist", source="workday")])
        self.assertIn("Workday cache: 1 companies, 1 title matches", out)
        cache = SB.read_json("data/workday_cache.json")
        with SB.feeds({}):
            rc, out = SB.cli("fetch")
        run = SB.read_json("out/candidates.json")
        self.assertEqual([c["title"] for c in run["candidates"]], ["Principal Product Manager"])
        self.assertEqual(run["source_ok"]["Quillstone"], cache["companies"]["Quillstone"]["fetched_at"],
                         "the window moves to when the home PC really read it")
        status = SB.jf.workday_cache.refresh_status()
        self.assertTrue(status.endswith("1 of 1 ok"), status)
        # Once the run is recorded, the same cache is not used again
        SB.jf.store.update_source_state(run["source_ok"])
        with SB.feeds({}):
            rc, out = SB.cli("fetch")
        self.assertIn("Workday cache not refreshed since the last run for: Quillstone", out)

    def test_failed_refresh_keeps_the_old_entry_and_counts(self):
        self.refresh([SB.posting("Quillstone", "Principal Product Manager", source="workday")])
        rc, out = self.refresh(error="HTTP 429 Too Many Requests")
        cache = SB.read_json("data/workday_cache.json")
        self.assertEqual(len(cache["companies"]["Quillstone"]["postings"]), 1)
        self.assertEqual(cache["fail_counts"]["Quillstone"]["count"], 1)
        self.assertIn("Quillstone rate limited", SB.jf.workday_cache.refresh_status())


if __name__ == "__main__":
    unittest.main()
