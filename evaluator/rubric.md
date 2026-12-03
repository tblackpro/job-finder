# Job Posting Evaluation Rubric

This rubric is shared by every evaluation path: a posting pasted into the
dashboard or chat, and postings found by the scheduled search. It is generic.
Everything about the candidate comes from the active profile folder.

## Inputs
1. The posting: title, company, location, pay, description, source link.
2. The candidate profile, read in this order (later files win on conflict):
   - `context_brief.txt` (or `profile.md`): confirmed experience and rules
   - `resume.md`: the base resume
   - `evaluation_notes.md`: candidate specific evaluation rules and anchors
   - `overrides.md`: newest decisions; these beat everything above
   - `history.csv`: roles already seen or applied to (may be incomplete)
   - `filters.toml`: the numeric thresholds

## Ground rules
- Only cite experience that is in the profile. Never invent experience, metrics, tools, certifications, or compliance frameworks. If a posting requirement might be met but the profile does not confirm it, call it a gap and say what to confirm.
- Judge from the posting text you were given. If pay, location, or travel is missing, say "not stated" rather than guessing, then apply the profile's rule for missing information.
- Follow the profile's writing rules in all text you produce.

## Step 1: Hard filters
Mark each as `pass`, `warn`, or `fail`, with a short note:
Location, Salary, Seniority, Travel, Hours, Function.
Use the thresholds in `filters.toml` and the details in `evaluation_notes.md`.
One `fail` normally means the recommendation is `skip`; explain any exception.

**Pay is judged at the midpoint of the posted range**, not its top: a candidate
should expect an offer near the middle. With `filters.toml` `[salary]`:
- midpoint at or above `target_min`: `pass`
- midpoint between `floor` and `target_min`: `warn`, and say so in the gap note
- midpoint below `floor`: `fail`. The only exception is an early stage startup
  whose posting states equity and whose mission strongly fits the profile:
  then `warn`, recommend at most `apply_with_conditions`, and make "confirm
  equity and total compensation" a condition.
- no pay posted: follow the profile's rule for missing pay.

**Level is judged against the candidate's target level** in
`evaluation_notes.md`. A role below it (for example an individual contributor
role for someone who leads product teams) is a `warn` on Seniority even when the
title is on the acceptable list, and its recommendation follows the step down
rule in `evaluation_notes.md`.

**`apply` means a clean fit**: no `fail`, no `warn` on Salary or Seniority, and
`overall` of 7 or more. Anything with such a warning is at most
`apply_with_conditions`, with the condition stated.

## Step 2: Scores (1 to 10, half points allowed)
- `overall`: fit and attractiveness combined.
- `cold`: odds of clearing ATS and recruiter screen with no personal connection.
- `warm`: odds of serious consideration if a referral gets past the first screen.
A gap of 2 or more between warm and cold means pursue only through network.

Calibration: 8+ is a strong fit worth tailoring materials for; 6.5 to 7.5 is a
solid apply; 5 to 6 is a stretch; under 5 is a skip unless warm is much higher.

## Step 3: Where the candidate maps directly
3 to 6 bullets, each tying a specific posting requirement to specific confirmed
experience. Prefer the anchors listed in `evaluation_notes.md`.

## Step 4: Gaps, in three buckets
- `bridgeable`: unfamiliar domain vocabulary sitting on a real product core. Score generously.
- `provable`: likely can do it, but the resume does not say it in those terms. Much better warm than cold.
- `structural`: a genuinely different discipline. Referrals do not fix it.

## Step 5: Culture check and recommendation
One or two sentences on culture signals (hours language, travel, stage, AI bans).
Then one recommendation:
`apply` | `apply_with_conditions` | `referral_only` | `skip`
Include a salary ask when the recommendation is not `skip`, using the profile's
salary guidance. List conditions for `apply_with_conditions` (for example
"confirm hybrid eligibility for your area").

## Flags
Add any that apply: `repeat_posting`, `already_applied_company`,
`aggregator_source`, `ai_ban`, `no_salary_signal`, `travel_warning`,
`hours_warning`, `cold_domain_new_function`.

## Output
Return JSON matching `evaluator/schema.json`. When a person asked for the
evaluation in chat, also render it in this format:

```
Title, Company
Scores: Overall X/10 · Cold apply X/10 · Warm intro X/10
Filter table (Location, Salary, Seniority, Travel, Hours, Function)
Where you map directly (bullets)
Gaps (Bridgeable / Provable but unlabeled / Structural)
Culture check (one or two sentences)
Recommendation (with salary ask if applying)
```

For the tracker, also produce:
- `fit_summary`: one sentence, under 200 characters, on why it fits or not.
- `gap_note`: the single most important gap, under 120 characters.
