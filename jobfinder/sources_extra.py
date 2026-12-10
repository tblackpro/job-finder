"""Readers for career sites added Dec 10, 2026: Oracle Cloud, Phenom,
SuccessFactors, Eightfold, Taleo, UltiPro, iCIMS career sites (Jibe) and
DirectEmployers. Each takes a company entry from companies.toml and the search
terms, like the readers in sources.py, and returns Posting objects; sources.py
registers them in FETCHERS and DETAIL.

Readers that list newest first also take since_days (the company's lookback
window in days) and stop paging once a page is entirely older than it. All of
them read public career site feeds with the tool's own user agent, one request
at a time with a short pause; a site that refuses is a failed source, never
worked around.
"""
from __future__ import annotations

import datetime as dt
import html as _html
import json as _json
import re
import time
import urllib.parse as _up

from .http import FetchError, _request, get_json, post_json
from .models import Posting, html_to_text, parse_salary_range

PAUSE = 1.0


def _too_old(dates: list[str], since_days: float | None) -> bool:
    """True when every known date on a page is older than the window (plus a day)."""
    if since_days is None or not dates:
        return False
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=since_days + 1)).date().isoformat()
    known = [d[:10] for d in dates if d]
    return bool(known) and all(d < cutoff for d in known)


def _remote(*texts) -> bool | None:
    t = " ".join(str(x or "") for x in texts).lower()
    return True if re.search(r"\bremote\b", t) else None


def _html_page(url: str) -> str:
    return _request(url, headers={"Accept": "text/html"}).decode("utf-8", "ignore")


def _salary(p: Posting) -> None:
    p.salary_min, p.salary_max, p.salary_text = parse_salary_range(p.description)


# -------------------------------------------------------------- Oracle Cloud
# Oracle Recruiting Cloud's candidate experience REST feed. A keyword search,
# newest first; the detail call carries the description.
def _oracle_url(co: dict, finder: str, resource: str = "recruitingCEJobRequisitions", expand: str = "") -> str:
    q = f"onlyData=true{expand}&finder=" + _up.quote(finder, safe=";=,")
    return f"https://{co['host']}/hcmRestApi/resources/latest/{resource}?{q}"


def fetch_oracle_cloud(co: dict, terms: list[str], since_days: float | None = None) -> list[Posting]:
    site = co.get("site", "CX")
    seen, out = set(), []
    for term in co.get("terms", terms):
        kw = _json.dumps(term) if term else ""
        for page in range(int(co.get("max_pages", 4))):
            time.sleep(PAUSE)
            finder = (f"findReqs;siteNumber={site},limit=25,keyword={kw},"
                      f"sortBy=POSTING_DATES_DESC,offset={page * 25}")
            d = get_json(_oracle_url(co, finder, expand="&expand=requisitionList.secondaryLocations"))
            items = d.get("items") or [{}]
            rows = items[0].get("requisitionList") or []
            for j in rows:
                jid = str(j.get("Id", ""))
                if not jid or jid in seen:
                    continue
                seen.add(jid)
                locs = [j.get("PrimaryLocation") or ""] + [
                    s.get("Name", "") for s in j.get("secondaryLocations") or [] if s.get("Name")]
                setup = j.get("WorkplaceType") or ""
                loc = "; ".join(x for x in locs if x)
                out.append(Posting(
                    source="oracle_cloud", company=co["name"], title=j.get("Title", ""),
                    location=loc + (f" ({setup})" if setup else ""),
                    url=f"https://{co.get('public_host', co['host'])}/hcmUI/CandidateExperience/en/sites/{site}/job/{jid}",
                    ext_id=jid, posted_at=j.get("PostedDate") or "",
                    remote=True if "remote" in setup.lower() else _remote(loc),
                ))
            if len(rows) < 25 or _too_old([j.get("PostedDate") or "" for j in rows], since_days):
                break
    return out


def oracle_cloud_detail(p: Posting, co: dict | None = None) -> None:
    if not co:
        return
    finder = f'ById;Id="{p.ext_id}",siteNumber={co.get("site", "CX")}'
    d = (get_json(_oracle_url(co, finder, "recruitingCEJobRequisitionDetails", "&expand=all")).get("items") or [{}])[0]
    parts = [d.get(k) for k in ("ExternalDescriptionStr", "ExternalResponsibilitiesStr",
                                "ExternalQualificationsStr", "CorporateDescriptionStr") if d.get(k)]
    p.description = html_to_text(" ".join(parts))[:12000]
    _salary(p)


