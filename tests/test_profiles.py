"""Profiles kept apart (Backlog 1a): a second job seeker's run writes only its
own folders, never the main profile's files or the shared company records,
and never borrows the main profile's tracker or inbox."""
import json
import unittest

from tests.sandbox import Sandbox


def setUpModule():
    global SB
    SB = Sandbox()


def tearDownModule():
    SB.close()


SECOND_SETTINGS = """[tracker]
sheet_id = "sheet-for-second"
inbox_name = "Second inbox"
"""


def feeds():
    """One role both profiles keep, one only the main (product, example) profile
    keeps, one only the second (customer success, fixture) profile keeps."""
    p = SB.posting
    return {
        "Northwind Pay": [p("Northwind Pay", "Director of Customer Success", lo=180000, hi=220000),
                          p("Northwind Pay", "Director of Product, Money Movement", lo=200000, hi=240000)],
        "Brightledger": [p("Brightledger", "Senior Manager, Implementation", lo=140000, hi=160000, source="ashby")],
    }


MAIN_TITLES = ["Director of Customer Success", "Director of Product, Money Movement"]
SECOND_TITLES = ["Director of Customer Success", "Senior Manager, Implementation"]


def run(profile=None):
    """fetch, score every candidate, merge and record, for one profile."""
    SB.use_profile(profile)
    out_dir = SB.jf.config.OUT
    with SB.feeds(feeds()):
        rc, out = SB.cli("fetch")
    assert rc == 0, out
    cands = json.loads((out_dir / "candidates.json").read_text(encoding="utf-8"))["candidates"]
    (out_dir / "evals").mkdir(parents=True, exist_ok=True)
    (out_dir / "evals" / "batch_1.json").write_text(
        json.dumps([SB.evaluation(c["dedup_key"]) for c in cands]), encoding="utf-8")
    rc, out = SB.cli("merge")
    assert rc == 0, out
    rc, out = SB.cli("record")
    assert rc == 0, out
    return cands, out


def files(folder):
    return sorted(p.relative_to(SB.root).as_posix() for p in folder.rglob("*") if p.is_file())


