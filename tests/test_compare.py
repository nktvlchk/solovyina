"""Comparing models and counting what they cost. No network: the providers are fakes."""

import json
from types import SimpleNamespace

import pytest
from scripts import compare_examples as data
from scripts import compare_models as compare

from bot.handlers import admin
from bot.providers.anthropic import THINKING_TOKENS, AnthropicProvider
from bot.providers.base import ProviderError
from bot.services import spending

OLD, NEW = "claude-haiku-4-5-20251001", "claude-haiku-5-5"


def check_answer(corrected, original="", replacement="", severity="error"):
    fix = {
        "original": original,
        "replacement": replacement,
        "type": "grammar",
        "severity": severity,
        "explanation": "Так правильно.",
    }
    return json.dumps({"corrected_text": corrected, "corrections": [fix] if original else []})


class Ideal:
    """Knows every answer. `lazy` sees no mistakes, `broken` never answers."""

    def __init__(self, score, lazy=False, broken=False):
        self.score, self.lazy, self.broken = score, lazy, broken
        self.asked = 0

    def _spend(self):
        self.asked += 1
        if self.broken:
            raise ProviderError("anthropic", "NotFoundError")
        self.score.count("check", OLD, 1000, 100)

    async def check(self, text):
        self._spend()
        for sentence, wrong, right in data.WRONG + data.WRONG_2:
            if sentence == text and not self.lazy:
                fixed = sentence.replace(wrong, f"{right[0]} ")
                return check_answer(fixed, wrong.strip(), right[0])
        return check_answer(text)

    async def translate_auto(self, text):
        self._spend()
        known = {phrase: needed for phrase, needed, _ in data.PHRASES} | dict(data.WORDS)
        return json.dumps({"source": "ru", "translation": "не знаю" if self.lazy else known[text][0]})


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(compare, "PAUSE_SECONDS", 0)


def test_the_examples_are_what_they_say():
    assert [len(examples) for examples in compare.GROUPS.values()] == [30, 30, 40, 40, 20, 12]
    for sentence, wrong, right in data.WRONG + data.WRONG_2:
        assert sentence.count(wrong) == 1 and right
    texts = [row[0] for row in data.WRONG + data.WRONG_2] + [*data.RIGHT, *data.RIGHT_2]
    assert len(set(texts)) == len(texts)
    # The usual model gets only what is longer than a few words, as in the bot.
    assert all(len(phrase.split()) > 4 for phrase, _, _ in data.PHRASES)


async def test_a_perfect_model_gets_everything_and_a_lazy_one_only_what_was_right():
    best, worst = (compare.Score(OLD) for _ in range(2))
    await compare.run(Ideal(best), best)
    await compare.run(Ideal(worst, lazy=True), worst)
    assert best.notes == [] and best.failed == 0
    assert best.right == {group: len(examples) for group, examples in compare.GROUPS.items()}
    assert sum(worst.right.values()) == 70  # the sentences without a mistake
    assert len(worst.notes) == compare.SIZE - 70 and "not noticed" in compare.report(worst)
    assert "mistakes corrected, round 2: 30 of 30" in compare.report(best)
    assert "mistakes corrected, round 2: 0 of 30" in compare.report(worst)
    assert "0.0 s, all: $0.26" in compare.report(best)  # 172 answers, 1000 + 100 tokens each


def test_a_right_sentence_may_get_advice_but_not_a_correction():
    sentence = data.RIGHT[0]
    advice = check_answer(sentence, "Діти", "Малюки", severity="suggestion")
    assert compare.judge_right(advice, sentence) is None
    wrong = check_answer("Діти вчились в іншій школі.", "у сусідній", "в іншій")
    assert compare.judge_right(wrong, sentence) == "у сусідній → в іншій"


def test_a_banned_word_spoils_a_translation():
    raw = json.dumps({"source": "ru", "translation": "Упродовж, на протязі"})
    assert compare.judge_translation(raw, ("упродовж",)) is None
    assert compare.judge_translation(raw, ("упродовж",), ("на протязі",)) == "Упродовж, на протязі"


