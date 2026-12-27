"""Another Gemini model answers when the chosen one takes no more requests, only on the free tier and only with the same key."""

import asyncio
import json
from datetime import datetime, timezone

import httpx
import pytest
from test_backend import calculator, drive, new_chat  # noqa: F401 - a fixture
from test_owner import friend, start  # noqa: F401 - a fixture

from backend.core import chat
from backend.providers import shared as shared_module
from backend.providers import switch
from backend.providers.base import Message, ProviderError
from backend.providers.openai_compat import OpenAICompatible

GOOGLE = "https://generativelanguage.googleapis.com/v1beta/openai"
LITE, OLD_LITE, FLASH, NEW, PREVIEW = "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash", "gemini-3.6-flash", "gemini-3-flash-preview"
ODD = ["gemini-3.5-pro", "gemini-3-flash-preview-image", "gemini-3.5-flash-live", "gemini-flash-latest", "gemini-3.5-flash-lite-exp", "gemma-4-flash"]


def quota(per="Day", free=True, limit=500):
    tier = "free_tier" if free else "paid_tier"
    text = f"You exceeded your current quota. Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_{tier}_requests, limit: {limit}"
    details = [{"violations": [{"quotaId": f"GenerateRequestsPer{per}PerProjectPerModel-{'FreeTier' if free else 'PaidTier'}"}]}]
    return 429, [{"error": {"code": 429, "message": text, "status": "RESOURCE_EXHAUSTED", "details": details}}]


BOTH = 429, [{"error": {**quota(free=False)[1][0]["error"], "message": "You exceeded your current quota for free_tier_requests"}}]
BUSY = 503, [{"error": {"code": 503, "message": "This model is currently experiencing high demand.", "status": "UNAVAILABLE"}}]
GONE = 404, [{"error": {"code": 404, "message": "This model is no longer available to new users.", "status": "NOT_FOUND"}}]
UNSIGNED = 400, [{"error": {"code": 400, "message": "Function call `add` is missing a `thought_signature`.", "status": "INVALID_ARGUMENT"}}]


