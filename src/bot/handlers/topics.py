"""📚 Слова and 🧠 Граматика: one-tap quizzes by topic, in a private chat.
The heart of the bot.

Two pages, each with a button on the keyboard:
  * «Слова»: the user's own words («Мої слова», open to everyone) and the
    vocabulary of the class deck, by topic;
  * «Граматика»: the user's own mistakes («Мої помилки», open to everyone) and
    the rules and grammar sections of the class deck, by topic, the cases one
    level deeper. A topic page offers practice and the rules themselves to
    read: a section's rule in parts, about a phone screen each.
/topics, the link from the class chat and the menus of older versions open a
short menu with both.

The class deck holds the teacher's material, so its sections are shown to
admins, teachers and members of the class chat (DRIP_CHAT_ID) only. Membership
is checked with getChatMember and cached in memory.

/quiz in the class chat posts one anonymous quiz poll there, and only when
someone asks: the bot never writes into the class chat on its own.
"""

from __future__ import annotations

import logging
import random
import secrets
import time
from dataclasses import dataclass, field
from datetime import timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode, PollType
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes

from bot.formatting import esc, esc_line
from bot.handlers.util import command_text, has_real_user, is_private, reply_html, services, track, user_id
from bot.services import grammar
from bot.services.deck import DeckError, load_cards
from bot.services.habits import format_week, is_returning, local_today, week_status
from bot.services.topics import (
    ALL,
    GRAMMAR,
    NO_TOPIC,
    OWN_MISTAKES,
    OWN_WORDS,
    SESSION_SIZE,
    SHORT_SESSION,
    WORDS,
    DeckCache,
    Item,
    RuleItem,
    Scope,
    bar,
    find_scope,
    has_topic,
    make_poll,
    make_question,
    personal_items,
    pick_session,
    progress,
    recent_topics,
    score,
    subtopics,
    topic_name,
)

logger = logging.getLogger(__name__)

SESSION = "topic_quiz"
LAST = "topic_last"
MAX_TOPICS = 90  # buttons in one list: Telegram allows 100, and a few are for actions
TWO_COLUMNS_FROM = 9
RULES_PER_PAGE = 4
PAGE_SIZE = 1200  # a grammar section's rule: about one phone screen a page
PAGE_PIECE = 3000  # a longer part is split; Telegram allows 4096 with the header and tags
MEMBER_TTL = 6 * 3600
NOT_MEMBER_TTL = 10 * 60
HISTORY_DAYS = 400  # enough practice days for the week streak

# A new Random per session; tests replace this to get a fixed order.
make_rng = random.Random

SECTIONS = {  # icon, name
    ALL: ("🔀", "Усе впереміш"),
    WORDS: ("📚", "Слова"),
    GRAMMAR: ("🧠", "Граматика"),
    OWN_WORDS: ("📌", "Мої слова"),
    OWN_MISTAKES: ("🗂", "Мої помилки"),
}
# The page each section is on, and the user's own section on that page.
HOME = {WORDS: WORDS, OWN_WORDS: WORDS, GRAMMAR: GRAMMAR, OWN_MISTAKES: GRAMMAR}
OWN = {WORDS: OWN_WORDS, GRAMMAR: OWN_MISTAKES}

