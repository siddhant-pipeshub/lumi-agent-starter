"""Offline checks of agent.py: no PipesHub, GitHub or LLM calls. python -m pytest -q test_agent.py"""
import agent


class FakeHack:
    def __init__(self):
        self.calls = []

    def ask(self, q, who):
        self.calls.append(who)
        return {"answer": "done\nCREATED: HELP-20" if "Create one Jira" in q else "found"}

    def comment_ticket(self, key, body):
        self.calls.append("comment")

    def set_status(self, key, status):
        self.calls.append(status)


def make(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "STATE", tmp_path / "state.json")
    a = agent.Agent.__new__(agent.Agent)
    a.hack, a.state = FakeHack(), {"cursor": 0, "incidents": {}}
    a.pull_request = lambda which, *args, **kw: f"https://x/{which}/1"
    a.merge = lambda url: True
    return a


def test_mail_runs_to_done_and_nothing_repeats(tmp_path, monkeypatch):
    a = make(tmp_path, monkeypatch)
    mail = {"id": 5, "type": "email.received", "data": {"email": {
        "id": "m1", "thread_id": "t1", "from": "a@x", "subject": "Lumi down", "body": "help"}}}
    merged = lambda i, kind, url: {"id": i, "type": kind, "data": {"diff": "d", "pr": {"url": url}}}
    events = [mail, merged(6, "pr.merged", "https://x/app/1"), merged(7, "docs.merged", "https://x/docs/1")]
    for e in events:
        a.handle(e)
    assert a.hack.calls == ["triage", "triage", "comms", "In Progress", "comment", "In Review", "comms",
                            "docs", "comment", "comms", "Done"]
    before = list(a.hack.calls)
    for e in events:
        a.handle(e)
    assert a.hack.calls == before


def test_merges_it_did_not_open_are_ignored(tmp_path, monkeypatch):
    a = make(tmp_path, monkeypatch)
    a.handle({"id": 1, "type": "pr.merged", "data": {"diff": "d", "pr": {"url": "https://x/app/9"}}})
    assert a.hack.calls == []
