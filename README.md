# Lumi agent starter

**Lumi**, Lumenfold's helpdesk bot, just broke. You'll build the agent that handles it end to end. It reacts to
**PipesHub** events, asks PipesHub's agents to find the company's knowledge and to act in Jira, Confluence, Slack and
Mail, and hands the code to **your coding agent**. Every step shows up live on PipesHub's hackathon page, under
**Your run**.

What's here:
- `hackathon.py`: our client for PipesHub's APIs. `me()`, `events(since)`, `verify_webhook(headers, body)`, `comment_ticket(key, body)`, `set_status(key, status)`, `agents()` and `ask(question, agent_key)` (on the official `pipeshub-sdk`). Use it as is.
- `agent.py`: yours, empty. Listening for events (webhook or polling), deciding what to do and handing off to your coding agent is what you build, in any files or language.
- `pip install -r requirements.txt`, then `cp .env.example .env` and paste the `.env` block from Setup into `.env`
  (Setup, below).

## Who does what

| Who | What |
|---|---|
| **PipesHub** | Starts a run when you post a trigger on the hackathon page, and sends your agent events. Its three agents (`triage`, `comms`, `docs`) act as your engineer: they make Slack, Mail and Confluence changes and create tickets, only when your agent asks. Ticket comments and status you can also set directly (Tickets, below). |
| **Your agent** | Your code. It reacts to each event and decides what to ask PipesHub. |
| **Your coding agent** | It fixes code and docs in **your forks**, and opens and merges the PRs with your own GitHub key and your own LLM key. |

## The flow

