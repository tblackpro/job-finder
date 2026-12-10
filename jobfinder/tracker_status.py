"""Status from the tracker Sheet's Roles tab.

Each run's Claude session runs `python -m jobfinder statuses range`, which
names the rows to read: the top of the Roles tab, as many rows as roles found
in the last RECENT_DAYS days (new roles are inserted at the top). It reads
Status (A) for those rows, saves it to out/roles_status_cells.json and runs
`python -m jobfinder statuses pull`. Older roles keep the status last read for
them. Company, title and when a role was found come from data/roles.csv.

The session cannot save a read straight to a file: it writes out every
character, so the read must stay small. Dedup Keys (V) are long, so they are
read only where needed. data/sheet_status.json keeps the tab's row order from
the last read ("order", top down); `record` puts each run's new rows on top
("pending", applied at the next range) and the archive drops the rows it
moves. pull compares each row's Status with the status last read for the role
expected there, and asks (exit 2) for the Dedup Keys of rows whose Status
changed, rows due to be marked Ignored, and three sample rows. If a key read
is not the role expected (the tab was sorted, or a run's rows never reached
it), it asks for every key once, in parts of KEY_PART rows, and the order is
learned again.

  - The statuses are kept in data/sheet_status.json. A role marked Applying,
    Applied, Interviewing, Offer, Rejected or Passed joins the application
    history, so a repost of it is skipped and the company counts as applied to.
  - A role still "New" IGNORE_AFTER_HOURS after it was found is marked
    "Ignored": pull plans those cell edits in out/status_writeback.json for the
    session to send. Status is otherwise the user's; nothing else is written.

The writeback goes right after the read, before the run inserts new rows,
so the row numbers it names are still right.

Status history (Dec 9, 2026): each role in the snapshot keeps "seen", the date
each status was first read for it, so a role interviewed and then rejected
still counts as interviewed. Once a day range asks for the whole Status column
(every role on the tab, not only the last RECENT_DAYS days), so a change on an
older role is seen within a day. `statuses history` plans the Status History
tab (HISTORY_SHEET) from it, one row per role that reached a worked status,
which the dashboard reads for its funnel graph; `statuses history-written`
records that it landed.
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
RECENT_DAYS = 10
# Dedup Keys are long (about 100 characters a row in the read), so column V is
# read in parts of this many rows: 760 rows in one read (78,000 characters) was
# more than a tool result may hold (Dec 8 noon run).
KEY_PART = 300
RANGE = OUT / "status_range.json"
# Dedup Keys a few rows apart are read as one range, so the reads stay few
KEY_GAP = 25
WORKED = {"Applying", "Applied", "Interviewing", "Offer", "Rejected", "Passed"}
# Roles tab columns this reads (letters as in the Sheet)
COLS = {"A": "status", "V": "key"}
STATUS_COL = "A"
# The Status History tab: one row per role that reached a worked status, with
# the date each was first seen. Runs own the whole tab.
HISTORY_SHEET = "Status History"
HISTORY_STAGES = ["Applying", "Applied", "Interviewing", "Offer", "Rejected", "Passed"]
HISTORY_HEADER = ["Dedup Key", "Company", "Title", "Date Found"] + HISTORY_STAGES
HISTORY_PLAN = OUT / "status_history.json"
HISTORY_PART = 400      # rows a writeCells, so one update stays near 4,000 cells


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


def unwrap(raw) -> list:
    """The reads a session saved: each a readCells result as returned, or
    {"saved": "<path>"} naming the file Claude Code wrote a result too large to
    show into (a JSON list of {"type": "text", "text": ...} blocks)."""
    out = []
    for p in raw if isinstance(raw, list) else [raw]:
        if isinstance(p, dict) and p.get("saved"):
            from pathlib import Path
            blocks = json.loads(Path(p["saved"]).read_text(encoding="utf-8"))
            text = "".join(b.get("text", "") for b in blocks) if isinstance(blocks, list) else json.dumps(blocks)
            out.append(json.loads(text[text.index("{"):text.rindex("}") + 1]))
        else:
            out.append(p)
    return out


def parse(raw) -> dict[int, dict]:
    """readCells results (a list of them, any column ranges) -> row -> fields."""
    parts = unwrap(raw)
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
    return {n: r for n, r in rows.items() if n >= 2}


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


def predicted_order(snap: dict | None = None) -> list[str] | None:
    """The Roles tab's Dedup Keys top down, as the last read left it plus the
    rows runs have inserted since; None before any full read."""
    snap = _load(SNAPSHOT, {}) if snap is None else snap
    order = snap.get("order")
    if order is None:
        return None
    for batch in snap.get("pending", []):          # oldest first; each went in at row 2
        order = list(batch) + order
    return order


def note_inserted(keys: list[str]) -> None:
    """record: these rows go in at the top of the Roles tab this run."""
    if not keys:
        return
    snap = _load(SNAPSHOT, {})
    if snap.get("order") is None:
        return
    snap.setdefault("pending", []).append(list(keys))
    _save(SNAPSHOT, snap)


def note_removed(keys) -> None:
    """The archive moved these rows off the Roles tab."""
    snap = _load(SNAPSHOT, {})
    gone = set(keys)
    if snap.get("order") is not None:
        snap["order"] = [k for k in snap["order"] if k not in gone]
    if snap.get("pending"):
        snap["pending"] = [[k for k in b if k not in gone] for b in snap["pending"]]
    _save(SNAPSHOT, snap)


def key_ranges(rows: list[int]) -> list[str]:
    """Column V for these rows: rows a few apart share a range, none over KEY_PART."""
    out: list[list[int]] = []
    for n in sorted(set(rows)):
        if out and n - out[-1][1] <= KEY_GAP and n - out[-1][0] < KEY_PART:
            out[-1][1] = n
        else:
            out.append([n, n])
    return [f"V{a}" if a == b else f"V{a}:V{b}" for a, b in out]


def plan_range(now: dt.datetime | None = None, log=print) -> int:
    from .pipeline import now_local
    now = now or now_local()
    n = max(1, recent_count(now))
    last = n + 1
    pred = predicted_order()
    # Once a day the whole Status column, so a change on an older role reaches the history
    if pred is not None and len(pred) > n and _load(SNAPSHOT, {}).get("full_read_on") != now.date().isoformat():
        full = len(pred) + 1
        _save(RANGE, {"rows": len(pred), "ranges": [f"A2:A{full}"], "predicted": pred, "full": True})
        log(f"Read Roles A2:A{full} (every role's Status, as once a day for the status history), then run pull: "
            "it names the few Dedup Keys to read")
        return 0
    if pred is None:
        ranges = [f"A2:A{last}"] + key_parts(2, last)
        _save(RANGE, {"rows": n, "ranges": ranges, "predicted": None})
        each = "; one readCells for each" if len(ranges) > 2 else ""
        log(f"Read Roles {ranges[0]} and {', '.join(ranges[1:])} ({n} roles found in the last {RECENT_DAYS} days{each}; "
            "no row order saved yet, so the keys too)")
        return 0
    _save(RANGE, {"rows": n, "ranges": [f"A2:A{last}"], "predicted": pred})
    log(f"Read Roles A2:A{last} ({n} roles found in the last {RECENT_DAYS} days), then run pull: "
        "it names the few Dedup Keys to read")
    return 0


def _ask_keys(ranges: list[str], why: str, log) -> int:
    _save(OUT / "status_keys.json", {"ranges": ranges})
    log(f"{why}: read Roles {', '.join(ranges)} (one readCells for each), add each result to the list in "
        f"out/roles_status_cells.json, keeping the reads already there, then run statuses pull again")
    return 2


def pull(raw, now: dt.datetime | None = None, log=print) -> int:
    from .pipeline import now_local
    now = now or now_local()
    rows = {n: r for n, r in parse(raw).items() if "status" in r}
    keyed = {n: r["key"] for n, r in parse(raw).items() if r.get("key")}
    n_keys = len(keyed)
    from .store import read_roles
    local = {r["Dedup Key"]: r for r in read_roles()}
    if not rows:
        log("Roles tab read came back empty; keeping the last statuses")
        return 1
    snap = _load(SNAPSHOT, {})
    prev = snap.get("roles", {})
    plan = _load(RANGE, {})
    expected = plan.get("rows")
    if expected and len(rows) < expected / 2:
        log(f"Roles tab read has {len(rows)} rows, {expected} were asked for; taken as a bad read")
        return 1
    top, bottom = min(rows), max(rows)
    full = all(n in keyed for n in rows)
    pred = plan.get("predicted")
    if not full:
        if pred is None:
            return _ask_keys(key_parts(top, bottom), "No row order saved yet", log)
        expect = {n: pred[n - 2] for n in rows if 0 <= n - 2 < len(pred)}

        def due(k):
            lr = local.get(k) or {}
            t = found_at({"found": lr.get("Date Found", ""), "slot": lr.get("Run Slot", "")})
            return bool(t and now - t >= dt.timedelta(hours=IGNORE_AFTER_HOURS))
        need = {top, bottom, sorted(rows)[len(rows) // 2]}        # samples: is the order still right?
        for n, r in rows.items():
            k = expect.get(n)
            status = r.get("status") or "New"
            if k is None or status != (prev.get(k, {}).get("status") or "New") or (status == "New" and due(k)):
                need.add(n)
        wrong = [n for n in need if n in keyed and keyed[n] != expect.get(n)]
        if wrong:
            return _ask_keys(key_parts(top, bottom), f"Row {wrong[0]} is not the role expected there (the tab "
                             "was sorted, or a run's rows never reached it), so every key is needed once", log)
        missing = sorted(n for n in need if n not in keyed)
        if missing:
            return _ask_keys(key_ranges(missing), f"Dedup Keys needed for {len(missing)} rows", log)
        for n in rows:
            keyed.setdefault(n, expect[n])
    for n, r in rows.items():
        r["key"] = keyed[n]
        lr = local.get(r["key"]) or {}
        r.update(company=lr.get("Company", ""), title=lr.get("Title", ""),
                 found=lr.get("Date Found", ""), slot=lr.get("Run Slot", ""))
    ignore = []
    for n, r in sorted(rows.items()):
        t = found_at(r)
        if r.get("status") == "New" and t and now - t >= dt.timedelta(hours=IGNORE_AFTER_HOURS):
            ignore.append(n)
    roles = dict(prev)                            # roles not read this time keep their last status
    day = now.date().isoformat()
    for n, r in rows.items():
        status = "Ignored" if n in ignore else (r.get("status") or "New")
        seen = dict(prev.get(r["key"], {}).get("seen") or {})
        seen.setdefault(status, day)              # the first day each status was read
        roles[r["key"]] = {"status": status, "company": r.get("company", ""),
                           "title": r.get("title", ""), "found": r.get("found", ""), "seen": seen}
    read_keys = {r["key"] for r in rows.values()}
    changed = sorted(k for k in read_keys if prev.get(k, {}).get("status") not in (None, roles[k]["status"]))
    window = [rows[n]["key"] for n in sorted(rows)]
    seen = set(window)
    below = [k for k in (pred or snap.get("order") or [])[len(window):] if k not in seen]
    snap.update({"read_at": now.isoformat(timespec="seconds"), "roles": roles,
                 "order": window + below, "pending": []})
    if not below:                                 # every role on the tab was read
        snap["full_read_on"] = day
    _save(SNAPSHOT, snap)
    (OUT / "status_keys.json").unlink(missing_ok=True)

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
    log(f"Roles tab: read {len(read_keys)} recent roles ({len(roles)} known; "
        + ("every Dedup Key read" if full else f"{n_keys} Dedup Keys read") + "); "
        + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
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


def _history_rows(snap: dict) -> list[list]:
    """Status History rows: roles that reached a worked status, newest found first."""
    out = []
    for k, v in (snap.get("roles") or {}).items():
        seen = dict(v.get("seen") or {})
        if v.get("status") in WORKED:            # a status read before history began counts from then
            seen.setdefault(v["status"], (snap.get("read_at") or "")[:10])
        if not any(seen.get(st) for st in HISTORY_STAGES):
            continue
        out.append([k, v.get("company", ""), v.get("title", ""), (v.get("found") or "")[:10] or None]
                   + [seen.get(st) or None for st in HISTORY_STAGES])
    out.sort(key=lambda r: (r[3] or "", r[0]), reverse=True)
    return out


def _text_cell(v):
    """Text as text: a key, company or title that looks like a number or date stays as written."""
    return None if v in (None, "") else "'" + str(v)


def plan_history(log=print) -> int:
    """Plan the Status History tab from the snapshot: out/status_history.json, or nothing to do."""
    import hashlib
    snap = _load(SNAPSHOT, {})
    rows = _history_rows(snap)
    body = [[_text_cell(r[0]), _text_cell(r[1]), _text_cell(r[2])] + r[3:] for r in rows]
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]
    last = snap.get("history_sheet") or {}
    if last.get("hash") == digest:
        HISTORY_PLAN.unlink(missing_ok=True)
        log(f"Status History: no change ({len(rows)} roles)")
        return 0
    width = len(HISTORY_HEADER)
    updates = []
    for i in range(0, max(len(body), 1), HISTORY_PART):
        part = body[i:i + HISTORY_PART]
        edits = []
        if i == 0:
            edits.append({"kind": "writeCells", "sheet": HISTORY_SHEET, "topLeft": "A1", "rows": [HISTORY_HEADER]})
        if part:
            edits.append({"kind": "writeCells", "sheet": HISTORY_SHEET, "topLeft": f"A{i + 2}", "rows": part})
        updates.append(edits)
    old = int(last.get("rows") or 0)
    for start in range(len(body), old, HISTORY_PART):      # rows the tab held past the new end
        count = min(HISTORY_PART, old - start)
        updates.append([{"kind": "writeCells", "sheet": HISTORY_SHEET, "topLeft": f"A{start + 2}",
                         "rows": [[None] * width] * count}])
    _save(HISTORY_PLAN, {
        "sheet": HISTORY_SHEET, "rows": len(body), "hash": digest,
        # Only when readSheets lists no Status History tab: send these first, as their own applyEdits
        "setup_if_missing": [
            {"kind": "addSheet", "name": HISTORY_SHEET},
            {"kind": "setSheetSettings", "sheet": HISTORY_SHEET, "settings": {"lastFrozenRow": 1}},
        ],
        "updates": updates,
    })
    log(f"Status History: {len(rows)} roles to write ({len(updates)} applyEdits): if readSheets lists no "
        f"{HISTORY_SHEET} tab, send setup_if_missing as one applyEdits; then each list in updates as one "
        "applyEdits, in order; then run: python -m jobfinder statuses history-written")
    return 0


def history_written(log=print) -> int:
    plan = _load(HISTORY_PLAN, None)
    if not plan:
        log(f"No {HISTORY_PLAN.name}")
        return 1
    snap = _load(SNAPSHOT, {})
    snap["history_sheet"] = {"hash": plan["hash"], "rows": plan["rows"]}
    _save(SNAPSHOT, snap)
    HISTORY_PLAN.unlink()
    log(f"Status History tab holds {plan['rows']} roles")
    return 0
