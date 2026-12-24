"""Words users flagged with 🐞: a Ukrainian word came back as another Ukrainian
word or as an invented one. The words themselves are now in the dictionary; the
other tests are about the causes."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from bot.handlers import translation as th
from bot.language import Direction
from bot.models.translation import Source, WiktionaryEntry
from bot.providers.anthropic import AnthropicProvider
from bot.providers.base import ProviderError
from bot.providers.wiktionary import parse_ukrainian_section
from tests.conftest import FakeLLM, FakeWiktionary, make_context, make_update

ENTRY = WiktionaryEntry(word="зелепукатий", pos="прикм.", definitions=("изумрудный",), url="u")


@pytest.mark.parametrize(
    ("word", "russian"),
    [
        ("співзасновник", "сооснователь"),
        ("наче", "словно"),
        ("знаний", "известный"),
        ("креснути", "чиркнуть"),
        ("тамити", "утолять"),
        ("брунька", "почка"),
        ("жагучий", "жгучий"),
        ("пахощі", "благоухание"),
    ],
)
async def test_flagged_words_come_from_the_dictionary(make_services, word, russian):
    llm = FakeLLM(auto='{"source": "ru", "translation": "вигадка"}')
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k")
    update = make_update(word)
    await th.on_text(update, make_context(svc))
    assert russian in update.effective_message.sent[-1]["text"]
    assert llm.calls == []


async def test_wiktionary_goes_before_the_model_for_a_ukrainian_word(make_services):
    llm = FakeLLM(auto='{"source": "ru", "translation": "вигадка"}')
    svc = make_services(llm=llm, wiktionary=FakeWiktionary({ENTRY.word: ENTRY}), ANTHROPIC_API_KEY="k")
    update = make_update(ENTRY.word)
    await th.on_text(update, make_context(svc))
    assert "изумрудный" in update.effective_message.sent[-1]["text"]
    assert llm.calls == []


async def test_the_model_decides_when_the_word_is_russian_too(make_services):
    both = FakeWiktionary({ENTRY.word: replace(ENTRY, also_russian=True)})
    svc = make_services(wiktionary=both)
    assert not await svc.translation.is_ukrainian_word(ENTRY.word)
    down = make_services(wiktionary=FakeWiktionary(fail=True))
    assert not await down.translation.is_ukrainian_word(ENTRY.word)


def test_a_page_with_a_russian_section_is_marked():
    uk = "= {{-uk-}} =\n\n=== Семантические свойства ===\n\n==== Значение ====\n# пример\n"
    assert not parse_ukrainian_section("слово", uk).also_russian
    assert parse_ukrainian_section("слово", "= {{-ru-}} =\nтекст\n\n" + uk).also_russian


async def test_a_synonym_in_the_same_language_is_not_a_translation(make_services):
    llm = FakeLLM(auto='{"source": "uk", "translation": "брунька"}')
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k")
    assert svc.dictionary.has_uk("брунька") and not svc.dictionary.has_ru("брунька")
    assert await svc.translation.translate_auto("зюзюкало") is None


async def test_short_texts_go_to_the_stronger_model(make_services):
    llm = FakeLLM(auto='{"source": "uk", "translation": "штука"}', translate="штука")
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k")
    result, direction = await svc.translation.translate_auto("зюзюкало")
    assert llm.careful and result.source is Source.LLM and direction is Direction.UK_RU
    await svc.translation.translate_auto("одне два три чотири п'ять")
    assert not llm.careful
    await svc.translation.translate_word("зюзюкало", Direction.UK_RU)
    assert llm.careful


async def test_careful_means_the_lesson_model():
    provider = AnthropicProvider("k", "small", lesson_model="strong")
    asked = []

    async def create(**kwargs):
        asked.append(kwargs["model"])
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="ok")])

    provider._client = SimpleNamespace(messages=SimpleNamespace(create=create))
    await provider.translate_auto("слово", careful=True)
    await provider.translate_auto("слово")
    await provider.translate("слово", "uk", "ru", careful=True)
    assert asked == ["strong", "small", "strong"]


def _provider(answers):
    provider = AnthropicProvider("k", "small", lesson_model="strong")
    asked = []

    async def create(**kwargs):
        asked.append(kwargs)
        text = answers[kwargs["model"]]
        content = [SimpleNamespace(type="thinking", thinking="…")]
        if text:
            content.append(SimpleNamespace(type="text", text=text))
        return SimpleNamespace(content=content, stop_reason="end_turn" if text else "max_tokens")

    provider._client = SimpleNamespace(messages=SimpleNamespace(create=create))
    return provider, asked


async def test_the_strong_model_has_room_to_think():
    provider, asked = _provider({"strong": "ok"})
    assert await provider.translate("слово", "uk", "ru", careful=True) == "ok"
    assert asked[0]["max_tokens"] >= 4000 and asked[0]["output_config"] == {"effort": "low"}


async def test_the_small_model_answers_when_the_strong_one_only_thought():
    provider, asked = _provider({"strong": "", "small": "жгучими ароматами"})
    assert await provider.translate_auto("жагучими пахощами", careful=True) == "жгучими ароматами"
    assert [call["model"] for call in asked] == ["strong", "small"]
    assert "output_config" not in asked[1]


def test_part_of_speech_comes_from_the_grammar_block():
    page = (
        "= {{-uk-}} =\n\n=== Морфологические и синтаксические свойства ===\n{{%s uk |слоги=}}\n\n"
        "=== Произношение ===\n\n=== Семантические свойства ===\n==== Значение ====\n# [[пример]]\n\n"
        "=== Родственные слова ===\n{{родств-блок\n|глаголы=\n|наречия=\n}}\n"
    )
    assert parse_ukrainian_section("слово", page % "adv").pos == "присл."
    assert parse_ukrainian_section("слово", page % "conj").pos == "спол."
    assert parse_ukrainian_section("слово", page % "щось").pos == ""


class Scripted(FakeLLM):
    """Answers from lists, and remembers the directions it was asked for."""

    def __init__(self, auto, translate=()):
        super().__init__()
        self.autos, self.translations, self.asked = list(auto), dict(translate), []

    async def translate_auto(self, text, careful=False):
        self.asked.append("auto-careful" if careful else "auto")
        return self.autos.pop(0)

    async def translate(self, text, source, target, careful=False):
        self.asked.append(f"{source}-{target}")
        return self.translations.get(f"{source}-{target}", "")


async def test_a_phrase_translated_into_itself_is_already_ukrainian(make_services):
    # No і, ї, є, ґ in it: the model took it for Russian and gave it back unchanged,
    # and MyMemory then "translated" it into another Ukrainian phrase.
    llm = Scripted(
        ['{"source": "ru", "translation": "жагучими пахощами"}'],
        {"uk-ru": "жгучими ароматами", "ru-uk": "жагучими пахощами"},
    )
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k")
    result, direction = await svc.translation.translate_auto("жагучими пахощами")
    assert (result.text, direction) == ("жгучими ароматами", Direction.UK_RU)
    assert llm.asked == ["auto-careful", "uk-ru"]


async def test_a_word_written_the_same_in_both_languages_is_asked_once_more_only(make_services):
    llm = Scripted(['{"source": "ru", "translation": "парк"}'], {"uk-ru": "парк"})
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k")
    assert await svc.translation.translate_auto("парк") is None
    assert llm.asked == ["auto-careful", "uk-ru"]


async def test_an_answer_in_the_wrong_language_is_asked_again_in_the_same_direction(make_services):
    llm = Scripted(['{"source": "uk", "translation": "пекучі аромати"}'], {"uk-ru": "жгучими ароматами"})
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k")
    result, direction = await svc.translation.translate_auto("жагучими пахощами")
    assert (result.text, direction) == ("жгучими ароматами", Direction.UK_RU)


async def test_an_unreadable_answer_goes_to_the_main_model(make_services):
    llm = Scripted(["жгучими ароматами", '{"source": "uk", "translation": "жгучими ароматами"}'])
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k")
    result, direction = await svc.translation.translate_auto("жагучими пахощами")
    assert (result.text, direction) == ("жгучими ароматами", Direction.UK_RU)
    assert llm.asked == ["auto-careful", "auto"]


class Refused(Exception):
    status_code = 400


def _sampled(refuse=False, broken=False):
    provider = AnthropicProvider("k", "small", lesson_model="strong", temperature=0.2, top_k=40)
    asked = []

    async def create(**kwargs):
        asked.append(kwargs)
        if broken or (refuse and "extra_body" in kwargs):
            raise Refused
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="ok")])

    provider._client = SimpleNamespace(messages=SimpleNamespace(create=create))
    return provider, asked


async def test_temperature_and_top_k_go_to_the_usual_model_only():
    provider, asked = _sampled()
    await provider.check("текст")
    await provider.review_letter("лист")  # the strong model refuses such settings
    assert asked[0]["extra_body"] == {"temperature": 0.2, "top_k": 40}
    assert asked[1]["model"] == "strong" and "extra_body" not in asked[1]
    usual, sent = _provider({"small": "ok"})  # nothing is set: nothing is sent
    await usual.check("текст")
    assert "extra_body" not in sent[0]


async def test_a_model_that_refuses_them_still_answers():
    provider, asked = _sampled(refuse=True)
    assert await provider.check("текст") == "ok" and await provider.check("ще") == "ok"
    assert ["extra_body" in call for call in asked] == [True, False, False]  # asked once, then left alone
    provider, asked = _sampled(broken=True)  # another reason for the refusal: the settings stay
    with pytest.raises(ProviderError):
        await provider.check("текст")
    assert provider._sampling
