"""The shared evaluator.

Both modes use the exact same instructions (build_context):
- plan mode: a Claude session reads out/evaluator_context.md and writes
  out/evaluations.json itself. Covered by the Claude subscription.
- api mode: this module calls the Claude API once per posting.
"""
from __future__ import annotations

import json
from pathlib import Path

from .config import OUT, ROOT, Profile

RUBRIC = ROOT / "evaluator" / "rubric.md"
SCHEMA = ROOT / "evaluator" / "schema.json"
REQUIRED = json.loads(SCHEMA.read_text(encoding="utf-8"))["required"]


def build_context(profile: Profile) -> str:
    """Rubric, output schema, and the candidate profile as one stable prompt."""
    parts = [RUBRIC.read_text(encoding="utf-8"),
             "\n\n# Output JSON schema\n```json\n" + SCHEMA.read_text(encoding="utf-8") + "\n```",
             f"\n\n# Candidate profile: {profile.name}"]
    for fname, text in profile.documents():
        parts.append(f"\n\n## {fname}\n\n{text}")
    parts.append("\n\n## filters.toml\n\n```toml\n"
                 + (profile.path / "filters.toml").read_text(encoding="utf-8") + "\n```")
    hist = profile.path / "history.csv"
    if hist.exists():
        parts.append("\n\n## history.csv\n\n```csv\n" + hist.read_text(encoding="utf-8") + "\n```")
    return "".join(parts)


def posting_text(c: dict) -> str:
    pay = c.get("salary_text") or (
        f"${c['salary_min']:,.0f} to ${c['salary_max']:,.0f}" if c.get("salary_max") else "not stated")
    lines = [
        f"dedup_key: {c['dedup_key']}",
        f"Title: {c['title']}",
        f"Company: {c['company']}",
        f"Location: {c['location'] or 'not stated'}",
        f"Remote flag from source: {c.get('remote')}",
        f"Pay: {pay}",
        f"Posted: {c.get('posted_at') or 'unknown'}",
        f"Source: {c['source']} {c['url']}",
        f"Pipeline flags: {', '.join(c.get('flags') or []) or 'none'}",
        "",
        "Description:",
        c.get("description") or "(no description available)",
    ]
    return "\n".join(lines)


def write_context(profile: Profile) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / "evaluator_context.md"
    p.write_text(build_context(profile), encoding="utf-8")
    return p


def validate(ev: dict) -> list[str]:
    return [k for k in REQUIRED if k not in ev]


def evaluate_api(profile: Profile, candidates: list[dict], settings: dict, log=print) -> list[dict]:
    """One Messages API call per posting. The profile prompt is cached across calls."""
    try:
        import anthropic
    except ImportError:
        raise SystemExit("API mode needs the Anthropic SDK: pip install -r requirements-api.txt")

    ecfg = settings["evaluator"]
    limit = int(ecfg.get("api_max_postings_per_run", 40))
    if len(candidates) > limit:
        log(f"API mode: evaluating first {limit} of {len(candidates)} (api_max_postings_per_run)")
        candidates = candidates[:limit]

    client = anthropic.Anthropic()        # reads ANTHROPIC_API_KEY or an `ant auth login` profile
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    system = [{"type": "text", "text": build_context(profile),
               "cache_control": {"type": "ephemeral", "ttl": "1h"}}]
    results = []
    for i, c in enumerate(candidates, 1):
        log(f"  [{i}/{len(candidates)}] {c['company']}: {c['title']}")
        try:
            resp = client.beta.messages.create(
                model=ecfg.get("api_model", "claude-opus-5-5"),
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=system,
                output_config={"effort": ecfg.get("api_effort", "medium"),
                               "format": {"type": "json_schema", "schema": schema}},
                messages=[{"role": "user", "content": "Evaluate this posting.\n\n" + posting_text(c)}],
            )
        except anthropic.RateLimitError as e:
            log(f"    rate limited, stopping early: {e.message}")
            break
        except anthropic.APIStatusError as e:
            log(f"    API error {e.status_code}: {e.message}")
            continue
        except anthropic.APIConnectionError as e:
            log(f"    network error: {e}")
            continue
        if resp.stop_reason == "refusal":
            log("    declined by the model; skipped")
            continue
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            ev = json.loads(text)
        except json.JSONDecodeError:
            log("    unreadable response; skipped")
            continue
        ev["dedup_key"] = c["dedup_key"]
        results.append(ev)
    return results