class ProfilesKeptApart(unittest.TestCase):
    def setUp(self):
        SB.reset()
        SB.add_profile("second", SECOND_SETTINGS)

    def test_first_scan_of_a_new_profile_looks_back_7_days(self):
        p = SB.posting
        older = {"Northwind Pay": [p("Northwind Pay", "Director of Customer Success", lo=180000, hi=220000),
                                   p("Northwind Pay", "Director of Implementation", days_ago=20, lo=180000, hi=220000)]}
        SB.use_profile("second")
        with SB.feeds(older):
            rc, out = SB.cli("fetch")
        self.assertIn("First scan for profile second", out)
        titles = [c["title"] for c in SB.read_json("out/profiles/second/candidates.json")["candidates"]]
        self.assertEqual(titles, ["Director of Customer Success"], "the 20 day old role is outside 7 days")
        SB.use_profile(None)
        with SB.feeds(older):
            rc, out = SB.cli("fetch")
        self.assertNotIn("First scan", out, "the main profile keeps its first search rules")

    def test_second_profile_writes_only_its_own_folders(self):
        cands, out = run("second")
        self.assertEqual(sorted(c["title"] for c in cands), SECOND_TITLES, "its own filters")
        self.assertIn("data/profiles/second/roles.csv", out)
        self.assertIn("out/profiles/second/sheet_rows.json", out)
        written = files(SB.data) + files(SB.out)
        self.assertTrue(written)
        stray = [f for f in written if not f.startswith(("data/profiles/second/", "out/profiles/second/"))]
        self.assertEqual(stray, [], "a second profile's run touched files outside its folders")

    def test_main_profile_is_unchanged_and_searches_on_its_own(self):
        run("second")
        cands, out = run(None)
        self.assertEqual(sorted(c["title"] for c in cands), MAIN_TITLES,
                         "the main filters, and the role both keep is still new to the main profile")
        self.assertIn("Recorded 2 evaluated roles (2 new) to data/roles.csv", out)
        self.assertTrue((SB.data / "roles.csv").exists())
        self.assertEqual(len(SB.jf.store.read_roles()), 2)
        SB.use_profile("second")
        self.assertEqual(len(SB.jf.store.read_roles()), 2)
        cands, out = run("second")
        self.assertEqual(cands, [], "the second profile remembers its own roles")

    def test_companies_come_from_the_main_profile(self):
        SB.use_profile("second")
        names = {c["name"] for c in SB.jf.config.load_profile().companies}
        self.assertIn("Northwind Pay", names)
        self.assertFalse((SB.root / "profiles" / "second" / "companies.toml").exists())

    def test_tracker_and_inbox_are_never_borrowed(self):
        SB.set_setting("tracker", "inbox_name", "Main inbox")
        SB.use_profile("second")
        self.assertEqual(SB.jf.config.load_settings()["tracker"]["inbox_name"], "Second inbox")
        self.assertEqual(SB.jf.config.load_settings()["evaluator"]["mode"], "plan", "other sections are shared")
        (SB.root / "profiles" / "second" / "settings.toml").unlink()
        self.assertEqual(SB.jf.config.load_settings()["tracker"], {}, "no tracker of its own: none at all")
        SB.use_profile(None)
        self.assertEqual(SB.jf.config.load_settings()["tracker"]["inbox_name"], "Main inbox")

    def test_company_and_workday_commands_belong_to_the_main_profile(self):
        SB.use_profile("second")
        for args in (("companies", "writeback"), ("companies", "pull"), ("workday",)):
            rc, out = SB.cli(*args)
            self.assertEqual(rc, 2, args)
            self.assertIn("to the main profile", out)
        rc, out = SB.cli("companies", "preview")
        self.assertNotEqual(rc, 2, "preview only reads")

    def test_record_leaves_company_records_alone(self):
        run("second")
        for f in ("source_failures.json", "company_activity.json", "companies_sheet.json"):
            self.assertFalse((SB.data / f).exists(), f)
        self.assertFalse((SB.out / "companies_writeback.json").exists())

    def test_profile_flag_must_match_the_process(self):
        SB.use_profile(None)
        rc, out = SB.cli("--profile", "second", "status")
        self.assertEqual(rc, 2)
        self.assertIn("must come before the command", out)
        SB.use_profile("second")
        rc, out = SB.cli("--profile", "second", "status")
        self.assertEqual(rc, 0, out)

    def test_batch_count_names_the_profile_paths(self):
        SB.use_profile("second")
        with SB.feeds(feeds()):
            SB.cli("fetch")
        rc, out = SB.cli("batch", "0")
        self.assertIn("out/profiles/second/evaluator_context.md", out)
        self.assertIn("--profile second batch K", out)
        self.assertIn("out/profiles/second/evals/batch_K.json", out)

    def test_list_profiles_and_flags(self):
        SB.add_profile("third", "enabled = false\n")
        SB.add_profile("fourth", "one_time = true\n")
        got = {p["name"]: p for p in SB.jf.config.list_profiles()}
        self.assertTrue(got["example"]["main"])
        self.assertEqual(got["example"]["data"], "data")
        self.assertEqual(got["second"]["data"], "data/profiles/second")
        self.assertTrue(got["second"]["enabled"])
        self.assertFalse(got["third"]["enabled"])
        self.assertTrue(got["fourth"]["one_time"])
        rc, out = SB.cli("status")
        self.assertIn("third            disabled", out)
        self.assertIn("fourth           one time", out)

    def test_bad_profile_names_are_refused(self):
        for bad in ("../main", "Second", "a b"):
            with self.assertRaises(SystemExit):
                SB.use_profile(bad)
        SB.use_profile(None)


