"""Status from the tracker Sheet's Roles tab.

Each run's Claude session runs `python -m jobfinder statuses range`, which
names the rows to read: the top of the Roles tab, as many rows as roles found
in the last RECENT_DAYS days (new roles are inserted at the top). It reads
Status (A) and Dedup Key (V, in parts of KEY_PART rows) for those rows, saves them to
out/roles_status_cells.json and runs `python -m jobfinder statuses pull`. So
the read stays the same size however long the tracker grows. Older roles keep
the status last read for them. Company, title and when a role was found
come from data/roles.csv by its Dedup Key, so the read stays small.

  - The statuses are kept in data/sheet_status.json. A role marked Applying,
    Applied, Interviewing, Offer, Rejected or Passed joins the application
    history, so a repost of it is skipped and the company counts as applied to.
  - A role still "New" IGNORE_AFTER_HOURS after it was found is marked
    "Ignored": pull plans those cell edits in out/status_writeback.json for the
    session to send. Status is otherwise the user's; nothing else is written.

The writeback goes right after the read, before the run inserts new rows,
so the row numbers it names are still right.
"""
from __future__ import annotations

import datetime as dt
import json
import re

from .config import DATA, OUT

SHEET = "Roles"
CELLS = OUT / "roles_status_cells.json"
SNAPSHOT = DATA / "sheet_status.json"
WRITEBACK = OUT / "status_writeback.json"

IGNORE_AFTER_HOURS = 72
RECENT_DAYS = 14
# Dedup Keys are long (about 100 characters a row in the read), so column V is
# read in parts of this many rows: 760 rows in one read (78,000 characters) was
# more than a tool result may hold (Dec 8 noon run).
KEY_PART = 300
RANGE = OUT / "status_range.json"
WORKED = {"Applying", "Applied", "Interviewing", "Offer", "Rejected", "Passed"}
# Roles tab columns this reads (letters as in the Sheet)
COLS = {"A": "status", "V": "key"}
STATUS_COL = "A"


