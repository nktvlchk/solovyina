"""A ready grammar section sent as a file goes into the deck word for word, and is updated in place."""

import random
from datetime import date
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from bot.handlers import ingest
from bot.services import grammar
from bot.services.deck import DeckEditor, load_cards
from bot.services.topics import (
    ADJECTIVE,
    OTHER,
    VERB,
    VocabItem,
    extract_items,
    make_question,
    part_of_speech,
)
from bot.storage.repositories import DeckBatchRepository
from tests.conftest import FakeLLM, make_context, make_update

DECK = """# deck
<!-- CARDS_START -->

---

<!-- R01 -->
🧠 Перше

текст першої картки

#правило #правопис

<!-- CARDS_END -->
"""
SECTION = """📘 Давальний відмінок

🔹 Коли вживаємо
Питання «кому?», «чому?».

✏️ Вставте слово
1. Я подарував ___ книжку. (брат)
✅ братові | брату
❌ брата | братом
💡 Обидві форми правильні.

2. Тут немає пропуску. (брат)
✅ братові
❌ брата

#розділ #відмінки #давальний
"""


class MemoryDeck:
    def __init__(self, text):
        self.text = text

    async def read(self):
        return self.text

    async def write(self, text):
        self.text = text


def _services(make_services):
    llm = FakeLLM(lesson="{}")
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k", ADMIN_IDS="5")
    memory = MemoryDeck(DECK)
    svc.deck = DeckEditor(memory, DeckBatchRepository(svc.db), date(2026, 10, 8), ZoneInfo("Europe/Lisbon"))
    return svc, llm, memory


def _document(data: bytes, name="davalnyi.md"):
    async def download():
        return bytearray(data)

    async def get_file():
        return SimpleNamespace(download_as_bytearray=download)

    return SimpleNamespace(file_name=name, mime_type="text/markdown", file_size=len(data), get_file=get_file)


async def _send(svc, text, user=5, name="davalnyi.md"):
    update = make_update("", user_id=user)
    update.effective_message.document = _document(text.encode("utf-8"), name)
    await ingest.on_private_document(update, make_context(svc))
    return update.effective_message


def _said(message) -> str:
    return str([vars(message)])


async def test_a_ready_section_is_added_without_the_model(make_services):
    svc, _llm, memory = _services(make_services)
    message = await _send(svc, SECTION)
    cards = load_cards(memory.text)
    assert [card.id for card in cards] == ["R01", "T001"]
    section = grammar.parse_section(cards[-1].text)
    assert section.exercises[0].answers == ("братові", "брату")
    assert len(section.exercises) == 1
    assert "Пропустив 1" in _said(message)  # the exercise without a gap is reported, not hidden
    assert svc.deck.batches.get() == ["T001"]


async def test_the_same_section_is_replaced_and_keeps_its_id_and_progress(make_services):
    svc, _llm, memory = _services(make_services)
    await _send(svc, SECTION)
    before = {item.key for item in extract_items(load_cards(memory.text))}
    await _send(svc, SECTION.replace("Питання «кому?»", "Відповідає на питання «кому?»"))
    cards = load_cards(memory.text)
    assert [card.id for card in cards] == ["R01", "T001"]
    assert "Відповідає на питання" in cards[-1].text
    assert {item.key for item in extract_items(cards)} == before
    assert await svc.deck.undo() == ()  # a corrected section is not deleted by /deck_undo
    assert len(load_cards(memory.text)) == 2


async def test_other_files_and_other_people_change_nothing(make_services):
    svc, _llm, memory = _services(make_services)
    message = await _send(svc, "просто нотатки")
    assert "не схоже" in _said(message)
    await _send(svc, SECTION, user=6)
    assert memory.text == DECK


async def test_learn_with_a_section_in_the_text_skips_the_model(make_services):
    svc, _llm, memory = _services(make_services)
    update = make_update("", user_id=5)
    await ingest.ingest_private_text(update, make_context(svc), SECTION)
    assert load_cards(memory.text)[-1].id == "T001"


def test_part_of_speech():
    assert part_of_speech("подбати", "позаботиться") == VERB
    assert part_of_speech("перекона́ти", "навести аргументи, після яких людина погодиться") == VERB
    assert part_of_speech("діти", "дети") == OTHER
    assert part_of_speech("мати", "мать") == OTHER
    assert part_of_speech("квіти", "рослини з пелюстками") == OTHER
    assert part_of_speech("корисний", "полезный") == ADJECTIVE


def test_a_verb_gets_verbs_as_wrong_options():
    item = VocabItem("k", "Мої слова", "подбати", "позаботиться", own=True, translated=True)
    nouns = [
        VocabItem(f"n{n}", "Мої слова", word, note, own=True, translated=True)
        for n, (word, note) in enumerate([("кіт", "кот"), ("стіл", "стол"), ("ніч", "ночь"), ("рік", "год")])
    ]
    for seed in range(20):
        question = make_question(item, [item, *nouns], random.Random(seed))
        for option in question.options:
            assert option.endswith(("ти", "тися", "ть", "ться")), question.options


def test_a_class_verb_prefers_verbs_from_other_topics():
    item = VocabItem("k", "одяг", "личити", "пасувати людині за кольором")
    nouns = [VocabItem(f"n{n}", "одяг", f"річ{n}", f"предмет номер {n}") for n in range(5)]
    verbs = [
        VocabItem("v1", "дії", "шукати", "намагатися знайти"),
        VocabItem("v2", "дії", "чекати", "залишатися на місці до приходу"),
        VocabItem("v3", "дії", "мріяти", "уявляти бажане"),
    ]
    for seed in range(20):
        question = make_question(item, [item, *nouns, *verbs], random.Random(seed))
        assert not any("річ" in option or "предмет" in option for option in question.options)


def test_an_answer_that_opens_the_sentence_is_capitalised():
    text = SECTION.replace("Я подарував ___ книжку.", "___ потрібна книжка.")
    item = next(iter(extract_items([SimpleNamespace(id="T001", text=text)])))
    question = make_question(item, [item], random.Random(1))
    assert question.answer.startswith("<b>Братові</b> (або <b>Брату</b>)")
