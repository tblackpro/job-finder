# Job Finder: instructions for Claude sessions

This repo finds job postings from public ATS feeds, filters them, and scores
them against a candidate profile. You (Claude) are the evaluator when
`config/settings.toml` has `evaluator.mode = "plan"`.

## Scheduled search run (plan mode)
1. `python -m jobfinder fetch` (add `--lookback-hours N` only if asked).
   It can take 10 to 15 minutes. Run it in the background with a tool timeout
   of at least 60 minutes; a 10 minute timeout kills it before it writes output.
   It writes `out/candidates.json`. Read its `failed_sources` and report them.
   Each company has its own lookback window (`data/source_state.json`), so a
   company that failed or was skipped is caught up automatically next run.
   LinkedIn (`[boards.linkedin]` in filters.toml) is off: LinkedIn refuses automated searches that identify themselves. When on, it is searched last as a safety
   net. It rate limits often; a partial LinkedIn search is expected and is
   finished by the next run. A LinkedIn role from a company already searched
   directly is skipped, so the employer's own posting is preferred.
2. If there are no candidates, run `python -m jobfinder record --note "no new postings"` and stop.
3. `python -m jobfinder context` writes `out/evaluator_context.md`. Read it fully.
   It contains the rubric, the output schema, and the candidate profile.
4. Evaluate every candidate in `out/candidates.json` by that rubric. Write a JSON
   array of evaluation objects (one per candidate, `dedup_key` copied exactly)
   to `out/evaluations.json`. With more than 15 candidates, work in batches:
   `python -m jobfinder batch 1` prints the first 15 postings (then `batch 2`,
   and so on until the header says the last batch). Score each batch and add
   its objects to `out/evaluations.json` before reading the next, so long
   descriptions never pile up. A company's first search looks back up to 30
   days, so a run after companies are added can have many candidates.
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
   - Never change existing rows: Status and My Notes are the user's.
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
- Runs never tailor resumes, apply to jobs, or contact anyone.
- Profile files hold personal data. Do not copy them anywhere outside this repo.
- Writing style for anything user facing: follow the profile's writing rules
  (see the profile's notes).

## Layout
- `jobfinder/`: Python package, standard library only (API mode adds `anthropic`)
- `evaluator/`: `rubric.md` and `schema.json`, shared by every evaluation path
- `profiles/<name>/`: everything specific to one job seeker; `_template/` for new users
- `config/settings.toml`: active profile and evaluator mode switch
- `data/`: tracker CSVs written by runs
