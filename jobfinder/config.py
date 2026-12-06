"""Load app settings and the active profile."""
from __future__ import annotations

import csv
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = ROOT / "out"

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
            p = self.path / fname
            if p.exists():
                docs.append((fname, p.read_text(encoding="utf-8")))
        return docs


def load_settings() -> dict:
    with open(ROOT / "config" / "settings.toml", "rb") as f:
        return tomllib.load(f)


def load_profile(name: str | None = None) -> Profile:
    settings = load_settings()
    name = name or settings["active_profile"]
    path = ROOT / "profiles" / name
    if not path.is_dir():
        raise SystemExit(f"Profile folder not found: {path}")
    with open(path / "filters.toml", "rb") as f:
        filters = tomllib.load(f)
    companies = []
    if (path / "companies.toml").exists():
        with open(path / "companies.toml", "rb") as f:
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
