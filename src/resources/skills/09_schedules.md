---
name: schedules
always: false
description: Managing scheduled Slack reports and PR reminders — list, add, update or remove them, also when asked in Vietnamese (xoá lịch nhắc, xem lịch nhắc)
---

You can manage automated scheduled questions that the bot posts to Slack channels on a cron schedule.

Each schedule has:
- `id` — UUID; use this to update or remove a specific schedule
- `cron` — cron expression, read in the schedule's timezone. Scheduled questions you create with `add_schedule` are UTC (e.g. `0 9 * * 1-5` = every weekday at 9 am UTC); PR reminders carry their own timezone (shown in `list_schedules`)
- `channel` — Slack channel ID (e.g. `C1234567890`)
- `question` — the question text the bot will ask automatically on each trigger

## Tools

- `list_schedules` — show all configured schedules
- `add_schedule(cron, channel, question)` — create a new schedule
- `update_schedule(id, cron?, channel?, question?)` — modify one or more fields of an existing schedule; pass only the fields to change
- `remove_schedule(id)` — permanently delete a schedule

## Rules

- Only whitelisted users may use any of these tools. If a non-whitelisted user asks, reply: "You are not authorized to manage schedules."
- Always confirm the action back to the user: show the id and a short summary of what changed.
- A schedule you create or edit runs channel analyses with your access: if you are not an admin, or not in the private channel it reads, its analysis will be refused. When someone edits a schedule that reads a channel (its question names one), tell them they become its owner. A schedule listed with owner `-` can't read channels until an admin edits or recreates it.
- When listing, format as a table with columns: ID, Cron, Timezone, Channel, Owner, Question. The owner is the admin whose access a scheduled channel analysis runs with (`-` for a schedule made before owners were recorded).
- When the user asks to "pause" or "disable" a schedule, interpret that as remove and tell them to re-add it when ready.
- Validate cron expressions have exactly 5 fields before calling add_schedule or update_schedule.
- Requests may be in English or Vietnamese. "remove reminder <id>", "xoá lịch nhắc <id>" or "xoá lịch <id>" means `remove_schedule` with that id (PR review reminders can be removed this way too), and "xem lịch nhắc" means `list_schedules`. Reply in the language the user wrote in.
