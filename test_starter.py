"""Checks hackathon.py without calling PipesHub:  python -m unittest"""
import hashlib
import hmac
import json
import os
import threading
import time
import unittest
from unittest import mock

os.environ.update(PIPESHUB_URL="https://ph.example", PIPESHUB_TOKEN="t", PIPESHUB_EVENTS_URL="https://ph.example/claim",
                  PIPESHUB_EVENTS_TOKEN="e", WEBHOOK_SECRET="s3cret")
from hackathon import Hackathon  # noqa: E402


def signed(body: bytes, secret="s3cret", ts=None) -> dict:
    ts = str(int(time.time()) if ts is None else ts)
    mac = hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    return {"X-Hackathon-Timestamp": ts, "X-Hackathon-Signature": "sha256=" + mac}


class Webhook(unittest.TestCase):
    def test_signature(self):
        h, b = Hackathon(), b'{"id": 1}'
        self.assertTrue(h.verify_webhook(signed(b), b))
        self.assertFalse(h.verify_webhook(signed(b, secret="wrong"), b))
        self.assertFalse(h.verify_webhook(signed(b, ts=int(time.time()) - 3600), b))  # a replay
        self.assertFalse(h.verify_webhook(signed(b), b + b" "))


class Events(unittest.TestCase):
    def test_events_passes_the_cursor_and_token(self):
        page = {"events": [], "next_cursor": "7", "has_more": False}
        with mock.patch("hackathon.requests.get") as get:
            get.return_value.json.return_value = page
            self.assertEqual(Hackathon().events("5"), page)
        url, kw = get.call_args.args[0], get.call_args.kwargs
        self.assertEqual(url, "https://ph.example/claim/api/events")
        self.assertEqual(kw["params"], {"since": "5"})
        self.assertEqual(kw["headers"], {"Authorization": "Bearer e"})


class Tickets(unittest.TestCase):
    def test_comment_and_status(self):
        with mock.patch("hackathon.requests.post") as post:
            post.return_value.json.return_value = {"ok": True}
            Hackathon().set_status("HELP-1", "In Review")
            self.assertEqual(post.call_args.args[0], "https://ph.example/claim/api/tickets/HELP-1/status")
            self.assertEqual(post.call_args.kwargs["json"], {"status": "In Review"})
            Hackathon().comment_ticket("HELP-1", "hi")
            self.assertEqual(post.call_args.args[0], "https://ph.example/claim/api/tickets/HELP-1/comment")


KEY = "0b8c3a52-6f1e-4c9a-9d7e-2a4b6c8d0e1f"  # an agent key: a UUID
BOT = {"messageType": "bot_response", "content": "Yes, HELP-3.", "createdAt": "2026-12-11T10:01:00Z", "citations": [
    {"citationData": {"content": "dim 768", "metadata": {"recordName": "SRE-7", "webUrl": "https://j/SRE-7"}}}]}
ANSWER = {"answer": "Yes, HELP-3.", "citations": [{"title": "SRE-7", "url": "https://j/SRE-7", "text": "dim 768"}]}
CREATED = ("CUSTOM", json.dumps({"type": "CUSTOM", "name": "conversation_created", "value": {"conversationId": "c9"}}))


class Ask(unittest.TestCase):
    """ask() offline: the SDK is a fake that replays events and then, like PipesHub at times, keeps the stream open."""

    def setUp(self):
        self.hold = threading.Event()  # set: the fake stream closes
        self.addCleanup(self.hold.set)

    def ask(self, *events, saved=None, stays_open=True):
        def frames():
            for name, data in events:
                yield mock.Mock(event=name, data=data)
            if stays_open:
                self.hold.wait(30)
        ps = mock.MagicMock()
        ps.__enter__.return_value = ps
        ps.agents.stream_agent_conversation.return_value.__enter__.return_value = frames()
        running = {"status": "Inprogress", "messages": [{"messageType": "user_query", "content": "seen?"}]}
        with mock.patch("hackathon.Pipeshub", return_value=ps), mock.patch("hackathon.ASK_POLL", 0.01), \
                mock.patch("hackathon.requests.get") as get:
            get.return_value.json.return_value = {"conversation": saved or running}
            start = time.monotonic()
            try:
                return Hackathon().ask("seen <this>?", KEY), get
            finally:
                self.assertLess(time.monotonic() - start, 5)  # never waits for the stream to close
                call = ps.agents.stream_agent_conversation.call_args.kwargs
                self.assertEqual((call["agent_key"], call["query"]), (KEY, "seen ‹this›?"))  # angle brackets swapped

    def test_returns_at_the_root_run_finished_while_the_stream_stays_open(self):
        sub = {"result": {"conversation": {"messages": []}}}
        out, _ = self.ask(
            ("RUN_STARTED", json.dumps({"runId": "r"})),
            ("RUN_STARTED", json.dumps({"runId": "s1", "parentRunId": "r"})),
            ("RUN_FINISHED", json.dumps(dict(sub, runId="s1", parentRunId="r"))),  # a sub-agent's, marked
            ("RUN_FINISHED", json.dumps(dict(sub, runId="s2"))),                    # a sub-agent's, another run id
            ("RUN_FINISHED", json.dumps({"runId": "r", "result": {"conversation": {"messages": [
                {"messageType": "user_query"}, BOT]}}})))
        self.assertEqual(out, ANSWER)

    def test_reads_the_saved_answer_when_the_stream_never_finishes(self):
        saved = {"status": "Complete", "messages": [BOT, {"messageType": "user_query", "createdAt": "2026-12-11T10:00:00Z"}]}
        out, get = self.ask(("RUN_STARTED", json.dumps({"runId": "r"})), CREATED, saved=saved)
        self.assertEqual(out, ANSWER)
        self.assertEqual(get.call_args.args[0], f"https://ph.example/api/v1/agents/{KEY}/conversations/c9")
        self.assertEqual(get.call_args.kwargs["headers"], {"Authorization": "Bearer t"})

    def test_reads_the_saved_answer_when_the_stream_closes_early(self):
        out, _ = self.ask(CREATED, saved={"status": "Complete", "messages": [BOT]}, stays_open=False)
        self.assertEqual(out, ANSWER)

    def test_errors(self):
        with self.assertRaisesRegex(RuntimeError, "agent error"):
            self.ask(("RUN_ERROR", json.dumps({"message": "boom"})))
        with self.assertRaisesRegex(RuntimeError, "agent error: rate limited"):
            self.ask(CREATED, saved={"status": "Failed", "failReason": "rate limited", "messages": []})
        with self.assertRaisesRegex(RuntimeError, "before the agent finished"):
            self.ask(("RUN_STARTED", "{}"), stays_open=False)


if __name__ == "__main__":
    unittest.main()
