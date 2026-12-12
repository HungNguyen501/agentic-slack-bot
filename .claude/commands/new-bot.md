# /new-bot

Register a new Slack bot in Supabase and wire it into the stack.

## Checklist

### 1. Create Slack App
- Go to api.slack.com/apps → Create New App → From Manifest
- Enable **Event Subscriptions** → Subscribe to `app_mention`
- Enable **OAuth & Permissions** → Add `chat:write`, `app_mentions:read` scopes
- Install the app to the workspace
- Copy **Bot User OAuth Token** (`xoxb-...`), **Signing Secret**, and **App ID**

### 2. Insert Bot into Supabase

The token and signing secret go into Supabase Vault (encrypted at rest); the `bots` row stores only their ids. Vault secret names must be unique, hence the `<bot-id>` in them.

```sql
WITH token AS (SELECT vault.create_secret('xoxb-...', 'bot-<bot-id>-bot-token') AS id),       -- Bot User OAuth Token
     signing AS (SELECT vault.create_secret('<signing-secret>', 'bot-<bot-id>-signing-secret') AS id)  -- from Slack App → Basic Information
INSERT INTO bots (id, bot_token_secret_id, signing_secret_secret_id, settings, active)
SELECT
  '<bot-id>',                          -- short human-readable slug, e.g. 'data-team'
  token.id,
  signing.id,
  jsonb_build_object(
    'skills', '[]'::jsonb,                                  -- a new bot starts with no routed skill; add them in step 2b
    'admin_users', jsonb_build_array('<slack-user-id>'),    -- admin Slack user IDs (e.g. 'U08UQ1FG39S'); none = nobody may manage the bot
    'app_id', '<app-id>'                                    -- from Slack App → Basic Information (e.g. 'A08XXXXXX'); unique among active bots
  ),
  true
FROM token, signing;
```

#### 2b. Give the bot its skills

A bot answers with only the always-loaded skills (`core`, `filters`, `formatting`) until it is given routed skills. Give it all of them, or only the ones it should use:

```sql
UPDATE bots SET settings = jsonb_set(settings, '{skills}', (SELECT to_jsonb(array_agg(name ORDER BY filename)) FROM agent_skills WHERE NOT always)) WHERE id = '<bot-id>';
-- or a subset:
UPDATE bots SET settings = jsonb_set(settings, '{skills}', '["metadata", "jobs"]'::jsonb) WHERE id = '<bot-id>';
```

Always change these values by merging into `settings` (`jsonb_set`, or `settings || '{...}'`). Replacing the whole document erases the admin list and the app id.

To rotate later: `SELECT vault.update_secret(bot_token_secret_id, '<new>') FROM bots WHERE id = '<bot-id>';` (same for `signing_secret_secret_id`). No redeploy needed.

### 3. Set Slack Event Subscription URL

After `make compose-up`, get the ngrok URL:
```bash
curl http://localhost:4040/api/tunnels | jq -r '.tunnels[0].public_url'
```

Paste `https://<ngrok-url>/slack/events` into:
**Slack App → Event Subscriptions → Request URL**

Slack will send a challenge request; the receiver will respond automatically.

### 4. Verify

Mention the bot in a Slack channel — it should reply. Check logs:
```bash
docker compose logs -f receiver
docker compose logs -f worker
```

## Notes

- No env vars needed per bot — all config is in Supabase
- `settings.skills` lists the routed skills the bot may use; an empty or missing list means none. A skill added later reaches the bot only when its name is added to the list (`/add-skill`)
- Multiple bots can run against the same receiver/worker/scheduler deployment
- Admin users listed in `settings.admin_users` can manage schedules (and use the other admin tools) via the bot
- To let this bot handle data access requests (the `request_data_access` tool / `11_data_access_requests.md` skill), also insert a row per request type into `access_request_categories` (`bot_id`, `request_type`, `channel_ids`, `reviewers`) — see `src/infra/db/migrations/V2__access_request_categories.sql`. Without a matching row, the tool always refuses.
