# RFC-005: Characters: voices for PR reminders and agent replies, stored in Supabase

*Give the bot's PR reminders and agent replies a voice taken from one of five Vietnamese songs, with the wording in English, bound per feature and per skill, kept in Supabase*

| | |
|---|---|
| Status | Implemented |
| Authors | hung@100xteam.ai |
| Reviewers | n/a, implemented before the review process; reviewers are not recorded |
| Created | 2026-11-18 |
| Review deadline | n/a (implemented) |
| Serves | [PRD-005](../prd/PRD-005-characters.md) FR-1, FR-2, FR-3, FR-4, FR-5, FR-6, FR-7, FR-8, FR-9, FR-10, FR-11, FR-12, FR-13, FR-14, NFR-1, NFR-2, NFR-3, NFR-4, NFR-5, NFR-6, NFR-7, NFR-8, NFR-9, NFR-10, NFR-11 |
| Depends on | RFC-004 (PR reminder messages, [RFC-004-pr-review-reminders.md](RFC-004-pr-review-reminders.md)) |
| Supersedes | none |
| Size | Large |

Other metadata of the original document: Slack `#data-nerd`. The old header status was `APPROVED`; the code is built, so the status is Implemented.

## 1. Summary

PR reminders post fixed English templates and agent replies have one voice, so every message of the bot reads the same everywhere. This RFC stores voices as characters, rows of a Supabase `characters` table that carry a sender name and icon, the features and skills they speak for, wording templates for code-written messages and persona text for agent replies. The bot picks one applicable character at random per thread and keeps it, seeds a starter cast from files in the image without ever overwriting admin edits, validates every row on every read, and falls back to the built-in voice whenever anything is missing. The main trade-off is that voice text becomes a new source of message text, held back by strict validation on every read and by keeping reminders template-based, so no LLM writes them.

## 2. Context

PR reminders post fixed English templates, which were the `ReminderMessages` class in `common/configs.py` and are now `DEFAULT_VOICE` in `agent/pr_reminders/message.py`. A reminder reads the same in every channel, and the only variety is a header that rotates every 30 minutes. Agent replies have one fixed voice, the one in the skill files. The need is in [PRD-005](../prd/PRD-005-characters.md); the reminder messages it voices are RFC-004.

This RFC adds characters. A character is a voice stored as a row in the Supabase `characters` table. It lists the features and skills it speaks for, and it carries a display name and an icon. When the bot speaks for a feature or a skill that has several characters bound, it picks one at random, and the thread keeps that character from then on.

Two kinds of output take a voice.

- **Deterministic messages**, such as PR reminders, are posted by code from templates that a character supplies, and no LLM writes them.
- **Agent replies** are written by the LLM. A character supplies persona text that joins the system prompt, so the reply takes that tone for the task at hand.

Characters reach a running system in two steps. The files in `src/characters/files/` are part of the image, and a worker inserts the ones missing from the table when it starts, so they are synced when services deploy. Supabase is the source of truth from then on. Admins add, change and remove characters by asking the agent, and they can change what a character speaks for (its scope: the skills and features it is bound to) the same way. They can also edit rows in Supabase directly.

The first five characters follow five Vietnamese songs (the titles stay as they are) and speak English. All five are bound to PR reminders and to the PR reminder skill. None is bound to `skill:core`, so every other task keeps the plain voice until an admin binds a character to it.

| Character (`name`) | Sender name | Voice |
| --- | --- | --- |
| `em-gai-mua` | Em Gái Mưa | Wistful and gentle. The PR waits in the rain for a reviewer. |
| `giua-dai-lo-dong-tay` | Giữa Đại Lộ Đông Tây | Grand ballad. The PR stands alone on a wide avenue and calls for a reviewer. |
| `exs-hate-me` | Ex's Hate Me | Sassy. Teases the wait. |
| `khong-sao-ma-em-day-roi` | Không Sao Mà, Em Đây Rồi | Warm and reassuring. Tells the author the review will come. |
| `dai-minh-tinh` | Đại Minh Tinh | Glamorous diva. The PR is the star waiting for its spotlight. |

The moods in this table are the author's reading of the songs, and the copy in the seed files was a first draft. The original document said the author reviews the copy and the moods before the first production sync; whether that happened is not recorded.

Why it was wanted, as the original document gave it (expectations, not measured results):

- PR reminders repeat every 30 minutes on weekdays. Five voices make the repeats easier to read as new messages, so fewer get ignored.
- A sixth character, or a new voice for an existing one, is a row change in Supabase and needs no deploy.
- Binding by skill gives each task its own tone, and a character bound to `skill:core` becomes the default for every task that has none of its own.

## 3. Goals and non-goals

### Goals

- Store a character as one row: who it is, how it looks, what it is bound to, and how it speaks (PRD-005 FR-1, FR-2).
- Bind one character to many features and skills, and bind many characters to one feature or skill.
- Pick one of the bound characters at random the first time the bot speaks in a thread, and keep it for the thread, for 14 days (FR-3).
- Keep PR reminders deterministic, with no LLM writing or rewriting a reminder (FR-5).
- Seed the table from the files in the image when a worker starts, without overwriting anything an admin changed (FR-14).
- Let an admin list, add, change, enable, disable and remove characters, and change the skills and features a character speaks for, by asking the agent (FR-10 to FR-13).
- Check every row before the bot uses it, whoever wrote it (FR-6, FR-7).
- Post a character's message under its own name and icon (FR-1, FR-2).
- Keep the current wording as the built-in default voice, so a missing or empty cast changes nothing (FR-8, NFR-8).

### Non-goals

- There is no way to pin a feature or a thread to one character.
- Characters are workspace-wide, like skills and synced datasets, so there is no per-bot cast.
- The agent cannot rename a character. A rename is a remove and an add.
- Reviewer replies (`approve <id>`, `reject <id>`) keep their fixed text until someone adds a feature target for them.
- No LLM writes a reminder, and a tool name is not a binding target (see Alternatives).

## 4. Proposal

### 4.1 Overview

A `characters` package (core, infra, presentation) owns the table, the validation and the picking. Three callers use it: the PR reminder service asks for a character per thread it posts in and renders with that character's `pr_reminder` voice block; `run_agent` asks for a character after the router has picked skills and appends the character's persona to the system prompt behind a fixed `## Voice` block; the worker posts the result under the character's name and icon. A thread's pick is stored in Redis so reminders and replies in it keep one voice. Admin tools manage the table, and a worker-start step inserts missing seed characters. Everything fails open to the built-in voice.

#### Requirements the design implements

The behaviours below are the contract of the design; the matching PRD requirement is in brackets.

**Storage and seeding** (FR-14)

- The `characters` table is the source of truth. The seed files only add to it.
- When a worker starts, `entrypoint.sh` runs `python -m worker.seed_characters`. It reads the seed files in the image and inserts the characters whose `name` is missing from the table. It leaves existing rows unchanged and never deletes a row, so an admin's changes survive every deploy. Several workers starting together are harmless.
- A problem while seeding is logged and never stops the worker. The worker starts with the characters it already has.
- A seed file that fails validation refuses the whole seed and lists every problem, so a half-valid cast does not land.
- A character with a seed file comes back on the next deploy if an admin removes it. To retire it for good, an admin disables it (`enabled = false`), or someone deletes its seed file.
- Admins can also use SQL in Supabase. Section 4.8 shows the statements.
- Write access to this table decides what the bot posts in channels. It is as sensitive as write access to `agent_skills` and `synced_datasets`, and it should have the same owners.

