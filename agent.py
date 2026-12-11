"""Your agent. Each portal event calls one function below; filling them in is your part of the hackathon.

    python agent.py            # webhook: listens on :8080, POST /webhook
    python agent.py --poll     # no public URL? ask the portal for the latest event every 10 s

Out of the box every function only logs its event, so you can check the wiring before writing anything.
"""
import argparse
import json
import threading
import time
import traceback

from flask import Flask, abort, request

from hackathon import Hackathon

hack = Hackathon()


# ---- 1. A bug report arrives (you started it in the portal's Tracker, Mail or Chat) -------------------------------

def on_ticket_created(data: dict) -> None:
    """A ticket in the Tracker: data = {bug, ticket: {key, summary, description, reporter, url}}.

    3. Investigate: hack.ask("seen before? the fix? the owner? which code?", agent="triage")
    5. Hand the ticket and what PipesHub found to YOUR coding agent: it fixes the code and opens a PR in YOUR
       fork of lumi (hack.me()["forks"]["app"]), with your own GitHub key.
    6. hack.ask("comment <PR link> on <key> and move it to In Review", agent="triage")
    7. hack.ask("write a Confluence page: what was wrong and how it was fixed", agent="comms")
    8. Merge the PR in your fork. That sends you pr.merged.
    """
    print("TODO ticket.created", data["ticket"]["key"], data["ticket"]["summary"])


def on_email_received(data: dict) -> None:
    """A mail to your engineer: data = {bug, email: {id, thread_id, from, to, subject, body}}.

    3. Investigate with PipesHub, as in on_ticket_created().
    4. There is no ticket yet: hack.ask("create a ticket for this ... and reply to the email with its key",
       agent="triage"). Tickets the agent creates don't send ticket.created.
    5-8. Fix, update the ticket, write it up and merge, as in on_ticket_created().
    """
    print("TODO email.received", data["email"]["from"], data["email"]["subject"])


def on_slack_alert(data: dict) -> None:
    """An alert in Chat: data = {bug, message: {channel, channel_id, ts, user, text}}.

    3. Investigate with PipesHub, as in on_ticket_created().
    4. There is no ticket yet: have PipesHub create one and reply in the alert's thread with its key.
    5-8. Fix, update the ticket, write it up and merge, as in on_ticket_created().
    """
    print("TODO slack.alert", data["message"]["channel"], data["message"]["text"][:80])


# ---- 2. Your fix is merged in your lumi fork ------------------------------------------------------------------------

def on_pr_merged(data: dict) -> None:
    """data = {repo: "app", fork, pr: {number, title, url, author, merged_at}, diff}.

    10. hack.ask(f"which lumi-docs pages does this change make wrong?\\n{data['diff']}", agent="docs")
    11. YOUR coding agent fixes those pages in YOUR fork of lumi-docs (hack.me()["forks"]["docs"]), opens a PR
        and merges it. That sends you docs.merged, and the portal's Docs page shows your fork.
    The event doesn't carry the ticket key: put it in your PR title, or remember it yourself.
    """
    print("TODO pr.merged", data["pr"]["url"])


# ---- 3. Your docs fix is merged in your lumi-docs fork ----------------------------------------------------------------

def on_docs_merged(data: dict) -> None:
    """data = {repo: "docs", fork, pr: {number, title, url, author, merged_at}, diff}.

    12. Close: hack.ask("mark <key> Done and post a summary in the thread / email", agent="triage" or "comms")
    """
    print("TODO docs.merged", data["pr"]["url"])


HANDLERS = {
    "ticket.created": on_ticket_created,
    "email.received": on_email_received,
    "slack.alert": on_slack_alert,
    "pr.merged": on_pr_merged,
    "docs.merged": on_docs_merged,
}


def handle(event: dict) -> None:
    print(f"== event {event['id']} {event['type']} at {event['ts']}")
    handler = HANDLERS.get(event["type"])
    if handler is None:
        print("   no handler for", event["type"], json.dumps(event["data"])[:200])
    else:
        handler(event["data"])


# ---- Getting the events in: webhook or polling (nothing to change below) ------------------------------------------

app = Flask(__name__)
seen: set[int] = set()  # the portal retries a delivery: run each event once
lock = threading.Lock()


@app.post("/webhook")
def webhook():
    body = request.get_data()  # verify the raw bytes, before parsing
    if not hack.verify_webhook(request.headers, body):
        abort(401)
    event = json.loads(body)
    with lock:
        new = event["id"] not in seen
        seen.add(event["id"])
    if new:
        # Answer at once and work in the background: the portal doesn't wait minutes for your agent.
        threading.Thread(target=handle, args=(event,), daemon=True).start()
    return "", 204


def poll(every: int) -> None:
    last = hack.latest_event()  # don't rerun what happened before you started
    last_id = last and last["id"]
    print(f"polling every {every} s; latest event so far: {last_id}")
    while True:
        time.sleep(every)
        event = hack.latest_event()
        if event and event["id"] != last_id:
            last_id = event["id"]
            try:
                handle(event)  # one at a time: a new event waits until this one is done
            except Exception:
                traceback.print_exc()  # a bug in a handler shouldn't stop the polling


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--poll", action="store_true", help="poll the latest event instead of receiving webhooks")
    ap.add_argument("--every", type=int, default=10, help="seconds between polls")
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()
    if a.poll:
        poll(a.every)
    else:
        if not hack.webhook_secret:
            raise SystemExit("WEBHOOK_SECRET is empty: copy it from the portal's Setup page (step 3)")
        app.run(host="0.0.0.0", port=a.port)
