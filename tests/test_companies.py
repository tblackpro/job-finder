"""The Companies tab decides who is searched: pull, merge, failures, the
writeback a run plans, the changes queued on the workbench, feed lookup."""
import json
import unittest
from unittest import mock

from tests.sandbox import Sandbox


def setUpModule():
    global SB, C, D, I
    SB = Sandbox()
    C, D, I = SB.jf.companies, SB.jf.discover, SB.jf.inbox


def tearDownModule():
    SB.close()


TOML = ["Northwind Pay", "Brightledger", "Fernhill Bank", "Northbeam Payments", "Quillstone"]


def ab(rows, first=2):
    """readCells of Companies A:B, rows as [name, searched]."""
    return {"value": {"range": f"A{first}:B{first + len(rows) - 1}",
                      "rows": {str(first + i): r for i, r in enumerate(rows)}}}


def toml():
    return SB.jf.config.load_profile().toml_companies


def enabled():
    return {c["name"]: c.get("enabled", True) for c in SB.jf.config.load_profile().companies}


def lookup(name, ats, board, web=False):
    return {"input": [ats, board], "checked_at": "2026-12-07", "readable": "Yes",
            "note": f"Found Lever {board} from the board name", "company": {"ats": "lever", "board": board}}


def queue_changes(changes):
    SB.write_json("out/inbox.json", {"roles": [], "companies": [], "changes": changes})


class Pull(unittest.TestCase):
    def setUp(self):
        SB.reset()

    def pull(self, rows, extra=None):
        SB.write_json("out/companies_cells.json", ab(rows))
        if extra is not None:
            SB.write_json("out/companies_cells_extra.json", extra)
        with mock.patch.object(C, "discover", lookup):
            return SB.cli("companies", "pull")

    def test_sheet_decides_who_is_searched(self):
        rows = [[n, True] for n in TOML]
        rows[1][1] = False                                       # Brightledger unchecked
        rows.append(["Kestrel Labs", None])                      # a name only row: blank box counts as checked
        rc, out = self.pull(rows)
        self.assertEqual(rc, 2, "ATS and Board are needed for the row not in companies.toml")
        self.assertIn("C7:D7", out)
        rc, out = self.pull(rows, extra=[{"value": {"range": "C7:D7", "rows": {"7": ["Lever", "kestrel"]}}}])
        self.assertEqual(rc, 0, out)
        self.assertIn("Looked up Kestrel Labs: Yes", out)
        self.assertFalse(SB.exists("out/companies_cells_extra.json"), "row numbers are not reused")
        on = enabled()
        self.assertFalse(on["Brightledger"])
        self.assertTrue(on["Kestrel Labs"], "a company found from the Sheet is searched")
        self.assertTrue(on["Northwind Pay"])

    def test_deleted_rows_stop_being_searched(self):
        self.pull([[n, True] for n in TOML])
        rc, out = self.pull([[n, True] for n in TOML if n != "Fernhill Bank"])
        self.assertIn("Deleted from the tab, no longer searched: fernhill bank", out)
        self.assertFalse(enabled()["Fernhill Bank"])

    def test_short_read_keeps_the_last_snapshot(self):
        self.pull([[n, True] for n in TOML])
        rc, out = self.pull([["Northwind Pay", True]])
        self.assertEqual(rc, 1)
        self.assertIn("taken as a bad read", out)
        self.assertEqual(len(SB.read_json("data/companies_sheet.json")["rows"]), 5)

    def test_without_a_snapshot_companies_toml_stands(self):
        self.assertTrue(all(enabled().values()))


class Revision(unittest.TestCase):
    def setUp(self):
        SB.reset()
        SB.write_json("data/companies_sheet.json", {"rows": [{"row": 2, "name": "Northwind Pay", "searched": True}]})

    def test_skip_only_when_nobody_edited(self):
        self.assertIn("READ", SB.cli("companies", "check", "40")[1])
        SB.cli("companies", "revision", "--before", "40", "--after", "42", "--updates", "2")
        self.assertIn("SKIP", SB.cli("companies", "check", "42")[1])
        # Someone edited during the run: the next run must read
        SB.cli("companies", "check", "50")
        rc, out = SB.cli("companies", "revision", "--before", "51", "--after", "53", "--updates", "2")
        self.assertIn("edited during the run", out)
        self.assertIn("READ", SB.cli("companies", "check", "53")[1])