**Changing characters by chat** (FR-11, FR-12, FR-13)

- `add_character` stores a new character. It needs a name, a display name and at least one binding, and each binding needs its voice text (a feature binding needs its voice block, a skill binding needs a persona). A name that already exists is refused and nothing changes.
- `update_character` changes only the fields given. `bindings` replaces the list, `add_bindings` and `remove_bindings` change single bindings (the replacement is applied first, then the additions without duplicates, then the removals, so a binding both added and removed ends up removed), and `voices` replaces the voice block of each feature it names and leaves other features' blocks alone. A new icon of `""` clears the icon. The name cannot change.
- `remove_character` deletes a character. Threads that used it get a new character the next time the bot speaks in them. The reply says when the character has a seed file and so returns on the next deploy.
- Each tool checks the whole result with the same rules as every read. If a rule fails, nothing is stored and the reply lists every problem.
- **The agent validates a request before it stores anything.** `add_character` and `update_character` take `dry_run`. With `dry_run` true they run every check and store nothing, and the reply starts with "Valid. Nothing was stored yet." (for an update, "Valid. Nothing was changed yet."). The skill file tells the agent to work in four steps: collect every required value and ask the admin for what is missing without inventing any, check with `dry_run` true and fix problems with the admin, show the full definition and wait for a clear yes, then store with `dry_run` false. A real call runs the same checks again.
- The order of the steps is an instruction to the model, and code does not enforce it. The tools are admin-only and always validate, which limits what a wrong call can do.

**Validation on every read** (FR-6, FR-7)

Rows can change in Supabase without passing through a sync, so the sync is not a gate. The core validates a row each time it loads one. A row that fails is skipped, a warning names the row and the problem, and the pick continues with the other characters. `list_characters` marks the row as invalid and gives the reason.

- A template is refused when it uses a placeholder outside its field's list, uses an attribute, index or format in a placeholder (`{who.x}`, `{who[0]}`, `{who!r}`), contains `<` or `>`, contains `@channel`, `@here` or `@everyone` (any case), contains a link with a scheme, `www.` or `mailto:` (`http://`, `https://`, any `scheme://`), is not valid template syntax, is empty, or is longer than 300 characters. These rules keep the existing invariant that the only live mentions in a reminder are the user IDs that passed `limits.parse_mentions`. A row cannot add a mention, a user group or a channel link, because `<` and `>` block Slack's link syntax. It cannot add a link with a scheme, `www.` or `mailto:`, which Slack turns into a live link by itself. A bare domain such as `example.com` is not caught: telling it from ordinary text would need a list of top-level domains, and the writers of this table are trusted admins.
- A field that takes several templates (`headers`) takes 1 to 10 of them.
- `name` is a lower-case slug (`[a-z0-9][a-z0-9_-]`, at most 64 characters). `display_name` is not blank, has at most 80 characters and contains no `<` or `>`. `icon_emoji` has the form `:name:`. `icon_url` is an `https` URL of at most 500 characters without spaces.
- `persona` has at most 1,500 characters.
- A binding is `feature:<name>` or `skill:<name>` (a bare `skill:` is refused). The known features are `pr_reminder`. A `voices` block for a feature that is not known is a problem. A binding to a skill that is not in `agent_skills` never matches, and `list_characters` flags it (add and update accept it and say so).
- A character bound to `feature:pr_reminder` needs a valid `pr_reminder` voice block. A character bound to any skill needs a `persona`.
- A wrong shape in a hand-edited row (`voices` that is not an object, a binding that is not a text) is a validation problem, never an exception.

**Bindings and picking** (FR-1, FR-2, FR-3)

- A character can carry any number of bindings. A binding names a **scope**: a feature whose messages code posts, or a skill that shapes an agent reply.
- A tool name is not a binding target. The system prompt is built before any tool runs, so a tool name cannot shape the turn that calls it. The skill that describes the tool covers the tool, and `feature:` covers the messages the tool posts itself.
- **A thread keeps one character.** The pick is stored in Redis per channel and thread, and both reminders and agent replies reuse it while the character stays enabled and valid.
- **For a feature**, the bot first reuses the thread's character if it has a voice for the feature. Otherwise it picks at random among the characters bound to the feature, and when none is bound, among the characters bound to `skill:core` that have a voice for the feature.
- **For an agent reply**, the bot first reuses the thread's character if it is enabled and valid, has a persona and is bound to at least one skill. Otherwise it picks at random among the characters bound to a skill the router chose. When none is bound, it picks among the characters bound to an always-loaded skill, and `skill:core` is always in that second set, so a character bound to it is the default voice of every task. A character bound only to a feature never speaks a reply, even in a thread where it spoke a reminder.
- When no character applies, or the table cannot be read, the bot uses today's voice and logs a warning.

**PR reminder voice fields** (FR-1, FR-5)

Only `headers` is required. Any field left out falls back to the default voice.

| Field | Placeholders it must keep | Replaces |
| --- | --- | --- |
| `headers` (1 to 10) | `{who}`, and `{subject}` or `{Subject}` | `DEFAULT_VOICE.headers` |
| `subject_one` | none | `DEFAULT_VOICE.subject_one` |
| `subject_many` | `{count}` | `DEFAULT_VOICE.subject_many` |
| `flair_fresh`, `flair_stale`, `flair_ancient` | none | the same fields of `DEFAULT_VOICE` |
| `author_court_with_waiting`, `author_court_alone`, `author_line` | none | the same fields of `DEFAULT_VOICE` |
| `schedule_footer` | `{schedule_id}` | `DEFAULT_VOICE.schedule_footer` |
| `expired` | `{schedule_id}` | `DEFAULT_VOICE.expired` |
| `unreadable` | `{schedule_id}`, `{error_code}` | `DEFAULT_VOICE.unreadable` |

The age units, the waiting line, the quip thresholds and the header rotation stay in `ReminderMessages`. They carry information, and the thresholds are tuning values.

**Admin tools** (FR-13)

- `list_characters`, `add_character`, `update_character` and `remove_character` are admin-only (`bot.admin_users`) and are not scoped to the calling bot, like the dataset sync tools.
- Reminder jobs, the `scheduler:last_fired` key, the cooldown between reminders, the 25-thread cap and the reaction marking are unchanged.

#### Scopes

| Task | Who speaks | Target | Voice comes from |
| --- | --- | --- | --- |
| PR reminder posted in a PR thread | code | `feature:pr_reminder` | `voices.pr_reminder` templates |
| Agent reply about PR reminders | LLM | `skill:pr-reminders` | `persona` |
| Agent reply about tables and columns | LLM | `skill:metadata` | `persona` |
| Agent reply about jobs, lineage, billing, access | LLM | `skill:jobs`, `skill:lineage`, `skill:billing`, `skill:access` | `persona` |
| Agent reply about data access and secrets | LLM | `skill:data-access-requests`, `skill:service-principal-secrets` | `persona` |
| Any task with no character of its own | LLM, and code as a fallback | `skill:core` | `persona`, and `voices` for a feature |

