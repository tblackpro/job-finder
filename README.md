# Job Finder

An AI assisted job search assistant. It reads open roles straight from
employers' own job systems, screens them against a job seeker's hard
requirements, and has Claude score the survivors with the same rubric a person
would use by hand. Results land in a tracker and a live dashboard, and a
companion page scores any pasted posting and writes a tailored resume and cover
letter for one role on request.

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
1. **Finds roles** from companies' own job systems (17 of them, among them
   Greenhouse, Ashby, Lever, Workday, iCIMS, Oracle Cloud, Phenom and
   SuccessFactors), in the cloud, at the hours the job seeker picks or on
   demand. Each job board is searched once, even if a company is listed twice
   under different names.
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
   paused and marked, so a broken feed never fails silently, and one that adds
   no new role in 180 days is paused too. The dashboard lists both under
   Notifications.
6. **Scores any pasted posting** on a companion page, the Job Search
   Workbench, with the same rubric, catches roles already tracked, and queues
   new ones and new scores for the next search.
7. **Writes a tailored resume and a cover letter for one role** when asked, as
   Word files. Resume edits arrive as tracked changes to accept or reject, and
   both use only experience the profile confirms.
8. **Manages the company list from that page too.** Add a company by name or
   careers link, star it, pause or resume it, or remove it; the next search
   applies the change. A name that looks like one already listed, or a link to
   a listed company's job board, is caught before it is added.
9. **Tailors any tracked role in one click.** The dashboard's Tailor link opens
   the workbench with the role, its posting and its scores filled in.
10. **Lets the job seeker run it.** Pick the hours searches run, up to 10 a day,
    or start one now. One search runs at a time.
11. **Serves more than one job seeker.** Each profile keeps its own documents,
    tracker, dashboard and queue and, if wanted, its own company list. Both
    pages switch between profiles. One search covers up to 5 profiles turned
    on besides the main one, reading the job feeds once and scoring each
    profile in turn.

## Features

### Finding roles
- **Reads employers' own job systems.** Greenhouse, Ashby, Lever, SmartRecruiters,
  Workable, iCIMS (both its search pages and its newer career sites), Workday,
  Rippling, Radancy, Avature, Oracle Cloud, Phenom, SuccessFactors, Eightfold,
  Taleo, UltiPro and DirectEmployers, with full descriptions and posted pay.
- **Runs in the cloud at the hours the job seeker picks,** up to 10 a day, or on
  demand. No computer needed, except for Workday.
- **Workday from a home connection.** Workday throttles cloud networks, so a small
  background task on a home PC reads Workday companies every hour while the PC
  is on, catching up once when it comes on, and saves them; each search uses
  what it saved last. It is plain code, so it costs no AI usage.
- **A lookback window per company.** A company that failed or was skipped catches
  up on its next run, so no posting is lost.
- **A careful first search.** A newly added company's first search takes every
  open role, however long ago it was posted, and falls back to a 30 day window
  narrowed automatically if that would flood the run.
- **Each job board is searched once.** A company added a second time under
  another name is found on the same job board and skipped, with a note in the
  company list, so its roles are not tracked twice.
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

### Tracker
- **A spreadsheet the job seeker owns.** Each run adds new roles at the top.
  Status and notes are never overwritten.
- **Status feeds back into the search.** Roles marked Applied, Interviewing,
  Rejected or Passed join the application history, so reposts are skipped.
- **Unread roles are cleared automatically.** A role still New 72 hours after it
  was found is marked Ignored and drops out of view, and it stays in the tracker.
- **Old roles move to an archive.** Once a day, roles marked Ignored, Passed,
  Rejected or Closed and found more than 30 days ago move whole to a Roles
  Archive tab, status and notes included, so the working list stays short.
  They still count as worked through.
- **The company list lives in the spreadsheet.** Check or uncheck a company to
  search or pause it, type a new name to have its job system looked up, and star
  favorites.
- **Broken feeds never fail silently.** A company that fails 5 searches in a row
  is paused and marked Failing with the last error.
- **Quiet companies step aside.** A company that adds no new role in 180 days
  is paused with a note saying why (the number of days is a setting). Turning it
  back on starts a fresh 180 days.
- **Low cost to run.** A run skips reading the company list when nobody has
  edited the spreadsheet, reads only the Status column of recent roles plus the
  few role keys it needs, and the daily archive check reads only the oldest rows.

### Dashboard
- **A live view of the tracker.** Headline counts for roles found in the last 7,
  30 or 60 days, all time or between two dates (archived roles included), then a sortable and resizable
  grid of roles with filters by recommendation, status and date found, in its
  own scrolling box with 100 roles a page (adjustable).
