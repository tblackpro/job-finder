"""A whole plan mode run, end to end: fetch, context, batch, merge, record.
Fetchers return canned postings; nothing leaves the machine."""
import datetime as dt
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
        self.assertIn("5 candidates in 1 batches of 15, numbered 1 to 1", out)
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
            self.assertEqual(len(r), 23, "A to V, then W the posting text")
            self.assertTrue(r[22], "the posting text goes with the role, so the workbench can tailor it")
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

    def test_score_from_the_evaluate_page_updates_a_tracked_role_only(self):
        rs = roles()
        mm = next(r for r in rs if "money movement" in r["Dedup Key"])
        for r in rs:
            if r is mm:
                r["Status"], r["My Notes"] = "Applied", "Called the recruiter"
        with open(SB.data / "roles.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rs[0]))
            w.writeheader()
            w.writerows(rs)
        key = mm["Dedup Key"]
        box = {"roles": [], "companies": [], "changes": [],
               "scores": [{"key": key, "overall": 9.1, "cold": 7.4, "warm": 9.3, "recommendation": "apply_with_conditions"},
                          {"key": "no pipes", "overall": 5, "cold": 5, "recommendation": "apply"},
                          {"key": "a|b|c", "overall": 5, "cold": 5, "recommendation": "maybe"}]}
        SB.out.mkdir(parents=True, exist_ok=True)
        (SB.out / "inbox.txt").write_text("<<<JOBFINDER_INBOX\n" + json.dumps(box) + "\nJOBFINDER_INBOX>>>", encoding="utf-8")
        rc, out = SB.cli("inbox")
        self.assertIn("1 new scores for roles already tracked", out)
        with SB.feeds({}):
            SB.cli("fetch")
        rc, out = SB.cli("record", "--note", "no new postings")
        self.assertEqual(rc, 0, out)
        after = {r["Dedup Key"]: r for r in roles()}
        r = after[key]
        self.assertEqual((r["Overall Score"], r["Cold Score"], r["Warm Score"], r["Recommendation"]),
                         ("9.1", "7.4", "9.3", "apply_with_conditions"))
        self.assertEqual((r["Status"], r["My Notes"], r["Fit Summary"]), ("Applied", "Called the recruiter", mm["Fit Summary"]))
        others = [k for k in after if k != key]
        self.assertEqual([after[k]["Overall Score"] for k in others],
                         [next(x for x in rs if x["Dedup Key"] == k)["Overall Score"] for k in others])
        self.assertIn("1 scored again on the workbench", runs()[-1]["Notes"])
        [u] = SB.read_json("out/sheet_rows.json")["score_updates"]
        self.assertEqual(u, {"key": key, "cells": [9.1, 7.4, 9.3, "Apply with conditions"]})

    def test_wide_lookback_counts_known_roles_without_adding_them(self):
        with SB.feeds(feeds_run1()):
            SB.cli("fetch", "--lookback-hours", "72")
        run = SB.read_json("out/candidates.json")
        self.assertEqual(run["candidates"], [])
        self.assertEqual(run["stats"]["known"], 5)
        rc, out = SB.cli("record", "--note", "no new postings")
        self.assertIn("Recorded 0 evaluated roles (0 new)", out)
        self.assertTrue(runs()[-1]["Notes"].startswith("no new postings; Skipped, already applied"))

    def test_roles_already_tracked_get_no_detail_read(self):
        # Every listing comes from a source with a detail read; only the new role is read
        feeds = {co: [p.__class__(**{**p.to_dict(), "source": "smartrecruiters"}) for p in ps]
                 for co, ps in feeds_run1().items()}
        feeds["Brightledger"].append(SB.posting("Brightledger", "VP, Product", days_ago=0, lo=230000, hi=280000,
                                                source="smartrecruiters"))
        read = []
        with SB.feeds(feeds, detail=lambda p, co: read.append(p.title)):
            SB.cli("fetch", "--lookback-hours", "72")
        self.assertIn("VP, Product", read)
        tracked = {"Director of Product, Money Movement", "Product Manager, Payments", "Director of Product, Claims",
                   "Senior Product Manager, Treasury", "Principal Product Manager"}
        self.assertFalse(tracked & set(read), read)
        self.assertEqual([c["title"] for c in SB.read_json("out/candidates.json")["candidates"]], ["VP, Product"])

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
    """Roles and companies queued on the Job Search Workbench reach the tracker."""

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
        self.assertIn("1 added from the workbench", runs()[-1]["Notes"])
        self.assertFalse(SB.exists("out/inbox.txt"), "the inbox is used once")

    def test_context_updates_reach_the_evaluator_and_undo_removes_them(self):
        def send(context):
            SB.out.mkdir(parents=True, exist_ok=True)
            (SB.out / "inbox.txt").write_text("<<<JOBFINDER_INBOX\n" + json.dumps({"version": 1, "roles": [], "companies": [],
                                              "changes": [], "context": context}) + "\nJOBFINDER_INBOX>>>", encoding="utf-8")
            return SB.cli("inbox")[1]
        a = {"at": "2026-12-08T15:00:00.000Z", "note": "I owned the payouts roadmap myself.", "role": "Director of Product at Northwind Pay",
             "add": ["Owned the instant payouts roadmap end to end."], "replace": [{"find": "Led payments", "replace": "Led payments and payouts"}]}
        b = {"at": "2026-12-08T16:00:00.000Z", "add": ["Ran the vendor review for card issuing."], "replace": []}
        out = send([a, b, {"at": "not a time", "add": ["dropped"]}, {"at": "2026-12-08T17:00:00Z", "add": [], "replace": []}])
        self.assertIn("Context updates: 2 new", out)
        md = (SB.data / "context_updates.md").read_text(encoding="utf-8")
        self.assertIn("- Owned the instant payouts roadmap end to end.", md)
        self.assertIn('Correction. "Led payments and payouts" replaces "Led payments"', md)
        self.assertIn("while reviewing Director of Product at Northwind Pay", md)
        self.assertNotIn("dropped", md)
        names = [n for n, _ in SB.jf.config.load_profile().documents()]
        self.assertEqual(names[-2:], ["context_updates.md", "overrides.md"], "after the brief, before the overrides")
        SB.cli("context")
        self.assertIn("Ran the vendor review for card issuing.", (SB.out / "evaluator_context.md").read_text(encoding="utf-8"))
        # The page later holds only its newest entries, one of them undone: the other stays, the undone one goes
        out = send([dict(b, withdrawn=True)])
        self.assertIn("0 new, 1 undone", out)
        md = (SB.data / "context_updates.md").read_text(encoding="utf-8")
        self.assertIn("Owned the instant payouts roadmap", md)
        self.assertNotIn("vendor review", md)
        self.assertEqual(list(SB.read_json("data/context_updates.json")), [a["at"]])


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

    def used_by_a_search(self):
        """A cloud search used the cache: its window starts a day before the entry was read."""
        import datetime as dt
        fetched = SB.read_json("data/workday_cache.json")["companies"]["Quillstone"]["fetched_at"]
        when = dt.datetime.fromisoformat(fetched) - dt.timedelta(days=1)
        SB.jf.store.update_source_state({"Quillstone": when.isoformat(timespec="seconds")})
        # Mark the entry older than the search so it counts as used
        cache = SB.read_json("data/workday_cache.json")
        cache["companies"]["Quillstone"]["fetched_at"] = (when - dt.timedelta(hours=1)).isoformat(timespec="seconds")
        SB.write_json("data/workday_cache.json", cache)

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

    def test_a_big_first_search_is_narrowed_like_other_systems(self):
        old = [SB.posting("Quillstone", f"Senior Product Manager {i}", days_ago=20, source="workday") for i in range(120)]
        new = [SB.posting("Quillstone", f"Director of Product {i}", days_ago=2, source="workday") for i in range(3)]
        rc, out = self.refresh(old + new)
        self.assertIn("first search narrowed to 14 days", out)
        cache = SB.read_json("data/workday_cache.json")["companies"]["Quillstone"]
        self.assertEqual(len(cache["postings"]), 3, "only the narrowed window's matches get descriptions")
        self.assertEqual(cache["window_days"], 14)

    def test_an_entry_no_search_used_yet_is_kept_not_read_again(self):
        self.refresh([SB.posting("Quillstone", "Principal Product Manager", source="workday")])
        rc, out = self.refresh([SB.posting("Quillstone", "Director of Product", source="workday")])
        self.assertIn("kept, not yet used by a search: Quillstone", out)
        cache = SB.read_json("data/workday_cache.json")
        self.assertEqual([p["title"] for p in cache["companies"]["Quillstone"]["postings"]], ["Principal Product Manager"])
        # Once a search has used it, the next refresh reads the company again
        self.used_by_a_search()
        rc, out = self.refresh([SB.posting("Quillstone", "Director of Product", source="workday")])
        cache = SB.read_json("data/workday_cache.json")
        self.assertEqual([p["title"] for p in cache["companies"]["Quillstone"]["postings"]], ["Director of Product"])

    def test_an_unused_entry_is_read_again_once_it_is_too_old(self):
        import datetime as dt
        self.refresh([SB.posting("Quillstone", "Principal Product Manager", source="workday")])
        cache = SB.read_json("data/workday_cache.json")
        old = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=7)   # past workday_max_age_hours (6)
        cache["companies"]["Quillstone"]["fetched_at"] = old.isoformat(timespec="seconds")
        SB.write_json("data/workday_cache.json", cache)
        rc, out = self.refresh([SB.posting("Quillstone", "Director of Product", source="workday")])
        self.assertNotIn("kept, not yet used by a search", out)
        cache = SB.read_json("data/workday_cache.json")["companies"]["Quillstone"]
        self.assertEqual([p["title"] for p in cache["postings"]], ["Director of Product"])
        # 0 turns the age limit off: an unused entry waits for a search however old
        SB.set_filter("search", "workday_max_age_hours", "0")
        cache = SB.read_json("data/workday_cache.json")
        cache["companies"]["Quillstone"]["fetched_at"] = old.isoformat(timespec="seconds")
        SB.write_json("data/workday_cache.json", cache)
        rc, out = self.refresh([SB.posting("Quillstone", "Senior Product Manager", source="workday")])
        self.assertIn("kept, not yet used by a search: Quillstone", out)

    def test_failed_refresh_keeps_the_old_entry_and_counts(self):
        self.refresh([SB.posting("Quillstone", "Principal Product Manager", source="workday")])
        self.used_by_a_search()
        rc, out = self.refresh(error="HTTP 429 Too Many Requests")
        cache = SB.read_json("data/workday_cache.json")
        self.assertEqual(len(cache["companies"]["Quillstone"]["postings"]), 1)
        self.assertEqual(cache["fail_counts"]["Quillstone"]["count"], 1)
        self.assertIn("Quillstone rate limited", SB.jf.workday_cache.refresh_status())


