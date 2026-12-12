"""The Companies tab of the tracker Sheet decides which companies runs search.

Code cannot reach the Sheet. Each scheduled run's Claude session reads the tab
with the Claude Docs connector, saves it to out/companies_cells.json and runs
`python -m jobfinder companies pull`, which keeps a snapshot in
data/companies_sheet.json. Every command then searches the merged list:
companies.toml keeps the technical settings (Workday filters, hosts), the
Sheet decides who is searched.

  Searched unchecked      not searched (the row stays)
  row deleted             not searched (more than MAX_REMOVED at once is taken as a bad read)
  row with a name only    feed looked up (discover.py), searched once found
  5 failed searches       logged, unchecked in the Sheet, Readable "Failing"
  no new role in 180 days unchecked in the Sheet, Run Note says why (settings.toml
                          [companies] idle_days; checking the box again restarts the clock)

After record, `companies writeback` plans the Sheet edits for the columns runs
own (Last Searched, Readable, Run Note, ATS and Board for rows it found, Searched
only when it turns a failing company off) into out/companies_writeback.json. The
session applies them, then `companies written` marks them done. Company,
Curated Filter, Notes and Favorite are never written for existing rows, except
what the user queued on the Job Search Workbench (see inbox.py): Favorite and
Searched for a star, pause or resume, and deleting the row for a remove. Those
count from the run that reads the queue, and the snapshot follows the deletions.

A profile with its own company list (settings.toml company_list = "own", see
config.py) runs all of this against the Companies tab in its own tracker Sheet,
with its files in its own data and out folders. It reads the main profile's
lookup records too, so a company main already looked up is not looked up again.
"""
from __future__ import annotations

import datetime as dt
import re
import json
from pathlib import Path

from .config import COMPANY_DATA as DATA, COMPANY_OUT as OUT, COMPANY_WRITER, MAIN_DATA, OWN_COMPANIES, rel
from .discover import LABELS, SUPPORTED, discover
from .filters import normalize

SNAPSHOT = DATA / "companies_sheet.json"
FAILS = DATA / "source_failures.json"
# The cloud environment's proxy, refusing a host that is not on its allowlist
PROXY_BLOCK = "agent proxy: no rule or network setting allows this host"
FOUND = DATA / "companies_found.json"            # written by cloud runs
FOUND_HOME = DATA / "companies_found_home.json"  # written by the home PC (careers page scans)
CELLS = OUT / "companies_cells.json"            # readCells of Companies A2:B<n>
CELLS_EXTRA = OUT / "companies_cells_extra.json"  # readCells of the C:D ranges pull asks for
NEED = OUT / "companies_need.json"
WRITEBACK = OUT / "companies_writeback.json"
ACTIVITY = DATA / "company_activity.json"       # per company: when its no-roles clock started
# A profile with its own list also reads the main profile's lookups
MAIN_FOUND = [MAIN_DATA / "companies_found.json", MAIN_DATA / "companies_found_home.json"] if OWN_COMPANIES else []

SHEET = "Companies"
COLUMNS = ["Company", "Searched", "ATS", "Board or Host", "Curated Filter", "Last Searched",
           "Notes", "Readable", "Run Note", "Favorite"]
COL = {name: chr(ord("A") + i) for i, name in enumerate(COLUMNS)}
MAX_FAILS = 5
MAX_REMOVED = 25
IDLE_DAYS = 180       # default for settings.toml [companies] idle_days; 0 turns the rule off


def key(name: str) -> str:
    return normalize(name)