class Failures(unittest.TestCase):
    def setUp(self):
        SB.reset()
        SB.write_json("out/companies_cells.json", ab([[n, True] for n in TOML]))
        SB.cli("companies", "pull")

    def test_five_failures_in_a_row_turn_a_company_off_until_rechecked(self):
        for _ in range(4):
            self.assertEqual(C.record_failures({}, {"Fernhill Bank": "HTTP 503"}, log=lambda *a: None), [])
        self.assertEqual(C.record_failures({}, {"Fernhill Bank": "HTTP 503"}, log=lambda *a: None), ["Fernhill Bank"])
        self.assertFalse(enabled()["Fernhill Bank"])
        plan = C.plan_writeback(toml(), log=lambda *a: None)
        self.assertEqual(plan["record"]["fernhill bank"]["B"], False, "unchecked in the Sheet")
        self.assertEqual(plan["record"]["fernhill bank"]["H"], "Failing")
        self.assertIn("after 5 failed searches", plan["record"]["fernhill bank"]["I"])
        SB.cli("companies", "written")
        # The user checks the box again: searched again, count starts over
        SB.write_json("out/companies_cells.json", ab([[n, True] for n in TOML]))
        rc, out = SB.cli("companies", "pull")
        self.assertIn("Checked again after failing, searched again: Fernhill Bank", out)
        self.assertTrue(enabled()["Fernhill Bank"])

    def test_a_success_clears_the_count(self):
        C.record_failures({}, {"Fernhill Bank": "x"}, log=lambda *a: None)
        C.record_failures({"Fernhill Bank": "2026-12-07T12:00:00+00:00"}, {}, log=lambda *a: None)
        self.assertNotIn("Fernhill Bank", SB.read_json("data/source_failures.json"))

    def test_a_cloud_proxy_block_is_not_counted(self):
        block = "GET https://jobs.example.test/x: <urlopen error Tunnel connection failed: 403 Forbidden (agent proxy: no rule or network setting allows this host)>"
        lines = []
        for _ in range(6):
            self.assertEqual(C.record_failures({}, {"Fernhill Bank": block}, log=lines.append), [])
        self.assertTrue(enabled()["Fernhill Bank"])
        self.assertNotIn("Fernhill Bank", SB.read_json("data/source_failures.json"))
        self.assertIn("not counted as failures: Fernhill Bank", lines[-1])

    def test_a_count_built_from_proxy_blocks_starts_over(self):
        block = "403 Forbidden (agent proxy: no rule or network setting allows this host)"
        SB.write_json("data/source_failures.json", {"Fernhill Bank": {"count": 4, "since": "2026-12-10", "last_error": block, "last_at": "2026-12-10"}})
        C.record_failures({}, {"Fernhill Bank": block}, log=lambda *a: None)
        self.assertNotIn("Fernhill Bank", SB.read_json("data/source_failures.json"))
        # A real failure afterwards counts from one
        C.record_failures({}, {"Fernhill Bank": "HTTP 503"}, log=lambda *a: None)
        self.assertEqual(SB.read_json("data/source_failures.json")["Fernhill Bank"]["count"], 1)


