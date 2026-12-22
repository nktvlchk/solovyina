"""Class-deck cards: validation, schedule position, gist update, and a silent chat."""

import json
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import drip
import httpx
import pytest

from bot.config import ConfigError
from bot.handlers import ingest, translation
from bot.services.deck import DeckEditor, DeckError, GistDeck, load_cards, plan_days, replace_cards
from bot.services.lesson_cards import MAX_CARDS, LessonRejected, looks_like_lesson, only_new, parse_lesson
from bot.storage.repositories import DeckBatchRepository
from tests.conftest import FakeLLM, make_context, make_settings, make_update

START = date(2026, 10, 8)
LESSON = json.dumps(
    {
        "cards": [
            {
                "type": "rule",
                "title": "Разом, окремо, дефіс",
                "body": "Прислівники пишемо разом, окремо або через дефіс.",
                "wrong": "по новому",
                "right": "по-новому",
                "tag": "правопис",
            },
            {
                "type": "vocab",
                "title": "Частота",
                "tag": "частота",
                "items": [
                    {"word": "завжди", "note": "увесь час"},
                    {"word": "зазвичай", "note": "у більшості випадків"},
                    {"word": "часто", "note": "багато разів"},
                    {"word": "іноді", "note": "час від часу"},
                    {"word": "ніколи", "note": "жодного разу"},
                ],
            },
        ]
    },
    ensure_ascii=False,
)
DECK = """# header
<!-- CARDS_START -->

---

<!-- R01 -->
🧠 Перше

текст першої картки

---

<!-- V01 -->
📚 Друге

1. а — б

<!-- CARDS_END -->
"""
MARKER = "УРОКМАРКЕР"
LESSON_TEXT = "Сьогодні на уроці розібрали правопис прислівників " + MARKER


class MemoryDeck:
    def __init__(self, text: str):
        self.text = text
        self.writes = 0

    async def read(self) -> str:
        return self.text

    async def write(self, text: str) -> None:
        self.text = text
        self.writes += 1


class FakeBot:
    def __init__(self):
        self.messages: list[tuple[int, str]] = []

    async def send_message(self, chat_id, text, **kwargs):
        self.messages.append((chat_id, text))


class FakeFile:
    def __init__(self, data: bytes, file_size: int | None = 4):
        self.file_size = file_size
        self._data = data

    async def get_file(self):
        return self

    async def download_as_bytearray(self):
        return bytearray(self._data)


def _editor(svc, text=DECK):
    memory = MemoryDeck(text)
    editor = DeckEditor(memory, DeckBatchRepository(svc.db), START, ZoneInfo("Europe/Lisbon"))
    svc.deck = editor
    return memory


def test_parse_lesson_accepts_a_rule_and_five_words():
    drafts = parse_lesson(LESSON)
    assert drafts[0].title.startswith("Разом")
    assert len(drafts[1].items) == 5


def test_parse_lesson_drops_bad_cards_splits_long_ones_and_rejects_only_when_nothing_is_left():
    # A card with Russian letters is dropped; the rest of the lesson stays.
    russian = LESSON.replace("завжди", "обычно")
    assert [type(d).__name__ for d in parse_lesson(russian)] == ["RuleDraft"]
    # Nothing usable at all: rejected, so the deck is not touched.
    only_russian = json.loads(russian)
    only_russian["cards"] = [only_russian["cards"][1]]
    with pytest.raises(LessonRejected):
        parse_lesson(json.dumps(only_russian, ensure_ascii=False))
    one = json.loads(LESSON)
    one["cards"] = [one["cards"][1]]
    one["cards"][0]["items"] = one["cards"][0]["items"][:1]
    assert len(parse_lesson(json.dumps(one, ensure_ascii=False))[0].items) == 1
    # Seven words in one card: split into 5 + 2, titles numbered.
    long = json.loads(LESSON)
    long["cards"][1]["items"] += [
        {"word": "рідко", "note": "нечасто"},
        {"word": "щодня", "note": "кожного дня"},
    ]
    vocab = [d for d in parse_lesson(json.dumps(long, ensure_ascii=False)) if hasattr(d, "items")]
    assert [len(d.items) for d in vocab] == [5, 2] and vocab[1].title == "Частота — 2"
    # Half an example pair is dropped, the rule is kept.
    half = json.loads(LESSON)
    half["cards"][0]["right"] = ""
    rule = parse_lesson(json.dumps(half, ensure_ascii=False))[0]
    assert (rule.wrong, rule.right) == ("", "")
    # A tag with an apostrophe is fine; an unusable tag is dropped, not fatal.
    tags = json.loads(LESSON)
    tags["cards"][0]["tag"] = "здоров’я"
    tags["cards"][1]["tag"] = "Health!!"
    first, second = parse_lesson(json.dumps(tags, ensure_ascii=False))
    assert first.tag == "здоров’я" and second.tag == ""
    assert parse_lesson('{"cards": []}') == ()
    many = {"cards": [{"type": "rule", "title": f"Правило {i}", "body": "текст"} for i in range(50)]}
    assert len(parse_lesson(json.dumps(many, ensure_ascii=False))) == MAX_CARDS == 40


