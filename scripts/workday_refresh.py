"""Refresh the Workday cache from this PC and push it.

Workday throttles cloud networks, so this runs on the home PC (a Windows
scheduled task, hourly from 6 AM to 10 PM, caught up once when the PC comes
on) under pythonw.exe: no console window that can be closed mid run. Output
goes to logs/workday.log.

refresh() saves the cache after each company, so a refresh that is stopped (or
the PC sleeping) keeps what it read; the next one starts where it left off. It
keeps to [search] workday_refresh_minutes and workday_batch in filters.toml.
This script commits and pushes once, at the end.
"""
from __future__ import annotations

import datetime as dt
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GIT = r"C:\Program Files\Git\cmd\git.exe"
LOG = REPO / "logs" / "workday.log"
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: child processes open no console either
# Files the refresh writes; the cloud runs read them from GitHub
OUTPUTS = ("data/workday_cache.json", "data/companies_found_home.json")


def log(msg: str) -> None:
    LOG.parent.mkdir(exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(msg.rstrip() + "\n")


def git(*args: str) -> int:
    r = subprocess.run([GIT, *args], cwd=REPO, capture_output=True, text=True, creationflags=NO_WINDOW)
    if r.stdout.strip() or r.stderr.strip():
        log(f"  git {' '.join(args)}: {(r.stdout + r.stderr).strip()}")
    return r.returncode


def main() -> int:
    log(f"==== {dt.datetime.now():%Y-%m-%d %H:%M:%S}")
    # A refresh that was stopped (Task Scheduler's limit, the PC sleeping) saved
    # the companies it read but did not commit them. Commit them now, so the pull
    # below works and this refresh pushes them for the next cloud run.
    if commit("Workday cache saved by a refresh that was stopped"):
        log("  committed what a stopped refresh saved")
    git("pull", "--rebase", "-q", "origin", "main")
    sys.path.insert(0, str(REPO))
    from jobfinder.config import load_profile
    from jobfinder.workday_cache import refresh, refresh_status
    try:
        cache = refresh(load_profile(), log=log)
    except Exception as e:                      # report; push what was saved before it
        log(f"  refresh failed: {e!r}")
        commit("Workday cache refreshed from home PC (stopped by an error)")
        push()
        return 1
    n = sum(len(v["postings"]) for v in cache["companies"].values())
    log(f"  cache: {len(cache['companies'])} companies, {n} title matches")
    log(f"  refresh: {refresh_status(cache)}")
    # New Sheet rows with a careers page link: the cloud cannot open those sites
    try:
        from jobfinder.companies import discover_pending
        discover_pending(load_profile().toml_companies, web=True, log=log)
    except Exception as e:
        log(f"  careers page lookups failed: {e!r}")
    commit("Workday cache refreshed from home PC")
    push()
    return 0


def commit(message: str) -> bool:
    """Commit the files the refresh writes, if they changed. True if it committed."""
    files = [f for f in OUTPUTS if (REPO / f).exists()]
    if not files:
        return False
    git("add", *files)
    if git("diff", "--cached", "--quiet", "--", *files) == 0:
        return False
    return git("commit", "-q", "-m", message, "--", *files) == 0


def push() -> None:
    """Push any commits origin does not have yet (this refresh's, or a stopped one's)."""
    git("fetch", "-q", "origin", "main")
    ahead = subprocess.run([GIT, "rev-list", "--count", "origin/main..HEAD"], cwd=REPO,
                           capture_output=True, text=True, creationflags=NO_WINDOW).stdout.strip()
    if ahead in ("", "0"):
        log("  no change to push")
        return
    if git("push", "-q", "origin", "main") != 0:   # a cloud run pushed meanwhile
        git("pull", "--rebase", "-q", "origin", "main")
        git("push", "-q", "origin", "main")
    log("  pushed")


if __name__ == "__main__":
    sys.exit(main())
