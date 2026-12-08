"""The local tracker: data/roles.csv and data/run_log.csv.

Column contract (kept from the original Excel tracker, plus Overall Score and
Recommendation appended at the end). Status and My Notes belong to the user and
are never overwritten by a run.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
from pathlib import Path

from .config import DATA

ROLE_COLUMNS = [
    "Date Found", "Run Slot", "Company", "Title", "Location", "Work Setup",
    "Salary", "Salary Flag", "Posted", "Applicants", "Source", "Link",
    "Also Seen On", "Cold Score", "Warm Score", "Gap Note", "Fit Summary",
    "Status", "My Notes", "Dedup Key", "Overall Score", "Recommendation",
]
USER_OWNED = {"Status", "My Notes"}

RUN_COLUMNS = [
    "Run At", "Run Slot", "Result", "Mode", "Lookback Since", "Fetched",
    "Passed Filters", "New", "Evaluated", "Added", "Failed Sources", "Notes",
    "Workday Refresh",
]

ROLES = DATA / "roles.csv"
RUNS = DATA / "run_log.csv"


def _read(path: Path, columns: list[str]) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for c in columns:
            r.setdefault(c, "")
    return rows


def _write(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def read_roles() -> list[dict]:
    return _read(ROLES, ROLE_COLUMNS)


def known_keys() -> set[str]:
    return {r["Dedup Key"] for r in read_roles() if r.get("Dedup Key")}


def upsert_roles(new_rows: list[dict]) -> list[dict]:
    """Add new roles; for existing keys, refresh run fields but keep user fields.
    Returns the rows that were added."""
    rows = read_roles()
    by_key = {r["Dedup Key"]: r for r in rows}
    added: list[dict] = []
    for nr in new_rows:
        key = nr["Dedup Key"]
        if key in by_key:
            cur = by_key[key]
            for c in ROLE_COLUMNS:
                if c in USER_OWNED or c == "Date Found":
                    continue
                if nr.get(c) not in (None, ""):
                    cur[c] = nr[c]
        else:
            row = {c: nr.get(c, "") for c in ROLE_COLUMNS}
            row["Status"] = row["Status"] or "New"
            rows.append(row)
            by_key[key] = row
            added.append(row)
    _write(ROLES, ROLE_COLUMNS, rows)
    return added


def update_scores(updates: list[dict]) -> list[dict]:
    """New scores from the workbench for roles already tracked. Only Overall,
    Cold and Warm Score and Recommendation change. Returns the updates whose key
    is in data/roles.csv."""
    rows = read_roles()
    by_key = {r["Dedup Key"]: r for r in rows}
    done = []
    for u in updates:
        r = by_key.get(u["key"])
        if r is None:
            continue
        r["Overall Score"], r["Cold Score"] = u["overall"], u["cold"]
        r["Warm Score"] = "" if u.get("warm") is None else u["warm"]
        r["Recommendation"] = u["recommendation"]
        done.append(u)
    if done:
        _write(ROLES, ROLE_COLUMNS, rows)
    return done


def read_runs() -> list[dict]:
    return _read(RUNS, RUN_COLUMNS)


def append_run(row: dict) -> None:
    rows = read_runs()
    rows.append({c: row.get(c, "") for c in RUN_COLUMNS})
    _write(RUNS, RUN_COLUMNS, rows)


STATE = DATA / "source_state.json"


def read_source_state() -> dict[str, str]:
    """Company name -> ISO time of its last successful search."""
    if not STATE.exists():
        return {}
    return json.loads(STATE.read_text(encoding="utf-8"))


def update_source_state(ok: dict[str, str]) -> None:
    state = read_source_state()
    state.update(ok)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(dict(sorted(state.items())), indent=2) + "\n", encoding="utf-8")


def last_done_run() -> dt.datetime | None:
    for r in reversed(read_runs()):
        if r.get("Result") == "Done" and r.get("Run At"):
            try:
                return dt.datetime.fromisoformat(r["Run At"])
            except ValueError:
                continue
    return None
