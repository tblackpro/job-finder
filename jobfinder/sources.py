"""Public ATS job feeds. All of these return JSON without a browser or login.

Each fetcher takes a company entry from the profile's companies.toml and the
list of search terms, and returns a list of Posting objects. Fetchers return
every posting they can see; filtering happens later in filters.py.
"""
from __future__ import annotations

import datetime as dt
import time
import urllib.parse

from .http import FetchError, get_json, post_json
from .models import Posting, html_to_text, parse_salary_range


def _iso_from_ms(ms) -> str:
    if not ms:
        return ""
    return dt.datetime.fromtimestamp(ms / 1000, tz=dt.timezone.utc).isoformat()


# ---------------------------------------------------------------- Greenhouse
def fetch_greenhouse(co: dict, terms: list[str]) -> list[Posting]:
    token = co["board"]
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true")
    out = []
    for j in data.get("jobs", []):
        desc = html_to_text(j.get("content"))
        lo, hi, txt = parse_salary_range(desc)
        loc = (j.get("location") or {}).get("name") or ""
        out.append(Posting(
            source="greenhouse", company=co["name"], title=j.get("title", ""),
            location=loc, url=j.get("absolute_url", ""), ext_id=str(j.get("id", "")),
            remote="remote" in loc.lower() or None,
            posted_at=j.get("first_published") or j.get("updated_at") or "",
            salary_min=lo, salary_max=hi, salary_text=txt, description=desc,
        ))
    return out


# --------------------------------------------------------------------- Lever
def fetch_lever(co: dict, terms: list[str]) -> list[Posting]:
    token = co["board"]
    data = get_json(f"https://api.lever.co/v0/postings/{token}?mode=json")
    out = []
    for j in data:
        cats = j.get("categories") or {}
        desc = (j.get("descriptionPlain") or "") + "\n" + "\n".join(
            html_to_text(l.get("content")) for l in j.get("lists", []) or [])
        sr = j.get("salaryRange") or {}
        lo, hi, txt = sr.get("min"), sr.get("max"), ""
        if lo and hi and (sr.get("interval") or "").startswith("per-year"):
            txt = f"${lo:,.0f} to ${hi:,.0f}"
        else:
            lo, hi, txt = parse_salary_range(desc)
        out.append(Posting(
            source="lever", company=co["name"], title=j.get("text", ""),
            location=cats.get("location", "") or ", ".join(cats.get("allLocations", []) or []),
            url=j.get("hostedUrl", ""), ext_id=j.get("id", ""),
            remote=(j.get("workplaceType") == "remote") or None,
            posted_at=_iso_from_ms(j.get("createdAt")),
            salary_min=lo, salary_max=hi, salary_text=txt, description=desc[:12000],
        ))
    return out


# --------------------------------------------------------------------- Ashby
def fetch_ashby(co: dict, terms: list[str]) -> list[Posting]:
    token = co["board"]
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true")
    out = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        desc = j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml"))
        lo = hi = None
        txt = ""
        comp = j.get("compensation") or {}
        for c in comp.get("summaryComponents", []) or []:
            if c.get("compensationType") == "Salary" and c.get("interval", "1 YEAR") == "1 YEAR":
                lo, hi = c.get("minValue"), c.get("maxValue")
                txt = comp.get("compensationTierSummary", "") or ""
                break
        if lo is None:
            lo, hi, txt = parse_salary_range(desc)
        locs = [j.get("location") or ""] + [
            (s.get("location") or "") for s in j.get("secondaryLocations", []) or []]
        # Ashby sets isRemote on hybrid roles too; workplaceType (Remote, Hybrid,
        # OnSite) is the reliable field, so it wins whenever it is present.
        wt = (j.get("workplaceType") or "").strip()
        remote = (wt.lower() == "remote") if wt else bool(j.get("isRemote"))
        loc = "; ".join(l for l in locs if l)
        if wt and wt.lower() not in loc.lower():
            loc = f"{loc} ({'Onsite' if wt.lower() == 'onsite' else wt})" if loc else wt
        out.append(Posting(
            source="ashby", company=co["name"], title=j.get("title", ""),
            location=loc, url=j.get("jobUrl", ""),
            ext_id=j.get("id", ""),
            remote=remote or None,
            posted_at=j.get("publishedAt", ""),
            salary_min=lo, salary_max=hi, salary_text=txt, description=desc[:12000],
        ))
    return out


