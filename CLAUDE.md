# Job Finder: instructions for Claude sessions

This repo finds job postings from public ATS feeds, filters them, and scores
them against a candidate profile. You (Claude) are the evaluator when
`config/settings.toml` has `evaluator.mode = "plan"`.

## Scheduled search run (plan mode)
Lock first: one search at a time (see `jobfinder/lock.py`). Right after checking
out main, `python -m jobfinder lock take --by "<slot, or Run now>"`. On TAKEN,
commit `data/search_lock.json` (`Search lock: <slot>`) and push at once; if the
push is refused, fetch main, check it out again and take again. On HELD, search
nothing: say a search is already running and stop. `python -m jobfinder lock
release` before the run's last commit (with other profiles in the search, the
last profile's); if the run fails, release and push before stopping. One lock
covers the whole search. A lock older than 90 minutes is treated as left by a
run that stopped.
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
   names what to read: Status (column A) of the newest rows only (roles found
   in the last 10 days), and Dedup Keys (V) too only while no row order is
   saved: `readCells` on `Roles` for each. Save all results, exactly as returned, as a JSON list to
   `out/roles_status_cells.json`, then `python -m jobfinder statuses pull`.
   If pull exits 2, it names the Dedup Key ranges it needs (rows whose Status
   changed, rows due to be marked Ignored, three sample rows, or every key once
   if the tab was sorted): `readCells` each, add the results to that JSON list,
   keeping the reads already there, and run pull again. A result too large to
   show is saved by Claude Code to a file it names: put `{"saved": "<that
   path>"}` in the list in its place. Never rebuild a read from `data/` files.
   Roles marked Applying, Applied, Interviewing, Offer, Rejected or Passed join
   the application history. If pull wrote `out/status_writeback.json` (roles
   still New 72 hours after they were found), first `readCells` each cell in
   its `verify` list; if any differs, skip the writeback and say so. Otherwise
   send its `edits` as one `applyEdits` now, before step 7 inserts rows, then
   `python -m jobfinder statuses written --before <revision you sent on>
   --after <revision it returned>` (step 7's readSheets comes after it, so
   step 7 does not count it). Report what pull printed. If the Sheet cannot be reached, or `[tracker]` has no sheet_id,
   skip this step: the last statuses in `data/sheet_status.json` stand.
0c. The Job Search Workbench's queue (see `jobfinder/inbox.py`). With the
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
   A search task the workbench made (its search times, or Run now) carries the
   queues at the end of its own prompt: write everything from
   `<<<JOBFINDER_PROFILES` (or the first `<<<JOBFINDER_INBOX` in older prompts)
   to the end, exactly as it is, to `out/inbox.txt`, run `python -m jobfinder
   profiles scheduled`, then `inbox`, with no Claude Code Remote call, since in
   such a task every one waits for the owner's approval. `inbox` reads the main
   block only; `--profile NAME inbox` reads that profile's block.
