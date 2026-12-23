"""📚 Слова, 🧠 Граматика: items from the class deck, session order, one-tap answers, access and privacy."""

import json
import random
from datetime import date, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import drip
import pytest

from bot.handlers import common, topics, translation
from bot.services.deck import Added, DeckEditor, DeckError, load_cards
from bot.services.topics import (
    GRAMMAR,
    NO_TOPIC,
    OWN_MISTAKES,
    WORDS,
    DeckCache,
    RuleItem,
    Scope,
    VocabItem,
    bar,
    extract_items,
    extract_rules,
    make_poll,
    make_question,
    pick_session,
    progress,
    recent_topics,
    round_key,
    score,
    subtopics,
)
from bot.storage.repositories import DeckBatchRepository, ItemStats
from tests.conftest import make_context, make_update
from tests.test_progress import confirm

DECK = """# deck
<!-- CARDS_START -->

---

🧠 R01 · Кличний відмінок

Звертаючись до людини, ставимо ім'я у кличний відмінок.

❌ Олена, привіт!
✅ Олено, привіт!

#правило #кличний

---

<!-- V01 -->
📚 Кольори

1. блаки́тний — світлий синій колір, як ясне небо.
2. си́ній — колір між блакитним і фіолетовим.
3. жо́втий — колір сонця.
4. зеле́ний — колір трави.

#слова #кольори

---

<!-- R02 -->
🧠 Правило без прикладу

Просто текст правила.

#правило #інше

---

<!-- V02 2026-12-17 -->
📚 Медицина

1. лі́кар — людина, яка лікує.
2. лі́ки — те, що допомагає одужати.
3. апте́ка — місце, де продають ліки.

#слова #медицина

---

<!-- P01 2026-12-18 -->
🔁 Повторюємо складне
📚 Медицина

1. лі́кар — людина, яка лікує.

#слова #медицина

<!-- CARDS_END -->
"""
LESSON_WORDS = ("блаки́тний", "си́ній", "жо́втий", "зеле́ний", "лі́кар", "лі́ки", "апте́ка", "Олено")


class MemoryDeck:
    def __init__(self, text: str):
        self.text = text
        self.reads = 0

    async def read(self) -> str:
        self.reads += 1
        return self.text

    async def write(self, text: str) -> None:
        self.text = text


class FakeBot:
    def __init__(self, status: str = "left", username: str = "solovyinamova_bot"):
        self.status = status
        self.username = username
        self.polls: list[dict] = []
        self.member_checks = 0

    async def get_chat_member(self, chat_id, user_id):
        self.member_checks += 1
        return SimpleNamespace(status=self.status, is_member=False)

    async def send_poll(self, **kwargs):
        self.polls.append(kwargs)


@pytest.fixture(autouse=True)
def _fixed_rng(monkeypatch):
    monkeypatch.setattr(topics, "make_rng", lambda: random.Random(7))


def _items():
    return extract_items(load_cards(DECK))


def _svc(make_services, **settings):
    settings.setdefault("ADMIN_IDS", "1")
    svc = make_services(**settings)
    svc.deck = DeckEditor(
        MemoryDeck(DECK), DeckBatchRepository(svc.db), date(2026, 10, 8), ZoneInfo("Europe/Lisbon")
    )
    return svc


def _ctx(svc, bot=None, **kwargs):
    ctx = make_context(svc, **kwargs)
    ctx.bot = bot or FakeBot()
    return ctx


def _labels(markup):
    return [button.text for row in markup.inline_keyboard for button in row]


async def _tap(ctx, data, user_id=1):
    update = make_update(callback=data, user_id=user_id)
    await topics.on_topics_callback(update, ctx)
    return update


MEDICINE = Scope(WORDS, ("медицина",))
BODY = Scope(WORDS, ("тіло",))
DATIVE = Scope(GRAMMAR, ("відмінки", "давальний"))


# ------------------------------------------------------------------ deck items


def test_items_come_from_word_lists_and_rule_pairs_only():
    items = _items()
    words = [item.word for item in items if isinstance(item, VocabItem)]
    assert words == ["блаки́тний", "си́ній", "жо́втий", "зеле́ний", "лі́кар", "лі́ки", "апте́ка"]
    rules = [item for item in items if isinstance(item, RuleItem)]
    assert len(rules) == 1
    rule = rules[0]
    assert (rule.title, rule.wrong, rule.right, rule.topic) == (
        "Кличний відмінок",
        "Олена, привіт!",
        "Олено, привіт!",
        "кличний",
    )
    assert "кличний відмінок" in rule.body and "#" not in rule.body
    # A repeat copy (P01) does not add a second «лікар».
    assert len({item.key for item in items}) == len(items)