# ----------------------------------------------------------- SmartRecruiters
def fetch_smartrecruiters(co: dict, terms: list[str]) -> list[Posting]:
    token = co["board"]
    seen, out = set(), []
    for term in terms:
        q = urllib.parse.quote(term)
        data = get_json(f"https://api.smartrecruiters.com/v1/companies/{token}/postings?limit=100&q={q}")
        for j in data.get("content", []):
            if j["id"] in seen:
                continue
            seen.add(j["id"])
            loc = j.get("location") or {}
            loc_txt = ", ".join(x for x in [loc.get("city"), loc.get("region"), loc.get("country", "").upper()] if x)
            out.append(Posting(
                source="smartrecruiters", company=co["name"], title=j.get("name", ""),
                location=loc_txt + (" (Remote)" if loc.get("remote") else ""),
                url=f"https://jobs.smartrecruiters.com/{token}/{j['id']}", ext_id=j["id"],
                remote=bool(loc.get("remote")) or None, posted_at=j.get("releasedDate", ""),
            ))
    return out


def smartrecruiters_detail(p: Posting, co: dict) -> None:
    d = get_json(f"https://api.smartrecruiters.com/v1/companies/{co['board']}/postings/{p.ext_id}")
    secs = (d.get("jobAd") or {}).get("sections") or {}
    p.description = "\n\n".join(html_to_text((secs.get(k) or {}).get("text"))
                                for k in ("jobDescription", "qualifications", "additionalInformation"))[:12000]
    p.salary_min, p.salary_max, p.salary_text = parse_salary_range(p.description)


# ------------------------------------------------------------------- Workday
def _workday_base(co: dict) -> tuple[str, str]:
    host, tenant, site = co["host"], co["tenant"], co["site"]
    return f"https://{host}/wday/cxs/{tenant}/{site}", f"https://{host}/en-US/{site}"


def _workday_age_days(posted_on: str) -> int | None:
    s = (posted_on or "").lower()
    if "today" in s:
        return 0
    if "yesterday" in s:
        return 1
    digits = "".join(ch for ch in s if ch.isdigit())
    if digits:
        return int(digits)          # "30+ Days Ago" becomes 30
    return None


class WorkdayPace:
    """One gap between Workday requests, shared by every company in a refresh.
    It starts short and eases toward the floor while Workday answers; a 429
    (too many requests) doubles it and the request is tried again."""
    FLOOR, START, CEILING = 1.0, 1.0, 20.0
    TRIES = 3                       # a request is sent at most this many times

    def __init__(self):
        self.delay = self.START

    def call(self, fn):
        for attempt in range(self.TRIES):
            time.sleep(self.delay)
            try:
                out = fn()
            except FetchError as e:
                limited = "429" in str(e)
                if limited:
                    self.delay = min(self.CEILING, max(self.delay * 2, 4.0))
                if attempt + 1 < self.TRIES and (limited or attempt == 0):
                    continue            # 429: back off and retry; other errors: one retry
                raise
            self.delay = max(self.FLOOR, self.delay * 0.8)
            return out
        raise AssertionError("unreachable")


WORKDAY_PACE = WorkdayPace()
# A lookback window this short is read with one search, newest first, instead of
# one search per term: between refreshes that is usually a page or two.
SINGLE_SEARCH_DAYS = 2
SINGLE_SEARCH_PAGES = 10


