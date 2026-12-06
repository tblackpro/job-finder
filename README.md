# Job Finder

An AI assisted job search assistant. It reads open roles straight from
employers' own job systems, screens them against a job seeker's hard
requirements, and has Claude score the survivors with the same rubric a person
would use by hand. Results land in a tracker and a live dashboard.

I built it with Claude Code as a working tool for my own senior product search
and as a hands on product build. This public version runs on a fictional
example profile (`profiles/example/`); everything personal stays private.

## The problem
A senior product search means reading hundreds of postings to find the few
worth tailoring materials for. By hand that is hours a week, and the judgment
is inconsistent from one day to the next. My first automated attempt searched
job boards through a browser and kept breaking: sign in walls, rate limits,
and runs that failed whenever the computer went to sleep.

## Summary
1. **Finds roles** from companies' own job systems (Greenhouse, Ashby, Lever,
   SmartRecruiters, Workable, iCIMS, Workday, Rippling, Radancy and Avature),
   on a schedule several times a day, in the cloud.
2. **Screens them in code** for the clear cut rules: title and level, posting
   date, remote or commutable location, pay floor, roles already applied to,
   and job aggregators.
3. **Scores the rest with Claude** against the job seeker's confirmed
   experience: overall fit, odds of a cold application, odds with a referral,
   gaps sorted into three kinds, and a recommendation with a salary ask.
4. **Tracks everything** in a spreadsheet the job seeker owns (Status and
   notes are never overwritten) and a dashboard that reads it live.
5. **Takes its company list from that spreadsheet.** Check or uncheck a
   company to search it or pause it, type a new name to have its job system
   looked up, and star favorites. A company that fails 5 searches in a row is
   paused and marked, so a broken feed never fails silently.

## Features

### Finding roles
- **Reads employers' own job systems.** Greenhouse, Ashby, Lever, SmartRecruiters,
  Workable, iCIMS, Workday, Rippling, Radancy and Avature, with full descriptions
  and posted pay.
- **Runs on a schedule, several times a day, in the cloud.** No computer needed,
  except for Workday.
- **Workday from a home connection.** Workday throttles cloud networks, so a small
  background task on a home PC reads Workday companies before each cloud run.
- **A lookback window per company.** A company that failed or was skipped catches
  up on its next run, so no posting is lost.
- **A careful first search.** A newly added company looks back 30 days, narrowed
  automatically if that would flood the run.
- **Works within each site's limits.** Requests identify themselves honestly. A
  site that refuses automated access is left out, not worked around.

### Screening
- **Rules in code before any AI.** Title and level, posting date, remote or
  commutable location, pay floor, job aggregators, and roles already applied to.
- **Pay can prove seniority.** A title with no seniority word still passes when
  the posted pay midpoint clears the profile's floor.
- **Dedup across sources.** The same role seen in two places is scored once, and
  the employer's own posting is preferred.

### Scoring
- **Claude scores every role that passes, with one rubric.** Overall fit, odds of
  a cold application, odds with a referral, gaps sorted by kind, and a
  recommendation with a salary ask.
- **Only confirmed experience counts.** The evaluator never invents experience,
  metrics or frameworks, and lists anything unconfirmed as a gap.
- **Two evaluator modes behind one switch.** Plan mode scores inside a Claude
  session on an existing subscription. API mode runs fully unattended through
  the Claude API.
- **Paste a posting into Claude** and it is scored the same way as a scheduled
  run's roles.

### Tracker
- **A spreadsheet the job seeker owns.** Each run adds new roles at the top.
  Status and notes are never overwritten.
- **Status feeds back into the search.** Roles marked Applied, Interviewing,
  Rejected or Passed join the application history, so reposts are skipped.
- **Unread roles are cleared automatically.** A role still New 72 hours after it
  was found is marked Ignored and drops out of view, and it stays in the tracker.
- **The company list lives in the spreadsheet.** Check or uncheck a company to
  search or pause it, type a new name to have its job system looked up, and star
  favorites.
- **Broken feeds never fail silently.** A company that fails 5 searches in a row
  is paused and marked Failing with the last error.
