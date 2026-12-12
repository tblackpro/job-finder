"""The dashboard and the Job Search Workbench, driven in a headless browser
with fictional data (see tests/pages.py). What the workbench hands to the
next run is read back with the run's own parser, so the two cannot drift."""
import base64
import datetime as dt
import io
import json
import re
import unittest
import xml.etree.ElementTree as ET
import zipfile

from tests import pages
from tests.sandbox import EXAMPLE, Sandbox

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def run_page(case, page_html, js, **kw):
    if not pages.browser():
        case.skipTest("no Edge or Chrome found (set JOBFINDER_BROWSER)")
    try:
        out = pages.run(page_html, js, **kw)
    except pages.Offline as e:
        case.skipTest(f"a page library could not load from its CDN (offline?): {e}")
    case.assertNotIn("__error", out, out.get("__error"))
    return out


def setUpModule():
    global SB
    SB = Sandbox()


def tearDownModule():
    SB.close()


class Dashboard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = r"""
        const rows = () => T.$$('tbody[data-draw="rolesBody"] tr');
        const titles = () => rows().map(r => r.cells[0].textContent.trim());
        await T.until(() => rows().length, 'roles');
        T.out.lede = T.text('[data-draw="lede"]');
        T.out.period = T.$('#jd-period').value;
        // The fictional roles carry fixed dates, so count them over all time
        T.set('#jd-period', 'all');
        T.out.tiles = ['tracked', 'apply', 'referral', 'active'].map(k => T.text(`[data-draw="${k}"]`));
        T.out.rows = rows().length; T.out.range = T.text('#jd-range');
        T.out.first = titles()[0];
        T.out.hidesIgnored = !titles().some(t => t.includes('Ridgeway'));
        T.set('#jd-status', 'Ignored'); T.out.ignored = titles();
        T.set('#jd-status', ''); T.set('#jd-rec', 'worth'); T.out.worth = rows().length;
        T.set('#jd-rec', 'Skip'); T.out.skip = titles();
        T.set('#jd-rec', '');
        T.set('#jd-found', 'custom'); T.set('#jd-from', '2026-12-06'); T.set('#jd-to', '2026-12-07');
        T.out.between = rows().length; T.out.customShown = !T.$('#jd-found-custom').hidden;
        T.set('#jd-found', '');
        T.click('th[data-sort="Overall"] .jd-sort');
        T.out.overallDesc = rows().map(r => +r.cells[2].textContent);
        T.click('th[data-sort="Overall"] .jd-sort');
        T.out.overallAsc = rows().map(r => +r.cells[2].textContent);
        T.out.engine = T.text('[data-draw="mode"]') + ' | ' + T.text('[data-draw="schedule"]');
        T.out.bars = T.text('[data-draw="bars"]');
        const cos = () => T.$$('tbody[data-draw="coBody"] tr').map(r => r.cells[0].textContent.trim());
        T.out.coCount = T.text('#jd-co-count'); T.out.cos = cos();
        T.set('#jd-co-find', 'north', 'input'); T.out.coFind = cos();
        T.set('#jd-co-find', '', 'input');
        T.set('#jd-co-show', ''); T.out.coAll = T.text('#jd-co-count');
        const btn = T.$$('tbody[data-draw="coBody"] .jd-co-btn').find(b => b.textContent.includes('Fernhill'));
        T.click(btn);
        T.out.companyRoles = titles(); T.out.companyChip = T.$('#jd-co-filter').hidden ? '' : T.text('#jd-co-filter-name');
        T.click('#jd-co-clear'); T.out.afterClear = rows().length;
        T.out.runs = T.$$('tbody[data-draw="runsBody"] tr').length;
        T.out.stale = T.$$('tbody[data-draw="runsBody"] tr').map(r => r.textContent).filter(t => t.includes('hours old')).length;
        T.out.trackerLinks = T.$$('a.jd-tracker-link').map(a => a.textContent.trim());
        T.out.tailor = T.$$('a.jd-tailor').map(a => a.getAttribute('href'));
        const notes = () => T.$$('[data-draw="notices"] li').map(li => li.textContent);
        T.out.noticesShown = !T.$('#notices').hidden; T.out.notices = notes();
        T.set('#jd-co-show', 'off'); T.out.coOff = T.text('#jd-co-count');
        T.click(T.$$('[data-draw="notices"] .jd-dismiss')[0]); T.out.afterDismiss = notes();
        """
        cls.case = cls("setUp")
        cls.out = run_page(cls.case, pages.dashboard(), js) if pages.browser() else None

    def setUp(self):
        if self.out is None:
            self.skipTest("no Edge or Chrome found")

    def test_headline(self):
        self.assertEqual(self.out["period"], "7", "the counts open on the last 7 days")
        self.assertEqual(self.out["tiles"], ["10", "6", "2", "4"])
        self.assertIn("10 roles scored so far, 6 worth applying", self.out["lede"])
        self.assertIn("Dec 7, 12:10 PM", self.out["lede"])

    def test_roles_grid_defaults(self):
        self.assertEqual(self.out["rows"], 9, "Ignored roles are hidden until picked")
        self.assertTrue(self.out["hidesIgnored"])
        self.assertIn("1 to 9 of 9", self.out["range"])
        self.assertTrue(self.out["first"].startswith("Director of Product, Money Movement"), "newest, then best score")

    def test_filters(self):
        self.assertEqual(len(self.out["ignored"]), 1)
        self.assertIn("Ridgeway", self.out["ignored"][0])
        self.assertEqual(self.out["worth"], 6)
        self.assertEqual(len(self.out["skip"]), 1, "the Ignored Skip stays hidden")
        self.assertTrue(self.out["customShown"])
        self.assertEqual(self.out["between"], 4)

    def test_sorting(self):
        self.assertEqual(self.out["overallDesc"], sorted(self.out["overallDesc"], reverse=True))
        self.assertEqual(self.out["overallAsc"], sorted(self.out["overallAsc"]))

    def test_engine_and_bars(self):
        self.assertTrue(self.out["engine"].startswith("plan"))
        self.assertIn("Apply with conditions", self.out["bars"])

    def test_companies(self):
        self.assertEqual(self.out["coCount"], "10 of 14 companies")
        self.assertEqual([c.lstrip("★ ").strip() for c in self.out["cos"][:3]],
                         ["Fernhill Bank", "Northwind Pay", "Sparrow Commerce"], "favorites first")
        self.assertEqual(len(self.out["coFind"]), 1)
        self.assertEqual(self.out["coAll"], "14 of 14 companies")

    def test_notifications_list_companies_runs_turned_off(self):
        self.assertTrue(self.out["noticesShown"])
        self.assertEqual(len(self.out["notices"]), 2, "the last 60 days only")
        self.assertIn("Marlow Freight was turned off: no new roles in 180 days.", self.out["notices"][0], "newest first")
        self.assertIn("Oakline Health was turned off: 5 failed searches in a row.", self.out["notices"][1])
        self.assertEqual(self.out["coOff"], "3 of 14 companies")
        self.assertEqual(len(self.out["afterDismiss"]), 1)
        self.assertIn("Oakline Health", self.out["afterDismiss"][0])

    def test_company_name_shows_its_roles(self):
        self.assertEqual(len(self.out["companyRoles"]), 1)
        self.assertIn("Fernhill Bank", self.out["companyRoles"][0])
        self.assertEqual(self.out["companyChip"], "Fernhill Bank")
        self.assertEqual(self.out["afterClear"], 9)

    def test_runs_and_links(self):
        self.assertEqual(self.out["runs"], 5)
        self.assertEqual(self.out["stale"], 1)
        self.assertEqual(self.out["trackerLinks"][:2], ["Job Search Workbench ↗", "Open tracker ↗"])

    def test_tailor_link_opens_the_role_on_the_evaluate_page(self):
        keys = [r["Dedup Key"] for r in pages.dash_data()["roles"]]
        want = {"YOUR_EVALUATOR_URL#t-" + pages.tag(k) for k in keys}
        self.assertTrue(self.out["tailor"])
        self.assertEqual(len(self.out["tailor"]), self.out["afterClear"], "one per role shown")
        self.assertLessEqual(set(self.out["tailor"]), want)


