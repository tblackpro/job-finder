"""The run side of profiles (Backlog 1e, 1g, 1i): which profiles a search
covers, each profile's own queue, a profile's own company list, one shared
feed read per search, and a profile's Status read kept to its own files."""
import datetime as dt
import json
import unittest
from unittest import mock

from tests.sandbox import Sandbox


def setUpModule():
    global SB
    SB = Sandbox()


def tearDownModule():
    SB.close()


TOML = ["Northwind Pay", "Brightledger", "Fernhill Bank", "Northbeam Payments", "Quillstone"]


def ab(rows, first=2):
    return {"value": {"range": f"A{first}:B{first + len(rows) - 1}",
                      "rows": {str(first + i): r for i, r in enumerate(rows)}}}


def lookup(name, ats, board, web=False):
    return {"input": [ats, board], "checked_at": "2026-12-07", "readable": "Yes",
            "note": f"Found Lever {board}", "company": {"ats": "lever", "board": board}}


def prompt(main=True, profiles=(), main_box=None, boxes=None):
    """The end of a search task's prompt, as the workbench writes it."""
    parts = ["Search now.", "<<<JOBFINDER_PROFILES\n" + json.dumps({"main": main, "profiles": list(profiles)})
             + "\nJOBFINDER_PROFILES>>>"]
    if main_box is not None:
        parts.append("<<<JOBFINDER_INBOX\n" + json.dumps(main_box) + "\nJOBFINDER_INBOX>>>")
    for name, box in (boxes or {}).items():
        parts.append(f"<<<JOBFINDER_INBOX profile={name}\n" + json.dumps(box) + "\nJOBFINDER_INBOX>>>")
    return "\n\n".join(parts)


def queued_role(company, title):
    return {"company": company, "title": title, "location": "Remote (US)", "recommendation": "apply",
            "cold": 7, "overall": 8, "warm": 8}


class Scheduled(unittest.TestCase):
    def setUp(self):
        SB.reset()
        SB.add_profile("second")
        SB.add_profile("third", "enabled = false\n[tracker]\nsheet_id = 'x'\n")
        SB.add_profile("fourth", "one_time = true\n[tracker]\nsheet_id = 'x'\n")
        SB.add_profile("fifth", "enabled = true\n")

    def test_listed_profiles_are_searched_and_the_rest_skipped_with_a_reason(self):
        SB.root.joinpath("out").mkdir(exist_ok=True)
        (SB.out / "inbox.txt").write_text(
            prompt(True, ["second", "third", "fourth", "fifth", "nobody", "second"]), encoding="utf-8")
        rc, out = SB.cli("profiles", "scheduled")
        self.assertEqual(rc, 0, out)
        self.assertIn("Main profile: search", out)
        self.assertIn("Profiles to search, in this order: second (main company list)", out)
        self.assertIn("Skipped third: disabled", out)
        self.assertIn("Skipped fourth: a one time scan", out)
        self.assertIn("Skipped fifth: no tracker Sheet", out)
        self.assertIn("Skipped nobody: no profile folder", out)
        got = SB.read_json("out/search_profiles.json")
        self.assertEqual((got["main"], got["profiles"]), (True, ["second"]))
        self.assertTrue(SB.exists("out/profiles/second/inbox.txt"), "each profile gets its own copy of the blocks")

    def test_run_now_for_a_profile_skips_main(self):
        f = SB.root / "prompt.txt"
        f.write_text(prompt(False, ["second"]), encoding="utf-8")
        rc, out = SB.cli("profiles", "scheduled", str(f))
        self.assertIn("Main profile: skip", out)
        self.assertEqual(SB.read_json("out/search_profiles.json")["profiles"], ["second"])

    def test_no_block_means_main_only(self):
        SB.root.joinpath("out").mkdir(exist_ok=True)
        (SB.out / "inbox.txt").write_text("<<<JOBFINDER_INBOX\n{}\nJOBFINDER_INBOX>>>", encoding="utf-8")
        rc, out = SB.cli("profiles", "scheduled")
        self.assertIn("No JOBFINDER_PROFILES block: the main profile only", out)
        self.assertEqual(SB.read_json("out/search_profiles.json"), {"main": True, "profiles": [], "skipped": {}, "left_out": []})

    def test_at_most_5_profiles_besides_main_in_the_order_given(self):
        names = ["p1", "p2", "p3", "p4", "p5", "p6", "p7"]
        for n in names:
            SB.add_profile(n)
        f = SB.root / "prompt.txt"
        f.write_text(prompt(True, list(reversed(names))), encoding="utf-8")
        rc, out = SB.cli("profiles", "scheduled", str(f))
        got = SB.read_json("out/search_profiles.json")
        self.assertEqual(got["profiles"], ["p7", "p6", "p5", "p4", "p3"])
        self.assertEqual(got["left_out"], ["p2", "p1"])
        self.assertIn("Left out, more than 5 profiles in one search: p2, p1", out)
        self.assertIn("one after another", out)
        self.assertFalse(SB.exists("out/profiles/p1/inbox.txt"))

    def test_the_block_is_read_from_the_prompt_text(self):
        self.assertIsNone(SB.jf.profiles.profiles_block("no block here"))
        self.assertEqual(SB.jf.profiles.profiles_block(prompt(False, ["a"])), {"main": False, "profiles": ["a"]})