class NoRoles(unittest.TestCase):
    """A searched company with no new role in idle_days is turned off like a failing one."""
    def setUp(self):
        SB.reset()
        SB.write_json("out/companies_cells.json", ab([[n, True] for n in TOML]))
        SB.cli("companies", "pull")
        self.quiet = lambda *a: None

    def run_on(self, day):
        import datetime as dt
        return C.record_idle(SB.jf.config.load_profile().companies, log=self.quiet, today=dt.date.fromisoformat(day))

    def add_role(self, company, day):
        SB.jf.store.upsert_roles([{"Date Found": day, "Run Slot": "12:00", "Company": company,
                                    "Title": "Product Lead", "Dedup Key": f"{company}|{day}"}])

    def test_turned_off_after_180_days_without_a_role_until_rechecked(self):
        self.assertEqual(self.run_on("2026-01-01"), [], "the clock starts the first time a company is seen")
        self.add_role("Northwind Pay", "2026-05-01")
        self.assertEqual(self.run_on("2026-06-29"), [], "179 days")
        off = self.run_on("2026-06-30")
        self.assertNotIn("Northwind Pay", off, "a role restarts the clock")
        self.assertIn("Fernhill Bank", off)
        self.assertFalse(enabled()["Fernhill Bank"])
        plan = C.plan_writeback(toml(), log=self.quiet)
        rec = plan["record"]["fernhill bank"]
        self.assertEqual(rec["B"], False, "unchecked in the Sheet")
        self.assertEqual(rec["H"], "Yes", "still readable, only quiet")
        self.assertTrue(rec["I"].startswith("Turned off 2026-06-30: no new roles in 180 days"), rec["I"])
        SB.cli("companies", "written")
        SB.write_json("out/companies_cells.json", ab([[n, True] for n in TOML]))
        SB.cli("companies", "pull")
        self.assertTrue(enabled()["Fernhill Bank"], "checking the box brings it back")
        self.assertNotIn("Fernhill Bank", self.run_on("2026-07-01"), "and restarts its clock")

    def test_turning_a_company_back_on_restarts_its_clock(self):
        self.run_on("2026-01-01")
        SB.write_json("out/companies_cells.json", ab([[n, n != "Brightledger"] for n in TOML]))
        SB.cli("companies", "pull")
        self.run_on("2026-06-01")
        SB.write_json("out/companies_cells.json", ab([[n, True] for n in TOML]))
        SB.cli("companies", "pull")
        self.run_on("2026-06-02")
        off = self.run_on("2026-07-01")
        self.assertNotIn("Brightledger", off, "paused, then on again June 2: a new 180 days")
        self.assertIn("Northbeam Payments", off)
        self.assertIn("Brightledger", self.run_on("2026-11-29"))

    def test_setting_changes_the_days_and_zero_turns_it_off(self):
        self.run_on("2026-01-01")
        SB.set_setting("companies", "idle_days", 30)
        self.assertIn("Fernhill Bank", self.run_on("2026-01-31"))
        SB.reset()
        SB.write_json("out/companies_cells.json", ab([[n, True] for n in TOML]))
        SB.cli("companies", "pull")
        self.run_on("2026-01-01")
        SB.set_setting("companies", "idle_days", 0)
        self.assertEqual(self.run_on("2027-01-01"), [])


