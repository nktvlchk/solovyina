"""Grammar sections: the whole rule to read in parts, exercises where every right form counts."""

import json
import random
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import drip
import pytest

from bot.handlers import ingest, topics
from bot.providers import anthropic as anthropic_provider
from bot.services import grammar
from bot.services.deck import DeckEditor, load_cards, replace_cards
from bot.services.lesson_cards import LessonRejected, SectionDraft, only_new, parse_lesson, render_visible
from bot.services.notes import find_weak
from bot.services.topics import (
    GRAMMAR,
    ExerciseItem,
    RuleItem,
    Scope,
    extract_items,
    extract_rules,
    make_poll,
    make_question,
)
from bot.storage.repositories import DeckBatchRepository
from tests.conftest import FakeLLM, make_context, make_update

EXAMPLE = Path(__file__).resolve().parents[1] / "docs" / "deck.example.md"
START = date(2026, 10, 8)
WED = date(2026, 12, 16)
DATIVE = Scope(GRAMMAR, ("відмінки", "давальний"))
CASES = Scope(GRAMMAR, ("відмінки",))


def _example_cards():
    return load_cards(EXAMPLE.read_text(encoding="utf-8"))


def _section_text() -> str:
    return _example_cards()[-1].text


def _exercise(sentence, base, answers, wrong, why="Чому так — коротко.", kind="insert"):
    return {
        "type": kind,
        "sentence": sentence,
        "base": base,
        "answers": answers,
        "wrong": wrong,
        "why": why,
    }


GOOD = [
    _exercise("Я подарував ___ книжку.", "брат", ["братові", "брату"], ["брата", "братом"]),
    # «учню» is right too: it must not be offered as a wrong form, «учня» stays.
    _exercise("Учителька пояснила ___ правило.", "учень", ["учневі"], ["учню", "учня"]),
    _exercise("Ми щонеділі телефонуємо ___.", "бабуся", ["бабусі"], ["бабусю"], kind="form"),
    _exercise("Дякую ___ за допомогу.", "ти", ["тобі"], ["тебе"], kind="error"),
]
BAD = [
    _exercise("Тут немає пропуску.", "брат", ["братові"], ["брата"]),
    _exercise("Я дав ___ і ___ книжки.", "брат", ["братові"], ["брата"]),
    _exercise("Я дзвоню ___.", "мама", ["мамі"], ["мамі"]),  # the wrong form is the right one
    _exercise("Я пишу ___.", "друг", ["другові"], ["другу"]),  # the only wrong form is right too
    _exercise("Я дякую ___.", "ви", ["вам"], ["вас"], why=""),  # no «why»
    _exercise("Мы даём ___ книгу.", "брат", ["братові"], ["брата"]),  # Russian letters
    _exercise("Перекладіть ___.", "речення", ["речення"], ["слово"], kind="translate"),
    "не вправа",
]
RULE = [
    {
        "heading": "Коли вживаємо",
        "text": "Відповідає на питання «кому?», «чому?».\nКому щось дають чи кажуть.",
    },
    {
        "heading": "Закінчення в однині",
        "text": "Жіночий рід: -і, -ї — мамі, Марії.\n---\nЧоловічий рід: -ові або -у.",
    },
]


def _lesson(rule=RULE, exercises=(*GOOD, *BAD), topic="відмінки", case="давальний", extra=()) -> str:
    card = {
        "type": "section",
        "title": "Давальний відмінок",
        "case": case,
        "rule": rule,
        "exercises": exercises,
    }
    return json.dumps({"topic": topic, "cards": [card, *extra]}, ensure_ascii=False)


class MemoryDeck:
    def __init__(self, text: str):
        self.text = text
        self.writes = 0

    async def read(self) -> str:
        return self.text

    async def write(self, text: str) -> None:
        self.text = text
        self.writes += 1


DECK = """# deck
<!-- CARDS_START -->

---

<!-- R01 -->
🧠 Перше

текст першої картки

#правило #правопис

<!-- CARDS_END -->
"""


def _editor(svc, text=DECK) -> MemoryDeck:
    memory = MemoryDeck(text)
    svc.deck = DeckEditor(memory, DeckBatchRepository(svc.db), START, ZoneInfo("Europe/Lisbon"))
    return memory


# ------------------------------------------------------------------ format