def _queue(size: int) -> list:
    return [drip.Card(f"Q{i}", f"стара картка {i}") for i in range(size)]


THU, FRI, SAT = date(2026, 12, 17), date(2026, 12, 18), date(2026, 12, 19)
FOUR_DAYS = frozenset({0, 2, 3, 5})  # mon, wed, thu, sat


def test_new_cards_go_on_send_days_from_tomorrow_two_each():
    wednesday = date(2026, 12, 16)
    assert plan_days(START, wednesday, _queue(30), 3) == [THU, THU, FRI]
    # Four send days a week: Friday is skipped.
    assert plan_days(START, wednesday, _queue(30), 3, FOUR_DAYS) == [THU, THU, SAT]
    # The old undated queue does not take the homework's places.
    assert plan_days(START, date(2026, 10, 16), _queue(20), 2) == [date(2026, 10, 17)] * 2
    # Cards already dated for Thursday do.
    dated = [*_queue(30), drip.Card("V40", "нове", first_day=THU), drip.Card("V41", "нове", first_day=THU)]
    assert plan_days(START, wednesday, dated, 1, FOUR_DAYS) == [SAT]


async def test_homework_goes_out_tomorrow_even_when_the_old_queue_has_run_out(make_services):
    """The December bug: a deck shorter than the days since DRIP_START put new
    cards on a past day, so they never went out as new and only old cards came."""
    svc = make_services()
    old = replace_cards(DECK, _queue(30))
    memory = _editor(svc, old)
    today = date(2026, 12, 16)  # day 69, the 30-card queue ended on day 29
    added = await svc.deck.add(parse_lesson(LESSON), today=today)
    assert added.first_day == date(2026, 12, 17)
    cards = load_cards(memory.text)
    assert [card.id for card in cards[-2:]] == ["R01", "V01"]
    assert "<!-- R01 2026-12-17 -->" in memory.text and "<!-- Q0 -->" in memory.text
    tomorrow = (date(2026, 12, 17) - START).days
    new = [card.id for card, offset in drip.due_cards(cards, tomorrow, START) if offset == 0]
    assert new == ["R01", "V01"]
    in_four_days = drip.due_cards(cards, tomorrow + 4, START)
    assert {("R01", 4), ("V01", 4)} <= {(card.id, offset) for card, offset in in_four_days}


def test_example_deck_roundtrip_keeps_ids_and_header():
    original = Path("docs/deck.example.md").read_text(encoding="utf-8")
    cards = load_cards(original)
    assert [card.id for card in cards] == ["R01", "V01", "V02", "T001"]
    rewritten = replace_cards(original, cards)
    assert rewritten.startswith("# Example deck")
    again = load_cards(rewritten)
    assert [card.id for card in again] == ["R01", "V01", "V02", "T001"]
    assert "Кличний" in again[0].text and "🧠 R01" in again[0].text
    assert again[2].first_day == date(2026, 12, 17) and "<!-- V02 2026-12-17 -->" in rewritten


