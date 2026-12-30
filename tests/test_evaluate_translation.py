"""The evaluation of the translations. No network, no keys: the models are fakes."""

import json
from collections import Counter

import pytest
from scripts import evaluate_check as common
from scripts import evaluate_translation as ev

from bot.config import DEFAULT_DICTIONARY, Settings
from bot.language import Direction
from bot.providers.base import ProviderError
from bot.services.dictionary import Dictionary

USUAL, STRONG = "claude-haiku-5-5", "claude-sonnet-5-5"
KNOWN = {case.example.text: case for case in ev.CASES}


def answer(direction, text):
    return json.dumps({"source": direction.source.value, "translation": text}, ensure_ascii=False)


class Model:
    """Gives the good sample of every example, or the bad one, or an error."""

    model = USUAL

    def __init__(self, result, sample="right", error=None):
        self.result, self.sample, self.error = result, sample, error
        self.asked = []  # (text, whether the stronger model was meant)

    async def translate_auto(self, text, careful=False):
        self.asked.append((text, careful))
        if self.error:
            raise ProviderError("anthropic", self.error)
        self.result.count("translate", STRONG if careful else USUAL, 1000, 100)
        case = KNOWN[text]
        return answer(case.direction, getattr(case.example, self.sample))

    async def translate(self, text, source, target, careful=False):
        return json.loads(await self.translate_auto(text, careful))["translation"]


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(common, "PAUSE_SECONDS", 0)


def test_the_set_is_what_it_says():
    assert Counter(case.direction for case in ev.CASES) == {Direction.UK_RU: 30, Direction.RU_UK: 30}
    assert len(KNOWN) == 60
    for case in ev.CASES:
        assert case.example.needed and all(case.example.needed), case.example.text


def test_the_bot_asks_a_model_about_every_single_word():
    """A word of the dictionary is answered without a model and would show nothing."""
    dictionary = Dictionary.load(DEFAULT_DICTIONARY)
    words = [text for text in KNOWN if " " not in text]
    assert len(words) == 14
    assert [word for word in words if dictionary.has_uk(word) or dictionary.has_ru(word)] == []


@pytest.mark.parametrize("case", ev.CASES, ids=lambda case: case.example.text)
def test_the_program_tells_the_good_sample_from_the_bad_one(case):
    assert ev.is_right(case.example.right, case.example)
    assert not ev.is_right(case.example.wrong, case.example)


@pytest.mark.parametrize(
    ("text", "option", "found"),
    [
        ("Цибуля дешевша", "цибул", True),
        ("Він получив", "лучив", False),  # not the beginning of a word
        ("Лук дешевий", "лук ", True),
        ("Лукаве око", "лук ", False),  # a space at the end: the whole word
        ("Мабуть, не прийде", "мабуть, не", True),
        ("О 8:15!", "8:15", True),
        ("Полкорзины и ёж", "еж", True),
        ("о п’ятій", "п'ятій", True),
    ],
)
def test_an_option_is_the_beginning_of_a_word(text, option, found):
    assert ev._has(ev.plain(text), option) is found


@pytest.mark.parametrize(
    ("text", "answer", "good"),
    [
        ("Переведи деньги на карту до вечера.", "Переказуй гроші на картку до вечора.", True),
        ("навпомацки", "наощупь", False),  # a real word, but not how it is spelt
    ],
)
def test_answers_of_the_first_run(text, answer, good):
    assert ev.is_right(answer, KNOWN[text].example) is good


async def test_an_echo_is_asked_again_and_counted():
    """The model repeats the text instead of translating it, as Haiku did in the first run."""
    case = KNOWN["Тут у вас дуже затишно."]
    result = ev.Result(USUAL)
    model = Model(result)

    async def echo(text, careful=False):
        return answer(Direction.RU_UK, text)

    model.translate_auto = echo
    model.translate = lambda *_, **__: _right(case)
    await ev.evaluate(model, 1, result, (case,))
    assert result.again() == 1 and sum(result.right.values()) == 1


async def _right(case):
    return case.example.right


