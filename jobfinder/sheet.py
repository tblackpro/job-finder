"""Rows for the cloud tracker (a Claude Sheet).

Code cannot reach the Sheet; the Claude session running the scheduled job
writes these rows with the Claude Docs connector (see CLAUDE.md). This module
only shapes them, so the column order lives in one place.
"""
from __future__ import annotations

import datetime as dt
import json
import re

from .config import OUT
from .pipeline import LOCAL_TZ

# Column order of the Sheet's Roles tab (A to V). User facing columns first,
# because the Sheet often shows in a narrow pane.
SHEET_ROLE_COLUMNS = [
    "Status", "Company", "Title", "Overall Score", "Cold Score", "Warm Score",
    "Recommendation", "Fit Summary", "Gap Note", "Salary", "Salary Flag",
    "Location", "Work Setup", "Posted", "Date Found", "Run Slot", "Source",
    "Link", "Also Seen On", "Applicants", "My Notes", "Dedup Key",
]
# Column W of Roles: the posting's text, so the workbench can tailor a tracked
# role without a paste. Not in SHEET_ROLE_COLUMNS (roles.csv has no such column);
# the archive copies A to V only, so the text leaves with an archived row.
POSTING_HEADER = "Posting"
POSTING_MAX = 4000          # characters per role
POSTING_BUDGET = 150_000    # characters per run, so one Sheet update stays well under its size limit
POSTING_MIN = 1500

SHEET_RUN_COLUMNS = [
    "Run At", "Run Slot", "Result", "Mode", "Lookback Since", "Fetched",
    "Passed Filters", "New", "Evaluated", "Added", "Failed Sources", "Notes",
    "Workday Refresh",
]

RECOMMENDATION_LABELS = {
    "apply": "Apply",
    "apply_with_conditions": "Apply with conditions",
    "referral_only": "Referral only",
    "skip": "Skip",
}


def _cell(col: str, value):
    if value in (None, ""):
        return None
    if col in ("Overall Score", "Cold Score", "Warm Score", "Fetched", "Passed Filters",
               "New", "Evaluated", "Added"):
        try:
            return float(value)
        except (TypeError, ValueError):
            return value
    if col == "Recommendation":
        return RECOMMENDATION_LABELS.get(value, value)
    if col == "Run Slot":
        return "'" + str(value)            # keep "13:00" as text, not a time
    if col in ("Run At", "Lookback Since"):
        # The Sheet holds no time zone, so write local time as wall clock
        try:
            t = dt.datetime.fromisoformat(str(value))
            if t.tzinfo:
                t = t.astimezone(LOCAL_TZ)
            return t.strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return str(value)
    return value


def role_row(r: dict) -> list:
    row = [_cell(c, r.get(c)) for c in SHEET_ROLE_COLUMNS]
    row[0] = row[0] or "New"
    return row


def posting_cell(text: str, cap: int = POSTING_MAX):
    """The posting text for column W, cut at a paragraph near cap. Text the Sheet
    would read as a formula or a number keeps a leading ' (the page drops it)."""
    t = re.sub(r"\n{3,}", "\n\n", (text or "").replace("\r", "")).strip()
    if not t:
        return None
    if len(t) > cap:
        cut = t.rfind("\n", 0, cap)
        t = t[:cut if cut > cap * 0.6 else cap].rstrip() + "\n[cut to fit the tracker]"
    if t[0] in "=+-@'" or t[0].isdigit():
        t = "'" + t
    return t


def run_row(r: dict) -> list:
    return [_cell(c, r.get(c)) for c in SHEET_RUN_COLUMNS]


def _row_of(key: str) -> dict:
    """The Roles row a score update goes to, from the row order the status read
    keeps (before this run's rows go in), so the session reads one cell to check
    it instead of every Dedup Key. Empty when the order does not hold the key."""
    from .tracker_status import predicted_order
    order = predicted_order() or []
    return {"row": order.index(key) + 2} if key in order else {}


def score_cells(u: dict) -> list:
    """Roles columns D to G (Overall, Cold, Warm Score, Recommendation) for a score update."""
    return [_cell("Overall Score", u["overall"]), _cell("Cold Score", u["cold"]),
            _cell("Warm Score", u.get("warm")), _cell("Recommendation", u["recommendation"])]


def write_sheet_rows(added: list[dict], run: dict, scores: list[dict] | None = None,
                     postings: dict | None = None) -> None:
    """out/sheet_rows.json: what this run adds to the Sheet, newest first, and the
    new scores for rows already there (written at D<row> of the row whose Dedup Key matches).
    Each role row runs A to W: W is the posting text from postings (by Dedup Key), or
    blank for a Skip role."""
    skips = {r["Dedup Key"] for r in added if r.get("Recommendation") == "skip"}
    OUT.mkdir(parents=True, exist_ok=True)
    # Skip roles get none: few are tailored, and every character passes through the run twice
    postings = {k: v for k, v in (postings or {}).items() if k not in skips}
    have = sum(1 for r in added if postings.get(r["Dedup Key"]))
    cap = max(POSTING_MIN, min(POSTING_MAX, POSTING_BUDGET // max(1, have)))
    payload = {
        "roles": [role_row(r) + [posting_cell(postings.get(r["Dedup Key"], ""), cap)] for r in added],
        "dedup_keys": [r["Dedup Key"] for r in added],
        "run_log": run_row(run),
        "score_updates": [dict({"key": u["key"], "cells": score_cells(u)}, **_row_of(u["key"])) for u in scores or []],
    }
    (OUT / "sheet_rows.json").write_text(json.dumps(payload, indent=1), encoding="utf-8")