async def test_add_puts_new_cards_on_the_next_day_and_undo_removes_only_them(make_services):
    svc = make_services()
    memory = _editor(svc)
    added = await svc.deck.add(parse_lesson(LESSON), today=date(2026, 10, 8))
    cards = load_cards(memory.text)
    assert [card.id for card in cards] == ["R01", "V01", "R02", "V02"]
    assert (added.first_day, added.last_day) == (date(2026, 10, 9), date(2026, 10, 9))
    assert [card.first_day for card in cards] == [None, None, date(2026, 10, 9), date(2026, 10, 9)]
    assert "🧠 Разом, окремо, дефіс" in cards[2].text
    assert "#правило #правопис" in cards[2].text
    assert "5. ніколи" in cards[3].text
    assert "R02" not in cards[0].text
    assert svc.deck.batches.get() == ["R02", "V02"]
    removed = await svc.deck.undo()
    assert removed == ("R02", "V02")
    assert [card.id for card in load_cards(memory.text)] == ["R01", "V01"]
    assert svc.deck.batches.get() == []
    assert memory.writes == 2


async def test_bad_draft_does_not_write(make_services):
    memory = _editor(make_services())
    with pytest.raises(LessonRejected):
        parse_lesson("не картки")
    assert memory.writes == 0


async def test_gist_read_write_and_truncated_file():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["Authorization"]
        if request.method == "GET":
            return httpx.Response(200, json={"files": {"deck.md": {"content": DECK, "truncated": False}}})
        seen["body"] = json.loads(request.content.decode())
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        store = GistDeck("test-token", "ab" * 16, client=client)
        assert (await store.read()).startswith("# header")
        await store.write("оновлена дека")
    assert seen["auth"] == "Bearer test-token"
    assert seen["body"]["files"]["deck.md"]["content"] == "оновлена дека"

    def truncated(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"files": {"deck.md": {"content": "x", "truncated": True}}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(truncated)) as client:
        store = GistDeck("test-token", "ab" * 16, client=client)
        with pytest.raises(DeckError):
            await store.read()


def test_deck_settings_are_optional_and_paired():
    assert make_settings().deck_gist_id == ""
    assert make_settings().teacher_ids == frozenset()
    ready = make_settings(GITHUB_TOKEN="test-token", DECK_GIST_ID="ab" * 16, TEACHER_IDS="7, 8")
    assert ready.teacher_ids == {7, 8}
    # Only one half set: the bot still starts, with the deck feature off.
    half = make_settings(DECK_GIST_ID="ab" * 16)
    assert half.github_token is None and half.deck_gist_id == ""
    assert make_settings(GITHUB_TOKEN="test-token").github_token is None
    with pytest.raises(ConfigError):
        make_settings(GITHUB_TOKEN="test-token", DECK_GIST_ID="not a gist")
    with pytest.raises(ConfigError):
        make_settings(DRIP_TZ="Not/AZone")


def _group(text: str, user_id: int, chat_id: int = -100):
    update = make_update(text, user_id=user_id)
    update.effective_chat = SimpleNamespace(id=chat_id, type="supergroup")
    return update


def _services(make_services, lesson=LESSON):
    llm = FakeLLM(lesson=lesson)
    svc = make_services(
        llm=llm,
        ANTHROPIC_API_KEY="k",
        ADMIN_IDS="5",
        TEACHER_IDS="7",
        DRIP_CHAT_ID="-100",
    )
    memory = _editor(svc)
    return svc, llm, memory


async def test_teacher_message_updates_the_deck_and_stays_out_of_the_chat(make_services):
    svc, llm, memory = _services(make_services)
    bot = FakeBot()
    ctx = make_context(svc)
    ctx.bot = bot
    update = _group(LESSON_TEXT, user_id=7)
    await ingest.on_class_message(update, ctx)
    assert update.effective_message.sent == []
    assert memory.writes == 1
    assert bot.messages and bot.messages[0][0] == 5
    notice = bot.messages[0][1]
    today = datetime.now(ZoneInfo("Europe/Lisbon")).date()
    first = plan_days(START, today, load_cards(DECK), 1)[0]
    assert "R02" in notice and first.strftime("%d.%m") in notice and MARKER not in notice
    assert llm.seen_lesson == LESSON_TEXT
    blob = _dump(svc)
    assert MARKER not in blob and "Разом, окремо" not in blob
    assert svc.analytics.export_rows()[-1]["event"] == "deck"
    assert MARKER not in str(svc.analytics.export_rows())