A new deterministic message, such as a dataset sync failure note, becomes a feature target by adding a name to the known features and a voice spec for it.

### 4.2 Components and data flow

#### A reminder run

```mermaid
sequenceDiagram
    participant Scheduler as scheduler service
    participant Worker as worker (run_reminder)
    participant Cast as CharacterService
    participant Redis
    participant Database
    participant GitHub
    participant Slack

    Scheduler->>Worker: process_pr_reminder(schedule id)
    Worker->>GitHub: current status of the PRs (unchanged)
    loop each thread with a PR waiting
        Worker->>Cast: character for feature:pr_reminder in this thread
        Cast->>Database: stored characters, validated one by one
        Cast->>Redis: character stored for the thread
        Cast-->>Worker: the stored one, or a random pick that is then stored
        Worker->>Worker: render the thread message in that voice
        Worker->>Slack: post the reply under the character's name and icon
    end
```

A run reads the table once (`CharacterService.usable_characters()`) and passes the list to every thread, so a bad row is warned about once per run and each thread reads only its entry in the thread store.

#### Seeding on deploy

```mermaid
sequenceDiagram
    participant Deploy as deploy (ansible)
    participant Entry as worker entrypoint.sh
    participant Seed as worker.seed_characters
    participant Files as seed files in the image
    participant Database

    Deploy->>Entry: start the worker container
    Entry->>Seed: python -m worker.seed_characters
    Seed->>Files: read and parse every file
    Seed->>Seed: validate every file and the set as a whole
    alt a problem is found
        Seed->>Entry: log the problems, seed nothing
    else the seed is valid
        Seed->>Database: insert the names that are missing, one transaction
        Seed->>Entry: log what was added and skipped
    end
    Entry->>Entry: start the RQ worker either way
```

#### Changing a character by chat

```mermaid
sequenceDiagram
    participant Admin
    participant Agent as worker and agent
    participant Database

    Admin->>Agent: "@bot add a character ..." or "let em-gai-mua also speak for metadata"
    Agent->>Agent: admin check, picks add_character or update_character
    opt a required value is missing
        Agent->>Admin: lists every gap and waits
        Admin->>Agent: the missing values
    end
    Agent->>Database: dry run: read the row, apply the change, validate the whole result
    alt a rule fails
        Agent->>Admin: lists each problem, nothing is stored
    else the result is valid
        Agent->>Admin: shows the full definition and asks for a yes
        Admin->>Agent: "yes"
        Agent->>Database: the same call without dry run: validate again and write
        Agent->>Admin: "Added or changed ..."
    end
```

#### An agent reply

```mermaid
sequenceDiagram
    participant Worker as worker (reply_to_mention)
    participant Agent as run_agent
    participant Router as skill router
    participant Cast as CharacterService
    participant Redis
    participant Slack

    Worker->>Slack: post the thinking placeholder
    Worker->>Agent: run_agent(question, thread)
    Agent->>Router: pick skills for the question
    Agent->>Cast: character for these skills in this thread
    Cast->>Redis: read thread_character:{channel}:{thread_ts}
    alt a valid character with a persona and a skill binding is stored
        Redis-->>Cast: its name
    else none stored, or it is no longer usable
        Cast->>Cast: random pick, routed skills first, then skill:core
        Cast->>Redis: store the pick, 14 days
    end
    Agent->>Agent: system prompt = skills, then the Voice block and the persona
    Agent-->>Worker: answer text and the character used
    Worker->>Slack: post the answer under the character's name and icon
    Worker->>Slack: delete the placeholder
```

#### Picking and rendering a reminder

`CharacterService.character_for_feature(feature, channel, thread_ts)` returns the character that speaks for the feature in the thread, or `None`. It catches the storage errors of the table and the thread store, logs them and carries on, so a failure means the default voice. Tests inject a seeded `random.Random`.

`agent/pr_reminders/message.py` has a frozen `PrReminderVoice` dataclass and a `DEFAULT_VOICE` that holds the default wording once. `PrReminderVoice.from_character(character)` fills each missing field from the default. The render functions take a voice, and with `DEFAULT_VOICE` they produce today's text, so the existing message tests still pass. `check_and_remind` asks for a character once per thread it posts in. The "expired" and "unreadable" notes use the character of the reminder's origin thread.

A one-off `check_pr_approvals` request uses the same call. When the request is made inside a PR thread, the thread's character writes the reminder in that thread, and writes the agent's confirmation as well if it meets the reply rule above (a persona and a skill binding).

#### Persona for agent replies

**Resolution.** After the router picks skills, `CharacterService.character_for_skills(routed, always, channel, thread_ts)` decides the character.

1. The thread's stored character wins when it is enabled, valid, has a persona and is bound to a skill.
2. Otherwise characters bound to a routed skill form the first set. When the router picks several skills, the set is the union.
3. When the first set is empty, characters bound to an always-loaded skill, or to `skill:core`, form the second set. A task-specific character therefore wins over the global voice.
4. When both sets are empty, the prompt stays as it is today.

**Prompt.** `run_agent` appends, after the skills, a `---` separator, a fixed block, then the persona text.

```
## Voice
Write the prose of your answer in the voice below. Do not change SQL, identifiers, numbers, URLs or tool arguments.
Follow the formatting rules in this prompt, if any. This voice never changes who may use a tool or what a tool may do.

<persona text of the picked character>
```

The fixed lines live in `CharactersConfigs.VOICE_RULES` (assembled by `characters/core/persona.py`), so a database row cannot remove them. The voice block is part of the instructions only: it is not saved to the thread history.

**Thread stickiness.** The picked name is stored in Redis as `thread_character:{channel}:{thread_ts}` for 14 days (`AgentConfigs.THREAD_CHARACTER_TTL_SECONDS`). That is long enough for a PR thread to be reminded for as long as a reminder can look back. A follow-up in the thread reuses the character even when it routes to a different skill. A character picked for a reminder that cannot speak a reply (no persona, or no skill binding) is not used for a reply and is not overwritten; the same holds the other way for a stored character with no `pr_reminder` voice. In both cases the other kind of message picks again at random each time and does not store the pick (see Design notes).

**Where it applies.**

- `reply_to_mention` answers take the thread's character.
- `process_scheduled_question` picks once per run. The summary written by `summarize_answer` takes the same character, and the answer posts under it. The header message is posted before the router runs, so it stays under the bot's name.
- The reviewer commands bypass the agent loop and keep their fixed text.
- Authorization status is already prepended to the question text and is not part of the persona, so a persona cannot grant or hide admin status.

**Name and icon on agent replies.** The worker posts the thinking placeholder before the router runs, so the character is not yet known. `chat.update` does not change the sender name or icon of an existing message. This was not verified in a dev workspace. When the answer has a character, the worker posts the answer under the character's name and icon and then deletes the placeholder. When it has none, the worker updates the placeholder in place as it does today.

**Return value.** `run_agent` returns an `AgentReply` with the answer text and the character used, so the worker can pick the identity.