- **Low cost to run.** A run skips reading the company list when nobody has
  edited the spreadsheet.

### Dashboard
- **A live view of the tracker.** Headline counts, then a sortable and resizable
  grid of roles with filters by recommendation and status.
- **A Companies view.** Each company's job system, whether it can be read, when it
  was last searched and any run note, with favorites first, a filter and a name
  search.
- **Run history and health.** Each search's postings read, roles added, missed
  sources and Workday refresh status.

### Reuse
- **Everything personal lives in one profile folder.** A new job seeker copies the
  template and edits text files.
- **A fictional example profile** ships with the public version, so the whole
  pipeline can be tried without personal data.

## Product decisions
| Decision | Why |
|---|---|
| Read employers' own job systems instead of scraping job boards | Structured feeds with full descriptions and real pay ranges, links to the employer's posting, and no blocking. Most board listings are copies of these postings anyway. |
| Work within each site's limits | Requests identify as this tool. When a site refuses automated access, the answer is a different source, not a disguise. |
| Filter in code first, then ask Claude | Code is free and predictable for clear rules. Model judgment is spent only on postings that could plausibly fit. |
| One rubric for every path | A posting pasted into chat and one found by a scheduled run get the same scoring, so scores are comparable over time. |
| Two evaluator modes behind one switch | `plan` scores inside a Claude session on an existing subscription at no extra cost. `api` calls the Claude API for fully unattended runs. Same prompt either way. |
| Everything personal lives in one profile folder | The engine is reusable. A new job seeker copies `profiles/_template/` and edits text files. |
| Judge pay at the midpoint, and treat individual contributor roles as a step down for a people leader | These two rules came from comparing early scores with my own hand evaluations. A range whose top clears the floor can still offer well under target. |
| Pay can prove seniority | A "Product Manager" title with no seniority word is often a senior role at a bigger company. A posted pay midpoint above the profile's floor lets it through; no posted pay means no proof. |
| The spreadsheet decides who is searched | The job seeker manages the list where they already work, without editing config files. Runs skip reading it when nobody has edited it, so the list costs nothing on most runs. |
| Only confirmed experience counts | The evaluator never invents experience, metrics or frameworks; anything unconfirmed is listed as a gap to close. |

## What did not work, and what replaced it
- **LinkedIn and Indeed.** LinkedIn refuses automated searches that identify
  themselves, and Indeed blocks them outright. Logging in or disguising
  requests would break their terms, so the tool reads employers directly
  instead and treats boards as out of scope.