def test_topics_newest_lesson_first_and_no_topic_last():
    items = [*_items(), VocabItem("k", NO_TOPIC, "слово", "щось")]
    words = subtopics(Scope(WORDS), items)
    assert [scope.path for scope in words] == [("медицина",), ("кольори",), (NO_TOPIC,)]
    assert sum(words[1].has(item) for item in items) == 4
    # A rule about one case sits one level deeper, whatever its first hashtag.
    assert [scope.path for scope in subtopics(Scope(GRAMMAR), items)] == [("відмінки",)]
    assert [scope.path for scope in subtopics(Scope(GRAMMAR, ("відмінки",)), items)] == [
        ("відмінки", "кличний")
    ]


def test_recent_topics_are_dated_homework():
    cards = load_cards(DECK)
    assert recent_topics(cards, date(2026, 12, 18)) == ["медицина"]
    assert recent_topics(cards, date(2026, 12, 25)) == []


def test_progress_and_bar():
    items = _items()
    stats = {items[0].key: ItemStats(2, 0, 2, "2026-12-01 00:00:00")}
    assert progress(items, stats) == (1, len(items))
    assert bar(0) == "░" * 8
    assert bar(0.01) == "▓" + "░" * 7
    assert bar(1) == "▓" * 8
    # One right answer is half the way to «засвоєно».
    half = {item.key: ItemStats(1, 0, 1, "2026-12-01 00:00:00") for item in items}
    assert score(items, half) == 0.5
    assert score(items, {}) == 0 and score([], half) == 0


def test_session_opens_with_a_known_item_then_missed_then_new():
    items = _items()
    known, missed = items[2], items[3]
    stats = {
        known.key: ItemStats(3, 0, 3, "2026-12-01 00:00:00"),
        missed.key: ItemStats(1, 2, 0, "2026-12-02 00:00:00"),
    }
    session = pick_session(items, stats, 5, random.Random(1))
    assert session[0] == known
    assert session[1] == missed
    assert len(session) == 5 and len({item.key for item in session}) == 5
    # Mastered items come last: with room for everything they close the session.
    whole = pick_session(items, stats, 50, random.Random(1))
    assert len(whole) == len(items)
    assert pick_session([], stats, 5, random.Random(1)) == []


def test_returning_users_get_two_easy_items_first():
    items = _items()
    stats = {item.key: ItemStats(1, 0, 1, "2026-01-01 00:00:00") for item in items[:3]}
    session = pick_session(items, stats, 5, random.Random(3), easy_first=2)
    assert {item.key for item in session[:2]} <= set(stats)


def test_questions_have_one_right_option():
    items = _items()
    rng = random.Random(5)
    for item in items:
        question = make_question(item, items, rng)
        assert question is not None
        assert 2 <= len(question.options) <= 4
        assert len(question.options) == len(question.buttons)
        right = item.right if isinstance(item, RuleItem) else None
        if right:
            assert question.options[question.correct] == right
        else:
            assert question.options[question.correct] in (item.word, item.note)
        assert len({option.lower() for option in question.options}) == len(question.options)


def test_no_question_without_a_fair_wrong_option():
    lonely = [VocabItem("a", "тема", "слово", "значення")]
    assert make_question(lonely[0], lonely, random.Random(1)) is None


def test_poll_fits_telegram_limits():
    items = _items()
    for seed in range(20):
        poll = make_poll(items, random.Random(seed))
        assert poll is not None
        assert len(poll.question) <= 300 and len(poll.explanation) <= 200
        assert 2 <= len(poll.options) <= 4 and all(len(option) <= 100 for option in poll.options)
        assert 0 <= poll.correct < len(poll.options)
    only = make_poll(items, random.Random(1), "медицина")
    assert only.options[only.correct] in ("лі́кар", "лі́ки", "апте́ка")
    long_rule = RuleItem("r", "t", "Довге", "", "а" * 120, "б" * 120)
    assert make_poll([long_rule], random.Random(1)) is None