def test_only_words_and_new_rules_are_kept():
    assert looks_like_lesson("блакитний")
    assert looks_like_lesson("надвечір'я, світанок")
    assert not looks_like_lesson("привіт!")
    assert not looks_like_lesson("дякую")
    drafts = parse_lesson(LESSON)
    kept = only_new(["🧠 Разом, окремо, дефіс\n\nвже є\n\n#правило", "1. завжди — увесь час"], drafts)
    assert [draft.title for draft in kept] == ["Частота"]
    assert [word for word, _note in kept[0].items] == ["зазвичай", "часто", "іноді", "ніколи"]


async def test_a_single_word_is_taken_and_chat_with_nothing_to_learn_is_silent(make_services):
    word = json.dumps(
        {
            "cards": [
                {
                    "type": "vocab",
                    "title": "Колір",
                    "tag": "колір",
                    "items": [{"word": "блакитний", "note": "світлий синій"}],
                }
            ]
        },
        ensure_ascii=False,
    )
    svc, llm, memory = _services(make_services, lesson=word)
    ctx = make_context(svc)
    ctx.bot = FakeBot()
    await ingest.on_class_message(_group("блакитний", 7), ctx)
    assert llm.calls == ["lesson"] and memory.writes == 1
    assert any("блакитний" in card.text for card in load_cards(memory.text))

    llm._lesson = '{"cards": []}'
    await ingest.on_class_message(_group("Хто зробив домашнє завдання на завтра?", 7), ctx)
    assert memory.writes == 1 and ctx.bot.messages[-1][1].count("Додав") == 1
    assert ctx.bot.messages[-1][0] == 5


async def test_a_word_already_in_the_deck_is_not_added_again(make_services):
    known = json.dumps(
        {
            "cards": [
                {
                    "type": "vocab",
                    "title": "Літера",
                    "tag": "літера",
                    "items": [{"word": "а", "note": "перша літера"}],
                }
            ]
        },
        ensure_ascii=False,
    )
    svc, _llm, memory = _services(make_services, lesson=known)
    ctx = make_context(svc)
    ctx.bot = FakeBot()
    await ingest.on_class_message(_group("а", 7), ctx)
    assert memory.writes == 0 and ctx.bot.messages == []


async def test_chatter_other_people_and_other_chats_are_ignored(make_services):
    svc, llm, memory = _services(make_services)
    ctx = make_context(svc)
    ctx.bot = FakeBot()
    await ingest.on_class_message(_group("привіт", 7), ctx)
    await ingest.on_class_message(_group(LESSON_TEXT, 9), ctx)
    await ingest.on_class_message(_group(LESSON_TEXT, 7, chat_id=-200), ctx)
    assert llm.calls == [] and memory.writes == 0 and ctx.bot.messages == []


async def test_unusable_model_output_does_not_touch_the_deck(make_services):
    svc, llm, memory = _services(make_services, lesson="немає карток")
    ctx = make_context(svc)
    ctx.bot = FakeBot()
    await ingest.on_class_message(_group(LESSON_TEXT, 7), ctx)
    assert memory.writes == 0
    assert "не змінював" in ctx.bot.messages[-1][1]
    assert llm.calls == ["lesson"]


async def test_class_photo_is_not_answered_in_the_chat(make_services):
    svc, llm, memory = _services(make_services)
    ctx = make_context(svc)
    ctx.bot = FakeBot()
    update = _group("", 7)
    update.effective_message.photo = [FakeFile(b"jpeg-bytes")]
    update.effective_message.caption = MARKER
    await ingest.on_class_message(update, ctx)
    assert update.effective_message.sent == []
    assert llm.calls == ["lesson-media"] and llm.seen_caption == MARKER
    assert memory.writes == 1
    assert MARKER not in _dump(svc)


