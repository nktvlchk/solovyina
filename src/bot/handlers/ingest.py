"""Add lesson cards from the class chat.

Four ways in, all ending in the same private gist:

* An admin forwards a message from the class chat to the bot. A forward of
  the teacher's own message (TEACHER_IDS, when Telegram shows the sender)
  goes straight into the deck; any other forward gets a question with two
  buttons, so a text forwarded only for translation never reaches the class.
* /learn in a private chat: the text after it, or the next message.
* An admin sends a ready grammar section (#розділ, see services/grammar.py)
  as a .md or .txt file (or several, separated by lines of dashes): it is
  written word for word, without the model, and replaces the section with the
  same title and tags.
* The teacher posts in the class chat, if the bot can see that chat (group
  admin, or privacy mode off). The class chat itself gets no reply.

Nothing from the lesson is stored except the ids of the last batch. A
forward waiting for an answer is kept only in memory, for 15 minutes.
"""

from __future__ import annotations

import html
import logging
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot.handlers.admin import is_admin
from bot.handlers.util import has_real_user, reply_html, services, track, user_id
from bot.services import grammar
from bot.services.deck import DeckError
from bot.services.lesson_cards import WORDS_TAG, LessonUnavailable, looks_like_lesson, request_drafts

logger = logging.getLogger(__name__)

LEARN_KEY = "learn"
TOPIC_KEY = "learn_topic"  # (tag, time): "/learn #медицина" names the topic for a while
FORWARD_KEY = "lesson_forward"
FORWARD_TTL_SECONDS = 15 * 60
TOPIC_TTL_SECONDS = 15 * 60
_MAX_PHOTOS = 10  # pages of one forwarded album
_MAX_PHOTO_BYTES = 5_000_000  # the model's limit for one image
_SECTION_FILES = (".md", ".txt")
_MAX_SECTION_BYTES = 700_000  # ready grammar sections are plain text; a gist file holds up to 1 MB
_MAX_PDF_BYTES = 20_000_000  # Telegram lets a bot download up to 20 MB

_TELL = {
    "disabled": "🔒 Збір карток вимкнено. Потрібні ключ моделі і доступ до деки.",
    "budget": "⏳ Денний ліміт вичерпано. Деку не змінював.",
    "parse": (
        "😔 Не вдалося зібрати надійні картки. Деку не змінював. "
        "Якщо роздатка велика, надішліть її частинами, по кілька сторінок."
    ),
    "provider": "😔 Сервіс зараз недоступний. Деку не змінював.",
    "deck": "😔 Деку зараз не вдалося оновити. Спробуйте ще раз.",
    "nothing": "Тут немає окремого слова чи правила. Деку не змінював.",
    "known": "Це вже є в деці. Нічого не додавав.",
    "download": "Не вдалося завантажити файл. Деку не змінював.",
    "big": "Файл завеликий (PDF — до 20 МБ, фото — до 5 МБ). Деку не змінював.",
    "words": (
        "Не можу прочитати список слів. Деку не змінював. Кожен список: «📚 Назва», "
        "рядки «1. слово — пояснення», останній рядок «#слова #тема». Між списками рядок «---»."
    ),
    "section": (
        "Це не схоже на готовий розділ граматики. Деку не змінював. "
        "Перший рядок — «📘 Назва», останній — теги з #розділ. Зразок: docs/deck.example.md."
    ),
    "expired": "Минуло забагато часу. Перешліть повідомлення ще раз.",
}
_ASK = "📚 Це домашка? Додати в колоду уроків — картки підуть у класовий чат з завтрашнього дня."
_ASK_ALBUM = "📚 Це домашка ({count} фото)? Додати в колоду уроків?"