def _load(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _newer(out: dict, recs: dict) -> None:
    for k, rec in recs.items():
        cur = out.get(k)
        if cur is None or cur.get("readable") == "Checking" or rec.get("checked_at", "") >= cur.get("checked_at", ""):
            out[k] = rec


def main_found() -> dict:
    """The main profile's lookups, for a profile with its own list (else empty)."""
    out: dict = {}
    for path in MAIN_FOUND:
        _newer(out, _load(path, {}))
    return out


def read_found() -> dict:
    """Cloud and home PC discovery records; the newer check wins. A profile with
    its own list reads the main profile's records as well."""
    out = main_found()
    _newer(out, _load(FOUND, {}))
    _newer(out, _load(FOUND_HOME, {}))
    return out


def _matches(rec: dict | None, r: dict) -> bool:
    """A discovery record still answers a row: same ATS and Board or Host as when
    it was looked up, or the values the run itself filled in from it."""
    if not rec:
        return False
    if rec.get("input") == _input(r):
        return True
    co = rec.get("company") or {}
    filled = [LABELS.get(co.get("ats")), co.get("board") or co.get("host")]
    ins = rec.get("input") or [None, None]
    return all(r.get(f) in (ins[i], filled[i]) for i, f in enumerate(("ats", "board")))


def _searched(v) -> bool:
    """A blank box counts as checked: a new row is searched unless unchecked."""
    if isinstance(v, str):
        return v.strip().upper() not in ("FALSE", "NO", "0")
    return v is not False


# ---- merging ----------------------------------------------------------------

def merge(toml_companies: list[dict], snap: dict | None = None, found: dict | None = None) -> list[dict]:
    """companies.toml with the Sheet's decisions applied. Without a snapshot
    (the Sheet was never read) the toml list stands as it is."""
    snap = _load(SNAPSHOT, {}) if snap is None else snap
    if not snap.get("rows"):
        return toml_companies
    found = read_found() if found is None else found
    rows: dict[str, dict] = {}
    for r in snap["rows"]:
        rows.setdefault(key(r["name"]), r)
    seen = set(snap.get("seen", []))
    off = snap.get("auto_off", {})
    out, have = [], set()
    for c in toml_companies:
        c = dict(c)
        k = key(c["name"])
        have.add(k)
        r = rows.get(k)
        if r is not None:
            c["enabled"] = _searched(r.get("searched"))
        elif k in seen:
            c["enabled"] = False                  # deleted from the Sheet
        if k in off:
            c["enabled"] = False
        out.append(c)
    for k, r in rows.items():
        if k in have:
            continue
        rec = found.get(k)
        if rec and rec.get("company") and _matches(rec, r):
            out.append(dict(rec["company"], name=r["name"], sheet_only=True,
                            enabled=_searched(r.get("searched")) and k not in off))
    # Pause, resume and remove asked for on the workbench count from this run on
    acts = _queued_actions()
    for c in out:
        a = acts.get(key(c["name"]), {}).get("search")
        if a in ("pause", "remove"):
            c["enabled"] = False
        elif a == "resume":
            c["enabled"] = True
    # One job board is searched once. A row added under another name ("Northwind" for
    # "Northwind Pay") that a lookup finds on a board already searched is skipped,
    # so its roles are not tracked twice; companies.toml rows come first and win.
    boards: dict[tuple, str] = {}
    for c in out:
        b = board_id(c)
        if b is None or not c.get("enabled", True):
            continue
        if b in boards:
            c["enabled"] = False
            c["duplicate_of"] = boards[b]
        else:
            boards[b] = c["name"]
    return out


def board_id(c: dict) -> tuple | None:
    """What makes two companies the same feed: ATS, board or host, and Workday site."""
    where = (c.get("board") or c.get("host") or "").strip().lower()
    if not c.get("ats") or c.get("ats") == "unknown" or not where:
        return None
    return (c["ats"], where, (c.get("site") or "").strip().lower())


def _queued_actions() -> dict[str, dict]:
    """Company key -> {"favorite": star|unstar, "search": pause|resume|remove} from the inbox."""
    from .inbox import ACTIONS, queued_changes
    out: dict[str, dict] = {}
    if not COMPANY_WRITER:      # a profile on the main list changes no Companies tab
        return out
    for ch in queued_changes():
        out.setdefault(key(ch["name"]), {})[ACTIONS[ch["action"]]] = ch["action"]
    return out


def _input(r: dict) -> list:
    return [r.get("ats") or None, r.get("board") or None]


# ---- pull: the Sheet into the snapshot --------------------------------------

def cells_by_row(raw, first_col: str | None = None) -> dict[int, list]:
    """readCells results (one, or a list of parts) as saved by the session: row -> values.
    With first_col, each part's values are placed by the column its range starts at
    (so a J2:J<n> part lands at index 9 beside an A2:B<n> part); a part with no range
    starts at first_col. Without it, values are kept as read."""
    parts = raw if isinstance(raw, list) else [raw]
    cells: dict[int, list] = {}
    for p in parts:
        p = p.get("value", p) if isinstance(p, dict) else p
        rows = p.get("rows", p) if isinstance(p, dict) else {}
        at = 0
        if first_col is not None:
            m = re.match(r"([A-Z]+)\d", str((p.get("range") if isinstance(p, dict) else "") or ""))
            at = ord((m.group(1) if m else first_col)[0]) - ord(first_col)
        for n, vals in (rows or {}).items():
            if first_col is None:
                cells[int(n)] = list(vals)
                continue
            row = cells.setdefault(int(n), [])
            row += [None] * (at + len(vals) - len(row))
            row[at:at + len(vals)] = list(vals)
    return cells


def parse_cells(raw) -> list[dict]:
    """Companies A2:B<n> (or A2:D<n>), and J2:J<n> (Favorite) when read, into rows
    {row, name, searched, ats, board, favorite}. ats and board are None when only
    A:B was read; favorite is None when J was not read."""
    fav_at = ord(COL["Favorite"]) - ord("A")
    by_row = cells_by_row(raw, "A")
    has_fav = any(len(v) > fav_at for v in by_row.values())
    cells = {n: v + [None] * (fav_at + 1 - len(v)) for n, v in by_row.items()}
    out = []
    for n in sorted(cells):
        name, searched, ats, board = cells[n][:4]
        if n < 2 or not isinstance(name, str) or not name.strip() or name.strip() == "Company":
            continue
        out.append({"row": n, "name": name.strip(), "searched": searched,
                    "ats": str(ats).strip() if ats else None,
                    "board": str(board).strip() if board else None,
                    "favorite": _searched(cells[n][fav_at]) if has_fav else None})
    return out


def starred() -> set[str]:
    """Names of the companies starred (Favorite) in the Companies tab, as last read."""
    return {r["name"] for r in _load(SNAPSHOT, {}).get("rows", []) if r.get("favorite")}


def _ranges(rows: list[int]) -> list[str]:
    out = []
    for first, vals in _blocks([(n, None) for n in rows]):
        last = first + len(vals) - 1
        out.append(f"C{first}:D{last}" if last > first else f"C{first}:D{first}")
    return out


def pull(toml_companies: list[dict], raw, log=print, extra=None) -> int:
    """Returns 0 when the snapshot is saved, 2 when ATS and Board are needed for
    some rows first (out/companies_need.json lists the ranges), 1 on a bad read."""
    snap = _load(SNAPSHOT, {})
    prev_rows = {key(r["name"]): r for r in snap.get("rows", [])}
    rows = parse_cells(raw)
    if not rows:
        log("Companies tab read came back empty; keeping the last snapshot")
        return 1
    # ATS and Board matter only for rows not in companies.toml. Only A:B is read
    # each run; C:D is read for those rows alone.
    toml_keys0 = {key(c["name"]) for c in toml_companies}
    extra_cells = cells_by_row(extra) if extra else {}
    need = []
    for r in rows:
        if key(r["name"]) in toml_keys0 or r["ats"] or r["board"]:
            continue
        cd = extra_cells.get(r["row"])
        if cd is not None:
            cd = cd + [None] * (2 - len(cd))
            r["ats"] = str(cd[0]).strip() if cd[0] else None
            r["board"] = str(cd[1]).strip() if cd[1] else None
        elif extra is None:
            need.append(r["row"])
    if need:
        _save(NEED, {"ranges": _ranges(need)})
        log("Read ATS and Board for rows not in companies.toml, save the results as a JSON list to "
            f"{rel(CELLS_EXTRA)}, then run pull again. Ranges: " + ", ".join(_ranges(need)))
        return 2
    for r in rows:                                   # J not read: keep the stars from the last read
        if r.get("favorite") is None:
            r["favorite"] = bool((prev_rows.get(key(r["name"])) or {}).get("favorite"))
    if prev_rows and len(rows) < len(prev_rows) / 2:
        log(f"Companies tab read has {len(rows)} rows, the last had {len(prev_rows)}; "
            "taken as a bad read, keeping the last snapshot")
        return 1
    today = dt.date.today().isoformat()
    now_keys = {key(r["name"]) for r in rows}
    seen = set(snap.get("seen", []))
    gone = sorted(k for k in seen if k not in now_keys)
    if len(gone) > MAX_REMOVED:
        log(f"{len(gone)} rows missing from the Companies tab, more than {MAX_REMOVED}: "
            "deletions ignored this run. Delete fewer at a time, or uncheck Searched")
        keep = [prev_rows[k] for k in gone if k in prev_rows]
        rows += [dict(r, row=None) for r in keep]
        now_keys |= {key(r["name"]) for r in keep}
        gone = []
    removed = dict(snap.get("removed", {}))
    for k in gone:
        removed.setdefault(k, today)
    for k in now_keys:
        removed.pop(k, None)

    # A company turned off for failing comes back when its box is checked again
    off = dict(snap.get("auto_off", {}))
    fails = _load(FAILS, {})
    back = []
    for r in rows:
        k = key(r["name"])
        p = prev_rows.get(k)
        if k in off and _searched(r["searched"]) and p is not None and not _searched(p.get("searched")):
            off.pop(k)
            fails.pop(r["name"], None)
            # Workday failures are counted on the home PC; start this company's count over
            wd = (_wd_fails().get(r["name"]) or {}).get("count", 0)
            snap.setdefault("rechecked", {})[k] = wd
            back.append(r["name"])
    if back:
        act = _load(ACTIVITY, {})
        for name in back:                         # a recheck restarts the no-roles clock
            act[key(name)] = {"name": name, "since": today}
        _save(ACTIVITY, act)

    # Look up rows that are not in companies.toml
    toml_keys = {key(c["name"]) for c in toml_companies}
    found = _load(FOUND, {})
    home = _load(FOUND_HOME, {})
    shared = main_found()                                  # a profile with its own list: main's lookups
    looked = []
    for r in rows:
        k = key(r["name"])
        if k in toml_keys or r.get("row") is None:
            continue
        rec = found.get(k)
        if _matches(rec, r) and rec.get("readable") != "Checking":
            continue
        h = home.get(k)
        if _matches(h, r):
            continue                                       # the home PC already checked it
        m = shared.get(k)
        if _matches(m, r) and m.get("readable") != "Checking":
            continue                                       # the main profile already looked it up
        found[k] = discover(r["name"], r.get("ats"), r.get("board"), web=False)
        looked.append(f"{r['name']}: {found[k]['readable']} ({found[k]['note']})")

    snap.update({"read_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                 "rows": rows, "seen": sorted(seen | now_keys), "removed": removed, "auto_off": off})
    snap.setdefault("written", {})
    _save(SNAPSHOT, snap)
    _save(FOUND, found)
    _save(FAILS, fails)

    unchecked = [r["name"] for r in rows if not _searched(r["searched"])]
    log(f"Companies tab: {len(rows)} rows, {len(unchecked)} unchecked")
    if gone:
        log(f"  Deleted from the tab, no longer searched: {', '.join(gone)}")
    if back:
        log(f"  Checked again after failing, searched again: {', '.join(back)}")
    for line in looked:
        log(f"  Looked up {line}")
    return 0


# ---- Sheet revision: skip the read when nothing changed ---------------------

def check_revision(revision: int, log=print) -> int:
    """Step 0. The workbook's revision now, from readSheets. Prints SKIP when it
    is the revision the last run left it at (nobody edited since), else READ."""
    snap = _load(SNAPSHOT, {})
    snap["read_revision"] = revision
    if snap.get("rows"):
        _save(SNAPSHOT, snap)
    if snap.get("rows") and snap.get("clean_revision") == revision:
        log(f"SKIP: the Sheet is unchanged since the last run (revision {revision}); using the snapshot")
        return 0
    log(f"READ: the Sheet changed since the last run (revision {revision}); read Companies A2:B<last row> and J2:J<last row> (Favorite)")
    return 0


def record_revision(before: int, after: int, updates: int, log=print) -> int:
    """End of the run. `before` is the revision readSheets gave just before the
    run's own Sheet writes, `after` the one its last update returned, `updates`
    how many applyEdits it sent. If nobody else edited since step 0 and between
    those writes, `after` is a revision the next run can skip reading at."""
    snap = _load(SNAPSHOT, {})
    if not snap:
        return 0
    clean = before == snap.get("read_revision") and after == before + updates
    snap["clean_revision"] = after if clean else None
    _save(SNAPSHOT, snap)
    log(f"Sheet revision {after} recorded" + ("" if clean else
        "; the Sheet was edited during the run, so the next run reads the Companies tab"))
    return 0


# ---- failures ---------------------------------------------------------------

def _wd_fails() -> dict:
    from .workday_cache import read_cache
    return read_cache().get("fail_counts") or {}


def record_failures(source_ok: dict, failed: dict[str, str], log=print) -> list[str]:
    """Count failed searches in a row per company. Returns companies that just
    reached MAX_FAILS; they are turned off and unchecked by the next writeback."""
    fails = _load(FAILS, {})
    today = dt.date.today().isoformat()
    for name in source_ok:
        fails.pop(name, None)
    blocked = []
    for name, err in failed.items():
        # The cloud's network proxy refusing a host says nothing about the employer
        # (Dec 11, 2026): it is not counted, and a count built from such blocks starts over
        if PROXY_BLOCK in err:
            blocked.append(name)
            if PROXY_BLOCK in fails.get(name, {}).get("last_error", ""):
                fails.pop(name)
            continue
        f = fails.setdefault(name, {"count": 0, "since": today})
        f["count"] += 1
        f["last_error"] = err[:200]
        f["last_at"] = today
    _save(FAILS, fails)
    # Workday is read from the home PC, which counts its own failures
    snap = _load(SNAPSHOT, {})
    off = snap.get("auto_off", {})
    rechecked = snap.get("rechecked", {})
    wd = _wd_fails()
    for k in list(rechecked):                    # the home PC's count started over
        n = next((f.get("count", 0) for nm, f in wd.items() if key(nm) == k), 0)
        if n < rechecked[k]:
            rechecked.pop(k)
    newly = []
    for name, f in list(fails.items()) + list(_wd_fails().items()):
        n = f.get("count", 0) - rechecked.get(key(name), 0)
        if n >= MAX_FAILS and key(name) not in off:
            off[key(name)] = {"name": name, "at": today, "count": f["count"],
                              "error": f.get("last_error", ""), "unchecked": False}
            newly.append(name)
    if snap:
        snap["auto_off"] = off
        snap["rechecked"] = rechecked
        _save(SNAPSHOT, snap)
    for name in newly:
        log(f"  {name}: {MAX_FAILS} failed searches in a row; turned off and unchecked in the Sheet")
    if blocked:
        log(f"  Blocked by the cloud network allowlist, not counted as failures: {', '.join(blocked)}")
    return newly


def idle_days() -> int:
    from .config import load_settings
    try:
        return int((load_settings().get("companies") or {}).get("idle_days", IDLE_DAYS))
    except (TypeError, ValueError, OSError):
        return IDLE_DAYS


def record_idle(companies: list[dict], log=print, today: dt.date | None = None) -> list[str]:
    """Turn off searched companies that added no role to the tracker in idle_days.
    A company's clock starts the first run this rule sees it searched, starts
    over whenever it is turned back on after being off, and restarts with each
    role it adds. Like a failing company, it is unchecked in
    the Sheet by the next writeback and comes back when the box is checked."""
    days = idle_days()
    today = today or dt.date.today()
    iso = today.isoformat()
    from .store import read_roles
    newest: dict[str, str] = {}
    for r in read_roles():
        k, d = key(r.get("Company") or ""), (r.get("Date Found") or "")[:10]
        if k and d > newest.get(k, ""):
            newest[k] = d
    act = _load(ACTIVITY, {})
    snap = _load(SNAPSHOT, {})
    off = snap.get("auto_off", {})
    newly = []
    for c in companies:
        if c.get("ats") not in SUPPORTED:
            continue
        k = key(c["name"])
        a = act.get(k)
        if not c.get("enabled", True):
            if a and not a.get("paused_at"):
                a["paused_at"] = iso              # not searched: the clock waits
            continue
        if not a or a.get("paused_at") or "since" not in a:   # new, or turned back on
            a = act[k] = {"name": c["name"], "since": iso}
        start = max(a["since"], newest.get(k, ""))
        if days <= 0 or k in off:
            continue
        if (today - dt.date.fromisoformat(start)).days >= days:
            off[k] = {"name": c["name"], "at": iso, "reason": "idle", "days": days, "since": start,
                      "count": 0, "error": "", "unchecked": False}
            newly.append(c["name"])
    _save(ACTIVITY, act)
    if snap:
        snap["auto_off"] = off
        _save(SNAPSHOT, snap)
    for name in newly:
        log(f"  {name}: no new roles in {days} days; turned off and unchecked in the Sheet")
    return newly


# ---- writeback: run owned columns back to the Sheet -------------------------

def _local(iso: str | None):
    if not iso:
        return None
    from .pipeline import LOCAL_TZ
    t = dt.datetime.fromisoformat(iso)
    if t.tzinfo:
        t = t.astimezone(LOCAL_TZ)
    return t.strftime("%Y-%m-%dT%H:%M:%S")


def _board_text(c: dict) -> str | None:
    return c.get("board") or c.get("host")


LAST_SEARCHED_DAYS = 7      # Last Searched is rewritten when this old, or when a company fails


def desired(toml_companies: list[dict], snap: dict, state: dict, found: dict) -> dict[str, dict]:
    """Per company key: the values runs own, by column letter."""
    written = snap.get("written", {})
    fails = _load(FAILS, {})
    wd_fails = _wd_fails()
    by_key = {key(c["name"]): c for c in toml_companies}
    off = snap.get("auto_off", {})
    dupes = {key(c["name"]): c["duplicate_of"] for c in merge(toml_companies, snap, found) if c.get("duplicate_of")}
    out = {}
    for r in snap.get("rows", []):
        if r.get("row") is None:
            continue
        k = key(r["name"])
        v: dict = {}
        c = by_key.get(k)
        rec = found.get(k) if c is None else None
        name = c["name"] if c else r["name"]
        if c is not None:
            readable = "Yes" if c.get("ats") in SUPPORTED else "No"
            note = None
            if readable == "No":
                label = LABELS.get(c.get("ats"), c.get("ats") or "Unknown")
                note = ("No supported feed found yet" if c.get("ats") in (None, "unknown")
                        else f"Uses {label}; no reader yet")
        elif _matches(rec, r):
            readable, note = rec.get("readable", "No"), rec.get("note")
            co = rec.get("company")
            if co and not r.get("ats"):
                v[COL["ATS"]] = LABELS[co["ats"]]
            if co and not r.get("board"):
                v[COL["Board or Host"]] = _board_text(co)
        else:
            readable, note = "Checking", "Looked up on the next run"
        f = fails.get(name) or wd_fails.get(name)
        if k in off:
            o = off[k]
            if o.get("reason") == "idle":
                note = f"Turned off {o['at']}: no new roles in {o.get('days', IDLE_DAYS)} days. Check Searched to search it again"
            else:
                readable = "Failing"
                note = f"Turned off {o['at']} after {o['count']} failed searches in a row. Last error: {o.get('error', '')}"
            if not o.get("unchecked") and _searched(r.get("searched")):
                v[COL["Searched"]] = False
        elif f and f.get("count"):
            note = f"{f['count']} failed searches in a row. Last error: {f.get('last_error', '')}"
        if k in dupes:
            note = f"Same job board as {dupes[k]}, so not searched again. Remove this row"
        v[COL["Readable"]] = readable
        v[COL["Run Note"]] = note
        last = _local(state.get(name))
        if last:
            # A date, rewritten only when the one in the Sheet is a week old or the
            # company is failing, so most runs leave the column alone. It answers
            # "is this company still being searched?", not "when exactly".
            day = last[:10]
            shown = (written.get(k, {}).get(COL["Last Searched"]) or {}).get("date")
            try:
                age = (dt.date.fromisoformat(day) - dt.date.fromisoformat(shown)).days if shown else None
            except (TypeError, ValueError):
                age = None
            failing = k in off or bool(f and f.get("count"))
            v[COL["Last Searched"]] = ({"date": day} if age is None or age >= LAST_SEARCHED_DAYS or failing
                                       else {"date": shown})
        out[k] = v
    return out


def _blocks(cells: list[tuple[int, object]]) -> list[tuple[int, list]]:
    """Consecutive rows into blocks: [(first row, [values])]."""
    out: list[tuple[int, list]] = []
    for row, val in sorted(cells, key=lambda x: x[0]):
        if out and out[-1][0] + len(out[-1][1]) == row:
            out[-1][1].append(val)
        else:
            out.append((row, [val]))
    return out


def _block_edits(col: str, first: int, vals: list) -> list[dict]:
    """Edits for one block of rows. A long run of one value (the day's Last
    Searched date, Readable "Yes") is written once and copied in doubling steps,
    so a run's edits stay small however many rows the tab has."""
    edits, i, pending = [], 0, []

    def flush(at):
        if pending:
            edits.append({"kind": "writeCells", "sheet": SHEET, "topLeft": f"{col}{at}",
                          "rows": [[x] for x in pending]})
    start = first
    while i < len(vals):
        j = i
        while j < len(vals) and vals[j] == vals[i]:
            j += 1
        n = j - i
        if n >= 16:
            flush(start)
            pending = []
            top = first + i
            edits.append({"kind": "writeCells", "sheet": SHEET, "topLeft": f"{col}{top}", "rows": [[vals[i]]]})
            done = 1
            while done < n:
                k = min(done, n - done)
                src = f"{col}{top}" if k == 1 else f"{col}{top}:{col}{top + k - 1}"
                edits.append({"kind": "copyCells", "sheet": SHEET, "range": src,
                              "toSheet": SHEET, "toTopLeft": f"{col}{top + done}"})
                done += k
            start = first + j
        else:
            if not pending:
                start = first + i
            pending += vals[i:j]
        i = j
    flush(start)
    return edits


def plan_writeback(toml_companies: list[dict], log=print) -> dict | None:
    from .store import read_source_state
    snap = _load(SNAPSHOT, {})
    if not snap.get("rows"):
        log("No Companies tab snapshot yet; nothing to write back")
        return None
    state = read_source_state()
    found = read_found()
    want = desired(toml_companies, snap, state, found)
    written = snap.get("written", {})
    rownum = {key(r["name"]): r["row"] for r in snap["rows"] if r.get("row")}
    by_col: dict[str, list] = {}
    record: dict[str, dict] = {}
    for k, vals in want.items():
        for col, val in vals.items():
            if written.get(k, {}).get(col, "__none__") == val:
                continue
            if val is None and col not in written.get(k, {}):
                continue                         # never written, nothing to clear
            by_col.setdefault(col, []).append((rownum[k], val))
            record.setdefault(k, {})[col] = val
    edits = []
    for col, cells in sorted(by_col.items()):
        for first, vals in _blocks(cells):
            edits += _block_edits(col, first, vals)

    # Companies in companies.toml that the Sheet has never had: new rows at the bottom
    seen = set(snap.get("seen", []))
    last = max(r["row"] for r in snap["rows"] if r.get("row"))
    new = [c for c in toml_companies if key(c["name"]) not in seen]
    # Companies queued on the Job Search Workbench: name-only rows, looked up next run
    from .inbox import queued_companies
    have = seen | {key(c["name"]) for c in toml_companies}
    for q in queued_companies():
        name = q["name"]
        if key(name) not in have:
            have.add(key(name))
            # A queued careers link goes in Board or Host, where discover looks for it
            new.append({"name": name, "enabled": True, "ats": None, "note": "Added from the workbench",
                        "inbox": True, "host": q["link"] or None})
    appended, appended_off = [], []
    if new:
        rows = []
        for c in new:
            readable = "Checking" if c.get("inbox") else ("Yes" if c.get("ats") in SUPPORTED else "No")
            curated = ("Job family" if c.get("facets") else "Keyword search") if c.get("ats") == "workday" else None
            rows.append([c["name"], c.get("enabled", True), LABELS.get(c.get("ats"), c.get("ats")),
                         _board_text(c), curated, _local(state.get(c["name"])) and {"date": _local(state.get(c["name"]))[:10]},
                         c.get("note"), readable, None, False])
            appended.append(c["name"])
            if not c.get("enabled", True):
                appended_off.append(c["name"])
        appends = [{"kind": "insertRows", "sheet": SHEET, "besideRow": last, "side": "below", "count": len(rows)},
                   {"kind": "writeCells", "sheet": SHEET, "topLeft": f"A{last + 1}", "rows": rows}]
    else:
        appends = []

    # Parts small enough for one update each: about 5,000 cells and 64 operations
    # at most (a writeCells counts up to 2, a copyCells up to 5)
    updates, part, cells, ops = [], [], 0, 0
    for e in edits:
        n = len(e.get("rows", []))
        o = 5 if e["kind"] == "copyCells" else 2
        if part and (ops + o > 60 or cells + n > 3000):
            updates.append(part)
            part, cells, ops = [], 0, 0
        part.append(e)
        cells += n
        ops += o
    if part:
        updates.append(part)
    if appends:
        updates.append(appends)

    # Company changes asked for on the workbench: Favorite (J) and Searched (B)
    # cells, then removed rows, last and bottom up so no other edit's row moves
    acts = _queued_actions()
    changes, cells_ch, removes = [], [], []
    for k, a in acts.items():
        n = rownum.get(k)
        if not n:
            continue
        name = next(r["name"] for r in snap["rows"] if r.get("row") == n)
        if a.get("favorite"):
            cells_ch.append({"kind": "writeCells", "sheet": SHEET, "topLeft": f"{COL['Favorite']}{n}", "rows": [[a["favorite"] == "star"]]})
            changes.append({"name": name, "action": a["favorite"], "row": n})
        if a.get("search") in ("pause", "resume"):
            cells_ch.append({"kind": "writeCells", "sheet": SHEET, "topLeft": f"{COL['Searched']}{n}", "rows": [[a["search"] == "resume"]]})
            changes.append({"name": name, "action": a["search"], "row": n})
        elif a.get("search") == "remove":
            removes.append(n)
            changes.append({"name": name, "action": "remove", "row": n})
    for i in range(0, len(cells_ch), 30):
        updates.append(cells_ch[i:i + 30])
    if removes:
        updates.append([{"kind": "deleteRows", "sheet": SHEET, "rows": str(n)} for n in sorted(removes, reverse=True)])

    rows_sorted = sorted((r for r in snap["rows"] if r.get("row")), key=lambda r: r["row"])
    picks = {rows_sorted[0]["row"]: rows_sorted[0], rows_sorted[-1]["row"]: rows_sorted[-1],
             rows_sorted[len(rows_sorted) // 2]["row"]: rows_sorted[len(rows_sorted) // 2]}
    plan = {
        "sheet": SHEET,
        "verify": [{"cell": f"A{n}", "value": r["name"]} for n, r in sorted(picks.items())],
        "updates": updates,
        "record": record,
        "appended": appended,
        "appended_off": appended_off,
        "changes": changes,
        "summary": f"{sum(len(u) for u in updates)} edits in {len(updates)} updates; "
                   f"{len(record)} rows changed; {len(appended)} rows added"
                   + (f"; {len(changes)} company changes from the workbench" if changes else ""),
    }
    _save(WRITEBACK, plan)
    log(f"Companies tab writeback: {plan['summary']} ({rel(WRITEBACK)})")
    return plan


def mark_written(log=print) -> int:
    plan = _load(WRITEBACK, None)
    if not plan:
        log(f"No {rel(WRITEBACK)}")
        return 1
    snap = _load(SNAPSHOT, {})
    written = snap.setdefault("written", {})
    for k, vals in plan["record"].items():
        written.setdefault(k, {}).update(vals)
    off = snap.get("auto_off", {})
    for k, vals in plan["record"].items():
        if COL["Searched"] in vals and k in off:
            off[k]["unchecked"] = True
            for r in snap["rows"]:
                if key(r["name"]) == k:
                    r["searched"] = False
    if plan.get("appended"):
        last = max(r["row"] for r in snap["rows"] if r.get("row"))
        for i, name in enumerate(plan["appended"], 1):
            snap["rows"].append({"row": last + i, "name": name, "searched": name not in plan.get("appended_off", []),
                                 "ats": None, "board": None})
        snap["seen"] = sorted(set(snap.get("seen", [])) | {key(n) for n in plan["appended"]})
    # Company changes from the workbench: the snapshot follows the Sheet, so a run
    # that skips reading the tab still has the right rows (removed rows shift the rest up)
    for ch in plan.get("changes", []):
        for r in snap["rows"]:
            if r.get("row") == ch["row"] and ch["action"] in ("pause", "resume"):
                r["searched"] = ch["action"] == "resume"
            if r.get("row") == ch["row"] and ch["action"] in ("star", "unstar"):
                r["favorite"] = ch["action"] == "star"
    for n in sorted((ch["row"] for ch in plan.get("changes", []) if ch["action"] == "remove"), reverse=True):
        snap["rows"] = [r for r in snap["rows"] if r.get("row") != n]
        for r in snap["rows"]:
            if r.get("row") and r["row"] > n:
                r["row"] -= 1
    _save(SNAPSHOT, snap)
    WRITEBACK.unlink()
    log(f"Companies tab writeback recorded: {plan['summary']}")
    return 0


# ---- home PC: careers page scans -------------------------------------------

def discover_pending(toml_companies: list[dict], web: bool = False, log=print) -> int:
    """Rows still "Checking" (a careers page link the cloud cannot open): scan
    them. Run by scripts/workday_refresh.py on the home PC with web=True."""
    snap = _load(SNAPSHOT, {})
    toml_keys = {key(c["name"]) for c in toml_companies}
    found, home = _load(FOUND, {}), _load(FOUND_HOME, {})
    shared = main_found()
    n = 0
    for r in snap.get("rows", []):
        k = key(r["name"])
        if k in toml_keys or r.get("row") is None or _matches(home.get(k), r):
            continue
        for rec in (found.get(k), shared.get(k)):
            if _matches(rec, r) and rec.get("readable") != "Checking":
                break
        else:
            rec = None
        if rec is not None:
            continue
        home[k] = discover(r["name"], r.get("ats"), r.get("board"), web=web)
        log(f"  Looked up {r['name']}: {home[k]['readable']} ({home[k]['note']})")
        n += 1
    if n:
        _save(FOUND_HOME, home)
    return 0


# ---- preview ----------------------------------------------------------------

def preview(toml_companies: list[dict], log=print) -> int:
    snap = _load(SNAPSHOT, {})
    if not snap.get("rows"):
        log(f"No Companies tab snapshot yet ({rel(SNAPSHOT)}). Runs use companies.toml as is.")
        return 0
    merged = merge(toml_companies, snap)
    before = {c["name"]: c.get("enabled", True) for c in toml_companies}
    after = {c["name"]: c.get("enabled", True) for c in merged}
    off = [n for n in after if before.get(n, True) and not after[n] and n in before]
    on = [n for n in after if n in before and not before[n] and after[n]]
    extra = [c["name"] for c in merged if c.get("sheet_only")]
    found = read_found()
    rows_keys = {key(r["name"]) for r in snap["rows"]}
    pending = [r["name"] for r in snap["rows"]
               if key(r["name"]) not in {key(n) for n in before} and r["name"] not in extra]
    log(f"Snapshot read {snap.get('read_at')}: {len(snap['rows'])} rows")
    log(f"Searched after merge: {sum(after.values())} of {len(after)} "
        f"(companies.toml alone: {sum(before.values())})")
    log(f"Turned off by the Sheet: {', '.join(off) or 'none'}")
    log(f"Turned on by the Sheet: {', '.join(on) or 'none'}")
    log(f"Added from the Sheet: {', '.join(extra) or 'none'}")
    log("Waiting for a feed: " + (", ".join(f"{n} ({(found.get(key(n)) or {}).get('note', 'not looked up')})"
                                             for n in pending) or "none"))
    log(f"Never on the Sheet (will be added): "
        f"{', '.join(n for n in before if key(n) not in set(snap.get('seen', [])) and key(n) not in rows_keys) or 'none'}")
    offs = list(snap.get("auto_off", {}).values())
    log(f"Turned off for failing: {', '.join(o['name'] for o in offs if o.get('reason') != 'idle') or 'none'}")
    log(f"Turned off for no new roles in {idle_days()} days: {', '.join(o['name'] for o in offs if o.get('reason') == 'idle') or 'none'}")
    return 0
