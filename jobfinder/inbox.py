"""Roles and companies queued by the Job Search Workbench.

The page scores a pasted posting but cannot write to the tracker Sheet, so it
keeps a queue in a disabled cloud task it made itself, named by `[tracker]`
inbox_name in config/settings.toml, between the markers below. Each scheduled run's Claude
session reads that task's prompt with the Claude Code Remote connector, saves
it to out/inbox.txt and runs `python -m jobfinder inbox`. `record` then adds
the queued roles to data/roles.csv and the Sheet rows like any found role, and
the queued companies to the Companies tab writeback as new rows that the next
run looks up. Context updates (facts the user added to the experience and
background document on the page, Dec 8, 2026) are kept in data/context_updates.json
and written to data/context_updates.md, which the evaluator reads after the
context brief. Score updates (a tracked role scored again on the page, Dec 8,
2026) replace Overall, Cold and Warm Score and Recommendation of that row in
data/roles.csv and in the Sheet; nothing else on the row changes. The run never
writes the task: the page drops items once it sees
them in the Sheet, and anything sent twice is skipped by its Dedup Key or name.

Profiles (Dec 9, 2026). Each profile has its own queue. A search task's prompt
ends with the main profile's block (`<<<JOBFINDER_INBOX`) and one block per
profile it covers (`<<<JOBFINDER_INBOX profile=NAME`). `inbox` reads the main
block; `--profile NAME inbox` reads that profile's block, from its own
out/profiles/NAME/inbox.txt (written by `profiles scheduled`) or else out/inbox.txt.
"""
from __future__ import annotations

import datetime as dt
import json
import re

from .config import DATA, IS_MAIN, MAIN_OUT, OUT, PROFILE_NAME

MARK_A = "<<<JOBFINDER_INBOX"
MARK_B = "JOBFINDER_INBOX>>>"
BLOCK = re.compile(re.escape(MARK_A) + r"((?:[ \t]+profile=[a-z0-9_-]+)?)(.*?)" + re.escape(MARK_B), re.S)
RAW = OUT / "inbox.txt"
ACTIONS = {"star": "favorite", "unstar": "favorite", "pause": "search", "resume": "search", "remove": "search"}
PARSED = OUT / "inbox.json"
CONTEXT_JSON = DATA / "context_updates.json"
CONTEXT_MD = DATA / "context_updates.md"
CONTEXT_FILE = "context_updates.md"
STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z")
SOURCE = "Evaluated by hand"
RECS = {"apply", "apply_with_conditions", "referral_only", "skip"}
NO_NAME = re.compile(r"(not stated|not specified|unknown|unnamed|n/?a|none|confidential|undisclosed|stealth)?", re.I)
TEXT_FIELDS = ["company", "title", "location", "work_setup", "salary", "posted",
               "link", "fit_summary", "gap_note", "status", "found", "slot"]


def _block_profile(head: str) -> str | None:
    m = re.search(r"profile=([a-z0-9_-]+)", head)
    return m.group(1) if m else None


def parse_text(text: str, profile: str | None = None) -> dict:
    """The queue in one block: the main profile's (no profile=) when profile is
    None, else that profile's. Text without any block is read whole (main only)."""
    blocks = list(BLOCK.finditer(text))
    if blocks:
        body = next((m.group(2) for m in blocks if _block_profile(m.group(1)) == profile), "")
    elif profile is None:
        body = text
    else:
        body = ""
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
        src = RAW if RAW.exists() or IS_MAIN else MAIN_OUT / "inbox.txt"
        if not src.exists():
            log(f"No {RAW.relative_to(MAIN_OUT.parent).as_posix()}; nothing queued")
            return 0
        text = src.read_text(encoding="utf-8")
    try:
        data = parse_text(text, None if IS_MAIN else PROFILE_NAME)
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
        if NO_NAME.fullmatch(r["company"]) or not r["title"] or r["company"].lower() == r["title"].lower() or r["recommendation"] not in RECS or r["cold"] is None:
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
        # An optional careers link or job board URL (Backlog 1): the next run's lookup scans it.
        link = str((c.get("link") if isinstance(c, dict) else "") or "").strip()[:500]
        if not link.startswith("https://") or any(ch.isspace() for ch in link):
            link = ""
        if name and not NO_NAME.fullmatch(name) and normalize(name) not in seen:
            seen.add(normalize(name))
            companies.append({"name": name, "link": link} if link else name)
    # Changes to companies already on the list (Backlog, Dec 8, 2026): star, pause, resume, remove.
    # The last request for a company wins within each pair (star/unstar, pause/resume/remove).
    last: dict[tuple[str, str], dict] = {}
    for c in data.get("changes") or []:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()[:200]
        action = str(c.get("action") or "").strip().lower()
        if name and not NO_NAME.fullmatch(name) and action in ACTIONS:
            last[(normalize(name), ACTIONS[action])] = {"name": name, "action": action}
    changes = list(last.values())
    ctx_new, ctx_gone = merge_context(data.get("context"))
    # New scores for roles already tracked (Dec 8, 2026); the last one for a key wins
    scores: dict[str, dict] = {}
    for s in data.get("scores") or []:
        if not isinstance(s, dict):
            continue
        key = str(s.get("key") or "").strip().lstrip("'")[:400]
        o, c, w = _num(s.get("overall")), _num(s.get("cold")), _num(s.get("warm"))
        rec = str(s.get("recommendation") or "")
        if key.count("|") == 2 and rec in RECS and o is not None and c is not None:
            scores[key] = {"key": key, "overall": o, "cold": c, "warm": w, "recommendation": rec}
    PARSED.parent.mkdir(parents=True, exist_ok=True)
    PARSED.write_text(json.dumps({"roles": roles, "companies": companies, "changes": changes,
                                  "scores": list(scores.values())}, indent=1), encoding="utf-8")
    log(("Inbox" if IS_MAIN else f"Inbox for {PROFILE_NAME}") + f": {len(roles)} roles, {len(companies)} companies and {len(changes)} company changes queued from the workbench"
        + (f"; {bad} entries skipped as incomplete" if bad else "")
        + (f"; {len(scores)} new scores for roles already tracked" if scores else ""))
    if ctx_new or ctx_gone:
        log(f"Context updates: {ctx_new} new" + (f", {ctx_gone} undone" if ctx_gone else "")
            + f"; {CONTEXT_MD.relative_to(DATA.parent).as_posix()} now holds {len(_context())}")
    return 0


