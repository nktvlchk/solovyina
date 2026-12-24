"""Handout mode: every word of a handout, one topic per batch, the class chat at its usual pace."""

import json
import time
from datetime import date
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import drip

from bot.handlers import ingest, translation
from bot.providers import anthropic as anthropic_provider
from bot.services.deck import (
    TO_CHAT_PER_BATCH,
    DeckEditor,
    expand_ids,
    load_cards,
    replace_cards,
    with_topic,
)
from bot.services.lesson_cards import clean_item, forced_tag, parse_lesson
from bot.storage.repositories import DeckBatchRepository
from tests.conftest import FakeLLM, make_context, make_update

START = date(2026, 10, 8)
WED = date(2026, 12, 16)
DECK = """# deck
<!-- CARDS_START -->

---

<!-- R01 -->
🧠 Перше

текст першої картки

#правило #правопис

---

<!-- V01 2026-12-17 -->
📚 Тіло

1. запаморочення — коли все пливе перед очима

#слова #свідомість

<!-- CARDS_END -->
"""


def _handout(words: int, topic: str = "медицина") -> str:
    """A model answer for a handout page with `words` words (vocab cards of 5)."""
    items = [{"word": f"слово{i}", "note": f"значення {i}"} for i in range(words)]
    cards = [
        {"type": "vocab", "title": f"Лікарня {n}", "tag": "слова", "items": items[n : n + 5]}
        for n in range(0, words, 5)
    ]
    return json.dumps({"topic": topic, "cards": cards}, ensure_ascii=False)


class MemoryDeck:
    def __init__(self, text: str):
        self.text = text
        self.writes = 0

    async def read(self) -> str:
        return self.text

    async def write(self, text: str) -> None:
        self.text = text
        self.writes += 1


def _services(make_services, lesson: str):
    llm = FakeLLM(lesson=lesson)
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k", ADMIN_IDS="5", TEACHER_IDS="7")
    memory = MemoryDeck(DECK)
    svc.deck = DeckEditor(memory, DeckBatchRepository(svc.db), START, ZoneInfo("Europe/Lisbon"))
    return svc, llm, memory


# ------------------------------------------------------------------ parsing


def test_one_topic_for_the_whole_message():
    drafts = parse_lesson(_handout(23))
    assert len(drafts) == 5 and {draft.tag for draft in drafts} == {"медицина"}
    assert sum(len(draft.items) for draft in drafts) == 23  # nothing chosen away


def test_admin_topic_wins_and_kind_tags_are_not_topics():
    assert {d.tag for d in parse_lesson(_handout(6), "здоров'я")} == {"здоров'я"}
    no_topic = json.loads(_handout(3))
    no_topic["topic"] = "слова"  # what the old prompt produced for V133
    assert {d.tag for d in parse_lesson(json.dumps(no_topic, ensure_ascii=False))} == {""}


def test_forced_tag_reads_a_leading_hashtag_only():
    assert forced_tag("#Медицина лікар — той, хто лікує") == "медицина"
    assert forced_tag("лікар #медицина") == ""
    assert forced_tag("#слова") == ""
    assert forced_tag("") == ""


def test_prompt_asks_for_every_word_and_one_topic():
    prompt = anthropic_provider.LESSON_SYSTEM
    assert "take EVERY word" in prompt and "1 to 40 cards" in prompt
    assert '"topic"' in prompt and anthropic_provider.LESSON_PROMPT_VERSION == "lesson-v6"
    assert "without grammar labels" in prompt
    assert "<topics>\nмедицина, кольори\n</topics>" in anthropic_provider._topics_note(
        ["медицина", "кольори"]
    )
    assert anthropic_provider._topics_note([]) == ""


def _provider(main="haiku", lesson="sonnet", fail=()):
    provider = anthropic_provider.AnthropicProvider.__new__(anthropic_provider.AnthropicProvider)
    provider.model, provider.lesson_model = main, lesson
    calls = []

    async def fake_ask(system, user, max_tokens, timeout=None, model=None, kind=None):
        calls.append({"model": model or main, "max_tokens": max_tokens, "timeout": timeout, "user": user})
        if (model or main) in fail:
            raise anthropic_provider.ProviderError("anthropic", "NotFoundError")
        return "{}"

    provider._ask = fake_ask
    return provider, calls


async def test_lessons_go_to_the_stronger_model_with_room_and_time():
    provider, calls = _provider()
    await provider.lesson_cards("урок", topics=("медицина",))
    assert calls[-1]["model"] == "sonnet" and calls[-1]["max_tokens"] >= 12000 and calls[-1]["timeout"] >= 120
    assert "<topics>" in calls[-1]["user"]
    await provider.lesson_media(b"%PDF", "application/pdf", "", topics=())
    assert calls[-1]["model"] == "sonnet" and "<topics>" not in calls[-1]["user"][-1]["text"]