1. `python -m jobfinder fetch` (add `--lookback-hours N` only if asked; a Run now
   search adds `--slot "Run now"`, so Run Slot reads `Run now 18:12`).
   It can take 10 to 15 minutes. Run it in the background with a tool timeout
   of at least 60 minutes; a 10 minute timeout kills it before it writes output.
   Do not end your turn while it runs: in a scheduled run, ending the turn ends
   the run and the fetch with it. Wait in the same turn with Bash in the
   foreground (timeout 600000), repeated until the fetch has exited:
   `for i in $(seq 18); do pgrep -f "jobfinder fetch" >/dev/null || break; sleep 30; done; pgrep -f "jobfinder fetch" >/dev/null && echo running || echo done`.
   Then go straight on.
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
   - `readSheets` for the revision. `record` left out every role the tracker
     already holds, so insert all of `out/sheet_rows.json` `roles`; no Dedup Key
     read here.
   - One `applyEdits`: if roles remain, `insertRows` on `Roles` beside row 2,
     side `above`, count N, then `writeCells` at `A2` with those rows exactly as
     given (inserting beside row 2 gives them the Status and Recommendation
     dropdowns). Each role row runs A to W: W is the posting's text (blank for
     Skip roles), which the
     workbench reads to tailor a tracked role without a paste (the archive
     copies A to V, so the text leaves with the row). Then the same for
     `Run Log` with the one `run_log` row.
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
     check`. On SKIP go on. On READ, `readCells` each range it names (usually
     the bottom of Roles, from the first row old enough to move; a result too
     large to show is saved to a file: put `{"saved": "<that path>"}` in its
     place), save them as a JSON list
     to `out/archive_cells.json`, then `python -m jobfinder archive plan`. If plan
     exits 2 (the tab was sorted), read every row as it names and run plan again. If it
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

## Adding a profile
Another job seeker, kept apart from the main profile (see `jobfinder/config.py`
and `jobfinder/profiles.py`).
1. `python -m jobfinder profiles add <name>`, with `--one-time --local` for a
   one time scan (documents stay on this PC, out of git).
2. Save their documents into `profiles/<name>/` under the template's file names
   (resume.md at least). Fill `[private] markers` in its `settings.toml` with
   their full name, phone and city: the public export refuses to run without them.
3. Rewrite the draft `filters.toml` from their resume and show it to the user.
   Scan nothing before their yes.
4. Make their tracker Sheet (tabs Roles and Run Log with the main tracker's
   header rows) and put its ids in `[tracker]` of their `settings.toml`.
5. First scan: `python -m jobfinder --profile <name> fetch` (the last 7 days),
   then `context`, `batch 0`, scoring, `merge` and `record`, each with
   `--profile <name>` first, and sync their Sheet as step 7 does, skipping every
   Workday step, and every Companies tab step unless it has its own company list.
6. `profiles disable`, `enable` and `remove --yes` (with the user's yes) manage it later.
   `profiles registry` prints the workbench's profile list for its db `private/profiles`.

## Other profiles in a search
A search task's prompt ends with a `<<<JOBFINDER_PROFILES` block: `main` (true
or false) and the profiles to search. No block means the main profile only.
`python -m jobfinder profiles scheduled` prints what to search and skips, with
a reason, any profile that is missing, a one time scan, disabled or without a
tracker `sheet_id`, and takes at most 5 besides the main one, in the order
given. Search strictly one after another: the main profile first (its fetch
writes `out/feeds.json`), then each profile's whole sequence, fetch through
Sheet sync, before the next starts; never two fetches at once. Main true: the
main profile's steps 0 to 7; main false: skip them. Then each listed profile in order: steps 0 to 7 with `--profile NAME`
right after `jobfinder`, against its own Sheet (`[tracker]` in its
`settings.toml`), its Companies tab steps only with its own company list, no
Workday or lock commands. Its fetch reuses the postings the main fetch read in
the last few hours (`out/feeds.json`) where they cover its terms; its lookback
windows, filters, scoring and caps stay its own. Workday is off for a new
profile (`[search] workday = false` in its settings.toml, written by `profiles
add`): set its `workday_terms` in filters.toml `[search]`, then `workday = true`.
With `workday_source = "cache"` it reads the cache of the main profile's title
matches, so only roles matching both profiles' titles are found. Commit messages name the profile (`Run
<date> <slot>, profile NAME: added N roles`), and the report has one section
per profile. `lock release` once, before the run's last commit.

## A profile's company list
`company_list` in a profile's `settings.toml` is `"main"` (the main Companies
tab, read only) or `"own"`: a Companies tab in its own tracker Sheet that works
exactly like the main one, with its records in `data/profiles/NAME/` and the
main profile's lookups read too. `python -m jobfinder profiles companies NAME
own` starts it as a copy of the main list and prints the Sheet steps;
`profiles companies NAME main` goes back.

## Sharing a profile's tracker
Share the profile's tracker Sheet from its Share dialog, with people outside
the organization only where the dialog offers that; otherwise download it as
.xlsx or CSV. Their Status and My Notes edits reach the next run through step
0b for that profile, kept in `data/profiles/NAME/` apart from the main profile's.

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
  companies.toml; the next run appends their rows to the tab (and to the tab of
  each profile with its own company list).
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
  Job Search Workbench, which carries its own copy)
- `profiles/<name>/` is also the Job Search Workbench's profile: after changing
  a profile file, upload the same text on the page so the page and the runs
  score alike.
- `profiles/<name>/`: everything specific to one job seeker; `_template/` for new users
- `config/settings.toml`: active profile and evaluator mode switch
- Other profiles: `python -m jobfinder --profile <name> ...` (the flag before the
  command) uses `data/profiles/<name>/` and `out/profiles/<name>/` and its own
  tracker; the main profile is `active_profile` and uses `data/` and `out/`.
- `config/search_run.md` (private repo only): the procedure the cloud search tasks
  follow; the scheduled task and the workbench's Run now task point to it.
- `data/`: tracker CSVs written by runs
- `tests/`: the automated tests (`python -m unittest`); `tests/pages.py` runs both pages headless