def test_the_example_section_reads_back_exactly_as_written():
    section = grammar.parse_section(_section_text())
    assert section.title == "Давальний відмінок" and section.tags == ("відмінки", "давальний")
    assert [heading for heading, _ in section.parts] == [
        "Коли вживаємо",
        "Закінчення в однині",
        "Множина",
        "Займенники",
    ]
    kinds = [exercise.kind for exercise in section.exercises]
    assert kinds == [grammar.INSERT] * 2 + [grammar.FORM] * 3 + [grammar.ERROR] * 2
    first = section.exercises[0]
    assert (first.sentence, first.base, first.answers) == (
        "Я подарував ___ книжку.",
        "брат",
        ("братові", "брату"),
    )
    assert section.exercises[4].sentence == "" and section.exercises[4].base == "Андрій"
    assert grammar.render_section(section) == _section_text()


def test_both_dative_forms_of_a_masculine_noun_are_parallel():
    for one, other in [
        ("братові", "брату"),
        ("учневі", "учню"),
        ("Андрієві", "Андрію"),
        ("моєму братові", "моєму брату"),
    ]:
        assert grammar.parallel(one, other) and grammar.parallel(other, one)
    for one, other in [
        ("братові", "брата"),
        ("мамі", "маму"),
        ("мого брата", "моєму брату"),
        ("брату", "брату"),
    ]:
        assert not grammar.parallel(one, other)


def test_an_exercise_must_hold_together():
    make = grammar.make_exercise
    kept = make(grammar.INSERT, "Я пишу __ листа.", "друг", ["другові"], ["другу", "друга"], "чому")
    assert kept.sentence == "Я пишу ___ листа." and kept.wrong == ("друга",)  # «другу» is right too
    assert make(grammar.INSERT, "Я пишу ___.", "друг", ["другові"], ["другу"]) is None
    assert make(grammar.INSERT, "Я пишу.", "друг", ["другові"], ["друга"]) is None
    assert make(grammar.INSERT, "Я пишу ___.", "", ["другові"], ["друга"]) is None  # no word to put in
    assert make(grammar.ERROR, "Я пишу ___.", "", ["другові"], ["друга"]) is not None
    assert make(grammar.FORM, "", "Андрій", ["Андрієві"], ["Андрія"]) is not None
    assert make(grammar.INSERT, "Я пишу ___.", "друг", ["другові"], ["друга"], need_why=True) is None
    four = make(grammar.INSERT, "Я пишу ___.", "друг", ["а", "б", "в", "г"], ["д"])
    assert four is None  # no room left for a wrong form on four buttons


def test_tricky_exercises_survive_the_deck_file():
    make = grammar.make_exercise
    tricky = (
        make(grammar.INSERT, "Я бачу ___ (у парку).", "брат", ["брата"], ["братові / братом"], "чому"),
        make(grammar.ERROR, "Дякую ___ (дуже)", "", ["тобі"], ["тебе"], "чому"),
        make(grammar.FORM, "", "моя сестра", ["моїй сестрі"], ["моєї сестри", "мою сестру"], ""),
        make(grammar.INSERT, "Налий ___ молока.", "кіт", ["котові | коту"], ["кота"], "чому"),
    )
    assert all(tricky) and tricky[0].wrong == ("братові", "братом")
    assert tricky[3].answers == ("котові", "коту")
    section = grammar.Section("Перевірка", (("", "Вступ без заголовка."),), tricky, ("давальний",))
    assert grammar.parse_section(grammar.render_section(section)) == section


def test_a_line_of_dashes_or_a_comment_cannot_break_the_deck():
    draft = parse_lesson(_lesson(rule=[{"heading": "Увага", "text": "один\n---\nдва <!-- CARDS_END -->"}]))[0]
    text = render_visible(draft)
    assert "\n---\n" not in text and "<!--" not in text
    deck = replace_cards(DECK, [*load_cards(DECK), drip.Card("T001", text)])
    assert [card.id for card in load_cards(deck)] == ["R01", "T001"]


# ------------------------------------------------------------- the model


def test_one_bad_exercise_does_not_throw_away_the_section():
    drafts = parse_lesson(_lesson())
    assert len(drafts) == 1 and isinstance(drafts[0], SectionDraft)
    draft = drafts[0]
    assert len(draft.exercises) == len(GOOD) and draft.dropped == len(BAD)
    assert draft.exercises[1].wrong == ("учня",)
    assert len(draft.parts) == 2 and "Чоловічий рід" in draft.parts[1][1]
    assert render_visible(draft).endswith("#розділ #відмінки #давальний")