class WorkdayRefreshSteps(unittest.TestCase):
    """The home PC refresh saves as it goes, keeps to a time limit, reads quiet
    companies less often, reads in batches and never reads a cached role twice."""
    NAMES = ["Quillstone", "Ashgrove", "Birchway"]

    def setUp(self):
        import datetime as dt
        SB.reset()
        SB.set_filter("search", "workday_source", '"cache"')
        extra = "".join(f'''
[[company]]
name = "{n}"
ats = "workday"
host = "{n.lower()}.wd1.myworkdayjobs.com"
tenant = "{n.lower()}"
site = "Careers"
''' for n in self.NAMES[1:])
        path = SB.profile / "companies.toml"
        path.write_text(path.read_text(encoding="utf-8") + extra, encoding="utf-8")
        self.calls, self.details = [], []
        self.posts = {n: [SB.posting(n, "Principal Product Manager", source="workday", description="", days_ago=0)]
                      for n in self.NAMES}
        self.on_fetch = None
        self.now = dt.datetime.now(dt.timezone.utc)

    def refresh(self, clock=None):
        from unittest import mock
        W = SB.jf.workday_cache

        def fetch(co, terms, since_days=None):
            self.calls.append(co["name"])
            if self.on_fetch:
                self.on_fetch(co["name"])
            return [SB.jf.models.Posting(**p.to_dict()) for p in self.posts[co["name"]]]

        def detail(p, co):
            self.details.append(p.title)
            p.description = f"Full text of {p.title}"
        with mock.patch.object(W, "fetch_workday", fetch), mock.patch.object(W, "workday_detail", detail), \
                mock.patch.object(W, "_clock", clock or (lambda: 0.0)):
            return SB.cli("workday")

    def cache(self):
        return SB.read_json("data/workday_cache.json")

    def used(self):
        """A cloud search used every entry, so none is kept as waiting."""
        SB.jf.store.update_source_state({n: e["fetched_at"] for n, e in self.cache()["companies"].items()})

    def edit_entries(self, **fields):
        cache = self.cache()
        for name, values in fields.items():
            cache["companies"][name].update(values)
        SB.write_json("data/workday_cache.json", cache)

    def ago(self, **kw):
        import datetime as dt
        return (self.now - dt.timedelta(**kw)).isoformat(timespec="seconds")

    # ---- item 10: saves as it goes ---------------------------------------------
    def test_a_stopped_refresh_keeps_what_it_read(self):
        def stop(name):
            if name == "Ashgrove":
                raise KeyboardInterrupt
        self.on_fetch = stop
        with self.assertRaises(KeyboardInterrupt):
            self.refresh()
        cache = self.cache()
        self.assertEqual(list(cache["companies"]), ["Quillstone"], "the first company was saved before the stop")
        self.assertEqual(cache["last_refresh"]["ok"], ["Quillstone"])
        self.assertFalse(cache["last_refresh"]["complete"])
        self.assertIn("1 of 1 ok, stopped before the end", SB.jf.workday_cache.refresh_status())
        self.assertEqual([p.name for p in SB.data.iterdir() if p.suffix == ".tmp"], [], "no temporary file left")
        # The next refresh starts with the companies never read
        self.used()
        self.on_fetch, self.calls = None, []
        self.refresh()
        self.assertEqual(self.calls, ["Ashgrove", "Birchway", "Quillstone"])
        self.assertTrue(self.cache()["last_refresh"]["complete"])

    def test_oldest_entry_is_read_first(self):
        self.refresh()
        self.used()
        self.edit_entries(Quillstone={"fetched_at": self.ago(hours=3)}, Ashgrove={"fetched_at": self.ago(hours=1)},
                          Birchway={"fetched_at": self.ago(hours=2)})
        self.used()
        self.calls = []
        self.refresh()
        self.assertEqual(self.calls, ["Quillstone", "Birchway", "Ashgrove"])

    def test_fail_counts_are_saved_with_each_company(self):
        def fail_then_stop(name):
            if name == "Quillstone":
                raise SB.jf.http.FetchError("HTTP 429 Too Many Requests")
            raise KeyboardInterrupt
        self.on_fetch = fail_then_stop
        with self.assertRaises(KeyboardInterrupt):
            self.refresh()
        cache = self.cache()
        self.assertEqual(cache["fail_counts"]["Quillstone"]["count"], 1)
        self.assertEqual(cache["last_refresh"]["failed"], {"Quillstone": "rate limited"})
        self.assertIn("0 of 1 ok, Quillstone rate limited", SB.jf.workday_cache.refresh_status())

    def test_a_company_turned_off_mid_refresh_is_skipped(self):
        def turn_off(name):
            if name == "Quillstone":
                path = SB.profile / "companies.toml"
                text = path.read_text(encoding="utf-8")
                path.write_text(text.replace('name = "Ashgrove"\n', 'name = "Ashgrove"\nenabled = false\n'),
                                encoding="utf-8")
        self.on_fetch = turn_off
        rc, out = self.refresh()
        self.assertEqual(self.calls, ["Quillstone", "Birchway"])
        self.assertIn("Ashgrove: turned off during this refresh, skipped", out)
        self.assertNotIn("Ashgrove", self.cache()["companies"])

    # ---- item 9: time limit -----------------------------------------------------
    def test_time_limit_stops_before_the_next_company(self):
        SB.set_filter("search", "workday_refresh_minutes", "1")
        clock = [0.0]

        def slow(name):
            clock[0] += 90                         # each company takes a minute and a half
        self.on_fetch = slow
        rc, out = self.refresh(clock=lambda: clock[0])
        self.assertEqual(self.calls, ["Quillstone"])
        self.assertIn("time limit of 1 minutes reached; left for next time: Ashgrove, Birchway", out)
        info = self.cache()["last_refresh"]
        self.assertEqual(info["left"], ["Ashgrove", "Birchway"])
        self.assertTrue(info["complete"])
        self.assertIn("1 of 1 ok, 2 left for next time", SB.jf.workday_cache.refresh_status())
        # What was left goes first next time; 0 means no limit
        SB.set_filter("search", "workday_refresh_minutes", "0")
        self.used()
        self.calls = []
        self.refresh(clock=lambda: clock[0])
        self.assertEqual(self.calls, ["Ashgrove", "Birchway", "Quillstone"])

    # ---- item 8: no second read of a cached role ---------------------------------
    def test_a_role_already_cached_is_not_read_again(self):
        self.refresh()
        self.assertEqual(len(self.details), 3)
        self.used()
        self.details = []
        self.posts["Quillstone"].append(SB.posting("Quillstone", "Director of Product", source="workday", description="", days_ago=0))
        rc, out = self.refresh()
        self.assertEqual(self.details, ["Director of Product"], "only the new role is read in full")
        self.assertIn("1 already read", out)
        got = {p["title"]: p["description"] for p in self.cache()["companies"]["Quillstone"]["postings"]}
        self.assertEqual(got, {"Principal Product Manager": "Full text of Principal Product Manager",
                               "Director of Product": "Full text of Director of Product"})

    def test_a_failed_detail_is_read_again(self):
        self.refresh()
        self.used()
        cache = self.cache()
        cache["companies"]["Quillstone"]["postings"][0]["flags"] = ["detail_failed: HTTP 500"]
        SB.write_json("data/workday_cache.json", cache)
        self.details = []
        self.refresh()
        self.assertIn("Principal Product Manager", self.details)
        self.assertEqual(self.details.count("Principal Product Manager"), 1, "only Quillstone's failed one again")

    # ---- item 7: quiet companies ------------------------------------------------
    def test_quiet_companies_are_read_about_once_a_day(self):
        self.refresh()
        self.assertTrue(all(e["last_match_at"] for e in self.cache()["companies"].values()))
        self.edit_entries(
            Quillstone={"last_match_at": self.ago(days=30), "fetched_at": self.ago(hours=5)},   # quiet, read recently
            Ashgrove={"last_match_at": self.ago(days=30), "fetched_at": self.ago(hours=25)},    # quiet, a day old
            Birchway={"last_match_at": self.ago(days=2), "fetched_at": self.ago(hours=1)})      # busy
        self.used()
        self.calls = []
        rc, out = self.refresh()
        self.assertEqual(self.calls, ["Ashgrove", "Birchway"])
        self.assertIn("quiet, read again once a day: Quillstone", out)
        self.assertEqual(self.cache()["last_refresh"]["resting"], ["Quillstone"])

    def test_starred_companies_are_read_first_every_refresh(self):
        """Dec 9, 2026: a starred company is read each refresh, ahead of the queue,
        even when quiet or when its last read is not yet used by a search."""
        self.refresh()
        self.edit_entries(
            Quillstone={"last_match_at": self.ago(days=30), "fetched_at": self.ago(hours=1)},   # quiet, read recently
            Ashgrove={"fetched_at": self.ago(hours=3)},
            Birchway={"fetched_at": self.ago(hours=2)})
        self.used()
        SB.write_json("data/companies_sheet.json", {"rows": [
            {"row": 2, "name": "Quillstone", "searched": True, "favorite": True},
            {"row": 3, "name": "Ashgrove", "searched": True, "favorite": False},
            {"row": 4, "name": "Birchway", "searched": True, "favorite": True}]})
        self.calls = []
        self.refresh()
        self.assertEqual(self.calls, ["Birchway", "Quillstone", "Ashgrove"], "stars first, oldest first among them")
        # Not used by a search yet: a starred company is read again, the others wait
        self.calls = []
        self.refresh()
        self.assertEqual(sorted(self.calls), ["Birchway", "Quillstone"])

    def test_no_match_keeps_the_last_match_date_and_no_history_is_never_quiet(self):
        self.refresh()
        first = self.cache()["companies"]["Quillstone"]["last_match_at"]
        self.used()
        self.posts["Quillstone"] = []
        self.refresh()
        entry = self.cache()["companies"]["Quillstone"]
        self.assertEqual(entry["last_match_at"], first)
        self.assertEqual(entry["postings"], [])
        # An entry from before this tracking (no dates) is read every refresh
        cache = self.cache()
        for e in cache["companies"].values():
            e.pop("last_match_at"), e.pop("tracked_since")
            e["fetched_at"] = self.ago(hours=1)
        SB.write_json("data/workday_cache.json", cache)
        self.used()
        self.calls = []
        self.refresh()
        self.assertEqual(sorted(self.calls), sorted(self.NAMES))
        # With no match since tracking began 30 days ago, it rests
        self.edit_entries(Quillstone={"last_match_at": None, "tracked_since": self.ago(days=30),
                                      "fetched_at": self.ago(hours=2)})
        self.used()
        self.calls = []
        self.refresh()
        self.assertNotIn("Quillstone", self.calls)

    def test_status_when_no_company_was_due(self):
        at = "2026-12-08T12:00:00+00:00"
        cache = {"updated_at": at, "last_refresh": {
            "read": 0, "ok": [], "failed": {}, "complete": True,
            "waiting": ["Quillstone", "Ashgrove"], "resting": ["Birchway"]}}
        status = SB.jf.workday_cache.refresh_status(cache, dt.datetime.fromisoformat(at))
        self.assertTrue(status.endswith(", none due (2 waiting for a search, 1 quiet)"), status)
        self.assertNotIn("0 of 0", status)

    # ---- item 5: batches ----------------------------------------------------------
    def test_a_batch_reads_the_most_overdue_companies(self):
        SB.set_filter("search", "workday_batch", "2")
        rc, out = self.refresh()
        self.assertEqual(self.calls, ["Quillstone", "Ashgrove"])
        self.assertIn("batch of 2; next time: Birchway", out)
        self.assertIn("2 of 2 ok, 1 left for next time", SB.jf.workday_cache.refresh_status())
        self.used()
        self.calls = []
        self.refresh()
        self.assertEqual(self.calls, ["Birchway", "Quillstone"])

    def test_cloud_runs_still_read_the_cache(self):
        self.refresh()
        with SB.feeds({}):
            SB.cli("fetch")
        run = SB.read_json("out/candidates.json")
        self.assertEqual(sorted(c["company"] for c in run["candidates"]), sorted(self.NAMES))
        self.assertEqual(run["candidates"][0]["description"][:12], "Full text of")


if __name__ == "__main__":
    unittest.main()