def _context() -> dict:
    if not CONTEXT_JSON.exists():
        return {}
    try:
        d = json.loads(CONTEXT_JSON.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def merge_context(items) -> tuple[int, int]:
    """Keep the page's context updates by their time stamp. The page keeps only its newest 30, so an
    update once pulled stays here; one the user undid (withdrawn) is dropped. Returns (new, undone)."""
    if not isinstance(items, list) or not items:
        return 0, 0
    stored, new, gone = _context(), 0, 0
    for c in items:
        if not isinstance(c, dict):
            continue
        at = str(c.get("at") or "")
        if not STAMP.fullmatch(at):
            continue
        if c.get("withdrawn"):
            gone += stored.pop(at, None) is not None
            continue
        add = [str(a).strip()[:500] for a in (c.get("add") or []) if str(a).strip()][:8]
        rep = [{"find": str(r.get("find") or "")[:500], "replace": str(r.get("replace") or "").strip()[:500]}
               for r in (c.get("replace") or []) if isinstance(r, dict) and str(r.get("find") or "").strip()][:5]
        if not add and not rep:
            continue
        new += at not in stored
        stored[at] = {"add": add, "replace": rep, "role": str(c.get("role") or "").strip()[:200]}
    if new or gone:
        CONTEXT_JSON.parent.mkdir(parents=True, exist_ok=True)
        CONTEXT_JSON.write_text(json.dumps(dict(sorted(stored.items())), indent=1), encoding="utf-8")
        CONTEXT_MD.write_text(context_markdown(stored), encoding="utf-8")
    return new, gone


def context_markdown(stored: dict) -> str:
    lines = ["# Clarifications from the evaluate page", "",
             "Facts the job seeker added on the Job Search Workbench. They are part of context_brief.txt and",
             "are evidence like it. Where a correction below differs from the brief, the correction is newer and wins.", ""]
    for at, c in sorted(stored.items()):
        lines.append(f"## {at[:10]}" + (f" (while reviewing {c['role']})" if c.get("role") else ""))
        lines += [f"- {a}" for a in c.get("add") or []]
        lines += [f'- Correction. "{r["replace"]}" replaces "{r["find"]}"' if r["replace"] else f'- Correction. Remove "{r["find"]}"'
                  for r in c.get("replace") or []]
        lines.append("")
    return "\n".join(lines) + "\n"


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


def queued_companies() -> list[dict]:
    """Queued companies as {"name", "link"}; link is "" when none was given."""
    return [c if isinstance(c, dict) else {"name": c, "link": ""} for c in _load()["companies"]]


def queued_changes() -> list[dict]:
    """Queued company changes as {"name", "action"}; action is one of ACTIONS."""
    return list(_load().get("changes") or [])


def queued_scores() -> list[dict]:
    """New scores for tracked roles as {"key", "overall", "cold", "warm", "recommendation"}."""
    return list(_load().get("scores") or [])


def company_names() -> list[str]:
    return [c["name"] for c in queued_companies()]


def done() -> None:
    for p in (PARSED, RAW):
        if p.exists():
            p.unlink()
