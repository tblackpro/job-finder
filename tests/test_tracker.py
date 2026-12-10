"""The tracker Sheet's Roles tab: Status read back, unread roles marked Ignored,
old finished roles moved to the Roles Archive tab, and the rows a run sends."""
import datetime as dt
import json
import unittest

from tests.sandbox import Sandbox


def setUpModule():
    global SB, T, A, ST
    SB = Sandbox()
    T, A, ST = SB.jf.tracker_status, SB.jf.archive, SB.jf.store


def tearDownModule():
    SB.close()


def role(key, days_ago, company="Northwind Pay", title=None, slot="07:00"):
    when = SB.jf.pipeline.now_local() - dt.timedelta(days=days_ago)
    return {"Dedup Key": key, "Company": company, "Title": title or key, "Date Found": when.date().isoformat(),
            "Run Slot": slot, "Status": "New"}


def cells(col, first, values):
    """A readCells answer for one column, as the session saves it."""
    return {"value": {"range": f"{col}{first}:{col}{first + len(values) - 1}",
                      "rows": {str(first + i): [v] for i, v in enumerate(values)}}}


class RunSlot(unittest.TestCase):
    def test_run_now_label_keeps_the_time(self):
        P = SB.jf.pipeline
        t = dt.datetime(2026, 12, 8, 18, 12, tzinfo=P.LOCAL_TZ)
        self.assertEqual(P.run_slot(t), "18:00")
        self.assertEqual(P.run_slot(t, "Run now"), "Run now 18:12")
        self.assertEqual(T.found_at({"found": "2026-12-08", "slot": "Run now 18:12"}), t)
        self.assertEqual(T.found_at({"found": "2026-12-08", "slot": "07:00"}).hour, 7)