#### Name and icon (all messages)

`slack.post_message` takes optional `username`, `icon_emoji` and `icon_url` arguments, which `chat.postMessage` accepts. A message posts with the character's `display_name` as the sender name and its `icon_emoji` or `icon_url` as the avatar (the emoji wins when both are set: `Character.slack_identity()` returns only one icon). The seed characters' display names are their song titles, so the sender reads "Em Gái Mưa".

- The arguments need the `chat:write.customize` scope on each bot's Slack app, and a reinstall. When Slack answers `missing_scope`, `post_message` posts the message again as the bot and, once that retry works, remembers the app in Redis (`slack_no_customize:{sha256(token)[:16]}`, 10 minutes, `SlackConfigs.NO_CUSTOMIZE_TTL_SECONDS`). The worker forks a process per job, so a Redis key is what carries the memory from one job to the next. The next messages of that app skip the identity, so a bot without the scope makes one call per message until the key is written, and the warning is logged when the key is written. The key expires, so adding the scope and reinstalling the app takes effect within 10 minutes. The original document says it was not verified in a dev workspace whether Slack ignores the arguments or returns `missing_scope`, so the connector handles both.
- The bot skips its own messages when scanning, matched on `app_id`. A message posted with a custom name comes from the same app. A dev test should confirm that the scan still skips it, or reminders would keep PRs "alive".

### 4.3 Interfaces and data model

#### Character row and seed file

A seed file is Markdown with YAML frontmatter. The frontmatter becomes the columns, the body becomes `persona`, and every top-level key that is not a column field is the voice block of the feature it names. `display_name` falls back to `name` when a file omits it. The five drafts are in `src/characters/files/`.

```markdown
---
name: em-gai-mua
display_name: Em Gái Mưa
enabled: true
icon_emoji: ":cloud_with_rain:"
bindings:
  - feature:pr_reminder
  - skill:pr-reminders
pr_reminder:
  headers:
    - "{who} :cloud_with_rain: It's raining outside, and {subject} still waiting for a review under the awning..."
    - "{who} :sob: The awning is so empty, {subject} still waiting and nobody has come..."
  subject_one: "this little PR is"
  subject_many: "these {count} little PRs are"
  schedule_footer: 'Reminder `{schedule_id}` — say "remove reminder {schedule_id}" and the rain will clear.'
---

Speak softly and a little wistfully, like someone waiting under an awning in the rain.
Tease the wait, never the person. Keep every technical fact, number and identifier exact.
```

To add a character after the first sync, an admin writes the same fields as a row. The `voices` column holds the `pr_reminder` block as JSON.

#### Database schema

Migration `V14__characters.sql` creates one workspace-wide table, like `agent_skills` and `synced_datasets`. `V15__characters_shape_checks.sql` adds the two check constraints below. They are separate because V14 had already been applied to a database when the constraints were designed, and Flyway refuses a migration whose file changed after it ran. `V17__characters_drop_song_artist.sql` dropped the `song` and `artist` columns that V14 created: nothing read them, so a character is defined by its name, sender name, bindings, persona and voices alone.

```mermaid
erDiagram
    characters {
        text name PK "slug, also stored per thread in Redis"
        text display_name "sender name on Slack"
        boolean enabled "default true"
        text_array bindings "feature:x and skill:x targets"
        text icon_emoji "nullable, :name:"
        text icon_url "nullable, https"
        text persona "voice text for agent replies"
        jsonb voices "keyed by feature, e.g. pr_reminder"
        timestamptz created_at
        timestamptz updated_at
    }
```

- `voices` holds the voice blocks as written. Two check constraints (V15) keep a hand-edited row readable: `voices` must be a JSON object (`jsonb_typeof(voices) = 'object'`), and `bindings` must be empty or a one-dimensional array with no null elements. `core/validation.py` stays the gate for everything else and runs on every read. It also reports a wrong shape as a problem, so a row that predates a constraint is skipped and listed as invalid and never raises.
- The `_set_updated_at()` trigger maintains `updated_at`. An update is a read followed by a write guarded by `updated_at` (see Design notes).
- `CLAUDE.md` "Data Models" has a `characters` entry.

#### Admin tools

The tools use the category `characters` in `AgentTool.category`, and `dispatch_tool()` checks `bot.admin_users` for it as it does for `dataset_sync`.

- **`list_characters`** has no arguments. It lists each character's name, enabled state, bindings and last update time. It marks a disabled or invalid row, gives the reasons, and flags bindings to skills that do not exist.
- **`add_character`** takes the name, the display name and the bindings, which are required, and optionally the icon, persona, voices, the enabled flag and `dry_run`.
- **`update_character`** takes the name and any of the same fields, plus `add_bindings`, `remove_bindings` and `dry_run`.
- **`remove_character`** takes the name.
- `list_characters` is in `ToolPolicy.READ_ONLY_TOOLS` and `ADMIN_AUTHORED_TOOLS`; the other three are not, so once a run has read channel or file content they are neither offered nor run (see RFC-006).

The agent skill `15_characters.md` has `always: false`. Its description is "Use when an admin asks to list, add, change, enable, disable or remove characters, personas or voices, to change what a character speaks for, or asks why a character is or is not being used." It lists what a character needs, tells the model to show the definition and wait for a yes, to draft the persona and templates when the admin describes a voice in plain words, and to offer disabling instead of removing a seed character.

#### Layout

The feature follows [layered-architecture.md](../../.claude/rules/layered-architecture.md) from the start.

```
src/characters/
  core/
    configs.py       CharactersConfigs: binding prefixes, the fixed Voice rules, size limits, the patterns, the seed file format, the table columns
    models.py        Character (frozen), CharacterChanges (with apply_to, the merge rules of an update), CharacterOverview, RemovedCharacter, SeedResult, binding helpers
    ports.py         CharacterRepository, CharacterSource, KnownSkills, ThreadCharacterStore (Protocols)
    errors.py        CharacterStorageError, InvalidSeedError and InvalidCharacterError (both carry the problem list), CharacterExistsError, CharacterNotFoundError, CharacterConflictError
    validation.py    template, placeholder, binding, identity and persona checks (pure)
    persona.py       the fixed Voice block and its assembly (pure)
    service.py       CharacterService: usable_characters, character_for_feature, character_for_skills, list_characters, add, update, remove, seed
  infra/
    file_format.py            frontmatter and body to Character
    files_source.py           FilesCharacterSource: reads src/characters/files/
    supabase_characters.py    SupabaseCharacterRepository
    known_skills.py           KnownSkills on the agent_skills table
    redis_thread_characters.py  ThreadCharacterStore
  presentation/tools.py  list, add, update and remove handlers
  files/                 the five seed files
```

- `characters/core` knows only that a character has a `voices` mapping per feature. It validates each block against a `VoiceSpec` with the field names, the required fields and the allowed placeholders.
- `agent/pr_reminders/message.py` exports the `pr_reminder` spec (`VOICE_SPEC`), and `worker/wiring.py` passes the specs to `CharacterService`. So `characters` imports nothing from `pr_reminders`, and `pr_reminders` imports only `characters.core`.
- YAML parsing is in `infra/file_format.py` (PyYAML is already a dependency), so `core/` imports no third-party parser.
- `worker/wiring.py` has `character_service()` as a `functools.cache` factory. `ToolServices` has a `characters` field. `worker.tasks.process_pr_reminder` and the PR reminder tool handlers receive the service from there.

