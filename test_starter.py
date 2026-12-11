"""Checks hackathon.py without calling PipesHub:  python -m unittest"""
import hashlib
import hmac
import os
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


if __name__ == "__main__":
    unittest.main()