def _cards_word(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return "картку"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "картки"
    return "карток"


def _when(first, last) -> str:
    when = first.strftime("%d.%m")
    if last != first:
        when = f"{when}–{last.strftime('%d.%m')}"
    return when


def _ready(count: int, ids: tuple[str, ...], first, last) -> str:
    listed = ", ".join(ids)
    return (
        f"🗂 Додав {count} {_cards_word(count)}: {listed}. "
        f"Вийдуть у чат як нові: {_when(first, last)}. Скасувати останню партію: /deck_undo"
    )


def _plural(count: int, one: str, few: str, many: str) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return one
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return few
    return many


def _section_line(note) -> str:
    """📘 One grammar section of the batch: how much rule and how many exercises."""
    pieces = []
    if note.parts:
        pieces.append(f"правило з {note.parts} {_plural(note.parts, 'частини', 'частин', 'частин')}")
    exercises = note.exercises
    pieces.append(f"{exercises} {_plural(exercises, 'вправа', 'вправи', 'вправ')}")
    line = f"📘 {note.id} «{note.title}»: {', '.join(pieces)}."
    if note.dropped:
        dropped = _plural(note.dropped, "вправу", "вправи", "вправ")
        line += f" Пропустив {note.dropped} {dropped} з неповними чи суперечливими даними."
    return line


def _added(added) -> str:
    """The admin's note after a lesson batch: topic, what goes to the chat, what stays in 📚 Теми."""
    total = len(added.ids) + len(added.topic_only)
    head = f"🗂 Додав {total} {_cards_word(total)}"
    if added.topic:
        head += f" у тему #{added.topic}"
    lines = [head + "."]
    if added.ids:
        lines.append(
            f"У чат класу як нові: {', '.join(added.ids)} ({_when(added.first_day, added.last_day)})."
        )
    sections = getattr(added, "sections", ())
    lines += [_section_line(note) for note in sections]
    count = len(added.topic_only) - len(sections)
    if sections:
        lines.append("Розділи граматики — лише в «📚 Теми › Граматика», у чат не йдуть.")
    if count > 0:
        lines.append(f"Ще {count} — лише в «📚 Теми», у чат не підуть.")
    lines.append("Інша тема: /retag … #тема · Скасувати партію: /deck_undo")
    return "\n".join(lines)


async def _dm_admins(context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
    bot = getattr(context, "bot", None)
    if bot is None:
        return
    for admin_id in services(context).settings.admin_ids:
        try:
            await bot.send_message(chat_id=admin_id, text=text)
        except TelegramError as exc:
            logger.warning("deck notice failed: %s", type(exc).__name__)


async def _tell(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str, *, private: bool) -> None:
    if private and update.effective_message is not None:
        await update.effective_message.reply_text(text)
        return
    await _dm_admins(context, text)


async def _download(source, limit: int = _MAX_PHOTO_BYTES) -> bytes | None:
    size = getattr(source, "file_size", None)
    if size and size > limit:
        return None
    tg_file = await source.get_file()
    data = bytes(await tg_file.download_as_bytearray())
    if not data or len(data) > limit:
        return None
    return data


def _chosen_topic(context: ContextTypes.DEFAULT_TYPE) -> str:
    """The topic an admin named with /learn #тема in the last 15 minutes."""
    value = context.user_data.get(TOPIC_KEY) if hasattr(context, "user_data") else None
    if not isinstance(value, tuple) or time.time() - value[1] > TOPIC_TTL_SECONDS:
        return ""
    return value[0]


async def _known_topics(svc) -> list[str]:
    """Topics already in the deck, newest first, so one subject keeps one name."""
    from bot.handlers.topics import deck_cache
    from bot.services.topics import card_topics

    cache = deck_cache(svc)
    if cache is None:
        return []
    try:
        cards = await cache.cards()
    except Exception:  # a hint only: never block a lesson on it
        return []
    return card_topics(cards or [])[:40]


async def _publish(update: Update, context: ContextTypes.DEFAULT_TYPE, drafts, *, private: bool) -> None:
    svc = services(context)
    editor = svc.deck
    if editor is None:
        await _tell(update, context, _TELL["disabled"], private=private)
        return
    try:
        added = await editor.add(drafts)
    except DeckError:
        logger.info("deck update failed")
        track(update, context, "deck", ok=False, detail="error")
        await _tell(update, context, _TELL["deck"], private=private)
        return
    if added is None:
        if private:
            await _tell(update, context, _TELL["known"], private=True)
        return
    track(update, context, "deck", ok=True, detail="saved")
    if svc.topic_deck is not None:
        svc.topic_deck.forget()  # new homework shows up in 📚 Теми at once
    logger.info(
        "deck added %s cards to the chat and %s topic-only",
        len(added.ids),
        len(getattr(added, "topic_only", ())),
    )
    await _tell(update, context, _added(added), private=private)


async def _from_model(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    private: bool,
    text: str = "",
    data: bytes = b"",
    media_type: str = "",
    caption: str = "",
) -> None:
    drafts = await _drafts(
        update, context, private=private, text=text, data=data, media_type=media_type, caption=caption
    )
    if drafts:
        await _publish(update, context, drafts, private=private)


async def _drafts(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    private: bool,
    text: str = "",
    data: bytes = b"",
    media_type: str = "",
    caption: str = "",
):
    """Cards drafted from one lesson, or None after telling why there are none."""
    svc = services(context)
    if svc.deck is None:
        if private:
            await _tell(update, context, _TELL["disabled"], private=True)
        return None
    try:
        drafts = await request_drafts(
            svc.translation.llm,
            svc.translation.llm_budget,
            user_id(update),
            svc.metrics,
            text=text,
            data=data,
            media_type=media_type,
            caption=caption,
            topics=await _known_topics(svc),
            topic=_chosen_topic(context) if private else "",
        )
    except LessonUnavailable as exc:
        track(update, context, "deck", ok=False, detail="unavailable" if exc.reason != "parse" else "error")
        await _tell(update, context, _TELL.get(exc.reason, _TELL["provider"]), private=private)
        return None
    if not drafts:
        if private:
            await _tell(update, context, _TELL["nothing"], private=True)
        return None
    return drafts


async def ingest_private_text(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
    if not is_admin(context, user_id(update)):
        await update.effective_message.reply_text("Ця команда доступна лише адміністратору.")
        return
    if WORDS_TAG in grammar.last_tags(text) or grammar.is_section(text):  # by the last line of the text
        await _put_section(update, context, text)
        return
    await _from_model(update, context, private=True, text=text[:8000])


async def ingest_private_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(context, user_id(update)):
        await update.effective_message.reply_text("Ця команда доступна лише адміністратору.")
        return
    message = update.effective_message
    caption = " ".join((message.caption or "").split())[:300]
    await _learn_items(update, context, [_Item(photo=message.photo[-1], caption=caption)])


# ------------------------------------------------------------- forwards


class _Item:
    """One forwarded piece of a lesson: text, a photo or a PDF (Telegram objects, in memory only)."""

    def __init__(self, text: str = "", photo=None, document=None, caption: str = ""):
        self.text, self.photo, self.document, self.caption = text, photo, document, caption


def _caption(message) -> str:
    return " ".join((getattr(message, "caption", None) or "").split())[:300]


def _forward_item(message) -> _Item | None:
    photos = getattr(message, "photo", None)
    if photos:
        return _Item(photo=photos[-1], caption=_caption(message))
    document = getattr(message, "document", None)
    if document is not None:
        if getattr(document, "mime_type", "") != "application/pdf":
            return None
        return _Item(document=document, caption=_caption(message))
    text = (getattr(message, "text", None) or "").strip()
    return _Item(text=text[:8000]) if text else None


def forward_sender(message) -> tuple[bool, int | None]:
    """(is it a forward, the original sender's id when Telegram shows it)."""
    origin = getattr(message, "forward_origin", None)
    if origin is None:
        return False, None
    sender = getattr(origin, "sender_user", None)
    return True, getattr(sender, "id", None)


def _ask_markup(item: _Item) -> InlineKeyboardMarkup:
    other = "🔁 Перекласти" if item.text else "Ні"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📚 У деку", callback_data="lsn:add"),
                InlineKeyboardButton(other, callback_data="lsn:no"),
            ]
        ]
    )