class DashboardProfiles(unittest.TestCase):
    def test_profile_copy_has_a_menu_and_profile_links(self):
        if not pages.browser():
            self.skipTest("no browser")
        page = pages.dashboard().replace("const JD_PROFILE = '';", "const JD_PROFILE = '';").replace(
            "const JD_PROFILES = [];", "const JD_PROFILES = [];")
        js = r"""
        await T.until(() => T.$('a.jd-tailor'), 'roles');
        T.out.menu = !T.$('#jdProfile').hidden; T.out.links = T.$$('#jdProfile a').map(a => [a.textContent, a.href]);
        T.out.sel = T.$('#jdProfile .jd-profile-current').textContent;
        T.out.wb = T.$('#jdWorkbench').href; T.out.tailor = T.$('a.jd-tailor').href;
        """
        out = run_page(self, page, js)
        self.assertTrue(out["menu"])
        self.assertEqual(out["links"], [["Riley ↗", "https://example.com/main"]])
        self.assertEqual(out["sel"], "Avery")
        self.assertTrue(out["wb"].endswith("#p-avery"))
        self.assertRegex(out["tailor"], r"#p-avery&t-[a-z0-9]+$")

    def test_main_alone_has_no_menu(self):
        if not pages.browser():
            self.skipTest("no browser")
        out = run_page(self, pages.dashboard(), "await T.until(() => T.$('a.jd-tailor'), 'roles'); T.out.menu = !T.$('#jdProfile').hidden; T.out.tailor = T.$('a.jd-tailor').href;")
        self.assertFalse(out["menu"])
        self.assertRegex(out["tailor"], r"#t-[a-z0-9]+$")


class DashboardPaging(unittest.TestCase):
    def test_pages_of_25(self):
        data = pages.dash_data()
        base = data["roles"][1]
        data["roles"] = [dict(base, Title=f"Senior Product Manager {i:02d}", **{"Dedup Key": f"k{i}"}) for i in range(60)]
        js = r"""
        const rows = () => T.$$('tbody[data-draw="rolesBody"] tr').length;
        await T.until(rows, 'roles');
        T.out.start = [rows(), T.text('#jd-range')];
        T.set('#jd-size', '25'); T.out.p1 = [rows(), T.text('#jd-range'), T.$('#jd-prev').disabled];
        T.click('#jd-next'); T.out.p2 = [rows(), T.text('#jd-range')];
        T.click('#jd-last'); T.out.p3 = [rows(), T.text('#jd-range'), T.$('#jd-next').disabled];
        T.set('#jd-size', '0'); T.out.all = [rows(), T.text('#jd-range')];
        """
        out = run_page(self, pages.dashboard(data), js)
        self.assertEqual(out["start"][0], 60)
        self.assertEqual(out["p1"][0], 25)
        self.assertIn("1 to 25 of 60", out["p1"][1])
        self.assertTrue(out["p1"][2])
        self.assertIn("26 to 50 of 60", out["p2"][1])
        self.assertEqual(out["p3"][0], 10)
        self.assertTrue(out["p3"][2])
        self.assertEqual(out["all"][0], 60)


class DashboardPeriod(unittest.TestCase):
    def test_counts_by_period_with_the_roles_archive(self):
        """The four counts cover roles found in the period picked, archived roles included, each role once."""
        def R(days, rec, st, key):
            return {"Date Found": pages.ago(days), "Company": "Northwind Pay", "Title": "Director of Product " + key,
                    "Location": "Remote (US)", "Overall": 7, "Recommendation": rec, "Status": st, "Dedup Key": key}
        data = pages.dash_data()
        data["roles"] = [R(0, "Apply", "New", "a"), R(5, "Referral only", "Applied", "b"),
                         R(20, "Apply with conditions", "Interviewing", "c"), R(50, "Apply", "Applied", "d")]
        data["archive"] = [R(40, "Skip", "Passed", "e"), R(90, "Apply", "Ignored", "f"),
                           R(5, "Referral only", "Applied", "b")]   # moved while still on Roles: counted once
        js = r"""
        const tiles = () => ['tracked', 'apply', 'referral', 'active'].map(k => +T.text(`[data-draw="${k}"]`));
        await T.until(() => T.text('[data-draw="tracked"]') !== '—', 'counts');
        T.out.d7 = tiles(); T.out.note7 = T.text('[data-draw="periodNote"]'); T.out.customHidden = T.$('#jd-period-custom').hidden;
        T.set('#jd-period', '30'); T.out.d30 = tiles();
        T.set('#jd-period', '60'); T.out.d60 = tiles();
        T.set('#jd-period', 'all'); T.out.all = tiles(); T.out.noteAll = T.text('[data-draw="periodNote"]');
        T.set('#jd-period', 'custom'); T.out.customShown = !T.$('#jd-period-custom').hidden;
        T.set('#jd-pfrom', '""" + pages.ago(15) + r"""'); T.set('#jd-pto', '""" + pages.ago(45) + r"""');
        T.out.custom = tiles();
        T.out.lede = T.text('[data-draw="lede"]');
        T.out.calc = dash.data('summary').data.map(r => [r.Period, r.tracked, r.apply, r.referral, r.active]);
        T.out.mark = T.$('[data-draw="tracked"]').getAttribute('data-source');
        """
        out = run_page(self, pages.dashboard(data), js)
        self.assertEqual(out["calc"], [["all", 6, 4, 1, 3], ["60", 5, 3, 1, 3], ["30", 3, 2, 1, 2], ["7", 2, 1, 1, 1]],
                         "the calc readers can check agrees with the tiles")
        self.assertEqual(out["mark"], "roles", "dates picked by hand are marked with the roles, not a calc row")
        self.assertEqual(out["d7"], [2, 1, 1, 1])
        self.assertIn("to today", out["note7"])
        self.assertTrue(out["customHidden"])
        self.assertEqual(out["d30"], [3, 2, 1, 2])
        self.assertEqual(out["d60"], [5, 3, 1, 3])
        self.assertEqual(out["all"], [6, 4, 1, 3])
        self.assertEqual(out["noteAll"], "Every role since the search began.")
        self.assertTrue(out["customShown"])
        self.assertEqual(out["custom"], [2, 1, 0, 1], "dates given in either order")
        self.assertIn("6 roles scored so far, 4 worth applying", out["lede"], "the lede speaks for all time")


