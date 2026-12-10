"""The readers added Dec 10, 2026 (jobfinder/sources_extra.py), each fed a canned
response shaped like the real feed. Companies and roles are fictional."""
import datetime as dt
import json
import unittest
from unittest import mock

from tests.sandbox import Sandbox


def setUpModule():
    global SB, X, S
    SB = Sandbox()
    X = SB.jf.sources_extra
    S = SB.jf.sources


def tearDownModule():
    SB.close()


def days_ago(n):
    return (dt.date.today() - dt.timedelta(days=n)).isoformat()


class Registered(unittest.TestCase):
    def test_every_new_reader_is_registered_and_supported(self):
        for kind in ("oracle_cloud", "phenom", "successfactors", "eightfold", "taleo", "ultipro",
                     "jibe", "directemployers"):
            self.assertIn(kind, S.FETCHERS)
            self.assertIn(kind, SB.jf.discover.SUPPORTED)
            self.assertIn(kind, SB.jf.discover.LABELS)

    def test_a_careers_link_to_a_new_system_asks_for_its_settings(self):
        rec = SB.jf.discover.discover("Copperline Bank", None, "https://ecyz.fa.us2.oraclecloud.com/hcmUI/x")
        self.assertEqual(rec["readable"], "No")
        self.assertIn("companies.toml", rec["note"])


