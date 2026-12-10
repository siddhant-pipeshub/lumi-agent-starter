"""Checks the starter's wiring without calling PipesHub or the portal:  python -m unittest"""
import hashlib
import hmac
import json
import os
import time
import unittest
from unittest import mock

os.environ.update(PIPESHUB_URL="https://ph.example", PIPESHUB_TOKEN="t", PORTAL_URL="https://portal.example/claim",
                  PORTAL_TOKEN="p", WEBHOOK_SECRET="s3cret")
import agent  # noqa: E402

SAMPLES = {  # one event of each type, shaped as the portal sends them
    "ticket.created": {"bug": 1, "ticket": {"key": "HELP-1", "summary": "Lumi stopped answering", "description": "",
                                            "reporter": "x", "url": "u"}},
    "email.received": {"bug": 2, "email": {"id": "m1", "thread_id": "t1", "from": "a@b", "to": "c@d",
                                           "subject": "Lumi is down", "body": "help"}},
    "slack.alert": {"bug": 1, "message": {"channel": "lumi-alerts", "channel_id": "C1", "ts": "1.2", "user": "U1",
                                          "text": "Vector dimension error"}},
    "pr.merged": {"repo": "app", "fork": "me/lumi", "pr": {"number": 1, "title": "fix", "url": "u", "author": "me",
                                                           "merged_at": "now"}, "diff": "--- a"},
    "docs.merged": {"repo": "docs", "fork": "me/lumi-docs", "pr": {"number": 2, "title": "docs", "url": "u",
                                                                   "author": "me", "merged_at": "now"}, "diff": "--- a"},
}


def signed(body: bytes, secret="s3cret", ts=None) -> dict:
    ts = str(int(time.time()) if ts is None else ts)
    mac = hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    return {"X-Hackathon-Event": "x", "X-Hackathon-Timestamp": ts, "X-Hackathon-Signature": "sha256=" + mac}


class VerifyWebhook(unittest.TestCase):
    body = b'{"id": 1}'

    def test_good_signature(self):
        self.assertTrue(agent.hack.verify_webhook(signed(self.body), self.body))

    def test_header_case_does_not_matter(self):
        h = {k.lower(): v for k, v in signed(self.body).items()}
        self.assertTrue(agent.hack.verify_webhook(h, self.body))

    def test_rejects(self):
        self.assertFalse(agent.hack.verify_webhook(signed(self.body, secret="other"), self.body))
        self.assertFalse(agent.hack.verify_webhook(signed(self.body), self.body + b" "))  # body changed
        self.assertFalse(agent.hack.verify_webhook(signed(self.body, ts=int(time.time()) - 600), self.body))  # stale
        self.assertFalse(agent.hack.verify_webhook({}, self.body))

    def test_no_secret_rejects_everything(self):
        with mock.patch.object(agent.hack, "webhook_secret", ""):
            self.assertFalse(agent.hack.verify_webhook(signed(self.body, secret=""), self.body))


class Dispatch(unittest.TestCase):
    def test_every_event_type_reaches_its_stub(self):
        self.assertEqual(set(agent.HANDLERS), set(SAMPLES))
        for i, (type_, data) in enumerate(SAMPLES.items()):
            agent.handle({"id": i, "type": type_, "ts": "now", "data": data})  # the stubs themselves run
            fake = mock.Mock()
            with mock.patch.dict(agent.HANDLERS, {type_: fake}):
                agent.handle({"id": i, "type": type_, "ts": "now", "data": data})
            fake.assert_called_once_with(data)

    def test_unknown_type_is_logged_not_raised(self):
        agent.handle({"id": 9, "type": "something.new", "ts": "now", "data": {}})

    def test_webhook_endpoint(self):
        c = agent.app.test_client()
        body = json.dumps({"id": 42, "type": "pr.merged", "ts": "now", "data": SAMPLES["pr.merged"]}).encode()
        with mock.patch.object(agent.threading, "Thread") as thread:
            self.assertEqual(c.post("/webhook", data=body, headers=signed(body, secret="bad")).status_code, 401)
            self.assertEqual(c.post("/webhook", data=body, headers=signed(body)).status_code, 204)
            self.assertEqual(c.post("/webhook", data=body, headers=signed(body)).status_code, 204)  # a retry
        thread.assert_called_once()  # the retry didn't run the event again


class Portal(unittest.TestCase):
    def test_latest_event(self):
        with mock.patch("hackathon.requests.request") as req:
            req.return_value = mock.Mock(status_code=204)
            self.assertIsNone(agent.hack.latest_event())
            req.return_value = mock.Mock(status_code=200, json=lambda: {"id": 3})
            self.assertEqual(agent.hack.latest_event(), {"id": 3})
        self.assertEqual(req.call_args.args, ("GET", "https://portal.example/claim/api/events/latest"))
        self.assertEqual(req.call_args.kwargs["headers"], {"Authorization": "Bearer p"})

    def test_ticket_fallback(self):
        with mock.patch("hackathon.requests.request") as req:
            agent.hack.set_ticket_status("HELP-7", "In Review")
        self.assertEqual(req.call_args.args, ("POST", "https://portal.example/claim/api/tickets/HELP-7/status"))
        self.assertEqual(req.call_args.kwargs["json"], {"status": "In Review"})


if __name__ == "__main__":
    unittest.main()
