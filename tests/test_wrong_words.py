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