#### External systems touched

- **Supabase:** the `characters` table, written by admins and by the seed.
- **Slack:** the `chat:write.customize` scope for the name and icon. `chat.delete` (covered by `chat:write`) removes the placeholder. The bot works without the new scope and uses its own name and icon.
- **Redis:** the keys `thread_character:{channel}:{thread_ts}` and `slack_no_customize:{token hash}`, both listed in the Redis table of `architecture.md`.
- **GitHub:** none.
- **Environment variables:** none, so `ansible-infra` needs no change.

#### Changes to existing code

- `common/configs.py`: `AgentTool.category` accepts `characters`, four `AgentTool` entries, and `AgentConfigs.THREAD_CHARACTER_TTL_SECONDS`. `ReminderMessages` keeps only the age units, the waiting line, the quip thresholds and the header rotation, and the default wording moved to `DEFAULT_VOICE`.
- `agent/pr_reminders/message.py`: `PrReminderVoice`, `DEFAULT_VOICE`, the `pr_reminder` `VoiceSpec`, and a `voice` argument on the render functions.
- `agent/pr_reminders/service.py` and `tools.py`: `check_and_remind` and `run_reminder` take the character service, ask for a character per thread and post with its identity.
- `agent/skills/loader.py`: `load_system_prompt` returns a `SystemPrompt` with the text and the names of the routed and always-loaded skills.
- `agent/agent.py`: `run_agent` returns an `AgentReply`, appends the voice block, and `summarize_answer` takes the character.
- `agent/dispatch.py`: `ToolServices.characters` and the admin check for the new category.
- `connectors/slack.py`: optional `username`, `icon_emoji` and `icon_url` on `post_message`, with the `missing_scope` fallback.
- `worker/wiring.py` and `worker/tasks.py`: the factory, the pass-through, and posting under a character in `reply_to_mention` and `process_scheduled_question`.
- `worker/seed_characters.py` and `entrypoint.sh`: the worker seeds the table when it starts, and starts even if the seed fails.
- `agent/skills/files/15_characters.md` and the list in `.claude/rules/skills.md`.
- `.claude/rules/architecture.md`, `.claude/rules/layered-architecture.md` and `CLAUDE.md`: the new feature, the category, the table, the Redis key.

Unchanged: the receiver, the scheduler, the reminder cron rules, the PR status logic and the reactions.

#### Fit with the repo rules

- **Layer placement:** `characters/{core,infra,presentation}`, ports in `core/ports.py`, composition root `worker/wiring.py`. No new modules under `agent/` or `connectors/db/`.
- **Service boundaries:** the receiver and the scheduler are untouched. The worker seeds on start and posts under a character; it still owns no port.
- **Stable contracts:** the RQ job paths (`worker.tasks.process_pr_reminder`, `process_scheduled_question`, `reply_to_mention`) do not change. Two Redis key patterns are added to the architecture table. Migrations are V14, V15 and V17.
- **Configs:** the feature's constants are `CharactersConfigs`; the thread TTL is in `AgentConfigs`; there are no new env vars.

### 4.4 Failure behaviour

| Failure | What happens | What the user sees | Recovery |
|---|---|---|---|
| The `characters` table cannot be read when picking | `usable_characters()` logs and returns none | The message is posted in the built-in voice under the bot's name | Automatic on the next pick |
| The thread store cannot be read | Treated as "nothing stored": a fresh random pick, warning logged | A character, possibly different from earlier ones in the thread | Automatic |
| The thread store cannot be written | The pick is returned but not remembered, warning logged | The message is fine; the next one may pick another character | Automatic |
| A stored row is disabled or fails validation | Skipped with a warning (once per load, once per run for a reminder); the other characters are used | Another character, or the built-in voice | An admin fixes or disables the row; `list_characters` shows the reason |
| The thread's stored character cannot speak this kind of message (no `pr_reminder` voice for a reminder; no persona or no skill binding for a reply) | The stored one is kept; the message picks again at random and does not store the pick | That kind of message may change character from one post to the next in that thread | Bind the character fully, or accept (open question) |
| The Slack app lacks `chat:write.customize` | The post is repeated as the bot and the app is remembered for 10 minutes | The message under the bot's name; one extra Slack call per message until remembered | Add the scope and reinstall; takes effect within 10 minutes |
| The repeat after `missing_scope` also fails | The error propagates, nothing is remembered (the cause may be something else) | A failed job as for any Slack failure | RQ and the next tick |
| Deleting the thinking placeholder fails after the answer was posted | Logged only, because failing the job would make RQ re-run the agent and post the answer twice | The placeholder may stay | None needed |
| The agent loop raises | `reply_to_mention` posts the generic error text with no character | "Sorry, I ran into an error..." as the bot | The user asks again |
| A tool already posted everything (empty answer) | The placeholder is deleted | Nothing more | None needed |
| Seed files are invalid or the table is unreachable at worker start | Logged, nothing seeded; the step is cut off after 30 s; the worker starts either way | Nothing | Fix the files and redeploy, or fix the database |
| Several workers seed at once | `INSERT ... ON CONFLICT (name) DO NOTHING` in one transaction | Nothing | None needed |
| Two admins change one character at once | The write only happens if `updated_at` is still the value read; the second gets "changed by someone else" | The second admin repeats the change | Repeat |
| The skill names cannot be read during add or update | Nothing is stored (the read comes before the write) | An error text | Retry |
| A request for a character name already stored | Add never overwrites; the admin is told | A refusal naming the character | Pick another name or use `update_character` |

### 4.5 Design notes

These are the discussion points of the original document, kept as they were (with the corrections listed in Implementation notes).

- **Confirmation lives in the prompt.** The skill tells the agent to show the definition and wait for a yes. A model can still skip that. The damage is bounded: the tools are admin-only, every result is validated, a voice cannot add a mention, and a wrong change is undone by another `update_character`.
- **An update is a read followed by a write, guarded by `updated_at`.** The write only happens if the row's `updated_at` is still the value that was read. When two admins change the same character at the same moment, the second gets "changed by someone else" and repeats the change.
- **Changing a scope does not change threads that already have a character.** A thread keeps its character until the character is disabled, removed or invalid. A new binding affects new threads.
- **Voice text is a new source of message text.** The validation rules keep the mention invariant. Because validation runs on every read, an edit in Supabase cannot add a mention, but only a reviewer can judge tone, so character changes deserve the same care as a wording change in code.
- **Seed files and rows can drift.** A change to a seed file does not reach a character that is already stored. A new file is added on the next deploy, and a removed seed character returns until it is disabled or its file is deleted. A reset to the shipped version is a row delete followed by the next deploy.
- **Statements for common edits.**

  ```sql
  update characters set enabled = false where name = 'exs-hate-me';
  update characters set bindings = bindings || array['skill:metadata'] where name = 'dai-minh-tinh';
  update characters set bindings = bindings || array['skill:core'] where name = 'em-gai-mua';
  delete from characters where name = 'em-gai-mua';
  ```

  Adding a character is an `insert` with the columns above, where `voices` is `'{"pr_reminder": {"headers": ["{who} {subject} ..."]}}'::jsonb`.