def test_a_section_keeps_its_rule_without_exercises_and_is_rejected_only_when_empty():
    only_rule = parse_lesson(_lesson(exercises=BAD))
    assert only_rule[0].parts and not only_rule[0].exercises
    with pytest.raises(LessonRejected):
        parse_lesson(_lesson(rule=[{"heading": "Що", "text": "Мы даём"}], exercises=BAD))
    # Words of the same handout still come through.
    vocab = {"type": "vocab", "title": "Родина", "items": [{"word": "брат", "note": "син тих самих батьків"}]}
    drafts = parse_lesson(_lesson(rule=[], exercises=BAD, extra=[vocab]))
    assert [type(draft).__name__ for draft in drafts] == ["VocabDraft"]


def test_a_long_part_of_the_rule_is_split_never_cut():
    text = "\n".join(f"Рядок {n}: " + "слово " * 40 for n in range(40))
    draft = parse_lesson(_lesson(rule=[{"heading": "Таблиця", "text": text}], exercises=GOOD))[0]
    assert len(draft.parts) > 1 and {heading for heading, _ in draft.parts} == {"Таблиця"}
    assert all(len(piece) <= grammar.MAX_PART for _, piece in draft.parts)
    assert "\n".join(piece for _, piece in draft.parts) == grammar.text_block(text)


def test_the_case_and_the_admins_topic_go_into_the_tags():
    assert render_visible(parse_lesson(_lesson(topic="", case="давальний"))[0]).endswith("#розділ #давальний")
    forced = parse_lesson(_lesson(), "давальний")[0]
    assert render_visible(forced).endswith("#розділ #давальний")
    no_case = parse_lesson(_lesson(case="космос"))[0]
    assert render_visible(no_case).endswith("#розділ #відмінки")


def test_prompt_asks_for_the_whole_rule_and_every_exercise():
    prompt = anthropic_provider.LESSON_SYSTEM
    assert anthropic_provider.LESSON_PROMPT_VERSION == "lesson-v6"
    assert "WHOLE rule and EVERY exercise" in prompt
    assert "do not shorten it, do not summarise it, do not add anything" in prompt
    assert "list both" in prompt and "Never a form that is also correct" in prompt
    assert '"type": "section"' in prompt and "about THIS word" in prompt
    assert anthropic_provider.LESSON_MAX_TOKENS >= 16000


# -------------------------------------------------------------------- deck


async def test_a_section_goes_to_topics_only_and_undo_removes_it(make_services):
    svc = make_services()
    memory = _editor(svc)
    vocab = {
        "type": "vocab",
        "title": "Родина",
        "items": [{"word": f"слово{n}", "note": f"значення {n}"} for n in range(3)],
    }
    rule = {
        "type": "rule",
        "title": "Дефіс",
        "body": "Пишемо через дефіс.",
        "wrong": "по новому",
        "right": "по-новому",
    }
    drafts = parse_lesson(_lesson(extra=[vocab, rule]))
    added = await svc.deck.add(drafts, today=WED)
    # The section comes first in the lesson, yet the chat gets the word list and the rule.
    assert added.ids == ("V01", "R02") and added.topic_only == ("T001",)
    assert added.sections[0].id == "T001" and added.sections[0].exercises == len(GOOD)
    assert added.sections[0].dropped == len(BAD) and added.sections[0].parts == 2
    cards = {card.id: card for card in load_cards(memory.text)}
    assert cards["T001"].first_day is None and grammar.is_section(cards["T001"].text)
    sent = drip.due_window(list(cards.values()), 0, 2000, START)
    assert "T001" not in {card.id for card, _ in sent}
    _number, total, waiting, _next, _last = await svc.deck.status(today=WED)
    assert total == 4 and waiting == 0
    assert await svc.deck.undo() == ("V01", "R02", "T001")


async def test_the_admin_hears_what_the_section_holds(make_services):
    llm = FakeLLM(lesson=_lesson())
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k", ADMIN_IDS="5")
    _editor(svc)
    update = make_update("/learn Давальний відмінок: роздатка", user_id=5)
    ctx = make_context(svc)
    ctx.bot = None
    await ingest.cmd_learn(update, ctx)
    text = update.effective_message.sent[-1]["text"]
    assert "🗂 Додав 1 картку у тему #відмінки." in text
    assert "📘 T001 «Давальний відмінок»: правило з 2 частин, 4 вправи." in text
    assert "Пропустив 8 вправ з неповними чи суперечливими даними." in text
    assert "лише в «📚 Теми › Граматика», у чат не йдуть" in text
    assert "Ще " not in text  # the section is not counted twice