_EMPTY = {
    WORDS: (
        "📚 <b>Слова</b>\n\n"
        "Поки що порожньо. Напишіть боту слово чи фразу і натисніть «📌 Запам'ятати» — "
        "зможете тренувати їх тут."
    ),
    GRAMMAR: (
        "🧠 <b>Граматика</b>\n\n"
        "Поки що порожньо. Надішліть текст через «✍️ Перевір мене» і позначте виправлення "
        "кнопкою «✅ Це помилка» — зможете тренувати їх тут."
    ),
}
_WELCOME = (
    "🎯 <b>Тренування</b>\n\n"
    "Тут тренують слова й помилки: питання, відповідь одним дотиком, прогрес.\n\n"
    "Поки що порожньо. Усе з'явиться саме:\n"
    "• 📌 <b>Мої слова</b> — напишіть боту слово чи фразу і натисніть «📌 Запам'ятати»;\n"
    "• 🗂 <b>Мої помилки</b> — надішліть текст через «✍️ Перевір мене» "
    "і позначте виправлення кнопкою «✅ Це помилка»."
)
_NO_DECK = "📚 Вікторина зараз недоступна: колоду уроків не налаштовано."
_DECK_FAILED = "😔 Не вдалося завантажити колоду уроків. Спробуйте за хвилину."
_EMPTY_DECK = "📚 У колоді уроків ще немає слів чи правил для вікторини."
_GONE = "Цієї теми вже немає. Оберіть іншу: /topics"
_CLOSED = "Це питання вже закрите."


# ------------------------------------------------------------------ helpers


def deck_cache(svc) -> DeckCache | None:
    editor = svc.deck
    if editor is None:
        return None
    cache = svc.topic_deck
    if not isinstance(cache, DeckCache) or cache.owner is not editor:
        store = editor.store

        async def read():
            return load_cards(await store.read())

        cache = DeckCache(read, owner=editor)
        svc.topic_deck = cache
    return cache


def _today(svc):
    return local_today(svc.settings.drip_tz)


def week_line(svc, uid: int) -> str:
    today = _today(svc)
    days = svc.activity.days(uid, today - timedelta(days=HISTORY_DAYS))
    return format_week(week_status(days, today))


def mark_practice(svc, uid: int) -> bool:
    """Count today as a practice day. True on the first answer of the day."""
    if svc.activity is None:
        return False
    try:
        return svc.activity.mark(uid, _today(svc))
    except Exception as exc:  # a habit counter must never break practice
        logger.warning("activity mark failed: %s", type(exc).__name__)
        return False


async def is_classmate(bot, svc, uid: int, cache: dict) -> bool:
    """Admins, teachers and members of the class chat may see the class deck."""
    if uid in svc.settings.admin_ids or uid in svc.settings.teacher_ids:
        return True
    chat_id = svc.settings.drip_chat_id
    if not chat_id or bot is None or not uid:
        return False
    now = time.monotonic()
    hit = cache.get(uid)
    if hit is not None and now - hit[1] < (MEMBER_TTL if hit[0] else NOT_MEMBER_TTL):
        return hit[0]
    try:
        member = await bot.get_chat_member(int(chat_id), uid)
    except TelegramError as exc:
        logger.info("class membership check failed: %s", type(exc).__name__)
        allowed = False
    else:
        status = str(getattr(member, "status", ""))
        allowed = status in {"creator", "administrator", "member"} or (
            status == "restricted" and bool(getattr(member, "is_member", False))
        )
    cache[uid] = (allowed, now)
    return allowed


async def can_use(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Whether this user may see the class deck."""
    cache = context.application.bot_data.setdefault("class_members", {})
    return await is_classmate(getattr(context, "bot", None), services(context), user_id(update), cache)


@dataclass
class Shelf:
    """Everything this user can practise and read right now."""

    items: list[Item] = field(default_factory=list)
    rules: list[RuleItem] = field(default_factory=list)  # to read, with or without an example pair
    failed: bool = False  # the class deck exists but could not be read

    def find(self, scope_id: str) -> Scope | None:
        return find_scope(scope_id, [*self.items, *self.rules])


def own_items(svc, uid: int) -> list[Item]:
    from bot.handlers.correction import TYPE_LABELS

    svc.cards.sync_mistakes(uid)
    cards = svc.cards.deck(uid)
    kinds = svc.corrections.types_by_card(uid, cards)
    return personal_items(cards, {card_id: TYPE_LABELS.get(kind, kind) for card_id, kind in kinds.items()})


async def shelf(update: Update, context: ContextTypes.DEFAULT_TYPE) -> Shelf:
    svc = services(context)
    own = own_items(svc, user_id(update))
    result = Shelf(own, [item for item in own if isinstance(item, RuleItem)])
    cache = deck_cache(svc)
    if cache is None or not await can_use(update, context):
        return result
    try:
        result.items = [*await cache.items(), *own]
        # A full section first, then the short old cards on the same topic.
        result.rules += sorted(await cache.rules(), key=lambda rule: not rule.parts)
    except DeckError:
        result.failed = True
    return result


def _name(scope: Scope) -> str:
    """«#медицина», «Відмінки › давальний», «Мої слова»."""
    if not scope.path:
        return SECTIONS[scope.section][1]
    if scope.path == (NO_TOPIC,):
        return "Без теми"
    if scope.section == WORDS:
        return f"#{scope.path[0]}"
    text = " › ".join(scope.path).replace("_", " ")  # a hashtag has no spaces
    return text[:1].upper() + text[1:]


def _short(scope: Scope) -> str:
    """The name on a button: a section with its icon, a topic by its last step."""
    if not scope.path:
        return " ".join(SECTIONS[scope.section])
    return _name(Scope(scope.section, scope.path[-1:]))


def _button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data)