class ProfileQueues(unittest.TestCase):
    def setUp(self):
        SB.reset()
        SB.add_profile("second")
        SB.root.joinpath("out").mkdir(exist_ok=True)
        text = prompt(True, ["second"], main_box={"roles": [queued_role("Northwind Pay", "Director of Product")]},
                      boxes={"second": {"roles": [queued_role("Brightledger", "Director of Customer Success"),
                                                  queued_role("Fernhill Bank", "Head of Implementation")]}})
        (SB.out / "inbox.txt").write_text(text, encoding="utf-8")

    def test_main_reads_its_block_and_a_profile_reads_its_own(self):
        rc, out = SB.cli("inbox")
        self.assertIn("Inbox: 1 roles", out)
        self.assertEqual([r["company"] for r in SB.read_json("out/inbox.json")["roles"]], ["Northwind Pay"])
        SB.use_profile("second")
        rc, out = SB.cli("inbox")
        self.assertIn("Inbox for second: 2 roles", out, "read from out/inbox.txt when it has no copy of its own")
        self.assertEqual(len(SB.read_json("out/profiles/second/inbox.json")["roles"]), 2)

    def test_a_profile_without_a_block_has_an_empty_queue(self):
        I = SB.jf.inbox
        text = prompt(True, [], main_box={"roles": [queued_role("Northwind Pay", "Director of Product")]})
        self.assertEqual(len(I.parse_text(text)["roles"]), 1)
        self.assertEqual(I.parse_text(text, "second"), {"roles": [], "companies": []})
        self.assertEqual(I.parse_text(json.dumps({"roles": []}), "second"), {"roles": [], "companies": []})
        only_profile = prompt(False, ["second"], boxes={"second": {"roles": [queued_role("Brightledger", "VP")]}})
        self.assertEqual(I.parse_text(only_profile), {"roles": [], "companies": []},
                         "the main queue never reads a profile's block")

    def test_scheduled_copies_survive_the_main_record(self):
        SB.cli("profiles", "scheduled")
        (SB.out / "inbox.txt").unlink()            # the main record is done with it
        SB.use_profile("second")
        rc, out = SB.cli("inbox")
        self.assertIn("Inbox for second: 2 roles", out)