async def test_learn_deck_and_undo_are_admin_only(make_services):
    svc, _llm, memory = _services(make_services)
    stranger = make_update("/learn текст уроку про правопис прислівників сьогодні", user_id=1)
    await ingest.cmd_learn(stranger, make_context(svc))
    assert "адміністратору" in stranger.effective_message.sent[-1]["text"]
    assert memory.writes == 0

    admin = make_update("/learn " + LESSON_TEXT, user_id=5)
    await ingest.cmd_learn(admin, make_context(svc))
    assert "R02" in admin.effective_message.sent[-1]["text"]
    assert MARKER not in admin.effective_message.sent[-1]["text"]

    status = make_update("/deck", user_id=5)
    await ingest.cmd_deck(status, make_context(svc))
    report = status.effective_message.sent[-1]["text"]
    assert "У деці: 4" in report and "R02" in report

    undo = make_update("/deck_undo", user_id=5)
    await ingest.cmd_deck_undo(undo, make_context(svc))
    assert "R02" in undo.effective_message.sent[-1]["text"]
    assert [card.id for card in load_cards(memory.text)] == ["R01", "V01"]


async def test_learn_mode_takes_the_next_message_and_a_button_cancels_it(make_services):
    svc, llm, memory = _services(make_services)
    ctx = make_context(svc)
    await ingest.cmd_learn(make_update("/learn", user_id=5), ctx)
    assert ctx.user_data[ingest.LEARN_KEY] is True
    follow = make_update(LESSON_TEXT, user_id=5)
    await translation.on_text(follow, ctx)
    assert memory.writes == 1 and ingest.LEARN_KEY not in ctx.user_data
    assert llm.calls == ["lesson"]

    await ingest.cmd_learn(make_update("/learn", user_id=5), ctx)
    button = make_update("📖 Поясни слово", user_id=5)
    await translation.on_text(button, ctx)
    assert ingest.LEARN_KEY not in ctx.user_data
    assert "Надішліть слово" in button.effective_message.sent[-1]["text"]

    # A button of the old keyboard is not lesson text either.
    await ingest.cmd_learn(make_update("/learn", user_id=5), ctx)
    old = make_update("💬 Як сказати?", user_id=5)
    await translation.on_text(old, ctx)
    assert ingest.LEARN_KEY not in ctx.user_data and llm.calls == ["lesson"]
    assert "Меню стало простішим" in old.effective_message.sent[0]["text"]


async def test_missing_deck_tells_the_admin_and_stays_quiet_in_the_class(make_services):
    svc = make_services(llm=FakeLLM(lesson=LESSON), ANTHROPIC_API_KEY="k", ADMIN_IDS="5", TEACHER_IDS="7")
    assert svc.deck is None
    ctx = make_context(svc)
    ctx.bot = FakeBot()
    update = _group(LESSON_TEXT, 7)
    await ingest.on_class_message(update, ctx)
    assert update.effective_message.sent == [] and ctx.bot.messages == []
    private = make_update("/learn " + LESSON_TEXT, user_id=5)
    await ingest.cmd_learn(private, make_context(svc))
    assert "вимкнено" in private.effective_message.sent[-1]["text"]


def _dump(svc) -> str:
    parts = []
    for table in svc.db.query("SELECT name FROM sqlite_master WHERE type = 'table'"):
        rows = svc.db.query(f"SELECT * FROM {table['name']}")
        parts.append(str([dict(row) for row in rows]))
    return "\n".join(parts)


def _forward(update, sender_id=None, group=None):
    sender = SimpleNamespace(id=sender_id) if sender_id is not None else None
    update.effective_message.forward_origin = SimpleNamespace(sender_user=sender)
    update.effective_message.media_group_id = group
    update.effective_chat = SimpleNamespace(id=5, type="private")
    return update


async def test_forwarded_teacher_message_goes_straight_into_the_deck(make_services):
    svc, llm, memory = _services(make_services)
    ctx = make_context(svc)
    update = _forward(make_update(LESSON_TEXT, user_id=5), sender_id=7)
    await translation.on_text(update, ctx)
    assert llm.calls == ["lesson"] and memory.writes == 1
    reply = update.effective_message.sent[-1]["text"]
    assert "R02" in reply and "У чат класу як нові" in reply
    assert ingest.FORWARD_KEY not in ctx.user_data