def fetch_workday(co: dict, terms: list[str], since_days: float | None = None) -> list[Posting]:
    """Workday lists newest first, so paging stops once a page is entirely
    older than the lookback window. That keeps request counts low, which
    matters because Workday rate limits hard."""
    api, public = _workday_base(co)
    seen, out, errors = set(), [], []
    # Curated per company search (companies.toml): its own terms and Workday
    # facets such as jobFamilyGroup, which can cut results from thousands to dozens.
    facets = co.get("facets", {})

    def search(term: str, max_offset: int) -> bool:
        """One search, newest first. True when it reached the end of the window
        (or of the results) before the page cap."""
        offset = 0
        while offset < max_offset:   # page cap; paging also stops at the lookback window
            try:
                # A company still rate limited after the pace's retries is better
                # skipped and caught up next run (per company windows) than waited on.
                data = WORKDAY_PACE.call(lambda: post_json(
                    f"{api}/jobs", {"appliedFacets": facets, "limit": 20, "offset": offset,
                                    "searchText": term}, retries=0))
            except FetchError as e:
                errors.append(str(e))
                return True
            rows = data.get("jobPostings", []) or []
            ages = [_workday_age_days(j.get("postedOn", "")) for j in rows]
            page_too_old = since_days is not None and rows and all(
                a is not None and a > since_days + 1 for a in ages)
            for j in rows:
                path = j.get("externalPath", "")
                if not path or path in seen:
                    continue
                seen.add(path)
                age = _workday_age_days(j.get("postedOn", ""))
                posted = ""
                if age is not None:
                    posted = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=age)).date().isoformat()
                out.append(Posting(
                    source="workday", company=co["name"], title=j.get("title", ""),
                    location=j.get("locationsText", ""), url=public + path, ext_id=path,
                    posted_at=posted,
                ))
            if len(rows) < 20 or page_too_old:
                return True
            offset += 20
        return False

    if facets or "terms" in co:
        # With facets the filter already narrows to the right job families, so one
        # empty search reads them all, newest first: far fewer requests than one
        # search per term, and nothing hinges on keyword matching.
        searches = co.get("terms", [""])
        for term in searches:
            search(term, 300 if facets else 100)      # 15 pages for one curated search, 5 per keyword
    elif since_days is not None and since_days <= SINGLE_SEARCH_DAYS:
        searches = [""]
        if not search("", 20 * SINGLE_SEARCH_PAGES):
            # A very busy company: the window did not fit in the page cap, so
            # fall back to the keyword searches for what is left
            searches = terms
            for term in terms:
                search(term, 100)
    else:
        searches = terms
        for term in terms:
            search(term, 100)                         # 5 pages per keyword
    if errors and len(errors) >= len(searches):
        raise FetchError(errors[0])            # every search failed: report the source as failed
    return out


def workday_detail(p: Posting, co: dict) -> None:
    api, _ = _workday_base(co)
    d = WORKDAY_PACE.call(lambda: get_json(api + p.ext_id, retries=0)).get("jobPostingInfo", {})
    p.description = html_to_text(d.get("jobDescription"))
    p.salary_min, p.salary_max, p.salary_text = parse_salary_range(p.description)
    if d.get("startDate"):
        p.posted_at = d["startDate"]
    remote_type = (d.get("remoteType") or "").lower()
    if remote_type:
        p.remote = "remote" in remote_type
        p.location = f"{d.get('location') or p.location} ({d.get('remoteType')})"
    extra = [l for l in d.get("additionalLocations", []) or [] if l]
    if extra:
        p.location += "; " + "; ".join(extra)


FETCHERS = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "smartrecruiters": fetch_smartrecruiters,
    "workday": fetch_workday,
}

# Sources whose list call lacks description and pay; fetched only for
# postings that survive the cheap title filter.
DETAIL = {
    "workday": workday_detail,
    "smartrecruiters": smartrecruiters_detail,
}

__all__ = ["FETCHERS", "DETAIL", "FetchError"]


# ------------------------------------------------------------------ LinkedIn
# LinkedIn's public guest job search (no login). LinkedIn's terms prohibit
# automated access and it throttles hard, so this is a small, paced, best
# effort search: a few queries, few pages, and a time budget. It is a safety
# net for companies whose own job sites are not in companies.toml.
import html as _html
import re as _re
import urllib.parse as _up

from .http import _request

_LI_HEADERS = {"Accept": "text/html"}   # the tool's own User-Agent comes from http.py
_LI_CARD = _re.compile(r"<li>(.*?)</li>", _re.S)


def _li_text(pattern: str, s: str) -> str:
    m = _re.search(pattern, s, _re.S)
    return _html.unescape(m.group(1)).strip() if m else ""