async def test_deck_cache_reads_once_per_ttl_and_survives_a_failure():
    clock = [0.0]
    calls = []

    async def read():
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("github down")
        return load_cards(DECK)

    cache = DeckCache(read, ttl=10, clock=lambda: clock[0])
    first = await cache.items()
    await cache.items()
    assert len(calls) == 1
    clock[0] = 11
    assert await cache.items() == first  # failed read: last good copy
    assert len(calls) == 2
    cache.forget()
    await cache.items()
    assert len(calls) == 3


# -------------------------------------------------------------------- flow


async def test_topics_command_opens_the_menu_for_an_admin(make_services):
    svc = _svc(make_services)
    ctx = _ctx(svc)
    update = make_update("/topics")
    await topics.cmd_topics(update, ctx)
    labels = _labels(update.effective_message.sent[-1]["reply_markup"])
    assert labels == ["📚 Слова · 0/7", "🧠 Граматика · 0/1", "🔀 Усе впереміш"]
    words = await _tap(ctx, f"tq:o:{Scope(WORDS).id}")
    labels = _labels(words.callback_query.markup)
    assert labels == ["#медицина · 0/3", "#кольори · 0/4", "🔀 Усе впереміш"]


async def test_each_kind_of_practice_has_its_own_button(make_services):
    svc = _svc(make_services)
    svc.cards.save_word(1, "mean", "кіт", "кот")
    confirm(svc, "в магазин", "у магазин", "grammar")
    ctx = _ctx(svc)
    words = make_update("📚 Слова")
    await translation.on_text(words, ctx)
    sent = words.effective_message.sent[-1]
    assert sent["text"].startswith("📚 <b>Слова</b>") and "засвоєно 0/7" in sent["text"]
    assert _labels(sent["reply_markup"]) == [
        "📌 Мої слова · 0/1",
        "#медицина · 0/3",
        "#кольори · 0/4",
        "🔀 Усе впереміш",
    ]
    grammar = make_update("🧠 Граматика")
    await translation.on_text(grammar, ctx)
    sent = grammar.effective_message.sent[-1]
    assert sent["text"].startswith("🧠 <b>Граматика</b>")
    labels = _labels(sent["reply_markup"])
    assert labels[0] == "🗂 Мої помилки · 0/1" and labels[-1] == "🔀 Усе впереміш"
    assert not any("Мої слова" in label or label.startswith("#") for label in labels)
    # A topic goes back to its own page, the own mistakes too.
    page = await _tap(ctx, f"tq:o:{Scope(OWN_MISTAKES).id}")
    back = page.callback_query.markup.inline_keyboard[-1][0].callback_data
    page = await _tap(ctx, back)
    assert page.callback_query.edited_text[-1].startswith("🧠 <b>Граматика</b>")


async def test_another_topic_after_a_session_is_of_the_same_kind(make_services):
    ctx = _ctx(_svc(make_services))
    await _tap(ctx, f"tq:o:{MEDICINE.id}")
    last, _ = await _play(ctx, None)
    other = last.effective_message.sent[-1]["reply_markup"].inline_keyboard[0][1]
    assert other.text == "📚 Інша тема"
    page = await _tap(ctx, other.callback_data)
    assert page.effective_message.sent[-1]["text"].startswith("📚 <b>Слова</b>")


async def test_class_members_get_in_and_others_do_not(make_services):
    svc = _svc(make_services, DRIP_CHAT_ID="-100500")
    outsider = make_update("/topics", user_id=2)
    bot = FakeBot(status="left")
    ctx = _ctx(svc, bot)
    await topics.cmd_topics(outsider, ctx)
    assert "Поки що порожньо" in outsider.effective_message.sent[-1]["text"]
    member = make_update("/topics", user_id=3)
    await topics.cmd_topics(member, _ctx(svc, FakeBot(status="member")))
    assert "Граматика" in str(_labels(member.effective_message.sent[-1]["reply_markup"]))
    # The answer is cached: no second getChatMember call for the outsider.
    await topics.cmd_topics(make_update("/topics", user_id=2), ctx)
    assert bot.member_checks == 1
    # A button copied from a classmate's menu does not open the class deck either.
    tap = await _tap(ctx, f"tq:p:{MEDICINE.id}", user_id=2)
    assert topics.SESSION not in ctx.user_data
    assert "#медицина" not in str(tap.callback_query.edited_text)


async def test_without_class_chat_only_admins(make_services):
    svc = _svc(make_services)
    update = make_update("/topics", user_id=2)
    await topics.cmd_topics(update, _ctx(svc, FakeBot(status="member")))
    assert "Поки що порожньо" in update.effective_message.sent[-1]["text"]


