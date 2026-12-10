"""A throwaway copy of the app for tests.

Every module keeps its paths (data/, out/, config/, profiles/) as constants
under the package's parent folder, so tests never import the real package.
A Sandbox copies jobfinder/ and evaluator/ into a temp folder with a test
settings file and the fictional example profile, then imports that copy fresh.
Nothing a test does can reach the real data/ or out/, and no test uses the
network: fetchers are replaced with canned postings.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import importlib
import io
import json
import os
import shutil
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
# The fictional example profile: public/profiles/example in the private repo,
# profiles/example in the public one
EXAMPLE = next(p for p in (REPO / "public" / "profiles" / "example", REPO / "profiles" / "example") if p.is_dir())

# A second fictional job seeker, unlike the example in field, pay and city
SECOND = REPO / "tests" / "fixtures" / "second_profile"

MODULES = ["config", "models", "filters", "http", "sources", "store", "pipeline", "sheet",
           "evaluate", "inbox", "tracker_status", "archive", "companies", "discover",
           "workday_cache", "profiles", "lock", "sources_extra", "__main__"]

SETTINGS = """active_profile = "example"
time_zone = "America/Denver"
utc_offset_hours = -7

[tracker]
sheet_id = ""
sheet_url = ""

[evaluator]
mode = "plan"
api_model = "claude-opus-5-5"
api_effort = "medium"
api_max_postings_per_run = 40
"""

COMPANIES = """[[company]]
name = "Northwind Pay"
ats = "greenhouse"
board = "northwind"

[[company]]
name = "Brightledger"
ats = "ashby"
board = "brightledger"

[[company]]
name = "Fernhill Bank"
ats = "lever"
board = "fernhill"

[[company]]
name = "Northbeam Payments"
ats = "greenhouse"
board = "northbeam"