# -------------------------------------------------------------------- Phenom
# Phenom career sites answer the same search the page makes (POST /widgets,
# ddoKey refineSearch). co: host, path ("us/en"), ref_num, lang, country.
def _phenom_search(co: dict, term: str, start: int) -> dict:
    body = {"lang": co.get("lang", "en_us"), "deviceType": "desktop", "country": co.get("country", "us"),
            "pageName": "search-results", "ddoKey": "refineSearch", "sortBy": "Most recent",
            "subsearch": "", "from": start, "jobs": True, "counts": False, "all_fields": [],
            "size": 50, "clearAll": False, "jdsource": "facets", "isSliderEnable": False,
            "pageId": "page20", "siteType": "external", "keywords": term, "global": True,
            "selected_fields": co.get("selected_fields", {}), "refNum": co["ref_num"]}
    return post_json(f"https://{co['host']}/widgets", body)


def fetch_phenom(co: dict, terms: list[str]) -> list[Posting]:
    path = co.get("path", "us/en").strip("/")
    seen, out = set(), []
    for term in co.get("terms", terms):
        for page in range(int(co.get("max_pages", 2))):
            time.sleep(PAUSE)
            data = (_phenom_search(co, term, page * 50).get("refineSearch") or {}).get("data") or {}
            rows = data.get("jobs") or []
            for j in rows:
                jid = str(j.get("jobId") or j.get("reqId") or "")
                if not jid or jid in seen:
                    continue
                seen.add(jid)
                locs = j.get("multi_location") or [j.get("location") or j.get("cityStateCountry") or ""]
                loc = "; ".join(x for x in locs[:6] if x) + ("; and more" if len(locs) > 6 else "")
                out.append(Posting(
                    source="phenom", company=co["name"], title=_html.unescape(j.get("title", "")),
                    location=loc, url=f"https://{co['host']}/{path}/job/{jid}", ext_id=jid,
                    posted_at=(j.get("postedDate") or j.get("dateCreated") or "")[:10],
                    remote=_remote(loc, j.get("workplaceType")),
                ))
            if len(rows) < 50:
                break
    return out


def phenom_detail(p: Posting, co: dict | None = None) -> None:
    body = _html_page(p.url)
    m = re.search(r"phApp\.ddo\s*=\s*(\{.*?\});\s*phApp", body, re.S)
    job = {}
    if m:
        try:
            job = ((_json.loads(m.group(1)).get("jobDetail") or {}).get("data") or {}).get("job") or {}
        except ValueError:
            job = {}
    p.description = html_to_text(job.get("description") or "")[:12000]
    _salary(p)


# ------------------------------------------------------------ SuccessFactors
# SAP SuccessFactors career sites (Recruiting Marketing): the search page lists
# 25 roles a page as table rows, newest first; each job page carries
# schema.org microdata with the date and description. co: host, path ("" or "/ey").
_SF_ROW = re.compile(r'<tr class="data-row">(.*?)</tr>', re.S)


def _sf_date(text: str) -> str:
    try:
        return dt.datetime.strptime(text.strip(), "%b %d, %Y").date().isoformat()
    except ValueError:
        return ""


def fetch_successfactors(co: dict, terms: list[str], since_days: float | None = None) -> list[Posting]:
    host, path = co["host"], co.get("path", "").rstrip("/")
    seen, out = set(), []
    for term in co.get("terms", terms):
        for page in range(int(co.get("max_pages", 4))):
            time.sleep(PAUSE)
            q = _up.urlencode({"q": term, "sortColumn": "referencedate", "sortDirection": "desc",
                               "startrow": page * 25})
            body = _html_page(f"https://{host}{path}/search/?{q}")
            rows = _SF_ROW.findall(body)
            dates = []
            for r in rows:
                link = re.search(r'<a[^>]*class="jobTitle-link"[^>]*href="([^"]+)"|<a[^>]*href="([^"]+)"[^>]*class="jobTitle-link"', r)
                title = re.search(r'class="jobTitle-link"[^>]*>(.*?)</a>', r, re.S)
                if not link or not title:
                    continue
                href = _html.unescape(link.group(1) or link.group(2))
                jid = (re.search(r"/(\d+)/?$", href) or re.search(r"(.*)", href)).group(1)
                loc = re.search(r'<span class="jobLocation">\s*(.*?)\s*</span>', r, re.S)
                date = re.search(r'<span class="jobDate">\s*(.*?)\s*</span>', r, re.S)
                posted = _sf_date(date.group(1)) if date else ""
                dates.append(posted)
                if jid in seen:
                    continue
                seen.add(jid)
                loc_text = _html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", loc.group(1)))).strip() if loc else ""
                loc_text = loc_text.replace("\u2026", "").replace("...", "").strip()
                out.append(Posting(
                    source="successfactors", company=co["name"],
                    title=_html.unescape(re.sub(r"<[^>]+>", "", title.group(1))).strip(),
                    location=loc_text, url=f"https://{host}{href}", ext_id=jid, posted_at=posted,
                    remote=_remote(loc_text),
                ))
            if len(rows) < 25 or _too_old(dates, since_days):
                break
    return out