class OwnCompanyList(unittest.TestCase):
    def setUp(self):
        SB.reset()
        SB.add_profile("second")
        # The main profile has read its Companies tab; Kestrel Labs was looked up then
        SB.write_json("out/companies_cells.json", ab([[n, True] for n in TOML] + [["Kestrel Labs", True]]))
        SB.write_json("out/companies_cells_extra.json", [{"value": {"range": "C7:D7", "rows": {"7": ["Lever", "kestrel"]}}}])
        with mock.patch.object(SB.jf.companies, "discover", lookup):
            rc, out = SB.cli("companies", "pull")
        assert rc == 0, out

    def own(self):
        rc, out = SB.cli("profiles", "companies", "second", "own")
        self.assertEqual(rc, 0, out)
        SB.use_profile("second")
        return out

    def test_own_starts_as_a_copy_of_the_main_list(self):
        out = self.own()
        self.assertIn("a copy of the main list (6 rows)", out)
        self.assertIn("readCells Companies A1:J<last row>", out)
        self.assertIn("project sheet-for-second", out)
        self.assertIn('company_list = "own"', (SB.root / "profiles/second/settings.toml").read_text(encoding="utf-8"))
        snap = SB.read_json("data/profiles/second/companies_sheet.json")
        self.assertNotIn("clean_revision", snap, "another Sheet: its first run reads its tab")
        self.assertTrue(SB.jf.config.OWN_COMPANIES)
        names = {c["name"] for c in SB.jf.config.load_profile().companies if c.get("enabled", True)}
        self.assertIn("Kestrel Labs", names, "main's lookup serves the copy")

    def test_its_tab_works_like_the_main_one_in_its_own_files(self):
        self.own()
        main_snap = SB.read_json("data/companies_sheet.json")
        rc, out = SB.cli("companies", "check", "40")
        self.assertIn("READ", out)
        rows = [[n, True] for n in TOML] + [["Kestrel Labs", True], ["Larkspur Health", None]]
        rows[1][1] = False                                     # second unchecks Brightledger in its own tab
        SB.write_json("out/profiles/second/companies_cells.json", ab(rows))
        looked = []

        def spy(name, ats, board, web=False):
            looked.append(name)
            return lookup(name, ats, board)
        with mock.patch.object(SB.jf.companies, "discover", spy):
            rc, out = SB.cli("companies", "pull")
            self.assertEqual(rc, 2, out)
            self.assertIn("out/profiles/second/companies_cells_extra.json", out)
            self.assertIn("C7:D8", out)
            SB.write_json("out/profiles/second/companies_cells_extra.json",
                          [{"value": {"range": "C7:D8", "rows": {"7": ["Lever", "kestrel"], "8": ["Lever", "larkspur"]}}}])
            rc, out = SB.cli("companies", "pull")
        self.assertEqual(rc, 0, out)
        self.assertEqual(looked, ["Larkspur Health"], "a company main already looked up is not looked up again")
        self.assertTrue(SB.exists("data/profiles/second/companies_found.json"))
        on = {c["name"]: c.get("enabled", True) for c in SB.jf.config.load_profile().companies}
        self.assertFalse(on["Brightledger"])
        self.assertTrue(on["Larkspur Health"])
        self.assertEqual(SB.read_json("data/companies_sheet.json"), main_snap, "the main snapshot is untouched")
        # Failures, the writeback and the end of run revision all stay in its folders
        SB.jf.companies.record_failures({}, {"Fernhill Bank": "HTTP 500"}, log=lambda *a: None)
        self.assertTrue(SB.exists("data/profiles/second/source_failures.json"))
        self.assertNotIn("Fernhill Bank", SB.read_json("data/source_failures.json"))
        rc, out = SB.cli("companies", "writeback")
        self.assertIn("out/profiles/second/companies_writeback.json", out)
        rc, out = SB.cli("companies", "written")
        self.assertEqual(rc, 0, out)
        rc, out = SB.cli("companies", "revision", "--before", "40", "--after", "41", "--updates", "1")
        self.assertEqual(SB.read_json("data/profiles/second/companies_sheet.json")["clean_revision"], 41)
        SB.use_profile(None)
        self.assertNotEqual(SB.read_json("data/companies_sheet.json").get("clean_revision"), 41)

    def test_its_queued_company_changes_count(self):
        self.own()
        SB.write_json("out/profiles/second/inbox.json", {"roles": [], "companies": ["Wrenfield"],
                                                         "changes": [{"name": "Fernhill Bank", "action": "pause"}]})
        on = {c["name"]: c.get("enabled", True) for c in SB.jf.config.load_profile().companies}
        self.assertFalse(on["Fernhill Bank"])
        plan = SB.jf.companies.plan_writeback(SB.jf.config.load_profile().toml_companies, log=lambda *a: None)
        flat = [e for u in plan["updates"] for e in u]
        self.assertIn({"kind": "writeCells", "sheet": "Companies", "topLeft": "B4", "rows": [[False]]}, flat)
        self.assertIn("Wrenfield", plan["appended"])

    def test_record_keeps_its_company_records(self):
        self.own()
        with SB.feeds({"Northwind Pay": [SB.posting("Northwind Pay", "Director of Customer Success", lo=180000, hi=220000)]},
                      failing={"Fernhill Bank": "HTTP 500"}):
            SB.cli("fetch")
        cands = SB.read_json("out/profiles/second/candidates.json")["candidates"]
        SB.write_json("out/profiles/second/evaluations.json", [SB.evaluation(c["dedup_key"]) for c in cands])
        rc, out = SB.cli("record")
        self.assertEqual(rc, 0, out)
        self.assertEqual(SB.read_json("data/profiles/second/source_failures.json")["Fernhill Bank"]["count"], 1)
        self.assertTrue(SB.exists("data/profiles/second/company_activity.json"))
        self.assertTrue(SB.exists("out/profiles/second/companies_writeback.json"))
        self.assertNotIn("Fernhill Bank", SB.read_json("data/source_failures.json"), "main's counts are its own")

    def test_back_to_the_main_list(self):
        self.own()
        SB.use_profile(None)
        rc, out = SB.cli("profiles", "companies", "second", "main")
        self.assertIn("searches the main Companies tab again", out)
        SB.use_profile("second")
        self.assertFalse(SB.jf.config.OWN_COMPANIES)
        rc, out = SB.cli("companies", "pull")
        self.assertEqual(rc, 2)
        self.assertIn("profiles companies second own", out)
        rc, out = SB.cli("profiles", "companies", "example", "own")
        self.assertEqual(rc, 1, "not the main profile")