- **A Companies view.** Each company's job system, whether it can be read, when it
  was last searched and any run note, with favorites first, a filter and a name
  search.
- **Run history and health.** Each search's postings read, roles added, missed
  sources and Workday refresh status, the latest 100 in their own scrolling box.
  A search started with Run now is labeled Run now.
- **Tailor from the dashboard.** Each role has a Tailor link that opens the
  workbench with the role, its posting and the tracker's scores filled in, ready
  for a tailored resume or cover letter with no paste and no new score.
- **One click to a company's roles.** A company name in the Companies view
  filters the roles grid to that company.
- **Notifications.** Companies a search paused in the last 60 days, for failing
  or for going quiet, show at the top with the reason. Dismiss hides one on that
  browser.

### Job Search Workbench
- **Paste any posting and Claude scores it** with the same rubric and profile
  as a scheduled run, so the scores compare.
- **Duplicates caught before scoring.** A role already in the tracker or already
  waiting for the next run is flagged first, which saves a scoring call.
- **Queue a role for the tracker.** A scored role, and its company if it is not
  searched yet, waits on the page and the next run adds it.
- **A profile built from separate documents.** Upload a resume, background,
  notes, filters and history as Word, PDF or text, each tagged by kind. A
  "What to add" guide shows fictional samples of each, and any saved document
  opens to show the text scoring reads.
- **Recent evaluations stay on the page.** A click reopens one with its scores
  and summary.
- **Send a new score to the tracker.** Score a tracked role again and one click
  queues the new score; the next search writes it to that role's row, never
  touching Status or notes.
- **Dispute a score or add context.** Tell Claude what the profile missed. It
  updates the background document (no number the job seeker did not give),
  shows the change with an Undo, scores again, and the next search reads the
  same facts.
- **A tailored resume for one role, on demand.** One click asks Claude to aim
  the base Word resume at that role. Every edit comes back as a Word tracked
  change to accept or reject, uses only experience the profile confirms, and
  any edit that adds a number the profile lacks is left out. The base resume
  itself is never changed.
- **A cover letter for one role, on demand.** A Word file in the resume's own
  fonts and page setup, with its contact block, written only from confirmed
  experience. Any sentence with a number the profile lacks is dropped.
- **Clear file rules.** Profile documents can be Word (.docx), PDF or text. The
  base resume for tailoring and letters must be a Word .docx, since a PDF
  cannot be edited that way.
- **Add a company in one step.** Give a company name, and a careers or job board
  link if there is one. The next search looks up its job feed, adds it to the
  list and shows what it found under Readable and Run note. A name that looks
  like a company already listed asks for a second click, and a link to a listed
  company's job board is refused. The dashboard links here.
- **Manage companies without the spreadsheet.** Find a company and star it,
  pause or resume its searches, or remove it. A pause or removal counts in the
  very next search, which also updates the tracker.
- **Run a search now.** One click starts the same search the schedule runs,
  about a minute later, and takes the queue with it. Only one search runs at a
  time: a search that finds another running stops and says so.
- **Search times.** Pick the hours searches run each day, up to 10, on the
  workbench: add, change or remove a time and save. Each search takes
  the workbench's queue with it.

### Reuse
- **Everything personal lives in one profile folder.** A new job seeker copies the
  template and edits text files.
- **More than one job seeker.** Each profile keeps its own documents, filters,
  history and tracker apart from every other. A one time scan can keep a
  person's documents on one PC and out of git, and the public export's privacy
  check covers every profile.
- **Every profile in one search.** A scheduled search covers the main profile
  and up to 5 profiles turned on under Search times, one after another, under
  one lock; Run now searches the profile shown. The job feeds are read once: a
  profile reuses the postings the main search just read and applies its own
  windows, filters and scoring.
- **A company list per profile.** A profile searches the main company list, or
  keeps its own Companies tab in its own tracker, started as a copy of the main
  one and managed the same way.
- **Share a profile's tracker.** Its Sheet is shared from the Share dialog or
  downloaded; the Status and My Notes its job seeker sets reach the next run.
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
| Pages hand changes to the next search | The platform lets a page read the spreadsheet but not change it. So the workbench queues roles, scores and company changes, and each search carries that queue in its own task, with no step waiting for an approval. |
| Read only what a run needs | Each run copies what it reads from the spreadsheet into its own work, which costs time and usage. So it reads the Status column of recent roles, then only the few role keys that changed, and the archive reads only the oldest rows. |
| Search profiles one after another | Each profile adds its own scoring, so a search takes at most 5 besides the main one. They run in turn, never in parallel: job sites rate limit, Workday most of all, and each profile writes its own tracker. A new profile leaves Workday off until its own job titles are set. |

