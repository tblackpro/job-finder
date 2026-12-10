"""Command line entry point.

  python -m jobfinder fetch [--lookback-hours N] [--slot 'Run now']   find new postings -> out/candidates.json
  python -m jobfinder context                      write out/evaluator_context.md (plan mode)
  python -m jobfinder evaluate                     API mode only -> out/evaluations.json
  python -m jobfinder record                       merge evaluations into data/roles.csv
  python -m jobfinder run [--lookback-hours N]     fetch, then evaluate (API mode) and record
  python -m jobfinder status                       show settings and tracker counts
  python -m jobfinder companies check REVISION     SKIP or READ the Companies tab this run
  python -m jobfinder companies pull               read out/companies_cells.json (the Sheet's Companies tab)
  python -m jobfinder companies revision --before N --after M --updates K   end of run Sheet revision
  python -m jobfinder companies preview            what the Sheet changes about who is searched
  python -m jobfinder companies writeback          plan Sheet edits -> out/companies_writeback.json
  python -m jobfinder companies written            mark those edits applied
  python -m jobfinder companies discover [--web]   look up feeds for new Sheet rows
  python -m jobfinder companies find NAME [LINK]   look up one company's job feed
  python -m jobfinder merge                        out/evals/batch_*.json -> out/evaluations.json
  python -m jobfinder statuses range               which Roles rows to read (the last 10 days)
  python -m jobfinder statuses pull                read out/roles_status_cells.json (the Roles tab's Status)
  python -m jobfinder statuses written --before B --after A   the Ignored edits landed
  python -m jobfinder statuses history          plan the Status History tab (worked roles, date each status was first seen)
  python -m jobfinder statuses history-written  the Status History edits landed
  python -m jobfinder inbox                        read out/inbox.txt (the workbench's queue)
  python -m jobfinder archive check                SKIP or READ: the daily Roles Archive check
  python -m jobfinder archive plan                 read out/archive_cells.json -> out/archive_plan.json
  python -m jobfinder archive written              those edits landed
  python -m jobfinder lock take --by SLOT|release|status   one search at a time
  python -m jobfinder profiles list|add|local|disable|enable|remove [NAME]   other profiles
  python -m jobfinder profiles companies NAME own|main   NAME's own company list, or the main one
  python -m jobfinder profiles scheduled [FILE]    which profiles this search covers (out/inbox.txt)
  python -m jobfinder profiles registry            the workbench's profile list (db private/profiles)

Any command takes --profile NAME first (python -m jobfinder --profile NAME fetch)
to serve another profile: its files are data/profiles/NAME and out/profiles/NAME
(see jobfinder/config.py). Without it, the main profile in config/settings.toml.
Workday commands belong to the main profile; Companies tab commands to the main
profile and to a profile with its own company list.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# Every module builds its paths when imported, so the profile is chosen first.
if __name__ == "__main__" and "--profile" in sys.argv[1:-1]:
    os.environ["JOBFINDER_PROFILE"] = sys.argv[sys.argv.index("--profile") + 1]

from .companies import plan_writeback, record_failures
from .config import COMPANY_WRITER, IS_MAIN, OUT, PROFILE_NAME, load_profile, load_settings, rel
from .evaluate import evaluate_api, posting_text, validate, write_context
from .pipeline import fetch
from .sheet import write_sheet_rows
from .store import append_run, known_keys, read_roles, read_runs, update_source_state, upsert_roles
from .workday_cache import refresh_status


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
        print(f"No {rel(cpath)}. Run fetch first.")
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
    # Roles scored on the Job Search Workbench and queued for this run
    from .inbox import role_rows
    from .pipeline import now_local
    taken = known_keys() | {r["Dedup Key"] for r in rows}
    queued = [r for r in role_rows(now_local()) if r["Dedup Key"] not in taken]
    added = upsert_roles(rows + queued)
    from .inbox import queued_scores
    from .store import update_scores
    scores = queued_scores()
    update_scores(scores)   # only Overall, Cold, Warm and Recommendation change
    st = run["stats"]
    failed = run.get("failed_sources") or []
    # A run that reached no source is not "Done": recording it as Done would move
    # the lookback window past postings that were never checked.
    result = "Failed" if failed and st["fetched"] == 0 else "Done"
    if result == "Done":
        # Only now do searched companies' windows move forward; a run that dies
        # before recording leaves them where they were.
        update_source_state(run.get("source_ok") or {})
        if COMPANY_WRITER:   # company records: the main profile's, or a profile's own list
            try:
                record_failures(run.get("source_ok") or {}, run.get("failed_companies") or {})
            except Exception as e:
                print(f"Failure counts not updated: {e!r}")
            try:
                from .companies import record_idle
                record_idle(load_profile().companies)
            except Exception as e:
                print(f"No-roles check not done: {e!r}")
        from .pipeline import finish_catchup
        catchup_note = finish_catchup(run.get("catchup_due") or [], run.get("catchup_searched") or [])
        if catchup_note:
            print(catchup_note)
    else:
        catchup_note = ""
    run_row = {
        "Run At": run["run_at"], "Run Slot": run["run_slot"], "Result": result,
        "Mode": load_settings()["evaluator"]["mode"], "Lookback Since": run["since"],
        "Fetched": st["fetched"], "Passed Filters": st["salary"], "New": st["new"],
        "Evaluated": len(by_key), "Added": len(added),
        "Failed Sources": "; ".join(failed),
        "Notes": "; ".join(x for x in [
            args.note or "",
            f"{len(queued)} added from the workbench" if queued else "",
            f"{len(scores)} scored again on the workbench" if scores else "",
            catchup_note,
            ("Skipped, already applied: " + ", ".join(
                f"{a['company']} {a['title']}" for a in run.get("already_worked") or []))
            if run.get("already_worked") else "",
        ] if x),
        "Workday Refresh": refresh_status(),
    }
    append_run(run_row)
    postings = {c["dedup_key"]: c.get("description") or "" for c in run["candidates"]}
    write_sheet_rows(added, run_row, scores, postings)
    from .tracker_status import note_inserted
    note_inserted([r["Dedup Key"] for r in added])   # they go in at the top of the Roles tab
    if COMPANY_WRITER:
        try:                               # the Companies tab is secondary; never fail a record over it
            plan_writeback(load_profile().toml_companies)
        except Exception as e:
            print(f"Companies tab writeback not planned: {e!r}")
    from .inbox import done as inbox_done
    inbox_done()
    from .store import ROLES
    print(f"Run {result}. Recorded {len(rows)} evaluated roles ({len(added)} new) to {rel(ROLES)}. "
          f"Sheet rows ready in {rel(OUT / 'sheet_rows.json')}")
    return 0


def cmd_companies(args, profile) -> int:
    from . import companies as C
    toml = profile.toml_companies
    if args.action == "pull":
        path = Path(args.file) if args.file else C.CELLS
        if not path.exists():
            print(f"No {path}. Save the Companies tab readCells result there first.")
            return 1
        extra = json.loads(C.CELLS_EXTRA.read_text(encoding="utf-8")) if C.CELLS_EXTRA.exists() else None
        rc = C.pull(toml, json.loads(path.read_text(encoding="utf-8")), extra=extra)
        if rc == 0:                        # a later run must not reuse these row numbers
            for f in (C.CELLS_EXTRA, C.NEED):
                f.unlink(missing_ok=True)
        return rc
    if args.action == "check":
        if args.name is None or not args.name.isdigit():
            print("Usage: python -m jobfinder companies check <revision from readSheets>")
            return 1
        return C.check_revision(int(args.name))
    if args.action == "revision":
        if None in (args.before, args.after, args.updates):
            print("Usage: python -m jobfinder companies revision --before N --after M --updates K")
            return 1
        return C.record_revision(args.before, args.after, args.updates)
    if args.action == "writeback":
        return 0 if C.plan_writeback(toml) is not None else 1
    if args.action == "written":
        return C.mark_written()
    if args.action == "preview":
        return C.preview(toml)
    if args.action == "discover":
        return C.discover_pending(toml, web=args.web)
    if args.action == "find":
        if not args.name:
            print('Usage: python -m jobfinder companies find "<company name>" [careers link or board]')
            return 1
        from .discover import discover
        print(json.dumps(discover(args.name, None, args.url, web=True), indent=1))
        return 0
    return 1


def cmd_merge() -> int:
    """Plan mode scores each batch in its own helper, which writes
    out/evals/batch_<n>.json. Join them, check every candidate has exactly one
    evaluation, and write out/evaluations.json for record."""
    cands = json.loads((OUT / "candidates.json").read_text(encoding="utf-8"))["candidates"]
    want = [c["dedup_key"] for c in cands]
    got: dict[str, dict] = {}
    bad = []
    files = sorted((OUT / "evals").glob("batch_*.json"))
    for f in files:
        try:
            items = json.loads(f.read_text(encoding="utf-8"))
        except ValueError as e:
            bad.append(f"{f.name}: not valid JSON ({e})")
            continue
        for ev in items if isinstance(items, list) else [items]:
            k = ev.get("dedup_key")
            if k not in want:
                bad.append(f"{f.name}: unknown dedup_key {k!r}")
            elif validate(ev):
                bad.append(f"{f.name}: {k} is missing {', '.join(validate(ev))}")
            else:
                got[k] = ev
    missing = [k for k in want if k not in got]
    print(f"{len(files)} batch files, {len(got)} of {len(want)} candidates scored")
    for b in bad:
        print("  " + b)
    if missing:
        size = 15
        batches = sorted({want.index(k) // size + 1 for k in missing})
        print(f"  Missing {len(missing)}, in batch {', '.join(map(str, batches))}: score those again, then merge")
        return 1
    (OUT / "evaluations.json").write_text(json.dumps([got[k] for k in want], indent=2), encoding="utf-8")
    print(f"Wrote {rel(OUT / 'evaluations.json')}")
    return 0


def main(argv=None) -> int:
    sys.stdout.reconfigure(line_buffering=True, encoding="utf-8", errors="replace")   # live logs; postings hold any character
    ap = argparse.ArgumentParser(prog="jobfinder")
    ap.add_argument("--profile", help="serve this profile (default: active_profile in config/settings.toml)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("fetch", "run"):
        sp = sub.add_parser(name)
        sp.add_argument("--lookback-hours", type=float)
        sp.add_argument("--slot", default="", help="label for Run Slot, e.g. 'Run now' (the time is added)")
    sub.add_parser("context")
    sub.add_parser("workday", help="read Workday companies into data/workday_cache.json (run on a home PC)")
    bp = sub.add_parser("batch")
    bp.add_argument("index", type=int, help="batch number, from 1; 0 prints the count only")
    bp.add_argument("--size", type=int, default=15)
    sub.add_parser("evaluate")
    sub.add_parser("merge", help="join the batch helpers' out/evals/batch_*.json into out/evaluations.json")
    rp = sub.add_parser("record")
    rp.add_argument("--note", default="")
    sub.add_parser("status")
    cp = sub.add_parser("companies", help="the Sheet's Companies tab (see jobfinder/companies.py)")
    cp.add_argument("action", choices=["check", "pull", "writeback", "written", "revision", "preview", "discover", "find"])
    cp.add_argument("name", nargs="?", help="find: company name")
    cp.add_argument("url", nargs="?", help="find: careers page link or board")
    cp.add_argument("--file", default=None, help="pull: saved readCells result (default out/companies_cells.json)")
    cp.add_argument("--web", action="store_true", help="discover: also scan careers pages (home PC)")
    cp.add_argument("--before", type=int, help="revision: readSheets revision before the run's writes")
    cp.add_argument("--after", type=int, help="revision: revision the run's last update returned")
    cp.add_argument("--updates", type=int, help="revision: how many applyEdits the run sent")
    sub.add_parser("inbox", help="read out/inbox.txt, the Job Search Workbench's queue")
    lk = sub.add_parser("lock", help="one search at a time (see jobfinder/lock.py)")
    lk.add_argument("action", choices=["take", "release", "status"])
    lk.add_argument("--by", default="", help="take: who searches, e.g. the slot 12:00 or 'Run now'")
    pp = sub.add_parser("profiles", help="list, keep local, disable, enable or remove a profile (see jobfinder/profiles.py)")
    pp.add_argument("action", choices=["list", "add", "local", "disable", "enable", "remove",
                                       "companies", "scheduled", "registry"])
    pp.add_argument("name", nargs="?", help="the profile (scheduled: the file holding the prompt's blocks)")
    pp.add_argument("which", nargs="?", choices=["own", "main"], help="companies: own list or the main one")
    pp.add_argument("--yes", action="store_true", help="remove: the user agreed")
    pp.add_argument("--local", action="store_true", help="add: keep its documents and roles out of git")
    pp.add_argument("--one-time", action="store_true", help="add: a one time scan, never scheduled")
    st = sub.add_parser("statuses", help="Status from the Sheet's Roles tab (see jobfinder/tracker_status.py)")
    st.add_argument("action", choices=["range", "pull", "written", "history", "history-written"])
    st.add_argument("--file", default=None, help="pull: saved readCells results (default out/roles_status_cells.json)")
    st.add_argument("--before", type=int, help="written: revision before the Ignored edits")
    st.add_argument("--after", type=int, help="written: revision those edits returned")
    ar = sub.add_parser("archive", help="move old worked roles to the Roles Archive tab (see jobfinder/archive.py)")
    ar.add_argument("action", choices=["check", "plan", "written"])
    ar.add_argument("--file", default=None, help="plan: saved readCells results (default out/archive_cells.json)")
    args = ap.parse_args(argv)
    if args.profile and args.profile != PROFILE_NAME:
        print(f"--profile {args.profile} must come before the command (python -m jobfinder --profile "
              f"{args.profile} {args.cmd}); this process serves {PROFILE_NAME}")
        return 2
    if not IS_MAIN and args.cmd == "workday":
        print("The Workday cache belongs to the main profile; run workday without --profile "
              "(it holds only the main profile's title matches)")
        return 2
    if not COMPANY_WRITER and args.cmd == "companies" and args.action not in ("preview", "find"):
        print(f"{PROFILE_NAME} searches the main Companies tab, which belongs to the main profile; run "
              f"{args.cmd} without --profile ({PROFILE_NAME} reads it only), or give {PROFILE_NAME} its own list "
              f"with `python -m jobfinder profiles companies {PROFILE_NAME} own`")
        return 2

    if args.cmd == "lock":                       # see jobfinder/lock.py
        from . import lock as L
        if args.action == "take":
            return L.take(args.by or "a search", PROFILE_NAME)
        return L.release() if args.action == "release" else L.status()
    if args.cmd == "profiles":                   # see jobfinder/profiles.py
        from . import profiles as P
        if args.action == "list":
            return P.show()
        if args.action == "scheduled":
            return P.scheduled(Path(args.name) if args.name else None)
        if args.action == "registry":
            return P.registry()
        if not args.name:
            print(f"profiles {args.action} needs a profile name")
            return 2
        if args.action == "add":
            return P.add(args.name, args.local, args.one_time)
        if args.action == "local":
            return P.make_local(args.name)
        if args.action in ("disable", "enable"):
            return P.set_enabled(args.name, args.action == "enable")
        if args.action == "companies":
            if not args.which:
                print("Usage: python -m jobfinder profiles companies NAME own|main")
                return 2
            return P.set_company_list(args.name, args.which)
        return P.remove(args.name, args.yes)
    if args.cmd == "inbox":                      # the workbench's queue (see jobfinder/inbox.py)
        from .inbox import pull as inbox_pull
        return inbox_pull()
    if args.cmd == "archive":                    # the Roles Archive tab (see jobfinder/archive.py)
        from . import archive as A
        if args.action == "check":
            return A.check()
        if args.action == "plan":
            path = Path(args.file) if args.file else A.CELLS
            if not path.exists():
                print(f"No {path}; read the Roles tab first (see CLAUDE.md)")
                return 1
            return A.plan(json.loads(path.read_text(encoding="utf-8")))
        return A.written()
    if args.cmd == "statuses":                   # before load_profile, which reads the snapshot
        from . import tracker_status as T
        if args.action == "range":
            return T.plan_range()
        if args.action == "pull":
            path = Path(args.file) if args.file else T.CELLS
            if not path.exists():
                print(f"No {path}; read the Roles tab first (see CLAUDE.md)")
                return 1
            return T.pull(json.loads(path.read_text(encoding="utf-8")))
        if args.action == "history":
            return T.plan_history()
        if args.action == "history-written":
            return T.history_written()
        return T.written(args.before, args.after)

    settings = load_settings()
    profile = load_profile()
    mode = settings["evaluator"]["mode"]

    if args.cmd in ("fetch", "run"):
        import shutil
        shutil.rmtree(OUT / "evals", ignore_errors=True)   # last run's batch scores
        run = fetch(profile, args.lookback_hours, slot=args.slot)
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
        flag = "" if IS_MAIN else f"--profile {PROFILE_NAME} "
        print(f"Plan mode: evaluate {rel(OUT / 'candidates.json')} using {rel(p)}, "
              f"write {rel(OUT / 'evaluations.json')}, then run: python -m jobfinder {flag}record")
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
        if args.index == 0:                       # count only: the main run never reads postings
            print(f"{len(cands)} candidates in {total} batches of {size}, numbered 1 to {total} (batch 0 only prints this count)")
            if not IS_MAIN:
                print(f"Profile {PROFILE_NAME}: helpers read {rel(OUT / 'evaluator_context.md')}, run "
                      f"`python -m jobfinder --profile {PROFILE_NAME} batch K` and write {rel(OUT / 'evals')}/batch_K.json")
            return 0
        part = cands[(args.index - 1) * size: args.index * size]
        print(f"Batch {args.index} of {total} ({len(part)} postings, {len(cands)} in all)\n")
        for c in part:
            print(posting_text(c))
            print("\n" + "=" * 70 + "\n")
        return 0
    if args.cmd == "merge":
        return cmd_merge()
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
    if args.cmd == "companies":
        return cmd_companies(args, profile)
    if args.cmd == "status":
        roles, runs = read_roles(), read_runs()
        print(f"Profile: {profile.name}   Evaluator mode: {mode}")
        print(f"Companies enabled: {sum(1 for c in profile.companies if c.get('enabled', True))}")
        print(f"Roles tracked: {len(roles)}   Runs logged: {len(runs)}")
        if runs:
            r = runs[-1]
            print(f"Last run: {r['Run At']} {r['Result']} added {r['Added']}")
        from .config import list_profiles
        profiles = list_profiles()
        if len(profiles) > 1 or not IS_MAIN:
            print("Profiles:")
            for p in profiles:
                state = "main" if p["main"] else ("one time" if p["one_time"] else
                                                  "enabled" if p["enabled"] else "disabled")
                print(f"  {p['name']:<16} {state:<9} {p['data']}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
