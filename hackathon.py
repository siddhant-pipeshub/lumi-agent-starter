"""Our client for PipesHub's hackathon APIs, in one class. Use it as is; your agent goes in agent.py.

    from hackathon import Hackathon
    hack = Hackathon()                      # reads .env
    hack.me()                               # your engineer and forks
    hack.agents()                           # your PipesHub agents: [{key, name, description}]
    hack.events(since)                      # every event after the cursor: {events, next_cursor, has_more}
    hack.verify_webhook(headers, body)      # True when a webhook really came from PipesHub
    hack.comment_ticket("HELP-12", "PR: https://github.com/me/lumi/pull/3")   # comment on your own ticket
    hack.set_status("HELP-12", "In Review")                                   # In Progress | In Review | Done
    hack.ask("Have we seen 'expected dim: 768, got 1024' before?", agent_key)   # {"answer": ..., "citations": [...]}

Listening for events (a webhook server or a polling loop) and deciding what to do with each one is yours to write.

PipesHub acts as your engineer: it sees only what they may see, and its Jira, Confluence, Slack and Mail actions
act as them. Each ask() takes a minute or two.
"""
import hashlib
import hmac
import json
import os
import queue
import threading
import time
from pathlib import Path
from urllib.parse import quote

import requests
from pipeshub_sdk import Pipeshub, models

# .env: KEY=value lines, "#" comments. Values already in the environment win.
if Path(".env").exists():
    for line in Path(".env").read_text().splitlines():
        line = line.split(" #", 1)[0].strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

ASK_TIMEOUT = 600  # seconds: the longest an ask() waits for its answer
ASK_POLL = 2       # seconds between reads of the saved conversation while the run goes on


class Hackathon:
    def __init__(self):
        self.pipeshub_url = os.environ["PIPESHUB_URL"].rstrip("/")   # no trailing /api/v1
        self.pipeshub_token = os.environ["PIPESHUB_TOKEN"]
        self.events_url = os.environ["PIPESHUB_EVENTS_URL"].rstrip("/")   # ends in /claim
        self.events_token = os.environ["PIPESHUB_EVENTS_TOKEN"]
        self.webhook_secret = os.environ.get("WEBHOOK_SECRET", "")   # only needed for webhooks

    # ---- PipesHub: the one call that does the work ------------------------------------------------------------

    def _pipeshub(self, **kwargs) -> Pipeshub:
        auth = models.Security(bearer_auth=self.pipeshub_token)
        return Pipeshub(server_url=self.pipeshub_url + "/api/v1", security=auth, **kwargs)

    def agents(self) -> list[dict]:
        """Your engineer's PipesHub agents, from the SDK's agents.list_agents(): [{key, name, description}].
        Pick the one you want and pass its key to ask()."""
        with self._pipeshub() as ps:
            res = ps.agents.list_agents(limit=100)
        return [{"key": a.key, "name": a.name, "description": a.description} for a in res.agents]

    def ask(self, question: str, agent: str) -> dict:
        """Ask one of your engineer's PipesHub agents, or have it act. agent: its key from agents() (or its name).

        Returns {"answer": str, "citations": [{"title", "url", "text"}]}. Takes a minute or two.
        """
        if not _is_key(agent):
            by_name = {a["name"]: a["key"] for a in self.agents()}
            if agent not in by_name:
                raise ValueError(f"No PipesHub agent named {agent!r}: you have {sorted(by_name)}")
            agent = by_name[agent]
        # PipesHub refuses a query that looks like HTML, so angle brackets (emails, logs, code) become look-alikes.
        question = question.replace("<", "‹").replace(">", "›")
        # Agent runs take minutes; the SDK's default timeout is shorter.
        with self._pipeshub(timeout_ms=600_000) as ps:
            # Streamed, so the reply starts at once: a proxy that cuts a silent request (Cloudflare: 100 s) keeps
            # the connection while the agent works.
            with ps.agents.stream_agent_conversation(agent_key=agent, query=question, chat_mode="quick") as events:
                payload = self._wait_for_answer(events, agent)
        return _answer(payload)

    def _wait_for_answer(self, events, agent_key: str) -> dict:
        """The saved conversation, from whichever comes first: the root RUN_FINISHED on the stream, or the answer
        PipesHub saved, read every ASK_POLL seconds once the stream named the conversation. PipesHub may keep the
        stream open after RUN_FINISHED, and a stream can break while the run still finishes."""
        done, conv = queue.Queue(), {}

        def read():
            try:
                done.put((True, _final_payload(events, conv)))
            except Exception as e:  # noqa: BLE001 - raised below, in the caller's thread
                done.put((False, e))
        threading.Thread(target=read, daemon=True).start()
        deadline, broke = time.monotonic() + ASK_TIMEOUT, None
        while time.monotonic() < deadline:
            try:
                ok, value = done.get(timeout=ASK_POLL)
                if ok:
                    return value
                if isinstance(value, AgentError) or not conv.get("id"):
                    raise value
                broke = value  # the stream ended without the answer: the saved conversation may still get it
            except queue.Empty:
                pass
            saved = conv.get("id") and self._saved_conversation(agent_key, conv["id"])
            if saved:
                return saved
        raise broke or TimeoutError(f"No answer from PipesHub in {ASK_TIMEOUT} s")

    def _saved_conversation(self, agent_key: str, conversation_id: str) -> dict | None:
        """{"conversation"} once PipesHub has saved the agent's answer, else None. A GET: it is not an ask."""
        try:
            url = f"{self.pipeshub_url}/api/v1/agents/{quote(agent_key)}/conversations/{quote(conversation_id)}"
            r = requests.get(url, headers={"Authorization": f"Bearer {self.pipeshub_token}"}, timeout=30)
            r.raise_for_status()
            conv = r.json().get("conversation") or {}
        except (requests.RequestException, ValueError, AttributeError):
            return None  # read it again next time
        if conv.get("status") in ("Failed", "Stopped"):
            raise AgentError(f"PipesHub agent error: {conv.get('failReason') or conv['status']}")
        msgs = sorted(conv.get("messages") or [], key=lambda m: m.get("createdAt") or "")  # PipesHub sends newest first
        if not any(m.get("messageType") == "bot_response" for m in msgs):
            return None  # still running: PipesHub saves only the question until the run ends
        return {"conversation": dict(conv, messages=msgs)}

    # ---- PipesHub events ---------------------------------------------------------------------------------------

    def me(self) -> dict:
        """{engineer: {name, email}, pipeshub_url, pipeshub_token_hint, forks: {app, docs}}"""
        return self._get("/api/me").json()

    def events(self, since: str | int = 0) -> dict:
        """Every event after the cursor, oldest first: {events: [{id, type, ts, data}], next_cursor, has_more}.

        Pass next_cursor back as since next time; 0 means from the start. 100 events a page.
        """
        return self._get("/api/events", params={"since": since}).json()

    def comment_ticket(self, key: str, body: str) -> dict:
        """Comment on one of your own tickets, as your engineer. {key, comment_id}"""
        return self._post(f"/api/tickets/{key}/comment", {"body": body}).json()

    def set_status(self, key: str, status: str) -> dict:
        """Move one of your own tickets to "In Progress", "In Review" or "Done", as your engineer. {key, status}"""
        return self._post(f"/api/tickets/{key}/status", {"status": status}).json()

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

    def _post(self, path: str, body: dict) -> requests.Response:
        """One POST to PipesHub's events API with PIPESHUB_EVENTS_TOKEN. Raises on an error answer."""
        r = requests.post(self.events_url + path, json=body, timeout=30,
                          headers={"Authorization": f"Bearer {self.events_token}"})
        r.raise_for_status()
        return r

    def _get(self, path: str, **kwargs) -> requests.Response:
        """One call to PipesHub's events API with PIPESHUB_EVENTS_TOKEN. Raises on an error answer."""
        r = requests.get(self.events_url + path, timeout=30,
                         headers={"Authorization": f"Bearer {self.events_token}"}, **kwargs)
        r.raise_for_status()
        return r


