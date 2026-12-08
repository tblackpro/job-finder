"""Rows for the cloud tracker (a Claude Sheet).

Code cannot reach the Sheet; the Claude session running the scheduled job
writes these rows with the Claude Docs connector (see CLAUDE.md). This module
only shapes them, so the column order lives in one place.
"""
from __future__ import annotations

import datetime as dt
import json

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


def run_row(r: dict) -> list:
    return [_cell(c, r.get(c)) for c in SHEET_RUN_COLUMNS]


def score_cells(u: dict) -> list:
    """Roles columns D to G (Overall, Cold, Warm Score, Recommendation) for a score update."""
    return [_cell("Overall Score", u["overall"]), _cell("Cold Score", u["cold"]),
            _cell("Warm Score", u.get("warm")), _cell("Recommendation", u["recommendation"])]


def write_sheet_rows(added: list[dict], run: dict, scores: list[dict] | None = None) -> None:
    """out/sheet_rows.json: what this run adds to the Sheet, newest first, and the
    new scores for rows already there (written at D<row> of the row whose Dedup Key matches)."""
    OUT.mkdir(parents=True, exist_ok=True)
    payload = {
        "roles": [role_row(r) for r in added],
        "dedup_keys": [r["Dedup Key"] for r in added],
        "run_log": run_row(run),
        "score_updates": [{"key": u["key"], "cells": score_cells(u)} for u in scores or []],
    }
    (OUT / "sheet_rows.json").write_text(json.dumps(payload, indent=1), encoding="utf-8")
