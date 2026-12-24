# /add-skill

Scaffold a new **agent** skill file in `src/resources/skills/` (not a Claude Code skill in `.claude/skills/`).

## Steps

1. List existing skills to find the next sequence number:
   ```bash
   ls src/resources/skills/
   ```

2. Create `src/resources/skills/NN_<name>.md` with this template:
   ```markdown
   ---
   name: <name>
   always: false
   description: Use when the user asks about <domain>.
   ---

   ## <Domain Name>

   <Describe the Databricks tables or views this skill covers, with SQL examples.>
   ```

3. Verify the frontmatter is valid YAML and `name` is unique across all skill files.

4. A bot uses a routed (`always: false`) skill only when its name is in the bot's `settings.skills` list in the Supabase `bots` table, and the list is a snapshot: **a new skill is in no bot's list until you add it**, and nothing reports a skill that is in none. After the skill is synced (step 5), add it to each bot that should use it:

   ```bash
   make bot-list                                             # the bots and what they list now
   make bot-skill-add BOT_ID=<bot-id> BOT_SKILLS=<skill-name>   # comma-separated for several skills
   ```

   It only appends, and refuses a skill that is not in the table or one that only the code reads. An `always: true` skill loads for every bot and needs no listing.

5. No image rebuild needed, but the file alone does nothing: services read the Supabase `agent_skills` table. Merging to `master` syncs it (CI runs `make skills-sync` after the migrations); to try it earlier, run `make skills-sync` against your own database.

## Example

To add a skill for Unity Catalog tag management:

```bash
# next number after 11_data_access_requests.md is 12
touch src/resources/skills/12_tags.md
```

```markdown
---
name: tags
always: false
description: Use when the user asks about Unity Catalog tags, tag assignments, or tagged assets.
---

## Catalog Tags

List all tags:
...
```