class SharedFeeds(unittest.TestCase):
    def setUp(self):
        SB.reset()
        SB.add_profile("second")
        SB.set_filter("search", "workday_source", '"live"')

    def feeds(self, extra=None):
        p = SB.posting
        f = {"Northwind Pay": [p("Northwind Pay", "Director of Customer Success", lo=180000, hi=220000),
                               p("Northwind Pay", "Director of Product, Money Movement", lo=200000, hi=240000)],
             "Brightledger": [p("Brightledger", "Senior Manager, Implementation", lo=140000, hi=160000, source="ashby")]}
        f.update(extra or {})
        return f

    def test_main_saves_its_reads_and_a_profile_reuses_them(self):
        with SB.feeds(self.feeds()):
            rc, out = SB.cli("fetch")
        self.assertIn("for the other profiles in this search", out)
        saved = SB.read_json("out/feeds.json")["companies"]
        self.assertEqual(len(saved["Northwind Pay"]["postings"]), 2)
        self.assertIsNone(saved["Northwind Pay"]["terms"], "a full feed whatever the terms")
        SB.use_profile("second")
        calls = []

        def counting(co, terms, since_days=None):
            calls.append(co["name"])
            return []
        with SB.feeds():
            with mock.patch.dict(SB.jf.sources.FETCHERS, {k: counting for k in SB.jf.sources.FETCHERS}):
                rc, out = SB.cli("fetch")
        self.assertIn("companies reused from the main profile's fetch", out)
        self.assertNotIn("Northwind Pay", calls)
        self.assertNotIn("Brightledger", calls)
        titles = sorted(c["title"] for c in SB.read_json("out/profiles/second/candidates.json")["candidates"])
        self.assertEqual(titles, ["Director of Customer Success", "Senior Manager, Implementation"],
                         "its own filters on the shared postings")
        self.assertFalse(SB.exists("out/profiles/second/feeds.json"), "only the main fetch saves feeds")

    def test_a_stale_feed_is_read_again(self):
        with SB.feeds(self.feeds()):
            SB.cli("fetch")
        data = SB.read_json("out/feeds.json")
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=6)).isoformat(timespec="seconds")
        for f in data["companies"].values():
            f["read_at"] = old
        SB.write_json("out/feeds.json", data)
        SB.use_profile("second")
        with SB.feeds(self.feeds()):
            rc, out = SB.cli("fetch")
        self.assertNotIn("reused", out)

    def test_no_feeds_without_other_profiles(self):
        SB.reset()
        with SB.feeds(self.feeds()):
            SB.cli("fetch")
        self.assertFalse(SB.exists("out/feeds.json"))
        SB.add_profile("second")
        SB.write_json("out/search_profiles.json", {"main": True, "profiles": [], "skipped": {}, "left_out": []})
        with SB.feeds(self.feeds()):
            SB.cli("fetch")
        self.assertFalse(SB.exists("out/feeds.json"), "this search covers the main profile only")

    def test_term_searched_feeds_must_cover_the_profile_terms(self):
        P = SB.jf.pipeline
        co = {"name": "Sparrow", "ats": "smartrecruiters", "board": "sparrow"}
        saved = {"ats": "smartrecruiters", "terms": P.feed_terms(co, ["Product", "customer success"])}
        self.assertTrue(P.feed_covers(saved, co, ["customer success"], 1))
        self.assertFalse(P.feed_covers(saved, co, ["customer success", "onboarding"], 1))
        curated = dict(co, terms=["anything"])
        self.assertTrue(P.feed_covers({"ats": "smartrecruiters", "terms": []}, curated, ["x"], 1))
        wd = {"name": "Q", "ats": "workday"}
        f = {"ats": "workday", "terms": P.feed_terms(wd, ["a", "b"]), "days": 1.0}
        self.assertTrue(P.feed_covers(f, wd, ["a"], 0.5))
        self.assertFalse(P.feed_covers(f, wd, ["a"], 7), "a longer window than main searched")
        self.assertFalse(P.feed_covers({"ats": "lever", "terms": None}, {"name": "x", "ats": "greenhouse"}, [], 1))