async def test_other_forward_asks_first_and_can_still_be_translated(make_services):
    svc, llm, memory = _services(make_services)
    ctx = make_context(svc)
    hidden = _forward(make_update(LESSON_TEXT, user_id=5))  # sender hidden by Telegram
    await translation.on_text(hidden, ctx)
    assert memory.writes == 0 and llm.calls == []
    question = hidden.effective_message.sent[-1]
    assert "домашка" in question["text"]
    buttons = [b.callback_data for b in question["reply_markup"].inline_keyboard[0]]
    assert buttons == ["lsn:add", "lsn:no"]

    press = make_update(user_id=5, callback="lsn:add")
    await ingest.on_forward_callback(press, ctx)
    assert memory.writes == 1 and llm.calls == ["lesson"]
    assert "R02" in press.effective_message.sent[-1]["text"]

    await translation.on_text(_forward(make_update("Сьогодні гарна погода", user_id=5)), ctx)
    no = make_update(user_id=5, callback="lsn:no")
    await ingest.on_forward_callback(no, ctx)
    assert memory.writes == 1 and "lesson" not in llm.calls[1:]
    assert no.callback_query.edited_text == ["🔁 Перекладаю."]


async def test_forward_question_expires_and_non_admin_forwards_are_translated(make_services):
    svc, _llm, memory = _services(make_services)
    ctx = make_context(svc)
    await translation.on_text(_forward(make_update(LESSON_TEXT, user_id=5)), ctx)
    ctx.user_data[ingest.FORWARD_KEY]["at"] -= ingest.FORWARD_TTL_SECONDS + 1
    late = make_update(user_id=5, callback="lsn:add")
    await ingest.on_forward_callback(late, ctx)
    assert memory.writes == 0 and "ще раз" in late.callback_query.edited_text[-1]

    stranger = _forward(make_update("Сьогодні гарна погода", user_id=1), sender_id=7)
    assert await ingest.on_forward(stranger, make_context(svc)) is False


async def test_forwarded_album_pages_become_one_batch(make_services):
    svc, llm, memory = _services(make_services)
    ctx = make_context(svc)
    pages = []
    for _ in range(2):
        page = _forward(make_update("", user_id=5), group="album-1")
        page.effective_message.photo = [FakeFile(b"img")]
        page.effective_message.caption = None
        pages.append(page)
        assert await ingest.on_forward(page, ctx) is True
    assert len(pages[0].effective_message.sent) == 1  # one question for the album
    assert "2 фото" in pages[0].effective_message.edited[-1]
    assert len(ctx.user_data[ingest.FORWARD_KEY]["items"]) == 2
    press = make_update(user_id=5, callback="lsn:add")
    await ingest.on_forward_callback(press, ctx)
    assert llm.calls == ["lesson-media", "lesson-media"]
    assert memory.writes == 1  # both pages in one gist update, one undo batch


async def test_forwards_are_translated_as_before_when_the_deck_is_off(make_services):
    svc = make_services(llm=FakeLLM(lesson=LESSON), ANTHROPIC_API_KEY="k", ADMIN_IDS="5", TEACHER_IDS="7")
    assert svc.deck is None
    update = _forward(make_update(LESSON_TEXT, user_id=5), sender_id=7)
    assert await ingest.on_forward(update, make_context(svc)) is False


async def test_editor_dates_homework_only_on_send_days(make_services):
    svc = make_services()
    memory = MemoryDeck(replace_cards(DECK, _queue(30)))
    svc.deck = DeckEditor(
        memory, DeckBatchRepository(svc.db), START, ZoneInfo("Europe/Lisbon"), days=FOUR_DAYS
    )
    lesson = json.loads(LESSON)
    lesson["cards"].append(
        {
            "type": "vocab",
            "title": "Медицина",
            "tag": "медицина",
            "items": [{"word": "лікар", "note": "той, хто лікує"}],
        }
    )
    added = await svc.deck.add(parse_lesson(json.dumps(lesson, ensure_ascii=False)), today=date(2026, 12, 16))
    # Two cards of a batch go to the chat (Thursday holds two new ones); the
    # third is for 📚 Теми only: a T id, no date, never sent by drip.py.
    assert (added.first_day, added.last_day) == (THU, THU)
    assert added.topic_only == ("T001",)
    assert [c.first_day for c in load_cards(memory.text)[-3:]] == [THU, THU, None]
    more = {"cards": [{"type": "rule", "title": "Ще одне", "body": "Текст правила."}]}
    later = await svc.deck.add(parse_lesson(json.dumps(more, ensure_ascii=False)), today=date(2026, 12, 16))
    assert later.first_day == SAT


