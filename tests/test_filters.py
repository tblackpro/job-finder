"""Text helpers and the code filters that run before any scoring."""
import datetime as dt
import unittest

from tests.sandbox import Sandbox


def setUpModule():
    global SB, F, M, FILTERS
    SB = Sandbox()
    F, M = SB.jf.filters, SB.jf.models
    FILTERS = SB.jf.config.load_profile().filters


def tearDownModule():
    SB.close()


def P(title="Director of Product", location="Remote (US)", **kw):
    return M.Posting(source="greenhouse", company=kw.pop("company", "Northwind Pay"), title=title,
                     location=location, url="https://example.com/j", **kw)


class TextHelpers(unittest.TestCase):
    def test_html_to_text_strips_tags_and_double_escaping(self):
        raw = "&lt;p&gt;Lead the &amp;amp; team&lt;/p&gt;&lt;ul&gt;&lt;li&gt;One&lt;/li&gt;&lt;li&gt;Two&lt;/li&gt;&lt;/ul&gt;"
        text = M.html_to_text(raw)
        self.assertNotIn("<", text)
        self.assertIn("Lead the & team", text)
        self.assertIn("One", text)
        self.assertIn("Two", text)

    def test_html_to_text_limit_and_empty(self):
        self.assertEqual(M.html_to_text(None), "")
        self.assertEqual(len(M.html_to_text("x" * 50, limit=10)), 10)

    def test_salary_range_forms(self):
        cases = {
            "Pay: $180,000 - $220,000 per year": (180000, 220000),
            "Range $150K to $190K": (150000, 190000),
            "$200,000.00 – $240,000.00": (200000, 240000),
        }
        for text, (lo, hi) in cases.items():
            with self.subTest(text=text):
                got = M.parse_salary_range(text)
                self.assertEqual((got[0], got[1]), (lo, hi))

    def test_salary_range_ignores_hourly_and_missing(self):
        self.assertEqual(M.parse_salary_range("$45 - $60 per hour")[:2], (None, None))
        self.assertEqual(M.parse_salary_range("competitive pay")[:2], (None, None))


class DedupKey(unittest.TestCase):
    def test_normalize_synonyms(self):
        self.assertEqual(F.normalize("Sr. Dir, Product & Strategy"), "senior director product strategy")

    def test_remote_variants_share_a_key(self):
        a = F.dedup_key("Northwind Pay", "Director of Product", "Remote - US")
        b = F.dedup_key("Northwind Pay", "Director of Product", "United States (Remote)")
        self.assertEqual(a, b)

    def test_different_cities_differ(self):
        self.assertNotEqual(F.dedup_key("A", "Head of Product", "Denver, CO"),
                            F.dedup_key("A", "Head of Product", "Austin, TX"))


class TitleFilter(unittest.TestCase):
    def check(self, title, ok, why=""):
        got = F.title_ok(P(title), FILTERS)
        self.assertEqual(got, (ok, why), title)

    def test_senior_product_titles_pass(self):
        for t in ("Director of Product", "Senior Product Manager", "Head of Product", "VP, Product",
                  "Group Product Manager, Payments", "Principal Product Manager"):
            with self.subTest(t=t):
                self.check(t, True)

    def test_excluded_and_off_function(self):
        self.check("Senior Software Engineer", False, "title excluded")
        self.check("Associate Product Manager", False, "title excluded")
        self.check("Director of Finance", False, "off function")

    def test_plain_product_manager_needs_pay(self):
        self.check("Product Manager", True, "needs_pay")
        self.check("Product Manager, Payments", True, "needs_pay")

    def test_product_owner_is_held_for_pay(self):
        # Excluded only by a term listed in pay_override.unexclude
        self.check("Senior Product Owner", True, "needs_pay")

    def test_pay_override(self):
        self.assertTrue(F.pay_ok(P("Product Manager", salary_min=180000, salary_max=210000), FILTERS))
        self.assertFalse(F.pay_ok(P("Product Manager", salary_min=140000, salary_max=170000), FILTERS))
        self.assertFalse(F.pay_ok(P("Product Manager"), FILTERS), "no posted pay is no proof")