class ManageProfiles(unittest.TestCase):
    """Backlog 1d and 1h: disable, enable, keep local, remove."""
    def setUp(self):
        SB.reset()
        SB.add_profile("second", SECOND_SETTINGS)

    def state(self, name):
        return {p["name"]: p for p in SB.jf.config.list_profiles()}[name]

    def test_disable_and_enable_keep_everything(self):
        settings = SB.root / "profiles" / "second" / "settings.toml"
        rc, out = SB.cli("profiles", "disable", "second")
        self.assertEqual(rc, 0, out)
        self.assertFalse(self.state("second")["enabled"])
        self.assertIn('sheet_id = "sheet-for-second"', settings.read_text(encoding="utf-8"), "the tracker stays")
        self.assertEqual(SB.jf.config.load_settings("second")["tracker"]["sheet_id"], "sheet-for-second")
        rc, out = SB.cli("profiles", "enable", "second")
        self.assertTrue(self.state("second")["enabled"])
        self.assertEqual(settings.read_text(encoding="utf-8").count("enabled ="), 1)

    def test_add_makes_a_profile_from_the_template(self):
        import shutil
        from tests.sandbox import REPO
        tmpl = SB.root / "profiles" / "_template"
        shutil.copytree(REPO / "profiles" / "_template", tmpl, dirs_exist_ok=True)
        try:
            rc, out = SB.cli("profiles", "add", "jordan", "--one-time")
            SB.extra_profiles.append("jordan")
            self.assertEqual(rc, 0, out)
            path = SB.root / "profiles" / "jordan"
            self.assertTrue((path / "settings.toml").exists())
            self.assertTrue((path / "filters.toml").read_text(encoding="utf-8").startswith("# DRAFT"))
            self.assertFalse((path / "companies.toml").exists(), "companies come from the main profile")
            state = self.state("jordan")
            self.assertTrue(state["one_time"])
            self.assertEqual(SB.jf.config.load_settings("jordan")["tracker"], {}, "no tracker until one is made")
            self.assertFalse(SB.jf.config.workday_enabled("jordan"), "Workday is off for a new profile")
            SB.use_profile("jordan")
            self.assertTrue(SB.jf.config.load_profile().filters["search"]["terms"], "the draft filters load")
            SB.use_profile(None)
            rc, out = SB.cli("profiles", "add", "jordan")
            self.assertEqual(rc, 1, "never over an existing profile")
            rc, out = SB.cli("profiles", "add", "example")
            self.assertEqual(rc, 1)
        finally:
            shutil.rmtree(tmpl, ignore_errors=True)

    def test_main_profile_cannot_be_changed(self):
        for action in ("disable", "local", "remove"):
            rc, out = SB.cli("profiles", action, "example")
            self.assertEqual(rc, 1, action)
            self.assertIn("is the main profile", out)
        self.assertTrue(SB.profile.is_dir())

    def test_local_profile_is_ignored_by_git(self):
        import shutil
        import subprocess
        if not shutil.which("git"):
            self.skipTest("git not installed")
        rc, out = SB.cli("profiles", "local", "second")
        self.assertEqual(rc, 0, out)
        subprocess.run(["git", "init", "-q"], cwd=SB.root, check=True)
        (SB.data / "profiles" / "second" / "roles.csv").write_text("x\n", encoding="utf-8")
        for f in ("profiles/second/resume.md", "profiles/second/settings.toml", "data/profiles/second/roles.csv"):
            r = subprocess.run(["git", "check-ignore", "-q", f], cwd=SB.root)
            self.assertEqual(r.returncode, 0, f + " should be ignored")
        r = subprocess.run(["git", "check-ignore", "-q", "profiles/example/resume.md"], cwd=SB.root)
        self.assertEqual(r.returncode, 1, "the main profile stays in git")
        rc, out = SB.cli("profiles", "list")
        self.assertIn("this PC only", out)
        shutil.rmtree(SB.root / ".git", ignore_errors=True)

    def test_remove_needs_yes_then_deletes_every_folder(self):
        run("second")
        SB.use_profile(None)
        rc, out = SB.cli("profiles", "remove", "second")
        self.assertEqual(rc, 1)
        self.assertIn("--yes", out)
        self.assertTrue((SB.data / "profiles" / "second").is_dir(), "nothing deleted without --yes")
        rc, out = SB.cli("profiles", "remove", "second", "--yes")
        self.assertEqual(rc, 0, out)
        for d in ("profiles/second", "data/profiles/second", "out/profiles/second"):
            self.assertFalse((SB.root / d).exists(), d)
        self.assertIn("sheet_id sheet-for-second", out, "names the tracker for the session to delete")
        self.assertTrue(SB.profile.is_dir())


if __name__ == "__main__":
    unittest.main()
