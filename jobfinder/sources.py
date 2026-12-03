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
        loc = (j.get("location") or {}).get("name", "")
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
        locs = [j.get("location", "")] + [
            (s.get("location") or "") for s in j.get("secondaryLocations", []) or []]
        out.append(Posting(
            source="ashby", company=co["name"], title=j.get("title", ""),
            location="; ".join(l for l in locs if l), url=j.get("jobUrl", ""),
            ext_id=j.get("id", ""),
            remote=bool(j.get("isRemote")) or (j.get("workplaceType") == "Remote") or None,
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


def fetch_workday(co: dict, terms: list[str], since_days: float | None = None) -> list[Posting]:
    """Workday lists newest first, so paging stops once a page is entirely
    older than the lookback window. That keeps request counts low, which
    matters because Workday rate limits hard."""
    api, public = _workday_base(co)
    seen, out, errors = set(), [], []
    # Curated per company search (companies.toml): its own terms and Workday
    # facets such as jobFamilyGroup, which can cut results from thousands to dozens.
    facets = co.get("facets", {})
    # With facets the filter already narrows to the right job families, so one
    # empty search reads them all, newest first: far fewer requests than one
    # search per term, and nothing hinges on keyword matching.
    terms = co.get("terms", [""] if facets else terms)
    max_offset = 300 if facets else 100      # 15 pages for one curated search, 5 per keyword
    for term in terms:
        offset = 0
        while offset < max_offset:   # page cap; paging also stops at the lookback window
            time.sleep(3.0)          # Workday rate limits bursts; stay well under it
            try:
                # One retry only: a rate limited company is better skipped and
                # caught up next run (per company windows) than waited on.
                data = post_json(f"{api}/jobs", {"appliedFacets": facets, "limit": 20,
                                                 "offset": offset, "searchText": term}, retries=1)
            except FetchError as e:
                errors.append(str(e))
                break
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
                break
            offset += 20
    if errors and len(errors) >= len(terms):
        raise FetchError(errors[0])            # every search failed: report the source as failed
    return out


def workday_detail(p: Posting, co: dict) -> None:
    api, _ = _workday_base(co)
    d = get_json(api + p.ext_id, retries=1).get("jobPostingInfo", {})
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


FETCHERS["workable"] = fetch_workable
FETCHERS["icims"] = fetch_icims
DETAIL["workable"] = workable_detail
DETAIL["icims"] = icims_detail
