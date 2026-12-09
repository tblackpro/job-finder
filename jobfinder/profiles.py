"""Manage profiles besides the main one (Backlog 1a, 1d, 1e, 1g, 1h, 1i).

  python -m jobfinder profiles list             every profile, its state and folders
  python -m jobfinder profiles local NAME       keep NAME's documents and results out of git
  python -m jobfinder profiles disable NAME     scheduled searches skip NAME; everything stays
  python -m jobfinder profiles enable NAME      searched on schedule again
  python -m jobfinder profiles remove NAME --yes
                                                delete NAME's documents, roles and results
  python -m jobfinder profiles companies NAME own|main
                                                NAME keeps its own Companies tab (a copy of the
                                                main list to start), or goes back to the main one
  python -m jobfinder profiles scheduled [FILE]  which profiles this search covers, from the
                                                prompt's JOBFINDER_PROFILES block (out/inbox.txt)
  python -m jobfinder profiles registry         the workbench's profile list, as JSON for its
                                                db private/profiles (a home PC session writes it)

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

from .config import (MAIN_DATA, MAIN_OUT, MAIN_PROFILE, NAME_OK, ROOT, company_list, list_profiles,
                     load_settings, rel)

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


def _set_top(name: str, k: str, line: str) -> None:
    """Set one top level key of profiles/NAME/settings.toml (before the first [section])."""
    path = ROOT / "profiles" / name / "settings.toml"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    m = re.search(r"(?m)^\s*\[", text)
    head, rest = (text[:m.start()], text[m.start():]) if m else (text, "")
    pat = rf"(?m)^{re.escape(k)}\s*=.*$"
    if re.search(pat, head):
        head = re.sub(pat, lambda _: line, head, count=1)
    else:
        head = (head.rstrip("\n") + "\n" if head.strip() else "") + line + "\n" + ("\n" if rest else "")
    path.write_text(head + rest, encoding="utf-8")


def set_enabled(name: str, enabled: bool, log=print) -> int:
    if not _check(name, log):
        return 1
    _set_top(name, "enabled", f"enabled = {'true' if enabled else 'false'}")
    log(f"{name}: {'enabled, searched on schedule' if enabled else 'disabled; scheduled searches skip it, nothing deleted'}")
    return 0


# ---- company list (Backlog 1i) ----------------------------------------------

# Files of the main Companies tab snapshot a new own list starts from. Failure
# counts, the no-roles clocks and lookups are not copied: the profile counts its
# own, and it reads the main profile's lookups anyway.
SNAPSHOT_FILE = "companies_sheet.json"


def set_company_list(name: str, which: str, log=print) -> int:
    """own: NAME keeps its own Companies tab in its own tracker Sheet, starting as
    a copy of the main list (the snapshot here, the tab by the steps printed).
    main: NAME searches the main Companies tab again; its own files stay."""
    import json
    if not _check(name, log):
        return 1
    if which not in ("own", "main"):
        log("Choose own or main")
        return 2
    tracker = load_settings(name).get("tracker") or {}
    _set_top(name, "company_list", f'company_list = "{which}"')
    data = MAIN_DATA / "profiles" / name
    if which == "main":
        log(f"{name}: searches the main Companies tab again (read only). Its own tab and "
            f"{rel(data / SNAPSHOT_FILE)} stay as they were; delete the tab in its Sheet if it is not wanted.")
        log("  Then write the registry again (profiles registry) to the workbench's db private/profiles.")
        return 0
    main_snap = MAIN_DATA / SNAPSHOT_FILE
    if main_snap.exists():
        snap = json.loads(main_snap.read_text(encoding="utf-8"))
        # Another Sheet: its revisions are its own, so the first run reads the tab
        for k in ("read_revision", "clean_revision"):
            snap.pop(k, None)
        snap["copied_from_main"] = snap.get("read_at")
        data.mkdir(parents=True, exist_ok=True)
        (data / SNAPSHOT_FILE).write_text(json.dumps(snap, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        log(f"{name}: its own company list, a copy of the main list ({len(snap.get('rows', []))} rows) in "
            f"{rel(data / SNAPSHOT_FILE)}")
    else:
        log(f"{name}: its own company list. The main profile has no Companies tab snapshot yet, so its "
            "first run reads its own tab as it is")
    main = load_settings(MAIN_PROFILE).get("tracker") or {}
    sheet = tracker.get("sheet_id")
    log("Make its Companies tab, a copy of the main one, with the Claude Docs connector (guide topic.sheets first):")
    log(f"  1. Main Sheet (project {main.get('sheet_id') or '<main sheet_id>'}): readSheets, then readCells "
        "Companies A1:J<last row> in parts of 2,000 rows.")
    log(f"  2. {name}'s Sheet (project {sheet or '<its sheet_id, in its settings.toml [tracker]>'}): readSheets; "
        "if it has no Companies tab, add one named Companies.")
    log("  3. writeCells each part at the same top left cell (A1, A2001 and so on) with the values exactly as read. "
        "Make Searched (B) and Favorite (J) checkboxes as in the main tab, where the guide offers it.")
    log(f"  4. Its next run reads the tab (python -m jobfinder --profile {name} companies check, then pull), "
        "and from then on it works like the main one.")
    log("  Then write the registry again (profiles registry) to the workbench's db private/profiles.")
    if not sheet:
        log(f"  {name} has no tracker Sheet yet ([tracker] sheet_id): make it first (CLAUDE.md, Adding a profile).")
    return 0


# ---- which profiles a search covers ------------------------------------------

PROFILES_A = "<<<JOBFINDER_PROFILES"
PROFILES_B = "JOBFINDER_PROFILES>>>"


def profiles_block(text: str) -> dict | None:
    """The prompt's {"main": bool, "profiles": [names]}, or None without a block."""
    import json
    a = text.find(PROFILES_A)
    b = text.find(PROFILES_B, a + 1)
    if a < 0 or b < 0:
        return None
    try:
        data = json.loads(text[a + len(PROFILES_A):b].strip() or "{}")
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    names = data.get("profiles") if isinstance(data.get("profiles"), list) else []
    return {"main": data.get("main", True) is not False,
            "profiles": [str(n).strip() for n in names if str(n).strip()]}


