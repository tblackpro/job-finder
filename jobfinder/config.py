"""Load app settings and the active profile.

Profiles are kept apart by folder. The main profile (settings.toml
active_profile) keeps data/ and out/; any other profile, chosen with
`python -m jobfinder --profile NAME ...` (or JOBFINDER_PROFILE), gets
data/profiles/NAME/ and out/profiles/NAME/ for its roles, run log, statuses,
lookback windows, inbox and context updates. One process serves one profile:
every module builds its paths from DATA and OUT when it is imported.

Company list (Backlog 1i): a profile's settings.toml company_list is "main"
(the default) or "own". With "main" it searches the main Companies tab, read
only: the snapshot and company records in MAIN_DATA are written by the main
profile's runs alone. With "own" its Companies tab lives in its own tracker
Sheet and works exactly like the main one, with its snapshot, failure counts and
lookups in its own DATA and OUT (COMPANY_DATA, COMPANY_OUT); the main profile's
lookup records are read as well, so a company main already looked up needs no
new lookup. companies.toml (the technical settings) is always the main
profile's. The Workday cache is the main profile's alone: it holds only the
main profile's title matches.
A profile's own settings.toml (in its profile folder) overrides settings
section by section; [tracker] is never inherited, so no profile writes
another's Sheet or reads another's inbox.
"""
from __future__ import annotations

import csv
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAIN_DATA = ROOT / "data"
MAIN_OUT = ROOT / "out"
NAME_OK = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")


def _settings_file() -> dict:
    with open(ROOT / "config" / "settings.toml", "rb") as f:
        return tomllib.load(f)


MAIN_PROFILE = _settings_file()["active_profile"]


def _chosen() -> str:
    name = (os.environ.get("JOBFINDER_PROFILE") or "").strip() or MAIN_PROFILE
    if not NAME_OK.match(name):
        raise SystemExit(f"Not a profile name: {name!r} (lower case letters, digits, - and _)")
    return name


PROFILE_NAME = _chosen()
IS_MAIN = PROFILE_NAME == MAIN_PROFILE
DATA = MAIN_DATA if IS_MAIN else MAIN_DATA / "profiles" / PROFILE_NAME
OUT = MAIN_OUT if IS_MAIN else MAIN_OUT / "profiles" / PROFILE_NAME


def rel(p: Path) -> str:
    """A path as the session sees it, from the repository root (for messages)."""
    try:
        return Path(p).relative_to(ROOT).as_posix()
    except ValueError:
        return str(p)

# Profile files the evaluator reads, in order. Later files win on conflict.
PROFILE_DOCS = ["context_brief.txt", "profile.md", "resume.md", "evaluation_notes.md", "overrides.md"]


@dataclass
class Profile:
    name: str
    path: Path
    filters: dict
    companies: list[dict]
    history: list[dict]
    toml_companies: list[dict] | None = None   # companies.toml before the Sheet's decisions

    def documents(self) -> list[tuple[str, str]]:
        docs = []
        for fname in PROFILE_DOCS:
            if fname == "overrides.md":   # the workbench's context updates come before the overrides
                extra = DATA / "context_updates.md"
                if extra.exists():
                    docs.append(("context_updates.md", extra.read_text(encoding="utf-8")))
            p = self.path / fname
            if p.exists():
                docs.append((fname, p.read_text(encoding="utf-8")))
        return docs


def load_settings(name: str | None = None) -> dict:
    """config/settings.toml, with the profile's own settings.toml over it
    section by section. Only the main profile uses the main [tracker]."""
    settings = _settings_file()
    name = name or PROFILE_NAME
    if name == MAIN_PROFILE:
        return settings
    settings.pop("tracker", None)
    own = ROOT / "profiles" / name / "settings.toml"
    if own.exists():
        with open(own, "rb") as f:
            for k, v in tomllib.load(f).items():
                if isinstance(v, dict) and isinstance(settings.get(k), dict):
                    settings[k] = {**settings[k], **v}
                else:
                    settings[k] = v
    settings.setdefault("tracker", {})
    return settings


def company_list(name: str | None = None) -> str:
    """"own" when the profile keeps its own Companies tab, else "main". The main
    profile's own list is the main list."""
    name = name or PROFILE_NAME
    if name == MAIN_PROFILE:
        return "main"
    return "own" if str(load_settings(name).get("company_list", "main")).strip().lower() == "own" else "main"


def workday_enabled(name: str | None = None) -> bool:
    """Whether the profile's fetch reads Workday companies: [search] workday in
    its settings.toml. On for the main profile unless config/settings.toml turns
    it off; off for any other profile until its own settings.toml turns it on
    (never inherited from the main settings)."""
    name = name or PROFILE_NAME
    if name == MAIN_PROFILE:
        return bool((_settings_file().get("search") or {}).get("workday", True))
    own = ROOT / "profiles" / name / "settings.toml"
    if not own.exists():
        return False
    with open(own, "rb") as f:
        return bool((tomllib.load(f).get("search") or {}).get("workday", False))


# Whose Companies tab this process searches, and where its records live
OWN_COMPANIES = company_list() == "own"
COMPANY_DATA = DATA if OWN_COMPANIES else MAIN_DATA
COMPANY_OUT = OUT if OWN_COMPANIES else MAIN_OUT
# This process may write company records and its Companies tab (the main profile, or a profile with its own list)
COMPANY_WRITER = IS_MAIN or OWN_COMPANIES


def list_profiles() -> list[dict]:
    """Every profile folder (not _template): name, main, enabled, one_time and
    where its files live. The main profile is always enabled and never one time."""
    out = []
    for path in sorted((ROOT / "profiles").iterdir()):
        name = path.name
        if not path.is_dir() or name.startswith("_") or not NAME_OK.match(name):
            continue
        main = name == MAIN_PROFILE
        s = {} if main else load_settings(name)
        out.append({"name": name, "main": main,
                    "enabled": True if main else bool(s.get("enabled", True)),
                    "one_time": False if main else bool(s.get("one_time", False)),
                    "company_list": company_list(name),
                    "workday": workday_enabled(name),
                    "data": rel(MAIN_DATA if main else MAIN_DATA / "profiles" / name),
                    "out": rel(MAIN_OUT if main else MAIN_OUT / "profiles" / name)})
    return out


def load_profile(name: str | None = None) -> Profile:
    name = name or PROFILE_NAME
    if name != PROFILE_NAME:
        raise SystemExit(f"This process serves profile {PROFILE_NAME!r}; run with --profile {name}")
    path = ROOT / "profiles" / name
    if not path.is_dir():
        raise SystemExit(f"Profile folder not found: {path}")
    with open(path / "filters.toml", "rb") as f:
        filters = tomllib.load(f)
    companies = []
    # companies.toml is the main profile's for every profile (technical settings);
    # the Companies tab it is merged with is the main one or the profile's own
    cpath = ROOT / "profiles" / MAIN_PROFILE / "companies.toml"
    if cpath.exists():
        with open(cpath, "rb") as f:
            companies = tomllib.load(f).get("company", [])
    history = []
    if (path / "history.csv").exists():
        with open(path / "history.csv", newline="", encoding="utf-8") as f:
            history = list(csv.DictReader(f))
    # Roles worked through in the tracker Sheet count as history too
    from .tracker_status import history_rows
    history += history_rows()
    # The tracker Sheet's Companies tab decides who is searched (see companies.py)
    from .companies import merge
    return Profile(name, path, filters, merge(companies), history, companies)
