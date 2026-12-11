# Lumi agent starter

**Lumi**, Lumenfold's helpdesk bot, just broke. You'll build the agent that handles it end to end: it reacts to
events from the hackathon portal, uses **PipesHub** to find the company's knowledge and to act in Jira, Confluence,
Slack and Mail, and hands the code to **your coding agent**. Every step shows up live on the portal's Home page.

## The flow

1. **Trigger.** In the portal you post a ready-made ticket (Tracker), send a ready-made mail (Mail) or post a
   ready-made alert (Chat).
2. **Event.** Your agent gets it, by webhook or by polling.
3. **Investigate.** Ask PipesHub: seen before? the fix? the owner? which code?
4. **Ticket.** From a mail or an alert, ask PipesHub to create the ticket and reply in the thread or mail with its key.
5. **Fix.** Your coding agent fixes the code and opens a PR in **your fork** of
   [lumi](https://github.com/siddhant-pipeshub/lumi).
6. **Update.** Ask PipesHub to comment the PR link on the ticket and move it to In Review.
7. **Write-up.** Ask PipesHub to write a Wiki (Confluence) page: what was wrong and how it was fixed.
8. **Merge.** Your agent merges the PR in your fork, with your own GitHub key.
9. **Event `pr.merged`,** with the diff.
10. **Docs.** Send PipesHub the diff and ask which docs pages are now wrong.
11. **Docs fix.** Your coding agent opens a PR in your fork of
    [lumi-docs](https://github.com/siddhant-pipeshub/lumi-docs) and merges it. You get `docs.merged`, and the
    portal's Docs page shows your fork.
12. **Close.** Ask PipesHub to mark the ticket Done and post a summary in the thread or mail.

`agent.py` has one function per event, with these steps in its docstring. They only log for now: **filling them
in is the hackathon.**

## Setup

Fork [lumi](https://github.com/siddhant-pipeshub/lumi) and [lumi-docs](https://github.com/siddhant-pipeshub/lumi-docs)
and enter both links on the portal's **Setup** page (the first screen after you sign in). Then:

```bash
uv venv && uv pip install -r requirements.txt          # or: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
. .venv/bin/activate
cp .env.example .env                                    # fill it in from the portal's Setup page
python -m unittest                                      # checks the wiring; calls nothing
```

| `.env` | From |
|---|---|
| `PIPESHUB_URL` | the portal |
| `PIPESHUB_TOKEN` | the portal's Setup page, step 4: **Create my PipesHub token** (shown once, valid 7 days) |
| `PORTAL_URL`, `PORTAL_TOKEN` | the portal's Setup page, step 5 (the `.env` block) |
| `WEBHOOK_SECRET` | the portal's Setup page, step 3, only for webhooks |

Your **coding agent** runs on **your own LLM key** (Claude Code, Codex, aider, pi, your own...). PipesHub asks are on
us, up to the cap the portal shows, so make each one count.

## Run

```bash
python agent.py            # webhook: POST /webhook on :8080
python agent.py --poll     # polling
```

- **Webhook.** Put your public https URL, ending in `/webhook`, on the portal's Setup page (step 3). A tunnel or a reverse
  proxy in front of port 8080 is fine; private addresses are refused. Every event is delivered and signed:
  `X-Hackathon-Signature` is `sha256=` + the hex HMAC-SHA256 of `X-Hackathon-Timestamp + "." + body` with your
  `WEBHOOK_SECRET`. `agent.py` checks it for you.
- **Polling** needs no public URL, but the portal returns **only the latest event**. If two arrive between polls,
  you see the second one only.

## `hackathon.py`

One class, `Hackathon`:

| Call | Does |
|---|---|
| `ask(question, agent="triage")` | asks a PipesHub agent, or has it act. Returns `{"answer", "citations"}`. A minute or two. |
| `me()` | your engineer, your three agent keys and your forks |
| `latest_event()` | the latest event, or `None` |
| `verify_webhook(headers, body)` | `True` when a webhook really came from the portal |
| `comment_ticket(key, body)`, `set_ticket_status(key, status)` | **fallback only**, see below |

| Agent | Does |
|---|---|
| `triage` | investigates (Jira, Confluence, Slack, GitHub); creates and updates Jira tickets |
| `comms` | Slack, Mail and Confluence write-ups |
| `docs` | knows the docs repo |

PipesHub acts as your engineer: it sees only what they may see, and its actions are theirs. You can open your
agents in PipesHub and change their prompts.

**The ticket fallback.** The intended way to comment on and move tickets is to ask PipesHub (`triage`) to do it with
its Jira actions. `comment_ticket()` and `set_ticket_status()` call the portal's REST API directly, only on your own
tickets, and only while the organisers leave them on. Use them if an action lets you down, not instead of PipesHub.

## Start again

The portal's **Reset my run** clears your timeline and your tickets, mail and alerts. Your forks are yours to reset:

```bash
git remote add upstream https://github.com/siddhant-pipeshub/lumi.git   # once; lumi-docs.git in your docs fork
git fetch upstream && git reset --hard upstream/main && git push -f
```
