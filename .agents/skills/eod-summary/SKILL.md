---
name: eod-summary
description: >
  Generate a plain-text End of Day (EOD) work summary for AutoPulse from today's
  git commits. Use when the user invokes /eod-summary or asks for an end-of-day
  work report.
---

# EOD Summary

Generate a clean, professional, plain-text End of Day summary based on today's git commits.

## Step 1: Ask Before Writing

Every time the user asks to generate the summary, ALWAYS ask for their **Plan for Tomorrow** first (unless they already gave it in the same message). You may also confirm **Hours spent** and **Blockers** (defaulting to `No blocker.` if none).

## Step 2: Gather Today's Commits

Run `git log` for today's commits (across the current branch and any commits made today, e.g. `git log --since="00:00:00" --no-merges --pretty=format:"%h %s"` and `--stat` if needed) so every bullet reflects real work done today.

## Step 3: Formatting Rules (Strict)

1. Output **plain text only** (inside a plain text block or direct plain text).
2. **Do NOT use bold, italics, markdown headings (`#`), or asterisks (`*`) anywhere in the report.**
3. Use `•` for bullet points, with **one bullet point per line**.
4. Keep each bullet point small, concise, and professional. **Never combine bullet points into a paragraph.**
5. **Avoid heavy technical terms or jargon** inside the bullet points; describe what was achieved in clear, everyday language.
6. Set `Date:` to today's actual date (e.g., `December 2, 2026`).

## Output Template

```text
End of day summary
Date: <Month Day, Year>

Today’s work: AutoPulse

• <Concise plain-language summary of commit/change 1.>
• <Concise plain-language summary of commit/change 2.>

Plan for Tomorrow

• <Item 1 from user's plan for tomorrow.>
• <Item 2 from user's plan for tomorrow.>

Blockers

• <User's blocker, or "No blocker.">

Hours spent

• <4 hours.>
```
