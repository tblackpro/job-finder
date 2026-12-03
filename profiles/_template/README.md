# New profile template

Copy this folder to `profiles/<your-name>/`, fill in each file, then set
`active_profile = "<your-name>"` in `config/settings.toml`.

| File | What goes in it |
|---|---|
| `profile.md` | Confirmed experience and rules: what you have done, what you have not, compliance frameworks, tools, and anything the evaluator must never claim. Be specific; the evaluator cites only what is here. |
| `resume.md` | Your base resume as plain text. Leave out phone and email. |
| `evaluation_notes.md` | Your filters in words, your strongest anchors, recurring gaps, and any rules (companies to avoid, referral limits). |
| `overrides.md` | Newest decisions. Wins over every other file. |
| `filters.toml` | Numeric thresholds and title terms. Copy from `profiles/example/filters.toml` and edit. |
| `companies.toml` | Companies to search and their ATS details. |
| `history.csv` | Roles already applied to or evaluated (`company,title,status,date,score,notes`). |

Keep everything about one person in their folder. Nothing in `jobfinder/` or
`evaluator/` should mention a specific person.
