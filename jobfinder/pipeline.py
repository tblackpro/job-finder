"""Fetch postings from every enabled company, filter, and dedup.

Writes out/candidates.json: the postings that still need an evaluation.

One shared feed read (Backlog 1e). When other profiles are searched too, the
main profile's fetch saves the postings it read per company to out/feeds.json
(with the terms it searched for sources searched by term). A profile's fetch in
the same run reuses a company's postings when that read is fresh (FEED_HOURS)
and covers the profile's terms and window; otherwise it reads that company
itself. Lookback windows, filters, scoring and caps stay each profile's own.
"""
from __future__ import annotations

import datetime as dt
import json
import time
from concurrent.futures import ThreadPoolExecutor

from . import filters as F
from .config import (DATA, IS_MAIN, MAIN_OUT, MAIN_PROFILE, OUT, ROOT, Profile, list_profiles, load_settings,
                     workday_enabled)
from .models import Posting
from .sources import DETAIL, FETCHERS, SINCE_AWARE, FetchError, fetch_linkedin
from .store import known_keys, read_source_state
from .workday_cache import cached_postings, read_cache as read_workday_cache

def _local_tz():
    """The job seeker's time zone, from config/settings.toml (time_zone, utc_offset_hours)."""
    s = load_settings()
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(s.get("time_zone", "UTC"))
    except Exception:                  # Windows without tzdata
        return dt.timezone(dt.timedelta(hours=float(s.get("utc_offset_hours", 0))))


LOCAL_TZ = _local_tz()


def now_local() -> dt.datetime:
    return dt.datetime.now(LOCAL_TZ)


def run_slot(t: dt.datetime, label: str = "") -> str:
    """The hour a scheduled run started, or a label with the minute it started,
    such as "Run now 18:12" (found_at reads the time from either)."""
    return f"{label} {t.strftime('%H:%M')}" if label else t.strftime("%H:00")


def _aware(t: dt.datetime) -> dt.datetime:
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def lookback_since(profile: Profile, hours: float | None, last_ok: str | None = None) -> dt.datetime:
    """Each company has its own window: from its last successful search (minus
    overlap), so a company skipped or rate limited in one run catches up in the
    next. Capped at max_catchup_days."""
    s = profile.filters["search"]
    now = dt.datetime.now(dt.timezone.utc)
    if hours is not None:
        return now - dt.timedelta(hours=hours)
    if not last_ok:                     # never searched successfully: a new company
        days = s.get("new_company_lookback_days")
        if days:
            return now - dt.timedelta(days=days)
        return now - dt.timedelta(hours=s["default_lookback_hours"])
    last = _aware(dt.datetime.fromisoformat(last_ok))
    since = last - dt.timedelta(hours=s["overlap_hours"])
    floor = now - dt.timedelta(days=s.get("max_catchup_days", 7))
    return max(since, floor)


WINDOW_STEPS_DAYS = [30, 21, 14, 10, 7, 5, 3, 2, 1]


def new_company_window(postings: list, f: dict, now: dt.datetime, start_days: float,
                       every_open: bool = True) -> tuple[float | None, int, int]:
    """For a company's first search: every open posting (days None), since a role
    posted long ago may still be open; or, when that is too many, the widest window
    (up to start_days) with at most new_company_max_matches title matches and at
    most new_company_max_jobs postings. Returns (days, matches, jobs)."""
    s = f["search"]
    max_matches = s.get("new_company_max_matches", 100)
    max_jobs = s.get("new_company_max_jobs", 1000)
    # start_days arrives a moment under a whole day count (29.9999), so round it
    steps = [d for d in WINDOW_STEPS_DAYS if d <= round(start_days)] or [start_days]
    if every_open:
        steps = [None] + steps
    for days in steps:
        since = None if days is None else now - dt.timedelta(days=days)
        in_window = [p for p in postings if F.recent_enough(p, since)]
        matches = sum(1 for p in in_window if F.title_ok(p, f)[0])
        if len(in_window) <= max_jobs and matches <= max_matches:
            return days, matches, len(in_window)
    return steps[-1], matches, len(in_window)