def fetch_linkedin(cfg: dict, since_seconds: int, deadline: float, log=print) -> tuple[list[Posting], bool]:
    """Search each query in each location. Returns (postings without descriptions,
    complete). A rate limit or the time budget ends the search early with what
    was found so far and complete=False, so the caller keeps the old window."""
    seconds = max(3600, min(int(since_seconds), 30 * 86400))
    searches = []
    for q in cfg.get("remote_queries", []):           # remote roles anywhere in the US
        searches.append((q, {"location": "United States", "f_WT": "2"}, True))
    for q in cfg.get("local_queries", []):            # any setup within commuting distance
        searches.append((q, {"location": cfg["local"], "distance": str(cfg.get("local_miles", 50))}, False))
    pace = float(cfg.get("pace_seconds", 10))
    seen, out = set(), []
    for q, loc, remote in searches:
        start = 0
        for _ in range(int(cfg.get("max_pages", 2))):
            if time.monotonic() > deadline:
                log("  LinkedIn: time budget used, stopping early")
                return out, False
            params = {"keywords": q, "f_TPR": f"r{seconds}", "sortBy": "DD", "start": start, **loc}
            url = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?" + _up.urlencode(params)
            time.sleep(pace)
            try:
                body = _request(url, headers=_LI_HEADERS, retries=0).decode("utf-8", "ignore")
            except FetchError as e:
                log(f"  LinkedIn: stopped after {len(out)} postings ({e})")
                return out, False
            cards = _LI_CARD.findall(body)
            for c in cards:
                jid = _li_text(r'urn:li:jobPosting:(\d+)', c)
                if not jid or jid in seen:
                    continue
                seen.add(jid)
                out.append(Posting(
                    source="linkedin",
                    company=_li_text(r'base-search-card__subtitle">.*?>\s*(.*?)\s*<', c),
                    title=_li_text(r'base-search-card__title">\s*(.*?)\s*<', c),
                    location=_li_text(r'job-search-card__location">\s*(.*?)\s*<', c),
                    url=f"https://www.linkedin.com/jobs/view/{jid}/", ext_id=jid,
                    remote=True if remote else None,
                    posted_at=_li_text(r'datetime="([^"]+)"', c),
                    flags=["remote per LinkedIn filter; confirm in the description"] if remote else [],
                ))
            if len(cards) < 10:
                break
            start += len(cards)
    return out, True


def linkedin_detail(p: Posting, co: dict | None = None) -> None:
    body = _request(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{p.ext_id}",
                    headers=_LI_HEADERS, retries=1).decode("utf-8", "ignore")
    m = _re.search(r'show-more-less-html__markup[^>]*>(.*?)</div>', body, _re.S)
    p.description = html_to_text(m.group(1)) if m else ""
    salary = _li_text(r'compensation__salary[^>]*>\s*(.*?)\s*<', body)
    p.salary_min, p.salary_max, p.salary_text = parse_salary_range(salary or p.description)
    # LinkedIn's remote filter is unreliable, so confirm from the posting itself
    if p.remote:
        head = f"{p.title} {p.location}".lower()
        desc = p.description.lower()
        says_remote = bool(_re.search(r"\b(remote|work from home|work from anywhere)\b", head + " " + desc))
        says_onsite = bool(_re.search(r"\b(hybrid|on-?site|in[- ]office|in the office|days a week in)\b", desc))
        if "remote" in head:
            p.remote = True
        elif says_remote and not says_onsite:
            p.remote = True
        else:
            p.remote = None
            p.flags = [x for x in p.flags if not x.startswith("remote per LinkedIn")]
    p.flags.append("found on LinkedIn; apply on the employer's own site where possible")


DETAIL["linkedin"] = linkedin_detail


# ------------------------------------------------------------------ Workable
def fetch_workable(co: dict, terms: list[str]) -> list[Posting]:
    """Workable's public widget feed: every open role in one request."""
    d = get_json(f"https://apply.workable.com/api/v1/widget/accounts/{co['board']}")
    out = []
    for j in d.get("jobs", []):
        locs = j.get("locations") or [{"city": j.get("city"), "region": j.get("state"), "country": j.get("country")}]
        loc = "; ".join(", ".join(x for x in [l.get("city"), l.get("region"), l.get("country")] if x) for l in locs)
        remote = bool(j.get("telecommuting"))
        out.append(Posting(
            source="workable", company=co["name"], title=j.get("title", ""),
            location=(loc + (" (Remote)" if remote else "")).strip(), url=j.get("url", ""),
            ext_id=j.get("shortcode", ""), remote=remote or None,
            posted_at=j.get("published_on") or j.get("created_at") or "",
        ))
    return out