- **Replies about other tasks keep the plain voice.** The seed binds the five characters only to PR reminders. An admin gives another task a voice by adding its `skill:<name>` to a character's `bindings`, or gives every task one by adding `skill:core`. The fixed Voice block tells the model to leave SQL, identifiers and numbers alone, and the dev check compares SQL with and without a persona before anyone binds a character to a Databricks skill or to `skill:core`.
- **A persona is prompt text written by whoever can write to the table.** It has the same trust level as a skill file. The fixed block sits before it and states that the persona changes no tool permission, and authorization status stays in the user message.
- **A scheduled question's header stays under the bot's name.** Its summary is in the character's voice and its answer posts under the character. The header is posted before the router picks the character, and its timestamp is the thread's history key, so it cannot be replaced.
- **A thread can have two characters in one case.** A reminder stores a character that is bound to a feature only (or has no persona). A reply in that thread does not use it: a reply needs a persona and a skill binding. The reply picks another character at random, does not store it, and so picks again for the next reply. A character bound to both a feature and a skill, like the five seed characters, does not have this problem. This is the one case where the one-character rule does not hold.
- **Song names.** The five seed characters are named after songs, which is only a naming choice: the table keeps no song or artist (`V17` dropped those columns), no lyrics are quoted, and no line is written as if an artist said it.
- **Tone toward reviewers.** Reminders mention named people. `exs-hate-me` and `dai-minh-tinh` can turn pointed. The persona text of each seed file says that a voice teases the wait or the PR and never a person.
- **Custom emoji.** The existing templates use `:pepe-pray:`, which renders only in workspaces that have it, and bots can belong to different workspaces. The seed files use standard Slack emoji.
- **Message size.** A 300-character cap per template keeps a run of 25 threads inside Slack's limits, and `slack.split_message` still chunks anything longer.
- **Queries per reminder run.** A run reads the table once and passes the characters to every thread. Each thread then reads only its entry in the thread store, and a bad row is warned about once per run.

### 4.6 Test approach

The acceptance criteria in section 8 are the outside view. These are the tests written with the code, kept from the original "Testing" section. Tests mirror `src/` under `tests/characters/{core,infra,presentation}/`, following the per-layer rules in `layered-architecture.md`. The helpers shared with other features are in `tests/support/characters.py`.

- **`core/`**, on in-memory fakes of the ports in the folder's `conftest.py`, with no patching:
  - The validation tests are table-driven. The rows cover unknown and missing placeholders, attribute, index and format placeholders, `<` and `>`, the broadcast words, the length limits, malformed identity fields, binding rules and the persona rule.
  - The feature pick tests cover the stored character, the random spread, the fallback to `skill:core`, disabled and invalid rows, and a failing table or thread store.
  - The skill pick tests cover routed skills over always-loaded skills, the `skill:core` default, thread stickiness across skills and across features, a stored character without a persona, and a feature-only character that never speaks a reply.
  - The persona tests check the fixed Voice block comes first. The seed tests check that existing names are skipped, that nothing is deleted, that one invalid file refuses the whole seed with every problem, and that an empty source is refused.
- **`infra/`**: the file parser, the files source (with the five real seed files, which must pass validation), the repository on the shared `fake_connect`, the Redis store and the skill-name reader.
- **`presentation/`**, with the service stubbed: the list output, the add, update and remove replies, the missing-value replies that list every gap, the dry-run replies, the shape checks of the arguments, and the error replies.
- **Chat changes in `core/`**: add needs at least one binding and never overwrites, a dry run checks everything and stores nothing (add and update), update changes only the fields given and applies the binding replacement before the additions and removals, an invalid result stores nothing, an update can repair an invalid row, and a removed character is replaced in the threads that used it.
- **`worker.seed_characters`**: it logs the outcome and never raises, whether the files are invalid or the table is unreachable. `entrypoint.sh` gives it 30 seconds, so a database that does not answer cannot hold the worker back.
- **`agent/pr_reminders`**: the existing message tests pass with `DEFAULT_VOICE`. New tests render each field with a custom voice, check that a PR title containing `<!channel>` stays escaped, check the per-field fallback, and check that the service posts each thread with the voice and identity of its character.
- **`agent`**: `run_agent` appends the voice block, passes the routed and always-loaded skills to the pick, keeps the history clean, and reports the character. `summarize_answer` takes the voice.
- **`worker` and `connectors/slack`**: a reply with a character posts under it and then deletes the placeholder, a reply without one updates in place, scheduled answers follow the same rule, and `post_message` passes the identity and falls back on `missing_scope`.
- **Dispatch**: a non-admin gets a refusal from the character tools.
- **Migration**: `tests/migrations/test_v15_characters_shape_checks.py` runs the real SQL of V14 and then V15, and checks that `voices` that is not an object, and `bindings` with a null element or more than one dimension, are refused, and that valid and default rows are accepted. It is skipped unless `MIGRATION_TEST_DB_URL` points at a throwaway Postgres.
- **Dev checks** run by hand before release are the release checklist in section 8.

## 5. Alternatives considered

| Option | Summary | Pros | Cons | Why not chosen |
|---|---|---|---|---|
| A: Table as source of truth, insert-only seed from files in the image at worker start, thread-wide pick, code-rendered reminders | This RFC | Admins edit rows and chat changes survive deploys; no manual step after a deploy; one voice per thread; reminders stay deterministic | A removed seed character returns until disabled; voice text is a new text source needing validation on every read | Chosen: meets the admin-edit requirement with the fewest manual steps and keeps the reminder invariants |
| B: Files stay the source of truth, and a sync replaces the table (the way `make skills-sync` works) | Git holds the wording, CI replaces the table | One source in git | A wording change needs a pull request and an image roll, and it overwrites any row edited in Supabase | Rejected because admins want to edit rows directly |
| C: Seed the table from a migration, as V11 seeds `synced_datasets` | The copy lives in SQL | No admin step on development and staging | Puts the copy in SQL and ties the seed to Flyway, so the files in the image would have no use | Rejected in favour of files in the image and a worker-run seed |
| D: A `sync_characters` tool an admin runs after a deploy | The first design | Explicit | A manual step after each deploy | Seeding when the worker starts removes the step, and the files only ever add rows, so running it on every start is safe |
| E: Seed only when the table is empty | Seed once | Never brings a removed character back | Never delivers a character added in a later release | Seeding the missing names does both; the cost is that a removed seed character returns until disabled or its file is deleted |
| F: A GitHub source for the sync | Fetch files from the repo at `master` | No image roll for wording | Needs a GitHub client that takes the repo as a parameter and a token with read access to this repo; conflicts with Supabase as the source of truth | Dropped |
| G: Keep each character's wording in code | One config class per character | No table | Each wording change needs a deploy | Rejected: admins need to change voices without a deploy |
| H: A new random character for each reminder message | Pick per message | Simple | A PR thread reminded every 30 minutes would hear from a different character each time | The thread-wide pick keeps one voice, which was the requirement |
| I: Let an LLM write each reminder in the character's voice | A model writes the text | Richer voice | Each tick would cost an LLM call per thread, the text would vary between runs, and a model could emit a mention or a link | The reminder rules say no LLM rewrites the text; this RFC keeps that rule |
| J: Bind characters to tool names | A tool target | Fine-grained | A tool call runs after the system prompt is built, so a tool binding cannot change the voice of the call | Skill and feature targets already cover those tasks |
| K: Route before the placeholder | The character is known when the placeholder posts, so `chat.update` can keep it | The sender is right from the first message | Delays the first sign of life by one LLM call | Posting the answer and deleting the placeholder keeps the placeholder immediate |
| L: A `bots.enabled_characters` column, like `enabled_skills` | A per-bot cast | Different cast per bot | Nobody has asked for it | An empty list that means "all" can be added later |
| M: Do nothing | Keep one fixed voice | No new text source, no new scope | Wording only changes by deploy; no per-task tone | Does not meet PRD-005 G1 and G3 |

