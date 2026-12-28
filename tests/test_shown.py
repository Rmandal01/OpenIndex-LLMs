"""A page from before an update shows only a part of the newer questions, so its yes to them doesn't count."""

import pytest
from test_alone import google, tool  # noqa: F401 - a fixture
from test_batch import archive, world  # noqa: F401 - a fixture
from test_connect_app import Chat
from test_mail import SEND, gmail  # noqa: F401 - a fixture
from test_routines import MAIL

from backend.core import routines
from backend.providers.base import ToolCall

BATCH = [ToolCall(f"b{i}", "gmail__unlabel_message", archive(i)[2]) for i in range(3)]
ROUTINE = [ToolCall("r", "create_routine", {**MAIL, "apps": []})]
KINDS = {"mail": [SEND], "batch": BATCH, "routine": ROUTINE}


@pytest.fixture
def done(client, google, gmail, world):  # noqa: F811
    """What each kind of question has led to so far."""
    client.patch("/api/settings", json={"timezone": "Europe/Oslo"}).raise_for_status()  # routines need one
    return {
        "mail": lambda: len(gmail.sent), "batch": lambda: sum(name == "unlabel_message" for name, _ in world.calls),
        "routine": lambda: len(routines.every(google.agent)),
    }


def say(client, card, **body):
    return client.post(f"/api/approvals/{card['id']}", json=body)


@pytest.mark.parametrize("kind", KINDS)
def test_a_yes_counts_only_from_a_page_that_showed_the_whole_question(client, google, done, monkeypatch, kind):  # noqa: F811
    with client:
        reply = Chat(client, monkeypatch, google.cid, KINDS[kind], ["ok"])
        card, state = reply.card(), client.app.state.scheduler.runs.state
        for shown in ({}, {"shown": None}, *({"shown": k} for k in KINDS if k != kind)):
            for decision in ("allow", "always"):
                res = say(client, card, decision=decision, **shown)
                assert (res.status_code, res.json()["detail"]) == (409, "This page is older than your Index. Reload it to see the whole question.")
        assert say(client, card, decision="allow", shown="other").status_code == 422
        assert state(google.cid) == "waiting" and not done[kind]()
        assert say(client, card, decision="allow", shown=kind).status_code == 200
        assert reply.end()["status"] == "done" and done[kind]() == len(KINDS[kind])
        assert say(client, card, decision="allow").status_code == 404 and not client.app.state.scheduler.runs.apps.kinds


@pytest.mark.parametrize("kind", KINDS)
def test_a_no_counts_from_every_page(client, google, done, monkeypatch, kind):  # noqa: F811
    with client:
        reply = Chat(client, monkeypatch, google.cid, KINDS[kind], ["ok"])
        assert say(client, reply.card(), decision="deny").status_code == 200
        assert reply.end()["status"] == "denied" and not done[kind]()


@pytest.mark.parametrize("shown", [{}, {"shown": "mail"}])
def test_other_questions_are_as_before(client, google, monkeypatch, shown):  # noqa: F811
    with client:
        reply = Chat(client, monkeypatch, google.cid, [tool("gmail", "trash_message", messageId="m1")], ["ok"])
        assert say(client, reply.card(), decision="allow", **shown).status_code == 200
        assert reply.end()["status"] == "done" and google.did("trash_message")