class LocationFilter(unittest.TestCase):
    def check(self, loc, ok, remote=None):
        got = F.location_ok(P(location=loc, remote=remote), FILTERS)
        self.assertEqual(got[0], ok, f"{loc}: {got}")
        return got

    def test_remote_us_passes(self):
        self.check("Remote (US)", True)
        self.check("United States", True)
        self.check("Anywhere", True)

    def test_commutable_city_passes_only_in_its_state(self):
        self.check("Denver, CO (Hybrid)", True)
        self.check("Aurora, Colorado", True)
        self.check("Aurora, IL", False)

    def test_foreign_and_onsite_elsewhere_fail(self):
        self.assertEqual(self.check("London, United Kingdom", False)[1], "outside US")
        self.assertEqual(self.check("Remote - Canada", False)[1], "outside US")
        self.assertEqual(self.check("Austin, TX", False)[1], "onsite or hybrid outside commute area")

    def test_canada_named_by_province_city_or_currency_fails(self):
        for loc in ("Remote, Ontario", "Remote - Mississauga, Ontario", "Remote (CAD)",
                    "Calgary, AB (Remote)", "Remote - British Columbia", "Kitchener, ON - Remote"):
            self.assertEqual(self.check(loc, False, remote=True)[1], "outside US", loc)

    def test_canada_words_do_not_catch_us_places(self):
        self.check("Remote, Ottawa, KS", True, remote=True)
        self.check("Remote - New Brunswick, NJ", True, remote=True)
        self.check("Remote; Toronto, Canada; United States", True, remote=True)

    def test_india_does_not_match_indiana(self):
        self.check("Remote, Indianapolis, Indiana", True)

    def test_unclear_location_passes_with_flag(self):
        p = P(location="3 Locations")
        self.assertTrue(F.location_ok(p, FILTERS)[0])
        self.assertIn("location_unclear", p.flags)


class SalaryAndRecency(unittest.TestCase):
    def test_below_floor_fails(self):
        ok, why = F.salary_ok(P(salary_min=120000, salary_max=150000), FILTERS)
        self.assertFalse(ok)
        self.assertIn("150,000", why)

    def test_no_pay_is_flagged_not_dropped(self):
        p = P()
        self.assertTrue(F.salary_ok(p, FILTERS)[0])
        self.assertIn("no_salary_signal", p.flags)
        q = P("VP of Product")
        F.salary_ok(q, FILTERS)
        self.assertIn("salary_signal_from_title", q.flags)

    def test_recent_enough(self):
        now = dt.datetime.now(dt.timezone.utc)
        since = now - dt.timedelta(days=2)
        self.assertTrue(F.recent_enough(P(posted_at=(now - dt.timedelta(days=1)).isoformat()), since))
        self.assertFalse(F.recent_enough(P(posted_at=(now - dt.timedelta(days=5)).isoformat()), since))
        self.assertTrue(F.recent_enough(P(posted_at=""), since), "no date passes")
        self.assertTrue(F.recent_enough(P(posted_at=since.date().isoformat()), since), "date only compares by day")
        self.assertTrue(F.recent_enough(P(posted_at="not a date"), since))


class History(unittest.TestCase):
    HIST = [{"company": "Northbeam Payments", "title": "Director of Product", "status": "applied", "date": "2026-11"}]

    def test_repeat_posting_matches(self):
        p = P("Director, Product", company="Northbeam Payments")
        self.assertIsNotNone(F.history_flags(p, self.HIST))
        self.assertIn("already_applied_company", p.flags)

    def test_level_words_alone_do_not_make_a_repeat(self):
        """Dec 9, 2026: two roles were skipped as already applied on "Senior Director" alone."""
        hist = [{"company": "Northbeam Payments", "title": "Senior Director, Product Strategy and Operations",
                 "status": "applied", "date": "2026-11-30"}]
        for title in ("Senior Director, Product Implementation", "Senior Director, Business Operations"):
            p = P(title, company="Northbeam Payments")
            self.assertIsNone(F.history_flags(p, hist), title)
            self.assertIn("already_applied_company", p.flags)
        for title in ("Sr. Director, Product Strategy & Operations", "Senior Director - Product Strategy and Operations (Remote)"):
            self.assertIsNotNone(F.history_flags(P(title, company="Northbeam Payments"), hist), title)

    def test_other_role_at_same_company_only_flags(self):
        p = P("Head of Customer Success", company="Northbeam Payments")
        self.assertIsNone(F.history_flags(p, self.HIST))
        self.assertIn("already_applied_company", p.flags)

    def test_same_company_ignores_legal_suffixes(self):
        self.assertTrue(F.same_company("Northwind Pay, Inc.", "Northwind Pay"))
        self.assertTrue(F.same_company("Brightledger Technologies", "Brightledger"))
        self.assertFalse(F.same_company("Acme", "Acme Health"), "short names need an exact match")


if __name__ == "__main__":
    unittest.main()