def workable_detail(p: Posting, co: dict | None = None) -> None:
    d = get_json(f"https://apply.workable.com/api/v2/accounts/{co['board']}/jobs/{p.ext_id}") if co else {}
    text = " ".join(html_to_text(d.get(k)) for k in ("description", "requirements", "benefits") if d.get(k))
    p.description = text[:12000]
    p.salary_min, p.salary_max, p.salary_text = parse_salary_range(p.description)


# --------------------------------------------------------------------- iCIMS
# iCIMS has no JSON feed; its public search page lists roles as cards. The
# cards carry no posting date, so the tracker's dedup stands in for recency.
_ICIMS_CARD = _re.compile(r'<li class="iCIMS_JobCardItem">(.*?)</li>', _re.S)


def fetch_icims(co: dict, terms: list[str]) -> list[Posting]:
    host = co["host"]                                    # e.g. careers-example.icims.com
    seen, out = set(), []
    for term in co.get("terms", terms):
        for page in range(int(co.get("max_pages", 2))):
            time.sleep(1.0)
            url = (f"https://{host}/jobs/search?ss=1&in_iframe=1&pr={page}&searchKeyword="
                   + _up.quote(term))
            body = _request(url, headers={"Accept": "text/html"}).decode("utf-8", "ignore")
            cards = _ICIMS_CARD.findall(body)
            for c in cards:
                link = _li_text(r'href="(https://[^"]+/jobs/\d+/[^"]+)"', c)
                if not link or link in seen:
                    continue
                seen.add(link)
                loc = _li_text(r'Job Locations</span>\s*<span[^>]*>\s*(.*?)\s*<', c)
                out.append(Posting(
                    source="icims", company=co["name"],
                    title=_li_text(r'<h3[^>]*>\s*(.*?)\s*</h3>', c), location=loc,
                    url=link.replace("?in_iframe=1", ""), ext_id=link,
                    remote=True if "remote" in loc.lower() else None,
                ))
            if len(cards) < 20:
                break
    return out


def icims_detail(p: Posting, co: dict | None = None) -> None:
    body = _request(p.ext_id, headers={"Accept": "text/html"}).decode("utf-8", "ignore")
    m = _re.search(r'(iCIMS_InfoMsg_Job.*?)(?:iCIMS_PageFooter|</body>)', body, _re.S)
    p.description = html_to_text(m.group(1) if m else body)[:12000]
    p.salary_min, p.salary_max, p.salary_text = parse_salary_range(p.description)


# ------------------------------------------------------------------ Rippling
# Rippling's public board API. The list has title, location and link only; the
# posting date, description and pay come from the detail call.
_RIPPLING = "https://api.rippling.com/platform/api/ats/v1/board"


def fetch_rippling(co: dict, terms: list[str]) -> list[Posting]:
    data = get_json(f"{_RIPPLING}/{co['board']}/jobs")
    out = []
    for j in data or []:
        loc = (j.get("workLocation") or {}).get("label") or ""
        out.append(Posting(
            source="rippling", company=co["name"], title=j.get("name", ""),
            location=loc, url=j.get("url", ""), ext_id=j.get("uuid", ""),
            remote="remote" in loc.lower() or None,
        ))
    return out


def rippling_detail(p: Posting, co: dict | None = None) -> None:
    if not co:
        return
    d = get_json(f"{_RIPPLING}/{co['board']}/jobs/{p.ext_id}")
    desc = d.get("description") or {}
    p.description = html_to_text((desc.get("role") or "") + "\n" + (desc.get("company") or ""))[:12000]
    p.posted_at = p.posted_at or d.get("createdOn") or ""
    locs = [l for l in d.get("workLocations") or [] if l]
    if locs:
        p.location = "; ".join(locs)
    p.salary_min, p.salary_max, p.salary_text = parse_salary_range(p.description)
    for r in d.get("payRangeDetails") or []:
        lo, hi = r.get("rangeStart"), r.get("rangeEnd")
        if lo and hi and str(r.get("frequency", "")).upper() in ("", "YEAR", "YEARLY", "ANNUAL"):
            p.salary_min, p.salary_max = float(lo), float(hi)
            p.salary_text = f"${float(lo):,.0f} to ${float(hi):,.0f}"
            break