def test_drip_days_setting_is_validated():
    assert make_settings(DRIP_DAYS="mon, wed,thu,sat").drip_days == FOUR_DAYS
    assert make_settings().drip_days == frozenset(range(7))
    with pytest.raises(ConfigError):
        make_settings(DRIP_DAYS="пн,ср")


async def test_repeat_puts_hard_old_cards_back_one_a_send_day(make_services):
    svc, _llm, memory = _services(make_services)
    svc.deck.days = FOUR_DAYS
    added, missing = await svc.deck.repeat(
        ["r01", "V01", "X99"], today=date(2026, 12, 16), shuffle=lambda x: x.reverse()
    )
    assert missing == ["X99"]
    assert added.ids == ("P01", "P02") and (added.first_day, added.last_day) == (THU, SAT)
    cards = load_cards(memory.text)
    assert [(c.id, c.first_day) for c in cards[-2:]] == [("P01", THU), ("P02", SAT)]
    assert cards[-2].text.startswith("🔁 Повторюємо складне\n📚 Друге")  # shuffled: V01 first
    # Repeats and lessons have separate allowances: two lesson cards still fit on Thursday.
    lesson = await svc.deck.add(parse_lesson(LESSON), today=date(2026, 12, 16))
    assert (lesson.first_day, lesson.last_day) == (THU, THU)
    # A repeat of a repeat does not stack the marker.
    again, _ = await svc.deck.repeat(["P01"], today=date(2026, 12, 16))
    assert load_cards(memory.text)[-1].text.count("Повторюємо складне") == 1
    assert again.first_day == date(2026, 12, 21)  # Thu and Sat already have a repeat
    assert await svc.deck.undo() == ("P03",)


async def test_repeat_command_is_admin_only_and_explains_itself(make_services):
    svc, _llm, memory = _services(make_services)
    stranger = make_update("/repeat R01", user_id=1)
    await ingest.cmd_repeat(stranger, make_context(svc))
    assert "адміністратору" in stranger.effective_message.sent[-1]["text"] and memory.writes == 0
    empty = make_update("/repeat", user_id=5)
    await ingest.cmd_repeat(empty, make_context(svc))
    assert "/repeat R14" in empty.effective_message.sent[-1]["text"]
    ok = make_update("/repeat R01, V02", user_id=5)
    await ingest.cmd_repeat(ok, make_context(svc))
    reply = ok.effective_message.sent[-1]["text"]
    assert "P01" in reply and "Немає в деці: V02" in reply and memory.writes == 1


async def test_repeat_by_hashtag_takes_every_matching_card_and_lists_them(make_services):
    svc, _llm, memory = _services(make_services)
    tagged = DECK.replace("текст першої картки", "текст першої картки\n\n#правило #відмінки #складне")
    memory.text = tagged
    added, missing = await svc.deck.repeat(
        ["#відмінки", "#складне", "#немає"], today=date(2026, 12, 16), shuffle=lambda x: None
    )
    assert added.ids == ("P01",) and missing == ["#немає"]  # R01 picked once for both tags
    assert svc.deck.last_repeat[0][1:3] == ("R01", "Перше")
    # Repeats are never picked again by a tag.
    again, _ = await svc.deck.repeat(["#відмінки"], today=date(2026, 12, 16))
    assert again.ids == ("P02",)
    ok = make_update("/repeat #відмінки", user_id=5)
    await ingest.cmd_repeat(ok, make_context(svc))
    assert "R01 · Перше" in ok.effective_message.sent[-1]["text"]