# ---- reading PipesHub's stream ------------------------------------------------------------------------------------

def _is_key(agent: str) -> bool:
    return len(agent) == 36 and agent.count("-") == 4  # agent keys are UUIDs


class AgentError(RuntimeError):
    """The PipesHub agent's run failed (RUN_ERROR, or a Failed conversation)."""


def _final_payload(events, conv: dict | None = None) -> dict:
    """The root run's payload: the one carrying the saved conversation. Raises on an agent error.

    Returns at the root RUN_FINISHED, without waiting for the stream to close: PipesHub may keep it open. Sets
    conv["id"] when the stream names the conversation. PipesHub 1.3 streams AG-UI events (RUN_FINISHED, RUN_ERROR);
    older servers sent complete/error.
    """
    root = None
    for e in events:
        try:
            data = json.loads(e.data) if isinstance(e.data, str) else e.data
        except ValueError:
            data = None
        data = data if isinstance(data, dict) else {}
        kind = e.event or data.get("type") or ""
        if kind == "CUSTOM" and data.get("name") == "conversation_created" and conv is not None:
            conv["id"] = str((data.get("value") or {}).get("conversationId") or "") or None
        if kind not in ("RUN_STARTED", "error", "RUN_ERROR", "complete", "RUN_FINISHED"):
            continue
        if data.get("parentRunId") or data.get("parent_run_id"):
            continue  # a sub-agent's frame: its parent gets it as a tool result, the run goes on
        run = data.get("runId")
        if kind == "RUN_STARTED":
            root = root or run  # the first run to start is the root
            continue
        if root and run and run != root:
            continue  # another run's end: a sub-agent's
        if kind in ("error", "RUN_ERROR"):
            raise AgentError(f"PipesHub agent error: {e.data}")
        payload = data.get("result", data)  # AG-UI wraps the payload in "result"
        if isinstance(payload, dict) and "conversation" in payload:  # a root RUN_FINISHED without one is no answer
            return payload
    raise RuntimeError("PipesHub closed the stream before the agent finished")


def _answer(payload: dict) -> dict:
    """{"answer", "citations"} from the last bot message of the saved conversation."""
    msgs = (payload.get("conversation") or {}).get("messages") or []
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
