"""Cheap, deterministic filters and the dedup key.

These only drop postings that are clearly out. Anything borderline passes
through with a flag, and the evaluator makes the call.
"""
from __future__ import annotations

import datetime as dt
import re

from .models import Posting

_PUNCT = re.compile(r"[^a-z0-9$ ]+")

SYNONYMS = [
    (r"\bsr\b", "senior"), (r"\bsnr\b", "senior"), (r"\bmgr\b", "manager"),
    (r"\bdir\b", "director"), (r"\bvp\b", "vice president"),
    (r"\bpm\b", "product manager"), (r"\bmgmt\b", "management"),
    (r"\bassoc\b", "associate"), (r"\bprin\b", "principal"),
    (r"\band\b", " "), (r"\bthe\b", " "),
]


def normalize(text: str) -> str:
    t = (text or "").lower().replace("&", " and ")
    t = _PUNCT.sub(" ", t)
    for pat, rep in SYNONYMS:
        t = re.sub(pat, rep, t)
    return " ".join(t.split())


def dedup_key(company: str, title: str, location: str) -> str:
    loc = normalize(location)
    # Treat all remote US variants as one location
    if "remote" in loc:
        loc = "remote"
    return "|".join([normalize(company), normalize(title), loc])


def _has_term(text: str, terms: list[str]) -> bool:
    for term in terms:
        if re.search(r"\b" + re.escape(normalize(term)) + r"\b", text):
            return True
    return False


def title_ok(p: Posting, f: dict) -> tuple[bool, str]:
    """(True, "") for a title that passes. (True, "needs_pay") for one that passes
    only if its pay proves it senior (see pay_ok): a product title without a
    seniority word, or one excluded only by a term listed in pay_override.unexclude.
    Pay is usually known only after the detail call, so the check comes later."""
    t = normalize(p.title)
    tf = f["title"]
    po = tf.get("pay_override") or {}
    can_override = bool(po.get("min_pay")) and _has_term(t, po.get("terms", []))
    excluded = [x for x in tf["exclude_terms"] if _has_term(t, [x])]
    held = False
    if excluded:
        if not (can_override and all(x in po.get("unexclude", []) for x in excluded)):
            return False, "title excluded"
        held = True
    # Words that rule a title out unless it is a product role ("Marketing Director"
    # fails, "Product Manager, Marketing Platform" passes)
    if _has_term(t, tf.get("exclude_unless_product", [])) and not _has_term(t, ["product"]):
        return False, "title excluded"
    if not _has_term(t, tf["function_terms"]):
        return False, "off function"
    if held or not _has_term(t, tf["seniority_terms"]):
        if can_override:
            return True, "needs_pay"
        return False, "below seniority"
    return True, ""


def pay_ok(p: Posting, f: dict) -> bool:
    """A held title (title_ok "needs_pay") passes when the posted base pay midpoint
    reaches title.pay_override.min_pay. No posted pay means no proof: it fails."""
    floor = (f["title"].get("pay_override") or {}).get("min_pay")
    pays = [x for x in (p.salary_min, p.salary_max) if x]
    return bool(floor and pays and sum(pays) / len(pays) >= floor)


_US = re.compile(r"\b(united states|usa|us|u s|remote us|us remote|nationwide)\b")


_REMOTE = re.compile(r"\b(remote|work from home|work at home|wfh|virtual|telecommute|anywhere)\b")
_STATES = ("al ak az ar ca co ct de dc fl ga hi id il in ia ks ky la me md ma mi mn ms mo mt ne nv nh "
           "nj nm ny nc nd oh ok or pa ri sc sd tn tx ut vt va wa wv wi wy").split()
# Workday style "FL - Tampa" or "Remote-MO": a US state code at the start of a location
_STATE_PREFIX = re.compile(r"(?:^|;\s*|remote-)(" + "|".join(_STATES) + r")\b\s*-?", re.I)