def why_not(name: str) -> str:
    """Why a listed profile is not searched, or "" when it is."""
    if not NAME_OK.match(name):
        return "not a profile name"
    if name == MAIN_PROFILE:
        return "the main profile (searched when main is true)"
    if not (ROOT / "profiles" / name).is_dir():
        return "no profile folder"
    s = load_settings(name)
    if s.get("one_time", False):
        return "a one time scan"
    if not s.get("enabled", True):
        return "disabled"
    if not (s.get("tracker") or {}).get("sheet_id"):
        return "no tracker Sheet ([tracker] sheet_id)"
    return ""


MAX_SCHEDULED = 5          # profiles a search covers besides the main one (the workbench caps its boxes too)


def scheduled(path=None, log=print) -> int:
    """Read the JOBFINDER_PROFILES block a search task's prompt ends with and say
    which profiles to search. Writes out/search_profiles.json, and gives each
    listed profile its own copy of the prompt's blocks (out/profiles/NAME/inbox.txt),
    from which `--profile NAME inbox` reads that profile's queue."""
    import json
    path = path or (MAIN_OUT / "inbox.txt")
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    block = profiles_block(text)
    if block is None:
        block = {"main": True, "profiles": []}
        log("No JOBFINDER_PROFILES block: the main profile only")
    picked, skipped = [], {}
    for name in block["profiles"]:
        if name in picked or name in skipped:
            continue
        why = why_not(name)
        if why:
            skipped[name] = why
        else:
            picked.append(name)
    left_out = picked[MAX_SCHEDULED:]
    picked = picked[:MAX_SCHEDULED]
    for name in picked:
        out = MAIN_OUT / "profiles" / name
        out.mkdir(parents=True, exist_ok=True)
        (out / "inbox.txt").write_text(text, encoding="utf-8")
    MAIN_OUT.mkdir(parents=True, exist_ok=True)
    (MAIN_OUT / "search_profiles.json").write_text(
        json.dumps({"main": block["main"], "profiles": picked, "skipped": skipped, "left_out": left_out},
                   indent=1), encoding="utf-8")
    log(f"Main profile: {'search' if block['main'] else 'skip (not in this search)'}")
    if picked:
        lists = ", ".join(f"{n} ({'own' if company_list(n) == 'own' else 'main'} company list)" for n in picked)
        log(f"Profiles to search, in this order: {lists}")
    else:
        log("Profiles to search: none")
    for name, why in skipped.items():
        log(f"  Skipped {name}: {why}")
    if left_out:
        log(f"  Left out, more than {MAX_SCHEDULED} profiles in one search: {', '.join(left_out)}")
    if picked:
        log("Search them one after another: the main profile first (its fetch saves out/feeds.json), then each "
            "profile's whole sequence, fetch through Sheet sync, before the next starts. Never two fetches at once.")
    return 0


# ---- the workbench's registry ------------------------------------------------

def registry(log=print) -> int:
    """{list: [...]} for the workbench's db private/profiles, from each profile's
    settings.toml [tracker], label and company_list. Only a home PC session with
    the artifacts tool can write it there."""
    import json
    out = []
    for p in list_profiles():
        name = p["name"]
        s = load_settings(name)
        t = s.get("tracker") or {}
        out.append({
            "name": name,
            "label": str(s.get("label") or name.replace("_", " ").replace("-", " ").title()),
            "main": p["main"],
            "sheet_id": t.get("sheet_id", ""),
            "node": t.get("workbook_node", ""),
            "sheet_url": t.get("sheet_url", ""),
            "dashboard_url": t.get("dashboard_url", ""),
            "inbox_name": t.get("inbox_name", ""),
            "company_list": p["company_list"],
            "one_time": p["one_time"],
        })
    log(json.dumps({"list": out}, indent=1))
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
        cos = "" if p["main"] else ("  own company list" if p["company_list"] == "own" else "  main company list")
        log(f"{p['name']:<16} {state:<9} {where:<13} {p['data']}{cos}")
    return 0