async def test_a_perfect_model_gets_everything():
    result = ev.Result(USUAL)
    await ev.evaluate(Model(result), 2, result)
    assert result.notes == [] and result.failed == 0
    assert result.right == result.asked and sum(result.asked.values()) == 120


async def test_a_bad_model_gets_nothing():
    result = ev.Result(USUAL)
    await ev.evaluate(Model(result, "wrong"), 1, result)
    assert sum(result.right.values()) == 0 and sum(result.asked.values()) == 60
    assert len(result.notes) == 60


async def test_short_texts_go_to_the_stronger_model_as_in_the_bot():
    result = ev.Result(USUAL)
    model = Model(result)
    await ev.evaluate(model, 1, result)
    assert {text for text, careful in model.asked if careful} == {
        text for text in KNOWN if len(text.split()) <= 4
    }
    assert result.used[STRONG][0] + result.used[USUAL][0] == 60


async def test_the_right_words_in_the_wrong_language_do_not_count():
    """The model took a mix of the languages for Ukrainian and answered in Russian."""
    case = next(case for case in ev.CASES if case.kind == "суржик")
    result = ev.Result(USUAL)
    model = Model(result)

    async def confused(text, careful=False):
        return answer(Direction.UK_RU, "Я вчера ходил в больницу, врач сказал лежать.")

    model.translate_auto = confused
    await ev.evaluate(model, 1, result, (case,))
    assert sum(result.right.values()) == 0 and "не та мова" in result.notes[0]


async def test_a_wrong_key_is_not_tried_again():
    result = ev.Result(USUAL)
    model = Model(result, error="AuthenticationError")
    await ev.evaluate(model, 1, result)
    assert len(model.asked) <= common.AT_ONCE and result.failed == 60
    assert "не відповідає: AuthenticationError" in ev.report([result], 1)


async def test_a_busy_server_is_asked_again():
    result = ev.Result(USUAL)
    model = Model(result, error="RateLimitError")
    with pytest.raises(ProviderError):
        await ev.Patient(model, result).translate_auto("цвіркун", careful=True)
    assert len(model.asked) == common.TRIES and not result.dead


async def test_the_report(monkeypatch, capsys):
    monkeypatch.setattr(
        ev, "make_provider", lambda name, _, result: Model(result, "wrong" if "+" in name else "right")
    )
    names = [USUAL, f"{USUAL}+claude-sonnet-5-6"]
    assert await ev.main(ev.arguments(["--", *names]), {}) == 0
    text = capsys.readouterr().out
    short = sum(len(example.split()) <= 4 for example in KNOWN)
    price = short * 0.003 + (60 - short) * 0.00015  # 1000 and 100 tokens an answer
    assert f"| {USUAL} | 60 з 60 (100%) | 30 з 30 | 30 з 30 | 0 | 0 | 0.0 с |" in text
    assert f"| {USUAL}: {60 - short}, {STRONG}: {short} | {ev.dollars(price)} |" in text
    assert "| українською: суржик | 5 з 5 | 0 з 5 |" in text
    assert "- «цвіркун» → «свиристель», наприклад: «сверчок»" in text
    assert (
        "- немає відповіді: «кульбаба», модель написала непридатне: «кульбаба»" in text
    )  # the same word again: the bot would not show it


def test_a_model_without_a_price_is_not_guessed():
    result = ev.Result("claude-new-9")
    result.count("translate", "claude-new-9", 1000, 100)
    assert result.price() is None


@pytest.mark.parametrize("name", ["deepseek-ai/DeepSeek-V4.1-Flash-1017", "claude-haiku-5-5@low", USUAL])
def test_a_wrong_name_or_no_key_is_said_at_once(name):
    with pytest.raises(SystemExit):
        ev.make_provider(name, {}, ev.Result(name))


def test_the_stronger_model_is_that_of_the_bot_unless_named():
    keys = {"ANTHROPIC_API_KEY": "test"}
    assert ev.make_provider(USUAL, keys, ev.Result("")).lesson_model == Settings.llm_lesson_model
    named = ev.make_provider(f"{USUAL}+claude-sonnet-5-6", keys, ev.Result(""))
    assert (named.model, named.lesson_model) == (USUAL, "claude-sonnet-5-6")