async def test_full_session_records_progress_and_ends_with_a_summary(make_services):
    svc = _svc(make_services)
    ctx = _ctx(svc)
    pick = await _tap(ctx, f"tq:o:{MEDICINE.id}")
    first = pick.effective_message.sent[-1]
    assert "#медицина" in first["text"] and "1/3" in first["text"]  # first time: short session
    session = ctx.user_data[topics.SESSION]
    last = None
    for index in range(len(session["questions"])):
        question = session["questions"][index]
        last = make_update(callback=f"tq:a:{session['id']}:{index}:{question.correct}")
        await topics.on_topics_callback(last, ctx)
        assert last.callback_query.answers[-1] == "✅ Так!"
        assert "✅" in last.callback_query.edited_text[-1]
    summary = last.effective_message.sent[-1]["text"]
    # The topic has three words, so this session is the whole round.
    assert "Тему пройдено" in summary and "Вірно: 3 з 3" in summary
    assert "▓▓▓▓░░░░ засвоєно 0/3" in summary  # three right answers: half way
    assert "Цей тиждень: ●○○ 1/3 дні" in summary
    assert topics.SESSION not in ctx.user_data
    stats = svc.quiz_progress.stats(1)
    assert len(stats) == 3 and all(s.right == 1 and s.streak == 1 for s in stats.values())
    assert len(svc.activity.days(1, date(2000, 1, 1))) == 1


async def test_wrong_answer_shows_the_right_one_and_resets_the_streak(make_services):
    svc = _svc(make_services)
    ctx = _ctx(svc)
    await topics.on_topics_callback(make_update(callback="tq:t:all"), ctx)
    session = ctx.user_data[topics.SESSION]
    question = session["questions"][0]
    wrong = (question.correct + 1) % len(question.options)
    tap = make_update(callback=f"tq:a:{session['id']}:0:{wrong}")
    await topics.on_topics_callback(tap, ctx)
    edited = tap.callback_query.edited_text[-1]
    assert "Ви обрали" in edited and "Правильно" in edited
    assert svc.quiz_progress.stats(1)[question.key].streak == 0
    # The next question follows at once.
    assert "2/" in tap.effective_message.sent[-1]["text"]


async def test_double_tap_counts_once(make_services):
    svc = _svc(make_services)
    ctx = _ctx(svc)
    await topics.on_topics_callback(make_update(callback="tq:t:all"), ctx)
    session = ctx.user_data[topics.SESSION]
    data = f"tq:a:{session['id']}:0:{session['questions'][0].correct}"
    await topics.on_topics_callback(make_update(callback=data), ctx)
    again = make_update(callback=data)
    await topics.on_topics_callback(again, ctx)
    assert again.callback_query.answers[-1] == "Це питання вже закрите."
    assert sum(s.right for s in svc.quiz_progress.stats(1).values()) == 1


async def test_buttons_from_an_old_session_do_nothing(make_services):
    svc = _svc(make_services)
    ctx = _ctx(svc)
    await topics.on_topics_callback(make_update(callback="tq:t:all"), ctx)
    old = ctx.user_data[topics.SESSION]["id"]
    await topics.on_topics_callback(make_update(callback="tq:t:all"), ctx)
    stale = make_update(callback=f"tq:a:{old}:0:0")
    await topics.on_topics_callback(stale, ctx)
    assert stale.callback_query.answers[-1] == "Це питання вже закрите."
    assert svc.quiz_progress.stats(1) == {}


async def test_returning_user_gets_a_short_easy_session(make_services):
    svc = _svc(make_services)
    old = date.today() - timedelta(days=30)
    svc.activity.mark(1, old)
    for item in _items()[:2]:
        svc.quiz_progress.record(1, item.key, True)
    ctx = _ctx(svc)
    update = make_update(callback="tq:t:all")
    await topics.on_topics_callback(update, ctx)
    assert "З поверненням" in update.callback_query.edited_text[-1]
    session = ctx.user_data[topics.SESSION]
    assert len(session["questions"]) == 5
    known = {item.key for item in _items()[:2]}
    assert {q.key for q in session["questions"][:2]} == known