class Gemini:
    """Google's address. `says` gives a model's answers, the last one for good."""

    def __init__(self):
        self.url, self.listed = GOOGLE, 0
        self.models = [LITE, OLD_LITE, FLASH, NEW, PREVIEW, *ODD]
        self.says = {}
        self.asked, self.bodies = [], []

    def __call__(self, request):
        if request.url.path.endswith("/models"):
            self.listed += 1
            return httpx.Response(200, json={"data": [{"id": f"models/{m}"} for m in self.models]})
        body = json.loads(request.content)
        model = body["model"].removeprefix("models/")
        self.asked.append(model)
        self.bodies.append(body)
        answers = self.says.get(model, ["Hello"])
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, tuple):
            return httpx.Response(answer[0], json=answer[1])
        if isinstance(answer, str) and answer.startswith("data:"):
            return httpx.Response(200, text=answer)
        delta = {"content": answer} if isinstance(answer, str) else {"tool_calls": [answer]}
        chunk = {"choices": [{"delta": delta, "finish_reason": "stop"}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
        return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")

    def provider(self, key="k"):
        return OpenAICompatible("Google Gemini", self.url, key, httpx.MockTransport(self))


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(switch, "_keys", {})
    monkeypatch.setattr(switch, "PAUSE", 0)


@pytest.fixture
def gemini():
    return Gemini()


@pytest.fixture
def say(client, gemini, monkeypatch):
    """say() runs a turn with the model, and returns (its events, the saved reply)."""

    def go(model=LITE, cid=None, key="k"):
        cid = cid or new_chat(client)
        prepare = chat.prepare
        with monkeypatch.context() as m:
            m.setattr(chat, "prepare", lambda c, p, _, *rest, **more: prepare(c, p, model, *rest, **more))
            events = drive(cid, "Hi", gemini.provider(key), m)
        last = client.get(f"/api/conversations/{cid}/messages").json()[-1]
        return events, last if last["role"] == "assistant" else None

    return go


def test_an_older_one_of_the_same_kind_answers(gemini, say):
    gemini.says[LITE] = [quota()]
    events, saved = say()
    switched = {"model": f"models/{OLD_LITE}", "chosen_model": LITE, "switch_reason": "limit"}
    assert gemini.asked == [LITE, OLD_LITE] and events[1] == {"type": "model", **switched} and events[-1]["type"] == "done"
    assert events[0]["model"] == LITE and saved["content"] == "Hello" and switched.items() <= saved.items()
    say()
    assert gemini.asked[2:] == [OLD_LITE] and gemini.listed == 1  # the used-up one isn't asked again today
    say(key="other")
    assert gemini.asked[3:] == [LITE, OLD_LITE]  # what is known belongs to the key


def test_the_chosen_one_is_asked_again_every_hour(gemini, say, monkeypatch):
    gemini.says[LITE] = [quota(), quota(free=False)]
    say()
    now = switch.time.time()
    monkeypatch.setattr(switch, "_midnight", lambda: now + 9 * 3600)
    say()
    monkeypatch.setattr(switch.time, "time", lambda: now + 3700)
    events, _ = say()
    assert gemini.asked == [LITE, OLD_LITE, OLD_LITE, LITE] and events[-1]["type"] == "error"  # it is a paid key by now


def test_nothing_changes_while_the_chosen_one_answers(gemini, say):
    events, saved = say()
    assert gemini.asked == [LITE] and gemini.listed == 0 and saved["model"] == LITE and saved["chosen_model"] is saved["switch_reason"] is None
    assert not [e for e in events if e["type"] == "model"]


@pytest.mark.parametrize("chosen, order", [
    (LITE, [OLD_LITE, FLASH, PREVIEW]), (OLD_LITE, [LITE, PREVIEW, FLASH]), (NEW, [FLASH, PREVIEW, LITE]), (f"models/{FLASH}", [PREVIEW, NEW, LITE]),
])
def test_the_order_and_the_number_of_tries(gemini, say, chosen, order):
    gemini.says = {m: [quota()] for m in gemini.models}
    events, saved = say(chosen)
    assert gemini.asked[1:] == order and saved is None and events[-1]["type"] == "error"
    assert events[-1]["message"].startswith(f"{chosen} has used up its requests for today at Google Gemini. Google resets them at midnight Pacific time. Index tried")


def test_a_model_that_is_gone_is_passed_over(gemini, say):
    gemini.models.append("gemini-2.5-flash-lite")
    gemini.says = {OLD_LITE: [quota()], "gemini-2.5-flash-lite": [GONE]}
    say(OLD_LITE)
    say(OLD_LITE)
    assert gemini.asked == [OLD_LITE, "gemini-2.5-flash-lite", LITE, LITE]


@pytest.mark.parametrize("refusal", [quota(free=False), BOTH, quota("Minute", free=False), quota(limit=0), BUSY, GONE, UNSIGNED, (500, {})])
def test_without_word_of_the_free_tier_nothing_is_switched(gemini, say, refusal):
    gemini.says[LITE] = [refusal]
    events, _ = say()
    assert gemini.asked == [LITE] and gemini.listed == 0 and events[-1]["type"] == "error"


def test_a_key_that_left_the_free_tier(gemini, say):
    gemini.says = {LITE: [quota(), quota(free=False)], OLD_LITE: ["Hello", quota(free=False)]}
    say()
    events, _ = say()
    assert gemini.asked == [LITE, OLD_LITE, OLD_LITE] and events[-1]["type"] == "error"
    say()
    assert gemini.asked[3:] == [LITE]


def test_other_providers_and_other_models(gemini, say):
    gemini.says = {m: [quota()] for m in gemini.models}
    for model in ODD:
        say(model)
    gemini.url = "https://generativelanguage.googleapis.com.example.com/v1"
    say()
    assert gemini.asked == [*ODD, LITE] and gemini.listed == 0


def test_high_demand(gemini, say):
    gemini.says = {LITE: [BUSY, "Hello"], FLASH: [quota()], PREVIEW: ["Hi"]}
    assert say(FLASH)[1]["content"] == "Hi"  # so the free tier is known
    del gemini.asked[:]
    assert say()[1]["model"] == LITE and gemini.asked == [LITE, LITE]  # the second time it went
    gemini.says[LITE] = [BUSY]
    del gemini.asked[:]
    _, saved = say()
    assert gemini.asked == [LITE, LITE, OLD_LITE] and saved["switch_reason"] == "busy"


def test_a_day_later_the_free_tier_has_to_be_named_again(gemini, say, monkeypatch):
    gemini.says = {FLASH: [quota()], LITE: [BUSY]}
    say(FLASH)
    now = switch.time.time()
    monkeypatch.setattr(switch.time, "time", lambda: now + switch.PROOF + 1)
    del gemini.asked[:]
    events, _ = say()
    assert gemini.asked == [LITE] and events[-1]["type"] == "error"


def test_a_limit_per_minute(gemini, say, monkeypatch):
    gemini.says[LITE] = [quota("Minute")]
    assert say()[1]["model"].endswith(OLD_LITE)
    now = switch.time.time()
    monkeypatch.setattr(switch.time, "time", lambda: now + 61)
    gemini.says[LITE] = ["Again"]
    assert say()[1]["content"] == "Again"


def test_not_after_text_was_shown(gemini, say):
    error = json.dumps({"error": quota()[1][0]["error"]})
    gemini.says[LITE] = [f'data: {{"choices":[{{"delta":{{"content":"Half"}}}}]}}\n\ndata: {error}\n\n']
    events, saved = say()
    assert gemini.asked == [LITE] and events[-1]["type"] == "error" and (saved["content"], saved["status"]) == ("Half", "error")


def call(signature="sig"):
    return {"index": 0, "id": "c1", "function": {"name": "Calc__add", "arguments": '{"a": 2, "b": 3}'}, "extra_content": {"google": {"thought_signature": signature}}}


@pytest.mark.parametrize("refuses", [False, True])
def test_in_the_middle_of_a_task(gemini, say, calculator, refuses):  # noqa: F811
    cid, _ = calculator
    gemini.says = {LITE: [call(), quota()], OLD_LITE: [UNSIGNED, "It is 5."] if refuses else ["It is 5."]}
    events, saved = say(cid=cid)
    assert [t["status"] for t in saved["tools"]] == ["done"] and saved["content"] == "It is 5."  # the step wasn't made again
    assert sum(e["type"] == "tool" and e["run"]["status"] == "running" for e in events) == 1
    sent = [next(m for m in b["messages"] if m.get("tool_calls"))["tool_calls"][0]["extra_content"]["google"]["thought_signature"] for b in gemini.bodies[1:]]
    assert sent == ["sig", "sig", *([switch.PLACEHOLDER] if refuses else [])]


def test_when_no_signature_will_do(gemini, say, calculator):  # noqa: F811
    cid, _ = calculator
    gemini.says = {LITE: [call(), quota()], OLD_LITE: [UNSIGNED]}
    events, saved = say(cid=cid)
    assert gemini.asked == [LITE, LITE, OLD_LITE, OLD_LITE] and "used up its requests for today" in events[-1]["message"]
    assert saved["model"] == LITE and saved["chosen_model"] is None


def test_a_reply_does_not_switch_forever(gemini, say, calculator):  # noqa: F811
    cid, _ = calculator
    gemini.models += ["gemini-3.2-flash-lite", "gemini-3.3-flash-lite", "gemini-3.4-flash-lite"]
    gemini.says = {m: [call(), quota()] for m in gemini.models}
    events, _ = say(cid=cid)
    assert events[-1]["type"] == "error" and len(set(gemini.asked)) == 1 + switch.SWITCHES


def test_when_the_list_cannot_be_had(gemini, monkeypatch):
    async def none(self):
        raise ProviderError("down")

    monkeypatch.setattr(OpenAICompatible, "models", none)
    gemini.says[LITE] = [quota()]

    async def go():
        with pytest.raises(ProviderError, match="used up its requests for today"):
            [_ async for _ in switch.Answering(gemini.provider(), LITE).stream("", [Message("user", "Hi")], [])]

    asyncio.run(go())


def test_midnight_is_googles(monkeypatch):
    until = datetime.fromtimestamp(switch._midnight(), timezone.utc)
    assert until.hour in (7, 8) and until.minute == 0 and 0 < until.timestamp() - switch.time.time() <= 25 * 3600


def test_a_friend_stays_within_the_list_and_the_limit(start, gemini, monkeypatch):  # noqa: F811
    client = friend(start, models=[LITE, OLD_LITE])
    before = shared_module.Shared.__init__
    monkeypatch.setattr(shared_module.Shared, "__init__", lambda self, p: before(self, p, httpx.MockTransport(gemini)))
    gemini.says = {m: [quota()] for m in gemini.models}
    cid = client.post("/api/conversations", json={}).json()["id"]
    res = client.post(f"/api/conversations/{cid}/chat", json={"provider_id": shared_module.SHARED, "model": LITE, "content": "Hi"})
    last = json.loads(res.text.splitlines()[-1])
    assert gemini.asked == [LITE, OLD_LITE] and last["type"] == "error" and gemini.listed == 0
    assert "free_tier" not in res.text and shared_module.usage()["used"] == 2
