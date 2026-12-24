"""Comparing models and counting what they cost. No network: the providers are fakes."""

import json
from types import SimpleNamespace

import pytest

from bot.handlers import admin
from bot.handlers import compare as ch
from bot.providers.anthropic import THINKING_TOKENS, AnthropicProvider
from bot.providers.base import ProviderError
from bot.services import compare, spending
from bot.services import compare_data as data
from bot.services.stress import Stress
from tests.conftest import make_context, make_update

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

    async def explain_word(self, word):
        self._spend()
        stress = word if self.lazy else dict(data.STRESSED)[word]
        entry = {"word": word, "stress": stress, "definitions": ["пояснення"], "example": "Речення."}
        return json.dumps(entry)


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(compare, "PAUSE_SECONDS", 0)


def test_the_examples_are_what_they_say():
    assert [len(examples) for examples in compare.GROUPS.values()] == [30, 30, 40, 40, 20, 12, 12]
    for sentence, wrong, right in data.WRONG + data.WRONG_2:
        assert sentence.count(wrong) == 1 and right
    texts = [row[0] for row in data.WRONG + data.WRONG_2] + [*data.RIGHT, *data.RIGHT_2]
    assert len(set(texts)) == len(texts)
    # The usual model gets only what is longer than a few words, as in the bot.
    assert all(len(phrase.split()) > 4 for phrase, _, _ in data.PHRASES)
    stress = Stress.load()
    assert all(stress.mark(word) == stressed for word, stressed in data.STRESSED)


async def test_a_perfect_model_gets_everything_and_a_lazy_one_only_what_was_right():
    best, worst = (compare.Score(compare.VARIANTS[0]) for _ in range(2))
    await compare.run(Ideal(best), best)
    await compare.run(Ideal(worst, lazy=True), worst)
    assert best.notes == [] and best.failed == 0
    assert best.right == {group: len(examples) for group, examples in compare.GROUPS.items()}
    assert sum(worst.right.values()) == 70  # the sentences without a mistake
    assert len(worst.notes) == compare.SIZE - 70 and "не помітив" in compare.details([worst])
    text = compare.summary([best, worst])
    assert "виправив помилок, нові приклади: 30 з 30" in text
    assert "виправив помилок, нові приклади: 0 з 30" in text
    assert "0,0 с, $0.28 за все" in text  # 184 answers, 1000 + 100 tokens each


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
    score = compare.Score(compare.VARIANTS[1])
    provider = Ideal(score, broken=True)
    await compare.run(provider, score)
    assert score.failed == compare.SIZE
    assert provider.asked <= compare.TRIES * compare.AT_ONCE


# ------------------------------------------------------------------ the command


async def test_only_an_admin_can_start_it_and_it_asks_first(make_services, monkeypatch):
    ctx = make_context(make_services(ADMIN_IDS="999", ANTHROPIC_API_KEY="k"))
    started = []

    def provider(svc, variant, score):
        started.append(variant.title)
        return Ideal(score)

    monkeypatch.setattr(ch, "make_provider", provider)
    stranger = make_update("/compare", user_id=1)
    await ch.cmd_compare(stranger, ctx)
    assert "лише адміністратору" in stranger.effective_message.sent[0]["text"]
    await ch.on_compare_callback(make_update(callback="cmp:go", user_id=1), ctx)
    asked = make_update("/compare", user_id=999)
    await ch.cmd_compare(asked, ctx)
    sent = asked.effective_message.sent[0]
    assert "368 запитів" in sent["text"] and started == []

    files = []

    async def reply_document(document, caption):
        files.append(document.input_file_content.decode())

    go = make_update(callback=sent["reply_markup"].inline_keyboard[0][0].callback_data, user_id=999)
    go.effective_message.reply_document = reply_document
    await ch.on_compare_callback(go, ctx)
    assert started == ["Зараз: Haiku 4.5", "План: Haiku 5.5"]
    assert "Порівняння моделей" in go.effective_message.sent[-1]["text"] and "Усе як треба" in files[0]
    assert ctx.application.bot_data.get(ch.RUNNING) is None
    ctx.application.bot_data[ch.RUNNING] = True
    again = make_update(callback="cmp:go", user_id=999)
    await ch.on_compare_callback(again, ctx)
    assert again.callback_query.answers == ["Порівняння вже йде."]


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