class ProfileWorkday(unittest.TestCase):
    """Workday is off for a new profile until its settings.toml turns it on."""
    def setUp(self):
        SB.reset()
        self.path = SB.add_profile("second")
        self.role = SB.posting("Quillstone", "Director of Customer Success", lo=180000, hi=220000, source="workday")

    def turn_on(self, source):
        with open(self.path / "settings.toml", "a", encoding="utf-8") as fh:
            fh.write("\n[search]\nworkday = true\n")
        f = self.path / "filters.toml"
        text = f.read_text(encoding="utf-8").replace('workday_source = "cache"', f'workday_source = "{source}"')
        if source == "live":
            text = text.replace("[search]\n", '[search]\nworkday_terms = ["customer success"]\n', 1)
        f.write_text(text, encoding="utf-8")

    def fetch(self):
        SB.use_profile("second")
        calls = []

        def spy(co, terms, since_days=None):
            calls.append((co["name"], list(terms)))
            return [self.role.__class__(**self.role.to_dict())] if co["name"] == "Quillstone" else []
        with SB.feeds():
            with mock.patch.dict(SB.jf.sources.FETCHERS, {k: spy for k in SB.jf.sources.FETCHERS}):
                rc, out = SB.cli("fetch")
        titles = [c["company"] for c in SB.read_json("out/profiles/second/candidates.json")["candidates"]]
        return calls, out, titles

    def test_a_new_profile_skips_workday(self):
        self.assertFalse(SB.jf.config.workday_enabled("second"))
        self.assertTrue(SB.jf.config.workday_enabled("example"), "on for the main profile")
        calls, out, found = self.fetch()
        self.assertIn("Workday companies skipped for second: Workday is off for this profile", out)
        self.assertNotIn("Quillstone", [c[0] for c in calls])
        self.assertNotIn("Quillstone", found)

    def test_turned_on_it_reads_workday_live_with_its_own_terms(self):
        self.turn_on("live")
        self.assertTrue(SB.jf.config.workday_enabled("second"))
        calls, out, found = self.fetch()
        self.assertIn(("Quillstone", ["customer success"]), calls, "its workday_terms, not its terms")
        self.assertIn("Quillstone", found)

    def test_turned_on_it_reads_the_workday_cache(self):
        self.turn_on("cache")
        now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        SB.write_json("data/workday_cache.json", {"companies": {"Quillstone": {
            "fetched_at": now, "postings": [self.role.to_dict()]}}})
        calls, out, found = self.fetch()
        self.assertIn("Quillstone (workday cache from", out)
        self.assertIn("holds only the main profile's title matches", out)
        self.assertNotIn("Quillstone", [c[0] for c in calls], "the cloud never reads Workday in cache mode")
        self.assertIn("Quillstone", found)


