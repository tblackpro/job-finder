# Job Finder: instructions for Claude sessions

This repo finds job postings from public ATS feeds, filters them, and scores
them against a candidate profile. You (Claude) are the evaluator when
`config/settings.toml` has `evaluator.mode = "plan"`.

## Scheduled search run (plan mode)
0. Read the Sheet's Companies tab, which decides who is searched (see
   `jobfinder/companies.py`), only if the Sheet changed. With the Claude Docs
   connector (guide `topic.sheets` first; node, container and engine as in
   step 7): `readSheets`, then `python -m jobfinder companies check <revision>`.
   - SKIP: nobody edited the Sheet since the last run. Go to step 1.
   - READ: `readCells` on `Companies` `A2:B<last row of filledRange>` (parts of
     2,000 rows if larger). Save the result exactly as returned to
     `out/companies_cells.json` (the `value` object, or a JSON list of them),
     then `python -m jobfinder companies pull`. If it asks for ATS and Board
     ranges (`C<r>:D<r>`, rows not in companies.toml), `readCells` each, save
     them as a JSON list to `out/companies_cells_extra.json`, and run pull again.
     Report what it prints.
   If the Sheet cannot be reached, skip this step: runs use the last snapshot
   in `data/companies_sheet.json`. Skip it too when `[tracker]` has no
   sheet_id: runs then search `companies.toml` as it is.
0b. Read Status from the Roles tab (see `jobfinder/tracker_status.py`), every
   run, with the readSheets from step 0. `python -m jobfinder statuses range`
   names two ranges, the newest rows only (roles found in the last 14 days):
   `readCells` on `Roles` for each. Save both results, exactly as returned, as a JSON list to
   `out/roles_status_cells.json`, then `python -m jobfinder statuses pull`.
   Roles marked Applying, Applied, Interviewing, Offer, Rejected or Passed join
   the application history. If pull wrote `out/status_writeback.json` (roles
   still New 72 hours after they were found), first `readCells` each cell in
   its `verify` list; if any differs, skip the writeback and say so. Otherwise
   send its `edits` as one `applyEdits` now, before step 7 inserts rows, then
   `python -m jobfinder statuses written --before <revision you sent on>
   --after <revision it returned>` (step 7's readSheets comes after it, so
   step 7 does not count it). Report what pull printed. If the Sheet cannot be reached, or `[tracker]` has no sheet_id,
   skip this step: the last statuses in `data/sheet_status.json` stand.
0c. The Evaluate a Posting page's queue (see `jobfinder/inbox.py`). With the
   Claude Code Remote connector, list cloud tasks and read the one named
   exactly `[tracker]` inbox_name in `config/settings.toml` (if several, the
   most recently updated); save its prompt text, exactly as it is, to
   `out/inbox.txt`; then `python -m jobfinder inbox` and report what
   it prints. `record` adds the queued roles and companies with this run's rows.
   Queued company changes (star, pause, resume, remove) count from this run on
   and land in the Companies tab writeback of step 7.
   Never change or run that task: the page keeps it current. Skip this step
   when no task has that name. If it cannot
   be read, skip this step: the page keeps its queue and the next run gets it.
1. `python -m jobfinder fetch` (add `--lookback-hours N` only if asked).
   It can take 10 to 15 minutes. Run it in the background with a tool timeout
   of at least 60 minutes; a 10 minute timeout kills it before it writes output.
   It writes `out/candidates.json`. Read its `failed_sources` and report them.
   Each company has its own lookback window (`data/source_state.json`), so a
   company that failed or was skipped is caught up automatically next run.
   While `data/catchup.json` lists companies, fetch also searches those in
   full (every open role, not only new ones); record removes each once done,
   and the run cap spreads a large catch-up over a few runs. Report its line.
   LinkedIn (`[boards.linkedin]` in filters.toml) is off: LinkedIn refuses automated searches that identify themselves. When on, it is searched last as a safety
   net. It rate limits often; a partial LinkedIn search is expected and is
   finished by the next run. A LinkedIn role from a company already searched
   directly is skipped, so the employer's own posting is preferred.
2. If there are no candidates, run `python -m jobfinder record --note "no new postings"` and go to step 6.
3. `python -m jobfinder context` writes `out/evaluator_context.md` (the rubric,
   the output schema and the candidate profile). Do not read it or the postings
   yourself: each batch is scored by a helper in a fresh context, so this
   session stays small however many candidates there are.
4. `python -m jobfinder batch 0` prints how many batches of 15 there are. For
   each batch K, start a helper with the Agent tool (general-purpose), up to 4
   at a time, with this task, K filled in:
   "In this repository, read out/evaluator_context.md fully: it is the rubric,
   the output schema and the candidate profile, and its rules are strict. Run
   `python -m jobfinder batch K` and score every posting it prints by that
   rubric. Write a JSON array of evaluation objects, one per posting, with
   dedup_key copied exactly, to out/evals/batch_K.json. Change no other file,
   commit nothing. Reply with one line: how many you wrote."
   Then `python -m jobfinder merge`. If it names missing batches or bad
   objects, score those batches again the same way and merge again. When it
   writes `out/evaluations.json`, go on. If the Agent tool is not available,
   do the same yourself: read the context once, then score batch by batch,
   writing each to `out/evals/batch_K.json`, and merge.
5. `python -m jobfinder record`. It merges results into `data/roles.csv`,
   appends a row to `data/run_log.csv`, and writes `out/sheet_rows.json`.
