"""🎓 Іспит B2: everything for the telc B2 exam on one page (/exam).

Reading, listening, writing and speaking are open to everyone (speaking needs a key for
speech recognition). The words come from the class
deck, so only those who may see the deck get that button.
"""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from bot.handlers.speaking import available
from bot.handlers.topics import counted_button, shelf
from bot.handlers.util import reply_html, services, track, user_id
from bot.services.topics import WORDS, Item, Scope

# Topics of «Слова» that help with the writing and speaking parts.
WORD_TOPICS = ("сполучні_слова", "діловий_лист", "робота", "екологія", "суспільство")

READING = "📰 <b>Читання</b> — тексти й запитання у форматі іспиту."
WRITING = "✉️ <b>Письмо</b> — завдання у форматі іспиту й оцінка вашого тексту за його критеріями."
SPEAKING = "🎙 <b>Говоріння</b> — тема, ваше голосове, розшифровка й оцінка."
LISTENING = "🎧 <b>Аудіювання</b> — новини й інтерв'ю у форматі іспиту, а ще подкасти за темами."
VOCABULARY = "📚 <b>Слова для іспиту</b> — зв'язки, діловий лист, робота, екологія, суспільство."
WORDS_PAGE = (
    "📚 <b>Слова для іспиту</b>\n\n"
    "Зв'язки й діловий лист знадобляться в письмі, решта — у пості та розмові. "
    "Ці самі теми є і в «📚 Слова», прогрес спільний."
)


def _button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data)


def word_scopes(items: list[Item]) -> list[Scope]:
    scopes = [Scope(WORDS, (name,)) for name in WORD_TOPICS]
    return [scope for scope in scopes if any(scope.has(item) for item in items)]


async def show_exam(update: Update, context: ContextTypes.DEFAULT_TYPE, *, edit: bool = False) -> None:
    track(update, context, "exam")
    lines = ["🎓 <b>Іспит B2</b>", "", "Підготовка до telc Ukrainisch B2.", ""]
    rows = [[_button("📰 Читання", "rd:m")], [_button("🎧 Аудіювання", "hr:m")]]
    lines += [READING, LISTENING]
    if services(context).correction.enabled:
        lines.append(WRITING)
        rows.append([_button("✉️ Письмо", "lt:m")])
    if available(services(context)):
        lines.append(SPEAKING)
        rows.append([_button("🎙 Говоріння", "sp:m")])
    if word_scopes((await shelf(update, context)).items):
        lines.append(VOCABULARY)
        rows.append([_button("📚 Слова для іспиту", "ex:w")])
    await _send(update, "\n".join(lines), InlineKeyboardMarkup(rows), edit)


async def _send(update: Update, text: str, markup: InlineKeyboardMarkup, edit: bool) -> None:
    if edit:
        await update.callback_query.edit_message_text(text, parse_mode="HTML", reply_markup=markup)
    else:
        await reply_html(update.effective_message, text, reply_markup=markup)


async def cmd_exam(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await show_exam(update, context)


async def on_exam_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """ex:m the page in place · ex:w its word topics."""
    query = update.callback_query
    await query.answer()
    if query.data == "ex:w":
        items = (await shelf(update, context)).items
        scopes = word_scopes(items)
        if scopes:
            stats = services(context).quiz_progress.stats(user_id(update))
            rows = [[counted_button(scope, items, stats)] for scope in scopes]
            rows.append([_button("⬅️ Назад", "ex:m")])
            await _send(update, WORDS_PAGE, InlineKeyboardMarkup(rows), True)
            return
    await show_exam(update, context, edit=True)