async def test_lesson_model_failure_falls_back_to_the_main_model():
    provider, calls = _provider(fail=("sonnet",))
    assert await provider.lesson_cards("урок") == "{}"
    assert [call["model"] for call in calls] == ["sonnet", "haiku"]
    same, same_calls = _provider(lesson="haiku", fail=("haiku",))
    try:
        await same.lesson_cards("урок")
    except anthropic_provider.ProviderError:
        pass
    else:
        raise AssertionError("expected ProviderError")
    assert len(same_calls) == 1  # no pointless retry with the same model


def test_lesson_model_setting():
    from tests.conftest import make_settings

    assert make_settings().llm_lesson_model == "claude-sonnet-5-5"
    assert make_settings(LLM_LESSON_MODEL="claude-haiku-4-5-20251001").llm_lesson_model.startswith(
        "claude-haiku"
    )


def test_gender_labels_move_from_the_word_to_the_note():
    assert clean_item("волосся (n.)", "волосся на голові") == ("волосся", "волосся на голові (с. р.)")
    assert clean_item("шия (f.)", "частина тіла") == ("шия", "частина тіла (ж. р.)")
    assert clean_item("груди (pl.)", "передня частина тулуба") == ("груди", "передня частина тулуба (мн.)")
    assert clean_item("лікар (ч. р.)", "той, хто лікує (ч. р.)") == ("лікар", "той, хто лікує (ч. р.)")
    assert clean_item("прийти до тями", "опритомніти") == ("прийти до тями", "опритомніти")
    drafts = parse_lesson(
        json.dumps(
            {
                "topic": "тіло",
                "cards": [
                    {
                        "type": "vocab",
                        "title": "Тіло",
                        "items": [{"word": "шия (f.)", "note": "частина тіла"}],
                    }
                ],
            },
            ensure_ascii=False,
        )
    )
    assert drafts[0].items == (("шия", "частина тіла (ж. р.)"),)


# --------------------------------------------------------------------- deck


async def test_big_handout_goes_mostly_to_topics_only(make_services):
    svc, _llm, memory = _services(make_services, _handout(23))
    added = await svc.deck.add(parse_lesson(_handout(23)), today=WED)
    assert len(added.ids) == TO_CHAT_PER_BATCH == 2
    assert added.topic_only == ("T001", "T002", "T003") and added.topic == "медицина"
    cards = load_cards(memory.text)
    assert [c.id for c in cards[-5:]] == ["V02", "V03", "T001", "T002", "T003"]
    assert all(c.first_day is None for c in cards[-3:])
    # The next batch continues the T numbers, and undo removes the whole batch.
    again = await svc.deck.add(parse_lesson(_handout(12, "погода").replace("слово", "інше")), today=WED)
    assert again.topic_only == ("T004",)
    assert await svc.deck.undo() == ("V04", "V05", "T004")


def test_drip_never_sends_topic_only_cards_and_keeps_the_queue():
    queue = [drip.Card(f"Q{i}", f"стара {i}") for i in range(3)]
    extra = [drip.Card("T001", "лише для тем"), drip.Card("T002", "ще одна")]
    with_extra = [queue[0], *extra, *queue[1:]]
    for day in range(6):
        plain = [(c.id, o) for c, o in drip.due_window(queue, day, day, START)]
        mixed = [(c.id, o) for c, o in drip.due_window(with_extra, day, day, START)]
        assert plain == mixed
        assert not any(card_id.startswith("T") for card_id, _ in mixed)


async def test_deck_status_ignores_topic_only_cards(make_services):
    svc, _llm, memory = _services(make_services, _handout(1))
    memory.text = replace_cards(DECK, [*load_cards(DECK), drip.Card("T001", "лише для тем")])
    _number, total, waiting, _next, _last = await svc.deck.status(today=START)
    assert total == 3 and waiting == 0  # R01 goes out on day 0; T001 never waits in the queue


# -------------------------------------------------------------------- retag


def test_with_topic_keeps_kind_tags():
    assert with_topic("📚 А\n\n1. а — б\n\n#слова #свідомість", "медицина").endswith("#слова #медицина")
    assert with_topic("📚 А\n\n1. а — б\n\n#слова #слова", "медицина").endswith("#слова #медицина")
    assert with_topic("🧠 Без тегів\n\nтекст", "правопис").endswith("\n\n#правопис")


async def test_retag_by_id_and_by_hashtag(make_services):
    svc, _llm, memory = _services(make_services, _handout(1))
    changed, missing = await svc.deck.retag(["#свідомість", "R01", "X9", "#немає"], "медицина")
    assert sorted(changed) == ["R01", "V01"] and missing == ["X9", "#немає"]
    cards = {card.id: card for card in load_cards(memory.text)}
    assert cards["V01"].text.endswith("#слова #медицина")
    assert cards["V01"].first_day == date(2026, 12, 17)  # the schedule is untouched
    assert cards["R01"].text.endswith("#правило #медицина")
    writes = memory.writes
    assert (await svc.deck.retag(["V01"], "медицина"))[0] == []
    assert memory.writes == writes  # nothing changed, nothing written