class Statuses(unittest.TestCase):
    def setUp(self):
        SB.reset()
        # Newest first, as the Sheet holds them (rows 2 to 5); one role is a month old
        ST.upsert_roles([role("k-today", 0), role("k-applied", 2, "Brightledger", "Director of Product"),
                         role("k-stale", 4), role("k-passed", 6, "Fernhill Bank", "Head of Product"),
                         role("k-old", 30)])

    def read(self, statuses, keys):
        return [cells("A", 2, statuses), cells("V", 2, keys)]

    def test_range_covers_the_last_10_days(self):
        rc, out = SB.cli("statuses", "range")
        self.assertIn("Read Roles A2:A5 and V2:V5 (4 roles found in the last 10 days; no row order saved yet", out)

    def test_after_one_full_read_only_status_and_a_few_keys_are_read(self):
        SB.cli("statuses", "range")
        SB.write_json("out/roles_status_cells.json",
                      self.read(["New", "Applied", "New", "Passed"], ["k-today", "k-applied", "k-stale", "k-passed"]))
        self.assertEqual(SB.cli("statuses", "pull")[0], 0)
        self.assertEqual(SB.read_json("data/sheet_status.json")["order"], ["k-today", "k-applied", "k-stale", "k-passed"])
        self.assertEqual(SB.jf.sheet._row_of("k-stale"), {"row": 4}, "a score update knows its row")
        self.assertEqual(SB.jf.sheet._row_of("k-unknown"), {})
        # The run adds a role at the top; record notes it
        ST.upsert_roles([role("k-new", 0)])
        T.note_inserted(["k-new"])
        rc, out = SB.cli("statuses", "range")
        self.assertIn("Read Roles A2:A6 (5 roles found in the last 10 days), then run pull", out)
        # Status only: k-applied became Interviewing, k-stale is Ignored as written last time
        a = cells("A", 2, ["New", "New", "Interviewing", "Ignored", "Passed"])
        SB.write_json("out/roles_status_cells.json", [a])
        rc, out = SB.cli("statuses", "pull")
        self.assertEqual(rc, 2, out)
        self.assertIn("Dedup Keys needed for 3 rows", out)       # rows 2, 4 (changed) and 6, the samples
        self.assertEqual(SB.read_json("out/status_keys.json")["ranges"], ["V2:V6"])
        keys = ["k-new", "k-today", "k-applied", "k-stale", "k-passed"]
        SB.write_json("out/roles_status_cells.json", [a, cells("V", 2, keys)])
        rc, out = SB.cli("statuses", "pull")
        self.assertEqual(rc, 0, out)
        snap = SB.read_json("data/sheet_status.json")
        self.assertEqual(snap["roles"]["k-applied"]["status"], "Interviewing")
        self.assertEqual(snap["order"], keys)
        self.assertEqual(snap["pending"], [])
        self.assertFalse(SB.exists("out/status_writeback.json"))

    def test_only_the_needed_keys_when_nothing_changed(self):
        SB.cli("statuses", "range")
        keys = ["k-today", "k-applied", "k-stale", "k-passed"]
        SB.write_json("out/roles_status_cells.json", self.read(["New", "Applied", "New", "Passed"], keys))
        SB.cli("statuses", "pull")
        SB.cli("statuses", "range")
        a = cells("A", 2, ["New", "Applied", "Ignored", "Passed"])
        samples = [cells("V", 2, ["k-today"]), cells("V", 4, ["k-stale"]), cells("V", 5, ["k-passed"])]
        SB.write_json("out/roles_status_cells.json", [a] + samples)
        rc, out = SB.cli("statuses", "pull")
        self.assertEqual(rc, 0, out)
        self.assertIn("3 Dedup Keys read", out)

    def test_a_sorted_tab_asks_for_every_key_once(self):
        SB.cli("statuses", "range")
        keys = ["k-today", "k-applied", "k-stale", "k-passed"]
        SB.write_json("out/roles_status_cells.json", self.read(["New", "Applied", "New", "Passed"], keys))
        SB.cli("statuses", "pull")
        SB.cli("statuses", "range")
        a = cells("A", 2, ["Passed", "Applied", "Ignored", "New"])   # the user sorted it the other way up
        SB.write_json("out/roles_status_cells.json", [a, cells("V", 2, ["k-passed"]), cells("V", 4, ["k-stale"]),
                                                      cells("V", 5, ["k-today"])])
        rc, out = SB.cli("statuses", "pull")
        self.assertEqual(rc, 2, out)
        self.assertIn("every key is needed once", out)
        self.assertEqual(SB.read_json("out/status_keys.json")["ranges"], ["V2:V5"])
        SB.write_json("out/roles_status_cells.json", [a, cells("V", 2, ["k-passed", "k-applied", "k-stale", "k-today"])])
        rc, out = SB.cli("statuses", "pull")
        self.assertEqual(rc, 0, out)
        self.assertEqual(SB.read_json("data/sheet_status.json")["order"], ["k-passed", "k-applied", "k-stale", "k-today"])

    def test_a_read_saved_to_a_file_is_used_as_it_is(self):
        SB.cli("statuses", "range")
        big = SB.root / "saved_read.txt"
        a = cells("A", 2, ["New", "Applied", "New", "Passed"])
        big.write_text(json.dumps([{"type": "text", "text": "<artifact-content-authored-by-others/> " + json.dumps(a)}]),
                       encoding="utf-8")
        SB.write_json("out/roles_status_cells.json",
                      [{"saved": str(big)}, cells("V", 2, ["k-today", "k-applied", "k-stale", "k-passed"])])
        rc, out = SB.cli("statuses", "pull")
        self.assertEqual(rc, 0, out)
        self.assertEqual(SB.read_json("data/sheet_status.json")["roles"]["k-applied"]["status"], "Applied")

    def test_key_ranges_join_rows_close_together(self):
        self.assertEqual(T.key_ranges([2, 5, 40, 41, 100]), ["V2:V5", "V40:V41", "V100"])

    def test_keys_are_read_in_parts(self):
        T = SB.jf.tracker_status
        self.assertEqual(T.key_parts(2, 761), ["V2:V301", "V302:V601", "V602:V761"])
        self.assertEqual(T.key_parts(2, 301), ["V2:V301"])
        # pull joins the parts back together
        SB.cli("statuses", "range")
        keys = ["k-today", "k-applied", "k-stale", "k-passed"]
        SB.write_json("out/roles_status_cells.json",
                      [cells("A", 2, ["New", "Applied", "New", "Passed"]), cells("V", 2, keys[:2]), cells("V", 4, keys[2:])])
        rc, out = SB.cli("statuses", "pull")
        self.assertEqual(rc, 0, out)
        self.assertEqual(SB.read_json("data/sheet_status.json")["roles"]["k-passed"]["status"], "Passed")

    def test_pull_keeps_statuses_and_marks_unread_roles_ignored(self):
        SB.cli("statuses", "range")
        SB.write_json("out/roles_status_cells.json",
                      self.read(["New", "Applied", "New", "Passed"], ["k-today", "k-applied", "k-stale", "k-passed"]))
        rc, out = SB.cli("statuses", "pull")
        self.assertEqual(rc, 0, out)
        snap = SB.read_json("data/sheet_status.json")["roles"]
        self.assertEqual({k: v["status"] for k, v in snap.items()},
                         {"k-today": "New", "k-applied": "Applied", "k-stale": "Ignored", "k-passed": "Passed"})
        wb = SB.read_json("out/status_writeback.json")
        self.assertEqual(wb["edits"], [{"kind": "writeCells", "sheet": "Roles", "topLeft": "A4", "rows": [["Ignored"]]}])
        self.assertEqual(wb["verify"], [{"cell": "V4", "value": "k-stale"}])
        hist = {(h["company"], h["status"]) for h in T.history_rows()}
        self.assertEqual(hist, {("Brightledger", "applied"), ("Fernhill Bank", "passed")})
        # Worked roles join the history the filters check, so reposts are skipped
        prof = SB.jf.config.load_profile()
        self.assertTrue(any(h["company"] == "Brightledger" for h in prof.history))

    def test_once_a_day_the_whole_status_column_is_read(self):
        keys = ["k-today", "k-applied", "k-stale", "k-passed", "k-old"]
        SB.write_json("data/sheet_status.json", {"order": keys, "roles": {}, "full_read_on": "2000-01-01"})
        rc, out = SB.cli("statuses", "range")
        self.assertIn("Read Roles A2:A6 (every role's Status, as once a day", out)
        # The month old role went to Interviewing: its key is asked for, as any changed row's
        SB.write_json("out/roles_status_cells.json",
                      [cells("A", 2, ["New", "Applied", "New", "Passed", "Interviewing"]), cells("V", 2, keys)])
        self.assertEqual(SB.cli("statuses", "pull")[0], 0)
        snap = SB.read_json("data/sheet_status.json")
        self.assertEqual(snap["roles"]["k-old"]["status"], "Interviewing")
        self.assertEqual(snap["full_read_on"], SB.jf.pipeline.now_local().date().isoformat())
        rc, out = SB.cli("statuses", "range")
        self.assertIn("Read Roles A2:A5 (4 roles found in the last 10 days)", out, "the rest of the day, recent rows only")

    def test_status_history_keeps_every_stage_a_role_reached(self):
        """A role interviewed and then rejected still counts as interviewed."""
        P = SB.jf.pipeline
        keys = ["k-today", "k-applied", "k-stale", "k-passed"]
        days = [P.now_local() + dt.timedelta(days=d) for d in (0, 1, 2)]
        for day, st in zip(days, ["Applied", "Interviewing", "Rejected"]):
            T.plan_range(now=day, log=lambda *_: None)
            raw = [cells("A", 2, ["New", st, "Ignored", "Passed"]), cells("V", 2, keys)]
            self.assertEqual(T.pull(raw, now=day, log=lambda *_: None), 0)
        seen = SB.read_json("data/sheet_status.json")["roles"]["k-applied"]["seen"]
        self.assertEqual(seen, {"Applied": days[0].date().isoformat(), "Interviewing": days[1].date().isoformat(),
                                "Rejected": days[2].date().isoformat()})
        rc, out = SB.cli("statuses", "history")
        self.assertEqual(rc, 0, out)
        plan = SB.read_json("out/status_history.json")
        self.assertEqual(plan["rows"], 2)                       # k-applied and k-passed; New and Ignored are not stages
        first = plan["updates"][0]
        self.assertEqual(first[0]["rows"], [T.HISTORY_HEADER])
        body = first[1]["rows"]
        row = next(r for r in body if r[0] == "'k-applied")
        self.assertEqual(row[1:3], ["'Brightledger", "'Director of Product"])
        self.assertEqual(row[4:], [None, days[0].date().isoformat(), days[1].date().isoformat(), None,
                                   days[2].date().isoformat(), None])
        self.assertEqual(plan["setup_if_missing"][0], {"kind": "addSheet", "name": "Status History"})
        self.assertEqual(SB.cli("statuses", "history-written")[0], 0)
        rc, out = SB.cli("statuses", "history")
        self.assertIn("no change", out)
        self.assertFalse(SB.exists("out/status_history.json"))
        # A role that leaves the history (its row is gone) has its old row cleared
        snap = SB.read_json("data/sheet_status.json")
        del snap["roles"]["k-passed"]
        SB.write_json("data/sheet_status.json", snap)
        SB.cli("statuses", "history")
        plan = SB.read_json("out/status_history.json")
        self.assertEqual(plan["updates"][-1], [{"kind": "writeCells", "sheet": "Status History", "topLeft": "A3",
                                                "rows": [[None] * 10]}])

    def test_written_keeps_the_companies_skip_when_it_was_the_only_edit(self):
        SB.write_json("data/companies_sheet.json", {"rows": [{"row": 2, "name": "X", "searched": True}],
                                                    "read_revision": 10})
        SB.write_json("out/roles_status_cells.json",
                      self.read(["New", "New", "New", "New"], ["k-today", "k-applied", "k-stale", "k-passed"]))
        SB.cli("statuses", "pull")
        rc, out = SB.cli("statuses", "written", "--before", "10", "--after", "11")
        self.assertIn("Marked 2 roles Ignored", out)
        self.assertEqual(SB.read_json("data/companies_sheet.json")["read_revision"], 11)
        self.assertFalse(SB.exists("out/status_writeback.json"))

    def test_short_or_empty_read_is_refused(self):
        SB.cli("statuses", "range")
        SB.write_json("out/roles_status_cells.json", self.read(["New"], ["k-today"]))
        rc, out = SB.cli("statuses", "pull")
        self.assertEqual(rc, 1)
        self.assertIn("taken as a bad read", out)
        SB.write_json("out/roles_status_cells.json", [{"value": {"range": None}}])
        self.assertEqual(SB.cli("statuses", "pull")[0], 1)
        self.assertFalse(SB.exists("data/sheet_status.json"))


