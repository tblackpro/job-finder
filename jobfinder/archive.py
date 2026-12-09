"""Roles Archive: old roles the user is done with leave the Roles tab.

Once a day (the first run of the day that reaches step 7) the run's Claude
session reads Status (A) and Dedup Key (V) for the bottom of the Roles tab,
from the first row old enough to move (the row order tracker_status.py keeps
says where that is), saves them to out/archive_cells.json and runs
`python -m jobfinder archive plan`. If a key read there is not the role the
order expects (the tab was sorted), plan asks for every row once instead.
Before any order is saved, the read is every row. A role whose Status is one of [tracker] archive_statuses (Ignored,
Passed, Rejected, Closed) and that was found more than archive_after_days ago
moves to the Roles Archive tab: one applyEdits copies its whole row there
(Status and My Notes as the user left them) and then deletes it from Roles, so
either both happen or neither does.

  - Nothing is lost locally: data/roles.csv keeps every role, so an archived
    role is never added again, and data/sheet_status.json keeps its status,
    so archived Passed and Rejected roles still count as worked through.
  - The read also refreshes the status of the roles it covers in
    data/sheet_status.json; the last 10 days come from the status read.
  - At most MAX_ROWS rows move in one run, the oldest first, so one update
    stays well under the Sheet's size limit. The rest move the next day.
  - Status and My Notes are never changed. Moving the row whole is the one
    exception to "runs never change existing rows", which the user asked for.
"""
from __future__ import annotations

import datetime as dt

from .config import OUT, load_settings
from . import tracker_status as T

SHEET = "Roles"
ARCHIVE = "Roles Archive"
LAST_COL = "V"
CELLS = OUT / "archive_cells.json"
PLAN = OUT / "archive_plan.json"
RANGE = OUT / "archive_range.json"
MAX_ROWS = 150                       # 150 rows x 22 columns: about 3,300 cells a run
DEFAULT_DAYS = 30
DEFAULT_STATUSES = ["Ignored", "Passed", "Rejected", "Closed"]


def settings() -> tuple[int, set[str]]:
    t = load_settings().get("tracker", {})
    days = int(t.get("archive_after_days", DEFAULT_DAYS))
    # Never inside the window the status read covers, so row numbers there stay put
    days = max(days, T.RECENT_DAYS + 1)
    return days, set(t.get("archive_statuses", DEFAULT_STATUSES))


def _today(now: dt.datetime) -> str:
    return now.date().isoformat()


def check(now: dt.datetime | None = None, log=print) -> int:
    """SKIP when today's archive check already ran, else READ."""
    from .pipeline import now_local
    now = now or now_local()
    snap = T._load(T.SNAPSHOT, {})
    if snap.get("archive_checked") == _today(now):
        log("SKIP: the Roles Archive check already ran today")
        return 0
    from .store import read_roles
    days, _ = settings()
    cutoff = now - dt.timedelta(days=days)
    archived = {k for k, v in snap.get("roles", {}).items() if v.get("archived")}
    old = [r for r in read_roles() if r["Dedup Key"] not in archived
           and (t := T.found_at({"found": r.get("Date Found", ""), "slot": r.get("Run Slot", "")})) and t < cutoff]
    if not old:
        log(f"SKIP: no role on the Roles tab was found more than {days} days ago")
        return 0
    pred = T.predicted_order(snap)
    if pred is None:
        T._save(RANGE, {"full": True})
        return _ask_full(log)
    keys = {r["Dedup Key"] for r in old}
    rows = [i + 2 for i, k in enumerate(pred) if k in keys]
    if not rows:
        log(f"SKIP: no role found more than {days} days ago is on the Roles tab")
        return 0
    first, last = min(rows), len(pred) + 1
    T._save(RANGE, {"first": first, "last": last, "predicted": pred})
    log(f"READ: readCells Roles A{first}:A{last} and {', '.join(T.key_parts(first, last))} "
        "(one readCells for each; a result too large to show is saved to a file: put {\"saved\": \"<path>\"} "
        "in its place), save them all as a JSON list to out/archive_cells.json, then run: python -m jobfinder archive plan")
    return 0


def _ask_full(log, why: str = "") -> int:
    log((why + ": " if why else "READ: ") + "readCells Roles A2:A<last row> and V2:V<last row> in parts of "
        f"{T.KEY_PART} rows (V2:V{T.KEY_PART + 1}, V{T.KEY_PART + 2}:V{2 * T.KEY_PART + 1}, ...; last row from "
        "readSheets; a result too large to show is saved to a file: put {\"saved\": \"<path>\"} in its place), "
        "save them all as a JSON list to out/archive_cells.json, then run: python -m jobfinder archive plan")
    return 2 if why else 0


