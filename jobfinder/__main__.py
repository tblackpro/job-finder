"""Command line entry point.

  python -m jobfinder fetch [--lookback-hours N]   find new postings -> out/candidates.json
  python -m jobfinder context                      write out/evaluator_context.md (plan mode)
  python -m jobfinder evaluate                     API mode only -> out/evaluations.json
  python -m jobfinder record                       merge evaluations into data/roles.csv
  python -m jobfinder run [--lookback-hours N]     fetch, then evaluate (API mode) and record
  python -m jobfinder status                       show settings and tracker counts
"""
from __future__ import annotations

import argparse
import json
import sys

from .config import OUT, load_profile, load_settings
from .evaluate import evaluate_api, posting_text, validate, write_context
from .pipeline import fetch
from .sheet import write_sheet_rows
from .store import append_run, read_roles, read_runs, update_source_state, upsert_roles


def _work_setup(c: dict) -> str:
    loc = (c.get("location") or "").lower()
    if "hybrid" in loc:
        return "Hybrid"
    if c.get("remote") or "remote" in loc:
        return "Remote"
    return "Onsite" if loc else ""


def _salary(c: dict) -> str:
    if c.get("salary_max"):
        return f"${c['salary_min']:,.0f} to ${c['salary_max']:,.0f}"
    return ""


def _salary_flag(c: dict, ev: dict) -> str:
    st = ((ev.get("filters") or {}).get("salary") or {}).get("status", "")
    if "no_salary_signal" in (c.get("flags") or []):
        return "No pay listed" + (f" ({st})" if st else "")
    return {"pass": "OK", "warn": "Check", "fail": "Below floor"}.get(st, "")


def cmd_record(args) -> int:
    cpath, epath = OUT / "candidates.json", OUT / "evaluations.json"
    if not cpath.exists():
        print("No out/candidates.json. Run fetch first.")
        return 1
    run = json.loads(cpath.read_text(encoding="utf-8"))
    evals = json.loads(epath.read_text(encoding="utf-8")) if epath.exists() else []
    by_key = {}
    for ev in evals:
        missing = validate(ev)
        if missing:
            print(f"Skipping evaluation for {ev.get('dedup_key')}: missing {missing}")
            continue
        by_key[ev["dedup_key"]] = ev

    rows = []
    for c in run["candidates"]:
        ev = by_key.get(c["dedup_key"])
        if ev is None:
            continue                     # not evaluated this run; will be found again next run
        s = ev["scores"]
        rows.append({
            "Date Found": run["run_at"][:10], "Run Slot": run["run_slot"],
            "Company": c["company"], "Title": c["title"], "Location": c["location"],
            "Work Setup": _work_setup(c), "Salary": _salary(c), "Salary Flag": _salary_flag(c, ev),
            "Posted": (c.get("posted_at") or "")[:10], "Applicants": "",
            "Source": c["source"], "Link": c["url"],
            "Also Seen On": "; ".join(c.get("also_seen_on") or []),
            "Cold Score": s["cold"], "Warm Score": s["warm"],
            "Gap Note": ev["gap_note"], "Fit Summary": ev["fit_summary"],
            "Dedup Key": c["dedup_key"], "Overall Score": s["overall"],
            "Recommendation": ev["recommendation"],
        })
    rows.sort(key=lambda r: float(r["Cold Score"] or 0), reverse=True)
    added = upsert_roles(rows)
    st = run["stats"]
    failed = run.get("failed_sources") or []
    # A run that reached no source is not "Done": recording it as Done would move
    # the lookback window past postings that were never checked.
    result = "Failed" if failed and st["fetched"] == 0 else "Done"
    if result == "Done":
        # Only now do searched companies' windows move forward; a run that dies
        # before recording leaves them where they were.
        update_source_state(run.get("source_ok") or {})
    run_row = {
        "Run At": run["run_at"], "Run Slot": run["run_slot"], "Result": result,
        "Mode": load_settings()["evaluator"]["mode"], "Lookback Since": run["since"],
        "Fetched": st["fetched"], "Passed Filters": st["salary"], "New": st["new"],
        "Evaluated": len(by_key), "Added": len(added),
        "Failed Sources": "; ".join(failed),
        "Notes": "; ".join(x for x in [
            args.note or "",
            ("Skipped, already applied: " + ", ".join(
                f"{a['company']} {a['title']}" for a in run.get("already_worked") or []))
            if run.get("already_worked") else "",
        ] if x),
    }
    append_run(run_row)
    write_sheet_rows(added, run_row)
    print(f"Run {result}. Recorded {len(rows)} evaluated roles ({len(added)} new) to data/roles.csv. "
          f"Sheet rows ready in out/sheet_rows.json")
    return 0