class Archive(unittest.TestCase):
    def setUp(self):
        SB.reset()
        ST.upsert_roles([role("k-new", 1), role("k-recent-ignored", 5), role("k-old-applying", 35),
                         role("k-old-passed", 40), role("k-old-ignored", 45)])
        self.raw = [cells("A", 2, ["New", "Ignored", "Applying", "Passed", "Ignored"]),
                    cells("V", 2, ["k-new", "k-recent-ignored", "k-old-applying", "k-old-passed", "k-old-ignored"])]

    def test_check_plan_written(self):
        rc, out = SB.cli("archive", "check")
        self.assertTrue(out.startswith("READ"), out)
        SB.write_json("out/archive_cells.json", self.raw)
        rc, out = SB.cli("archive", "plan")
        self.assertIn("2 roles to move (Ignored 1, Passed 1", out)
        plan = SB.read_json("out/archive_plan.json")
        self.assertEqual(plan["keys"], ["k-old-passed", "k-old-ignored"])
        self.assertEqual(plan["edits"], [
            {"kind": "insertRows", "sheet": "Roles Archive", "besideRow": 2, "side": "above", "count": 2},
            {"kind": "copyCells", "sheet": "Roles", "range": "A5:V6", "toSheet": "Roles Archive", "toTopLeft": "A2"},
            {"kind": "deleteRows", "sheet": "Roles", "rows": "5:6"},
        ])
        self.assertIn({"cell": "A5", "value": "Passed"}, plan["verify"])
        self.assertEqual(plan["setup_if_missing"][0], {"kind": "addSheet", "name": "Roles Archive"})
        rc, out = SB.cli("archive", "written")
        self.assertIn("Moved 2 roles", out)
        snap = SB.read_json("data/sheet_status.json")["roles"]
        self.assertTrue(snap["k-old-passed"]["archived"])
        self.assertEqual(snap["k-old-passed"]["status"], "Passed", "archived roles still count as worked")
        rc, out = SB.cli("archive", "check")
        self.assertIn("SKIP: the Roles Archive check already ran today", out)

    def test_rows_split_by_a_kept_role_are_deleted_bottom_up(self):
        raw = [cells("A", 2, ["New", "Passed", "Applying", "Ignored"]),
               cells("V", 2, ["k-new", "k-old-passed", "k-old-applying", "k-old-ignored"])]
        SB.write_json("out/archive_cells.json", raw)
        SB.cli("archive", "plan")
        edits = SB.read_json("out/archive_plan.json")["edits"]
        self.assertEqual([e["rows"] for e in edits if e["kind"] == "deleteRows"], ["5", "3"])
        self.assertEqual([e["toTopLeft"] for e in edits if e["kind"] == "copyCells"], ["A2", "A3"])

    def save_order(self, keys):
        snap = SB.read_json("data/sheet_status.json") if SB.exists("data/sheet_status.json") else {}
        snap.update(order=keys, pending=[])
        SB.write_json("data/sheet_status.json", snap)

    def test_with_a_saved_order_only_the_bottom_is_read(self):
        self.save_order(["k-new", "k-recent-ignored", "k-old-applying", "k-old-passed", "k-old-ignored"])
        rc, out = SB.cli("archive", "check")
        self.assertIn("READ: readCells Roles A4:A6 and V4:V6", out)
        SB.write_json("out/archive_cells.json", [cells("A", 4, ["Applying", "Passed", "Ignored"]),
                                                  cells("V", 4, ["k-old-applying", "k-old-passed", "k-old-ignored"])])
        rc, out = SB.cli("archive", "plan")
        self.assertEqual(rc, 0, out)
        self.assertEqual(SB.read_json("out/archive_plan.json")["keys"], ["k-old-passed", "k-old-ignored"])
        SB.cli("archive", "written")
        self.assertEqual(SB.read_json("data/sheet_status.json")["order"], ["k-new", "k-recent-ignored", "k-old-applying"])

    def test_a_sorted_tab_reads_every_row_once(self):
        self.save_order(["k-new", "k-recent-ignored", "k-old-applying", "k-old-passed", "k-old-ignored"])
        SB.cli("archive", "check")
        SB.write_json("out/archive_cells.json", [cells("A", 4, ["Ignored", "Passed", "Applying"]),
                                                  cells("V", 4, ["k-old-ignored", "k-old-passed", "k-old-applying"])])
        rc, out = SB.cli("archive", "plan")
        self.assertEqual(rc, 2, out)
        self.assertIn("so every row once", out)
        self.assertFalse(SB.exists("out/archive_plan.json"))
        SB.write_json("out/archive_cells.json", self.raw)
        rc, out = SB.cli("archive", "plan")
        self.assertEqual(rc, 0, out)
        self.assertEqual(SB.read_json("data/sheet_status.json")["order"][0], "k-new")

    def test_nothing_old_skips_and_bad_read_is_refused(self):
        SB.reset()
        ST.upsert_roles([role("k-new", 1)])
        rc, out = SB.cli("archive", "check")
        self.assertIn("SKIP: no role on the Roles tab was found more than 30 days ago", out)
        SB.reset()
        ST.upsert_roles([role(f"k{i}", 40) for i in range(10)])
        SB.write_json("out/archive_cells.json", [cells("A", 2, ["Passed"]), cells("V", 2, ["k0"])])
        rc, out = SB.cli("archive", "plan")
        self.assertEqual(rc, 1)
        self.assertIn("taken as a bad read, nothing archived", out)