6. Commit `data/` with message `Run <date> <slot>: added N roles` and push.
7. Sync the cloud tracker (a Claude Sheet; `config/settings.toml` `[tracker]`)
   with the Claude Docs connector. Call its `guide` with
   `items: ["topic.sheets"]` first. Then:
   - `read` the project (`ref = {"object":"project","id":"<sheet_id>"}`) to find
     the workbook node; every later call carries that node, the container and
     `engine = "workbook"` as the guide shows.
   - `readSheets` for the revision. `readCells` on `Roles` column `V` (Dedup Key)
     and drop any row of `out/sheet_rows.json` `roles` whose key is already there.
   - One `applyEdits`: if roles remain, `insertRows` on `Roles` beside row 2,
     side `above`, count N, then `writeCells` at `A2` with those rows exactly as
     given (inserting beside row 2 gives them the Status and Recommendation
     dropdowns). Then the same for `Run Log` with the one `run_log` row.
     If a tab has no data rows yet (row 2 blank), `writeCells` at `A2` instead.
   - Never change existing rows: Status and My Notes are the user's. The
     exceptions are step 0b, which marks roles still New after 72 hours Ignored,
     and the Roles Archive step below, which moves old Ignored, Passed, Rejected
     and Closed rows whole to the Roles Archive tab.
   - Companies tab: `record` wrote `out/companies_writeback.json` (none when
     there is nothing to change). First `readCells` each cell in its `verify`
     list; if any differs from the value given, the tab was re-sorted: skip the
     writeback and say so. Otherwise send each list in `updates` as one
     `applyEdits` edits list, in order, each on the revision the last returned.
     Then run `python -m jobfinder companies written`.
   - Roles Archive (see `jobfinder/archive.py`): `python -m jobfinder archive
     check`. On SKIP go on. On READ, `readCells` Roles `A2:A<last>` and
     `V2:V<last>` (last row of this step's readSheets `filledRange`, after the
     rows you inserted; parts of 2,000 rows if larger), save them as a JSON list
     to `out/archive_cells.json`, then `python -m jobfinder archive plan`. If it
     wrote `out/archive_plan.json`, `readCells` each `verify` cell; if any differs,
     skip and say so. Otherwise, if readSheets lists no `Roles Archive` tab, send
     `setup_if_missing` as one `applyEdits`; then `edits` as one `applyEdits`
     (it copies each row whole and then deletes it from Roles, so both happen or
     neither), then `python -m jobfinder archive written`. Report what plan printed.
   - Last, `python -m jobfinder companies revision --before <revision from this
     step's readSheets> --after <revision your last update returned> --updates
     <number of applyEdits you sent this run>`, so the next run can skip reading
     the Companies tab when nobody edits the Sheet. Commit and push `data/` again
     (`Companies tab synced`). Runs write only Last Searched (refreshed when a week
     old or when the company is failing),
     Readable, Run Note, ATS and Board or Host for rows they looked up, and
     uncheck Searched only for a company that failed 5 searches in a row or
     added no new role in `[companies] idle_days` (180) days.
     Company, Curated Filter, Notes and Favorite are never written on existing rows,
     except what the user queued on the evaluate page: Favorite and Searched for a
     star, pause or resume, and deleting the row for a remove (last, bottom up).
   If the Sheet cannot be reached, say so in the report; the CSVs in `data/`
   remain the record and the next run's rows still sync. Skip this step when
   `[tracker]` has no sheet_id.

If `evaluator.mode = "api"`, run `python -m jobfinder run` instead; it does all of the above
without you scoring. It needs ANTHROPIC_API_KEY.

## Evaluating a pasted posting
Use the same rubric and profile (`python -m jobfinder context`), and reply in the chat
format the rubric describes.

## Hard rules
- Never invent experience, metrics, tools, certifications, or compliance frameworks.
  Only the active profile folder is evidence. `overrides.md` beats everything else.
- Never edit the Status or My Notes columns in `data/roles.csv`; they belong to the user.
- Pages (the dashboard, the evaluate page) can read the tracker Sheet but never
  write it: the platform refuses. Anything a page changes in the Sheet goes
  through the inbox queue to the next run.
- The Sheet's Companies tab decides which companies are searched; companies.toml
  keeps their technical settings. When adding companies, add them to
  companies.toml; the next run appends their rows to the tab.
- Runs never tailor resumes, apply to jobs, or contact anyone. The Evaluate a
  Posting page tailors a resume or writes a cover letter only when the user
  clicks for one role: resume edits come back as Word tracked changes to a copy
  of the base .docx (Word .docx only, never PDF), the letter is a new .docx in
  the base's package, and the base is never changed.
- After changing code or a page, run `python -m unittest` and fix what fails before
  committing. Tests run a temporary copy with fictional data and never touch `data/`.
- Profile files hold personal data. Do not copy them anywhere outside this repo.
- Writing style for anything user facing: follow the profile's writing rules
  (see the profile's notes).

## Layout
- `jobfinder/`: Python package, standard library only (API mode adds `anthropic`)
- `evaluator/`: `rubric.md` and `schema.json`, shared by every evaluation path
  (after changing them, run `python scripts/build_evaluate.py` and republish the
  Evaluate a Posting page, which carries its own copy)
- `profiles/<name>/` is also the Evaluate a Posting page's profile: after changing
  a profile file, upload the same text on the page so the page and the runs
  score alike.
- `profiles/<name>/`: everything specific to one job seeker; `_template/` for new users
- `config/settings.toml`: active profile and evaluator mode switch
- `data/`: tracker CSVs written by runs
- `tests/`: the automated tests (`python -m unittest`); `tests/pages.py` runs both pages headless