async def test_retag_command(make_services):
    svc, _llm, _memory = _services(make_services, _handout(1))
    update = make_update("/retag V01 #медицина", user_id=5)
    await ingest.cmd_retag(update, make_context(svc))
    assert "Перенесено в #медицина: V01" in update.effective_message.sent[-1]["text"]
    usage = make_update("/retag V01", user_id=5)
    await ingest.cmd_retag(usage, make_context(svc))
    assert "/retag V133" in usage.effective_message.sent[-1]["text"]
    stranger = make_update("/retag V01 #інше", user_id=9)
    await ingest.cmd_retag(stranger, make_context(svc))
    assert "лише адміністратору" in stranger.effective_message.sent[-1]["text"]


# ------------------------------------------------------------------- ingest


def _forward(update, sender_id):
    update.effective_message.forward_origin = SimpleNamespace(sender_user=SimpleNamespace(id=sender_id))
    update.effective_message.media_group_id = None
    update.effective_chat = SimpleNamespace(id=5, type="private")
    return update


async def test_forwarded_handout_keeps_every_word_and_tells_what_goes_where(make_services):
    svc, llm, memory = _services(make_services, _handout(23))
    ctx = make_context(svc)
    update = _forward(make_update("Лікарня: 23 слова…", user_id=5), sender_id=7)
    await translation.on_text(update, ctx)
    reply = update.effective_message.sent[-1]["text"]
    assert "Додав 5 карток у тему #медицина" in reply
    assert "У чат класу як нові: V02, V03" in reply and "Ще 3 — лише для тренування в боті" in reply
    # The model saw the topics the deck already has.
    assert llm.seen_topics == ("свідомість", "правопис")
    words = sum(text.count(" — ") for text in (card.text for card in load_cards(memory.text)))
    assert words == 23 + 1


async def test_learn_with_a_hashtag_names_the_topic_for_the_next_forwards(make_services):
    svc, _llm, memory = _services(make_services, _handout(3, "лікарня"))
    ctx = make_context(svc)
    start = make_update("/learn #медицина", user_id=5)
    await ingest.cmd_learn(start, ctx)
    assert "#медицина" in start.effective_message.sent[-1]["text"]
    update = _forward(make_update("роздатка", user_id=5), sender_id=7)
    await translation.on_text(update, ctx)
    assert "у тему #медицина" in update.effective_message.sent[-1]["text"]
    # After 15 minutes the choice is gone and the model's topic is used again.
    ctx.user_data[ingest.TOPIC_KEY] = ("медицина", time.time() - 16 * 60)
    memory.text = DECK
    later = _forward(make_update("роздатка", user_id=5), sender_id=7)
    await translation.on_text(later, ctx)
    assert "у тему #лікарня" in later.effective_message.sent[-1]["text"]


class FakeFile:
    def __init__(self, size: int):
        self.file_size = size
        self.mime_type = "application/pdf"

    async def get_file(self):
        return self

    async def download_as_bytearray(self):
        return bytearray(b"%PDF" + b"0" * (self.file_size - 4))


async def test_pdfs_up_to_20_mb_and_photos_up_to_5_mb():
    assert await ingest._download(FakeFile(6_000_000), ingest._MAX_PDF_BYTES) is not None
    assert await ingest._download(FakeFile(21_000_000), ingest._MAX_PDF_BYTES) is None
    assert await ingest._download(FakeFile(6_000_000)) is None  # photo limit by default


# ------------------------------------------------------------------- remove


def test_expand_ids_reads_ranges():
    assert expand_ids(["V137-V140", "t001-003", "R5"]) == [
        "V137",
        "V138",
        "V139",
        "V140",
        "T001",
        "T002",
        "T003",
        "R5",
    ]
    assert expand_ids(["V140-V137"]) == ["V140-V137"]  # backwards: reported as not found
    assert expand_ids(["T1-T9999"]) == ["T1-T9999"]  # too long a range is not expanded


async def test_remove_cards_and_command(make_services):
    svc, _llm, memory = _services(make_services, _handout(23))
    await svc.deck.add(parse_lesson(_handout(23)), today=WED)
    removed, missing = await svc.deck.remove(["V02-V03", "T001-T004"])
    assert removed == ["V02", "V03", "T001", "T002", "T003"] and missing == ["T004"]
    assert [card.id for card in load_cards(memory.text)] == ["R01", "V01"]
    assert svc.deck.batches.get() == []
    update = make_update("/deck_remove V01", user_id=5)
    await ingest.cmd_deck_remove(update, make_context(svc))
    assert "Прибрав з деки 1: V01" in update.effective_message.sent[-1]["text"]
    empty = make_update("/deck_remove", user_id=5)
    await ingest.cmd_deck_remove(empty, make_context(svc))
    assert "/deck_remove V137-V140" in empty.effective_message.sent[-1]["text"]
