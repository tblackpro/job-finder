"""One search at a time, across scheduled runs and Run a search now (Backlog 2).

  python -m jobfinder lock take --by "12:00"   TAKEN or HELD (exit 0 or 3)
  python -m jobfinder lock release             the search is done
  python -m jobfinder lock status              who holds it, if anyone

A run takes the lock right after it checks out main, then commits and pushes
data/search_lock.json. The push is what makes it safe: if another search
pushed its lock first, this push is refused, the run fetches main again and
`take` then says HELD. A run that finds the lock HELD does not search: a
scheduled run waits for its next slot (each company's window catches up), a
Run now says a search is already running. The run releases the lock in its
last commit. A lock older than STALE_MINUTES is a run that died and is taken
over.
"""
from __future__ import annotations

import datetime as dt
import json

from .config import MAIN_DATA, rel

LOCK = MAIN_DATA / "search_lock.json"    # shared by every profile: one search at a time
STALE_MINUTES = 90


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def read() -> dict | None:
    try:
        d = json.loads(LOCK.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("at") else None
    except (OSError, ValueError):
        return None


def held(now: dt.datetime | None = None) -> dict | None:
    """The lock if a live search holds it, else None."""
    d = read()
    if not d:
        return None
    try:
        at = dt.datetime.fromisoformat(d["at"])
    except ValueError:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=dt.timezone.utc)
    return d if (now or _now()) - at < dt.timedelta(minutes=STALE_MINUTES) else None


def take(by: str, profile: str = "", now: dt.datetime | None = None, log=print) -> int:
    now = now or _now()
    h = held(now)
    if h:
        log(f"HELD: a search is running ({h.get('by', '?')}, since {h['at']}). Do not search: "
            "a scheduled run waits for its next slot, Run now reports it")
        return 3
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    LOCK.write_text(json.dumps({"by": by, "profile": profile, "at": now.isoformat(timespec="seconds")}, indent=1),
                    encoding="utf-8")
    log(f"TAKEN by {by}. Commit and push {rel(LOCK)} now; if the push is refused, fetch main and take again")
    return 0


def release(log=print) -> int:
    if LOCK.exists():
        LOCK.unlink()
        log(f"Released: {rel(LOCK)} removed; commit it with the run's data")
    else:
        log("No lock to release")
    return 0


def status(log=print) -> int:
    h = held()
    if h:
        log(f"Held by {h.get('by', '?')} since {h['at']}")
    elif read():
        log("A lock is left from a run that stopped; the next search takes it over")
    else:
        log("Free")
    return 0