class DashboardFunnel(unittest.TestCase):
    def test_found_applied_interviewed_offer_by_period(self):
        """A role counts at every stage it reached: Status now, or the Status History tab."""
        def R(days, st, key):
            return {"Date Found": pages.ago(days), "Company": "Northwind Pay", "Title": "Director " + key,
                    "Location": "Remote (US)", "Overall": 7, "Recommendation": "Apply", "Status": st, "Dedup Key": key}
        data = pages.dash_data()
        data["roles"] = [R(1, "New", "r1"), R(2, "Applied", "r2"), R(3, "Rejected", "r3"),
                         R(10, "Offer", "r4"), R(20, "Passed", "r5")]
        data["archive"] = [R(40, "Rejected", "r6")]                 # no history: applied, not interviewed
        data["stages"] = [{"Dedup Key": "'r3", "Applied": {"date": pages.ago(3)}, "Interviewing": {"date": pages.ago(2)},
                           "Rejected": {"date": pages.ago(1)}}]   # interviewed, then rejected
        js = r"""
        const legend = () => T.$$('[data-draw="funnel"] .jd-legend-item').map(i => [i.textContent.replace(/ \d+$/, ''), +i.querySelector('.jd-legend-n').textContent]);
        await T.until(() => T.$$('[data-draw="funnel"] path.jd-line').length, 'funnel');
        T.out.d7 = legend(); T.out.lines = T.$$('[data-draw="funnel"] path.jd-line').length;
        T.out.dots = T.$$('[data-draw="funnel"] circle.jd-dot').length;
        T.out.ends = T.$$('[data-draw="funnel"] text.jd-end').map(t => t.textContent);
        T.out.mark = T.$('[data-draw="funnel"] .jd-legend-n').getAttribute('data-where');
        T.set('#jd-period', '30'); T.out.d30 = legend(); T.out.dots30 = T.$$('[data-draw="funnel"] circle.jd-dot').length;
        T.set('#jd-period', 'all'); T.out.all = legend();
        T.out.calc = dash.data('funnel').data.filter(r => r.Period === 'all').map(r => [r.Stage, r.Roles]);
        // Hover at the right edge: the last day's numbers, drawn by the funnelTip drawing
        T.set('#jd-period', '7');
        const rect = [...T.$$('[data-draw="funnel"] svg rect')].pop(), box = rect.getBoundingClientRect();
        rect.dispatchEvent(new MouseEvent('mousemove', { bubbles: true, clientX: box.right - 1, clientY: box.top + 20 }));
        T.out.tip = T.$$('[data-draw="funnelTip"] .jd-tip > div').map(d => d.textContent);
        T.out.cross = T.$$('[data-draw="funnelTip"] .jd-cross').length;
        rect.dispatchEvent(new MouseEvent('mouseleave'));
        T.out.tipGone = T.$$('[data-draw="funnelTip"] .jd-tip').length;
        // By the date of each step: stages land on the day they were first seen (today when only Status shows them)
        T.set('#jd-funnel-by', 'action'); T.out.act7 = legend();
        T.out.actMark = T.$$('[data-draw="funnel"] .jd-legend-n')[1].getAttribute('data-source');
        """
        out = run_page(self, pages.dashboard(data), js)
        self.assertEqual(out["d7"], [["Found", 3], ["Applied", 2], ["Interviewed", 1], ["Offer", 0]])
        self.assertEqual(out["lines"], 4)
        self.assertEqual(out["dots"], 4 * 7, "a point a day for 7 days, on every line")
        self.assertEqual(out["ends"][0], "Found")
        self.assertEqual(sorted(out["ends"][1:]), ["Applied", "Interviewed", "Offer"])
        self.assertEqual(out["mark"], "Period=7&Stage=Found")
        self.assertEqual(out["d30"], [["Found", 5], ["Applied", 3], ["Interviewed", 2], ["Offer", 1]])
        self.assertEqual(out["dots30"], 0, "30 points a line: lines only")
        self.assertEqual(out["all"], [["Found", 6], ["Applied", 4], ["Interviewed", 2], ["Offer", 1]])
        self.assertEqual(out["calc"], [["Found", 6], ["Applied", 4], ["Interviewed", 2], ["Offer", 1]])
        self.assertEqual(len(out["tip"]), 5, out["tip"])
        self.assertEqual(out["tip"][1:], ["Found 0", "Applied 0", "Interviewed 0", "Offer 0"])   # today: nothing found yet
        self.assertEqual(out["cross"], 1)
        self.assertEqual(out["tipGone"], 0)
        self.assertEqual(out["act7"], [["Found", 3], ["Applied", 4], ["Interviewed", 2], ["Offer", 1]])
        self.assertEqual(out["actMark"], "stages")


POSTING = ("Northwind Pay is hiring a Director of Product to lead the money movement team. You will own payouts, "
           "transfers and the platform roadmap, lead 4 product managers, and partner with engineering and risk. "
           "Remote in the US. Base pay $205,000 to $245,000. Requirements: 8 years in product, 4 leading teams.")


def inbox_from(out):
    """The queue the page handed to the next run, read with the run's own parser."""
    prompts = [c["args"]["prompt"] for c in out["tools"] if c["tool"] in ("create_trigger", "update_trigger") and "prompt" in c["args"]]
    assert prompts, "the page never handed the queue to the inbox task"
    SB.reset()
    lines = []
    assert SB.jf.inbox.pull(prompts[-1], log=lines.append) == 0, lines
    return SB.read_json("out/inbox.json"), lines


