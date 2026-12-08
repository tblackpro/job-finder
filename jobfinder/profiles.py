"""Manage profiles besides the main one (Backlog 1a, 1d, 1h).

  python -m jobfinder profiles list             every profile, its state and folders
  python -m jobfinder profiles local NAME       keep NAME's documents and results out of git
  python -m jobfinder profiles disable NAME     scheduled searches skip NAME; everything stays
  python -m jobfinder profiles enable NAME      searched on schedule again
  python -m jobfinder profiles remove NAME --yes
                                                delete NAME's documents, roles and results

A one time scan (Backlog 1c) keeps the job seeker's documents on this PC only:
`local` puts a .gitignore holding "*" in profiles/NAME and data/profiles/NAME,
so git never sees them. A scheduled profile needs its documents in the private
repository for cloud runs; removing one that was committed leaves the files in
git history, and remove says so and how to rewrite it. It never rewrites
history itself. The tracker Sheet and dashboard are artifacts: remove names
them for the session to delete, with the user's yes for each.

The main profile cannot be disabled, made local or removed here.
"""
from __future__ import annotations

import re
import shutil
import subprocess

from .config import MAIN_DATA, MAIN_OUT, MAIN_PROFILE, NAME_OK, ROOT, list_profiles, load_settings, rel

IGNORE_ALL = "# Kept on this PC only (python -m jobfinder profiles local): git ignores this folder.\n*\n"


def folders(name: str) -> list:
    return [ROOT / "profiles" / name, MAIN_DATA / "profiles" / name, MAIN_OUT / "profiles" / name]


def _check(name: str, log) -> bool:
    if not NAME_OK.match(name or ""):
        log(f"Not a profile name: {name!r}")
        return False
    if name == MAIN_PROFILE:
        log(f"{name} is the main profile (active_profile in config/settings.toml); it cannot be changed here")
        return False
    if not (ROOT / "profiles" / name).is_dir():
        log(f"No profile folder {rel(ROOT / 'profiles' / name)}")
        return False
    return True


def is_local(name: str) -> bool:
    return (ROOT / "profiles" / name / ".gitignore").exists()


def make_local(name: str, log=print) -> int:
    if not _check(name, log):
        return 1
    for d in folders(name)[:2]:
        d.mkdir(parents=True, exist_ok=True)
        (d / ".gitignore").write_text(IGNORE_ALL, encoding="utf-8")
    tracked = _tracked(name)
    log(f"{name}: documents and roles kept on this PC only ({rel(folders(name)[0])}, {rel(folders(name)[1])})")
    if tracked:
        log(f"  {len(tracked)} of its files are already in git; `git rm -r --cached` them to stop tracking, "
            "and see `profiles remove` for their history")
    return 0


def set_enabled(name: str, enabled: bool, log=print) -> int:
    if not _check(name, log):
        return 1
    path = ROOT / "profiles" / name / "settings.toml"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    line = f"enabled = {'true' if enabled else 'false'}"
    # Top level keys come before the first [section]
    m = re.search(r"(?m)^\s*\[", text)
    head, rest = (text[:m.start()], text[m.start():]) if m else (text, "")
    if re.search(r"(?m)^enabled\s*=.*$", head):
        head = re.sub(r"(?m)^enabled\s*=.*$", line, head, count=1)
    else:
        head = (head.rstrip("\n") + "\n" if head.strip() else "") + line + "\n" + ("\n" if rest else "")
    path.write_text(head + rest, encoding="utf-8")
    log(f"{name}: {'enabled, searched on schedule' if enabled else 'disabled; scheduled searches skip it, nothing deleted'}")
    return 0


def _tracked(name: str) -> list[str]:
    """Files of this profile git tracks now."""
    try:
        r = subprocess.run(["git", "ls-files", "--", f"profiles/{name}", f"data/profiles/{name}"],
                           cwd=ROOT, capture_output=True, text=True, timeout=30)
        return [x for x in r.stdout.splitlines() if x.strip()]
    except (OSError, subprocess.SubprocessError):
        return []


def _in_history(name: str) -> bool:
    """Whether any commit ever held this profile's files."""
    try:
        r = subprocess.run(["git", "log", "--all", "--format=%h", "-1", "--", f"profiles/{name}", f"data/profiles/{name}"],
                           cwd=ROOT, capture_output=True, text=True, timeout=60)
        return bool(r.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return False


def remove(name: str, yes: bool = False, log=print) -> int:
    if not _check(name, log):
        return 1
    tracker = load_settings(name).get("tracker") or {}
    there = [d for d in folders(name) if d.exists()]
    if not yes:
        log(f"Would delete {', '.join(rel(d) for d in there)}. Run again with --yes once the user agrees.")
        return 1
    in_history = _in_history(name)
    for d in there:
        shutil.rmtree(d)
    log(f"{name}: deleted {', '.join(rel(d) for d in there)}")
    if tracker.get("sheet_id") or tracker.get("dashboard_id"):
        log("  Its artifacts are not deleted here. Ask the user before deleting each: "
            + ", ".join(f"{k} {v}" for k, v in tracker.items() if k in ("sheet_id", "dashboard_id") and v))
    if in_history:
        log("  Its files are still in git history. Commit this removal; to erase them from history too, with "
            "the user's yes, rewrite it (git filter-repo --invert-paths --path profiles/" + name
            + " --path data/profiles/" + name + ") and force push. That changes every later commit's id.")
    return 0


DRAFT_NOTE = ("# DRAFT for a new profile: Claude rewrites the titles, pay floor and locations from\n"
              "# this job seeker's resume, and they say yes before the first scan (CLAUDE.md,\n"
              "# Adding a profile). Until then these are the example profile's values.\n\n")


def add(name: str, local: bool = False, one_time: bool = False, log=print) -> int:
    """profiles/NAME from _template, with a draft filters.toml to rewrite."""
    if not NAME_OK.match(name or ""):
        log(f"Not a profile name: {name!r} (lower case letters, digits, - and _)")
        return 1
    path = ROOT / "profiles" / name
    if path.exists() or name == MAIN_PROFILE:
        log(f"{rel(path)} already exists")
        return 1
    shutil.copytree(ROOT / "profiles" / "_template", path)
    example = next((p for p in (ROOT / "public" / "profiles" / "example" / "filters.toml",
                                ROOT / "profiles" / "example" / "filters.toml",
                                ROOT / "profiles" / MAIN_PROFILE / "filters.toml") if p.exists()), None)
    if example:
        (path / "filters.toml").write_text(DRAFT_NOTE + example.read_text(encoding="utf-8"), encoding="utf-8")
    if one_time:
        st = path / "settings.toml"
        st.write_text(st.read_text(encoding="utf-8").replace("one_time = false", "one_time = true", 1), encoding="utf-8")
    log(f"Made {rel(path)}: add the job seeker's documents, their [private] markers and a drafted filters.toml")
    if local:
        return make_local(name, log)
    return 0


def show(log=print) -> int:
    for p in list_profiles():
        state = "main" if p["main"] else ("one time" if p["one_time"] else "enabled" if p["enabled"] else "disabled")
        where = "this PC only" if not p["main"] and is_local(p["name"]) else "in git"
        log(f"{p['name']:<16} {state:<9} {where:<13} {p['data']}")
    return 0
