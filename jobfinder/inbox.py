"""Roles and companies queued by the Evaluate a Posting page.

The page scores a pasted posting but cannot write to the tracker Sheet, so it
keeps a queue in a never-scheduled cloud task (`[tracker] inbox_trigger` in
config/settings.toml), between the markers below. Each scheduled run's Claude
session reads that task's prompt with the Claude Code Remote connector, saves
it to out/inbox.txt and runs `python -m jobfinder inbox`. `record` then adds
the queued roles to data/roles.csv and the Sheet rows like any found role, and
the queued companies to the Companies tab writeback as new rows that the next
run looks up. The run never writes the task: the page drops items once it sees
them in the Sheet, and anything sent twice is skipped by its Dedup Key or name.
"""
from __future__ import annotations

import datetime as dt
import json
import re

from .config import OUT

MARK_A = "<<<JOBFINDER_INBOX"
MARK_B = "JOBFINDER_INBOX>>>"
RAW = OUT / "inbox.txt"
PARSED = OUT / "inbox.json"
SOURCE = "Evaluated by hand"
RECS = {"apply", "apply_with_conditions", "referral_only", "skip"}
TEXT_FIELDS = ["company", "title", "location", "work_setup", "salary", "posted",
               "link", "fit_summary", "gap_note", "status", "found", "slot"]


def parse_text(text: str) -> dict:
    a, b = text.find(MARK_A), text.find(MARK_B)
    body = text[a + len(MARK_A):b] if a >= 0 and b > a else text
    body = body.strip()
    if not body:
        return {"roles": [], "companies": []}
    data = json.loads(body)
    return data if isinstance(data, dict) else {"roles": [], "companies": []}


def _num(v):
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if 0 <= n <= 10 else None


def pull(text: str | None = None, log=print) -> int:
    from .filters import dedup_key, normalize
    if text is None:
        if not RAW.exists():
            log("No out/inbox.txt; nothing queued")
            return 0
        text = RAW.read_text(encoding="utf-8")
    try:
        data = parse_text(text)
    except ValueError as e:
        log(f"Inbox could not be read ({e}); skipped")
        return 1
    roles, keys, bad = [], set(), 0
    for r in data.get("roles") or []:
        if not isinstance(r, dict):
            bad += 1
            continue
        r = {k: str(r.get(k) or "").strip()[:4000] for k in TEXT_FIELDS} | {
            "overall": _num(r.get("overall")), "cold": _num(r.get("cold")),
            "warm": _num(r.get("warm")), "recommendation": str(r.get("recommendation") or "")}
        if not (r["company"] and r["title"]) or r["recommendation"] not in RECS or r["cold"] is None:
            bad += 1
            continue
        r["key"] = dedup_key(r["company"], r["title"], r["location"])
        if r["key"] in keys:
            continue
        keys.add(r["key"])
        roles.append(r)
    companies, seen = [], set()
    for c in data.get("companies") or []:
        name = str((c.get("name") if isinstance(c, dict) else c) or "").strip()[:200]
        if name and normalize(name) not in seen:
            seen.add(normalize(name))
            companies.append(name)
    PARSED.parent.mkdir(exist_ok=True)
    PARSED.write_text(json.dumps({"roles": roles, "companies": companies}, indent=1), encoding="utf-8")
    log(f"Inbox: {len(roles)} roles and {len(companies)} companies queued from the evaluate page"
        + (f"; {bad} entries skipped as incomplete" if bad else ""))
    return 0


def _load() -> dict:
    if not PARSED.exists():
        return {"roles": [], "companies": []}
    return json.loads(PARSED.read_text(encoding="utf-8"))


def role_rows(now: dt.datetime) -> list[dict]:
    """Queued roles as data/roles.csv rows."""
    out = []
    for r in _load()["roles"]:
        found = r["found"] if re.fullmatch(r"\d{4}-\d{2}-\d{2}", r["found"]) else now.date().isoformat()
        slot = r["slot"] if re.fullmatch(r"\d{1,2}:\d{2}", r["slot"]) else now.strftime("%H:%M")
        out.append({
            "Date Found": found, "Run Slot": slot, "Company": r["company"], "Title": r["title"],
            "Location": r["location"], "Work Setup": r["work_setup"], "Salary": r["salary"],
            "Salary Flag": "", "Posted": r["posted"][:10], "Applicants": "", "Source": SOURCE,
            "Link": r["link"] if r["link"].startswith("http") else "", "Also Seen On": "",
            "Cold Score": r["cold"], "Warm Score": r["warm"] if r["warm"] is not None else "",
            "Gap Note": r["gap_note"], "Fit Summary": r["fit_summary"],
            "Status": r["status"] or "Reviewing", "My Notes": "", "Dedup Key": r["key"],
            "Overall Score": r["overall"] if r["overall"] is not None else "",
            "Recommendation": r["recommendation"],
        })
    return out


def company_names() -> list[str]:
    return _load()["companies"]


def done() -> None:
    for p in (PARSED, RAW):
        if p.exists():
            p.unlink()