async def test_no_lesson_text_is_stored(make_services):
    svc = _svc(make_services)
    ctx = _ctx(svc)
    await topics.on_topics_callback(make_update(callback="tq:t:all"), ctx)
    session = ctx.user_data[topics.SESSION]
    for index, question in enumerate(session["questions"]):
        await topics.on_topics_callback(
            make_update(callback=f"tq:a:{session['id']}:{index}:{question.correct}"), ctx
        )
    dump = []
    for table in svc.db.query("SELECT name FROM sqlite_master WHERE type = 'table'"):
        dump.append(str([dict(row) for row in svc.db.query(f"SELECT * FROM {table['name']}")]))
    text = "\n".join(dump)
    for word in LESSON_WORDS:
        assert word not in text and word.replace("\u0301", "") not in text


async def test_delete_my_data_removes_quiz_results_days_and_reminders(make_services):
    svc = _svc(make_services)
    svc.quiz_progress.record(1, "abc", True)
    svc.activity.mark(1, date(2026, 12, 17))
    svc.reminders.set_hour(1, 9)
    counts = svc.privacy.delete_user(1)
    assert counts["quiz_progress"] == counts["activity_days"] == counts["reminders"] == 1
    assert svc.quiz_progress.stats(1) == {}
    assert svc.activity.last_day(1) is None
    assert svc.reminders.get(1) is None


async def test_deep_link_from_the_class_chat_opens_topics(make_services):
    svc = _svc(make_services)
    update = make_update("/start topics")
    await common.cmd_start(update, _ctx(svc, args=["topics"]))
    assert "🎯 <b>Тренування</b>" in update.effective_message.sent[-1]["text"]


async def test_a_deck_that_does_not_load_leaves_the_own_words(make_services):
    svc = _svc(make_services)
    svc.cards.save_word(1, "mean", "кіт", "кот")

    async def broken():
        raise DeckError("HTTP 503")

    svc.deck.store.read = broken
    update = make_update("/topics")
    await topics.cmd_topics(update, _ctx(svc))
    sent = update.effective_message.sent[-1]
    assert "Не вдалося завантажити" in sent["text"]
    assert _labels(sent["reply_markup"]) == ["📚 Слова · 0/1"]
    page = make_update("/words")
    await topics.cmd_words(page, _ctx(svc))
    sent = page.effective_message.sent[-1]
    assert "Не вдалося завантажити" in sent["text"]
    assert _labels(sent["reply_markup"]) == ["📌 Мої слова · 0/1"]


async def test_buttons_of_the_old_menu_open_the_new_one(make_services):
    ctx = _ctx(_svc(make_services))
    update = await _tap(ctx, "tq:t:0")
    assert "🎯 <b>Тренування</b>" in update.callback_query.edited_text[-1]
    assert topics.SESSION not in ctx.user_data


# ----------------------------------------------------------------- grammar

GRAMMAR_DECK = DECK.replace(
    "<!-- CARDS_END -->",
    """---

<!-- R10 -->
🧠 Давальний відмінок: -ові, -еві

Назви людей чоловічого роду в давальному мають закінчення -ові, -еві (або -у, -ю).

❌ Я допоміг учня
✅ Я допоміг учневі

#правило #відмінки #складне

---

<!-- R11 -->
🧠 Родовий відмінок однини

❌ немає час
✅ немає часу

#правило #родовий

---

<!-- R12 -->
🧠 Відмінність між «та» і «й»

❌ Аліна й Єва
✅ Аліна і Єва

#правило #сполучники

<!-- CARDS_END -->""",
)


def _grammar_ctx(make_services):
    svc = _svc(make_services)
    svc.deck.store.text = GRAMMAR_DECK
    return _ctx(svc)


async def test_grammar_goes_from_cases_to_one_case(make_services):
    ctx = _grammar_ctx(make_services)
    grammar = await _tap(ctx, f"tq:o:{Scope(GRAMMAR).id}")
    labels = _labels(grammar.callback_query.markup)
    # «Відмінність» is not a case; the rule without a pair (#інше) can only be read.
    assert labels[:3] == ["Сполучники · 0/1", "Відмінки · 0/3", "Без теми"]
    cases = await _tap(ctx, f"tq:o:{Scope(GRAMMAR, ('відмінки',)).id}")
    labels = _labels(cases.callback_query.markup)
    assert labels[:3] == ["Родовий · 0/1", "Давальний · 0/1", "Кличний · 0/1"]  # the school order
    assert labels[3:] == ["🔀 Усе впереміш", "📖 Правила", "⬅️ Назад"]
    page = await _tap(ctx, f"tq:o:{DATIVE.id}")
    assert "Відмінки › давальний" in page.callback_query.edited_text[-1]
    assert _labels(page.callback_query.markup) == ["▶️ Тренувати", "📖 Правила", "⬅️ Назад"]


