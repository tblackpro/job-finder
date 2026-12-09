"""Each job system reader, fed a canned response shaped like the real feed."""
import unittest
import urllib.error
from unittest import mock

from tests.sandbox import Sandbox


def setUpModule():
    global SB, S
    SB = Sandbox()
    S = SB.jf.sources


def tearDownModule():
    SB.close()


def feed(responses):
    """get_json stand-in: the first response whose key is in the URL."""
    calls = []

    def get(url, headers=None, retries=3):
        calls.append(url)
        for k, v in responses.items():
            if k in url:
                return v
        raise AssertionError("unexpected URL " + url)
    return get, calls


class Readers(unittest.TestCase):
    def setUp(self):
        p = mock.patch("time.sleep")
        p.start()
        self.addCleanup(p.stop)

    def test_greenhouse(self):
        get, calls = feed({"boards-api.greenhouse.io/v1/boards/northwind/jobs": {"jobs": [{
            "id": 11, "title": "Director of Product", "location": {"name": "Remote - US"},
            "absolute_url": "https://boards.greenhouse.io/northwind/jobs/11",
            "first_published": "2026-12-05T10:00:00-05:00",
            "content": "&lt;p&gt;Base pay $200,000 - $240,000&lt;/p&gt;"}]}})
        with mock.patch.object(S, "get_json", get):
            [p] = S.fetch_greenhouse({"name": "Northwind Pay", "board": "northwind"}, ["product"])
        self.assertEqual((p.title, p.company, p.source), ("Director of Product", "Northwind Pay", "greenhouse"))
        self.assertTrue(p.remote)
        self.assertEqual((p.salary_min, p.salary_max), (200000, 240000))
        self.assertEqual(p.posted_at, "2026-12-05T10:00:00-05:00")
        self.assertIn("content=true", calls[0])

    def test_greenhouse_location_of_null(self):
        """Dec 8: one posting had "location": {"name": null} and stopped a whole search."""
        get, _ = feed({"boards-api.greenhouse.io/v1/boards/northwind/jobs": {"jobs": [
            {"id": 12, "title": "Product Lead", "location": {"name": None}, "content": ""},
            {"id": 13, "title": "Product Lead II", "location": None, "content": ""}]}})
        with mock.patch.object(S, "get_json", get):
            ps = S.fetch_greenhouse({"name": "Northwind Pay", "board": "northwind"}, ["product"])
        self.assertEqual([p.location for p in ps], ["", ""])

    def test_one_companys_odd_data_fails_that_company_only(self):
        P = SB.jf.pipeline
        with mock.patch.dict(P.FETCHERS, {"greenhouse": mock.Mock(side_effect=AttributeError("odd posting"))}):
            co, got, err = P._fetch_one({"name": "Northwind Pay", "ats": "greenhouse"}, [], 7, log=lambda *a: None)
        self.assertEqual(got, [])
        self.assertEqual(err, "Northwind Pay (greenhouse): AttributeError: odd posting")

    def test_lever_salary_range_and_dates(self):
        get, _ = feed({"api.lever.co/v0/postings/fernhill": [{
            "id": "abc", "text": "Head of Digital Banking Product", "hostedUrl": "https://jobs.lever.co/fernhill/abc",
            "categories": {"location": "Denver, CO"}, "workplaceType": "hybrid", "createdAt": 1764950400000,
            "descriptionPlain": "Own the roadmap.", "lists": [{"content": "<li>Lead PMs</li>"}],
            "salaryRange": {"min": 190000, "max": 230000, "interval": "per-year-salary"}}]})
        with mock.patch.object(S, "get_json", get):
            [p] = S.fetch_lever({"name": "Fernhill Bank", "board": "fernhill"}, [])
        self.assertEqual((p.salary_min, p.salary_max), (190000, 230000))
        self.assertEqual(p.salary_text, "$190,000 to $230,000")
        self.assertEqual(p.posted_at, "2025-12-05T16:00:00+00:00")
        self.assertIn("Lead PMs", p.description)
        self.assertIsNone(p.remote)

    def test_ashby_workplace_type_wins_and_unlisted_skipped(self):
        get, _ = feed({"api.ashbyhq.com/posting-api/job-board/brightledger": {"jobs": [
            {"id": "1", "title": "Senior Product Manager, Card Issuing", "location": "New York",
             "isRemote": True, "workplaceType": "Hybrid", "jobUrl": "https://jobs.ashbyhq.com/b/1",
             "publishedAt": "2026-12-06T00:00:00Z", "descriptionPlain": "Cards.",
             "compensation": {"compensationTierSummary": "$178K – $210K", "summaryComponents": [
                 {"compensationType": "Salary", "interval": "1 YEAR", "minValue": 178000, "maxValue": 210000}]}},
            {"id": "2", "title": "Hidden", "isListed": False}]}})
        with mock.patch.object(S, "get_json", get):
            out = S.fetch_ashby({"name": "Brightledger", "board": "brightledger"}, [])
        self.assertEqual(len(out), 1)
        p = out[0]
        self.assertIsNone(p.remote, "a Hybrid workplaceType is not remote even with isRemote")
        self.assertEqual(p.location, "New York (Hybrid)")
        self.assertEqual((p.salary_min, p.salary_max), (178000, 210000))

    def test_smartrecruiters_dedups_across_terms_and_detail(self):
        listing = {"content": [{"id": "77", "name": "Principal Product Manager, Claims",
                                "location": {"city": "Austin", "region": "TX", "country": "us", "remote": True},
                                "releasedDate": "2026-12-03T00:00:00Z"}]}
        get, calls = feed({"/postings/77": {"jobAd": {"sections": {
            "jobDescription": {"text": "<p>Pay $185,000 - $220,000</p>"}}}}, "/postings?limit": listing})
        with mock.patch.object(S, "get_json", get):
            out = S.fetch_smartrecruiters({"name": "Lumen Mutual", "board": "lumen"}, ["product", "claims"])
            self.assertEqual(len(out), 1, "the same id from two searches is one posting")
            self.assertEqual(out[0].location, "Austin, TX, US (Remote)")
            S.smartrecruiters_detail(out[0], {"board": "lumen"})
        self.assertEqual((out[0].salary_min, out[0].salary_max), (185000, 220000))

    def test_workday_paging_stops_at_window_and_detail(self):
        page1 = {"jobPostings": [{"title": f"Senior Product Manager {i}", "externalPath": f"/job/{i}",
                                  "locationsText": "Remote", "postedOn": "Posted 2 Days Ago"} for i in range(20)]}
        page2 = {"jobPostings": [{"title": f"Old {i}", "externalPath": f"/job/old{i}",
                                  "locationsText": "Remote", "postedOn": "Posted 30+ Days Ago"} for i in range(20)]}
        pages = iter([page1, page2, page2])
        posts = []

        def post(url, payload, headers=None, retries=3):
            posts.append(payload)
            return next(pages)
        with mock.patch.object(S, "post_json", post):
            out = S.fetch_workday({"name": "Quillstone", "host": "q.wd1.myworkdayjobs.com", "tenant": "q",
                                   "site": "Careers"}, ["product"], since_days=7)
        self.assertEqual(len(posts), 2, "the second page is all older than the window, so paging stops")
        self.assertEqual(len(out), 40)
        self.assertTrue(out[0].url.startswith("https://q.wd1.myworkdayjobs.com/en-US/Careers/job/"))
        get, _ = feed({"/job/0": {"jobPostingInfo": {"jobDescription": "<p>$190,000 - $230,000</p>",
                                                    "startDate": "2026-12-05", "remoteType": "Fully Remote",
                                                    "location": "Phoenix, AZ", "additionalLocations": ["Denver, CO"]}}})
        with mock.patch.object(S, "get_json", get):
            S.workday_detail(out[0], {"host": "q.wd1.myworkdayjobs.com", "tenant": "q", "site": "Careers"})
        self.assertTrue(out[0].remote)
        self.assertEqual(out[0].posted_at, "2026-12-05")
        self.assertIn("Denver, CO", out[0].location)

    def wd_page(self, n, posted, start=0):
        return {"jobPostings": [{"title": f"Product Lead {start + i}", "externalPath": f"/job/{posted.replace(' ', '')}-{start + i}",
                                 "locationsText": "Remote", "postedOn": posted} for i in range(n)]}

    def test_workday_short_window_is_one_search_newest_first(self):
        pages = iter([self.wd_page(20, "Posted Today"), self.wd_page(20, "Posted 30+ Days Ago")])
        posts = []

        def post(url, payload, headers=None, retries=3):
            posts.append(payload)
            return next(pages)
        with mock.patch.object(S, "post_json", post):
            out = S.fetch_workday({"name": "Q", "host": "h", "tenant": "t", "site": "s"},
                                  ["product", "program", "strategy"], since_days=0.4)
        self.assertEqual([p["searchText"] for p in posts], ["", ""], "one search, not one per term")
        self.assertEqual(len(out), 40, "titles are filtered afterward, in code")

    def test_workday_busy_company_falls_back_to_keywords(self):
        posts = []

        def post(url, payload, headers=None, retries=3):
            posts.append(payload)
            if payload["searchText"] == "":
                return self.wd_page(20, "Posted Today", payload["offset"])
            return self.wd_page(3, "Posted Today", 1000)
        with mock.patch.object(S, "post_json", post):
            S.fetch_workday({"name": "Q", "host": "h", "tenant": "t", "site": "s"}, ["product", "program"], since_days=1)
        terms = [p["searchText"] for p in posts]
        self.assertEqual(terms.count(""), S.SINGLE_SEARCH_PAGES, "the page cap")
        self.assertEqual(terms[-2:], ["product", "program"], "then each keyword")

    def test_workday_long_window_keeps_one_search_per_term(self):
        posts = []

        def post(url, payload, headers=None, retries=3):
            posts.append(payload)
            return self.wd_page(2, "Posted 3 Days Ago")
        with mock.patch.object(S, "post_json", post):
            S.fetch_workday({"name": "Q", "host": "h", "tenant": "t", "site": "s"}, ["product", "program"], since_days=30)
        self.assertEqual([p["searchText"] for p in posts], ["product", "program"])

    def test_workday_pace_backs_off_on_429_and_eases_back(self):
        pace = S.WorkdayPace()
        answers = iter([S.FetchError("POST x: HTTP Error 429: Too Many Requests"), {"ok": 1}, {"ok": 2}])

        def call():
            a = next(answers)
            if isinstance(a, Exception):
                raise a
            return a
        self.assertEqual(pace.call(call), {"ok": 1}, "a 429 is retried")
        backed_off = pace.delay
        self.assertGreaterEqual(backed_off, 3.0)
        pace.call(call)
        self.assertLess(pace.delay, backed_off, "each answer eases the gap back")
        self.assertGreaterEqual(pace.delay, S.WorkdayPace.FLOOR)

        def always_limited():
            raise S.FetchError("HTTP Error 429")
        with self.assertRaises(S.FetchError):
            pace.call(always_limited)
        self.assertLessEqual(pace.delay, S.WorkdayPace.CEILING)

    def test_workday_other_errors_are_retried_once(self):
        pace, n = S.WorkdayPace(), []

        def broken():
            n.append(1)
            raise S.FetchError("HTTP Error 500")
        with self.assertRaises(S.FetchError):
            pace.call(broken)
        self.assertEqual(len(n), 2)

    def test_workday_every_search_failing_is_a_failed_source(self):
        def post(*a, **k):
            raise S.FetchError("429 Too Many Requests")
        with mock.patch.object(S, "post_json", post), self.assertRaises(S.FetchError):
            S.fetch_workday({"name": "Q", "host": "h", "tenant": "t", "site": "s"}, ["product"], since_days=3)

    def test_workable(self):
        get, _ = feed({"apply.workable.com/api/v1/widget/accounts/vatica": {"jobs": [
            {"title": "Director of Product", "shortcode": "AB1", "url": "https://apply.workable.com/vatica/j/AB1",
             "telecommuting": True, "published_on": "2026-12-04", "city": "Remote", "state": "", "country": "United States"}]}})
        with mock.patch.object(S, "get_json", get):
            [p] = S.fetch_workable({"name": "Vatica Health", "board": "vatica"}, [])
        self.assertTrue(p.remote)
        self.assertTrue(p.location.endswith("(Remote)"))

    def test_icims_cards(self):
        card = ('<li class="iCIMS_JobCardItem"><a href="https://careers-h.icims.com/jobs/123/director-product/job?in_iframe=1">'
                '<h3 class="title">Director, Product</h3></a><span>Job Locations</span> <span class="loc">US-Remote</span>'
                '</li>')
        with mock.patch.object(S, "_request", lambda url, headers=None: card.encode()):
            [p] = S.fetch_icims({"name": "Harborview Health", "host": "careers-h.icims.com"}, ["product"])
        self.assertEqual(p.title, "Director, Product")
        self.assertNotIn("in_iframe", p.url)
        self.assertTrue(p.remote)

    def test_rippling_list_and_detail_pay(self):
        get, _ = feed({"/board/bluestem/jobs/u1": {
            "description": {"role": "<p>Lead product.</p>"}, "createdOn": "2026-12-02",
            "workLocations": ["Remote (US)"],
            "payRangeDetails": [{"rangeStart": 175000, "rangeEnd": 205000, "frequency": "YEAR"}]},
            "/board/bluestem/jobs": [{"name": "Head of Product", "uuid": "u1", "url": "https://ats.rippling.com/x/u1",
                                     "workLocation": {"label": "Remote (US)"}}]})
        with mock.patch.object(S, "get_json", get):
            [p] = S.fetch_rippling({"name": "Bluestem", "board": "bluestem"}, [])
            S.rippling_detail(p, {"board": "bluestem"})
        self.assertEqual((p.salary_min, p.salary_max), (175000, 205000))
        self.assertEqual(p.posted_at, "2026-12-02")

    def test_radancy_cards_and_remote_in_title(self):
        html = ('<a href="/job/reno/director-product-remote/1/2" data-job-id="2"><h2>Director, Product - Remote</h2>'
                '<span class="job-location">Reno, NV</span></a>')
        with mock.patch.object(S, "get_json", lambda url, headers=None: {"results": html}):
            [p] = S.fetch_radancy({"name": "Kaiser", "host": "jobs.example.org"}, ["product"])
        self.assertTrue(p.remote)
        self.assertEqual(p.url, "https://jobs.example.org/job/reno/director-product-remote/1/2")

    def test_avature_cards(self):
        body = ('<article><a href="https://apply.example.com/en_US/careers/JobDetail/Director-Product/555" class="link">'
                'Director, Product</a><span>Consulting</span><span>Denver, CO</span></article>')
        with mock.patch.object(S, "_request", lambda url, headers=None: body.encode()):
            [p] = S.fetch_avature({"name": "Ridgeway", "host": "apply.example.com", "max_pages": 1}, ["product"])
        self.assertEqual((p.title, p.location, p.ext_id), ("Director, Product", "Denver, CO", "555"))


class Http(unittest.TestCase):
    def test_404_fails_at_once_and_identifies_itself(self):
        H = SB.jf.http
        seen = []

        def urlopen(req, timeout=None):
            seen.append(req)
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        with mock.patch("urllib.request.urlopen", urlopen), mock.patch("time.sleep") as sleep:
            with self.assertRaises(H.FetchError):
                H.get_json("https://example.com/x")
        self.assertEqual(len(seen), 1, "a 404 is not retried")
        sleep.assert_not_called()
        self.assertTrue(seen[0].get_header("User-agent").startswith("jobfinder/"))

    def test_server_error_is_retried(self):
        H = SB.jf.http
        n = []

        def urlopen(req, timeout=None):
            n.append(1)
            raise urllib.error.HTTPError(req.full_url, 503, "Busy", {}, None)
        with mock.patch("urllib.request.urlopen", urlopen), mock.patch("time.sleep"):
            with self.assertRaises(H.FetchError):
                H.get_json("https://example.com/x", retries=2)
        self.assertEqual(len(n), 3)


if __name__ == "__main__":
    unittest.main()