## 6. Cross-cutting concerns

| Concern | Impact and handling |
|---|---|
| Security | Management is admin-only and not scoped to a bot (NFR-1); `dispatch_tool` checks `bot.admin_users`, and a scheduled run (no requester) is refused. After a channel or file read, only `list_characters` stays offered, so text someone else wrote cannot make the agent add or change a character (FR-13). Character text is validated on every read so it cannot carry a mention, broadcast, channel link or live URL (NFR-2); PR titles from GitHub stay escaped. The fixed Voice block sits before the persona, which cannot grant tool permissions; authorization status is in the user message. Write access to the table is as sensitive as write access to `agent_skills` (owners: see Risks). No new secrets. |
| Privacy and compliance | Not affected: a character holds admin-written text only, no user data. The only per-thread data is the character name, kept 14 days (NFR-9). |
| Reliability | Everything fails open to the built-in voice (NFR-3): an unreadable table or thread store, an invalid or disabled row, a missing Slack scope. Seeding is insert-only, transactional, and cut off after 30 s so the worker always starts (NFR-4). Updates use an optimistic check on `updated_at`. Reminder jobs and retries are unchanged. |
| Observability | Skipped rows, unreadable stores and a missing Slack scope are logged at warning level (NFR-7); `worker.seed_characters` logs what it added and skipped; `list_characters` shows each row's validity and reasons. No metric or dashboard exists, and nobody is paged. |
| Performance and capacity | A reminder run reads the table once and one thread-store entry per thread (NFR-10); a reply adds one thread-store read and a prompt block of at most 1,500 persona characters plus the fixed block. Templates are capped at 300 characters, so a 25-thread run stays inside Slack's limits. No load test was run. |
| Cost | No extra model call for picking or rendering (NFR-5). A persona lengthens each reply's system prompt; the token cost is not measured. |
| Compatibility | With no usable character the output is today's text (NFR-8); the existing message tests pass with `DEFAULT_VOICE`. The Slack app works without the new scope. Job paths and the reminder rules are unchanged. Migrations are additive until V17, which drops two columns. |

## 7. Migration and rollout

1. Merge the migrations `V14` and `V15`. The DB Migrate workflow applies them to development and staging. They are safe ahead of the code because nothing reads the table yet. V15 checks the rows already stored, so a hand-edited row that breaks a constraint stops it until the row is fixed. Rollback: drop the table (nothing reads it yet).
2. Add `chat:write.customize` to the dev bot's Slack app and reinstall it. Repeat for the other bots when each is ready. Rollback: not needed; the bot works without the scope.
3. Ship the code with an `agentic-slack-bot-v…` tag, and sync the `15_characters` skill with `make skills-sync` (CI does it on merge). The first worker that starts on the new image seeds the table, so the five characters exist from the first deploy. The new image reads no `song` or `artist` column. Rollback: redeploy the previous image tag; the table stays and is unread.
4. Run the dev checks listed in section 8 in a dev workspace.
5. An admin can check with `list_characters`. The next reminder tick uses the cast, and so does the next reply about PR reminders. Replies about other tasks stay in the plain voice.
6. `V17` (drop `song` and `artist`): roll out the image that no longer selects these columns before this migration reaches a database. CI migrates on merge to `master`, ahead of the image; until the new image is running, the old code's character reads fail and, as for any unreadable table, every reminder and reply falls back to the default voice, and nothing else breaks.
7. **Rollback to today's voice at any stage:** ask the agent to disable the characters, or set `enabled = false` on the rows. Deleting them is not enough while their seed files ship, because the next deploy adds them again.

The point after which a full rollback is no longer possible is V17: the dropped `song` and `artist` data is kept only in the seed files in git history. Nothing in the product reads it.

## 8. Acceptance criteria

All criteria are observable at an interface (a Slack message, a tool reply, a stored row, a log line). Tests that cover them live under `tests/characters/{core,infra,presentation}/` and the related `agent`, `worker` and `connectors` test folders.

| ID | Criterion | Serves |
|---|---|---|
| AC-1 | Given a usable character bound to PR reminders and a PR waiting for review in a thread, when a reminder runs, then the thread gets a reply posted under the character's sender name and icon, in the character's wording, mentioning exactly the requested user IDs, and no model call is made to produce it. | PRD-005 FR-1, FR-5, NFR-5 |
| AC-2 | Given a character that defines only some `pr_reminder` fields, then each missing field reads as the built-in wording; given no usable character, the reminder is the built-in text under the bot's name, the same text as before this feature. | PRD-005 FR-1, NFR-8 |
| AC-3 | Given a character with a persona bound to the skill the router chose, when a user asks a question, then the answer is posted as new messages under the character's name and icon and the thinking placeholder is deleted. | PRD-005 FR-2 |
| AC-4 | Given no character applies to a question (or a stored one is invalid), then the thinking placeholder is edited in place with the answer in the plain voice. | PRD-005 FR-2, FR-8 |
| AC-5 | Given a thread where a character spoke, when later reminders and replies are posted in it, then the same character speaks each time (also when a later question routes to another skill) while it is enabled and valid; a switched-off, removed or invalid one is replaced; and a character bound only to PR reminders never speaks an agent reply. | PRD-005 FR-3 |
| AC-6 | Given five metadata questions answered with and without a persona, then the SQL is the same; and given a persona, a user who is not an admin is still refused an admin action. (Dev check, see the release checklist.) | PRD-005 FR-4 |
| AC-7 | Given a template containing `<`, `>`, `@channel`, `@here`, `@everyone`, a link with a scheme, `www.` or `mailto:`, an unknown or missing placeholder, or more than 300 characters, then add and update store nothing and list every problem; and given such text written straight into the table, or a PR title containing `<!channel>`, then a reminder shows no live mention, broadcast or link. | PRD-005 FR-5, FR-6, NFR-2 |
| AC-8 | Given a stored row that fails a rule (including a wrong shape written by hand), when reminders or replies pick a character, then it is never chosen, the others still are, a warning is logged once per read, and `list_characters` marks it invalid with the reason. | PRD-005 FR-7, NFR-7 |
| AC-9 | Given the stored characters or the thread store cannot be read, when a reminder runs or a question is asked, then the message is still posted, in the built-in voice, and a warning is logged. | PRD-005 FR-8, NFR-3, NFR-7 |
| AC-10 | Given a Slack app without `chat:write.customize`, then the message is still posted, as the bot, and later messages of that app skip the custom sender for 10 minutes. | PRD-005 FR-8 |
| AC-11 | Given a scheduled question and an applicable character, then the header line is under the bot's name and the summary and answer are in the character's voice, the answer under its name and icon. | PRD-005 FR-9 |
| AC-12 | Given stored characters, then an admin gets the list with enabled state, bindings, last change, invalid reasons and unknown skill bindings; add refuses an existing name; update changes only the fields given, in the stated order for bindings; an invalid result is refused with nothing stored; a change made by someone else in between is refused; removing a seed character says it returns at the next deploy. | PRD-005 FR-10, FR-11 |
| AC-13 | Given a valid add or update with `dry_run` true, then the reply starts "Valid. Nothing was stored yet." (add) or "Valid. Nothing was changed yet." (update) and the stored characters are unchanged; given an invalid request it lists every problem. | PRD-005 FR-12 |
| AC-14 | Given a user who is not an admin, or a scheduled run, then all four character tools are refused; given a run that already read a channel or file, then add, update and remove are not offered or run and list is. | PRD-005 FR-13, NFR-1 |
| AC-15 | Given a fresh database, when a worker starts, then the five characters are stored; given an edited one, when a worker restarts, then the edit is kept and nothing is deleted; given invalid seed files or an unreachable database, then the problem is logged and the worker still starts, within 30 seconds. | PRD-005 FR-14, NFR-4 |
| AC-16 | Given every character switched off, then the next reminder and the next reply, including in threads that had picked one, are in the built-in voice. | PRD-005 NFR-6 |