def successfactors_detail(p: Posting, co: dict | None = None) -> None:
    body = _html_page(p.url)
    if not p.posted_at:                 # some sites (EY) show no date in the list
        d = re.search(r'itemprop="datePosted"[^>]*content="([^"]+)"', body)
        if d:
            try:
                p.posted_at = dt.datetime.strptime(d.group(1), "%a %b %d %H:%M:%S UTC %Y").date().isoformat()
            except ValueError:
                pass
    m = re.search(r'itemprop="description"[^>]*>(.*?)</span>\s*</div>', body, re.S) or \
        re.search(r'class="jobdescription"[^>]*>(.*?)</(?:span|div)>\s*</div>', body, re.S)
    p.description = html_to_text(m.group(1) if m else "")[:12000]
    _salary(p)


# ----------------------------------------------------------------- Eightfold
# Eightfold career sites' search feed (/api/pcsx/search), newest first.
# co: host (example.eightfold.ai), domain (example.com).
def fetch_eightfold(co: dict, terms: list[str], since_days: float | None = None) -> list[Posting]:
    host, domain = co["host"], co["domain"]
    seen, out = set(), []
    for term in co.get("terms", terms):
        for page in range(int(co.get("max_pages", 5))):
            time.sleep(PAUSE)
            q = _up.urlencode({"domain": domain, "query": term, "location": "", "start": page * 10,
                               "sort_by": "timestamp"})
            data = get_json(f"https://{host}/api/pcsx/search?{q}").get("data") or {}
            rows = data.get("positions") or []
            dates = []
            for j in rows:
                jid = str(j.get("id", ""))
                ts = j.get("postedTs") or j.get("creationTs")
                posted = dt.datetime.fromtimestamp(ts, dt.timezone.utc).date().isoformat() if ts else ""
                dates.append(posted)
                if not jid or jid in seen:
                    continue
                seen.add(jid)
                loc = "; ".join(re.sub(r"(,|\s\|)\s+N/A\b", "", x).strip() for x in j.get("locations") or [])
                setup = j.get("workLocationOption") or ""
                out.append(Posting(
                    source="eightfold", company=co["name"], title=j.get("name", ""),
                    location=loc + (f" ({setup.title()})" if setup and setup != "onsite" else ""),
                    url=f"https://{host}{j.get('positionUrl') or '/careers/job/' + jid}", ext_id=jid,
                    posted_at=posted, remote=True if setup == "remote" else _remote(loc),
                ))
            if len(rows) < 10 or _too_old(dates, since_days):
                break
    return out


def eightfold_detail(p: Posting, co: dict | None = None) -> None:
    if not co:
        return
    q = _up.urlencode({"position_id": p.ext_id, "domain": co["domain"], "hl": "en"})
    d = get_json(f"https://{co['host']}/api/pcsx/position_details?{q}").get("data") or {}
    p.description = html_to_text(d.get("jobDescription") or "")[:12000]
    _salary(p)


# --------------------------------------------------------------------- Taleo
# Older Taleo career sections answer the list page's own paging request
# (jobsearch.ajax) with fields separated by "!|!". Each role starts with its
# number and title, each written twice. No keyword search here: every page is
# read up to max_pages and the title filters narrow afterward. co: host, section.
_TALEO_DATE = re.compile(r"^[A-Z][a-z]{2} \d{1,2}, \d{4}$")


def _taleo_rows(parts: list[str]) -> list[dict]:
    rows, k = [], 0
    while k < len(parts) - 4:
        a, t = parts[k], parts[k + 1]
        if a.isdigit() and t and not t.isdigit() and parts[k + 2] == a and parts[k + 3] == t:
            # then the number again a few times, the job number, the location and the date
            j = k + 4
            while j < len(parts) and parts[j] == a:
                j += 1
            contest = parts[j] if j < len(parts) else ""
            loc = parts[j + 1] if j + 1 < len(parts) else ""
            date = next((x for x in parts[j + 1:j + 12] if _TALEO_DATE.match(x)), "")
            rows.append({"id": a, "title": t, "contest": contest, "location": loc, "date": date})
            k = j
        else:
            k += 1
    return rows