def main(argv=None) -> int:
    sys.stdout.reconfigure(line_buffering=True)    # progress shows up live in logs
    ap = argparse.ArgumentParser(prog="jobfinder")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("fetch", "run"):
        sp = sub.add_parser(name)
        sp.add_argument("--lookback-hours", type=float)
    sub.add_parser("context")
    sub.add_parser("workday", help="read Workday companies into data/workday_cache.json (run on a home PC)")
    bp = sub.add_parser("batch")
    bp.add_argument("index", type=int, help="batch number, from 1")
    bp.add_argument("--size", type=int, default=15)
    sub.add_parser("evaluate")
    rp = sub.add_parser("record")
    rp.add_argument("--note", default="")
    sub.add_parser("status")
    args = ap.parse_args(argv)

    settings = load_settings()
    profile = load_profile()
    mode = settings["evaluator"]["mode"]

    if args.cmd in ("fetch", "run"):
        run = fetch(profile, args.lookback_hours)
        if args.cmd == "fetch":
            return 0
        if not run["candidates"]:
            (OUT / "evaluations.json").write_text("[]", encoding="utf-8")
            args.note = "no new postings"
            return cmd_record(args)
        if mode == "api":
            evals = evaluate_api(profile, run["candidates"], settings)
            (OUT / "evaluations.json").write_text(json.dumps(evals, indent=2), encoding="utf-8")
            args.note = ""
            return cmd_record(args)
        p = write_context(profile)
        print(f"Plan mode: evaluate out/candidates.json using {p.relative_to(p.parent.parent)}, "
              "write out/evaluations.json, then run: python -m jobfinder record")
        return 0

    if args.cmd == "context":
        print(write_context(profile))
        return 0
    if args.cmd == "workday":
        from .workday_cache import refresh
        cache = refresh(profile)
        n = sum(len(v["postings"]) for v in cache["companies"].values())
        print(f"Workday cache: {len(cache['companies'])} companies, {n} title matches, saved to data/workday_cache.json")
        return 0
    if args.cmd == "batch":
        # Plan mode with many candidates: print one batch of postings at a time,
        # so a session scores them in parts instead of reading every description at once.
        cands = json.loads((OUT / "candidates.json").read_text(encoding="utf-8"))["candidates"]
        size = max(1, args.size)
        total = (len(cands) + size - 1) // size
        part = cands[(args.index - 1) * size: args.index * size]
        print(f"Batch {args.index} of {total} ({len(part)} postings, {len(cands)} in all)\n")
        for c in part:
            print(posting_text(c))
            print("\n" + "=" * 70 + "\n")
        return 0
    if args.cmd == "evaluate":
        if mode != "api":
            print("Evaluator mode is 'plan'. A Claude session evaluates; see CLAUDE.md.")
            return 1
        run = json.loads((OUT / "candidates.json").read_text(encoding="utf-8"))
        evals = evaluate_api(profile, run["candidates"], settings)
        (OUT / "evaluations.json").write_text(json.dumps(evals, indent=2), encoding="utf-8")
        print(f"Wrote {len(evals)} evaluations")
        return 0
    if args.cmd == "record":
        return cmd_record(args)
    if args.cmd == "status":
        roles, runs = read_roles(), read_runs()
        print(f"Profile: {profile.name}   Evaluator mode: {mode}")
        print(f"Companies enabled: {sum(1 for c in profile.companies if c.get('enabled', True))}")
        print(f"Roles tracked: {len(roles)}   Runs logged: {len(runs)}")
        if runs:
            r = runs[-1]
            print(f"Last run: {r['Run At']} {r['Result']} added {r['Added']}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