class EvaluatePage(unittest.TestCase):
    def test_a_company_under_another_name_or_on_a_listed_board_is_caught(self):
        st = pages.fake_state()
        st["sheet"]["Companies"][3][3] = "brightledger"          # Brightledger's Ashby board token
        st["evals"] = [{"ev": pages.evaluation(company="Bright Ledger Co"), "posting": POSTING, "savedAt": "2026-12-07T15:00:00Z",
                        "meta": {"company": "Bright Ledger Co", "title": "Director of Product", "location": "Remote (US)",
                                 "at": "2026-12-07", "url": "https://jobs.ashbyhq.com/brightledger/0f3c"}}]
        js = r"""
        await T.until(() => T.text('#trkState').startsWith('Tracker read'), 'tracker read');
        T.click('#recentBody tr.pick');
        T.out.posting = T.text('#coText'); T.out.postingButton = !T.$('#addCo').classList.contains('hidden');
        const add = (name, link) => { T.set('#addName', name, 'input'); T.set('#addLink', link || '', 'input'); T.$('#addForm').requestSubmit(); return T.text('#addState'); };
        T.out.board = add('Kestrel Labs', 'https://jobs.ashbyhq.com/BrightLedger');
        T.out.similar = add('Northwind');
        T.out.again = add('Northwind');
        T.out.unlike = add('Northbeam Payments');
        T.out.prefix = add('Quill');
        await T.wait(200);
        T.out.queue = T.text('#queueBody');
        """
        out = run_page(self, pages.evaluate_page(st), js)
        self.assertEqual(out["posting"], "This posting is on the job board of Brightledger, already on your company list, "
                                         "so its postings are searched under that name.")
        self.assertFalse(out["postingButton"], "no button to add it again")
        self.assertEqual(out["board"], "That link is the job board of Brightledger, already on your company list, "
                                       "so its postings are searched under that name.")
        self.assertEqual(out["similar"], "Northwind Pay is already on your company list. If Northwind is a different "
                                         "company, click Add to the queue again to add it.")
        self.assertEqual(out["again"], "Northwind is queued.", "a second click adds it anyway")
        self.assertEqual(out["unlike"], "Northbeam Payments is queued.", "a shared first syllable is not a match")
        self.assertEqual(out["prefix"], "Quill is queued.", "part of a word is not a match")
        self.assertNotIn("Kestrel", out["queue"])
        self.assertIn("Northwind", out["queue"])

    def test_profile_tracker_queue_and_company_management(self):
        st = pages.fake_state(evals=[{"ev": pages.evaluation(), "posting": POSTING, "savedAt": "2026-12-07T15:00:00Z",
                                      "meta": {"company": "Northwind Pay", "title": "Director of Product, Money Movement",
                                               "location": "Remote (US)", "at": "2026-12-07", "url": ""}}])
        js = r"""
        await T.until(() => T.text('#trkState').startsWith('Tracker read'), 'tracker read');
        T.out.trk = T.text('#trkState'); T.out.profile = T.text('#profileSum'); T.out.docs = T.text('#docList');
        T.out.panelOpen = T.$('#profileBox').open; T.out.trkInSummary = !!T.$('#profileBox > summary #trkState');
        // Reopen a saved evaluation: tailoring is offered for it (the Dec 8 fix)
        T.click('#recentBody tr.pick');
        T.out.rec = T.text('#rec'); T.out.tailorDisabled = T.$('#tailorGo').disabled; T.out.letterDisabled = T.$('#letterGo').disabled;
        // Add a company: refused link, one already listed, then a new one
        T.set('#addName', 'Kestrel Labs', 'input'); T.set('#addLink', 'http://jobs.example.com/kestrel', 'input');
        T.$('#addForm').requestSubmit(); T.out.badLink = T.text('#addState');
        T.set('#addName', 'northwind pay', 'input'); T.set('#addLink', '', 'input');
        T.$('#addForm').requestSubmit(); T.out.listed = T.text('#addState');
        T.set('#addName', 'Cobalt Systems', 'input'); T.$('#addForm').requestSubmit(); T.out.paused = T.text('#addState');
        T.set('#addName', 'Kestrel Labs', 'input'); T.set('#addLink', 'https://jobs.example.com/kestrel', 'input');
        T.$('#addForm').requestSubmit();
        await T.until(() => T.text('#queueState').includes('Handed to the next scheduled run'), 'hand off');
        // Manage: pause Quillstone, star Brightledger, remove Northwind Pay (two clicks)
        const act = async (find, a) => { T.set('#manageFind', find, 'input'); T.click(T.$(`#manageBody button[data-act="${a}"]`)); await T.wait(50); };
        await act('quill', 'pause'); await act('brightl', 'star'); await act('northw', 'arm');
        T.out.armed = T.text('#manageBody');
        T.click(T.$('#manageBody button[data-act="remove"]')); await T.wait(50);   // typing again would disarm it
        T.out.removing = T.text('#manageBody');
        T.set('#manageFind', 'fernhill', 'input'); T.out.fernhill = T.text('#manageBody');
        T.click(T.$('#manageBody button[data-act="unstar"]')); await T.wait(50);
        T.set('#manageFind', 'fernhill', 'input'); T.out.fernhill2 = T.text('#manageBody');
        T.out.queue = T.text('#queueBody');
        await T.wait(200);
        T.out.tools = __calls.tools.filter(c => c.server !== 'Claude Docs');
        """
        out = run_page(self, pages.evaluate_page(st), js)
        self.assertEqual(out["trk"], "Tracker read with 2 roles, 5 companies and 2 roles you worked.")
        self.assertIn("3 documents", out["profile"])
        self.assertFalse(out["panelOpen"], "with documents saved, the profile starts closed")
        self.assertTrue(out["trkInSummary"], "the tracker line sits in the profile summary")
        self.assertIn("background.txt", out["docs"])
        self.assertEqual(out["rec"], "Apply")
        self.assertFalse(out["tailorDisabled"], "a reopened evaluation can be tailored")
        self.assertFalse(out["letterDisabled"])
        self.assertIn("must start with https://", out["badLink"])
        self.assertEqual(out["listed"], "Northwind Pay is already on your company list and its postings are searched.")
        self.assertIn("Searched is off", out["paused"])
        self.assertIn("Confirm remove", out["armed"])
        self.assertIn("Will be removed by the next search", out["removing"])
        self.assertIn("Keep it", out["removing"])
        self.assertIn("Favorite", out["fernhill"])
        self.assertIn("Unstar", out["fernhill"])
        self.assertIn("waiting for the next search", out["fernhill2"])
        tools = [c["tool"] for c in out["tools"]]
        self.assertEqual(tools[:2], ["create_trigger", "update_trigger"], "the inbox task is made once, then disabled")
        self.assertEqual(out["tools"][1]["args"]["enabled"], False)
        self.assertNotIn("create_trigger", tools[2:])
        box, _ = inbox_from(out)
        self.assertEqual(box["companies"], [{"name": "Kestrel Labs", "link": "https://jobs.example.com/kestrel"}])
        self.assertEqual(sorted((c["name"], c["action"]) for c in box["changes"]),
                         [("Brightledger", "star"), ("Fernhill Bank", "unstar"), ("Northwind Pay", "remove"),
                          ("Quillstone", "pause")])

    def test_run_a_search_now(self):
        js = r"""
        await T.until(() => T.text('#trkState').startsWith('Tracker read'), 'tracker read');
        T.$('#runNow').click();
        await T.until(() => T.text('#runState').includes('Almost ready'), 'task made');
        T.out.made = T.text('#runState');
        T.out.tools0 = __calls.tools.filter(c => c.server !== 'Claude Docs');
        store.runnow.ready = true;   // Claude adds the repository and connectors once
        T.$('#runNow').click();
        await T.until(() => T.text('#runState').includes('Search requested'), 'search asked for');
        T.out.asked = T.text('#runState'); T.out.boxShown = !T.$('#runBox').classList.contains('hidden');
        T.out.tools1 = __calls.tools.filter(c => c.server !== 'Claude Docs');
        """
        out = run_page(self, pages.evaluate_page(pages.fake_state()), js)
        made = out["tools0"]
        self.assertEqual([c["tool"] for c in made], ["create_trigger", "update_trigger"])
        self.assertEqual(made[0]["args"]["name"], "Job finder run now")
        self.assertIn("config/search_run.md", made[0]["args"]["prompt"])
        self.assertIn('"Run now"', made[0]["args"]["prompt"])
        self.assertIn("<<<JOBFINDER_INBOX", out["tools1"][-1]["args"]["prompt"], "Run now takes the queue in its prompt")
        self.assertEqual(made[1]["args"], {"trigger_id": "trig_TEST0001", "enabled": False}, "made disabled, so it never runs unfinished")
        last = out["tools1"][-1]
        self.assertEqual(last["tool"], "update_trigger")
        self.assertTrue(last["args"]["enabled"])
        self.assertEqual(last["args"]["trigger_id"], "trig_TEST0001")
        when = dt.datetime.fromisoformat(last["args"]["run_once_at"].replace("Z", "+00:00"))
        ahead = (when - dt.datetime.now(dt.timezone.utc)).total_seconds()
        self.assertTrue(30 < ahead < 180, ahead)
        self.assertIn("20 to 40 minutes", out["asked"])
        self.assertTrue(out["boxShown"], "the confirmation is a visible notice")

    def test_profiles_switch_queue_and_search_times(self):
        reg = {"list": [{"name": "riley", "label": "Riley", "main": True},
                        {"name": "avery", "label": "Avery", "sheet_id": "sheet-avery", "node": "node-avery",
                         "dashboard_url": "https://example.com/avery", "company_list": "main"},
                        {"name": "sam", "label": "Sam", "sheet_id": "sheet-sam", "node": "node-sam", "one_time": True}]
                       + [{"name": f"p{i}", "label": f"P{i}", "sheet_id": f"s{i}", "node": f"n{i}"} for i in range(5)]}
        st = pages.fake_state(pick="avery", schedule={"hours": [7, 12], "trigger_id": "trig_S", "ready": True},
                              runnow={"trigger_id": "trig_R", "ready": True},
                              extra={"private/profiles": reg, "private/queue": None,
                                     "private/queue_avery": {"roles": [], "companies": [], "changes": [], "scores": [
                                         {"key": "a|b|remote", "overall": 7, "cold": 6, "warm": 8, "recommendation": "apply"}]}})
        st["sheet"]["sheet-avery:Roles"] = {2: ["New", "Acme", "Support Lead"] + [None] * 18 + ["acme|support lead|remote"]}
        js = r"""
        await T.until(() => T.text('#trkState').startsWith('Tracker read'), 'tracker read');
        T.out.trk = T.text('#trkState'); T.out.pick = !T.$('#profPick').classList.contains('hidden');
        T.out.opts = T.$$('#profSel option').map(o => o.textContent); T.out.sel = T.$('#profSel').value;
        T.out.addHidden = T.$('#add').classList.contains('hidden'); T.out.note = T.text('#profNote');
        T.out.dash = T.$('#dashLink').href; T.out.run = T.text('#runNow');
        T.out.boxes = T.$$('#profOnBody label').map(l => l.textContent.trim());
        await T.wait(800);   // the queue check after the tracker read hands the queues off first
        T.$('#profOnBody input').click();
        for (const cb of T.$$('#profOnBody input').slice(1)) cb.click();   // a sixth is refused
        T.out.capMsg = T.text('#timesState'); T.out.ticked = T.$$('#profOnBody input').filter(c => c.checked).length;
        T.click('#timesSave');
        await T.until(() => /Avery/.test(T.text('#timesState')), 'times saved');
        T.click('#runNow');
        await T.until(() => __calls.tools.some(c => c.tool === 'update_trigger' && c.args.trigger_id === 'trig_R'), 'run now');
        T.out.tools = __calls.tools.filter(c => c.server !== 'Claude Docs');
        T.out.reads = __calls.tools.filter(c => c.server === 'Claude Docs').map(c => c.args.container.id + ':' + c.args.payload.sheet);
        """
        out = run_page(self, pages.evaluate_page(st), js)
        self.assertTrue(out["pick"])
        self.assertEqual(out["opts"][:3], ["Riley", "Avery", "Sam (one time scan)"])
        self.assertEqual(out["sel"], "avery")
        self.assertIn("1 roles", out["trk"].replace("1 role,", "1 roles,"))
        self.assertTrue(out["addHidden"], "a profile on the main list manages companies on the main profile")
        self.assertIn("main company list", out["note"])
        self.assertEqual(out["dash"], "https://example.com/avery")
        self.assertEqual(out["run"], "Run a search now for Avery")
        self.assertEqual(out["boxes"], ["Avery", "P0", "P1", "P2", "P3", "P4"], "one time scans are never scheduled")
        self.assertEqual(out["ticked"], 5, "up to 5 profiles besides the main one")
        self.assertIn("Up to 5 profiles", out["capMsg"])
        self.assertIn("sheet-avery:Roles", out["reads"])
        self.assertIn("YOUR_SHEET_ID:Companies", out["reads"])
        sched = [c["args"]["prompt"] for c in out["tools"] if c["args"].get("trigger_id") == "trig_S" and "prompt" in c["args"]][-1]
        self.assertIn('<<<JOBFINDER_PROFILES\n{"main":true,"profiles":["avery","p0","p1","p2","p3"]}', sched)
        self.assertLess(sched.index("<<<JOBFINDER_INBOX\n"), sched.index("<<<JOBFINDER_INBOX profile=avery"),
                        "the main queue comes first, as older runs read the first block")
        from jobfinder.inbox import parse_text
        self.assertEqual(parse_text(sched)["roles"], [], "older runs still read the main queue")
        run = [c["args"]["prompt"] for c in out["tools"] if c["args"].get("trigger_id") == "trig_R" and "prompt" in c["args"]][-1]
        self.assertIn('{"main":false,"profiles":["avery"]}', run)
        self.assertIn("<<<JOBFINDER_INBOX profile=avery", run)

    def test_search_times_make_the_page_own_schedule(self):
        js = r"""
        await T.until(() => T.text('#trkState').startsWith('Tracker read'), 'tracker read');
        const all = q => Array.from(document.querySelectorAll(q));
        T.out.first = T.text('#timesState');
        T.out.rows0 = all('#timesBody select').map(s => s.value);
        T.$('#timeAdd').click();
        T.$('#timesSave').click();
        await T.until(() => T.text('#timesState').includes('Almost ready'), 'task made');
        T.out.made = __calls.tools.filter(c => c.server !== 'Claude Docs');
        store.schedule.ready = true;   // Claude adds the repository and connectors once
        const sels = all('#timesBody select'); sels[1].value = '9'; sels[1].dispatchEvent(new Event('change'));
        all('#timesBody button')[0].click();   // remove 7 AM
        T.$('#timesSave').click();
        await T.until(() => T.text('#timesState').startsWith('Searches run at'), 'saved');
        T.out.saved = T.text('#timesState'); T.out.tz = T.text('#tzName');
        T.out.last = __calls.tools.filter(c => c.server !== 'Claude Docs').slice(-1)[0];
        T.out.store = store.schedule;
        for (let i = 0; i < 12; i++) T.$('#timeAdd').click();
        T.out.capped = all('#timesBody select').length; T.out.addOff = T.$('#timeAdd').disabled;
        """
        out = run_page(self, pages.evaluate_page(pages.fake_state()), js)
        self.assertIn("7 AM, noon and 4 PM", out["first"])
        self.assertEqual(out["rows0"], ["7", "12", "16"])
        made = out["made"]
        self.assertEqual([c["tool"] for c in made], ["create_trigger", "update_trigger"])
        self.assertEqual(made[0]["args"]["name"], "Job finder searches")
        self.assertIn("<<<JOBFINDER_INBOX", made[0]["args"]["prompt"])
        self.assertEqual(made[1]["args"], {"trigger_id": "trig_TEST0001", "enabled": False})
        last = out["last"]["args"]
        self.assertRegex(last["cron_expression"], r"^CRON_TZ=\S+ 0 9,12,16 \* \* \*$")
        self.assertTrue(last["enabled"])
        self.assertIn("config/search_run.md", last["prompt"])
        self.assertEqual(out["store"]["hours"], [9, 12, 16])
        self.assertEqual(out["saved"], "Searches run at 9 AM, noon and 4 PM, " + out["tz"] + ".")
        self.assertEqual(out["capped"], 10)
        self.assertTrue(out["addOff"])

    def test_duplicate_check_then_a_fresh_evaluation(self):
        ev = dict(pages.evaluation("Brightledger", "Director of Product, Lending", "apply_with_conditions"),
                  posting={"company": "Brightledger", "title": "Director of Product, Lending", "location": "Remote (US)",
                           "work_setup": "Remote", "salary": "$200,000 to $240,000", "posted": "2026-12-06"})
        st = pages.fake_state(replies={"score": "Here it is:\n```json\n" + json.dumps(ev) + "\n```"})
        js = r"""
        await T.until(() => T.text('#trkState').startsWith('Tracker read'), 'tracker read');
        const score = (co, ti, text) => { T.set('#company', co, 'input'); T.set('#title', ti, 'input'); T.set('#posting', text, 'input'); T.$('#form').requestSubmit(); };
        score('Northwind Pay', 'Director of Product, Money Movement', 'Same posting again. '.repeat(20));
        await T.until(() => !T.$('#dup').classList.contains('hidden'), 'duplicate notice');
        T.out.dup = T.text('#dupText'); T.out.calls0 = __calls.sample.length;
        score('', '', 'Brightledger is hiring a Director of Product for lending. '.repeat(8));
        await T.until(() => T.text('#status') === 'Done.', 'scoring');
        T.out.rec = T.text('#rec'); T.out.nums = T.text('#nums'); T.out.track = T.text('#trackText');
        T.out.co = T.text('#coText'); T.out.recent = T.$$('#recentBody tr.pick').length; T.out.recentCount = T.text('#recentCount'); T.out.recentRolls = !!T.$('#recentBody .roll');
        T.out.calls1 = __calls.sample.length;
        await T.until(() => T.text('#queueState').includes('Handed'), 'hand off');
        score('', '', 'Brightledger is hiring a Director of Product for lending. '.repeat(8));
        T.set('#company', 'Brightledger', 'input'); T.set('#title', 'Director of Product, Lending', 'input'); T.$('#form').requestSubmit();
        await T.until(() => !T.$('#dup').classList.contains('hidden'), 'queued duplicate');
        T.out.dupQueued = T.text('#dupText');
        T.out.tools = __calls.tools.filter(c => c.server !== 'Claude Docs');
        """
        out = run_page(self, pages.evaluate_page(st), js)
        self.assertIn("newest first", out["recentCount"])
        self.assertTrue(out["recentRolls"], "the list scrolls in its own box")
        self.assertEqual(out["dup"], "This role is already in your tracker, row 2: Applied, Apply, overall 8.6, cold 6.8.")
        self.assertEqual(out["calls0"], 0, "a duplicate costs no scoring call")
        self.assertEqual(out["rec"], "Apply with conditions")
        self.assertIn("8.6", out["nums"])
        self.assertEqual(out["track"], "Queued for your tracker. The next scheduled search adds it with Status Reviewing.")
        self.assertIn("Brightledger is already on your company list", out["co"])
        self.assertEqual(out["recent"], 1)
        self.assertEqual(out["calls1"], 1)
        self.assertTrue(out["dupQueued"].startswith("This role is already waiting for the next run"))
        box, _ = inbox_from(out)
        [role] = box["roles"]
        self.assertEqual(role["key"], SB.jf.filters.dedup_key("Brightledger", "Director of Product, Lending", "Remote (US)"),
                         "the page and the runs build the same dedup key")
        self.assertEqual((role["cold"], role["recommendation"], role["status"]), (6.8, "apply_with_conditions", "Reviewing"))
        rows = SB.jf.inbox.role_rows(SB.jf.pipeline.now_local())
        self.assertEqual(rows[0]["Salary"], "$200,000 to $240,000")

    def test_a_role_from_the_tracker_is_tailored_and_its_new_score_queued(self):
        key = "northwind pay|director of product money movement|remote"
        st = pages.fake_state(replies={"score": json.dumps(dict(pages.evaluation(rec="apply_with_conditions"),
                                                                scores={"overall": 9.0, "cold": 7.1, "warm": 9.2}))})
        row = st["sheet"]["Roles"][2]
        row[7], row[11], row[17] = "Leads payouts teams.", "Remote (US)", "https://example.com/jobs/nw"
        js = r"""
        await T.until(() => T.text('#trkState').startsWith('Tracker read'), 'tracker read');
        // A company name that holds the tracked one is the same company (Dec 8)
        T.set('#company', 'Northwind Pay (Money Movement Group)', 'input'); T.set('#title', 'Director of Product, Money Movement', 'input');
        T.set('#posting', 'Same posting again. '.repeat(20), 'input'); T.$('#form').requestSubmit();
        await T.until(() => !T.$('#dup').classList.contains('hidden'), 'duplicate notice');
        T.out.dup = T.text('#dupText'); T.set('#posting', '', 'input');
        location.hash = '#t-__TAG__';
        await T.until(() => !T.$('#fromTracker').classList.contains('hidden'), 'from tracker');
        T.out.from = T.text('#fromText');
        T.out.fields = [T.$('#company').value, T.$('#title').value, T.$('#url').value, T.$('#fromLink').href];
        T.click('#useTracked'); T.out.noPosting = T.text('#status');
        T.set('#posting', __POSTING__, 'input'); T.click('#useTracked');
        T.out.rec = T.text('#rec'); T.out.nums = T.text('#nums'); T.out.track = T.text('#trackText');
        T.out.colsHidden = T.$('#cols').classList.contains('hidden');
        T.out.updHidden0 = T.$('#scoreUpd').classList.contains('hidden');
        T.out.tailorDisabled = T.$('#tailorGo').disabled;
        T.$('#form').requestSubmit();
        await T.until(() => T.text('#status') === 'Done.', 'scoring');
        T.out.calls = __calls.sample.length; T.out.rec2 = T.text('#rec'); T.out.track2 = T.text('#trackText');
        T.out.updHidden1 = T.$('#scoreUpd').classList.contains('hidden');
        T.click('#scoreUpd');
        await T.until(() => T.text('#queueState').includes('Handed'), 'hand off');
        T.out.track3 = T.text('#trackText'); T.out.queue = T.text('#queueBody');
        T.out.tools = __calls.tools.filter(c => c.server !== 'Claude Docs');
        """.replace("__TAG__", pages.tag(key)).replace("__POSTING__", json.dumps(POSTING))
        out = run_page(self, pages.evaluate_page(st), js)
        self.assertTrue(out["dup"].startswith("This role is already in your tracker, row 2"))
        self.assertTrue(out["from"].startswith("From your tracker, row 2. Director of Product, Money Movement at Northwind Pay, "
                                               "Applied, Apply, overall 8.6, cold 6.8."), out["from"])
        self.assertIn("not added to your tracker again", out["from"])
        self.assertEqual(out["fields"], ["Northwind Pay", "Director of Product, Money Movement",
                                         "https://example.com/jobs/nw", "https://example.com/jobs/nw"])
        self.assertIn("Paste the posting text first", out["noPosting"])
        self.assertEqual(out["rec"], "Apply")
        self.assertIn("8.6", out["nums"])
        self.assertTrue(out["track"].startswith("From your tracker, row 2."))
        self.assertTrue(out["colsHidden"], "the tracker has no breakdown to show")
        self.assertTrue(out["updHidden0"], "the tracker's own score is not sent back")
        self.assertFalse(out["tailorDisabled"], "tailoring works from the tracker's score")
        self.assertEqual(out["calls"], 1, "a tracked role is scored without the duplicate stop")
        self.assertEqual(out["rec2"], "Apply with conditions")
        self.assertTrue(out["track2"].startswith("Already in your tracker, so it was not added again."))
        self.assertFalse(out["updHidden1"], "a new score can be sent to the tracker")
        self.assertIn("writes this score to your tracker row", out["track3"])
        self.assertIn("new score for your tracker, overall 9", out["queue"])
        box, _ = inbox_from(out)
        self.assertEqual(box["roles"], [], "the role is never queued again")
        self.assertEqual(box["scores"], [{"key": key, "overall": 9.0, "cold": 7.1, "warm": 9.2,
                                          "recommendation": "apply_with_conditions"}])

    def test_tailor_from_the_dashboard_needs_no_paste(self):
        """Backlog 2: runs keep the posting text in Roles column W, so Tailor opens ready."""
        key = "northwind pay|director of product money movement|remote"
        st = pages.fake_state()
        row = st["sheet"]["Roles"][2]
        row[7], row[17] = "Leads payouts teams.", "https://example.com/jobs/nw"
        row.append("'401(k) and payouts. " + POSTING)
        js = r"""
        await T.until(() => T.text('#trkState').startsWith('Tracker read'), 'tracker read');
        location.hash = '#t-__TAG__';
        await T.until(() => !T.$('#fromTracker').classList.contains('hidden'), 'from tracker');
        await T.until(() => T.text('#rec') !== '', 'tracker score shown');
        T.out.from = T.text('#fromText'); T.out.posting = T.$('#posting').value;
        T.out.rec = T.text('#rec'); T.out.nums = T.text('#nums');
        T.out.tailorDisabled = T.$('#tailorGo').disabled; T.out.calls = __calls.sample.length;
        """.replace("__TAG__", pages.tag(key))
        out = run_page(self, pages.evaluate_page(st), js)
        self.assertIn("filled in below, so you can tailor right away", out["from"])
        self.assertTrue(out["posting"].startswith("401(k) and payouts."), "the Sheet's leading ' is dropped")
        self.assertEqual(out["rec"], "Apply")
        self.assertIn("8.6", out["nums"])
        self.assertFalse(out["tailorDisabled"], "tailoring is ready at once")
        self.assertEqual(out["calls"], 0, "the tracker's score is used: nothing is scored again")

    def test_tailor_uses_the_posting_saved_with_a_workbench_evaluation(self):
        st = pages.fake_state(evals=[{"ev": pages.evaluation("Tallgrass Finance", "Group Product Manager"), "posting": POSTING,
                                      "savedAt": "2026-12-07T15:00:00Z",
                                      "meta": {"company": "Tallgrass Finance", "title": "Group Product Manager", "at": "2026-12-07"}}])
        js = r"""
        await T.until(() => T.text('#trkState').startsWith('Tracker read'), 'tracker read');
        location.hash = '#t-__TAG__';
        await T.until(() => !T.$('#fromTracker').classList.contains('hidden'), 'from tracker');
        T.out.from = T.text('#fromText'); T.out.posting = T.$('#posting').value;
        """.replace("__TAG__", pages.tag("tallgrass finance|group product manager|remote"))
        out = run_page(self, pages.evaluate_page(st), js)
        self.assertIn("filled in below", out["from"])
        self.assertEqual(out["posting"], POSTING)

    def test_tailored_resume_and_cover_letter_word_files(self):
        tailor = {"summary": "Leads with payments.", "edits": [
            {"p": 3, "find": "Product leader", "replace": "Payments product leader", "why": "lead with payments"},
            {"p": 4, "find": "4,000 merchants", "replace": "9,000 merchants", "why": "bigger"},      # a new number: held
            {"p": 5, "delete": True, "why": "off target"},
            {"p": 2, "find": "not in this paragraph", "replace": "x", "why": "bad find"}]}
        letter = {"contact": [0, 1], "greeting": "Dear Hiring Team,", "closing": "Sincerely,", "signature": "Alex Rivera",
                  "paragraphs": ["I lead payments product teams and would like to lead money movement at Northwind Pay.",
                                 "I launched instant payouts used by 4,000 merchants. I grew revenue 300% in a year.",
                                 "I would welcome a conversation."]}
        st = pages.fake_state(replies={"tailor": json.dumps(tailor), "letter": json.dumps(letter)},
                              evals=[{"ev": pages.evaluation(), "posting": POSTING, "savedAt": "2026-12-07T15:00:00Z",
                                      "meta": {"company": "Northwind Pay", "title": "Director of Product, Money Movement",
                                               "location": "Remote (US)", "at": "2026-12-07", "url": ""}}])
        js = r"""
        await T.until(() => T.$('#recentBody tr.pick'), 'recent');
        T.click('#recentBody tr.pick');
        await T.until(() => !T.$('#tailorGo').disabled, 'tailor offered');
        T.click('#tailorGo');
        await T.until(() => /tracked change|failed|No edits|could not/i.test(T.text('#tailorState')), 'tailoring');
        T.out.tailorState = T.text('#tailorState'); T.out.tailorList = T.$$('#tailorList li').map(li => li.textContent.replace(/\s+/g, ' '));
        await T.until(() => !T.$('#letterGo').disabled, 'letter offered');
        T.click('#letterGo');
        await T.until(() => /Letter written|failed|no letter/i.test(T.text('#letterState')), 'letter');
        T.out.letterState = T.text('#letterState'); T.out.letterText = T.$('#letterPreview').textContent;
        await T.until(() => __calls.saved.length >= 2, 'downloads');
        T.out.saved = __calls.saved;
        """
        out = run_page(self, pages.evaluate_page(st), js)
        self.assertTrue(out["tailorState"].startswith("2 tracked changes made."), out["tailorState"])
        notes = " ".join(out["tailorList"])
        self.assertIn("Not made, because adds 9,000", notes)
        self.assertIn("not found in that paragraph", notes)
        names = [s["filename"] for s in out["saved"]]
        day = dt.date.today().strftime("%m%d%Y")
        self.assertEqual(names, [f"{day} Alex Rivera Northwind Pay Resume.docx", f"{day} Alex Rivera Northwind Pay Cover.docx"])

        # The tracked changes: accepting them gives the tailored text, rejecting gives the original back
        doc = self.document(out["saved"][0]["b64"])
        ins, dels = doc.findall(f".//{W}ins"), doc.findall(f".//{W}del")
        self.assertTrue(ins and dels)
        for m in ins + dels:
            self.assertEqual(m.get(f"{W}author"), "Job Finder")
        accepted = self.paragraphs(doc, accept=True)
        rejected = self.paragraphs(doc, accept=False)
        self.assertEqual(rejected, ["Alex Rivera", "alex.rivera@example.com | Denver, CO", "Summary",
                                    "Product leader with 12 years in payments, leading teams of 6 product managers.",
                                    "Launched instant payouts used by 4,000 merchants.", "Owned the card issuing roadmap."])
        self.assertEqual(accepted[3], "Payments product leader with 12 years in payments, leading teams of 6 product managers.")
        self.assertEqual(accepted[4], "Launched instant payouts used by 4,000 merchants.", "the new number was refused")
        self.assertEqual(accepted[5], "", "the cut bullet is deleted text")
        first = doc.findall(f".//{W}p")[0].find(f".//{W}rPr/{W}b")
        self.assertIsNotNone(first, "run formatting kept")

        # The cover letter: contact block copied, sentence with a new number dropped
        self.assertIn("1 sentence was left out", out["letterState"])
        self.assertNotIn("300%", out["letterText"])
        self.assertIn("Dear Hiring Team,", out["letterText"])
        letter_doc = self.document(out["saved"][1]["b64"])
        lp = [p for p in self.paragraphs(letter_doc, accept=True) if p]
        self.assertEqual(lp[:2], ["Alex Rivera", "alex.rivera@example.com | Denver, CO"])
        self.assertIn("Northwind Pay", lp)
        self.assertIn("I launched instant payouts used by 4,000 merchants.", lp)
        self.assertEqual(lp[-2:], ["Sincerely,", "Alex Rivera"])
        self.assertIsNotNone(letter_doc.find(f".//{W}sectPr"), "page setup kept")

    def test_profile_resume_is_the_base_when_no_word_file_was_added(self):
        tailor = {"summary": "s", "edits": [{"p": 0, "find": "Alex Rivera", "replace": "Alex J. Rivera", "why": "x"}]}
        st = pages.fake_state(base=None, replies={"tailor": json.dumps(tailor)},
                              evals=[{"ev": pages.evaluation(), "posting": POSTING, "savedAt": "2026-12-07T15:00:00Z",
                                      "meta": {"company": "Northwind Pay", "title": "Director of Product, Money Movement",
                                               "location": "Remote (US)", "at": "2026-12-07", "url": ""}}])
        js = r"""
        await T.until(() => T.$('#recentBody tr.pick'), 'recent');
        T.click('#recentBody tr.pick');
        await T.until(() => !T.$('#tailorGo').disabled, 'tailor offered without a Word file');
        T.out.note = T.text('#tailorNote');
        T.click('#tailorGo');
        await T.until(() => __calls.saved.length >= 1 || /failed|could not|No edits/i.test(T.text('#tailorState')), 'tailoring');
        T.out.state = T.text('#tailorState'); T.out.saved = __calls.saved;
        """
        out = run_page(self, pages.evaluate_page(st), js)
        self.assertIn("the resume in your profile (resume.docx)", out["note"])
        self.assertEqual(len(out["saved"]), 1, out["state"])
        day = dt.date.today().strftime("%m%d%Y")
        self.assertEqual(out["saved"][0]["filename"], f"{day} Alex Rivera Northwind Pay Resume.docx")
        doc = self.document(out["saved"][0]["b64"])
        rejected = [p for p in self.paragraphs(doc, accept=False) if p]
        resume = (EXAMPLE / "resume.md").read_text(encoding="utf-8")
        self.assertEqual(rejected[0], "Alex Rivera, Resume (fictional example)", "markdown heading marks dropped")
        self.assertTrue(any(p.startswith("• ") for p in rejected), "bullets kept as bullets")
        self.assertEqual(len(rejected), len([ln for ln in resume.splitlines() if ln.strip()]))

    def test_dispute_score_updates_the_brief_queue_and_score(self):
        ctx = {"summary": "Added that you owned the payouts roadmap.",
               "add": ["Owned the instant payouts roadmap end to end.", "Managed 73 engineers."],   # a new number: refused
               "replace": [{"find": "not in the brief", "replace": "x"}]}
        better = dict(pages.evaluation(), scores={"overall": 9.1, "cold": 7.4, "warm": 9.2})
        tailor = {"summary": "s", "edits": [{"p": 3, "find": "Product leader", "replace": "Payments product leader", "why": "x"}]}
        st = pages.fake_state(replies={"context": json.dumps(ctx), "rescore": json.dumps(better), "tailor": json.dumps(tailor)},
                              evals=[{"ev": pages.evaluation(), "posting": POSTING, "savedAt": "2026-12-07T15:00:00Z",
                                      "meta": {"company": "Northwind Pay", "title": "Director of Product, Money Movement",
                                               "location": "Remote (US)", "at": "2026-12-07", "url": ""}}])
        js = r"""
        await T.until(() => T.text('#trkState').startsWith('Tracker read'), 'tracker read');
        T.click('#recentBody tr.pick');
        await T.until(() => !T.$('#disputeOpen').disabled, 'dispute offered');
        T.click('#disputeOpen');
        T.out.what = T.$('#ctxWhat').classList.contains('hidden');
        T.click('#ctxGo'); T.out.empty = T.text('#ctxState');
        T.set('#ctxText', 'I owned the payouts roadmap myself, not as part of a wider team.', 'input');
        T.click('#ctxGo');
        await T.until(() => /Score now|failed/.test(T.text('#ctxScore')), 'score again');
        T.out.summary = T.text('#ctxSummary'); T.out.changes = T.$$('#ctxChanges li').map(li => li.textContent);
        T.out.score = T.text('#ctxScore'); T.out.nums = T.text('#nums');
        T.out.updates = __calls.db.filter(d => d.update);
        await T.until(() => T.text('#queueState').includes('Handed'), 'hand off');
        T.out.tools = __calls.tools.filter(c => c.server !== 'Claude Docs');
        // Then the rewrite: the same box, resume only
        T.click('#ctxOpen');
        T.out.what2 = T.$('#ctxWhat').classList.contains('hidden');
        T.set('#ctxText', 'I owned the payouts roadmap myself.', 'input');
        T.click('#ctxGo');
        await T.until(() => __calls.saved.length >= 1 || /failed|could not|No edits/i.test(T.text('#tailorState')), 'rewrite');
        T.out.saved = __calls.saved.map(s => s.filename);
        T.click('#ctxUndo'); await T.wait(100);
        T.out.undone = T.text('#ctxSummary');
        T.out.updates2 = __calls.db.filter(d => d.update).length;
        """
        out = run_page(self, pages.evaluate_page(st), js)
        self.assertTrue(out["what"], "a dispute asks nothing about files")
        self.assertFalse(out["what2"])
        self.assertIn("Write what Claude should know first", out["empty"])
        self.assertEqual(out["summary"], "Added that you owned the payouts roadmap.")
        notes = " ".join(out["changes"])
        self.assertIn("Added “Owned the instant payouts roadmap end to end.”", notes)
        self.assertIn("Not made, because “Managed 73 engineers.” adds 73", notes)
        self.assertIn("not in the document exactly once", notes)
        self.assertIn("Score now overall 9.1 (was 8.6), cold 7.4 (was 6.8)", out["score"])
        self.assertIn("Use Update your tracker with this score to send it to your tracker row", out["score"])
        self.assertIn("9.1", out["nums"])
        [u] = out["updates"]
        self.assertEqual(u["update"], "d1", "the experience and background document")
        self.assertIn("## Clarifications from the evaluate page\n- Owned the instant payouts roadmap end to end. (added ", u["v"]["text"])
        self.assertNotIn("73 engineers", u["v"]["text"])
        box, lines = inbox_from(out)
        self.assertIn("Context updates: 1 new", " ".join(lines))
        self.assertIn("Owned the instant payouts roadmap end to end.", (SB.data / "context_updates.md").read_text(encoding="utf-8"))
        day = dt.date.today().strftime("%m%d%Y")
        self.assertEqual(out["saved"], [f"{day} Alex Rivera Northwind Pay Resume.docx"])
        self.assertIn("was undone", out["undone"])
        self.assertEqual(out["updates2"], 3, "two brief changes, then one undo")

    @staticmethod
    def document(b64):
        z = zipfile.ZipFile(io.BytesIO(base64.b64decode(b64)))
        names = set(z.namelist())
        assert {"[Content_Types].xml", "_rels/.rels", "word/document.xml"} <= names, names
        return ET.fromstring(z.read("word/document.xml"))

    @staticmethod
    def paragraphs(doc, accept):
        out = []
        for p in doc.iter(f"{W}p"):
            parts = []
            for el in p.iter():
                if el.tag == f"{W}t":
                    parts.append(("t", el.text or ""))
                elif el.tag == f"{W}delText":
                    parts.append(("d", el.text or ""))
            # w:t inside w:ins counts only when accepted; w:delText only when rejected
            ins_texts = {id(t) for i in p.iter(f"{W}ins") for t in i.iter(f"{W}t")}
            text = ""
            for el in p.iter():
                if el.tag == f"{W}t":
                    if id(el) in ins_texts and not accept:
                        continue
                    text += el.text or ""
                elif el.tag == f"{W}delText" and not accept:
                    text += el.text or ""
            out.append(re.sub(r"\s+", " ", text).strip())
        return out


if __name__ == "__main__":
    unittest.main()