async def _show(update: Update, text: str, *, markup=None, edit: bool = False) -> None:
    query = update.callback_query
    if edit and query is not None:
        try:
            await query.edit_message_text(
                text, parse_mode=ParseMode.HTML, reply_markup=markup, disable_web_page_preview=True
            )
            return
        except BadRequest:
            pass
    await reply_html(update.effective_message, text, reply_markup=markup)


# --------------------------------------------------------------------- menu


def _counted(scope: Scope, items: list[Item], stats: dict) -> str:
    done, total = progress([item for item in items if scope.has(item)], stats)
    return f"{_short(scope)} · {done}/{total}" if total else _short(scope)


def counted_button(scope: Scope, items: list[Item], stats: dict) -> InlineKeyboardButton:
    """A topic with its progress; a tap opens it."""
    return _button(_counted(scope, items, stats), f"tq:o:{scope.id}")


def _grid(buttons: list[InlineKeyboardButton]) -> list[list[InlineKeyboardButton]]:
    width = 2 if len(buttons) >= TWO_COLUMNS_FROM else 1
    return [buttons[i : i + width] for i in range(0, len(buttons), width)]


def _intro(svc, uid: int, found: Shelf) -> list[str]:
    """Under the title: hello again, a deck that did not load, the week."""
    lines = []
    if is_returning(svc.activity.last_day(uid), _today(svc)):
        lines += ["👋 З поверненням! Почнемо з легкого.", ""]
    if found.failed:
        lines += [_DECK_FAILED, ""]
    return [*lines, esc_line(week_line(svc, uid))]


async def show_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, *, edit: bool = False) -> None:
    """/topics: words or grammar, or everything mixed."""
    context.user_data.pop(SESSION, None)
    svc = services(context)
    uid = user_id(update)
    found = await shelf(update, context)
    track(update, context, "topics", detail=None if found.items else "empty")
    everything = [*found.items, *found.rules]
    if not everything:
        await _show(update, _DECK_FAILED if found.failed else _WELCOME, edit=edit)
        return
    stats = svc.quiz_progress.stats(uid)
    rows = []
    for name in (WORDS, GRAMMAR):
        if any(HOME[item.section] == name for item in everything):
            done, total = progress([item for item in found.items if HOME[item.section] == name], stats)
            count = f" · {done}/{total}" if total else ""
            rows.append([_button(f"{_short(Scope(name))}{count}", f"tq:o:{Scope(name).id}")])
    if len(rows) > 1:
        rows.append([_button(_short(Scope()), f"tq:p:{Scope().id}")])
    lines = ["🎯 <b>Тренування</b>", "", *_intro(svc, uid, found)]
    await _show(update, "\n".join(lines), markup=InlineKeyboardMarkup(rows), edit=edit)