def test_drip_never_sends_a_section_whatever_its_id():
    queue = [drip.Card(f"Q{n}", f"стара {n}") for n in range(3)]
    section = drip.Card("R05", _section_text())
    with_section = [queue[0], section, *queue[1:]]
    for day in range(6):
        plain = [(c.id, o) for c, o in drip.due_window(queue, day, day, START)]
        mixed = [(c.id, o) for c, o in drip.due_window(with_section, day, day, START)]
        assert plain == mixed  # skipped, and the queue does not move
    assert drip.topic_only(section) and not drip.topic_only(queue[0])


async def test_a_handout_sent_again_adds_only_what_is_new(make_services):
    svc = make_services()
    memory = _editor(svc)
    await svc.deck.add(parse_lesson(_lesson()), today=WED)
    assert await svc.deck.add(parse_lesson(_lesson()), today=WED) is None
    more = _exercise("Я допоміг ___ з уроками.", "сестра", ["сестрі"], ["сестру"])
    again = await svc.deck.add(parse_lesson(_lesson(exercises=[*GOOD, more])), today=WED)
    assert again.sections[0].exercises == 1 and again.sections[0].parts == 0
    newest = grammar.parse_section(load_cards(memory.text)[-1].text)
    assert newest.parts == () and newest.exercises[0].base == "сестра"
    # The rule is read once, the exercises of both cards are practised.
    items = extract_items(load_cards(memory.text))
    assert len([item for item in items if isinstance(item, ExerciseItem)]) == len(GOOD) + 1
    assert len([rule for rule in extract_rules(load_cards(memory.text)) if rule.parts]) == 1


def test_only_new_keeps_the_rule_of_a_different_section():
    known = [_section_text()]
    draft = parse_lesson(_lesson())[0]
    kept = only_new(known, (draft,))[0]
    assert kept.parts == draft.parts  # a different rule text, even with the same title
    # «брат», «бабуся» and «ти» are the example's own sentences; «учень» has another one.
    assert [exercise.base for exercise in kept.exercises] == ["учень"]


async def test_retag_keeps_the_section_and_repeat_does_not_copy_it(make_services):
    svc = make_services()
    memory = _editor(svc, replace_cards(DECK, [*load_cards(DECK), drip.Card("T001", _section_text())]))
    changed, missing = await svc.deck.retag(["T001"], "давальний")
    assert changed == ["T001"] and not missing
    card = load_cards(memory.text)[-1]
    assert card.text.endswith("#розділ #давальний") and grammar.is_section(card.text)
    added, missing = await svc.deck.repeat(["#давальний", "T001"])
    assert added is None and missing == ["#давальний", "T001"]


def test_fix_notes_leaves_sections_alone():
    cards = [drip.Card("T001", _section_text().replace("1. Я подарував", "1. брат — брат, Я подарував"))]
    assert find_weak(cards) == []


# ------------------------------------------------------------------ topics


def test_items_and_rules_of_the_example():
    cards = _example_cards()
    items = extract_items(cards)
    exercises = [item for item in items if isinstance(item, ExerciseItem)]
    assert len(exercises) == 7 and {item.path for item in exercises} == {("відмінки", "давальний")}
    assert len({item.key for item in exercises}) == 7
    rules = extract_rules(cards)
    section = next(rule for rule in rules if rule.parts)
    assert section.path == ("відмінки", "давальний") and section.exercises == 7
    assert section not in items  # read, not asked


def _questions(seed=3):
    items = extract_items(_example_cards())
    rng = random.Random(seed)
    return {
        item.exercise.base: make_question(item, items, rng)
        for item in items
        if isinstance(item, ExerciseItem)
    }


def test_two_right_forms_both_count_and_neither_is_shown_as_a_mistake():
    for seed in range(20):
        question = _questions(seed)["брат"]
        right = {question.options[n] for n in range(len(question.options)) if question.right(n)}
        assert right == {"братові", "брату"} and len(question.options) == 4
        assert "<b>братові</b> (або <b>брату</b>)" in question.answer
        assert question.prompt.count("___") == 1 and "(<b>брат</b>)" in question.prompt