def _load(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _save(path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n


def _letter(i: int) -> str:
    s = ""
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, dict):
        v = v.get("date") or v.get("dateTime") or v.get("shown") or v.get("value") or ""
    return str(v).strip().lstrip("'")


def parse(raw) -> dict[int, dict]:
    """readCells results (a list of them, any column ranges) -> row -> fields."""
    parts = raw if isinstance(raw, list) else [raw]
    rows: dict[int, dict] = {}
    for p in parts:
        p = p.get("value", p) if isinstance(p, dict) else p
        rng = (p or {}).get("range")
        if not rng:
            continue                                  # an all blank range
        first = _col_index(re.match(r"[A-Z]+", rng).group(0))
        for n, vals in (p.get("rows") or {}).items():
            for i, v in enumerate(vals):
                f = COLS.get(_letter(first + i))
                if f:
                    rows.setdefault(int(n), {})[f] = _text(v)
    return {n: r for n, r in rows.items() if n >= 2 and r.get("key")}


def found_at(r: dict) -> dt.datetime | None:
    """Date Found plus Run Slot, local time."""
    from .pipeline import LOCAL_TZ
    try:
        d = dt.date.fromisoformat(r.get("found", "")[:10])
    except ValueError:
        return None
    hh, mm = 0, 0
    m = re.search(r"(\d{1,2}):(\d{2})", r.get("slot", ""))
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
    return dt.datetime(d.year, d.month, d.day, hh, mm, tzinfo=LOCAL_TZ)


def recent_count(now: dt.datetime | None = None, days: int = RECENT_DAYS) -> int:
    """Roles in data/roles.csv found in the last `days` days."""
    from .pipeline import now_local
    from .store import read_roles
    now = now or now_local()
    cutoff = now - dt.timedelta(days=days)
    n = 0
    for r in read_roles():
        t = found_at({"found": r.get("Date Found", ""), "slot": r.get("Run Slot", "")})
        if t is None or t >= cutoff:
            n += 1
    return n


def key_parts(first: int, last: int) -> list[str]:
    """Column V from row first to last, in reads of KEY_PART rows."""
    return [f"V{s}:V{min(s + KEY_PART - 1, last)}" for s in range(first, last + 1, KEY_PART)]


def plan_range(now: dt.datetime | None = None, log=print) -> int:
    n = max(1, recent_count(now))
    last = n + 1
    ranges = [f"A2:A{last}"] + key_parts(2, last)
    _save(RANGE, {"rows": n, "ranges": ranges})
    each = "; one readCells for each" if len(ranges) > 2 else ""
    log(f"Read Roles {ranges[0]} and {', '.join(ranges[1:])} ({n} roles found in the last {RECENT_DAYS} days{each})")
    return 0


def pull(raw, now: dt.datetime | None = None, log=print) -> int:
    from .pipeline import now_local
    now = now or now_local()
    rows = parse(raw)
    from .store import read_roles
    local = {r["Dedup Key"]: r for r in read_roles()}
    for r in rows.values():
        lr = local.get(r["key"]) or {}
        r.update(company=lr.get("Company", ""), title=lr.get("Title", ""),
                 found=lr.get("Date Found", ""), slot=lr.get("Run Slot", ""))
    if not rows:
        log("Roles tab read came back empty; keeping the last statuses")
        return 1
    snap = _load(SNAPSHOT, {})
    prev = snap.get("roles", {})
    expected = _load(RANGE, {}).get("rows")
    if expected and len(rows) < expected / 2:
        log(f"Roles tab read has {len(rows)} rows, {expected} were asked for; taken as a bad read")
        return 1
    ignore = []
    for n, r in sorted(rows.items()):
        t = found_at(r)
        if r.get("status") == "New" and t and now - t >= dt.timedelta(hours=IGNORE_AFTER_HOURS):
            ignore.append(n)
    roles = dict(prev)                            # roles not read this time keep their last status
    for n, r in rows.items():
        status = "Ignored" if n in ignore else (r.get("status") or "New")
        roles[r["key"]] = {"status": status, "company": r.get("company", ""),
                           "title": r.get("title", ""), "found": r.get("found", "")}
    read_keys = {r["key"] for r in rows.values()}
    changed = sorted(k for k in read_keys if prev.get(k, {}).get("status") not in (None, roles[k]["status"]))
    snap.update({"read_at": now.isoformat(timespec="seconds"), "roles": roles})
    _save(SNAPSHOT, snap)

    if ignore:
        edits = []
        for first, count in _blocks(ignore):
            edits.append({"kind": "writeCells", "sheet": SHEET, "topLeft": f"{STATUS_COL}{first}",
                          "rows": [["Ignored"]] * count})
        picks = sorted({ignore[0], ignore[len(ignore) // 2], ignore[-1]})
        _save(WRITEBACK, {"sheet": SHEET,
                          "verify": [{"cell": f"V{n}", "value": rows[n]["key"]} for n in picks],
                          "edits": edits, "count": len(ignore)})
    elif WRITEBACK.exists():
        WRITEBACK.unlink()

    counts: dict[str, int] = {}
    for v in (roles[k] for k in read_keys):
        counts[v["status"]] = counts.get(v["status"], 0) + 1
    log(f"Roles tab: read {len(read_keys)} recent roles ({len(roles)} known); " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    if changed:
        log(f"  Status changed since the last read: {len(changed)}")
    if ignore:
        log(f"  {len(ignore)} still New after {IGNORE_AFTER_HOURS} hours: send out/status_writeback.json "
            "(one applyEdits), then run: python -m jobfinder statuses written --before B --after A")
    else:
        log("  Nothing to mark Ignored")
    return 0


def _blocks(rows: list[int]) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for n in sorted(rows):
        if out and out[-1][0] + out[-1][1] == n:
            out[-1][1] += 1
        else:
            out.append([n, 1])
    return [(a, b) for a, b in out]


def written(before: int | None, after: int | None, log=print) -> int:
    """The Ignored edits landed. If they were the only edit since the Companies
    tab check, the next run may still skip reading that tab."""
    plan = _load(WRITEBACK, None)
    if not plan:
        log("No out/status_writeback.json")
        return 1
    if before is not None and after is not None:
        from .companies import SNAPSHOT as CO_SNAP
        co = _load(CO_SNAP, {})
        if co and co.get("read_revision") == before and after == before + 1:
            co["read_revision"] = after
            _save(CO_SNAP, co)
    WRITEBACK.unlink()
    log(f"Marked {plan['count']} roles Ignored in the Sheet")
    return 0


def history_rows() -> list[dict]:
    """Roles the user worked through in the Sheet, as application history rows."""
    out = []
    for v in _load(SNAPSHOT, {}).get("roles", {}).values():
        if v.get("status") in WORKED and v.get("company"):
            out.append({"company": v["company"], "title": v["title"], "status": v["status"].lower(),
                        "date": v.get("found", "")[:7], "notes": "from the tracker Sheet"})
    return out