async def show_section(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    name: str,
    *,
    edit: bool = False,
    found: Shelf | None = None,
) -> None:
    """The page of «Слова» or «Граматика»: the user's own cards, then the class topics."""
    context.user_data.pop(SESSION, None)
    svc = services(context)
    uid = user_id(update)
    found = found or await shelf(update, context)
    own, lessons = Scope(OWN[name]), Scope(name)
    here = [item for item in [*found.rules, *found.items] if HOME[item.section] == name]
    track(update, context, "topics", detail=None if here else "empty")
    if not here:
        await _show(update, _DECK_FAILED if found.failed else _EMPTY[name], edit=edit)
        return
    stats = svc.quiz_progress.stats(uid)
    rows = []
    if any(own.has(item) for item in here):
        rows.append([counted_button(own, found.items, stats)])
    inner = subtopics(lessons, here)[:MAX_TOPICS]
    rows += _grid([counted_button(child, found.items, stats) for child in inner])
    pool = [item for item in found.items if lessons.has(item)]
    if pool:
        rows.append([_button("🔀 Усе впереміш", f"tq:p:{lessons.id}")])
    lines = [f"{SECTIONS[name][0]} <b>{SECTIONS[name][1]}</b>", "", *_intro(svc, uid, found)]
    if pool:
        done, total = progress(pool, stats)
        lines += ["", f"{bar(score(pool, stats))} засвоєно {done}/{total}"]
    lines += [
        "",
        f"Оберіть тему. Питання йдуть по колу без повторів, по {SESSION_SIZE} за підхід. "
        "Числа — скільки вже засвоєно (двічі поспіль вірно).",
    ]
    await _show(update, "\n".join(lines), markup=InlineKeyboardMarkup(rows), edit=edit)