def test_find_the_mistake_asks_for_the_wrong_word_in_the_sentence():
    question = _questions()["ти"]
    assert "<i>Дякую тебе за допомогу.</i>" in question.prompt
    assert question.options == ("Дякую", "тебе", "допомогу") and question.options[question.correct] == "тебе"
    assert question.answer == "<s>тебе</s> → <b>тобі</b>\nДякую <b>тобі</b> за допомогу."
    assert question.explanation.startswith("Дякувати кому?")


def test_a_form_without_a_sentence_names_the_section():
    question = _questions()["Андрій"]
    assert "Давальний відмінок" in question.prompt and "<b>Андрій</b> → ___" in question.prompt


def test_a_poll_in_the_class_chat_has_one_right_option():
    items = [item for item in extract_items(_example_cards()) if isinstance(item, ExerciseItem)]
    brother = next(item for item in items if item.exercise.base == "брат")
    for seed in range(10):
        poll = make_poll([brother], random.Random(seed))
        assert "брату" not in poll.options and poll.options[poll.correct] == "братові"
        assert "Також правильно: брату." in poll.explanation
    mistake = next(item for item in items if item.exercise.kind == grammar.ERROR)
    assert make_poll([mistake], random.Random(1)) is None
    assert make_poll(items, random.Random(1), "давальний") is not None  # the case tag, not only the topic


# -------------------------------------------------------------- the screens


class FakeBot:
    def __init__(self, status="member"):
        self.status = status
        self.polls = []

    async def get_chat_member(self, chat_id, user_id):
        return SimpleNamespace(status=self.status, is_member=False)

    async def send_poll(self, **kwargs):
        self.polls.append(kwargs)


@pytest.fixture(autouse=True)
def _fixed_rng(monkeypatch):
    monkeypatch.setattr(topics, "make_rng", lambda: random.Random(7))


def _class_ctx(make_services, deck_text=None, status="member"):
    svc = make_services(DRIP_CHAT_ID="-100500")
    _editor(svc, deck_text or EXAMPLE.read_text(encoding="utf-8"))
    ctx = make_context(svc)
    ctx.bot = FakeBot(status)
    return svc, ctx


def _labels(markup):
    return [button.text for row in markup.inline_keyboard for button in row]


async def _tap(ctx, data, user_id=42):
    update = make_update(callback=data, user_id=user_id)
    await topics.on_topics_callback(update, ctx)
    return update


async def test_a_classmate_goes_from_the_menu_to_the_dative(make_services):
    _svc, ctx = _class_ctx(make_services)
    menu = make_update("/topics", user_id=42)
    await topics.cmd_topics(menu, ctx)
    assert "🧠 Граматика · 0/8" in _labels(menu.effective_message.sent[-1]["reply_markup"])
    cases = await _tap(ctx, f"tq:o:{CASES.id}")
    assert _labels(cases.callback_query.markup)[:2] == ["Давальний · 0/7", "Кличний · 0/1"]
    page = await _tap(ctx, f"tq:o:{DATIVE.id}")
    text = page.callback_query.edited_text[-1]
    assert "• Давальний відмінок · 7 вправ" in text and "░░░░░░░░ засвоєно 0/7" in text
    assert "Почніть з «📖 Правила», потім «▶️ Тренувати»." in text
    assert _labels(page.callback_query.markup) == ["▶️ Тренувати", "📖 Правила", "⬅️ Назад"]


async def test_the_rule_is_read_part_by_part(make_services):
    _svc, ctx = _class_ctx(make_services)
    first = await _tap(ctx, f"tq:k:{DATIVE.id}:0")
    text = first.callback_query.edited_text[-1]
    assert text.startswith("📖 <b>Відмінки › давальний</b>")
    assert "📘 <b>Давальний відмінок</b>" in text and "🔹 <b>Коли вживаємо</b>" in text
    assert "«кому?», «чому?»" in text and "✏️" not in text  # the rule only, no exercises
    seen = text
    pages = 1
    while "▶️" in _labels(first.callback_query.markup)[:2]:
        first = await _tap(ctx, f"tq:k:{DATIVE.id}:{pages}")
        seen += first.callback_query.edited_text[-1]
        pages += 1
    assert pages == 1  # a short rule is one phone screen
    for heading in ("Коли вживаємо", "Закінчення в однині", "Множина", "Займенники"):
        assert f"🔹 <b>{heading}</b>" in seen
    assert "братові або брату, учневі або учню" in seen and "вони — їм" in seen