class Readers(unittest.TestCase):
    def setUp(self):
        p = mock.patch("time.sleep")
        p.start()
        self.addCleanup(p.stop)

    def test_oracle_cloud_list_stops_at_the_window_and_detail(self):
        calls = []

        def get(url, headers=None, retries=3):
            calls.append(url)
            if "recruitingCEJobRequisitionDetails" in url:
                return {"items": [{"ExternalDescriptionStr": "<p>Lead product. $180,000 to $210,000</p>"}]}
            rows = [{"Id": str(i), "Title": f"Director of Product {i}", "PostedDate": days_ago(10),
                     "PrimaryLocation": "Denver, CO, United States", "WorkplaceType": "Remote",
                     "secondaryLocations": []} for i in range(25)]
            return {"items": [{"requisitionList": rows}]}
        co = {"name": "Copperline Bank", "host": "ecyz.fa.us2.oraclecloud.com", "site": "CX_1"}
        with mock.patch.object(X, "get_json", get):
            got = X.fetch_oracle_cloud(co, ["product"], since_days=2)
            X.oracle_cloud_detail(got[0], co)
        self.assertEqual(len(calls), 2, "one page, then the detail: the page was older than the window")
        self.assertIn('keyword=%22product%22', calls[0])
        self.assertIn("sortBy=POSTING_DATES_DESC", calls[0])
        p = got[0]
        self.assertTrue(p.remote)
        self.assertEqual(p.url, "https://ecyz.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/0")
        self.assertEqual((p.salary_min, p.salary_max), (180000, 210000))

    def test_phenom_search_and_detail(self):
        sent = []

        def post(url, payload, headers=None, retries=3):
            sent.append(payload)
            return {"refineSearch": {"data": {"jobs": [{
                "jobId": "R-1", "title": "Senior Manager, Product &amp; Strategy", "postedDate": "2026-12-04T00:00:00.000+0000",
                "multi_location": ["Remote, Oregon", "Remote, Nevada"]}]}}}
        page = 'phApp.ddo = {"jobDetail": {"data": {"job": {"description": "<p>Own the roadmap.</p>"}}}}; phApp.x = 1'
        co = {"name": "Copperline Bank", "host": "careers.example.com", "path": "us/en", "ref_num": "CPLUS"}
        with mock.patch.object(X, "post_json", post), mock.patch.object(X, "_request", lambda url, headers=None: page.encode()):
            [p] = X.fetch_phenom(co, ["product"])
            X.phenom_detail(p, co)
        self.assertEqual(sent[0]["refNum"], "CPLUS")
        self.assertEqual(sent[0]["keywords"], "product")
        self.assertEqual(p.title, "Senior Manager, Product & Strategy")
        self.assertEqual(p.url, "https://careers.example.com/us/en/job/R-1")
        self.assertEqual(p.posted_at, "2026-12-04")
        self.assertTrue(p.remote)
        self.assertEqual(p.description, "Own the roadmap.")

    def test_successfactors_rows_and_detail_date(self):
        row = ('<tr class="data-row"><td><span class="jobTitle hidden-phone">'
               '<a href="/job/Boise-Director-of-Product-ID-83702/111/" class="jobTitle-link">Director of Product</a>'
               '</span></td><td><span class="jobLocation">\n Boise, ID, US <small class="nobr">+1 more&hellip;</small>\n</span></td>'
               '<td><span class="jobDate">Dec 9, 2026\n</span></td></tr>')
        page = ('<span itemprop="datePosted" content="Tue Dec 08 02:01:00 UTC 2026"></span>'
                '<span itemprop="description"><p>Lead the platform.</p></span></div>')
        reqs = []

        def request(url, headers=None):
            reqs.append(url)
            return (row if "/search/" in url else page).encode()
        co = {"name": "Prairie Engineering", "host": "careers.example.com"}
        with mock.patch.object(X, "_request", request):
            [p] = X.fetch_successfactors(co, ["product"], since_days=2)
            undated = X.Posting(source="successfactors", company="x", title="t", location="", url="https://careers.example.com/job/1/")
            X.successfactors_detail(undated, co)
        self.assertEqual(p.location, "Boise, ID, US +1 more")
        self.assertEqual(p.posted_at, "2026-12-09")
        self.assertEqual(p.ext_id, "111")
        self.assertIn("sortColumn=referencedate", reqs[0])
        self.assertEqual(undated.posted_at, "2026-12-08", "a list with no dates takes the job page's")
        self.assertEqual(undated.description, "Lead the platform.")

    def test_eightfold_search_and_detail(self):
        ts = int(dt.datetime(2026, 12, 9, tzinfo=dt.timezone.utc).timestamp())

        def get(url, headers=None, retries=3):
            if "position_details" in url:
                return {"data": {"jobDescription": "<p>Shape the product.</p>"}}
            return {"data": {"positions": [{"id": 77, "name": "Director, Product", "postedTs": ts,
                                            "locations": ["Remote, US |  N/A"], "workLocationOption": "remote",
                                            "positionUrl": "/careers/job/77"}]}}
        co = {"name": "Lakeshore Devices", "host": "lakeshore.eightfold.ai", "domain": "lakeshore.com"}
        with mock.patch.object(X, "get_json", get):
            [p] = X.fetch_eightfold(co, ["product"], since_days=3)
            X.eightfold_detail(p, co)
        self.assertEqual((p.location, p.posted_at, p.remote), ("Remote, US (Remote)", "2026-12-09", True))
        self.assertEqual(p.url, "https://lakeshore.eightfold.ai/careers/job/77")
        self.assertEqual(p.description, "Shape the product.")

    def test_taleo_rows(self):
        fields = ["ftlx1", "listRequisition", " !$!false", "false",
                  "501", "Director, Product Strategy", "501", "Director, Product Strategy", "501", "501",
                  "PRD0042", "Colorado-Denver", "false", "", "Dec 2, 2026", "Dec 17, 2026", "Apply",
                  "502", "Lineman", "502", "Lineman", "502", "LIN0007", "United States-Utah-Ogden", "Full-time", "Nov 3, 2026"]
        pages = ["!|!".join(fields), "!|!".join(fields)]       # page 2 repeats: the end
        with mock.patch.object(X, "_request", lambda url, data=None, headers=None: pages.pop(0).encode()):
            got = X.fetch_taleo({"name": "Heartland Power", "host": "hp.taleo.net", "section": "ext"}, [])
        self.assertEqual([(p.title, p.location, p.posted_at, p.ext_id) for p in got], [
            ("Director, Product Strategy", "Denver, Colorado", "2026-12-02", "PRD0042"),
            ("Lineman", "Ogden, Utah, United States", "2026-11-03", "LIN0007")])
        self.assertEqual(got[0].url, "https://hp.taleo.net/careersection/ext/jobdetail.ftl?job=PRD0042&lang=en")

    def test_taleo_detail_reads_the_description_blocks(self):
        value = "x!|!!*!<p>JOB TITLE\\: Director</p>!|!y!|!!*!<p>Ten years leading product.</p>"
        page = f'<input name="initialHistory" value="{value.replace("<", "%3C").replace(">", "%3E")}" />'
        p = X.Posting(source="taleo", company="x", title="t", location="", url="https://hp.taleo.net/j")
        with mock.patch.object(X, "_request", lambda url, headers=None: page.encode()):
            X.taleo_detail(p, {})
        self.assertEqual(p.description.split(), "JOB TITLE: Director Ten years leading product.".split())

    def test_ultipro_search_and_detail_pay(self):
        def post(url, payload, headers=None, retries=3):
            self.assertEqual(payload["opportunitySearch"]["QueryString"], "product")
            return {"opportunities": [{"Id": "g1", "Title": "Director, Product", "PostedDate": "2026-12-08T10:00:00Z",
                                       "JobLocationType": 2, "Locations": [{"Address": {
                                           "City": "Denver", "State": {"Code": "CO"}}}]}]}
        detail = 'x CandidateOpportunityDetail({"Description": "<p>Lead.</p>", "CompensationAnnualMinimum": 170000, "CompensationAnnualMaximum": 200000}) y'
        co = {"name": "Crown Cards", "tenant": "CRW1", "board": "b-1"}
        with mock.patch.object(X, "post_json", post), mock.patch.object(X, "_request", lambda url, headers=None: detail.encode()):
            [p] = X.fetch_ultipro(co, ["product"], since_days=5)
            X.ultipro_detail(p, co)
        self.assertEqual((p.location, p.remote, p.posted_at), ("Denver, CO (Remote)", True, "2026-12-08"))
        self.assertEqual(p.url, "https://recruiting.ultipro.com/CRW1/JobBoard/b-1/OpportunityDetail?opportunityId=g1")
        self.assertEqual((p.salary_min, p.salary_max), (170000, 200000))

    def test_jibe_list_carries_date_and_description(self):
        def get(url, headers=None, retries=3):
            self.assertIn("sortBy=posted_date", url)
            return {"jobs": [{"data": {"slug": "9001", "title": "Director of Product", "full_location": "Austin, Texas",
                                       "posted_date": "2026-12-09T19:42:00+0000", "description": "<p>Lead. $190,000 to $220,000</p>"}},
                             {"data": {"slug": "9002", "title": "Store Lead", "full_location": "Remote",
                                       "posted_date": "December 10, 2026", "description": ""}}]}
        with mock.patch.object(X, "get_json", get):
            a, b = X.fetch_jibe({"name": "Lone Star Grocers", "host": "careers.example.com"}, [], since_days=2)
        self.assertEqual((a.url, a.posted_at, a.salary_min), ("https://careers.example.com/jobs/9001", "2026-12-09", 190000))
        self.assertEqual(b.posted_at, "2026-12-10")
        self.assertTrue(b.remote)

    def test_directemployers_feed(self):
        rows = [{"title": "Director, Product", "location": "Seattle, WA", "date_new": "2026-12-10 04:01:00",
                 "description": "**Lead** the app", "guid": "G1", "url": "https://careers.example.com/G1"}]
        with mock.patch.object(X, "get_json", lambda url, headers=None, retries=3: rows):
            [p] = X.fetch_directemployers({"name": "Cascade Air", "host": "careers.example.com"}, [])
        self.assertEqual((p.posted_at, p.ext_id, p.url), ("2026-12-10", "G1", "https://careers.example.com/G1"))

    def test_radancy_card_with_a_save_button(self):
        html = ('<a href="/job/edison/director-product/1/2" data-job-id="2">'
                '<button type="button" class="js-save-job-btn" data-job-id="2">Save for Later</button>'
                '<h2>Director, Product</h2><span class="job-facility">Main Campus</span>'
                '<span class="job-location">Edison, Middlesex, NJ</span></a>'
                '<a href="/job/x/nurse/1/3" data-job-id="3"><h2>Nurse</h2><span class="job-location">Nutley, NJ</span></a>')
        with mock.patch.object(S, "get_json", lambda url, headers=None: {"results": html}):
            got = S.fetch_radancy({"name": "Garden State Health", "host": "jobs.example.org", "max_pages": 1}, ["product"])
        self.assertEqual([(p.title, p.location) for p in got],
                         [("Director, Product", "Edison, Middlesex, NJ"), ("Nurse", "Nutley, NJ")])


class Pipeline(unittest.TestCase):
    def test_newest_first_readers_get_the_window(self):
        P = SB.jf.pipeline
        seen = {}

        def reader(co, terms, since_days=None):
            seen["since"] = since_days
            return []
        with mock.patch.dict(P.FETCHERS, {"oracle_cloud": reader}):
            P._fetch_one({"name": "Copperline Bank", "ats": "oracle_cloud"}, ["product"], 1.5, log=lambda *a: None)
        self.assertEqual(seen["since"], 1.5)


if __name__ == "__main__":
    unittest.main()