async def on_forward(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """A message an admin forwards in a private chat. True when it was taken here.

    With the deck feature off, or from a non-admin, forwards behave as before
    (translation, photo explanation).
    """
    message = update.effective_message
    is_forward, sender_id = forward_sender(message)
    if not is_forward or not has_real_user(update) or not is_admin(context, user_id(update)):
        return False
    svc = services(context)
    if svc.deck is None:
        return False
    item = _forward_item(message)
    if item is None:
        return False
    group = getattr(message, "media_group_id", None)
    if sender_id is not None and sender_id in svc.settings.teacher_ids:
        # The teacher's own words: no question. Album pages arrive one by one
        # and each is added on its own.
        await _learn_items(update, context, [item])
        return True

    pending = context.user_data.get(FORWARD_KEY)
    fresh = isinstance(pending, dict) and time.time() - pending.get("at", 0) <= FORWARD_TTL_SECONDS
    if group and fresh and pending.get("group") == group:
        if len(pending["items"]) < _MAX_PHOTOS:
            pending["items"].append(item)
            await pending["question"].edit_text(
                _ASK_ALBUM.format(count=len(pending["items"])), reply_markup=_ask_markup(item)
            )
        return True
    question = await message.reply_text(_ASK, reply_markup=_ask_markup(item))
    context.user_data[FORWARD_KEY] = {
        "at": time.time(),
        "group": group,
        "items": [item],
        "question": question,
    }
    return True


async def on_forward_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """lsn:add puts the waiting forward into the deck; lsn:no translates it or lets it go."""
    query = update.callback_query
    await query.answer()
    if not is_admin(context, user_id(update)):
        return
    pending = context.user_data.pop(FORWARD_KEY, None)
    if not isinstance(pending, dict) or time.time() - pending.get("at", 0) > FORWARD_TTL_SECONDS:
        await query.edit_message_text(_TELL["expired"])
        return
    items = pending["items"]
    if query.data == "lsn:add":
        await query.edit_message_text("📚 Додаю в деку…")
        await _learn_items(update, context, items)
        return
    if items and items[0].text:
        await query.edit_message_text("🔁 Перекладаю.")
        from bot.handlers.translation import translate_text

        await translate_text(update, context, items[0].text)
        return
    await query.edit_message_text("Добре, не додаю.")


async def _learn_items(update: Update, context: ContextTypes.DEFAULT_TYPE, items: list[_Item]) -> None:
    """Draft every piece, then publish them as one batch, so /deck_undo removes them together."""
    collected = []
    for item in items:
        if item.text:
            drafts = await _drafts(update, context, private=True, text=item.text)
        else:
            source = item.photo if item.photo is not None else item.document
            media_type = "image/jpeg" if item.photo is not None else "application/pdf"
            limit = _MAX_PHOTO_BYTES if item.photo is not None else _MAX_PDF_BYTES
            try:
                data = await _download(source, limit)
            except TelegramError as exc:
                logger.warning("lesson file failed: %s", type(exc).__name__)
                await _tell(update, context, _TELL["download"], private=True)
                continue
            if data is None:
                await _tell(update, context, _TELL["big"], private=True)
                continue
            drafts = await _drafts(
                update, context, private=True, data=data, media_type=media_type, caption=item.caption
            )
        if drafts:
            collected.extend(drafts)
    if collected:
        await _publish(update, context, tuple(collected), private=True)


def _words_added(added: dict[str, int], known: int) -> str:
    total = sum(added.values())
    if not total:
        return "Усі ці слова вже є в деці. Нічого не змінював."
    lines = [f"🗂 Додав {total} {_plural(total, 'слово', 'слова', 'слів')}."]
    lines += [f"📚 #{topic}: +{count}" for topic, count in added.items()]
    if known:
        lines.append(f"Ще {known} уже були в деці, їх не чіпав.")
    lines += ["Слова лише в «📚 Теми › Слова», у чат не йдуть.", "Скасувати додані: /deck_undo"]
    return "\n".join(lines)


async def _put_section(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
    """Ready sections or lists of words go into the deck word for word: no model, no class chat."""
    svc = services(context)
    if svc.deck is None:
        await _tell(update, context, _TELL["disabled"], private=True)
        return
    words = WORDS_TAG in grammar.last_tags(text)
    try:
        if words:
            note = _words_added(*await svc.deck.put_words(text))
        else:
            results = await svc.deck.put_sections(text)
    except ValueError:
        await _tell(update, context, _TELL["words" if words else "section"], private=True)
        return
    except DeckError:
        track(update, context, "deck", ok=False, detail="error")
        await _tell(update, context, _TELL["deck"], private=True)
        return
    track(update, context, "deck", ok=True, detail="saved")
    if svc.topic_deck is not None:
        svc.topic_deck.forget()
    if words:
        await _tell(update, context, note, private=True)
        return
    added = [note for note, new in results if new]
    updated = [note for note, new in results if not new]
    lines = []
    for title, notes in (("🗂 Додав розділи", added), ("🗂 Оновив розділи", updated)):
        if notes:
            lines += [f"{title}: {len(notes)}.", *(_section_line(note) for note in notes)]
    lines.append("Розділи лише в «📚 Теми › Граматика», у чат не йдуть.")
    if updated:
        lines.append("В оновлених номер картки той самий, результати вправ збережено.")
    if added:
        lines.append("Скасувати додані: /deck_undo")
    for piece in grammar.split_text("\n".join(lines), 4000):  # Telegram's limit is 4096
        await _tell(update, context, piece, private=True)


async def _section_file(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """An admin's .md or .txt file is a ready grammar section. True when it was taken here."""
    document = getattr(update.effective_message, "document", None)
    name = (getattr(document, "file_name", None) or "").lower()
    if not name.endswith(_SECTION_FILES) or not has_real_user(update):
        return False
    if not is_admin(context, user_id(update)):
        return False
    context.user_data.pop(LEARN_KEY, None)
    try:
        data = await _download(document, _MAX_SECTION_BYTES)
    except TelegramError as exc:
        logger.warning("section file failed: %s", type(exc).__name__)
        data = None
    if data is None:
        await _tell(update, context, _TELL["download"], private=True)
        return True
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = ""  # reported as "not a section"
    await _put_section(update, context, text)
    return True


async def on_private_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await _section_file(update, context):
        return
    if not context.user_data.pop(LEARN_KEY, None):
        await on_forward(update, context)
        return
    message = update.effective_message
    document = getattr(message, "document", None) if message is not None else None
    if document is None or not is_admin(context, user_id(update)):
        return
    if getattr(document, "mime_type", "") != "application/pdf":
        await message.reply_text("Для конспекту надішліть PDF.")
        return
    try:
        data = await _download(document, _MAX_PDF_BYTES)
    except TelegramError as exc:
        logger.warning("lesson pdf failed: %s", type(exc).__name__)
        await message.reply_text(_TELL["download"])
        return
    if data is None:
        await message.reply_text(_TELL["big"])
        return
    caption = " ".join((getattr(message, "caption", None) or "").split())[:300]
    await _from_model(update, context, private=True, data=data, media_type="application/pdf", caption=caption)


async def cmd_learn(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    from bot.handlers.util import command_text

    if not is_admin(context, user_id(update)):
        await update.effective_message.reply_text("Ця команда доступна лише адміністратору.")
        return
    from bot.services.lesson_cards import forced_tag

    text = command_text(update)
    tag = forced_tag(text)
    if tag:
        # "/learn #медицина": this topic for everything sent or forwarded in the next 15 minutes.
        context.user_data[TOPIC_KEY] = (tag, time.time())
        text = text.split(maxsplit=1)[1].strip() if len(text.split(maxsplit=1)) > 1 else ""
    if not text:
        context.user_data[LEARN_KEY] = True
        note = f"Тема: #{tag} — для всього, що надішлете чи перешлете впродовж 15 хвилин.\n" if tag else ""
        await update.effective_message.reply_text(
            note + "Надішліть слово, список слів, правило, фото чи PDF роздатки. "
            "Звичайні повідомлення з чату в деку не йдуть."
        )
        return
    await ingest_private_text(update, context, text)


async def cmd_deck(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(context, user_id(update)):
        await update.effective_message.reply_text("Ця команда доступна лише адміністратору.")
        return
    editor = services(context).deck
    if editor is None:
        await update.effective_message.reply_text(_TELL["disabled"])
        return
    try:
        number, total, waiting, next_day, last = await editor.status()
    except DeckError:
        await update.effective_message.reply_text(_TELL["deck"])
        return
    lines = [
        f"🗂 День розсилки: {number}. У деці: {total}, з них ще не виходили по черзі: {waiting}.",
        f"Нові картки з чату почнуть виходити {next_day.strftime('%d.%m')}.",
    ]
    if last:
        lines.append("Остання партія: " + ", ".join(last) + ".")
    else:
        lines.append("Останньої партії ще немає.")
    track(update, context, "deck")
    await reply_html(update.effective_message, "\n".join(lines))


async def cmd_repeat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/repeat R14 R22 V07: put hard cards that already went out back into the
    class chat, shuffled, one a send day from tomorrow."""
    if not is_admin(context, user_id(update)):
        await update.effective_message.reply_text("Ця команда доступна лише адміністратору.")
        return
    editor = services(context).deck
    if editor is None:
        await update.effective_message.reply_text(_TELL["disabled"])
        return
    from bot.handlers.util import command_text

    ids = command_text(update).replace(",", " ").split()
    if not ids:
        await update.effective_message.reply_text(
            "Напишіть номери карток або теги, які треба повторити, наприклад: "
            "/repeat R14 R22 або /repeat #відмінки #складне. "
            "Вони підуть у чат урозбивку, по одній на день розсилки."
        )
        return
    try:
        added, missing = await editor.repeat(ids)
    except DeckError:
        await update.effective_message.reply_text(_TELL["deck"])
        return
    track(update, context, "deck", ok=added is not None, detail="saved" if added else "empty")
    lines = []
    if added is not None:
        lines.append(_ready(len(added.ids), added.ids, added.first_day, added.last_day))
        lines += [
            f"{day.strftime('%d.%m')} · {source} · {title}"
            for _new, source, title, day in sorted(getattr(editor, "last_repeat", []), key=lambda row: row[3])
        ]
    if missing:
        lines.append("Немає в деці: " + ", ".join(missing) + ".")
    await reply_html(
        update.effective_message, html.escape("\n".join(lines) or "Нічого не додав.", quote=False)
    )


async def cmd_retag(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/retag V133 V134 #свідомість #медицина: the last hashtag is the new topic;
    before it, card ids and/or hashtags (every card with that tag)."""
    if not is_admin(context, user_id(update)):
        await update.effective_message.reply_text("Ця команда доступна лише адміністратору.")
        return
    editor = services(context).deck
    if editor is None:
        await update.effective_message.reply_text(_TELL["disabled"])
        return
    from bot.handlers.util import command_text
    from bot.services.lesson_cards import forced_tag

    tokens = command_text(update).replace(",", " ").split()
    tag = forced_tag(tokens[-1]) if tokens else ""
    if not tag or len(tokens) < 2:
        await update.effective_message.reply_text(
            "Напишіть, які картки перенести і в яку тему (остання — нова тема), наприклад: "
            "/retag V133 V134 #свідомість #медицина"
        )
        return
    try:
        changed, missing = await editor.retag(tokens[:-1], tag)
    except DeckError:
        await update.effective_message.reply_text(_TELL["deck"])
        return
    svc = services(context)
    if svc.topic_deck is not None:
        svc.topic_deck.forget()
    track(update, context, "deck", ok=bool(changed), detail="updated" if changed else "empty")
    lines = []
    if changed:
        lines.append(f"🏷 Перенесено в #{tag}: {', '.join(changed)}.")
    else:
        lines.append(f"Нічого не змінилося: ці картки вже в #{tag} або їх немає.")
    if missing:
        lines.append("Немає в деці: " + ", ".join(missing) + ".")
    await update.effective_message.reply_text("\n".join(lines))


async def cmd_deck_fix_notes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/deck_fix_notes: rewrite explanations that contain the word itself."""
    if not is_admin(context, user_id(update)):
        await update.effective_message.reply_text("Ця команда доступна лише адміністратору.")
        return
    svc = services(context)
    editor = svc.deck
    llm = svc.translation.llm
    if editor is None:
        await update.effective_message.reply_text(_TELL["disabled"])
        return
    if llm is None or not hasattr(llm, "rewrite_notes"):
        await update.effective_message.reply_text(_TELL["provider"])
        return
    from bot.providers.base import ProviderError
    from bot.services.notes import parse_notes

    budget = svc.translation.llm_budget
    uid = user_id(update)

    async def rewrite(batch):
        if budget is not None and not await budget.try_consume(uid):
            return {}
        try:
            return parse_notes(await llm.rewrite_notes([(item.word, item.note) for item in batch]), batch)
        except ProviderError:
            return {}

    await update.effective_message.reply_text("✏️ Шукаю пояснення, які підказують відповідь…")
    try:
        fixed, found, examples = await editor.fix_notes(rewrite)
    except DeckError:
        await update.effective_message.reply_text(_TELL["deck"])
        return
    if svc.topic_deck is not None:
        svc.topic_deck.forget()
    track(update, context, "deck", detail="updated" if fixed else "empty", ok=bool(fixed))
    if not found:
        await update.effective_message.reply_text("Усі пояснення вже без підказок 👍")
        return
    lines = [f"✏️ Переписав {fixed} з {found} пояснень, що підказували відповідь."]
    lines += [f"• {word} — {note}" for word, note in examples]
    if fixed < found:
        lines.append(
            "Решту модель не виправила як слід — їх у вікторині просто ховаю. Можна запустити ще раз."
        )
    await update.effective_message.reply_text("\n".join(lines))


async def cmd_deck_remove(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/deck_remove V137-V140 T001-T040: delete cards from the class deck."""
    if not is_admin(context, user_id(update)):
        await update.effective_message.reply_text("Ця команда доступна лише адміністратору.")
        return
    editor = services(context).deck
    if editor is None:
        await update.effective_message.reply_text(_TELL["disabled"])
        return
    from bot.handlers.util import command_text

    tokens = command_text(update).replace(",", " ").split()
    if not tokens:
        await update.effective_message.reply_text(
            "Напишіть номери карток або діапазони, наприклад: /deck_remove V137-V140 T001-T040"
        )
        return
    try:
        removed, missing = await editor.remove(tokens)
    except DeckError:
        await update.effective_message.reply_text(_TELL["deck"])
        return
    svc = services(context)
    if svc.topic_deck is not None:
        svc.topic_deck.forget()
    track(update, context, "deck", detail="undo", ok=bool(removed))
    lines = [f"🗑 Прибрав з деки {len(removed)}: {_short_list(removed)}." if removed else "Нічого не прибрав."]
    if missing:
        lines.append(f"Немає в деці: {_short_list(missing)}.")
    await update.effective_message.reply_text("\n".join(lines))


def _short_list(ids: list[str], head: int = 12) -> str:
    if len(ids) <= head:
        return ", ".join(ids)
    return ", ".join(ids[:head]) + f" і ще {len(ids) - head}"


async def cmd_deck_undo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(context, user_id(update)):
        await update.effective_message.reply_text("Ця команда доступна лише адміністратору.")
        return
    editor = services(context).deck
    if editor is None:
        await update.effective_message.reply_text(_TELL["disabled"])
        return
    try:
        removed = await editor.undo()
    except DeckError:
        await update.effective_message.reply_text(_TELL["deck"])
        return
    track(update, context, "deck", detail="undo", ok=bool(removed))
    if not removed:
        await update.effective_message.reply_text("Немає партії, яку можна прибрати.")
        return
    await update.effective_message.reply_text("Прибрав з деки: " + ", ".join(removed) + ".")


async def on_class_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Watch the class chat. Never reply there."""
    try:
        await _class_message(update, context)
    except Exception as exc:
        logger.warning("class ingest failed: %s", type(exc).__name__)
        await _dm_admins(context, _TELL["deck"])


async def _class_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    if message is None or chat is None or not has_real_user(update):
        return
    svc = services(context)
    settings = svc.settings
    if not settings.drip_chat_id or str(chat.id) != settings.drip_chat_id:
        return
    if user_id(update) not in settings.teacher_ids or svc.deck is None:
        return

    photos = getattr(message, "photo", None)
    document = getattr(message, "document", None)
    caption = " ".join((getattr(message, "caption", None) or "").split())[:300]
    text = (getattr(message, "text", None) or "").strip()
    is_pdf = getattr(document, "mime_type", "") == "application/pdf"
    actionable = bool(photos) or is_pdf or looks_like_lesson(text)
    if not actionable:
        return
    if not svc.rate_limiter.allow(user_id(update)):
        svc.metrics.incr("rate_limited")
        track(update, context, "rate_limited")
        await _dm_admins(context, "⏳ Забагато повідомлень поспіль. Надішліть урок ще раз за хвилину.")
        return
    if photos:
        try:
            data = await _download(photos[-1])
        except TelegramError as exc:
            logger.warning("class photo failed: %s", type(exc).__name__)
            await _dm_admins(context, _TELL["download"])
            return
        if data is None:
            await _dm_admins(context, _TELL["big"])
            return
        await _from_model(update, context, private=False, data=data, media_type="image/jpeg", caption=caption)
        return
    if document is not None:
        if getattr(document, "mime_type", "") != "application/pdf":
            return
        try:
            data = await _download(document, _MAX_PDF_BYTES)
        except TelegramError as exc:
            logger.warning("class pdf failed: %s", type(exc).__name__)
            await _dm_admins(context, _TELL["download"])
            return
        if data is None:
            await _dm_admins(context, _TELL["big"])
            return
        await _from_model(
            update, context, private=False, data=data, media_type="application/pdf", caption=caption
        )
        return

    await _from_model(update, context, private=False, text=text[:8000])
