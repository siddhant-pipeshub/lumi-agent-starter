"""Everything you need to talk to PipesHub and the hackathon portal, in one class.

    from hackathon import Hackathon
    hack = Hackathon()                      # reads .env
    hack.me()                               # your engineer, agent keys and forks
    hack.ask("Have we seen 'expected dim: 768, got 1024' before?")   # {"answer": ..., "citations": [...]}
    hack.latest_event()                     # the latest event, or None
    hack.verify_webhook(headers, body)      # True when a webhook really came from the portal

PipesHub acts as your engineer: it sees only what they may see, and its Jira, Confluence, Slack and Mail actions
act as them. Each ask() takes a minute or two.
"""
import hashlib
import hmac
import json
import os
import time
from pathlib import Path

import requests
from pipeshub_sdk import Pipeshub, models

# .env: KEY=value lines, "#" comments. Values already in the environment win.
if Path(".env").exists():
    for line in Path(".env").read_text().splitlines():
        line = line.split(" #", 1)[0].strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


class Hackathon:
    def __init__(self):
        self.pipeshub_url = os.environ["PIPESHUB_URL"].rstrip("/")   # no trailing /api/v1
        self.pipeshub_token = os.environ["PIPESHUB_TOKEN"]
        self.portal_url = os.environ["PORTAL_URL"].rstrip("/")       # ends in /claim
        self.portal_token = os.environ["PORTAL_TOKEN"]
        self.webhook_secret = os.environ.get("WEBHOOK_SECRET", "")   # only needed for webhooks
        self.agents = None  # {"triage": key, "comms": key, "docs": key}, from me() on the first ask()

    # ---- the portal -------------------------------------------------------------------------------------------

    def portal(self, method: str, path: str, **kwargs) -> requests.Response:
        """One call to the portal's API with your portal token. Raises on an error answer."""
        r = requests.request(method, self.portal_url + path, timeout=30,
                             headers={"Authorization": f"Bearer {self.portal_token}"}, **kwargs)
        r.raise_for_status()
        return r

    def me(self) -> dict:
        """{engineer: {name, email}, pipeshub_url, pipeshub_token_hint, agents: {triage, comms, docs},
        forks: {app, docs}}"""
        return self.portal("GET", "/api/me").json()

    def latest_event(self) -> dict | None:
        """The latest event, {id, type, ts, data}, or None when there is none yet.

        Only the LATEST one: two events between two calls and you see only the second. Webhooks get every event.
        """
        r = self.portal("GET", "/api/events/latest")
        return None if r.status_code == 204 else r.json()

    def verify_webhook(self, headers, body: bytes, tolerance: int = 300) -> bool:
        """True when a webhook POST was signed with your WEBHOOK_SECRET in the last 5 minutes.

        X-Hackathon-Signature is "sha256=" + hex HMAC-SHA256(secret, X-Hackathon-Timestamp + "." + raw body).
        Pass the raw body bytes, before any JSON parsing.
        """
        h = {k.lower(): v for k, v in headers.items()}
        ts, sig = h.get("x-hackathon-timestamp", ""), h.get("x-hackathon-signature", "")
        if not self.webhook_secret or not ts.isdigit() or abs(time.time() - int(ts)) > tolerance:
            return False  # no secret set, or a missing or stale timestamp (a replay)
        mac = hmac.new(self.webhook_secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, "sha256=" + mac)

    def comment_ticket(self, key: str, body: str) -> None:
        """FALLBACK: comment on one of your own tickets through the portal's REST API.

        The intended way is ask(..., agent="triage") and let PipesHub's Jira action do it. Use this only if
        that fails. It works on your own tickets only, and only while the organisers leave it switched on.
        """
        self.portal("POST", f"/api/tickets/{key}/comment", json={"body": body})

    def set_ticket_status(self, key: str, status: str) -> None:
        """FALLBACK: move one of your own tickets to "In Progress", "In Review" or "Done". See comment_ticket()."""
        self.portal("POST", f"/api/tickets/{key}/status", json={"status": status})

    # ---- PipesHub ---------------------------------------------------------------------------------------------

    def ask(self, question: str, agent: str = "triage") -> dict:
        """Ask one of your engineer's PipesHub agents, or have it act: "triage", "comms" or "docs".

        Returns {"answer": str, "citations": [{"title", "url", "text"}]}. Takes a minute or two.
            triage: investigates (Jira, Confluence, Slack, GitHub) and creates or updates Jira tickets
            comms:  Slack, Mail and Confluence write-ups
            docs:   the docs repo
        """
        if self.agents is None:
            self.agents = self.me()["agents"]
        # PipesHub refuses a query that looks like HTML, so angle brackets (emails, logs, code) become look-alikes.
        question = question.replace("<", "‹").replace(">", "›")
        auth = models.Security(bearer_auth=self.pipeshub_token)

        # Agent runs take minutes; the SDK's default timeout is shorter.
        with Pipeshub(server_url=self.pipeshub_url + "/api/v1", security=auth, timeout_ms=600_000) as ps:
            # Streamed, so the reply starts at once: a proxy that cuts a silent request (Cloudflare: 100 s) keeps
            # the connection while the agent works. Only the last event matters: the saved conversation.
            # PipesHub 1.3 streams AG-UI events (RUN_FINISHED, RUN_ERROR); older servers sent complete/error.
            done = None
            with ps.agents.stream_agent_conversation(
                agent_key=self.agents[agent], query=question, chat_mode="quick",
            ) as events:
                for e in events:
                    if e.event not in ("error", "RUN_ERROR", "complete", "RUN_FINISHED"):
                        continue
                    try:
                        data = json.loads(e.data) if isinstance(e.data, str) else (e.data or {})
                    except ValueError:
                        data = {}
                    if isinstance(data, dict) and data.get("parentRunId"):
                        continue  # a sub-agent's frame: its parent gets it as a tool result, the run goes on
                    if e.event in ("error", "RUN_ERROR"):
                        raise RuntimeError(f"PipesHub agent error: {e.data}")
                    if isinstance(data, dict):
                        data = data.get("result", data)  # AG-UI wraps the payload in "result"
                    if isinstance(data, dict) and "conversation" in data:  # a root RUN_FINISHED without one is no answer
                        done = data
        if done is None:
            raise RuntimeError("PipesHub closed the stream before the agent finished")

        msgs = (done.get("conversation") or {}).get("messages") or []
        bots = [m for m in msgs if m.get("messageType") == "bot_response"]
        if not bots:
            return {"answer": json.dumps(msgs)[-2000:], "citations": []}
        citations = []
        for c in bots[-1].get("citations") or []:
            doc = c.get("citationData") or c.get("citationId")  # the cited passage, when PipesHub filled it in
            if isinstance(doc, dict):
                md = doc.get("metadata") or {}
                citations.append({"title": md.get("recordName"), "url": md.get("webUrl"), "text": doc.get("content")})
        return {"answer": bots[-1].get("content") or "", "citations": citations}