NFR-9, NFR-10 and NFR-11 are "not affected" statements with no criterion. This RFC has 16 criteria, just over the usual 15. A later split could separate the cast-management part (seeding, the four admin tools, validation of stored text: AC-7, AC-8, AC-12 to AC-15) from the voice-at-runtime part (reminders, replies, thread stickiness, fallbacks: AC-1 to AC-6, AC-9 to AC-11, AC-16). It is not split now.

Release checklist (needs a person or another machine; the original document called these dev checks, run by hand before release; whether they were run is not recorded). Owners are not recorded.

- [ ] A reminder posted with a custom name keeps the bot's `app_id`, and the scan skips it. Owner: not recorded.
- [ ] A bot without `chat:write.customize` still posts. Owner: not recorded.
- [ ] `chat.update` leaves the sender of the placeholder unchanged, which is the reason for the delete and repost. Owner: not recorded.
- [ ] A set of five metadata questions answered with and without a persona returns the same SQL (AC-6). Owner: not recorded.
- [ ] The author reviews the copy and the moods of the five seed files before the first production sync. Owner: not recorded.

## 9. Risks and open questions

| Item | Type | Owner | Needed by |
|---|---|---|---|
| The model may ignore the Voice block or the "wait for a yes" step (code does not enforce either) | risk | not recorded | n/a |
| Write access to the table decides what the bot posts | risk | workspace operator (not recorded) | n/a |
| A bare domain in a template is not rejected | risk | not recorded | n/a |
| A thread whose stored character cannot speak the message kind gets a fresh pick for each message of that kind | open | product owner (not recorded) | n/a |
| The add-character tool's description says `display_name` defaults to `name`, but the handler and the required list demand it | open | author | n/a |
| The release checklist items of section 8 were not recorded as run | open | author | n/a |
| Whether the feature is deployed (the original said "not deployed") | open | author | n/a |

## 10. Decision

- Outcome: Accepted (the original header read `APPROVED`; the feature was then built, so the RFC is Implemented)
- Date: 2026-11-18 (the header date of the original document)
- Approved by: not recorded (this RFC was written after the feature shipped; see Revision log)
- Deciders: not recorded (the original document names only its author, hung@100xteam.ai)
- Rationale: see Alternatives considered; option A meets the admin-edit, one-voice-per-thread and deterministic-reminder requirements.
- Dissent: none recorded
- PRD requirements updated: PRD-005 was written afterwards from this design and the code; no requirement was changed by this decision.

## 11. Implementation notes

Where the original document disagreed with the code, the RFC was corrected to match the code. Each fix and its reason:

1. **Status.** The old header said `APPROVED` and the overview said "The code ... is written and tested. It is not deployed." Changed to Implemented because the code is built; the deployment claim is dropped as unverifiable (open question).
2. **Who may speak a reply.** The old text said the thread's character is reused for a reply if it "has a persona". The code (`character_for_skills`) also requires a skill binding (`has_skill_binding`), so a character bound only to a feature never speaks a reply. `CLAUDE.md` and `architecture.md` already say so. Corrected in the picking rules, the persona resolution, thread stickiness and the "two characters" design note (which also gained the fact that the reply's pick is not stored and so repeats at random).
3. **Layout.** The layout listing lacked `core/configs.py` (`CharactersConfigs`) and listed only two core errors; the code has `InvalidCharacterError`, `CharacterExistsError`, `CharacterNotFoundError` and `CharacterConflictError` too, and `CharacterService.usable_characters`. Added.
4. **Migrations.** The old Database Schema and Rollout sections named V14 and V15 only. V17 dropped `song` and `artist`, with a deploy-order warning; added to the schema section, the rollout and as the irreversible point. The old Discussions already mentioned V17 in passing.
5. **Validation detail.** The old rules omitted checks the code runs: a blank or malformed template, a blank display name, an `icon_url` over 500 characters or with spaces, a bare `skill:` binding, a `voices` block for an unknown feature, and case-insensitive broadcast words. Added.
6. **Prompt assembly.** The fixed block is joined to the skills with a `---` separator, and the voice rules text lives in `CharactersConfigs.VOICE_RULES`. Added.
7. **Tools.** The old text said "two `AgentTool` entries" in Changes to Existing Code; there are four. Corrected. Added that `list_characters` is read-only and admin-authored in `ToolPolicy`, which came with the channel-analysis work (RFC-006).
8. **Rollout order.** The old steps 3 and 5 said reminders keep today's voice "because the table is empty" after shipping the code, and that the first worker seeds the table. Seeding happens when the first worker starts, so the table is not empty once the image runs; merged into one step.
9. **Code inconsistency found, not changed (open):** the `add_character` schema text says the display name "Defaults to name", but the schema lists it as required and the handler refuses without it. Seed files do fall back to `name`.
10. **Stale comment, not changed:** the header comment of V14 says the table is filled when an admin asks the bot to sync characters. That was the first design (alternative D); a migration that has run is never edited.

Unverified in the original and still unverified here: Slack's behaviour when `chat:write.customize` is missing (the connector handles both outcomes), and whether `chat.update` leaves the sender unchanged.

## 12. Revision log

| Date | Change | Reason |
|---|---|---|
| 2026-12-07 | Retrofit to the PRD-first workflow: template structure, PRD-005 link, alternatives table, cross-cutting concerns, acceptance criteria and implementation notes added; design content moved under Proposal; corrections to match the code | Planning-docs rule; see Implementation notes |
