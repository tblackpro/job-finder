"""Find a company's job feed from its name, a careers page link, or an ATS name and board.

Used for rows added to the Sheet's Companies tab. Cloud runs can reach the job
board APIs (Greenhouse, Lever, Ashby, Workable, SmartRecruiters) but not arbitrary
company websites, so a careers page link is scanned from the home PC
(scripts/workday_refresh.py) instead: `web=False` leaves such a row "Checking".
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.parse
import urllib.request

from .http import FetchError, get_json

# Systems with a reader in sources.py
SUPPORTED = {"greenhouse", "lever", "ashby", "smartrecruiters", "workday", "workable",
             "icims", "rippling", "radancy", "avature",
             # Dec 10, 2026 (jobfinder/sources_extra.py)
             "oracle_cloud", "phenom", "successfactors", "eightfold", "taleo", "ultipro",
             "jibe", "directemployers"}
LABELS = {
    "greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby",
    "smartrecruiters": "SmartRecruiters", "workday": "Workday", "workable": "Workable",
    "icims": "iCIMS", "rippling": "Rippling", "radancy": "Radancy", "avature": "Avature",
    "phenom": "Phenom", "taleo": "Taleo", "dayforce": "Dayforce", "oracle_cloud": "Oracle Cloud",
    "successfactors": "SuccessFactors", "ultipro": "UltiPro", "adp": "ADP",
    "paylocity": "Paylocity", "paycom": "Paycom", "bamboohr": "BambooHR",
    "jobvite": "Jobvite", "eightfold": "Eightfold", "jibe": "iCIMS Jibe",
    "directemployers": "DirectEmployers", "unknown": "Unknown",
}
# Board token systems: the Sheet's Board or Host column holds the token
BOARD_ATS = {"greenhouse", "lever", "ashby", "smartrecruiters", "workable", "rippling"}

# Careers site signatures, supported first. Groups give the board or host.
SIGNATURES = [
    ("workday", r"([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)"),
    ("greenhouse", r"(?:boards|job-boards)(?:-api)?\.greenhouse\.io/(?:embed/job_board\?for=|v1/boards/)?([a-z0-9-]+)"),
    ("lever", r"jobs\.lever\.co/([a-z0-9-]+)"),
    ("ashby", r"jobs\.ashbyhq\.com/([A-Za-z0-9._-]+)"),
    ("smartrecruiters", r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9-]+)"),
    ("workable", r"apply\.workable\.com/([a-z0-9-]+)"),
    ("rippling", r"ats\.rippling\.com/([a-z0-9-]+)"),
    ("icims", r"([a-z0-9-]+\.icims\.com)"),
    ("phenom", r"(phenompeople\.com)"),
    ("taleo", r"([a-z0-9-]+\.taleo\.net)"),
    ("oracle_cloud", r"([a-z0-9-]+\.fa\.[a-z0-9-]+\.oraclecloud\.com)"),
    ("successfactors", r"(successfactors\.(?:com|eu)|jobs2web\.com)"),
    ("ultipro", r"(recruiting\d*\.ultipro\.com)"),
    ("paylocity", r"(recruiting\.paylocity\.com)"),
    ("adp", r"(workforcenow\.adp\.com|myjobs\.adp\.com)"),
    ("dayforce", r"(jobs\.dayforcehcm\.com)"),
    ("paycom", r"(paycomonline\.net)"),
    ("bamboohr", r"([a-z0-9-]+\.bamboohr\.com)"),
    ("jobvite", r"(jobs\.jobvite\.com)"),
    ("eightfold", r"([a-z0-9-]+\.eightfold\.ai)"),
]
NO_SLUG = {"workday", "greenhouse", "lever", "ashby", "smartrecruiters", "workable", "rippling"}
_PAGE_UA = {"User-Agent": "Mozilla/5.0 (compatible; jobfinder careers page check)", "Accept": "text/html"}

_GENERIC = {"health", "healthcare", "inc", "the", "insurance", "group", "labs", "ai", "com",
            "technologies", "systems", "care", "clinic", "life", "sciences", "research",
            "plan", "partners", "software", "global", "home", "loans", "investments", "medical",
            "behavioral", "therapy", "benefits", "pharmacy", "and", "of", "co", "company", "corp",
            "llc", "financial", "services"}


def ats_key(label) -> str:
    """'SmartRecruiters' or 'Oracle Cloud' as typed in the Sheet -> 'smartrecruiters', 'oracle_cloud'."""
    t = re.sub(r"[^a-z0-9]+", " ", str(label or "").lower()).strip()
    for k, v in LABELS.items():
        if t in (k.replace("_", " "), v.lower()):
            return k
    return t.replace(" ", "_")


def company_from_match(kind: str, m: re.Match) -> dict | None:
    if kind == "workday":
        tenant, wd, site = m.group(1), m.group(2), m.group(3)
        return {"ats": "workday", "host": f"{tenant}.{wd}.myworkdayjobs.com", "tenant": tenant, "site": site}
    if kind == "icims":
        return {"ats": "icims", "host": m.group(1)}
    if kind in NO_SLUG:
        return {"ats": kind, "board": m.group(1)}
    return None


def scan_text(text: str) -> tuple[str, dict | None] | None:
    """The first job system named in a URL or page: (kind, company dict or None)."""
    for kind, pat in SIGNATURES:
        m = re.search(pat, text or "")
        if m:
            return kind, company_from_match(kind, m)
    return None


# ---- probing board APIs by name --------------------------------------------

def _tokens(name: str) -> list[str]:
    t = re.findall(r"[a-z0-9]+", name.lower())
    return [w for w in t if w not in _GENERIC] or t


def _named(name: str, text: str) -> bool:
    text = (text or "").lower()
    return all(w in text for w in _tokens(name)[:2])


def _j(url: str):
    try:
        return get_json(url, retries=0)
    except (FetchError, ValueError):
        return None


def probe_board(name: str, slug: str) -> str | None:
    """The ATS whose public board `slug` belongs to this company, or None."""
    d = _j(f"https://boards-api.greenhouse.io/v1/boards/{slug}")
    if d and _named(name, d.get("name", "")):
        if (_j(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs") or {}).get("jobs"):
            return "greenhouse"
    d = _j(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    if d and d.get("jobs"):
        text = " ".join((x.get("descriptionPlain") or "")[:3000] for x in d["jobs"][:5])
        if _named(name, text):
            return "ashby"
    d = _j(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    if isinstance(d, list) and d:
        text = " ".join((x.get("descriptionPlain") or "") + (x.get("additionalPlain") or "") for x in d[:5])
        if _named(name, text):
            return "lever"
    d = _j(f"https://apply.workable.com/api/v1/widget/accounts/{slug}")
    if d and d.get("jobs") and _named(name, d.get("name", "")):
        return "workable"
    d = _j(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=10")
    if d and d.get("totalFound"):
        c = d.get("content") or []
        if c and _named(name, (c[0].get("company") or {}).get("name", "")):
            return "smartrecruiters"
    return None


def slugs(name: str) -> list[str]:
    base = re.sub(r"[^a-z0-9 ]", "", name.lower()).split()
    core = [w for w in base if w not in _GENERIC] or base
    out = ["".join(base), "-".join(base), "".join(core), "-".join(core)]
    return list(dict.fromkeys(s for s in out if s))


def probe_name(name: str) -> dict | None:
    for s in slugs(name):
        ats = probe_board(name, s)
        if ats:
            return {"ats": ats, "board": s}
    return None


# ---- careers page scan (home PC only) ---------------------------------------

def _get_page(url: str) -> tuple[str, str]:
    try:
        req = urllib.request.Request(url, headers=_PAGE_UA)
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.geturl(), r.read(800000).decode("utf-8", "ignore")
    except Exception:
        return url, ""


def _careers_links(base: str, html: str) -> list[str]:
    out = []
    for link in re.findall(r'href=["\']([^"\']+)["\']', html):
        if re.search(r"career|jobs|join|work-with|employment|opportunit", link, re.I):
            u = urllib.parse.urljoin(base, link)
            if u not in out and not u.lower().endswith((".pdf", ".jpg", ".png")):
                out.append(u)
    return out[:6]


def scan_site(url: str) -> tuple[str, dict | None] | None:
    """Look for a job system on a careers page and the careers links it points to."""
    if not url.startswith("http"):
        url = "https://" + url
    final, html = _get_page(url)
    hit = scan_text(final + " " + html)
    if hit:
        return hit
    for link in _careers_links(final, html):
        f2, h2 = _get_page(link)
        hit = scan_text(f2 + " " + h2)
        if hit:
            return hit
    return None


# ---- one Sheet row ----------------------------------------------------------

def _verify(co: dict, name: str) -> bool:
    """A quick read of a board based company, so a typo is caught. Workday is
    throttled from cloud networks, so it is taken as given."""
    if co["ats"] == "workday":
        return True
    from .sources import FETCHERS
    try:
        FETCHERS[co["ats"]](dict(co, name=name), ["product"])
        return True
    except Exception:
        return False


def _no_reader(kind: str) -> str:
    if kind in SUPPORTED:     # a reader exists, but its settings are more than a link gives
        return f"Uses {LABELS[kind]}; its settings go in companies.toml (a Claude session)"
    return f"Uses {LABELS[kind]}; no reader yet"


def _looks_like_url(text: str) -> bool:
    return bool(re.match(r"^(https?://)?[a-z0-9-]+(\.[a-z0-9-]+)+(/|$)", text.strip().lower()))


def discover(name: str, ats_text, board_text, web: bool = False) -> dict:
    """A record for data/companies_found*.json: readable Yes, No or Checking, a
    note for the Sheet's Run Note column, and the company settings when found."""
    today = dt.date.today().isoformat()
    rec = {"input": [ats_text or None, board_text or None], "checked_at": today, "company": None}
    ats = ats_key(ats_text) if ats_text else ""
    board = str(board_text or "").strip()

    def found(co: dict, how: str) -> dict:
        if not _verify(co, name):
            return dict(rec, readable="No", note=f"{LABELS[co['ats']]} {how} did not answer; check the board name")
        where = co.get("board") or co.get("host")
        return dict(rec, readable="Yes", company=co, note=f"Found {LABELS[co['ats']]} {where} {how}")

    # 1. A link or host in Board or Host
    if board and ("/" in board or "." in board):
        hit = scan_text(board)
        if hit and hit[1]:
            return found(hit[1], "from the link")
        if hit:
            return dict(rec, readable="No", note=_no_reader(hit[0]))
    # 2. A named system and a board token
    if ats in BOARD_ATS and board and "/" not in board:
        return found({"ats": ats, "board": board}, "from the board name")
    if ats in LABELS and ats not in SUPPORTED and ats != "unknown":
        return dict(rec, readable="No", note=_no_reader(ats))
    # 3. The name on the public board APIs
    co = probe_name(name)
    if co:
        return found(co, "from the company name")
    # 4. A careers page, scanned from the home PC
    if board and _looks_like_url(board):
        if not web:
            return dict(rec, readable="Checking", note="Careers page is checked from the home PC")
        hit = scan_site(board)
        if hit and hit[1]:
            return found(hit[1], "on the careers page")
        if hit:
            return dict(rec, readable="No", note=_no_reader(hit[0]))
        return dict(rec, readable="No", note="No supported job system found on the careers page")
    return dict(rec, readable="No",
                note="No feed found from the name. Put the careers page link in Board or Host to check again")