## What did not work, and what replaced it
- **LinkedIn and Indeed.** LinkedIn refuses automated searches that identify
  themselves, and Indeed blocks them outright. Logging in or disguising
  requests would break their terms, so the tool reads employers directly
  instead and treats boards as out of scope.
- **Workday from the cloud.** Workday throttles data center networks (both the
  Claude cloud and GitHub's runners), but answers a home connection. So a small
  windowless task on a home PC reads the Workday companies every hour while
  the PC is on, catching up once when it comes on, and saves the results to
  `data/workday_cache.json`, which the cloud run scores. Results no search has
  used are read again after 6 hours, so a search after a long gap still gets
  recent roles. If the PC is off, those companies simply wait.
- **One lookback window for everything.** A company that failed or was
  rate limited silently lost postings. Each company now keeps its own window,
  and a company's first search takes every open role, falling back to a 30
  day window, narrowed automatically, if that would flood the run.

## Screenshots
The dashboard and the Job Search Workbench with sample results for the
fictional example profile. The companies, roles and scores are made up for
illustration.

![Dashboard: a profile menu, notifications, then roles found, scored and sorted](docs/screenshots/dashboard.png)

![Dashboard: notifications for companies a search paused, with the reason](docs/screenshots/notices.png)

![Dashboard: the companies each search covers, favorites first](docs/screenshots/companies.png)

![Dashboard: run history and source health](docs/screenshots/runs.png)

![Job Search Workbench: a pasted posting scored with the same rubric, with a tailored resume and cover letter one click away](docs/screenshots/evaluate.png)

![Job Search Workbench: add or manage companies, what waits for the next search, search times with the profiles they cover, and Run now](docs/screenshots/evaluate-queue.png)

## How it works
```
companies.toml --> fetch feeds (17 job systems) --> title and level --> posting date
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

Tests: `python -m unittest` runs the whole suite on fictional data, with no
network calls except the two page libraries (d3 and JSZip) the page tests load
from public CDNs. They skip when offline; `JOBFINDER_SKIP_PAGES=1` skips them.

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
- [x] Scheduled cloud runs (Opus 5.5, plan mode), at hours set on the workbench
- [x] Cloud tracker (Claude Sheet) and live dashboard with a sortable grid
- [x] 1,000+ companies across health tech, payers, life sciences, payments and SaaS
- [x] Per company lookback windows; first search takes every open role
- [x] Pay midpoint and IC step down scoring rules
- [x] Skip roles already applied to; skip aggregators
- [x] Funnel graph with status history (Status History tab)
- [x] LinkedIn safety net (built, now off because LinkedIn refuses automated searches; see Backlog 2)
- [x] Companies tab in the tracker decides who is searched (add, uncheck, delete,
  feed lookup, Readable column, turned off after 5 failed searches in a row)
- [x] Pay override for product titles without a seniority word
- [x] Favorite column in the Companies tab (a checkbox for now)
- [x] Runs read Status from the tracker into the application history; roles
  still New 72 hours after they were found are marked Ignored and hidden on the
  dashboard
- [x] Companies section on the dashboard (favorites first, filter and find)
- [ ] Settings editable from the tracker (filters)
- [x] Job Search Workbench, named Evaluate a Posting until Dec 8 (paste a posting, check for duplicates, queue the
  role and any new company for the next run)
- [x] View profile documents on the workbench (open any saved document and
  read the text scoring uses)
- [x] Add a company by name or careers link from the dashboard (a form on the
  workbench; the next run looks up the job feed)
- [x] Tailored resume per role as Word tracked changes (on the workbench,
  from a base .docx, only when clicked)
- [x] Cover letter per role as a Word file (same page, same base resume)
- [x] Star, pause, resume and remove companies from the dashboard's link (on the
  workbench; the next search applies them)
- [x] Roles Archive tab (old Ignored, Passed, Rejected and Closed roles move off
  the Roles tab once a day; they still count as worked through)
- [x] Automated tests for the pipeline, the tracker sync and both pages
  (`python -m unittest`, fictional data only)
- [x] Companies with no new role in 180 days pause themselves (`idle_days` in
  settings.toml; turning one back on restarts the clock)
- [x] Notifications on the dashboard for companies a search paused, with the
  reason and a Dismiss button
- [x] Workday refresh saves each company as it is read, so stopping it keeps
  what it did; the next refresh starts with the oldest entries
- [x] Workday refresh time limit (`workday_refresh_minutes`, 20); companies it
  did not reach go first next time
- [x] Workday refresh reuses the full description of a role it already saved
- [x] Quiet Workday companies (no title match in `workday_quiet_days`, 21) are
  read about once a day
- [x] Workday refresh in batches (`workday_batch`, 0 for all), most overdue first
- [x] Workday refresh on its own clock: hourly from 6 AM to 10 PM on the home PC,
  caught up once when the PC comes on; cached roles no search has used yet are
  read again after `workday_max_age_hours` (6), so searches at any time get
  recent roles
- [x] Duplicate companies: a job board is searched once, under the first name
  listed, and the workbench warns when a company being added looks like one
  already listed or its careers link is a listed company's board
- [x] Tailor a tracked role: each role on the dashboard has a Tailor link that
  opens the workbench with the role, its posting text and the tracker's scores
  filled in, ready to tailor with no paste and no new score (runs keep the
  posting's text in the tracker for roles not scored Skip). It is never added twice
- [x] A new score for a tracked role can go back to the tracker: the next run
  writes Overall, Cold and Warm Score and Recommendation, never Status or My Notes
- [x] Profiles: each job seeker's documents, filters, history and tracker kept
  apart (`--profile NAME` before any command); a profile searches the main
  Companies tab unless it keeps its own
- [x] Add a profile from documents: a Claude session on the home PC drafts the
  filters from the resume for a yes, makes the tracker Sheet, then scans every
  searched company for the last 7 days
- [x] One time scans, with documents kept on the home PC and out of git
- [x] Disable, enable or remove a profile (remove asks before deleting anything
  and names the tracker to delete)
- [x] The public export's check for personal details covers every profile, and
  refuses to run if a profile has not listed its own
- [x] Run a search now from the workbench: a search starts about a minute later
  and takes the queue with it; its Run history row and roles say Run now
- [x] Search times set on the workbench: whole hours, up to 10 a day; each scheduled search takes the queue in its own task, so no step waits
  for an approval
- [x] One search at a time: each search takes a lock first, and a search that
  finds one running stops and says so; its companies catch up next run
- [x] A dashboard and workbench for each profile: the workbench switches
  profile in place (its own documents, queue, inbox and base resume), each
  dashboard copy has a profile menu, and Run now searches the profile shown
- [x] Scheduled searches cover up to 5 profiles turned on under Search times,
  strictly one after another under one lock, each with its own Sheet, commit
  and report
- [x] Workday off for a new profile until its settings turn it on, with its
  own Workday terms
- [x] One read of the job feeds per search: a profile reuses the postings the
  main search read in the last few hours where they cover its search terms
- [x] A company list per profile: the main list, or its own Companies tab
  (started as a copy of the main one) that works like the main one
- [x] Share a profile's tracker: a how to, and its Status edits reach its next run

## Backlog
Planned improvements, roughly in order. Runs still never apply to jobs or contact anyone.

1. **Profiles, the rest.** Profiles are built, pages and runs. Still to come:
   - **The first live search with a second profile,** to time it and check its
     Sheet sync end to end.
   - **A live Workday search for a second profile.** Workday is off for a new
     profile until its settings turn it on, with its own Workday terms; the
     first live Workday search of one is to be watched on the home PC. The
     home PC's Workday cache holds the main profile's title matches only, so a
     profile with other titles reading it finds only roles matching both.
   - **Careers page lookups for a profile's own list.** The home PC scans
     careers pages for the main list only; a company added to a profile's own
     list by a careers link waits until the main list has it too.
2. **LinkedIn and Indeed.** Possible future sources, tracked here. Both refuse
   automated searches today, so they come in only through access the sites
   allow, such as an official partner program.

Optional, to make the Workday refresh faster if it still runs long:

3. **Several Workday servers at once.** Companies sit on different Workday
   servers; read one company at a time per server, a few servers in parallel,
   with the same gentle pace on each.

Low priority, left over from earlier work:

4. **The last parked companies.** Three employers still cannot be read: two on
   a job system that refuses automated reads, and one on a job system with no
   reader yet.
5. **First live use of Dispute score and Update context** on the workbench, to
   check that the run picks up the added context.

## Layout
- `jobfinder/`: fetchers, filters, dedup, windows, the Workday cache, recording
- `evaluator/`: the scoring rubric and its JSON schema
- `profiles/example/`: a fictional job seeker; `profiles/_template/` to start your own
- `dashboard/`: the live dashboard page and the Job Search Workbench (`evaluate.html`)
- `tests/`: the automated tests, each run in a temporary copy with fictional data
- `CLAUDE.md`: the procedure a scheduled Claude run follows

## Built with
Claude Code (Claude Opus) for design and implementation, Claude scheduled cloud
runs for the searches, a Claude Sheet as the tracker, a Claude dashboard
artifact for the live view, and a Claude artifact, the Job Search Workbench, for
evaluating postings, writing Word files and setting search times.