class Writeback(unittest.TestCase):
    def setUp(self):
        SB.reset()
        SB.write_json("out/companies_cells.json", ab([[n, True] for n in TOML[:4]]))   # Quillstone never on the Sheet
        SB.cli("companies", "pull")

    def test_a_company_added_turned_off_stays_off_after_it_is_appended(self):
        tom = toml()
        for c in tom:
            if c["name"] == "Quillstone":
                c["enabled"] = False
        plan = C.plan_writeback(tom, log=lambda *a: None)
        self.assertIn("Quillstone", plan["appended"])
        SB.cli("companies", "written")
        row = next(r for r in SB.read_json("data/companies_sheet.json")["rows"] if r["name"] == "Quillstone")
        self.assertFalse(row["searched"], "the snapshot keeps its unchecked box")

    def test_first_writeback_fills_run_columns_and_appends_new_companies(self):
        SB.jf.store.update_source_state({"Northwind Pay": "2026-12-07T14:00:00+00:00"})
        plan = C.plan_writeback(toml(), log=lambda *a: None)
        self.assertEqual(plan["record"]["northwind pay"]["H"], "Yes")
        self.assertEqual(plan["record"]["northwind pay"]["F"], {"date": "2026-12-07"})
        self.assertEqual(plan["appended"], ["Quillstone"])
        appends = plan["updates"][-1]
        self.assertEqual(appends[0], {"kind": "insertRows", "sheet": "Companies", "besideRow": 5, "side": "below", "count": 1})
        self.assertEqual(appends[1]["rows"][0][:3], ["Quillstone", True, "Workday"])
        self.assertEqual([v["value"] for v in plan["verify"]], ["Northwind Pay", "Fernhill Bank", "Northbeam Payments"])
        SB.cli("companies", "written")
        # The appended row's Readable is restated once (it was written as part of the new row,
        # not recorded per column); after that nothing changes until something does
        again = C.plan_writeback(toml(), log=lambda *a: None)
        self.assertEqual(again["updates"], [[{"kind": "writeCells", "sheet": "Companies", "topLeft": "H6", "rows": [["Yes"]]}]])
        SB.cli("companies", "written")
        self.assertEqual(C.plan_writeback(toml(), log=lambda *a: None)["updates"], [], "settled")

    def test_last_searched_is_rewritten_only_when_a_week_old(self):
        SB.jf.store.update_source_state({"Northwind Pay": "2026-12-01T14:00:00+00:00"})
        C.plan_writeback(toml(), log=lambda *a: None)
        SB.cli("companies", "written")
        SB.jf.store.update_source_state({"Northwind Pay": "2026-12-05T14:00:00+00:00"})
        self.assertNotIn("northwind pay", C.plan_writeback(toml(), log=lambda *a: None)["record"])
        SB.jf.store.update_source_state({"Northwind Pay": "2026-12-08T14:00:00+00:00"})
        self.assertEqual(C.plan_writeback(toml(), log=lambda *a: None)["record"]["northwind pay"]["F"],
                         {"date": "2026-12-08"})

    def test_queued_changes_star_pause_and_remove(self):
        C.plan_writeback(toml(), log=lambda *a: None)
        SB.cli("companies", "written")
        queue_changes([{"name": "Brightledger", "action": "star"}, {"name": "Fernhill Bank", "action": "pause"},
                       {"name": "Northwind Pay", "action": "remove"}])
        self.assertFalse(enabled()["Fernhill Bank"])
        self.assertFalse(enabled()["Northwind Pay"])
        plan = C.plan_writeback(toml(), log=lambda *a: None)
        flat = [e for u in plan["updates"] for e in u]
        self.assertIn({"kind": "writeCells", "sheet": "Companies", "topLeft": "J3", "rows": [[True]]}, flat)
        self.assertIn({"kind": "writeCells", "sheet": "Companies", "topLeft": "B4", "rows": [[False]]}, flat)
        self.assertEqual(plan["updates"][-1], [{"kind": "deleteRows", "sheet": "Companies", "rows": "2"}],
                         "removals go last, in their own update")
        SB.cli("companies", "written")
        rows = {r["name"]: r for r in SB.read_json("data/companies_sheet.json")["rows"]}
        self.assertNotIn("Northwind Pay", rows)
        self.assertEqual(rows["Brightledger"]["row"], 2, "rows below a removed one move up")
        self.assertFalse(rows["Fernhill Bank"]["searched"])

    def test_queued_company_is_added_as_a_row_to_look_up(self):
        SB.write_json("out/inbox.json", {"roles": [], "companies": [{"name": "Kestrel Labs",
                                                                      "link": "https://jobs.example.com/kestrel"}], "changes": []})
        plan = C.plan_writeback(toml(), log=lambda *a: None)
        rows = plan["updates"][-1][1]["rows"]
        kestrel = next(r for r in rows if r[0] == "Kestrel Labs")
        self.assertEqual((kestrel[3], kestrel[7]), ("https://jobs.example.com/kestrel", "Checking"))

    def test_a_second_name_for_a_searched_board_is_not_searched_again(self):
        # "Northwind" was queued on the workbench; its lookup found Northwind Pay's own board
        board = next(c for c in toml() if c["name"] == "Northwind Pay")
        SB.write_json("out/companies_cells.json", ab([[n, True] for n in TOML[:4]] + [["Northwind", None]]))
        found = {"northwind": {"input": [None, None], "checked_at": "2026-12-09", "readable": "Yes",
                               "company": {k: board[k] for k in ("ats", "board", "host", "site") if board.get(k)}}}
        SB.write_json("data/companies_found.json", found)
        SB.write_json("out/companies_cells_extra.json", [{"value": {"range": "C6:D6", "rows": {"6": [None, None]}}}])
        with mock.patch.object(C, "discover", lambda *a, **k: None):
            rc, out = SB.cli("companies", "pull")
        self.assertEqual(rc, 0, out)
        on = enabled()
        self.assertTrue(on["Northwind Pay"], "the companies.toml row keeps the board")
        self.assertFalse(on["Northwind"], "the same board is not searched twice")
        dup = next(c for c in SB.jf.config.load_profile().companies if c["name"] == "Northwind")
        self.assertEqual(dup["duplicate_of"], "Northwind Pay")
        plan = C.plan_writeback(toml(), log=lambda *a: None)
        self.assertEqual(plan["record"]["northwind"]["I"],
                         "Same job board as Northwind Pay, so not searched again. Remove this row")
        self.assertNotIn("B", plan["record"]["northwind"], "Searched is the user's box; it is left alone")

    def test_long_runs_of_one_value_are_copied_not_rewritten(self):
        edits = C._block_edits("H", 2, ["Yes"] * 40)
        self.assertEqual(edits[0], {"kind": "writeCells", "sheet": "Companies", "topLeft": "H2", "rows": [["Yes"]]})
        self.assertTrue(all(e["kind"] == "copyCells" for e in edits[1:]))
        self.assertLess(len(edits), 8)
        filled = {2}
        for e in edits[1:]:
            a, _, b = e["range"].partition(":")
            n = int(b[1:]) - int(a[1:]) + 1 if b else 1
            start = int(e["toTopLeft"][1:])
            self.assertTrue(all(r in filled for r in range(int(a[1:]), int(a[1:]) + n)))
            filled |= set(range(start, start + n))
        self.assertEqual(filled, set(range(2, 42)))