async def test_rule_is_read_then_practised_with_the_reason(make_services):
    ctx = _grammar_ctx(make_services)
    rules = await _tap(ctx, f"tq:k:{DATIVE.id}:0")
    text = rules.callback_query.edited_text[-1]
    assert "закінчення -ові, -еві" in text and "✅ Я допоміг учневі" in text
    assert _labels(rules.callback_query.markup) == ["🎯 Тренувати", "⬅️ Назад"]
    await _tap(ctx, f"tq:p:{DATIVE.id}")
    session = ctx.user_data[topics.SESSION]
    done = await _tap(ctx, f"tq:a:{session['id']}:0:{1 - session['questions'][0].correct}")
    # Why it is so, right under the answer.
    assert "закінчення -ові, -еві" in done.callback_query.edited_text[-1]
    assert "📖 Правила" in _labels(done.effective_message.sent[-1]["reply_markup"])


async def test_long_list_of_rules_has_pages(make_services, monkeypatch):
    monkeypatch.setattr(topics, "RULES_PER_PAGE", 2)
    ctx = _grammar_ctx(make_services)
    cases = Scope(GRAMMAR, ("відмінки",))
    first = await _tap(ctx, f"tq:k:{cases.id}:0")
    assert "1/2" in first.callback_query.edited_text[-1]
    assert _labels(first.callback_query.markup)[0] == "▶️"
    last = await _tap(ctx, f"tq:k:{cases.id}:99")
    assert "2/2" in last.callback_query.edited_text[-1]
    assert _labels(last.callback_query.markup)[0] == "◀️"


def test_a_rule_without_a_pair_is_read_but_not_asked():
    cards = load_cards(DECK)
    assert "Правило без прикладу" in {rule.title for rule in extract_rules(cards)}
    assert "Правило без прикладу" not in {getattr(item, "title", "") for item in extract_items(cards)}


def test_scope_ids_fit_callback_data_and_word_rounds_keep_their_key():
    assert len(f"tq:k:{DATIVE.id}:999".encode()) <= 64
    assert Scope(WORDS, ("тіло",)).round == round_key("тіло")
    assert Scope().round == round_key(None)
    assert Scope(GRAMMAR, ("тіло",)).round != round_key("тіло")


# --------------------------------------------------------------- class chat


def _group(update, chat_id):
    update.effective_chat = SimpleNamespace(id=chat_id, type="supergroup")
    update.effective_message.sender_chat = None
    return update


async def test_quiz_in_the_class_chat_posts_one_anonymous_poll(make_services):
    svc = _svc(make_services, DRIP_CHAT_ID="-100500")
    bot = FakeBot()
    update = _group(make_update("/quiz #медицина", user_id=9), -100500)
    await topics.cmd_quiz(update, _ctx(svc, bot))
    assert len(bot.polls) == 1
    poll = bot.polls[0]
    assert poll["is_anonymous"] is True and poll["type"] == "quiz"
    assert poll["options"][poll["correct_option_id"]] in ("лі́кар", "лі́ки", "апте́ка")
    assert poll["reply_markup"].inline_keyboard[0][0].url.endswith("?start=topics")
    assert update.effective_message.sent == []


async def test_quiz_refuses_other_groups_and_unknown_topics(make_services):
    svc = _svc(make_services, DRIP_CHAT_ID="-100500")
    bot = FakeBot()
    elsewhere = _group(make_update("/quiz", user_id=9), -100777)
    await topics.cmd_quiz(elsewhere, _ctx(svc, bot))
    assert "лише в чаті класу" in elsewhere.effective_message.sent[-1]["text"]
    unknown = _group(make_update("/quiz #космос", user_id=9), -100500)
    await topics.cmd_quiz(unknown, _ctx(svc, bot))
    assert "немає" in unknown.effective_message.sent[-1]["text"]
    assert bot.polls == []