def fetch_taleo(co: dict, terms: list[str]) -> list[Posting]:
    host, section = co["host"], co["section"]
    seen, out = set(), []
    for page in range(1, int(co.get("max_pages", 10)) + 1):
        time.sleep(PAUSE)
        form = _up.urlencode({
            "ftlpageid": "reqListBasicPage", "ftlinterfaceid": "requisitionListInterface",
            "ftlcompid": "rlPager", "jsfCmdId": "rlPager", "ftlcompclass": "PagerComponent",
            "ftlcallback": "ftlpager_processResponse", "ftlajaxid": "ftlx1",
            "rlPager.currentPage": str(page), "lang": "en"}).encode()
        body = _request(f"https://{host}/careersection/{section}/jobsearch.ajax", data=form,
                        headers={"Content-Type": "application/x-www-form-urlencoded",
                                 "Accept": "text/plain"}).decode("utf-8", "ignore")
        rows = _taleo_rows(body.split("!|!"))
        new = [r for r in rows if r["id"] not in seen]
        for r in new:
            seen.add(r["id"])
            try:
                posted = dt.datetime.strptime(r["date"], "%b %d, %Y").date().isoformat() if r["date"] else ""
            except ValueError:
                posted = ""
            # "United States-Indiana-Indianapolis" or "Colorado-Pueblo"
            loc = ", ".join(reversed([x.strip() for x in r["location"].split("-") if x.strip()]))
            out.append(Posting(
                source="taleo", company=co["name"], title=_html.unescape(r["title"]), location=loc,
                url=f"https://{host}/careersection/{section}/jobdetail.ftl?job={r['contest']}&lang=en",
                ext_id=r["contest"] or r["id"], posted_at=posted, remote=_remote(loc, r["title"]),
            ))
        if not new:
            break
    return out


def taleo_detail(p: Posting, co: dict | None = None) -> None:
    body = _html_page(p.url)
    # The description sits in a hidden field, escaped twice; its HTML blocks
    # (description, then qualifications) are the fields that start with "!*!"
    m = re.search(r'name="initialHistory"[^>]*value="([^"]*)"', body)
    parts = _up.unquote(_html.unescape(m.group(1))).split("!|!") if m else []
    blocks = [x[3:].replace("\\:", ":") for x in parts if x.startswith("!*!")]
    p.description = html_to_text(" ".join(blocks))[:12000]
    _salary(p)


# ------------------------------------------------------------------- UltiPro
# UKG Pro (UltiPro) job boards: the board's own search call, newest first.
# co: host (recruiting2.ultipro.com), tenant, board (a GUID).
def _ultipro_base(co: dict) -> str:
    return f"https://{co.get('host', 'recruiting.ultipro.com')}/{co['tenant']}/JobBoard/{co['board']}"


def fetch_ultipro(co: dict, terms: list[str], since_days: float | None = None) -> list[Posting]:
    base = _ultipro_base(co)
    seen, out = set(), []
    for term in co.get("terms", terms):
        for page in range(int(co.get("max_pages", 3))):
            time.sleep(PAUSE)
            body = {"opportunitySearch": {"Top": 50, "Skip": page * 50, "QueryString": term,
                                          "OrderBy": [{"Value": "postedDateDesc", "PropertyName": "PostedDate",
                                                       "Ascending": False}], "Filters": []},
                    "matchCriteria": {"PreferredJobs": [], "Educations": [], "LicenseAndCertifications": [],
                                      "Skills": [], "hasNoLicenses": False, "SkippedSkills": []}}
            rows = post_json(f"{base}/JobBoardView/LoadSearchResults", body).get("opportunities") or []
            for j in rows:
                jid = j.get("Id", "")
                if not jid or jid in seen:
                    continue
                seen.add(jid)
                locs = []
                for l in j.get("Locations") or []:
                    a = l.get("Address") or {}
                    city = a.get("City") or ""
                    state = (a.get("State") or {}).get("Code") or ""
                    locs.append(", ".join(x for x in (city, state) if x) or l.get("LocalizedDescription") or "")
                loc = "; ".join(x for x in locs if x)
                setup = j.get("JobLocationType")
                out.append(Posting(
                    source="ultipro", company=co["name"], title=j.get("Title", ""),
                    location=loc + (" (Remote)" if setup == 2 else ""),
                    url=f"{base}/OpportunityDetail?opportunityId={jid}", ext_id=jid,
                    posted_at=(j.get("PostedDate") or "")[:10], remote=True if setup == 2 else _remote(loc),
                ))
            if len(rows) < 50 or _too_old([j.get("PostedDate") or "" for j in rows], since_days):
                break
    return out


