"""The normalized posting shape every source returns, plus text helpers."""
from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass, field


@dataclass
class Posting:
    source: str            # greenhouse, lever, ashby, workday, smartrecruiters
    company: str
    title: str
    location: str
    url: str
    ext_id: str = ""
    remote: bool | None = None          # True when the source says remote
    posted_at: str = ""                 # ISO 8601 when known
    salary_min: float | None = None
    salary_max: float | None = None
    salary_text: str = ""
    description: str = ""               # plain text, may be truncated
    flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")


def html_to_text(raw: str | None, limit: int = 12000) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)          # Greenhouse double escapes its HTML
    text = re.sub(r"(?i)<\s*(br|/p|/li|/h\d|/div)\s*/?>", "\n", text)
    text = _TAG.sub(" ", text)
    text = html.unescape(text)
    text = _WS.sub(" ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    return text[:limit]


_MONEY = re.compile(
    r"\$\s?(\d{2,3}(?:,\d{3})+|\d{2,3}(?:\.\d+)?\s?[kK])(?:\.\d{2})?"
    r"\s*(?:-|–|—|to)\s*\$?\s?(\d{2,3}(?:,\d{3})+|\d{2,3}(?:\.\d+)?\s?[kK])"
)


def _money(s: str) -> float:
    s = s.replace(",", "").replace(" ", "")
    if s.lower().endswith("k"):
        return float(s[:-1]) * 1000
    return float(s)


def parse_salary_range(text: str) -> tuple[float | None, float | None, str]:
    """Find the first annual looking $X to $Y range in free text."""
    for m in _MONEY.finditer(text or ""):
        lo, hi = _money(m.group(1)), _money(m.group(2))
        if 40_000 <= lo <= hi <= 2_000_000:
            return lo, hi, m.group(0)
    return None, None, ""
