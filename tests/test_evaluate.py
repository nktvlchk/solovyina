"""The evaluation of the text check and the provider it asks. No network, no keys."""

import json

import httpx
import pytest
from scripts import evaluate_check as ev

from bot.providers.base import ProviderError
from bot.providers.token_factory import TokenFactoryProvider

DEEPSEEK = "deepseek-ai/DeepSeek-V4.1-Flash-1017"


def answer(text, *fixes, severity="error"):
    corrections = [
        {"original": a, "replacement": b, "type": "grammar", "severity": severity, "explanation": "Бо так."}
        for a, b in fixes
    ]
    return json.dumps({"corrected_text": text, "corrections": corrections})


class Model:
    """Knows every answer, or says what it is told to."""

    def __init__(self, reply=None, error=None):
        self.reply, self.error, self.asked = reply, error, []

    async def check(self, text, system):
        self.asked.append(system)
        if self.error:
            raise ProviderError("token_factory", self.error)
        if self.reply:
            return self.reply
        case = next(case for case in ev.SETS["all"] if case.text == text)
        return answer(text, *((wrong.strip(" .,"), right[0]) for wrong, right in case.mistakes))


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(ev, "PAUSE_SECONDS", 0)


def test_the_texts_are_what_they_say():
    assert [len(ev.SETS[name]) for name in ("texts", "sentences", "all")] == [13, 140, 153]
    assert sum(len(case.mistakes) for case in ev.TEXTS) == 45
    assert len({case.text for case in ev.SETS["all"]}) == 153
    for case in ev.TEXTS:
        for wrong, right in case.mistakes:
            assert case.text.count(wrong) == 1, wrong
            assert not any(option in case.text for option in right), right


async def test_a_perfect_model_finds_everything_and_spoils_nothing():
    result = await ev.evaluate(Model(), ev.SETS["all"], 2, "", ev.Result("m"))
    assert result.notes == []
    assert result.found == result.mistakes == 2 * (45 + 70)
    assert result.spoiled == result.failed == 0


CASE = ev.Case(
    "Він купив два кілограма слив і гарни груші.", (("кілограма", ("кілограми",)), ("гарни", ("гарні",)))
)


@pytest.mark.parametrize(
    ("fixes", "found", "spoiled"),
    [
        ([("кілограма", "кілограми"), ("гарни", "гарні")], 2, 0),
        ([("кілограма", "кілограми")], 1, 0),  # one is missed
        ([("кілограма", "кілограмів"), ("гарни груші", "гарні груші")], 1, 1),  # one mistake for another
        ([("кілограма", "кілограми"), ("слив", "яблук")], 1, 1),  # nothing was wrong with it
    ],
)
def test_what_is_found_and_what_is_spoiled(fixes, found, spoiled):
    result = ev.Result("m")
    ev.judge(answer(CASE.text, *fixes), CASE, result)
    assert (result.found, result.spoiled) == (found, spoiled)


def test_advice_on_style_is_not_a_spoiled_text():
    result = ev.Result("m")
    ev.judge(answer(CASE.text, ("слив", "сливок"), severity="suggestion"), CASE, result)
    assert result.spoiled == 0 and len(result.notes) == 2  # the two missed ones


async def test_an_unreadable_answer_is_a_failure():
    result = await ev.evaluate(Model(reply="ось виправлений текст"), (CASE,), 1, "", ev.Result("m"))
    assert result.failed == 1 and result.found == 0 and result.mistakes == 2


@pytest.mark.parametrize("reason", ["HTTP 401", "HTTP 402", "AuthenticationError"])
async def test_a_wrong_key_is_not_tried_again(reason):
    model = Model(error=reason)
    result = await ev.evaluate(model, ev.TEXTS, 1, "", ev.Result("m"))
    assert len(model.asked) <= ev.AT_ONCE and result.dead == reason
    assert f"не відповідає: {reason}" in ev.report([result], "texts", 1)


async def test_a_busy_server_is_asked_again():
    busy = Model(error="HTTP 429")
    await ev.evaluate(busy, (CASE,), 1, "", ev.Result("m"))
    assert len(busy.asked) == ev.TRIES


def test_the_table():
    result = ev.Result(
        f"{DEEPSEEK}@low", "check-v9", mistakes=10, found=8, spoiled=2, seconds=[1.0, 2.0, 9.0]
    )
    result.count("check", "", 1_000_000, 100_000)
    result.notes = ["пропущено: «а» → «б»"] * 2
    text = ev.report([result], "texts", 1)
    assert "| check-v9 | 8 з 10 (80%) | 80% | 2 | 0 | 2.0 с | 9.0 с | $0.42 |" in text
    assert "- пропущено: «а» → «б» ×2" in text


def test_instructions():
    assert ev.read_prompt("bot")[1] == ev.CHECK_SYSTEM
    (_, old), (_, new) = ev.read_prompt("check-v8"), ev.read_prompt("check-v9")
    assert (
        set(old.splitlines()) < set(new.splitlines()) and len(new.splitlines()) == len(old.splitlines()) + 3
    )
    with pytest.raises(SystemExit):
        ev.read_prompt("../../.env")


@pytest.mark.parametrize("name", [f"{DEEPSEEK}@a-lot", "claude-haiku-5-5@low", DEEPSEEK])
def test_a_wrong_name_or_no_key_is_said_at_once(name):
    with pytest.raises(SystemExit):
        ev.make_provider(name, None, {}, ev.Result(name))


async def test_every_model_gets_every_instruction(monkeypatch, capsys):
    made = []
    monkeypatch.setattr(ev, "make_provider", lambda *_: made.append(Model()) or made[-1])
    args = ev.arguments(["--prompt", "check-v8,check-v9", "--runs", "1", "--", "a/b@low", "a/b@none"])
    assert await ev.main(args, {}) == 0
    assert [len(set(model.asked)) for model in made] == [1, 1, 1, 1] and len({m.asked[0] for m in made}) == 2
    assert capsys.readouterr().out.count("| 45 з 45 (100%) |") == 4


# ---------------------------------------------------------------- the provider


def provider(status=200, body=None, effort="low"):
    asked, counted = [], []

    def reply(request):
        asked.append(request)
        return httpx.Response(status, json=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
    return TokenFactoryProvider(client, "k", DEEPSEEK, effort, lambda *a: counted.append(a)), asked, counted


def body(content):
    return {
        "choices": [{"message": {"content": content, "reasoning_content": "…"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


async def test_what_is_sent_and_counted():
    model, asked, counted = provider(body=body(" {} "))
    assert await model.check("текст", "інструкція") == "{}"
    sent = json.loads(asked[0].content)
    assert sent["model"] == DEEPSEEK and sent["reasoning_effort"] == "low"
    assert [m["content"] for m in sent["messages"]] == ["інструкція", "<text>\nтекст\n</text>"]
    assert asked[0].headers["authorization"] == "Bearer k"
    assert counted == [("check", DEEPSEEK, 10, 5)]


async def test_without_an_effort_the_model_decides():
    model, asked, _ = provider(body=body("{}"), effort=None)
    await model.check("текст")
    assert "reasoning_effort" not in json.loads(asked[0].content)


@pytest.mark.parametrize(("status", "content"), [(401, body("{}")), (200, {"error": "x"}), (200, body(None))])
async def test_failures_carry_no_text(status, content, caplog):
    model, _, _ = provider(status, content)
    with pytest.raises(ProviderError) as error:
        await model.check("таємний текст")
    assert "таємний" not in str(error.value) + caplog.text