[[company]]
name = "Quillstone"
ats = "workday"
host = "quillstone.wd1.myworkdayjobs.com"
tenant = "quillstone"
site = "Careers"
"""


class _Out(io.StringIO):
    """stdout stand-in; main() calls sys.stdout.reconfigure."""
    def reconfigure(self, **kw):
        pass


def _purge():
    for name in list(sys.modules):
        if name == "jobfinder" or name.startswith("jobfinder."):
            del sys.modules[name]


class Sandbox:
    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="jobfinder-test-"))
        shutil.copytree(REPO / "jobfinder", self.root / "jobfinder",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(REPO / "evaluator", self.root / "evaluator")
        (self.root / "config").mkdir()
        (self.root / "config" / "settings.toml").write_text(SETTINGS, encoding="utf-8")
        shutil.copytree(EXAMPLE, self.root / "profiles" / "example")
        self.profile = self.root / "profiles" / "example"
        (self.profile / "companies.toml").write_text(COMPANIES, encoding="utf-8")
        self._filters = (self.profile / "filters.toml").read_text(encoding="utf-8")
        self.data = self.root / "data"
        self.out = self.root / "out"
        self._saved_path = list(sys.path)
        self._saved_env = os.environ.pop("JOBFINDER_PROFILE", None)
        self.extra_profiles: list[str] = []
        sys.path.insert(0, str(self.root))
        self._import()

    def _import(self):
        _purge()
        self.jf = types.SimpleNamespace(**{
            (m if m != "__main__" else "main"): importlib.import_module("jobfinder." + m) for m in MODULES})
        assert Path(self.jf.config.ROOT) == self.root, "the sandbox imported the real package"

    # ---- profiles ------------------------------------------------------------
    def add_profile(self, name: str, settings: str | None = None) -> Path:
        """A second job seeker: the fictional fixture in tests/fixtures/second_profile
        (customer success and implementation, Columbus, OH; companies come from the
        main profile). settings replaces its settings.toml when given."""
        path = self.root / "profiles" / name
        shutil.copytree(SECOND, path)
        if settings is not None:
            (path / "settings.toml").write_text(settings, encoding="utf-8")
        self.extra_profiles.append(name)
        return path

    def use_profile(self, name: str | None):
        """Import the package again serving this profile (None: the main one),
        as `python -m jobfinder --profile NAME` does."""
        if name:
            os.environ["JOBFINDER_PROFILE"] = name
        else:
            os.environ.pop("JOBFINDER_PROFILE", None)
        self._import()

    # ---- lifecycle -----------------------------------------------------------
    def reset(self):
        """Empty data/ and out/ and restore the fixture companies, between tests."""
        if os.environ.get("JOBFINDER_PROFILE"):
            self.use_profile(None)
        for name in self.extra_profiles:
            shutil.rmtree(self.root / "profiles" / name, ignore_errors=True)
        self.extra_profiles = []
        for d in (self.data, self.out):
            shutil.rmtree(d, ignore_errors=True)
        (self.profile / "companies.toml").write_text(COMPANIES, encoding="utf-8")
        (self.profile / "filters.toml").write_text(self._filters, encoding="utf-8")
        (self.root / "config" / "settings.toml").write_text(SETTINGS, encoding="utf-8")

    def close(self):
        _purge()
        os.environ.pop("JOBFINDER_PROFILE", None)
        if self._saved_env is not None:
            os.environ["JOBFINDER_PROFILE"] = self._saved_env
        sys.path[:] = self._saved_path
        shutil.rmtree(self.root, ignore_errors=True)

    # ---- helpers -------------------------------------------------------------
    def cli(self, *args) -> tuple[int, str]:
        """Run `python -m jobfinder <args>` in process; returns (exit code, output)."""
        buf = _Out()
        with contextlib.redirect_stdout(buf), mock.patch("time.sleep"):
            rc = self.jf.main.main([str(a) for a in args])
        return rc, buf.getvalue()

    def write_json(self, rel: str, data) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, indent=1), encoding="utf-8")
        return p

    def read_json(self, rel: str):
        return json.loads((self.root / rel).read_text(encoding="utf-8"))

    def exists(self, rel: str) -> bool:
        return (self.root / rel).exists()

    def set_setting(self, section: str, key: str, value):
        """Add one value to config/settings.toml, with its [section] if needed.
        reset() restores the file."""
        p = self.root / "config" / "settings.toml"
        text = p.read_text(encoding="utf-8")
        line = f"{key} = {value!r}" if isinstance(value, str) else f"{key} = {value}"
        head = f"[{section}]\n"
        if head in text:
            text = text.replace(head, head + line + "\n", 1)
        else:
            text = text.rstrip() + "\n\n" + head + line + "\n"
        p.write_text(text, encoding="utf-8")

    def set_filter(self, section: str, key: str, value: str):
        """Change one line of the example filters.toml, e.g. ("search", "max_new_per_run", "2")."""
        p = self.profile / "filters.toml"
        lines, sect, done = p.read_text(encoding="utf-8").splitlines(), None, False
        for i, line in enumerate(lines):
            s = line.strip()
            if s.startswith("["):
                sect = s.strip("[]")
            elif sect == section and s.split("=")[0].strip() == key:
                lines[i] = f"{key} = {value}"
                done = True
        assert done, f"{section}.{key} not in filters.toml"
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def feeds(self, by_company: dict[str, list] | None = None, failing: dict[str, str] | None = None,
              detail=None):
        """Replace every fetcher: each company gets the postings listed for it
        (none if unlisted); companies in `failing` raise FetchError with that text."""
        jf = self.jf
        by_company, failing = by_company or {}, failing or {}

        def fake(co, terms, since_days=None):
            if co["name"] in failing:
                raise jf.http.FetchError(failing[co["name"]])
            return [p.__class__(**p.to_dict()) for p in by_company.get(co["name"], [])]

        fetchers = {k: fake for k in jf.sources.FETCHERS}
        details = {k: (detail or (lambda p, co: None)) for k in jf.sources.DETAIL}
        return _patch_feeds(jf, fetchers, details)

    def posting(self, company, title, location="Remote (US)", days_ago=1, lo=None, hi=None, **kw):
        when = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_ago)).isoformat(timespec="seconds")
        slug = (company + title).lower().replace(" ", "-").replace(",", "")
        return self.jf.models.Posting(
            source=kw.pop("source", "greenhouse"), company=company, title=title, location=location,
            url=kw.pop("url", f"https://example.com/jobs/{slug}"), ext_id=slug, posted_at=when,
            salary_min=lo, salary_max=hi, salary_text=f"${lo:,.0f} to ${hi:,.0f}" if lo else "",
            description=kw.pop("description", f"{title} at {company}. Lead a team."), **kw)

    @staticmethod
    def evaluation(key: str, rec: str = "apply", cold: float = 6.5, overall: float = 7.5) -> dict:
        ok = {"status": "pass", "note": "ok"}
        return {
            "dedup_key": key, "title": "t", "company": "c",
            "scores": {"overall": overall, "cold": cold, "warm": cold + 1.5},
            "filters": {k: dict(ok) for k in ("location", "salary", "seniority", "travel", "hours", "function")},
            "maps": ["a match"], "gaps": {"bridgeable": [], "provable": [], "structural": []},
            "culture": "fine", "recommendation": rec, "salary_ask": "$210,000",
            "conditions": [], "flags": [], "fit_summary": "Fits well.", "gap_note": "",
        }


@contextlib.contextmanager
def _patch_feeds(jf, fetchers, details):
    with mock.patch.dict(jf.sources.FETCHERS, fetchers), mock.patch.dict(jf.sources.DETAIL, details), \
            mock.patch("time.sleep"):
        yield