# ------------------------------------------------------------------- Radancy
# Radancy (TalentBrew) career sites, often in front of Taleo. Its search
# endpoint returns the result cards as HTML inside JSON; each job page carries a
# schema.org JobPosting with the date, description and qualifications.
# Some sites put a Save button before the title (Hackensack Meridian, Dec 10),
# so anything but the card's end may come before the <h2>.
_RADANCY_CARD = _re.compile(
    r'<a href="(/job/[^"]+)" data-job-id="(\d+)"[^>]*>(?:(?!</a>).)*?<h2>(.*?)</h2>(?:(?!</a>).)*?'
    r'class="job-location[^"]*">(.*?)</span>', _re.S)


def fetch_radancy(co: dict, terms: list[str]) -> list[Posting]:
    """Optional co["facets"] = { "<data-field-name>" = ["<data-id>", ...] } narrows
    the search the way the site's own filter checkboxes do (custom facets).
    Optional co["countries"] = ["<data-id>", ...] applies country checkboxes, and
    co["newest_first"] = true sorts by date so max_pages covers the latest postings."""
    host = co["host"]                                    # e.g. www.example-jobs.org
    per_page = 50
    facets = {}
    for field, ids in (co.get("facets") or {}).items():
        for fid in ids:
            n = len(facets) // 6
            facets.update({
                f"FacetFilters[{n}].ID": fid, f"FacetFilters[{n}].FacetType": 5,
                f"FacetFilters[{n}].Count": 0, f"FacetFilters[{n}].Display": fid,
                f"FacetFilters[{n}].IsApplied": "true", f"FacetFilters[{n}].FieldName": field})
    for cid in co.get("countries") or []:
        n = len(facets) // 6
        facets.update({
            f"FacetFilters[{n}].ID": cid, f"FacetFilters[{n}].FacetType": 2,
            f"FacetFilters[{n}].Count": 0, f"FacetFilters[{n}].Display": cid,
            f"FacetFilters[{n}].IsApplied": "true", f"FacetFilters[{n}].FieldName": ""})
    sort = 1 if co.get("newest_first") else 0
    seen, out = set(), []
    for term in co.get("terms", terms):
        for page in range(1, int(co.get("max_pages", 3)) + 1):
            time.sleep(1.0)
            q = _up.urlencode({
                "ActiveFacetID": 0, "CurrentPage": page, "RecordsPerPage": per_page,
                "Distance": 50, "RadiusUnitType": 0, "Keywords": term, "Location": "",
                "ShowRadius": "False", "IsPagination": "False", "FacetType": 0,
                "SearchResultsModuleName": "Search Results",   # no filter menu: it can be megabytes
                "SortCriteria": sort, "SortDirection": sort, "SearchType": 5, **facets})
            d = get_json(f"https://{host}/search-jobs/results?{q}",
                         headers={"X-Requested-With": "XMLHttpRequest"})
            cards = _RADANCY_CARD.findall(d.get("results") or "")
            for path, job_id, title, loc in cards:
                if job_id in seen:
                    continue
                seen.add(job_id)
                # "Reno, NV, Remote, Regular, Full-time, Day shift, 40 hours"
                parts = [x.strip() for x in _html.unescape(loc).split(",") if x.strip()]
                setup = next((x for x in parts if x in ("Remote", "Flexible", "Onsite", "Hybrid")), "")
                place = ", ".join(parts[:2]) if setup else ", ".join(parts)
                clean_title = _html.unescape(_re.sub(r"<[^>]+>", "", title)).strip()
                # Some sites mark it in the title ("... - Remote"). "Remote in Boston" and
                # "Remote within Ohio" are limited to those places, so they are not
                if not setup and _re.search(r"\bRemote\b(?!\s+(?:in|within|from|for)\b)",
                                            clean_title, _re.I):
                    setup = "Remote"
                out.append(Posting(
                    source="radancy", company=co["name"],
                    title=clean_title,
                    location=place + (f" ({setup})" if setup else ""),
                    url=f"https://{host}{path}", ext_id=job_id,
                    remote=True if setup == "Remote" else None,
                ))
            if len(cards) < per_page:
                break
    return out


def radancy_detail(p: Posting, co: dict | None = None) -> None:
    import json as _json
    body = _request(p.url, headers={"Accept": "text/html"}).decode("utf-8", "ignore")
    for m in _re.findall(r'<script[^>]*ld\+json[^>]*>(.*?)</script>', body, _re.S):
        try:
            d = _json.loads(m)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("@type") == "JobPosting":
            p.description = html_to_text(
                (d.get("description") or "") + "\n" + (d.get("qualifications") or ""))[:12000]
            p.posted_at = p.posted_at or d.get("datePosted") or ""
            break
    p.salary_min, p.salary_max, p.salary_text = parse_salary_range(p.description)