class Discover(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(D, "_verify", lambda co, name: True)
        p.start()
        self.addCleanup(p.stop)

    def test_links_board_names_and_unsupported_systems(self):
        r = D.discover("Northwind Pay", None, "https://boards.greenhouse.io/northwind")
        self.assertEqual((r["readable"], r["company"]), ("Yes", {"ats": "greenhouse", "board": "northwind"}))
        r = D.discover("Kestrel Labs", "Lever", "kestrel")
        self.assertEqual((r["readable"], r["company"]["board"]), ("Yes", "kestrel"))
        with mock.patch.object(D, "probe_name", lambda name: None):
            r = D.discover("Cobalt Systems", None, "https://cobalt.example.com/careers")
            self.assertEqual(r["readable"], "Checking", "careers pages are scanned from the home PC")
            r = D.discover("Cobalt Systems", None, None)
            self.assertEqual(r["readable"], "No")
            self.assertIn("No feed found from the name", r["note"])


class InboxParsing(unittest.TestCase):
    def setUp(self):
        SB.reset()

    def pull(self, box, wrap=True):
        text = ("<<<JOBFINDER_INBOX\n" + json.dumps(box) + "\nJOBFINDER_INBOX>>>") if wrap else json.dumps(box)
        lines = []
        rc = I.pull(text, log=lines.append)
        return rc, lines[-1] if lines else "", SB.read_json("out/inbox.json") if rc == 0 else None

    def test_incomplete_and_misread_roles_are_skipped(self):
        good = {"company": "Sparrow Commerce", "title": "Director", "recommendation": "apply", "cold": 6}
        rc, msg, data = self.pull({"roles": [
            good, dict(good),                                         # sent twice
            dict(good, company="Not stated"), dict(good, company="Director"),
            dict(good, recommendation="maybe"), dict(good, cold=None), "junk"]})
        self.assertEqual(len(data["roles"]), 1)
        self.assertIn("5 entries skipped", msg)

    def test_company_links_must_be_https_and_last_change_wins(self):
        rc, msg, data = self.pull({"companies": [{"name": "Kestrel", "link": "http://x.example.com"},
                                                 {"name": "kestrel"}, "Unknown", {"name": "Bluestem", "link": "https://b.example.com"}],
                                   "changes": [{"name": "Quillstone", "action": "pause"},
                                               {"name": "Quillstone", "action": "resume"},
                                               {"name": "Quillstone", "action": "star"},
                                               {"name": "Quillstone", "action": "explode"}]})
        self.assertEqual(data["companies"], ["Kestrel", {"name": "Bluestem", "link": "https://b.example.com"}])
        self.assertEqual(data["changes"], [{"name": "Quillstone", "action": "resume"},
                                           {"name": "Quillstone", "action": "star"}])

    def test_bad_json_is_skipped_not_fatal(self):
        lines = []
        self.assertEqual(I.pull("<<<JOBFINDER_INBOX\n{nope\nJOBFINDER_INBOX>>>", log=lines.append), 1)
        self.assertIn("could not be read", lines[0])
        self.assertEqual(I.pull("<<<JOBFINDER_INBOX\n\nJOBFINDER_INBOX>>>", log=lines.append), 0)


if __name__ == "__main__":
    unittest.main()
