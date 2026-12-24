"""Provider parsing with httpx.MockTransport: no real network."""

import httpx
import pytest

from bot.providers.base import ProviderError
from bot.providers.mymemory import MyMemoryProvider
from bot.providers.wiktionary import WiktionaryProvider, parse_ukrainian_section

WIKITEXT = """= {{-uk-}} =
=== Морфологические и синтаксические свойства ===
{{сущ uk m a 1a}}
=== Произношение ===
{{transcription-uk|kʲit}}
=== Семантические свойства ===
==== Значение ====
# [[кот]] {{пример|Кіт спить.}}
==== Синонимы ====
# [[котик]]
"""


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_mymemory_ok():
    def handler(request):
        return httpx.Response(
            200, json={"responseStatus": 200, "responseData": {"translatedText": "кот", "match": 1}}
        )

    result = await MyMemoryProvider(client(handler)).translate("кіт", "uk", "ru")
    assert result.text == "кот" and result.source.value == "mymemory"


async def test_mymemory_quota_message_is_error():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "responseStatus": 200,
                "responseData": {"translatedText": "MYMEMORY WARNING: YOU USED ALL"},
            },
        )

    with pytest.raises(ProviderError):
        await MyMemoryProvider(client(handler)).translate("кіт", "uk", "ru")


async def test_retries_are_bounded(monkeypatch):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(503)

    async def no_sleep(_):
        return None

    monkeypatch.setattr("bot.providers.base.asyncio.sleep", no_sleep)
    with pytest.raises(ProviderError):
        await MyMemoryProvider(client(handler)).translate("кіт", "uk", "ru")
    assert len(calls) == 3


async def test_timeout_becomes_provider_error(monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout("slow")

    async def no_sleep(_):
        return None

    monkeypatch.setattr("bot.providers.base.asyncio.sleep", no_sleep)
    with pytest.raises(ProviderError) as exc:
        await MyMemoryProvider(client(handler)).translate("кіт", "uk", "ru")
    assert "кіт" not in str(exc.value)


async def test_wiktionary_parse_and_cache():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json={"parse": {"wikitext": {"*": WIKITEXT}}})

    provider = WiktionaryProvider(client(handler))
    entry = await provider.lookup("кіт")
    assert entry.definitions == ("кот",) and entry.pos == "ім."
    assert entry.url.startswith("https://ru.wiktionary.org/wiki/")
    await provider.lookup("кіт")
    assert len(calls) == 1


async def test_wiktionary_missing_page():
    def handler(request):
        return httpx.Response(200, json={"error": {"code": "missingtitle"}})

    assert await WiktionaryProvider(client(handler)).lookup("абв") is None


def _page(meanings: str) -> str:
    return (
        "= {{-uk-}} =\n\n=== Семантические свойства ===\n\n==== Значение ====\n"
        f"{meanings}\n# \n\n==== Синонимы ====\n# \n# \n"
    )


def _meanings(wikitext: str):
    entry = parse_ukrainian_section("слово", _page(wikitext))
    return entry and entry.definitions


def test_wiktionary_page_without_a_meaning_is_no_entry():
    # "подбати", "піклуватися": the page exists, the meaning was never written.
    assert _meanings("# {{помета.|uk}} {{пример||перевод=}}") is None
    assert _meanings("# {{помета|разг.}} {{пример||перевод=}}") is None


def test_wiktionary_label_language_is_not_a_part_of_the_meaning():
    assert _meanings("# {{помета.|uk}} [[забывать]] {{пример||перевод=}}") == ("забывать",)
    assert _meanings("# {{перех.|uk}} {{разг.|uk}} [[работать]], [[зарабатывать]]") == (
        "работать, зарабатывать",
    )
    assert _meanings("# {{помета|без дополнения:}} [[шарить]] (ощупью)") == (
        "(без дополнения:) шарить (ощупью)",
    )
    assert _meanings("# [[я]]") == ("я",)


def test_wiktionary_example_with_a_highlighted_word():
    text = (
        "# [[любить]] (''человека'') {{пример|Я {{выдел|кохаю}} його.|перевод=Я {{выдел|люблю}} его.|Автор}}"
    )
    entry = parse_ukrainian_section("кохати", _page(text))
    assert entry.definitions == ("любить (человека)",)
    assert entry.examples == ("Я кохаю його.",)


@pytest.mark.parametrize(
    ("word", "grammar", "stress"),
    [
        (
            "кошторис",
            "{{сущ uk m ina 1a|основа=кошто́рис|слоги={{по-слогам|кош|то́|рис}}}}",
            "кошто́рис",
        ),
        ("кошторис", "{{по-слогам|кош|то́|.|рис}}", "кошто́рис"),
        ("об'єднання", "{{по-слогам|об’|є́д|на|ння}}", "об'є́днання"),
        ("кошторис", "{{по-слогам|кош|то|рис}}", ""),  # no mark on the page
        ("кошторис", "{{по-слогам|кош|то́|рис}} {{по-слогам|кош|то|ри́с}}", ""),  # two different ones
        ("кошторис", "кошто́рису", ""),  # another form of the word
    ],
)
def test_wiktionary_stress_is_taken_only_when_it_is_certain(word, grammar, stress):
    page = (
        "= {{-uk-}} =\n=== Морфологические и синтаксические свойства ===\n"
        f"{grammar}\n=== Семантические свойства ===\n==== Значение ====\n# [[смета]]\n"
    )
    assert parse_ukrainian_section(word, page).stress == stress