| # | Step | Who | How |
|---|---|---|---|
| 1 | **Trigger**: post a ready-made ticket (Tracker), mail (Mail) or alert (Chat) | you | a click on the hackathon page |
| 2 | **Event**: `ticket.created`, `email.received` or `slack.alert` | PipesHub → your agent | webhook or polling |
| 3 | **Investigate**: seen before? the fix? the owner? which code? | your agent | ask `triage` |
| 4 | **Ticket** (mail and alert only): create it, then reply in the thread or mail with its key | your agent | ask `triage` to create it, `comms` to reply |
| 5 | **Fix**: fix the code, open a PR in your fork of [lumi](https://github.com/siddhant-pipeshub/lumi) | your coding agent | GitHub |
| 6 | **Update**: comment the PR link on the ticket, move it to In Review | your agent | ask `comms` (or `triage`) |
| 7 | **Write-up**: a Wiki (Confluence) page, what was wrong and how it was fixed | your agent | ask `comms` |
| 8 | **Merge** the PR in your fork | your agent or coding agent | GitHub |
| 9 | **Event `pr.merged`**, with the diff | PipesHub → your agent | webhook or polling |
| 10 | **Docs**: which docs pages does this diff make wrong? | your agent | ask `docs` |
| 11 | **Docs fix**: PR in your fork of [lumi-docs](https://github.com/siddhant-pipeshub/lumi-docs), merged; you get `docs.merged` and the Docs tab shows your fork | your coding agent | GitHub |
| 12 | **Close**: mark the ticket Done, post a summary in the thread or mail | your agent | ask `comms` |

## Setup

1. Sign in to the hackathon page. Its first screen, **Setup**, walks you through it.
2. Fork [lumi](https://github.com/siddhant-pipeshub/lumi) and [lumi-docs](https://github.com/siddhant-pipeshub/lumi-docs),
   and enter both links on Setup.
3. `cp .env.example .env`, then paste the `.env` block from Setup into **`.env`**.
   - Tokens go **only in `.env`**. `.gitignore` keeps `.env` out of git.
   - **Never put a token in `.env.example`**. Git tracks it, so a token there is committed and pushed with your
     next commit. Leave it as it is.
   - If a token got committed, make a new one on Setup.

> **Coding agents can read your tokens.** A coding agent that runs commands without asking you (auto-approval or
> "yolo" modes, such as `opencode --auto`) can read any file your user can, also outside this repo, and that
> includes `.env`. Run it in a separate checkout or a container that has no `.env`, or keep approvals on for
> commands and file reads.

| `.env` | What |
|---|---|
| `PIPESHUB_URL` | PipesHub, for the agents API (no trailing `/api/v1`) |
| `PIPESHUB_TOKEN` | Setup: **Create my PipesHub token** (shown once, valid 7 days). For the agents API |
| `PIPESHUB_EVENTS_URL` | the events API. It ends in `/claim` |
| `PIPESHUB_EVENTS_TOKEN` | Setup: the events API token. Read-only, your own events |
| `WEBHOOK_SECRET` | Setup: the webhook's signing secret (only for webhooks) |

PipesHub asks are on us, up to the cap Setup shows, so make each one count. Your coding agent runs on your own LLM key.

PipesHub sits behind Cloudflare, which refuses Python's `urllib` default User-Agent (`403`). Use `requests`, `httpx`
or another client, or set your own `User-Agent`.

## PipesHub events

Every events call sends `Authorization: Bearer $PIPESHUB_EVENTS_TOKEN`. A wrong or missing token gets `401`.

### `GET $PIPESHUB_EVENTS_URL/api/me`

```json
{"engineer": {"name": "...", "email": "..."},
 "pipeshub_url": "https://...",
 "forks": {"app": "https://github.com/you/lumi", "docs": "https://github.com/you/lumi-docs"}}
```

### Events

Every event is `{"id": 12, "type": "slack.alert", "ts": "2026-12-12T10:04:05Z", "data": {...}}`. Ids only grow.

| `type` | `data` |
|---|---|
| `ticket.created` | `{bug, ticket: {key, summary, description, reporter, url}}` |
| `email.received` | `{bug, email: {id, thread_id, from, to, subject, body}}` |
| `slack.alert` | `{bug, message: {channel, channel_id, ts, user, text}}` |
| `pr.merged` | `{repo: "app", fork, diff, pr: {number, title, url, author, merged_at}}` |
| `docs.merged` | `{repo: "docs", fork, diff, pr: {number, title, url, author, merged_at}}` |

- Tickets your agent creates through PipesHub don't send `ticket.created`.
- `pr.merged` doesn't carry the ticket key. Put it in your PR title, or remember it yourself.

You get the events in one of two ways.

**Polling** needs no public URL:

```
GET $PIPESHUB_EVENTS_URL/api/events?since=<cursor>
→ {"events": [...], "next_cursor": "12", "has_more": false}
```

- It returns **every** event after the cursor, oldest first, 100 a page. `since=0` means from the start.
- Pass `next_cursor` back as `since` next time, and you never miss an event, however slowly you poll.
- On start, page through to the end first if you don't want to rerun old events.

**Webhook.** Put your public https URL on Setup; private addresses are refused.

- Each event is POSTed as the JSON body, with these headers:
  - `X-Hackathon-Event: <type>`
  - `X-Hackathon-Event-Id: <id>`
  - `X-Hackathon-Timestamp: <unix seconds>`
  - `X-Hackathon-Signature: sha256=<hex>`
- `<hex>` is the HMAC-SHA256 of `timestamp + "." + raw body`, keyed with your `WEBHOOK_SECRET`. To check it:
  1. recompute it over the **raw** body bytes, before you parse them;
  2. compare in constant time;
  3. refuse a timestamp more than a few minutes old.
- Answer `2xx` within **5 s**, and do the work in the background: PipesHub asks take minutes.
- A timeout, `408`, `429` or `5xx` is retried, up to 4 attempts. The same event id can arrive twice, so handle each
  id once.
- **Resend**, in the Activity log on **Your run**, sends an event again.

### Tickets

Comment on or move your own tickets directly, as your engineer (same `PIPESHUB_EVENTS_TOKEN`):

```
POST $PIPESHUB_EVENTS_URL/api/tickets/<key>/comment   {"body": "PR: https://github.com/you/lumi/pull/3"}
POST $PIPESHUB_EVENTS_URL/api/tickets/<key>/status    {"status": "In Review"}     # In Progress | In Review | Done
```

Only tickets of your current run: anything else is `404`; a bad status is `400`. You can also ask `triage` or `comms` to do it.

## PipesHub agents

The agents act as your engineer: they see only what your engineer may see, and their actions are your engineer's.
You can open your agents in PipesHub and read or change their prompts.

| Agent | Does |
|---|---|
| `triage` | Investigates across Jira, Confluence, Slack and GitHub. Creates and updates Jira tickets. |
| `comms` | Replies in Slack threads and Mail. Updates Jira tickets. Writes Confluence pages. |
| `docs` | Knows the docs repo. It only reads. |

List them with `PIPESHUB_TOKEN`, and pick the one you want by its `name`:

```
GET $PIPESHUB_URL/api/v1/agents
Authorization: Bearer $PIPESHUB_TOKEN
```

In Python: `hack.agents()`, or the SDK's `agents.list_agents()`. Each agent has a `key`, `name` and `description`.

Ask one with its key:

```
POST $PIPESHUB_URL/api/v1/agents/<agent key>/conversations/stream
Authorization: Bearer $PIPESHUB_TOKEN
Content-Type: application/json

{"query": "Have we seen 'expected dim: 768, got 1024' before?", "chatMode": "quick"}
```

The reply is a Server-Sent Events stream. There's also an official Python SDK,
[`pipeshub-sdk`](https://pypi.org/project/pipeshub-sdk/): `agents.stream_agent_conversation(agent_key=..., query=..., chat_mode="quick")`.

Things we learned the hard way:

- **Stream it.** An agent run takes one to three minutes. A plain request that stays silent that long is cut at
  100 s by the proxy in front of PipesHub. Set your client's timeout to about 10 minutes.
- **The answer is in the root `RUN_FINISHED` event** (older servers send `complete`).
  - Its JSON data, sometimes wrapped in `"result"`, has `conversation.messages`.
  - Take the last message whose `messageType` is `bot_response`. It has `content` and `citations`.
- **The stream may stay open after `RUN_FINISHED`: stop reading at the root `RUN_FINISHED`.** Don't wait for the
  stream to close: that can take until your timeout, and a retry spends another ask.
- **Skip events from a sub-agent.** Their data has a `parentRunId`, or a `runId` other than the one in the first
  `RUN_STARTED`. The run goes on after them.
- **If the stream stalls, read the saved conversation.** Early on, a `CUSTOM` event named `conversation_created`
  carries `value.conversationId`. While the run goes on, PipesHub has saved only your question; its answer is saved
  as a `bot_response` message when the run ends. Reading it is not an ask:

  ```
  GET $PIPESHUB_URL/api/v1/agents/<agent key>/conversations/<conversationId>
  Authorization: Bearer $PIPESHUB_TOKEN
  ```

  It returns `{"conversation": {"status", "messages"}}`; sort `messages` by `createdAt`. `status` is `Inprogress`,
  `Complete`, `Failed` or `Stopped`. `hack.ask()` does all this for you: it returns at the root `RUN_FINISHED`, or at the first
  saved answer, read every 2 seconds.
- **`RUN_ERROR`** (older: `error`) means the run failed.
- **No `<` or `>` in the query.** PipesHub refuses a query that looks like HTML. Replace them, in emails, logs and
  code, with look-alikes such as `‹ ›`.
- **Name things exactly** when you ask it to act: the Jira key, the Slack channel id and message `ts`, the mail id. It
  doesn't guess well.

## Start again

**Reset my run**, on the hackathon page, clears your timeline and your tickets, mail and alerts. Your forks are yours to reset:

```bash
git remote add upstream https://github.com/siddhant-pipeshub/lumi.git   # once; lumi-docs.git in your docs fork
git fetch upstream && git reset --hard upstream/main && git push -f
```