- **Workday from the cloud.** Workday throttles data center networks (both the
  Claude cloud and GitHub's runners), but answers a home connection. So a small
  windowless task on a home PC reads the Workday companies before each cloud run
  and saves the results to `data/workday_cache.json`, which the cloud run
  scores. If the PC is asleep, those companies simply wait.
- **One lookback window for everything.** A company that failed or was
  rate limited silently lost postings. Each company now keeps its own window,
  and a company's first search looks back 30 days, narrowed automatically if
  it would flood the run.

## Screenshots
The dashboard with sample results for the fictional example profile. The
companies, roles and scores are made up for illustration.

![Dashboard: roles found, scored and sorted](docs/screenshots/dashboard.png)

![Dashboard: the companies each search covers, favorites first](docs/screenshots/companies.png)

![Dashboard: run history and source health](docs/screenshots/runs.png)

## How it works
```
companies.toml --> fetch feeds (6 job systems) --> title and level --> posting date
                                                                           |
tracker <-- record <-- Claude scores (rubric + profile) <-- dedup <-- location, pay, already applied
   |
dashboard (reads the tracker live)
```

## Run it
Python 3.11 or newer. The pipeline uses only the standard library.
```
python -m jobfinder fetch --lookback-hours 72   # find new postings for the example profile
python -m jobfinder context                     # the evaluator prompt (rubric + profile)
python -m jobfinder batch 1                     # candidates 15 at a time, for scoring in a Claude session
python -m jobfinder record                      # merge scores into data/roles.csv
python -m jobfinder run                         # everything, scoring through the Claude API
python -m jobfinder workday                     # refresh the Workday cache from a home connection
```
API mode needs `pip install -r requirements-api.txt` and an Anthropic API key.

To make it your own, copy `profiles/_template/` to `profiles/<you>/`, fill in
the files, list your companies, and set `active_profile` in
`config/settings.toml`.

For the cloud tracker, make a Claude Sheet with tabs Roles, Run Log and
Companies, put its id in `[tracker]`, and give Companies the headers Company,
Searched, ATS, Board or Host, Curated Filter, Last Searched, Notes, Readable,
Run Note and Favorite with one company in row 2. The next run adds the rest
of `companies.toml`. Without a Sheet, `data/roles.csv` is the tracker and
`companies.toml` alone decides who is searched.

## Status
- [x] ATS fetchers, filters, dedup, local tracker
- [x] Shared rubric and output schema; plan and API evaluator modes
- [x] Scheduled cloud runs (several a day, plan mode)
- [x] Cloud tracker (Claude Sheet) and live dashboard with a sortable grid
- [x] 950+ companies across health tech, payers, life sciences, payments and SaaS
- [x] Per company lookback windows; 30 day first search for new companies
- [x] Pay midpoint and IC step down scoring rules
- [x] Skip roles already applied to; skip aggregators
- [x] LinkedIn safety net (built, now off because LinkedIn refuses automated searches; see Backlog 8)
- [x] Companies tab in the tracker decides who is searched (add, uncheck, delete,
  feed lookup, Readable column, turned off after 5 failed searches in a row)
- [x] Pay override for product titles without a seniority word
- [x] Favorite column in the Companies tab (a checkbox for now)
- [x] Runs read Status from the tracker into the application history; roles
  still New 72 hours after they were found are marked Ignored and hidden on the
  dashboard
- [x] Companies section on the dashboard (favorites first, filter and find)
- [ ] Settings editable from the tracker (filters, run times)
- [ ] Paste a posting into the dashboard to evaluate it

## Backlog
Planned improvements, roughly in order. Runs still never apply to jobs or contact anyone.

1. **Add companies from the dashboard.** Look up a company by name or careers
   link, show the job feed found, and add it to the search list in one click.
2. **Manage companies from the dashboard.** Add, remove, star and turn companies
   on or off from the dashboard's Companies section, not only in the tracker.
3. **Several profiles in one install.** Define more than one job seeker against
   the same app, each with its own filters, companies and history, and show each
   profile's roles in its own tab.
4. **Tailored resume per job, on demand.** A download button on a role in the grid
   builds a resume for that job from the profile and the base resume, only when
   clicked.
   - Adjustments come back as Microsoft Word tracked changes, so every edit can be
     reviewed, accepted or rejected.
   - Needs a base resume in .doc or .docx to start, and lets that base be replaced
     with a newer version.
   - Uses only experience the profile confirms; nothing is invented.
5. **Job specific cover letter.** Built from the profile for one role, on demand.
   - Needs a base resume format to start from.
6. **Archive tab for old roles.** Move Ignored, Passed, Rejected and Closed roles
   older than a set age from Roles to a Roles Archive tab, so the working list
   stays short. Archived roles still count as worked through.
7. **Run times set by the job seeker.** Add, remove and change the times searches
   run, up to 10 a day.
8. **LinkedIn and Indeed.** Possible future sources, tracked here. Both refuse
   automated searches today, so they come in only through access the sites
   allow, such as an official partner program.

## Layout
- `jobfinder/`: fetchers, filters, dedup, windows, the Workday cache, recording
- `evaluator/`: the scoring rubric and its JSON schema
- `profiles/example/`: a fictional job seeker; `profiles/_template/` to start your own
- `dashboard/`: the live dashboard page
- `CLAUDE.md`: the procedure a scheduled Claude run follows

## Built with
Claude Code (Claude Opus) for design and implementation, Claude scheduled cloud
runs for the searches, a Claude Sheet as the tracker, and a Claude dashboard
artifact for the live view.
