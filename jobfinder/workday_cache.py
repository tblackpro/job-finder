"""Workday, read from a home connection.

Workday throttles data center networks (Anthropic's cloud and GitHub's runners
both get "429 Too Many Requests"), but answers a home connection. So a small
job on the user's own PC reads the Workday companies shortly before each cloud
run and saves the senior product type roles, with full descriptions, to
data/workday_cache.json. Cloud runs read that file instead of calling Workday.

If the PC is asleep, the cache simply is not refreshed: cloud runs treat those
companies as waiting, and each company's own lookback window catches up later.
"""
from __future__ import annotations

import datetime as dt
import json
import time

from . import filters as F
from .config import DATA, Profile
from .models import Posting
from .sources import FetchError, fetch_workday, workday_detail
from .store import read_source_state

CACHE = DATA / "workday_cache.json"


def read_cache() -> dict:
    if not CACHE.exists():
        return {"companies": {}}
    return json.loads(CACHE.read_text(encoding="utf-8"))


def refresh(profile: Profile, log=print) -> dict:
    """Read every enabled Workday company and rewrite the cache."""
    f = profile.filters
    cache = read_cache()
    companies = [c for c in profile.companies if c.get("ats") == "workday" and c.get("enabled", True)]
    first_days = float(f["search"].get("new_company_lookback_days", 30))
    keep_days = float(f["search"].get("max_catchup_days", 7))
    # Same windows as cloud runs: a company the cloud has never processed looks
    # back the full first search; otherwise back to its last cloud search.
    state = read_source_state()
    overlap = float(f["search"].get("overlap_hours", 2)) / 24
    now = dt.datetime.now(dt.timezone.utc)
    ok: list[str] = []
    failed: dict[str, str] = {}
    for co in companies:
        last = state.get(co["name"])
        if not last:
            days = first_days
        else:
            since_last = (now - dt.datetime.fromisoformat(last)).total_seconds() / 86400
            days = min(keep_days, since_last + overlap)
        t0 = time.monotonic()
        try:
            posts = fetch_workday(co, f["search"]["terms"], since_days=days)
        except FetchError as e:
            log(f"  FAILED {co['name']}: {e} (keeping the previous cache entry)")
            failed[co["name"]] = "rate limited" if "429" in str(e) else "error"
            fc = cache.setdefault("fail_counts", {}).setdefault(co["name"], {"count": 0})
            fc["count"] += 1
            fc["last_error"] = str(e)[:200]
            fc["last_at"] = dt.date.today().isoformat()
            time.sleep(5)
            continue
        since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
        matches = [p for p in posts if F.title_ok(p, f)[0] and F.recent_enough(p, since)]
        for p in matches:                          # full description and pay for scoring
            time.sleep(2.0)
            try:
                workday_detail(p, co)
            except FetchError as e:
                p.flags.append(f"detail_failed: {e}")
        cache["companies"][co["name"]] = {
            "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "window_days": days,
            "postings": [p.to_dict() for p in matches],
        }
        ok.append(co["name"])
        cache.setdefault("fail_counts", {}).pop(co["name"], None)
        log(f"  {co['name']}: {len(posts)} postings, {len(matches)} title matches cached "
            f"({time.monotonic() - t0:.0f}s)")
        time.sleep(5)                              # one company at a time, gently
    # Drop companies no longer searched
    names = {c["name"] for c in companies}
    cache["companies"] = {k: v for k, v in cache["companies"].items() if k in names}
    cache["fail_counts"] = {k: v for k, v in (cache.get("fail_counts") or {}).items() if k in names}
    cache["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    # What this refresh did, for the tracker's Run Log (cloud runs copy it there)
    cache["last_refresh"] = {
        "started_at": now.isoformat(timespec="seconds"),
        "finished_at": cache["updated_at"],
        "companies": len(companies),
        "ok": ok,
        "failed": failed,
    }
    DATA.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(cache, indent=1) + "\n", encoding="utf-8")
    return cache


def refresh_status(cache: dict | None = None, now: dt.datetime | None = None) -> str:
    """One line on the last Workday refresh, for the Run Log, in local time.
    Example: "Dec 3 3:52 PM, 10 of 11 ok, AstraZeneca rate limited"."""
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
        text += f", {len(info.get('ok', []))} of {info.get('companies', 0)} ok"
        text += "".join(f", {name} {why}" for name, why in (info.get("failed") or {}).items())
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