async def test_a_model_that_is_not_there_is_given_up_soon():
    score = compare.Score(NEW)
    provider = Ideal(score, broken=True)
    await compare.run(provider, score)
    assert score.failed == compare.SIZE
    assert provider.asked <= compare.TRIES * compare.AT_ONCE


# ------------------------------------------------------------------- the money


def _provider(model, count=None, **settings):
    provider = AnthropicProvider("k", model, lesson_model="claude-sonnet-5-5", count=count, **settings)
    asked = []

    async def create(**kwargs):
        asked.append(kwargs)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text="ok")],
            usage=SimpleNamespace(input_tokens=1000, output_tokens=200),
        )

    provider._client = SimpleNamespace(messages=SimpleNamespace(create=create))
    return provider, asked


async def test_the_new_haiku_thinks_a_little_where_it_helps_and_not_at_all_elsewhere():
    old, asked_old = _provider(OLD)
    await old.check("текст")
    assert "thinking" not in asked_old[0] and "output_config" not in asked_old[0]
    new, asked = _provider(NEW)
    await new.check("текст")
    await new.explain_word("слово")
    await new.translate_auto("одне довге речення для перекладу")
    await new.review_letter("лист")  # the strong model
    assert [call.get("output_config") for call in asked] == [
        {"effort": "low"}, {"effort": "low"}, None, {"effort": "medium"},
    ]  # fmt: skip
    assert [call.get("thinking") for call in asked] == [None, None, {"type": "disabled"}, None]
    assert asked[0]["max_tokens"] == asked_old[0]["max_tokens"] + THINKING_TOKENS


@pytest.mark.parametrize("model", ["claude-opus-5-6", "claude-sonnet-5-5", "claude-sonnet-5-6"])
async def test_a_model_that_thinks_anyway_gets_room_for_it(model):
    provider, asked = _provider(model)
    await provider.translate_auto("одне довге речення для перекладу")
    old, asked_old = _provider(OLD)
    await old.translate_auto("одне довге речення для перекладу")
    assert asked[0]["output_config"] == {"effort": "low"} and "thinking" not in asked[0]
    assert asked[0]["max_tokens"] == asked_old[0]["max_tokens"] + THINKING_TOKENS


async def test_stats_tell_long_translations_from_short_ones():
    kinds = []
    provider, _ = _provider(NEW, count=lambda kind, model, *_: kinds.append((kind, model)))
    await provider.translate_auto("слово", careful=True)
    await provider.translate("одне два три чотири п'ять", "uk", "ru", careful=True)
    assert kinds == [("word", "claude-sonnet-5-5"), ("translate", "claude-sonnet-5-5")]


async def test_handouts_are_read_with_the_usual_effort_of_the_stronger_model():
    """They have room to think: less of it would only make the cards worse."""
    for usual in (NEW, "claude-sonnet-5-5"):  # two models, or one for everything
        provider, asked = _provider(usual)
        await provider.lesson_cards("урок")
        assert asked[0]["model"] == "claude-sonnet-5-5" and "output_config" not in asked[0]


async def test_stats_show_what_the_answers_cost(make_services):
    svc = make_services()
    provider, _ = _provider(OLD, count=spending.counter(svc.metrics))
    await provider.check("текст")
    await provider.check("ще")
    await provider.translate_auto("слово", careful=True)
    lines = spending.report(svc.metrics.summary())
    assert lines == [
        "💵 <b>Моделі Claude:</b> $0.008",
        "• перевірка тексту · claude-haiku-4-5-20251001: 2, $0.004",
        "• короткі слова · claude-sonnet-5-5: 1, $0.004",
    ]
    report = svc.analytics.report()
    assert "Моделі Claude" in admin.format_report(report, [], money=lines)
    assert "Моделі Claude" not in admin.format_report(report, [])


def test_a_model_without_a_price_is_not_guessed():
    assert spending.cost("some-model", 10, 10) is None and spending.report([]) == []
    rows = [
        {"name": "tokens.in:check:some-model", "count": 3, "total_ms": 500},
        {"name": "tokens.out:check:some-model", "count": 3, "total_ms": 100},
        {"name": "tts.requests", "count": 9, "total_ms": 900},
    ]
    assert spending.report(rows)[1:] == ["• перевірка тексту · some-model: 3, ціна невідома, токенів 600"]