def plan(raw, now: dt.datetime | None = None, log=print) -> int:
    from .pipeline import now_local
    from .store import read_roles
    now = now or now_local()
    days, statuses = settings()
    rows = {n: r for n, r in T.parse(raw).items() if r.get("key")}
    snap = T._load(T.SNAPSHOT, {})
    roles = snap.setdefault("roles", {})
    local = {r["Dedup Key"]: r for r in read_roles()}
    archived = {k for k, v in roles.items() if v.get("archived")}
    rng = T._load(RANGE, {})
    part = bool(rng.get("predicted")) and not rng.get("full")
    expected = (rng["last"] - rng["first"] + 1) if part else len(set(local) - archived)
    if not rows or len(rows) < expected / 2:
        log(f"Roles tab read has {len(rows)} rows, about {expected} expected; taken as a bad read, nothing archived")
        return 1
    if part:
        pred = rng["predicted"]
        wrong = [n for n, r in sorted(rows.items()) if n - 2 >= len(pred) or pred[n - 2] != r["key"]]
        if wrong:
            T._save(RANGE, {"full": True})
            return _ask_full(log, f"Row {wrong[0]} is not the role expected there (the tab was sorted?), so every row once")
        order = pred[:rng["first"] - 2] + [rows[n]["key"] for n in sorted(rows)]
    else:
        order = [rows[n]["key"] for n in sorted(rows)]
    snap["order"], snap["pending"] = order, []

    cutoff = now - dt.timedelta(days=days)
    picks = []
    for n, r in rows.items():
        lr = local.get(r["key"])
        if not lr:
            continue                                 # a row the runs did not write: leave it
        status = r.get("status") or "New"
        v = roles.setdefault(r["key"], {})
        v.update(status=status, company=lr.get("Company", ""), title=lr.get("Title", ""),
                 found=lr.get("Date Found", ""))
        v.pop("archived", None)                      # it is on Roles, whatever an old run thought
        t = T.found_at({"found": lr.get("Date Found", ""), "slot": lr.get("Run Slot", "")})
        if status in statuses and t and t < cutoff:
            picks.append(n)
    due = sorted(picks)
    picks = due[-MAX_ROWS:]                          # newest roles sit on top: the bottom rows are the oldest
    left = len(due) - len(picks)
    snap["archive_checked"] = _today(now)
    T._save(T.SNAPSHOT, snap)
    RANGE.unlink(missing_ok=True)

    if not picks:
        if PLAN.exists():
            PLAN.unlink()
        log(f"Roles Archive: nothing to move ({', '.join(sorted(statuses))} older than {days} days)")
        return 0

    blocks = T._blocks(picks)
    edits = [{"kind": "insertRows", "sheet": ARCHIVE, "besideRow": 2, "side": "above", "count": len(picks)}]
    dest = 2
    for first, count in blocks:                      # same order as on Roles
        edits.append({"kind": "copyCells", "sheet": SHEET, "range": f"A{first}:{LAST_COL}{first + count - 1}",
                      "toSheet": ARCHIVE, "toTopLeft": f"A{dest}"})
        dest += count
    for first, count in reversed(blocks):            # bottom first, so the row numbers above stay right
        last = first + count - 1
        edits.append({"kind": "deleteRows", "sheet": SHEET, "rows": f"{first}:{last}" if count > 1 else str(first)})
    check_rows = sorted({picks[0], picks[len(picks) // 2], picks[-1]})
    T._save(PLAN, {
        "count": len(picks),
        "keys": [rows[n]["key"] for n in picks],
        "verify": [{"cell": f"A{n}", "value": rows[n].get("status") or "New"} for n in check_rows]
                  + [{"cell": f"V{n}", "value": rows[n]["key"]} for n in check_rows],
        # Only when readSheets lists no Roles Archive tab: send these first, as their own applyEdits
        "setup_if_missing": [
            {"kind": "addSheet", "name": ARCHIVE},
            {"kind": "copyCells", "sheet": SHEET, "range": f"A1:{LAST_COL}1", "toSheet": ARCHIVE, "toTopLeft": "A1"},
            {"kind": "setSheetSettings", "sheet": ARCHIVE, "settings": {"lastFrozenRow": 1}},
        ],
        "edits": edits,
    })
    by: dict[str, int] = {}
    for n in picks:
        s = rows[n].get("status") or "New"
        by[s] = by.get(s, 0) + 1
    log(f"Roles Archive: {len(picks)} roles to move (" + ", ".join(f"{k} {v}" for k, v in sorted(by.items()))
        + f"; found more than {days} days ago)" + (f", {left} more next run" if left else ""))
    log("  Send out/archive_plan.json: readCells each verify cell (any difference: skip and say so); "
        "if readSheets lists no Roles Archive tab, send setup_if_missing as one applyEdits; "
        "then edits as one applyEdits; then run: python -m jobfinder archive written")
    return 0


def written(now: dt.datetime | None = None, log=print) -> int:
    from .pipeline import now_local
    now = now or now_local()
    p = T._load(PLAN, None)
    if not p:
        log("No out/archive_plan.json")
        return 1
    snap = T._load(T.SNAPSHOT, {})
    roles = snap.setdefault("roles", {})
    for k in p["keys"]:
        roles.setdefault(k, {})["archived"] = _today(now)
    T._save(T.SNAPSHOT, snap)
    T.note_removed(p["keys"])
    PLAN.unlink()
    log(f"Moved {p['count']} roles to the Roles Archive tab")
    return 0
