"""The public portfolio export carries no personal data, and the evaluate page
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
            for word in self.ex.FORBIDDEN:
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
        for h in ("## Summary", "## Features", "### Evaluate a Posting page", "## Status", "## Backlog"):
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