async def test_new_homework_shows_up_in_topics_at_once(make_services):
    from bot.handlers import ingest

    svc = _svc(make_services)
    cache = topics.deck_cache(svc)
    await cache.items()
    reads = svc.deck.store.reads
    added = Added(("V03",), date(2026, 12, 18), date(2026, 12, 18), 6)

    async def add(drafts):
        return added

    svc.deck.add = add
    update = make_update("x")
    await ingest._publish(update, make_context(svc), ("draft",), private=True)
    await cache.items()
    assert svc.deck.store.reads == reads + 1


def test_drip_is_untouched():
    # The class deck format is still drip.py's: topics only read it.
    assert drip.parse_deck(DECK)


# ------------------------------------------------------------------- rounds

ROUND_DECK = DECK.replace(
    "<!-- CARDS_END -->",
    "\n".join(
        f"---\n\n<!-- V{10 + n} -->\n📚 Тіло {n}\n\n"
        + "\n".join(f"{i + 1}. тіло{n * 5 + i} — частина тіла номер {n * 5 + i}" for i in range(5))
        + "\n\n#слова #тіло\n"
        for n in range(4)
    )
    + "\n<!-- CARDS_END -->",
)


def _round_svc(make_services):
    svc = _svc(make_services)
    svc.deck.store.text = ROUND_DECK
    return svc


async def _play(ctx, update, *, right=True):
    """Answer every question of the open session; return the summary update."""
    session = ctx.user_data[topics.SESSION]
    asked = []
    last = update
    for index in range(len(session["questions"])):
        question = session["questions"][index]
        asked.append(question.key)
        option = question.correct if right else (question.correct + 1) % len(question.options)
        last = make_update(callback=f"tq:a:{session['id']}:{index}:{option}")
        await topics.on_topics_callback(last, ctx)
    return last, asked


async def test_a_topic_goes_round_without_repeats_in_chunks_of_eight(make_services):
    svc = _round_svc(make_services)
    svc.activity.mark(1, date.today())  # not a first-timer: full chunks of 8
    ctx = _ctx(svc)
    seen: list[str] = []
    last = await _tap(ctx, f"tq:o:{BODY.id}")
    for chunk in range(3):  # 20 words: 8 + 8 + 4
        session = ctx.user_data[topics.SESSION]
        assert len(session["questions"]) == (8 if chunk < 2 else 4)
        last, asked = await _play(ctx, last)
        seen += asked
        summary = last.effective_message.sent[-1]
        if chunk < 2:
            assert f"Пройдено: {len(seen)} з 20" in summary["text"]
            assert summary["reply_markup"].inline_keyboard[0][0].text == "▶️ Далі"
            await topics.on_topics_callback(make_update(callback="tq:r"), ctx)
    assert len(seen) == len(set(seen)) == 20  # every word once, no repeats
    assert "Тему пройдено" in summary["text"]
    assert summary["reply_markup"].inline_keyboard[0][0].text == "🔁 Ще коло"
    # The next round starts again from the whole topic.
    await topics.on_topics_callback(make_update(callback="tq:r"), ctx)
    assert len(ctx.user_data[topics.SESSION]["questions"]) == 8


async def test_missed_words_open_the_next_round(make_services):
    svc = _round_svc(make_services)
    svc.activity.mark(1, date.today())
    ctx = _ctx(svc)
    await _tap(ctx, f"tq:o:{BODY.id}")
    missed = None
    for chunk in range(3):
        session = ctx.user_data[topics.SESSION]
        first = session["questions"][0]
        wrong = (first.correct + 1) % len(first.options)
        if chunk == 0:
            missed = first.key
            await topics.on_topics_callback(make_update(callback=f"tq:a:{session['id']}:0:{wrong}"), ctx)
        else:
            await topics.on_topics_callback(
                make_update(callback=f"tq:a:{session['id']}:0:{first.correct}"), ctx
            )
        for index in range(1, len(session["questions"])):
            question = session["questions"][index]
            await topics.on_topics_callback(
                make_update(callback=f"tq:a:{session['id']}:{index}:{question.correct}"), ctx
            )
        await topics.on_topics_callback(make_update(callback="tq:r"), ctx)
    keys = [q.key for q in ctx.user_data[topics.SESSION]["questions"]]
    assert missed in keys[:2]  # right after the easy opener


async def test_unanswered_questions_stay_in_the_round(make_services):
    svc = _round_svc(make_services)
    ctx = _ctx(svc)
    await _tap(ctx, f"tq:o:{BODY.id}")
    session = ctx.user_data[topics.SESSION]
    first = session["questions"][0]
    await topics.on_topics_callback(make_update(callback=f"tq:a:{session['id']}:0:{first.correct}"), ctx)
    assert svc.quiz_rounds.asked(1, round_key("тіло")) == {first.key}