def location_ok(p: Posting, f: dict) -> tuple[bool, str]:
    lf = f["location"]
    loc = " " + (p.location or "").lower() + " "
    is_remote = bool(p.remote) or bool(_REMOTE.search(loc))
    mentions_us = bool(_US.search(normalize(p.location))) or bool(_STATE_PREFIX.search((p.location or "").strip()))
    # Whole words only: "india" must not match "Indiana"
    foreign = any(re.search(r"\b" + re.escape(m.strip()) + r"\b", loc) for m in lf["non_us_markers"])
    # City names repeat across states (Riverside CA, Shawnee OK), so the profile can
    # require one of its states too (local_states, e.g. ["co", "colorado"])
    states = [s.lower() for s in lf.get("local_states", [])]
    local = any(c.lower() in loc for c in lf["local_cities"]) and (
        not states or bool(re.search(r"\b(" + "|".join(map(re.escape, states)) + r")\b", loc)))
    if local:
        return True, ""
    if foreign and not mentions_us:
        return False, "outside US"
    if is_remote and lf.get("remote_us_ok", True):
        return True, ""
    stripped = loc.strip()
    if not stripped or re.search(r"\d+ locations|multiple locations", stripped) or stripped in ("us", "usa", "united states"):
        p.flags.append("location_unclear")
        return True, ""
    return False, "onsite or hybrid outside commute area"


def salary_ok(p: Posting, f: dict) -> tuple[bool, str]:
    sf = f["salary"]
    if p.salary_max is not None and p.salary_max < sf["floor"]:
        return False, f"pay tops out at ${p.salary_max:,.0f}"
    if p.salary_max is None:
        if _has_term(normalize(p.title), sf.get("signal_titles", [])):
            p.flags.append("salary_signal_from_title")
        else:
            p.flags.append("no_salary_signal")
    return True, ""


def recent_enough(p: Posting, since: dt.datetime | None) -> bool:
    if since is None or not p.posted_at:
        return True
    try:
        s = p.posted_at.replace("Z", "+00:00")
        posted = dt.datetime.fromisoformat(s)
    except ValueError:
        return True
    if posted.tzinfo is None:
        posted = posted.replace(tzinfo=dt.timezone.utc)
    if len(p.posted_at) == 10:          # date only: compare by day
        return posted.date() >= since.date()
    return posted >= since


# Level and filler words left out when titles are compared with the history: two
# roles at one company are the same role by what they do, not by being "Senior
# Director". Dec 9, 2026: "Senior Director, Product Implementation" matched an
# application to "Senior Director, Product Strategy and Operations" on these alone.
_LEVEL_WORDS = {
    "senior", "director", "principal", "staff", "lead", "head", "vice", "president",
    "associate", "executive", "chief", "group", "manager", "sr", "of", "for", "to",
    "in", "a", "an", "i", "ii", "iii", "iv", "remote", "hybrid", "us",
}


def _role_words(title: str) -> set[str]:
    """A title's words without level and filler words; all its words if nothing else is left."""
    words = set(normalize(title).split())
    return (words - _LEVEL_WORDS) or words


def history_flags(p: Posting, history: list[dict]) -> dict | None:
    """Flag a posting against the application history. Returns the history row
    when the same company has a role whose title is a close match: a role the
    candidate already worked through, which runs skip instead of scoring.
    Titles are compared without level words (see _LEVEL_WORDS)."""
    co = normalize(p.company)
    title_words = _role_words(p.title)
    applied_company = False
    match = None
    for h in history:
        if normalize(h.get("company", "")) != co:
            continue
        applied_company = True
        hw = _role_words(h.get("title", ""))
        if title_words and hw and match is None:
            overlap = len(title_words & hw) / max(len(title_words), len(hw))
            if overlap >= 0.6:
                match = h
                p.flags.append(f"repeat_posting: {h.get('title')} ({h.get('status')} {h.get('date')})")
    if applied_company:
        p.flags.append("already_applied_company")
    return match


_CO_SUFFIX = re.compile(r"\b(inc|incorporated|llc|ltd|limited|corp|corporation|co|company|plc|lp|"
                        r"services|holdings|group|technologies|technology)\b")


def company_key(name: str) -> str:
    """Company name without legal suffixes, for matching one source against another."""
    return " ".join(_CO_SUFFIX.sub(" ", normalize(name)).split())


def same_company(a: str, b: str) -> bool:
    ka, kb = company_key(a), company_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    short, long_ = sorted((ka, kb), key=len)
    return len(short) >= 5 and (long_.startswith(short + " ") or long_ == short)