class ProfileStatuses(unittest.TestCase):
    """Sharing a profile's tracker (1g): its Status and My Notes edits reach the
    next run through its own step 0b, in its own files."""
    def setUp(self):
        SB.reset()
        SB.add_profile("second")

    def test_a_profile_statuses_pull_uses_its_own_files(self):
        SB.use_profile("second")
        now = SB.jf.pipeline.now_local()
        SB.jf.store.upsert_roles([{"Dedup Key": k, "Company": "Northwind Pay", "Title": k, "Run Slot": "07:00",
                                   "Date Found": (now - dt.timedelta(days=d)).date().isoformat(), "Status": "New"}
                                  for k, d in (("k-a", 0), ("k-b", 1))])
        rc, out = SB.cli("statuses", "range")
        self.assertIn("Read Roles A2:A3 and V2:V3", out)
        self.assertTrue(SB.exists("out/profiles/second/status_range.json"))
        SB.write_json("out/profiles/second/roles_status_cells.json",
                      [{"value": {"range": "A2:A3", "rows": {"2": ["Applied"], "3": ["New"]}}},
                       {"value": {"range": "V2:V3", "rows": {"2": ["k-a"], "3": ["k-b"]}}}])
        rc, out = SB.cli("statuses", "pull")
        self.assertEqual(rc, 0, out)
        self.assertEqual(SB.read_json("data/profiles/second/sheet_status.json")["roles"]["k-a"]["status"], "Applied")
        self.assertFalse(SB.exists("data/sheet_status.json"), "the main profile's statuses are untouched")
        self.assertEqual([h["title"] for h in SB.jf.tracker_status.history_rows()], ["k-a"],
                         "an Applied role joins this profile's application history")


class Registry(unittest.TestCase):
    def setUp(self):
        SB.reset()

    def test_registry_lists_every_profile_for_the_workbench(self):
        SB.add_profile("second", 'label = "Avery"\ncompany_list = "own"\n[tracker]\nsheet_id = "s2"\n'
                                 'workbook_node = "n2"\ninbox_name = "Second inbox"\ndashboard_url = "https://d2"\n')
        SB.add_profile("third", "one_time = true\n")
        rc, out = SB.cli("profiles", "registry")
        reg = json.loads(out)["list"]
        by = {p["name"]: p for p in reg}
        self.assertTrue(by["example"]["main"])
        self.assertEqual(by["example"]["company_list"], "main")
        self.assertEqual(by["second"], {"name": "second", "label": "Avery", "main": False, "sheet_id": "s2",
                                        "node": "n2", "sheet_url": "", "dashboard_url": "https://d2",
                                        "inbox_name": "Second inbox", "company_list": "own", "one_time": False})
        self.assertEqual(by["third"]["label"], "Third")
        self.assertTrue(by["third"]["one_time"])


if __name__ == "__main__":
    unittest.main()