async def test_the_full_section_comes_before_older_short_cards(make_services):
    short = "🧠 Стара коротка картка\n\nКоротко.\n\n❌ другом\n✅ другові\n\n#правило #відмінки #давальний"
    example = EXAMPLE.read_text(encoding="utf-8")
    deck = replace_cards(example, [drip.Card("R90", short), *load_cards(example)])
    _svc, ctx = _class_ctx(make_services, deck)
    first = await _tap(ctx, f"tq:k:{DATIVE.id}:0")
    assert "📘 <b>Давальний відмінок</b>" in first.callback_query.edited_text[-1]
    last = await _tap(ctx, f"tq:k:{DATIVE.id}:99")
    assert "Стара коротка картка" in last.callback_query.edited_text[-1]


async def test_long_rules_fit_telegram_and_lose_nothing(make_services):
    long = "\n".join(f"Рядок {n}: " + "приклад " * 30 for n in range(60))
    parts = "\n\n".join(f"🔹 Частина {n}\n{long}" for n in range(3))
    section = f"📘 Довге правило\n\n{parts}\n\n#розділ #давальний"
    deck = replace_cards(DECK, [*load_cards(DECK), drip.Card("T001", section)])
    _svc, ctx = _class_ctx(make_services, deck)
    texts = []
    for page in range(40):
        tap = await _tap(ctx, f"tq:k:{DATIVE.id}:{page}")
        texts.append(tap.callback_query.edited_text[-1])
        if "▶️" not in _labels(tap.callback_query.markup)[:2]:
            break
    assert all(len(text) <= 4096 for text in texts)
    assert sum(text.count("Рядок 59:") for text in texts) == 3  # every line of every part, once
    assert any("🔹 <b>Частина 1</b> (далі)" in text for text in texts)


async def test_practice_takes_either_right_form_and_tells_why(make_services):
    svc, ctx = _class_ctx(make_services)
    svc.activity.mark(42, date.today())  # not a first-timer: a full chunk
    start = await _tap(ctx, f"tq:p:{DATIVE.id}")
    session = ctx.user_data[topics.SESSION]
    assert len(session["questions"]) == 7  # the whole section in one round
    assert "🎯 <b>Відмінки › давальний</b> · 1/7" in start.effective_message.sent[-1]["text"]
    last = None
    for index, question in enumerate(session["questions"]):
        # Pick the second right form when there are two: «брату», «учню», «Андрію».
        option = question.also[0] if question.also else question.correct
        last = make_update(callback=f"tq:a:{session['id']}:{index}:{option}", user_id=42)
        await topics.on_topics_callback(last, ctx)
        shown = last.callback_query.edited_text[-1]
        assert last.callback_query.answers[-1] == "✅ Так!" and "✅ <b>Так!</b>" in shown
        assert "<i>" in shown  # why this answer, right under it
    summary = last.effective_message.sent[-1]["text"]
    assert "Тему пройдено" in summary and "Вірно: 7 з 7" in summary
    assert "Наступне коло почнеться з вправ, де були помилки." in summary
    assert "📖 Правила" in _labels(last.effective_message.sent[-1]["reply_markup"])


async def test_a_wrong_answer_shows_every_right_form(make_services):
    _svc, ctx = _class_ctx(make_services)
    await _tap(ctx, f"tq:p:{DATIVE.id}")
    session = ctx.user_data[topics.SESSION]
    index, question = next(
        (n, q) for n, q in enumerate(session["questions"]) if "брат" in q.prompt and "<i>" not in q.prompt
    )
    session["i"] = index
    wrong = next(n for n in range(len(question.options)) if not question.right(n))
    tap = make_update(callback=f"tq:a:{session['id']}:{index}:{wrong}", user_id=42)
    await topics.on_topics_callback(tap, ctx)
    shown = tap.callback_query.edited_text[-1]
    assert f"❌ Ви обрали: {question.options[wrong]}" in shown
    assert "Правильно: Я подарував <b>братові</b> (або <b>брату</b>) книжку." in shown
    assert "<i>Брат — чоловічий рід: -ові або -у, обидві форми правильні.</i>" in shown