def ultipro_detail(p: Posting, co: dict | None = None) -> None:
    body = _html_page(p.url)
    m = re.search(r"CandidateOpportunityDetail\((\{.*?\})\)", body, re.S)
    d = {}
    if m:
        try:
            d = _json.loads(m.group(1))
        except ValueError:
            d = {}
    p.description = html_to_text(d.get("Description") or "")[:12000]
    _salary(p)
    lo, hi = d.get("CompensationAnnualMinimum"), d.get("CompensationAnnualMaximum")
    if lo and hi:
        p.salary_min, p.salary_max = float(lo), float(hi)
        p.salary_text = f"${float(lo):,.0f} to ${float(hi):,.0f}"


# ---------------------------------------------------------------- iCIMS Jibe
# iCIMS career sites built on Jibe (careers.example.com) have a JSON search,
# newest first, with the description in the list. Better than the older iCIMS
# search page: it carries the posting date. co: host.
def fetch_jibe(co: dict, terms: list[str], since_days: float | None = None) -> list[Posting]:
    host = co["host"]
    seen, out = set(), []
    for page in range(1, int(co.get("max_pages", 5)) + 1):
        time.sleep(PAUSE)
        q = _up.urlencode({"page": page, "limit": 100, "sortBy": "posted_date", "descending": "true",
                           **({"keywords": co["keywords"]} if co.get("keywords") else {})})
        rows = get_json(f"https://{host}/api/jobs?{q}").get("jobs") or []
        dates = []
        for r in rows:
            j = r.get("data") or r
            jid = str(j.get("slug") or j.get("req_id") or "")
            posted = j.get("posted_date") or ""
            iso = posted[:10] if re.match(r"\d{4}-\d{2}-\d{2}", posted) else ""
            if not iso:
                try:
                    iso = dt.datetime.strptime(posted, "%B %d, %Y").date().isoformat()
                except ValueError:
                    iso = ""
            dates.append(iso)
            if not jid or jid in seen:
                continue
            seen.add(jid)
            loc = j.get("full_location") or j.get("location_name") or ""
            desc = " ".join(str(j.get(k) or "") for k in ("description", "responsibilities", "qualifications"))
            out.append(Posting(
                source="jibe", company=co["name"], title=_html.unescape(j.get("title", "")),
                location=loc, url=f"https://{host}/jobs/{jid}", ext_id=jid, posted_at=iso,
                remote=_remote(loc, j.get("location_type") if j.get("location_type") != "LAT_LNG" else ""),
                description=html_to_text(desc)[:12000],
            ))
        if len(rows) < 100 or _too_old(dates, since_days):
            break
    for p in out:
        _salary(p)
    return out


# ----------------------------------------------------------- DirectEmployers
# Career sites run by DirectEmployers (seo.nlx.org) publish every open role in
# one JSON feed with the description. co: host.
def fetch_directemployers(co: dict, terms: list[str]) -> list[Posting]:
    rows = get_json(f"https://{co['host']}/jobs/feed/json/")
    out = []
    for j in rows or []:
        loc = j.get("location") or ", ".join(x for x in (j.get("city"), j.get("state_short")) if x)
        p = Posting(
            source="directemployers", company=co["name"], title=_html.unescape(j.get("title", "")),
            location=loc, url=j.get("url", ""), ext_id=j.get("guid") or j.get("reqid") or j.get("url", ""),
            posted_at=(j.get("date_new") or "")[:10], remote=_remote(loc, j.get("title")),
            description=html_to_text(j.get("description") or "")[:12000],
        )
        _salary(p)
        out.append(p)
    return out


READERS = {
    "oracle_cloud": fetch_oracle_cloud, "phenom": fetch_phenom, "successfactors": fetch_successfactors,
    "eightfold": fetch_eightfold, "taleo": fetch_taleo, "ultipro": fetch_ultipro, "jibe": fetch_jibe,
    "directemployers": fetch_directemployers,
}
DETAILS = {
    "oracle_cloud": oracle_cloud_detail, "phenom": phenom_detail, "successfactors": successfactors_detail,
    "eightfold": eightfold_detail, "taleo": taleo_detail, "ultipro": ultipro_detail,
}
# Readers that list newest first and take the company's window in days
SINCE_AWARE = {"oracle_cloud", "successfactors", "eightfold", "ultipro", "jibe"}