async def cmd_topics(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await show_menu(update, context)


async def cmd_words(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await show_section(update, context, WORDS)


async def cmd_grammar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await show_section(update, context, GRAMMAR)


async def open_scope(update: Update, context: ContextTypes.DEFAULT_TYPE, scope: Scope, found: Shelf) -> None:
    """A tap on a section or a topic. Words start at once; a list or a
    grammar topic opens its page."""
    if scope.section == OWN_WORDS or (scope.section == WORDS and scope.path):
        await start_session(update, context, scope, edit=True)
        return
    if not scope.path and scope.section in OWN:
        await show_section(update, context, scope.section, edit=True, found=found)
        return
    svc = services(context)
    stats = svc.quiz_progress.stats(user_id(update))
    inner = subtopics(scope, [*found.rules, *found.items])[:MAX_TOPICS]
    pool = [item for item in found.items if scope.has(item)]
    rules = [rule for rule in found.rules if scope.has(rule)]
    rows = _grid([counted_button(child, found.items, stats) for child in inner])
    actions = []
    if pool:
        text = "🔀 Усе впереміш" if inner else "▶️ Тренувати"
        actions.append(_button(text, f"tq:p:{scope.id}"))
    if rules and (scope.path or scope.section == OWN_MISTAKES):
        text = "📖 Переглянути" if scope.section == OWN_MISTAKES else "📖 Правила"
        actions.append(_button(text, f"tq:k:{scope.id}:0"))
    if actions:
        rows.append(actions)
    parent = Scope(scope.section, scope.path[:-1]) if scope.path else Scope(HOME[scope.section])
    rows.append([_button("⬅️ Назад", f"tq:o:{parent.id}")])
    lines = [f"{SECTIONS[scope.section][0]} <b>{esc_line(_name(scope))}</b>"]
    if pool:
        done, total = progress(pool, stats)
        lines += ["", f"{bar(score(pool, stats))} засвоєно {done}/{total}"]
    if inner:
        lines += ["", "Оберіть тему або тренуйте все разом."]
    elif scope.section == GRAMMAR and rules:
        lines += ["", *(f"• {esc_line(rule.title)}{_count(rule)}" for rule in rules[:8])]
        if len(rules) > 8:
            lines.append(f"…і ще {len(rules) - 8}")
        if any(rule.parts for rule in rules) and not any(item.key in stats for item in pool):
            lines += ["", "Почніть з «📖 Правила», потім «▶️ Тренувати»."]
    await _show(update, "\n".join(lines), markup=InlineKeyboardMarkup(rows), edit=True)


def _exercises_word(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return "вправа"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "вправи"
    return "вправ"


def _count(rule: RuleItem) -> str:
    return f" · {rule.exercises} {_exercises_word(rule.exercises)}" if rule.exercises else ""


def section_pages(rule: RuleItem) -> list[str]:
    """A grammar section's rule as pages of HTML: its parts in order, as many
    as fit about one phone screen; a long part goes on several pages."""
    blocks = []
    for heading, text in rule.parts:
        for number, piece in enumerate(grammar.split_text(text, PAGE_PIECE)):
            head = f"🔹 <b>{esc_line(heading)}</b>" if heading else ""
            if head and number:
                head += " (далі)"
            blocks.append("\n".join(line for line in (head, esc(piece)) if line))
    pages: list[str] = []
    current = ""
    for block in blocks:
        if current and len(current) + 2 + len(block) > PAGE_SIZE:
            pages.append(current)
            current = block
        else:
            current = f"{current}\n\n{block}" if current else block
    if current:
        pages.append(current)
    title = f"📘 <b>{esc_line(rule.title)}</b>"
    return [f"{title}\n\n{page}" for page in pages]


def rule_pages(rules: list[RuleItem]) -> list[str]:
    """Pages to read: a section's rule in parts; other rules a few to a page."""
    pages: list[str] = []
    group: list[RuleItem] = []

    def flush() -> None:
        current: list[str] = []
        for text in (piece for rule in group for piece in _rule_pieces(rule)):
            size = sum(len(other) + 2 for other in current) + len(text)
            if current and (len(current) == RULES_PER_PAGE or size > PAGE_SIZE):
                pages.append("\n\n".join(current))
                current = []
            current.append(text)
        if current:
            pages.append("\n\n".join(current))
        group.clear()

    for rule in rules:
        if rule.parts:
            flush()
            pages += section_pages(rule)
        else:
            group.append(rule)
    flush()
    return pages


def _rule_pieces(rule: RuleItem) -> list[str]:
    """One card, or several pieces of a card too long for one message."""
    if len(rule.full) <= PAGE_PIECE:
        return [format_rule(rule)]
    title = f"<b>{esc_line(rule.title)}</b>"
    return [f"{title}\n{esc(piece)}" for piece in grammar.split_text(rule.full, PAGE_PIECE)]


def format_rule(rule: RuleItem) -> str:
    lines = [f"<b>{esc_line(rule.title)}</b>"]
    if rule.full:
        return "\n".join([*lines, esc(rule.full)])
    if rule.body:
        lines.append(esc(rule.body))
    if rule.right:
        lines += [f"❌ {esc_line(rule.wrong)}", f"✅ {esc_line(rule.right)}"]
    return "\n".join(lines)


async def read_rules(
    update: Update, context: ContextTypes.DEFAULT_TYPE, scope: Scope, found: Shelf, page: int
) -> None:
    """📖 The rules of a topic (or the user's mistakes): a grammar section's
    rule part by part, other rules a few per page."""
    pages = rule_pages([rule for rule in found.rules if scope.has(rule)])
    if not pages:
        await _show(update, _GONE, edit=True)
        return
    last = len(pages) - 1
    page = min(max(page, 0), last)
    head = f"📖 <b>{esc_line(_name(scope))}</b>" + (f" · {page + 1}/{last + 1}" if last else "")
    rows = []
    turn = []
    if page > 0:
        turn.append(_button("◀️", f"tq:k:{scope.id}:{page - 1}"))
    if page < last:
        turn.append(_button("▶️", f"tq:k:{scope.id}:{page + 1}"))
    if turn:
        rows.append(turn)
    if any(scope.has(item) for item in found.items):
        rows.append([_button("🎯 Тренувати", f"tq:p:{scope.id}")])
    rows.append([_button("⬅️ Назад", f"tq:o:{scope.id}")])
    track(update, context, "topics", detail="rules")
    await _show(update, f"{head}\n\n{pages[page]}", markup=InlineKeyboardMarkup(rows), edit=True)


# ------------------------------------------------------------------ session


async def start_session(
    update: Update, context: ContextTypes.DEFAULT_TYPE, scope: Scope, *, edit: bool = False
) -> None:
    found = await shelf(update, context)
    items = found.items
    svc = services(context)
    uid = user_id(update)
    pool = [item for item in items if scope.has(item)]
    if not pool:
        empty = _DECK_FAILED if found.failed else _GONE if items else _WELCOME
        await _show(update, empty, edit=edit)
        return
    stats = svc.quiz_progress.stats(uid)
    last_day = svc.activity.last_day(uid)
    returning = is_returning(last_day, _today(svc))
    first_time = last_day is None and not stats
    size = SHORT_SESSION if returning or first_time else SESSION_SIZE
    rng = make_rng()
    # A round: every item of the topic once, no repeats, then a new round
    # that starts with the ones missed.
    key = scope.round
    keys = {item.key for item in pool}
    asked = svc.quiz_rounds.asked(uid, key) & keys
    left = [item for item in pool if item.key not in asked]
    if not left:
        svc.quiz_rounds.reset(uid, key)
        asked, left = set(), pool
    chosen = pick_session(left, stats, size, rng, easy_first=2 if returning else 1)
    questions = [q for q in (make_question(item, items, rng) for item in chosen) if q is not None]
    if not questions:
        await _show(update, "У цій темі поки замало слів для вікторини. Оберіть іншу: /topics", edit=edit)
        return
    session = {
        "id": secrets.token_hex(3),
        "scope": scope,
        "round": key,
        "questions": questions,
        "i": 0,
        "right": 0,
        "open": True,
    }
    context.user_data[SESSION] = session
    context.user_data[LAST] = scope
    track(update, context, "quiz", detail="returning" if returning else "start")
    intro = None
    if returning:
        intro = "👋 З поверненням! Короткий підхід, почнемо з того, що ви вже знаєте."
    elif first_time:
        intro = f"Перший раз, тож підхід короткий. Питань: {len(questions)}. Поїхали!"
    if intro and edit:
        await _show(update, intro, edit=True)
    elif intro:
        await update.effective_message.reply_text(intro)
    elif edit:
        await _show(update, f"🎯 {esc_line(_name(scope))}", edit=True)
    await _ask(update, session)


def _keyboard(session: dict, index: int) -> InlineKeyboardMarkup:
    question = session["questions"][index]
    buttons = [
        InlineKeyboardButton(label, callback_data=f"tq:a:{session['id']}:{index}:{option}")
        for option, label in enumerate(question.buttons)
    ]
    if all(len(label) <= 1 for label in question.buttons):
        return InlineKeyboardMarkup([buttons])
    return InlineKeyboardMarkup([buttons[i : i + 2] for i in range(0, len(buttons), 2)])


def _header(session: dict, index: int) -> str:
    return f"🎯 <b>{esc_line(_name(session['scope']))}</b> · {index + 1}/{len(session['questions'])}"


async def _ask(update: Update, session: dict) -> None:
    index = session["i"]
    question = session["questions"][index]
    await reply_html(
        update.effective_message,
        f"{_header(session, index)}\n\n{question.prompt}",
        reply_markup=_keyboard(session, index),
    )


async def _answer(
    update: Update, context: ContextTypes.DEFAULT_TYPE, sid: str, index: int, option: int
) -> None:
    query = update.callback_query
    session = context.user_data.get(SESSION)
    if (
        not isinstance(session, dict)
        or session.get("id") != sid
        or session.get("i") != index
        or not session.get("open")
    ):
        await query.answer(_CLOSED)
        return
    session["open"] = False  # claimed before any await: a double tap cannot count twice
    question = session["questions"][index]
    ok = question.right(option)  # two right forms (учневі, учню): either counts
    svc = services(context)
    uid = user_id(update)
    svc.quiz_progress.record(uid, question.key, ok)
    svc.quiz_rounds.add(uid, session["round"], question.key)
    svc.practice.record(uid, ok)
    if question.card_id:
        svc.cards.touch(uid, question.card_id)
    first_today = mark_practice(svc, uid)
    if ok:
        session["right"] += 1
    track(update, context, "quiz", detail="good" if ok else "again", ok=ok)
    await query.answer("✅ Так!" if ok else "❌ Не зовсім")
    if ok:
        verdict = f"✅ <b>Так!</b> {question.answer}"
    else:
        chosen = question.options[option] if 0 <= option < len(question.options) else ""
        verdict = f"❌ Ви обрали: {esc_line(chosen)}\nПравильно: {question.answer}"
    text = f"{_header(session, index)}\n\n{question.prompt}\n\n{verdict}"
    if question.explanation:
        text += f"\n<i>{question.explanation}</i>"
    await _show(update, text, edit=True)
    session["i"] = index + 1
    session["first_today"] = session.get("first_today", False) or first_today
    if session["i"] < len(session["questions"]):
        session["open"] = True
        await _ask(update, session)
        return
    await _finish(update, context, session)


async def _finish(update: Update, context: ContextTypes.DEFAULT_TYPE, session: dict) -> None:
    context.user_data.pop(SESSION, None)
    svc = services(context)
    uid = user_id(update)
    total = len(session["questions"])
    scope = session["scope"]
    found = await shelf(update, context)
    pool = [item for item in found.items if scope.has(item)]
    keys = {item.key for item in pool}
    passed = len(svc.quiz_rounds.asked(uid, session["round"]) & keys)
    round_over = bool(pool) and passed >= len(pool)
    if round_over:
        whole = f" Усі {len(pool)} — у цьому колі." if len(pool) > 1 else ""
        lines = [
            "🎉 <b>Тему пройдено!</b>",
            "",
            f"Вірно: {session['right']} з {total}.{whole}",
            "Наступне коло почнеться з "
            + ("вправ" if scope.section == GRAMMAR else "слів")
            + ", де були помилки.",
        ]
    else:
        lines = ["✅ <b>Готово</b>", "", f"Вірно: {session['right']} з {total}."]
        if pool:
            lines.append(f"Пройдено: {passed} з {len(pool)}. Далі — нові, без повторів.")
    if pool:
        stats = svc.quiz_progress.stats(uid)
        done, count = progress(pool, stats)
        lines.append(f"{esc_line(_name(scope))} {bar(score(pool, stats))} засвоєно {done}/{count}")
    today = _today(svc)
    status = week_status(svc.activity.days(uid, today - timedelta(days=HISTORY_DAYS)), today)
    lines += ["", esc_line(format_week(status))]
    if session.get("first_today") and status.done == status.goal:
        lines.append("🎉 Тижневу ціль виконано!")
    track(update, context, "quiz", detail="done")
    home = HOME.get(scope.section)  # None: everything mixed
    other = (
        _button(f"{SECTIONS[home][0]} Інша тема", f"tq:m:{Scope(home).id}")
        if home
        else _button("📚 Інша тема", "tq:m")
    )
    rows = [[_button("🔁 Ще коло" if round_over else "▶️ Далі", "tq:r"), other]]
    if scope.section == GRAMMAR and scope.path:
        rows.append([_button("📖 Правила", f"tq:k:{scope.id}:0")])
    await reply_html(update.effective_message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(rows))


# ---------------------------------------------------------------- callbacks


async def start_new(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """From a reminder: the newest lesson topic, or everything mixed."""
    svc = services(context)
    cache = deck_cache(svc)
    scope = Scope()
    if cache is not None and await can_use(update, context):
        try:
            fresh = recent_topics(await cache.cards() or [], _today(svc))
            items = [item for item in await cache.items() if fresh and item.topic == fresh[0]]
        except DeckError:
            items = []
        if items:
            words = [item for item in items if item.section == WORDS]
            scope = Scope((words or items)[0].section, (words or items)[0].path)
    await start_session(update, context, scope)


async def on_topics_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """tq:a answer · tq:o open · tq:p practise · tq:k rules · tq:r next ·
    tq:m[:<section>] menu in a new message · tq:h menu in place · tq:new from a reminder."""
    query = update.callback_query
    if query is None:
        return
    if not is_private(update):
        await query.answer()
        return
    parts = (query.data or "").split(":")
    action = parts[1] if len(parts) > 1 else ""
    if action == "a" and len(parts) == 5:
        try:
            index, option = int(parts[3]), int(parts[4])
        except ValueError:
            await query.answer()
            return
        await _answer(update, context, parts[2], index, option)
        return
    await query.answer()
    if action == "new":
        await start_new(update, context)
        return
    if parts[1:] == ["t", "all"]:  # a menu sent by an older version
        await start_session(update, context, Scope(), edit=True)
        return
    if action == "r" and isinstance(context.user_data.get(LAST), Scope):
        await start_session(update, context, context.user_data[LAST])
        return
    if action == "m" and len(parts) == 3:
        name = next((name for name in OWN if Scope(name).id == parts[2]), WORDS)
        await show_section(update, context, name)
        return
    if action in {"o", "p", "k"} and len(parts) >= 3:
        found = await shelf(update, context)
        scope = found.find(parts[2])
        if scope is None:  # the topic is gone or renamed
            await show_menu(update, context, edit=True)
        elif action == "o":
            await open_scope(update, context, scope, found)
        elif action == "p":
            await start_session(update, context, scope, edit=True)
        else:
            page = int(parts[3]) if len(parts) == 4 and parts[3].isdigit() else 0
            await read_rules(update, context, scope, found, page)
        return
    # "tq:m", "tq:r" forgotten after a restart: a new message. "tq:h" and the
    # buttons of menus sent by older versions: the menu in place.
    await show_menu(update, context, edit=action not in {"m", "r"})


# ------------------------------------------------------------- class chat


async def cmd_quiz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/quiz [#тема]. Private chat: the topic menu. Class chat: one anonymous quiz poll."""
    if is_private(update):
        await cmd_topics(update, context)
        return
    svc = services(context)
    message = update.effective_message
    chat = update.effective_chat
    if not svc.settings.drip_chat_id or str(getattr(chat, "id", "")) != svc.settings.drip_chat_id:
        await message.reply_text("🎯 Вікторина з уроків працює лише в чаті класу.")
        return
    if not has_real_user(update) or not svc.rate_limiter.allow(user_id(update)):
        return
    cache = deck_cache(svc)
    if cache is None:
        await message.reply_text(_NO_DECK)
        return
    try:
        items = await cache.items()
    except DeckError:
        await message.reply_text(_DECK_FAILED)
        return
    tag = topic_name(command_text(update).split()[0].lstrip("#").lower()) if command_text(update) else None
    if tag and not any(has_topic(item, tag) for item in items):
        await message.reply_text(f"Теми #{tag} у колоді немає.")
        return
    poll = make_poll(items, make_rng(), tag)
    if poll is None:
        await message.reply_text(_EMPTY_DECK)
        return
    username = getattr(getattr(context, "bot", None), "username", None)
    markup = None
    if username:
        markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🎯 Ще питання в боті", url=f"https://t.me/{username}?start=topics")]]
        )
    await context.bot.send_poll(
        chat_id=chat.id,
        question=poll.question,
        options=list(poll.options),
        type=PollType.QUIZ,
        correct_option_id=poll.correct,
        is_anonymous=True,
        explanation=poll.explanation or None,
        reply_markup=markup,
    )
    track(update, context, "quiz", detail="group")