def _many(count: int) -> str:
    lines = ["📘 Давальний відмінок", "", "🔹 Коли вживаємо", "Кому? Чому?", "", "✏️ Вставте слово"]
    for n in range(1, count + 1):
        lines += [
            f"{n}. Речення {n} ___ тут. (слово)",
            f"✅ форма{n}",
            f"❌ хибна{n}",
            f"💡 Пояснення {n}.",
            "",
        ]
    lines += ["#розділ #відмінки #давальний"]
    return replace_cards(DECK, [*load_cards(DECK), drip.Card("T001", "\n".join(lines))])


async def test_twenty_exercises_go_round_in_eights_without_repeats(make_services):
    svc, ctx = _class_ctx(make_services, _many(20))
    svc.activity.mark(42, date.today())
    await _tap(ctx, f"tq:p:{DATIVE.id}")
    seen = []
    for chunk in range(3):
        session = ctx.user_data[topics.SESSION]
        assert len(session["questions"]) == (8 if chunk < 2 else 4)
        for index, question in enumerate(session["questions"]):
            seen.append(question.key)
            await topics.on_topics_callback(
                make_update(callback=f"tq:a:{session['id']}:{index}:{question.correct}", user_id=42), ctx
            )
        if chunk < 2:
            await topics.on_topics_callback(make_update(callback="tq:r", user_id=42), ctx)
    assert len(seen) == len(set(seen)) == 20


async def test_outsiders_do_not_see_the_class_grammar(make_services):
    _svc, ctx = _class_ctx(make_services, status="left")
    menu = make_update("/topics", user_id=77)
    await topics.cmd_topics(menu, ctx)
    assert "Поки що порожньо" in menu.effective_message.sent[-1]["text"]
    rules = await _tap(ctx, f"tq:k:{DATIVE.id}:0", user_id=77)
    assert "Давальний відмінок" not in str(rules.callback_query.edited_text)
    await _tap(ctx, f"tq:p:{DATIVE.id}", user_id=77)
    assert topics.SESSION not in ctx.user_data


async def test_quiz_in_the_class_chat_by_case(make_services):
    _svc, ctx = _class_ctx(make_services)
    update = make_update("/quiz #давальний", user_id=9)
    update.effective_chat = SimpleNamespace(id=-100500, type="supergroup")
    update.effective_message.sender_chat = None
    await topics.cmd_quiz(update, ctx)
    poll = ctx.bot.polls[-1]
    assert poll["question"].startswith("✏️ ") and len(poll["options"]) >= 2
    right = poll["options"][poll["correct_option_id"]]
    others = [option for n, option in enumerate(poll["options"]) if n != poll["correct_option_id"]]
    # No right form is ever among the wrong options.
    for item in extract_items(_example_cards()):
        if isinstance(item, ExerciseItem) and right in item.exercise.answers:
            assert not set(others) & set(item.exercise.answers)


def test_old_rule_cards_still_work():
    rule = RuleItem("k", "кличний", "Кличний відмінок", "Текст.", "Олена, привіт!", "Олено, привіт!")
    question = make_question(rule, [rule], random.Random(1))
    assert question.right(question.correct) and not question.also
    assert not any(question.right(n) for n in range(len(question.options)) if n != question.correct)


async def test_a_short_card_is_read_with_all_of_its_examples(make_services):
    """Only the first ✅ was shown: «Для «ми» додаємо -мо:» ended with nothing."""
    short = (
        "🧠 Наказовий після приголосного\n\nУ 2-й особі:\n✅ стань, сядь;\nДля «ми» додаємо -мо:\n"
        "✅ станьмо, сядьмо;\n❌ давайте сядемо\n\n#правило #дієслова"
    )
    long = (
        "🧠 Довга\n\n"
        + "\n".join(f"✅ приклад {n} " + "слово " * 20 for n in range(60))
        + "\n\n#правило #дієслова"
    )
    deck = replace_cards(DECK, [*load_cards(DECK), drip.Card("R90", short), drip.Card("R91", long)])
    _svc, ctx = _class_ctx(make_services, deck)
    verbs = Scope(GRAMMAR, ("дієслова",))
    seen = []
    for page in range(12):
        tap = await _tap(ctx, f"tq:k:{verbs.id}:{page}")
        seen.append(tap.callback_query.edited_text[-1])
    text = "\n".join(seen)
    assert "Для «ми» додаємо -мо:\n✅ станьмо, сядьмо;\n❌ давайте сядемо" in text
    assert "#правило" not in text
    assert all(f"приклад {n} " in text for n in range(60))
    assert max(map(len, seen)) <= 4096