class SheetRows(unittest.TestCase):
    def test_posting_cell_cut_and_kept_as_text(self):
        S = SB.jf.sheet
        long = ("Para one about the role.\n\n\n\n" + "Responsibilities. " * 400)
        cell = S.posting_cell(long, 2000)
        self.assertLessEqual(len(cell), 2100)
        self.assertTrue(cell.endswith("[cut to fit the tracker]"))
        self.assertNotIn("\n\n\n", cell)
        self.assertEqual(S.posting_cell("=SUM(A1) is not a formula here")[0], "'")
        self.assertEqual(S.posting_cell("401(k) match")[0], "'")
        self.assertIsNone(S.posting_cell("  "))

    def test_posting_budget_per_run(self):
        S = SB.jf.sheet
        added = [{"Dedup Key": f"k{i}", "Company": "C", "Title": "T"} for i in range(100)]
        S.write_sheet_rows(added, {}, [], {f"k{i}": "x" * 9000 for i in range(100)})
        rows = SB.read_json("out/sheet_rows.json")["roles"]
        total = sum(len(r[22]) for r in rows)
        self.assertLess(total, S.POSTING_BUDGET + 100 * 40, "one Sheet update stays small")
        self.assertTrue(all(len(r[22]) >= S.POSTING_MIN for r in rows))

    def test_skip_roles_keep_no_posting_text(self):
        S = SB.jf.sheet
        added = [{"Dedup Key": "a", "Recommendation": "skip"}, {"Dedup Key": "b", "Recommendation": "referral_only"}]
        S.write_sheet_rows(added, {}, [], {"a": "Text A", "b": "Text B"})
        rows = SB.read_json("out/sheet_rows.json")["roles"]
        self.assertEqual([r[22] for r in rows], [None, "Text B"])

    def test_role_row_order_and_types(self):
        S = SB.jf.sheet
        row = S.role_row({"Company": "Northwind Pay", "Title": "Director", "Overall Score": "8.6", "Cold Score": "6.8",
                          "Recommendation": "apply_with_conditions", "Run Slot": "07:00", "Dedup Key": "k"})
        self.assertEqual(row[:7], ["New", "Northwind Pay", "Director", 8.6, 6.8, None, "Apply with conditions"])
        self.assertEqual(row[15], "'07:00")
        self.assertEqual(row[-1], "k")
        self.assertEqual(len(S.SHEET_ROLE_COLUMNS), 22)
        run = S.run_row({"Run At": "2026-12-07T19:10:00+00:00", "Added": "3"})
        self.assertEqual(run[0], "2026-12-07T12:10:00", "local wall clock, no zone")
        self.assertEqual(run[9], 3.0)


if __name__ == "__main__":
    unittest.main()