# ------------------------------------------------------------------- Avature
# Avature career portals (e.g. apply.deloitte.com). The search page lists cards
# newest first with jobSort=date; each job page has the city list and a
# schema.org JobPosting with the date and description.
_AVATURE_CARD = _re.compile(
    r'<a href="(https?://[^"]+/JobDetail/[^"]+/(\d+))" class="link">\s*(.*?)\s*</a>'
    r'(.*?)</article>', _re.S)


def _dt_today() -> str:
    import datetime as _d
    return _d.date.today().isoformat()


def fetch_avature(co: dict, terms: list[str]) -> list[Posting]:
    host = co["host"]                                    # e.g. apply.deloitte.com
    portal = co.get("portal", "en_US/careers")
    seen, out = set(), []
    for term in co.get("terms", terms):
        offset, size = 0, 0
        for _ in range(int(co.get("max_pages", 5))):       # the site serves 10 per page
            time.sleep(1.0)
            q = _up.urlencode({"search": term, "listFilterMode": 1, "jobSort": "date",
                               "jobRecordsPerPage": 50, "jobOffset": offset})
            body = _request(f"https://{host}/{portal}/SearchJobs?{q}",
                            headers={"Accept": "text/html"}).decode("utf-8", "ignore")
            cards = _AVATURE_CARD.findall(body)
            for url, job_id, title, rest in cards:
                if job_id in seen:
                    continue
                seen.add(job_id)
                spans = [_html.unescape(_re.sub(r"\s+", " ", s)).strip()
                         for s in _re.findall(r"<span>(.*?)</span>", rest, _re.S)]
                out.append(Posting(
                    source="avature", company=co["name"],
                    title=_html.unescape(_re.sub(r"<[^>]+>", "", title)).strip(),
                    location=spans[-1] if spans else "", url=url, ext_id=job_id,
                ))
            size = size or len(cards)
            if not cards or len(cards) < size:
                break
            offset += len(cards)
    return out


def avature_detail(p: Posting, co: dict | None = None) -> None:
    import json as _json
    body = _request(p.url, headers={"Accept": "text/html"}).decode("utf-8", "ignore")
    block = _re.search(r'article__header--locations.*?</div>\s*</div>', body, _re.S)
    if block:
        cities = [_html.unescape(c).replace(", United States", "").strip()
                  for c in _re.findall(r'<p class="paragraph">(.*?)</p>', block.group(0), _re.S)]
        if cities:
            p.location = "; ".join(cities)
    for m in _re.findall(r'<script[^>]*ld\+json[^>]*>(.*?)</script>', body, _re.S):
        try:
            d = _json.loads(m)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("@type") == "JobPosting":
            posted = d.get("datePosted") or ""
            # Some postings repeat the expiry date as datePosted; trust only past dates
            if posted and posted != (d.get("validThrough") or "")[:10] and posted <= _dt_today():
                p.posted_at = p.posted_at or posted
            if not p.description and d.get("description"):
                p.description = html_to_text(d["description"])[:12000]
    p.salary_min, p.salary_max, p.salary_text = parse_salary_range(p.description)


FETCHERS["avature"] = fetch_avature
DETAIL["avature"] = avature_detail
FETCHERS["workable"] = fetch_workable
FETCHERS["icims"] = fetch_icims
FETCHERS["rippling"] = fetch_rippling
FETCHERS["radancy"] = fetch_radancy
DETAIL["radancy"] = radancy_detail
DETAIL["workable"] = workable_detail
DETAIL["icims"] = icims_detail
DETAIL["rippling"] = rippling_detail

# Readers added Dec 10, 2026 (Oracle Cloud, Phenom, SuccessFactors, Eightfold,
# Taleo, UltiPro, iCIMS Jibe, DirectEmployers)
from .sources_extra import DETAILS as _MORE_DETAILS, READERS as _MORE_READERS, SINCE_AWARE  # noqa: E402

FETCHERS.update(_MORE_READERS)
DETAIL.update(_MORE_DETAILS)