async def test_next_after_a_restart_shows_the_menu(make_services):
    svc = _round_svc(make_services)
    ctx = _ctx(svc)
    update = make_update(callback="tq:r")
    await topics.on_topics_callback(update, ctx)
    assert "🎯 <b>Тренування</b>" in update.effective_message.sent[-1]["text"]


async def test_delete_my_data_clears_rounds(make_services):
    svc = _round_svc(make_services)
    svc.quiz_rounds.add(1, round_key("тіло"), "abc")
    assert svc.privacy.delete_user(1)["quiz_rounds"] == 1
    assert svc.quiz_rounds.asked(1, round_key("тіло")) == set()


# ------------------------------------------------------------ giveaway hints


def test_hints_never_show_the_answer():
    from bot.services.topics import gives_away, masked_note

    assert gives_away("запаморочення", "головокружіння, запаморочення")
    assert masked_note("запаморочення", "головокружіння, запаморочення") == "головокружіння, …"
    assert not gives_away("лікар", "людина, яка лікує")
    item = VocabItem("k", "медицина", "запаморочення", "головокружіння, запаморочення")
    others = [VocabItem(f"o{i}", "медицина", f"слово{i}", f"інше пояснення {i}") for i in range(3)]
    for seed in range(10):
        question = make_question(item, [item, *others], random.Random(seed))
        shown = question.prompt + " | " + " | ".join(question.options)
        assert "головокружіння, …" in shown  # the hint, with the answer hidden
        assert "головокружіння, запаморочення" not in shown


def test_a_hint_that_is_only_the_word_is_not_a_question():
    only = "📚 Т\n\n1. пахва — пахва\n2. шия — частина тіла\n\n#слова #тіло"
    items = extract_items([drip.Card("V1", only)])
    assert [item.word for item in items] == ["шия"]


async def test_fix_notes_rewrites_only_giveaways(make_services):
    from bot.handlers import ingest as ingest_handlers
    from tests.conftest import FakeLLM

    svc = make_services(llm=FakeLLM(), ANTHROPIC_API_KEY="k", ADMIN_IDS="1")
    text = (
        "# d\n<!-- CARDS_START -->\n\n---\n\n<!-- V1 2026-12-17 -->\n📚 Тіло\n\n"
        "1. запаморочення — головокружіння, запаморочення\n2. лі́кар — людина, яка лікує\n\n"
        "#слова #медицина\n\n<!-- CARDS_END -->\n"
    )
    svc.deck = DeckEditor(
        MemoryDeck(text), DeckBatchRepository(svc.db), date(2026, 10, 8), ZoneInfo("Europe/Lisbon")
    )
    svc.translation.llm.notes = json.dumps(
        {"notes": ["стан, коли все пливе перед очима"]}, ensure_ascii=False
    )
    update = make_update("/deck_fix_notes")
    await ingest_handlers.cmd_deck_fix_notes(update, _ctx(svc))
    assert svc.translation.llm.seen_pairs == [("запаморочення", "головокружіння, запаморочення")]
    deck = svc.deck.store.text
    assert "1. запаморочення — стан, коли все пливе перед очима" in deck
    assert "2. лі́кар — людина, яка лікує" in deck and "<!-- V1 2026-12-17 -->" in deck
    assert "Переписав 1 з 1" in update.effective_message.sent[-1]["text"]


async def test_fix_notes_rejects_bad_rewrites(make_services):
    from bot.services.notes import Weak, parse_notes

    weak = [Weak("V1", "запаморочення", "головокружіння, запаморочення"), Weak("V1", "шия", "шия")]
    raw = json.dumps(
        {"notes": ["знову запаморочення", "частина тіла між головою і тулубом"]}, ensure_ascii=False
    )
    # The first still gives the answer away, so only the second is taken.
    assert parse_notes(raw, weak) == {("V1", "шия"): "частина тіла між головою і тулубом"}
    assert parse_notes(json.dumps({"notes": ["одне"]}), weak) == {}  # wrong count
    assert parse_notes("не JSON", weak) == {}
    russian = json.dumps({"notes": ["стан, когда всё кружится", "частина тіла"]}, ensure_ascii=False)
    assert parse_notes(russian, weak) == {("V1", "шия"): "частина тіла"}  # «всё»: Russian letters
