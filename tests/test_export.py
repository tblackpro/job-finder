"""The public portfolio export carries no personal data, and the workbench
carries the current rubric."""
import importlib.util
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@unittest.skipUnless((REPO / "scripts" / "export_public.py").exists(), "the export runs from the private repository")
class PublicExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.target = Path(tempfile.mkdtemp(prefix="jobfinder-export-")) / "public"
        cls.result = subprocess.run([sys.executable, str(REPO / "scripts" / "export_public.py"), str(cls.target)],
                                    capture_output=True, text=True, encoding="utf-8")
        cls.ex = load_script("export_public")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.target.parent, ignore_errors=True)

    def files(self):
        return [p for p in self.target.rglob("*") if p.is_file()]

    def test_export_succeeds(self):
        self.assertEqual(self.result.returncode, 0, self.result.stdout + self.result.stderr)
        self.assertIn("no personal markers found", self.result.stdout)

    def test_no_personal_markers_anywhere(self):
        for p in self.files():
            if p.suffix.lower() in self.ex.BINARY:
                continue
            low = p.read_text(encoding="utf-8").lower()
            for word in self.ex.forbidden():
                with self.subTest(file=str(p.relative_to(self.target)), word=word):
                    self.assertIsNone(re.search(r"(?<![a-z])" + re.escape(word) + r"(?![a-z])", low))

    def test_no_ids_emails_or_private_folders(self):
        pat = re.compile(r"[\w.+-]+@[\w-]+\.[a-z]{2,}|claude\.ai/artifact/\w+|"
                         r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|trig_0\w+|env_0\w+|C:\\\\Users", re.I)
        for p in self.files():
            if p.suffix.lower() in self.ex.BINARY:
                continue
            hits = [m for m in pat.findall(p.read_text(encoding="utf-8"))
                    if "noreply@" not in m and not m.lower().endswith("@example.com")]   # reserved for examples
            self.assertEqual(hits, [], str(p.relative_to(self.target)))
        names = {p.relative_to(self.target).parts[0] for p in self.files()}
        self.assertNotIn("data", names)
        self.assertNotIn("out", names)
        self.assertEqual(sorted(p.name for p in (self.target / "profiles").iterdir()), ["_template", "example"],
                         "only the template and the fictional example profile")
        self.assertTrue((self.target / "profiles" / "example" / "profile.md").exists())

    def test_readme_sections_filled_and_screenshots_present(self):
        readme = (self.target / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("<!--", readme, "every marker was filled")
        for h in ("## Summary", "## Features", "### Job Search Workbench", "## Status", "## Backlog"):
            self.assertIn(h, readme)
        self.assertNotIn("Backlog estimates", readme, "estimates stay private")
        for img in re.findall(r"\]\((docs/screenshots/[^)]+)\)", readme):
            self.assertTrue((self.target / img).exists(), img)

    def test_pages_use_placeholders(self):
        for page in ("dashboard/index.html", "dashboard/evaluate.html"):
            text = (self.target / page).read_text(encoding="utf-8")
            self.assertTrue("YOUR_" in text, page)


class EvaluatePageRubric(unittest.TestCase):
    def test_page_carries_the_current_rubric_and_schema(self):
        r = subprocess.run([sys.executable, str(REPO / "scripts" / "build_evaluate.py"), "--check"],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless((REPO / "scripts" / "export_public.py").exists(), "the export runs from the private repository")
class OtherProfilesMarkers(unittest.TestCase):
    """Backlog 1h: the export knows every profile's personal details."""
    def setUp(self):
        self.ex = load_script("export_public")
        self.root = Path(tempfile.mkdtemp(prefix="jobfinder-markers-"))
        (self.root / "config").mkdir()
        (self.root / "config" / "settings.toml").write_text('active_profile = "main"\n', encoding="utf-8")
        for name in ("main", "_template", "jordan"):
            (self.root / "profiles" / name).mkdir(parents=True)
        # Built at run time, so this file itself holds no address the export test would flag
        self.email = "jordan.rivers" + "@" + "mail.test"
        (self.root / "profiles" / "jordan" / "resume.md").write_text(
            f"Jordan Rivers\n{self.email}\nhelper@example.com\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_profile_without_markers_is_refused(self):
        words, missing = self.ex.profile_markers(self.root)
        self.assertEqual(missing, ["jordan"])
        self.assertIn("jordan", words, "the folder name")
        self.assertIn(self.email, words, "emails in its documents")
        self.assertNotIn("helper@example.com", words)

    def test_listed_markers_are_forbidden(self):
        (self.root / "profiles" / "jordan" / "settings.toml").write_text(
            '[private]\nmarkers = ["Jordan Rivers", "555-0142", "Boise"]\n', encoding="utf-8")
        words, missing = self.ex.profile_markers(self.root)
        self.assertEqual(missing, [])
        for w in ("jordan rivers", "555-0142", "boise"):
            self.assertIn(w, words)
        self.assertIn("boise", self.ex.forbidden(self.root))


class ProfileMenuBlanked(unittest.TestCase):
    def test_dashboard_profile_list_is_emptied(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("export_public", Path(__file__).resolve().parent.parent / "scripts" / "export_public.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        text = ("  const JD_PROFILE = '';\n  const JD_PROFILES = [];\n  (function jdProfileMenu() {")
        for pat, new in mod.REPLACE_RE:
            text = pat.sub(new, text)
        self.assertEqual(text, "  const JD_PROFILE = '';\n  const JD_PROFILES = [];\n  (function jdProfileMenu() {")
