"""A ready grammar section sent as a file goes into the deck word for word, and is updated in place."""

import random
from datetime import date
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from bot.handlers import ingest
from bot.handlers.topics import _name
from bot.services import grammar
from bot.services.deck import DeckEditor, load_cards
from bot.services.topics import (
    ADJECTIVE,
    GRAMMAR,
    OTHER,
    VERB,
    WORDS,
    Scope,
    VocabItem,
    extract_items,
    extract_rules,
    make_question,
    part_of_speech,
    subtopics,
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


async def test_one_file_can_hold_several_sections(make_services):
    svc, _llm, memory = _services(make_services)
    verbs = (
        SECTION.replace("📘 Давальний відмінок", "📘 Наказовий спосіб")
        .replace("#відмінки #давальний", "#дієслова #наказовий_спосіб")
        .replace("Я подарував", "Я приніс")
    )
    message = await _send(svc, f"{SECTION}\n---\n\n{verbs}")
    assert [card.id for card in load_cards(memory.text)] == ["R01", "T001", "T002"]
    assert "Додав розділи: 2" in _said(message)
    assert svc.deck.batches.get() == ["T001", "T002"]
    before = memory.text
    await _send(svc, f"{SECTION}\n---\n\nце не розділ")  # one bad piece: nothing is written
    assert memory.text == before


def test_topics_other_than_cases_open_one_level_deeper():
    def card(name, title, tags, text=SECTION):
        body = text.replace("📘 Давальний відмінок", f"📘 {title}").replace("#відмінки #давальний", tags)
        return SimpleNamespace(id=name, text=body.replace("Я подарував", f"{title}: я дав"))

    old = "🧠 Наказ: «-и»\n\nПід наголосом.\n\n❌ пишь\n✅ пиши\n\n#правило #дієслова"
    cards = [
        SimpleNamespace(id="R1", text=f"{old} #наказовий_спосіб"),
        SimpleNamespace(id="R2", text=old.replace("«-и»", "«-ь»").replace("пиши", "сядь") + " #вид"),
        card("T1", "Теперішній час", "#дієслова #теперішній_час"),
        card("T2", "Наказовий спосіб", "#дієслова #наказовий_спосіб"),
    ]
    items = extract_items(cards)
    paths = {getattr(item, "title", ""): item.path for item in items}
    assert paths["Наказовий спосіб"] == ("дієслова", "наказовий_спосіб")
    assert paths["Наказ: «-и»"] == ("дієслова", "наказовий_спосіб")  # the old short rule joins its section
    assert paths["Наказ: «-ь»"] == ("дієслова",)  # no section for it: stays where it was
    inner = subtopics(Scope(GRAMMAR, ("дієслова",)), items)
    assert [scope.path[-1] for scope in inner] == ["теперішній_час", "наказовий_спосіб"]
    assert _name(inner[1]) == "Дієслова › наказовий спосіб"


def test_a_russian_hint_is_allowed_by_hand_and_refused_from_the_model():
    data = ("форма", "Купи ___ на потяг.", "билеты", ["квитки"], ["білети"], "Билет — квиток.")
    assert grammar.make_exercise(*data) is not None
    assert grammar.make_exercise(*data, need_why=True) is None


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


WORD_LISTS = """📚 Кухня

1. пательня — на ній смажать яєчню
2. будь-що — усе без винятку

#слова #дім

---

📚 Їжа

1. кріп — зелена трава з тонкими листочками
2. Пате́льня — повтор з іншого списку

#слова #їжа
"""


async def test_a_ready_list_of_words_goes_to_the_topics_only(make_services):
    svc, llm, memory = _services(make_services)
    message = await _send(svc, WORD_LISTS, name="slova.md")
    cards = load_cards(memory.text)
    assert [card.id for card in cards] == ["R01", "T001", "T002"]  # T: never in the class chat
    said = _said(message)
    assert "Додав 3 слова" in said and "#дім: +2" in said and "#їжа: +1" in said and "Ще 1" in said
    words = {item.word: item.topic for item in extract_items(cards) if isinstance(item, VocabItem)}
    assert words == {"пательня": "дім", "будь-що": "дім", "кріп": "їжа"}
    assert llm.calls == []
    before = memory.text
    again = await _send(svc, WORD_LISTS, name="slova.md")
    assert memory.text == before and "вже є в деці" in _said(again)


async def test_a_broken_list_of_words_changes_nothing(make_services):
    svc, _llm, memory = _services(make_services)
    message = await _send(svc, WORD_LISTS.replace("2. будь-що — усе", "2. будь-що усе"), name="slova.md")
    assert memory.text == DECK and "Не можу прочитати список слів" in _said(message)


def test_small_topics_are_shown_inside_bigger_ones():
    def words(name, tag, *pairs):
        lines = "\n".join(f"{n}. {word} — {note}" for n, (word, note) in enumerate(pairs, 1))
        return SimpleNamespace(id=name, text=f"📚 Слова\n\n{lines}\n\n#слова #{tag}")

    cards = [
        words("V1", "професії", ("кухар", "готує в ресторані")),
        words("V2", "робота", ("звіт", "документ про зроблене")),
        words("V3", "здоров’я", ("ліки", "їх купують в аптеці")),
        words("V4", "медицина", ("нежить", "коли тече з носа")),
    ]
    items = extract_items(cards)
    assert {item.word: item.topic for item in items} == {
        "кухар": "робота",
        "звіт": "робота",
        "ліки": "медицина",
        "нежить": "медицина",
    }
    assert len(subtopics(Scope(WORDS), items)) == 2


def test_a_tiny_rule_topic_moves_only_where_its_section_exists():
    rule = SimpleNamespace(
        id="R1", text="🧠 Гірший за\n\nЗ «за».\n\n❌ гірше нього\n✅ гірше за нього\n\n#правило #порівняння"
    )
    alone = extract_items([rule])
    assert alone[0].path == ("порівняння",)
    section = SECTION.replace("📘 Давальний відмінок", "📘 Ступені").replace(
        "#відмінки #давальний", "#прикметники #ступені"
    )
    items = extract_items([rule, SimpleNamespace(id="T1", text=section)])
    assert {item.path for item in items} == {("прикметники", "ступені")}
    assert items[0].key == alone[0].key  # the progress stays


def test_an_old_rule_that_a_section_repeats_is_not_shown_to_read_but_is_still_asked():
    def rule(name, title):
        text = f"🧠 {title}\n\nПояснення.\n\n❌ бачу брат {name}\n✅ бачу брата {name}\n\n#правило #відмінки"
        return SimpleNamespace(id=name, text=text)

    cards = [rule("R48", "Знахідний: істота чи предмет"), rule("R45", "Дієслово керує родовим")]
    # Without the section the short card is the only place to read the rule.
    assert [item.card for item in extract_rules(cards)] == ["R48", "R45"]
    before = {item.key for item in extract_items(cards)}

    cards.append(SimpleNamespace(id="T1", text=SECTION))
    shown = extract_rules(cards)
    assert [item.card for item in shown if not item.parts] == ["R45"]
    assert any(item.parts for item in shown)
    assert before <= {item.key for item in extract_items(cards)}  # practice and progress stay
