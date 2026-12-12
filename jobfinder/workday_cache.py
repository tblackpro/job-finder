"""Workday, read from a home connection.

Workday throttles data center networks (Anthropic's cloud and GitHub's runners
both get "429 Too Many Requests"), but answers a home connection. So a small
job on the user's own PC reads the Workday companies on its own clock (hourly
since Dec 12, 2026) ahead of the cloud runs and saves the senior product type
roles, with full descriptions, to data/workday_cache.json. Cloud runs read that
file instead of calling Workday.

If the PC is asleep, the cache simply is not refreshed: cloud runs treat those
companies as waiting, and each company's own lookback window catches up later.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
import time

from . import filters as F
from .config import MAIN_DATA as DATA, Profile, load_profile   # shared by every profile
from .models import Posting
from .sources import FetchError, fetch_workday, workday_detail
from .store import read_source_state

CACHE = DATA / "workday_cache.json"
# A quiet company (no title match in workday_quiet_days) is read again only
# once its cache entry is this old, so about once a day instead of every refresh
QUIET_EVERY_HOURS = 20
# Detail fields a cached posting keeps, so a role already read is not read again
DETAIL_FIELDS = ("description", "salary_min", "salary_max", "salary_text", "posted_at", "remote", "location")
_clock = time.monotonic        # tests replace this to step past the time limit


def read_cache() -> dict:
    if not CACHE.exists():
        return {"companies": {}}
    return json.loads(CACHE.read_text(encoding="utf-8"))


def write_cache(cache: dict) -> None:
    """Write the whole file to a temporary file beside it, then swap it in, so a
    refresh stopped mid write never leaves a half written cache."""
    DATA.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".workday_cache.", suffix=".tmp", dir=DATA)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(cache, indent=1) + "\n")
        os.replace(tmp, CACHE)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _workday(profile: Profile) -> list[dict]:
    return [c for c in profile.companies if c.get("ats") == "workday" and c.get("enabled", True)]


def _iso(t: dt.datetime) -> str:
    return t.isoformat(timespec="seconds")


def is_quiet(entry: dict | None, now: dt.datetime, quiet_days: float) -> bool:
    """No title match for quiet_days. A company with no history is never quiet:
    the clock starts at its last match, or else when the cache started tracking it."""
    if not entry or quiet_days <= 0:
        return False
    since = entry.get("last_match_at") or entry.get("tracked_since")
    if not since:
        return False
    return (now - dt.datetime.fromisoformat(since)).total_seconds() / 86400 >= quiet_days


def _age_hours(entry: dict, now: dt.datetime) -> float:
    return (now - dt.datetime.fromisoformat(entry["fetched_at"])).total_seconds() / 3600


def refresh(profile: Profile, log=print) -> dict:
    """Read the Workday companies that are due into the cache.

    The cache is saved after each company, so a refresh that is stopped keeps
    what it did. Companies go oldest entry first (never read first), so what one
    refresh did not reach is first next time. A refresh stops before the next
    company once past workday_refresh_minutes, and reads at most workday_batch
    companies when that is above 0. Quiet companies are read about once a day."""
    f = profile.filters
    s = f["search"]
    cache = read_cache()
    cache.setdefault("companies", {})
    companies = _workday(profile)
    first_days = float(s.get("new_company_lookback_days", 30))
    keep_days = float(s.get("max_catchup_days", 7))
    limit_min = float(s.get("workday_refresh_minutes", 20))
    quiet_days = float(s.get("workday_quiet_days", 21))
    batch = int(s.get("workday_batch", 0))
    # An entry no search has used yet is kept until it is this old, then read again
    # (Dec 12, 2026: the refresh runs hourly, on its own clock). 0 keeps it until used.
    max_age = float(s.get("workday_max_age_hours", 6))
    # Same windows as cloud runs: a company the cloud has never processed looks
    # back the full first search; otherwise back to its last cloud search.
    state = read_source_state()
    overlap = float(s.get("overlap_hours", 2)) / 24
    now = dt.datetime.now(dt.timezone.utc)
    started = _clock()
    ok: list[str] = []
    failed: dict[str, str] = {}
    waiting: list[str] = []
    resting: list[str] = []
    left: list[str] = []
    due: list[dict] = []
    # Starred companies (Favorite in the Companies tab) are read every refresh, first
    # (Dec 9, 2026): a same day posting at a top employer is not left in the queue.
    from .companies import starred
    stars = starred()
    for co in companies:
        last = state.get(co["name"])
        entry = cache["companies"].get(co["name"])
        if co["name"] in stars and last:
            due.append(co)
        elif (entry and (not last or entry.get("fetched_at", "") > last)
              and (max_age <= 0 or _age_hours(entry, now) < max_age)):
            # No search has used this entry yet: keep it rather than read the
            # company again (a first search would repeat itself). The search
            # that uses it moves the window, and the next refresh goes on from there.
            # Once it is max_age old it is read again, with the same window, so a
            # search after a long gap (the PC off, search times changed) is fresh.
            waiting.append(co["name"])
        elif entry and is_quiet(entry, now, quiet_days) and _age_hours(entry, now) < QUIET_EVERY_HOURS:
            resting.append(co["name"])
        else:
            due.append(co)
    # Most overdue first: oldest entry first, never read first of all
    due.sort(key=lambda c: (c["name"] not in stars, (cache["companies"].get(c["name"]) or {}).get("fetched_at", "")))
    if batch > 0 and len(due) > batch:
        left += [c["name"] for c in due[batch:]]
        due = due[:batch]
        log(f"  batch of {batch}; next time: {', '.join(left)}")
    names = {c["name"] for c in companies}

    def save(complete: bool) -> None:
        # Drop companies no longer searched
        cache["companies"] = {k: v for k, v in cache["companies"].items() if k in names}
        cache["fail_counts"] = {k: v for k, v in (cache.get("fail_counts") or {}).items() if k in names}
        cache["updated_at"] = _iso(dt.datetime.now(dt.timezone.utc))
        # What this refresh did, for the tracker's Run Log (cloud runs copy it there)
        cache["last_refresh"] = {
            "started_at": _iso(now),
            "finished_at": cache["updated_at"],
            "complete": complete,
            "companies": len(names),
            "read": len(ok) + len(failed),
            "ok": list(ok),
            "failed": dict(failed),
            "waiting": [n for n in waiting if n in names],
            "resting": [n for n in resting if n in names],
            "left": [n for n in left if n in names],
        }
        write_cache(cache)

    for i, co in enumerate(due):
        if i and limit_min > 0 and _clock() - started > limit_min * 60:
            rest = [c["name"] for c in due[i:] if c["name"] in names]
            left[:0] = rest
            log(f"  time limit of {limit_min:g} minutes reached; left for next time: {', '.join(rest)}")
            break
        if i:
            # Re-read the company list, so one turned off mid refresh is skipped
            try:
                names = {c["name"] for c in _workday(load_profile(profile.name))}
            except Exception as e:
                log(f"  company list not re-read ({e!r}); keeping the one from the start")
            if co["name"] not in names:
                log(f"  {co['name']}: turned off during this refresh, skipped")
                continue
        last = state.get(co["name"])
        old = cache["companies"].get(co["name"]) or {}
        if not last:
            days = first_days
        else:
            since_last = (now - dt.datetime.fromisoformat(last)).total_seconds() / 86400
            days = min(keep_days, since_last + overlap)
        t0 = _clock()
        note = ""
        try:
            posts = fetch_workday(co, s.get("workday_terms") or s["terms"], since_days=days)
            if not last:
                # A first search, like the other systems': when the full window brings
                # more than new_company_max_matches title matches (or new_company_max_jobs
                # postings), narrow it (21, 14, 10, 7 ... days) until it does not, so one
                # big employer cannot flood scoring or spend the refresh on descriptions
                from .pipeline import new_company_window
                narrowed, _, _ = new_company_window(posts, f, now, days, every_open=False)
                if narrowed is not None and narrowed < days:
                    note = f", first search narrowed to {narrowed:g} days"
                    days = narrowed
        except FetchError as e:
            log(f"  FAILED {co['name']}: {e} (keeping the previous cache entry)")
            failed[co["name"]] = "rate limited" if "429" in str(e) else "error"
            fc = cache.setdefault("fail_counts", {}).setdefault(co["name"], {"count": 0})
            fc["count"] += 1
            fc["last_error"] = str(e)[:200]
            fc["last_at"] = dt.date.today().isoformat()
            save(False)
            time.sleep(5)
            continue
        since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
        matches = [p for p in posts if F.title_ok(p, f)[0] and F.recent_enough(p, since)]
        # A role the last refresh already read in full keeps its details
        known = {d.get("ext_id") or d.get("url"): d for d in old.get("postings", [])
                 if d.get("description") and not any(x.startswith("detail_failed") for x in d.get("flags", []))}
        reused = 0
        for p in matches:                          # full description and pay for scoring (paced)
            prev = known.get(p.ext_id or p.url)
            if prev:
                for k in DETAIL_FIELDS:
                    if k in prev:
                        setattr(p, k, prev[k])
                reused += 1
                continue
            try:
                workday_detail(p, co)
            except FetchError as e:
                p.flags.append(f"detail_failed: {e}")
        read_at = _iso(dt.datetime.now(dt.timezone.utc))
        cache["companies"][co["name"]] = {
            "fetched_at": read_at,
            "window_days": days,
            # Quiet companies (no match in workday_quiet_days) are read less often
            "last_match_at": read_at if matches else old.get("last_match_at"),
            "tracked_since": old.get("tracked_since") or read_at,
            "postings": [p.to_dict() for p in matches],
        }
        ok.append(co["name"])
        cache.setdefault("fail_counts", {}).pop(co["name"], None)
        if reused:
            note += f", {reused} already read"
        log(f"  {co['name']}: {len(posts)} postings, {len(matches)} title matches cached{note} "
            f"({_clock() - t0:.0f}s)")
        save(False)
    if waiting:
        log(f"  kept, not yet used by a search: {', '.join(waiting)}")
    if resting:
        log(f"  quiet, read again once a day: {', '.join(resting)}")
    save(True)
    return cache


def refresh_status(cache: dict | None = None, now: dt.datetime | None = None) -> str:
    """One line on the last Workday refresh, for the Run Log, in local time.
    Example: "Dec 3 3:52 PM, 10 of 11 ok, AstraZeneca rate limited, 4 left for next time"."""
    from .pipeline import LOCAL_TZ
    cache = read_cache() if cache is None else cache
    at = cache.get("updated_at")
    if not at:
        return "never refreshed"
    t = dt.datetime.fromisoformat(at)
    now = now or dt.datetime.now(dt.timezone.utc)
    local = t.astimezone(LOCAL_TZ)
    text = f"{local:%b} {local.day} {local:%I:%M %p}".replace(" 0", " ")
    info = cache.get("last_refresh") or {}
    if info:
        # Companies read this time (older caches counted every company)
        read = info.get("read", info.get("companies", 0))
        if read:
            text += f", {len(info.get('ok', []))} of {read} ok"
        else:
            # Every company was waiting for a cloud search or resting (quiet)
            text += ", none due"
            why = [f"{len(info[k])} {label}" for k, label in
                   (("waiting", "waiting for a search"), ("resting", "quiet")) if info.get(k)]
            if why:
                text += f" ({', '.join(why)})"
        text += "".join(f", {name} {why}" for name, why in (info.get("failed") or {}).items())
        if info.get("left"):
            text += f", {len(info['left'])} left for next time"
        if info.get("complete") is False:
            text += ", stopped before the end"
    hours = (now - t).total_seconds() / 3600
    if hours > 12:
        text += f", {hours / 24:.1f} days old" if hours >= 48 else f", {hours:.0f} hours old"
    return text


def cached_postings(name: str, cache: dict) -> tuple[list[Posting], str] | None:
    """(postings, fetched_at) for one company, or None if it has no entry."""
    entry = cache.get("companies", {}).get(name)
    if not entry:
        return None
    return [Posting(**d) for d in entry["postings"]], entry["fetched_at"]