CATCHUP = DATA / "catchup.json"


def catchup_companies(companies: list[dict], now: dt.datetime) -> set[str]:
    """Companies due a one time full search (every open posting, as on a first
    search). data/catchup.json holds "due" (an ISO time; runs from then on take
    part) and "pending" (names still to do; absent means every company). record
    removes each company once its full search is recorded. Workday is left out:
    its searches are by posting age, so they keep their usual windows."""
    if not CATCHUP.exists():
        return set()
    c = json.loads(CATCHUP.read_text(encoding="utf-8"))
    if c.get("done_at") or now < _aware(dt.datetime.fromisoformat(c["due"])):
        return set()
    names = {x["name"] for x in companies if x["ats"] != "workday"}
    return names if c.get("pending") is None else names & set(c["pending"])


def finish_catchup(due: list[str], searched: list[str]) -> str:
    """After a recorded run: drop the companies whose full search went in."""
    if not due or not CATCHUP.exists():
        return ""
    c = json.loads(CATCHUP.read_text(encoding="utf-8"))
    left = sorted(set(due) - set(searched))
    c["pending"] = left
    if not left:
        c["done_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    CATCHUP.write_text(json.dumps(c, indent=1) + "\n", encoding="utf-8")
    return (f"Catch-up: {len(due) - len(left)} companies searched in full"
            + (f", {len(left)} left for the next run" if left else ", done"))


# ---- the shared feed read (Backlog 1e) ----------------------------------------

FEEDS = MAIN_OUT / "feeds.json"
FEED_HOURS = 4                  # a profile reuses a company's feed read this recently
TERM_SOURCES = {"smartrecruiters", "icims", "radancy", "avature", "workday"}


def feed_terms(co: dict, terms: list[str]) -> list[str] | None:
    """The terms a company's read searched for: None when the source returns
    every posting whatever the terms, [] when the company has its own curated
    search (companies.toml terms, or Workday facets), which any profile shares."""
    if co.get("ats") not in TERM_SOURCES:
        return None
    if "terms" in co or (co.get("ats") == "workday" and co.get("facets")):
        return []
    return sorted({t.strip().lower() for t in terms})


def others_searched() -> bool:
    """Whether this run searches other profiles after the main one: out/search_profiles.json
    (from `profiles scheduled`) when there is one, else any enabled, scheduled profile."""
    picked = MAIN_OUT / "search_profiles.json"
    if picked.exists():
        try:
            return bool(json.loads(picked.read_text(encoding="utf-8")).get("profiles"))
        except ValueError:
            pass
    return any(not p["main"] and p["enabled"] and not p["one_time"] for p in list_profiles())


def save_feeds(results: list, terms: list[str], days: dict[str, float], now: dt.datetime,
               wd_terms: list[str] | None = None) -> int:
    """The main fetch's reads, before any detail call changes them."""
    feeds = {}
    for co, postings, err in results:
        if err or co.get("_cached"):
            continue
        t = wd_terms if co.get("ats") == "workday" and wd_terms is not None else terms
        feeds[co["name"]] = {"ats": co.get("ats"), "read_at": now.isoformat(timespec="seconds"),
                             "terms": feed_terms(co, t), "days": days.get(co["name"]),
                             "postings": [p.to_dict() for p in postings]}
    MAIN_OUT.mkdir(parents=True, exist_ok=True)
    FEEDS.write_text(json.dumps({"saved_at": now.isoformat(timespec="seconds"), "companies": feeds}),
                     encoding="utf-8")
    return len(feeds)


def read_feeds(now: dt.datetime) -> dict:
    """The main fetch's fresh reads, by company (empty when none or stale)."""
    if IS_MAIN or not FEEDS.exists():
        return {}
    try:
        data = json.loads(FEEDS.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    out = {}
    for name, f in (data.get("companies") or {}).items():
        try:
            age = (now - _aware(dt.datetime.fromisoformat(f["read_at"]))).total_seconds() / 3600
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= age <= FEED_HOURS:
            out[name] = f
    return out


def feed_covers(f: dict | None, co: dict, terms: list[str], days: float) -> bool:
    """A saved read serves this profile: same source, every term it would search,
    and (Workday, searched by posting age) a window at least as long."""
    if not f or f.get("ats") != co.get("ats"):
        return False
    saved, want = f.get("terms"), feed_terms(co, terms)
    if want is not None and saved is None:
        return False
    if want and not set(want) <= set(saved or []):
        return False
    if want is not None and want == [] and saved != []:
        return False
    if co.get("ats") == "workday":
        return f.get("days") is not None and f["days"] + 0.01 >= days
    return True


def workday_terms(f: dict) -> list[str]:
    """Terms for Workday searches: [search] workday_terms in filters.toml, else terms."""
    return list(f["search"].get("workday_terms") or f["search"]["terms"])


def same_workday_matches(f: dict) -> bool:
    """The Workday cache holds the main profile's title matches only: a profile
    can use it when its title rules and terms are the main profile's."""
    import tomllib
    try:
        with open(ROOT / "profiles" / MAIN_PROFILE / "filters.toml", "rb") as fh:
            main = tomllib.load(fh)
    except OSError:
        return False
    return (f.get("title") == main.get("title")
            and f["search"].get("terms") == main.get("search", {}).get("terms"))


def _fetch_one(co: dict, terms: list[str], since_days: float, log=print):
    t0 = time.monotonic()
    try:
        if co["ats"] == "workday" or co["ats"] in SINCE_AWARE:
            got = FETCHERS[co["ats"]](co, terms, since_days=since_days)
        else:
            got = FETCHERS[co["ats"]](co, terms)
        log(f"  {co['name']} ({co['ats']}): {len(got)} postings in {time.monotonic() - t0:.0f}s")
        return co, got, None
    except (FetchError, KeyError, ValueError) as e:
        return co, [], f"{co['name']} ({co['ats']}): {e}"
    except Exception as e:   # one company's odd data (Dec 8: a Greenhouse location of null) fails that company, not the search
        return co, [], f"{co['name']} ({co['ats']}): {type(e).__name__}: {e}"


def fetch(profile: Profile, lookback_hours: float | None = None, log=print, slot: str = "") -> dict:
    f = profile.filters
    terms = f["search"]["terms"]
    companies = [c for c in profile.companies if c.get("enabled", True) and c.get("ats") in FETCHERS]
    state = read_source_state()
    from .config import IS_MAIN
    if not IS_MAIN and not state and lookback_hours is None:
        # A new profile's first scan (Backlog 1b, 1c): every company, the last
        # first_scan_days only, not every open role at every company.
        days = float(f["search"].get("first_scan_days", 7))
        lookback_hours = days * 24
        log(f"First scan for profile {profile.name}: every searched company, the last {days:g} days")
    now = dt.datetime.now(dt.timezone.utc)
    sinces = {c["name"]: lookback_since(profile, lookback_hours, state.get(c["name"])) for c in companies}
    catchup = catchup_companies(companies, now) if lookback_hours is None else set()
    if catchup:
        log(f"Catch-up: {len(catchup)} companies get a full search for roles open before they were added")
    since = min(sinces.values()) if sinces else now
    log(f"Searching {len(companies)} companies; oldest window starts {since.isoformat(timespec='minutes')}")

    stats = {"fetched": 0, "title": 0, "recent": 0, "location": 0, "salary": 0, "known": 0,
             "already_worked": 0, "new": 0}
    already: list[dict] = []
    new_windows: dict[str, float | str] = {}   # first search of a company: days looked back, or "all"
    failed: list[str] = []
    failed_by: dict[str, str] = {}           # company -> error, for the failure count
    source_ok: dict[str, str] = {}
    by_company: dict[str, dict] = {c["name"]: c for c in companies}
    survivors = []

    def days_back(name: str) -> float:
        return (now - sinces[name]).total_seconds() / 86400

    budget = float(f["search"].get("workday_minutes", 8)) * 60
    started = time.monotonic()

    # JSON board APIs run in parallel; Workday tenants share rate limits, so one at a time
    fast = [c for c in companies if c["ats"] != "workday"]
    slow = [c for c in companies if c["ats"] == "workday"]
    # Longest since a successful search goes first (never searched first of all)
    slow.sort(key=lambda c: state.get(c["name"], ""))
    ok_at: dict[str, str] = {}                     # when a cached or shared company was really read
    results = []
    workday_cached = f["search"].get("workday_source", "live") == "cache"
    wd_terms = workday_terms(f)
    if slow and not workday_enabled():
        # Off for a new profile until its settings.toml [search] workday = true
        log(f"  Workday companies skipped for {profile.name}: Workday is off for this profile "
            f"(settings.toml [search] workday): {', '.join(c['name'] for c in slow)}")
        slow = []
    shared = read_feeds(now)                       # another profile: the main fetch's reads this run
    if shared:
        reuse = [c for c in fast + ([] if workday_cached else slow)
                 if feed_covers(shared.get(c["name"]), c, wd_terms if c["ats"] == "workday" else terms,
                                days_back(c["name"]))]
        for c in reuse:
            fd = shared[c["name"]]
            ok_at[c["name"]] = fd["read_at"]
            results.append((c, [Posting(**d) for d in fd["postings"]], None))
        names = {c["name"] for c in reuse}
        fast = [c for c in fast if c["name"] not in names]
        slow = [c for c in slow if c["name"] not in names]
        log(f"  Shared feed read: {len(reuse)} companies reused from the main profile's fetch, "
            f"{len(fast) + len(slow)} read for {profile.name}")
    with ThreadPoolExecutor(max_workers=8) as ex:
        results += list(ex.map(lambda c: _fetch_one(c, terms, days_back(c["name"]), log), fast))
    if workday_cached and not IS_MAIN and slow and not same_workday_matches(f):
        # The home PC caches the main profile's title matches only (workday_cache.py)
        log(f"  Workday cache for {profile.name}: it holds only the main profile's title matches, and "
            f"{profile.name}'s titles or terms differ, so only roles matching both are found")
    if workday_cached:
        # Workday is read from the user's PC (see workday_cache.py); use its file
        cache = read_workday_cache()
        stale = []
        for c in slow:
            hit = cached_postings(c["name"], cache)
            if hit is None or (state.get(c["name"]) and hit[1] <= state[c["name"]]):
                stale.append(c["name"])            # nothing newer than the last run used
                continue
            posts, fetched_at = hit
            ok_at[c["name"]] = fetched_at
            log(f"  {c['name']} (workday cache from {fetched_at}): {len(posts)} title matches")
            results.append((dict(c, _cached=True), posts, None))
        if stale:
            log(f"  Workday cache not refreshed since the last run for: {', '.join(stale)}")
    else:
        # Live: each run searches only a few Workday companies, in rotation; the
        # rest wait their turn with their lookback windows intact (not a failure).
        per_run = int(f["search"].get("workday_per_run", 2))
        waiting = []
        for i, c in enumerate(slow):
            if i >= per_run:
                waiting.append(c["name"])
                continue
            if time.monotonic() - started > budget:
                results.append((c, [], f"{c['name']} (workday): skipped, time budget used"))
                continue
            results.append(_fetch_one(c, wd_terms, days_back(c["name"]), log))
        if waiting:
            log(f"  Workday companies waiting for a later run: {', '.join(waiting)}")

    if IS_MAIN and others_searched():
        n = save_feeds(results, terms, {c: days_back(c) for c in sinces}, now, wd_terms)
        log(f"  Saved {n} companies' postings to out/feeds.json for the other profiles in this search")

    for co, postings, err in results:
        if err:
            failed.append(err)
            if "skipped, time budget" not in err:
                failed_by[co["name"]] = err.split(": ", 1)[-1]
            log(f"  FAILED {err}")
            continue
        source_ok[co["name"]] = ok_at.get(co["name"], now.isoformat(timespec="seconds"))
        stats["fetched"] += len(postings)
        first = co["name"] not in state or co["name"] in catchup
        if lookback_hours is None and first and f["search"].get("new_company_lookback_days"):
            start = max(days_back(co["name"]), float(f["search"]["new_company_lookback_days"]))
            # Workday searches by posting age, so its first search keeps the day window
            days, matches, jobs = new_company_window(postings, f, now, start, every_open=co["ats"] != "workday")
            sinces[co["name"]] = None if days is None else now - dt.timedelta(days=days)
            new_windows[co["name"]] = "all" if days is None else days
            if days is not None and co["ats"] != "workday":
                log(f"  {co['name']}: full search narrowed to {days:g} days "
                    f"({matches} title matches, {jobs} postings)")
        for p in postings:
            ok, _ = F.title_ok(p, f)
            if not ok:
                continue
            stats["title"] += 1
            if not F.recent_enough(p, sinces[p.company]):
                continue
            stats["recent"] += 1
            survivors.append(p)

    # Job boards (LinkedIn): a safety net for companies not searched directly
    li = (f.get("boards") or {}).get("linkedin") or {}
    if li.get("enabled"):
        li_since = lookback_since(profile, lookback_hours, state.get("LinkedIn"))
        if lookback_hours is None and "LinkedIn" not in state:
            li_since = now - dt.timedelta(hours=f["search"]["default_lookback_hours"])
        sinces["LinkedIn"] = li_since
        direct_names = [c["name"] for c in companies]
        skip_names = (f.get("boards") or {}).get("exclude_companies", [])
        direct_roles = {F.company_key(p.company) + "|" + F.normalize(p.title) for p in survivors}
        tracked_roles = {"|".join(k.split("|")[:2]) for k in known_keys()}
        try:
            deadline = time.monotonic() + float(li.get("minutes", 6)) * 60
            found, complete = fetch_linkedin(li, int((now - li_since).total_seconds()), deadline, log)
            if complete:
                source_ok["LinkedIn"] = now.isoformat(timespec="seconds")
            else:                      # keep the old window so the next run covers the rest
                failed.append(f"LinkedIn: partial search ({len(found)} postings), finished next run")
            stats["fetched"] += len(found)
            keep = []
            for p in found:
                role = F.company_key(p.company) + "|" + F.normalize(p.title)
                if (not F.title_ok(p, f)[0] or not F.recent_enough(p, li_since)
                        or any(F.same_company(p.company, n) for n in direct_names)   # its own site is searched
                        or any(F.same_company(p.company, n) for n in skip_names)     # aggregator or staffing firm
                        or role in direct_roles or role in tracked_roles):
                    continue
                direct_roles.add(role)                                   # same role, several cities
                keep.append(p)
            keep.sort(key=lambda p: p.posted_at or "", reverse=True)
            cap = int(li.get("max_candidates", 30))
            if len(keep) > cap:
                log(f"  LinkedIn: keeping the newest {cap} of {len(keep)} new title matches")
                keep = keep[:cap]
            log(f"  LinkedIn: {len(found)} postings, {len(keep)} new title matches kept")
            stats["title"] += len(keep)
            stats["recent"] += len(keep)
            survivors.extend(keep)
        except FetchError as e:
            failed.append(f"LinkedIn: {e}")
            log(f"  FAILED LinkedIn: {e}")

    # Detail calls (pay, description, remote type) only for the few that survive.
    # A role already in the tracker is skipped below anyway, so it is not read
    # again (a first search can bring hundreds of known roles). With the Workday
    # cache, the cloud never reads Workday itself: Workday throttles cloud
    # networks, and the home PC already tried; the role is scored without it.
    seen = known_keys()
    li_blocked = False
    for p in list(survivors):
        if p.source not in DETAIL or (p.source == "workday" and (p.description or workday_cached)):
            continue
        if F.dedup_key(p.company, p.title, p.location) in seen:
            continue
        if p.source == "linkedin" and li_blocked:
            survivors.remove(p)                    # LinkedIn stopped answering; retry next run
            continue
        try:
            time.sleep(float(li.get("pace_seconds", 10)) if p.source == "linkedin" else 1.0)
            DETAIL[p.source](p, by_company.get(p.company))
        except FetchError as e:
            if p.source == "linkedin":
                # Without a description the role cannot be judged: drop it, keep
                # LinkedIn's old window so the next run sees it again.
                li_blocked = True
                survivors.remove(p)
                if source_ok.pop("LinkedIn", None):
                    failed.append("LinkedIn: job details rate limited, finished next run")
                continue
            p.flags.append(f"detail_failed: {e}")

    out: dict[str, dict] = {}
    dropped = []                                   # kept for transparency in the dashboard
    for p in survivors:
        if not F.recent_enough(p, sinces.get(p.company, sinces.get("LinkedIn"))):   # detail may refine the date
            continue
        if F.title_ok(p, f)[1] == "needs_pay":
            if not F.pay_ok(p, f):
                continue                           # junior looking title, pay does not show otherwise
            p.flags.append("senior_by_pay")
        ok, why = F.location_ok(p, f)
        if not ok:
            dropped.append({"company": p.company, "title": p.title, "location": p.location,
                            "url": p.url, "reason": why})
            continue
        stats["location"] += 1
        ok, why = F.salary_ok(p, f)
        if not ok:
            dropped.append({"company": p.company, "title": p.title, "location": p.location,
                            "url": p.url, "reason": why})
            continue
        stats["salary"] += 1
        key = F.dedup_key(p.company, p.title, p.location)
        if key in seen:
            stats["known"] += 1
            continue
        if key in out:
            out[key]["also_seen_on"].append(p.url)
            continue
        prior = F.history_flags(p, profile.history)
        if prior is not None:
            # Already worked through (applied, rejected, passed, on hold...):
            # not scored, not added, but listed so the run can say so.
            stats["already_worked"] += 1
            already.append({"company": p.company, "title": p.title, "url": p.url,
                            "history": f"{prior.get('title')} ({prior.get('status')} {prior.get('date')})"})
            continue
        d = p.to_dict()
        d["dedup_key"] = key
        d["also_seen_on"] = []
        out[key] = d

    cands = sorted(out.values(), key=lambda d: d.get("posted_at") or "", reverse=True)
    cap = f["search"]["max_new_per_run"]
    if len(cands) > cap:
        log(f"Capping {len(cands)} new postings to {cap}")
        # Companies whose postings were cut keep their old window, so the next
        # run picks the rest up instead of losing them.
        for c in cands[cap:]:
            source_ok.pop(c["company"], None)
        cands = cands[:cap]
    stats["new"] = len(cands)

    t = now_local()
    result = {
        "run_at": t.isoformat(timespec="seconds"),
        "run_slot": run_slot(t, slot.strip()),
        "since": since.isoformat(timespec="minutes"),
        "profile": profile.name,
        "stats": stats,
        "failed_sources": failed,
        "failed_companies": failed_by,   # counted by record; 5 in a row turns a company off
        "source_ok": source_ok,          # applied to data/source_state.json by record
        "dropped": dropped,
        "already_worked": already,       # matched the application history; not scored
        "new_company_windows": new_windows,
        "catchup_due": sorted(catchup),
        "catchup_searched": sorted(n for n in catchup if n in source_ok),
        "candidates": cands,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "candidates.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    log(f"Fetched {stats['fetched']}; title {stats['title']}; recent {stats['recent']}; "
        f"location {stats['location']}; salary {stats['salary']}; already tracked {stats['known']}; already applied {stats['already_worked']}; "
        f"new {stats['new']}")
    return result
