---
name: data-platform-repo
always: false
description: Use when you need to know which repository, base branch and files the data access approval changes; this skill holds the settings the bot's code reads, not instructions for the model.
---

# Data platform repository settings

The bot's approve and cancel steps for data access requests (`approve <id>`, `confirm cancel <id>`) and the reviewer notes on each request read the block below, on every use. Change a value here, merge, and the skills sync applies it: no deploy and no restart. If this skill is missing or a value is not usable, those steps refuse with a message and change nothing.

Keep this skill out of every bot's `settings.skills`: it is read by code, never sent to the model.

One `key: value` per line. A line starting with `#` is a comment. The owner (`100xteam-ai`) is not set here.

```config
# The repository the pull requests are opened on
repo: vireox-data-platform
# The branch each `govern/<ticket>` branch starts from and each pull request targets
base_branch: main
# The file with the row-filter rules (one entry is added or removed per request)
rules_path: core/platform/configs/prod/access_control/rules_v2.yaml
# The file with the audit snapshot of service principals
service_principals_path: core/platform/configs/prod/access_control/service_principals.yaml
```
