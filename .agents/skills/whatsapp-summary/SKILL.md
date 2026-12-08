---
name: whatsapp-summary
description: >
  Generate a short one-line WhatsApp work summary in the format
  "Project name | work done. Detailed EOD summary posted on Slack."
  Use when the user invokes /whatsapp-summary, says "whatsapp summary",
  "whatsapp update", "whatsapp eod", or asks for a short work update to send on
  WhatsApp, even if they do not name the project. Also use right after an
  /eod-summary when the user asks for the WhatsApp version.
---

# WhatsApp Summary

Write a one-line WhatsApp update of the user's work for the day. It is the short version of the EOD summary, which is posted on Slack separately.

## Step 1: Collect Input

Use what the user already gave in the message, or the work from an EOD summary written earlier in the same conversation. Ask only for what is missing, in one short message:

1. Project name (for example Auto Pulse, Lead Pilot). Skip if clear from the message or conversation.
2. What was done today. Skip if already given.

Never invent work the user did not mention.

## Step 2: Write the Line

Follow this format exactly:

<Project name> | <Work in concise format>. Detailed EOD summary posted on Slack.

Rules:

1. Project name comes first, then ` | ` (space, pipe, space), then the work.
2. The work is ONE sentence. Join items with commas and end with "and" before the last item.
3. Start each item with a base-form verb, matching this style: "Fix the post generation AI rate limiting error, enhance the quality of post generation, and work on the image generation pipeline."
4. Keep it short. Include only the main items (usually 3 or 4). Merge small items into one, for example reviewing and merging a teammate's code is one item.
5. Plain, everyday words. No heavy jargon, no filler.
6. End the line with exactly: Detailed EOD summary posted on Slack.
7. Plain text only. No bold, italics, bullets, headings, asterisks, or emojis. No em dashes.

## Output

Show only the line, inside a single plain text block so it is easy to copy. No extra commentary. If the user asks for changes, edit the same line and keep the format.

Example:

```text
Auto Pulse | Fix the backend issues, make the image generation feature live, review and merge Haris's code, and plan how image generation connects with the other features. Detailed EOD summary posted on Slack.
```