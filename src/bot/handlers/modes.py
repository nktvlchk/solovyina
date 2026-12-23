"""Learner modes on a persistent reply keyboard.

* Теми          — practice by topic: own words and mistakes, class lessons
* Перевір мене  — check Ukrainian text, explain 1–3 important mistakes
* Поясни слово  — meaning, stress, example, audio
* Запам'ятати   — the next message goes to «Мої слова»

A plain message is translated, so there is no button for it. A mode applies
to the NEXT message only, so the default behavior is never "stuck" in a mode.
"""

from __future__ import annotations

import time

from telegram import InlineKeyboardMarkup, ReplyKeyboardMarkup, Update
from telegram.ext import ContextTypes

from bot.formatting import esc, esc_line
from bot.handlers.util import command_text, is_private, reply_html, services, track, user_id
from bot.services.translation import ExplanationUnavailable

CHECK, EXPLAIN, TOPICS, REMEMBER = ("check", "explain", "topics", "remember")
MODE_KEY = "mode"

BUTTONS = {
    "📚 Теми": TOPICS,
    "✍️ Перевір мене": CHECK,
    "📖 Поясни слово": EXPLAIN,
    "📌 Запам'ятати": REMEMBER,
}
# Telegram keeps an old keyboard on the phone until the bot sends a new one,
# so these still arrive as text. Without this they would be translated.
OLD_BUTTONS = frozenset({"💬 Як сказати?", "🗂 Мої помилки", "🃏 Повторити", "🎯 Тренування"})

MENU_CHANGED = (
    "🧹 Меню стало простішим.\n\n"
    "• Повторення, тренування і ваші помилки тепер у «📚 Теми».\n"
    "• «Як сказати?» більше не потрібна: просто напишіть фразу — перекладу природною українською."
)

PROMPTS = {
    CHECK: "✍️ Надішліть текст українською — перевірю й поясню до трьох головних помилок.\n"
    "Готуєтеся до іспиту B2? Дам завдання й оціню лист за критеріями іспиту.",
    EXPLAIN: "📖 Надішліть слово або короткий вислів — поясню значення українською.",
    REMEMBER: "📌 Надішліть слово або фразу — перекладу і додам у «Мої слова».",
}


def modes_keyboard() -> ReplyKeyboardMarkup:
    labels = list(BUTTONS)
    rows = [labels[i : i + 2] for i in range(0, len(labels), 2)]
    return ReplyKeyboardMarkup(rows, resize_keyboard=True, is_persistent=True)


async def select_mode(update: Update, context: ContextTypes.DEFAULT_TYPE, mode: str) -> None:
    if mode == TOPICS:
        from bot.handlers.topics import show_menu

        await show_menu(update, context)
        return
    if mode == CHECK and not services(context).correction.enabled:
        await update.effective_message.reply_text("🔒 Перевірка тексту зараз вимкнена.")
        return
    context.user_data[MODE_KEY] = mode
    markup = None
    if mode == CHECK:
        from bot.handlers.letters import open_button

        markup = InlineKeyboardMarkup([[open_button()]])
    await update.effective_message.reply_text(PROMPTS[mode], reply_markup=markup)


async def cmd_moved(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/review, /practice and the buttons of the old keyboard: the new
    keyboard, then the topics."""
    from bot.handlers.topics import show_menu

    await update.effective_message.reply_text(MENU_CHANGED, reply_markup=modes_keyboard())
    await show_menu(update, context)


async def on_moved_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Buttons under cards sent before /review and /practice were removed."""
    await update.callback_query.answer("Цю вправу перенесено в «Теми»: /topics")


async def cmd_mistakes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await show_mistakes(update, context)


async def cmd_explain(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = command_text(update)
    reply_to = update.effective_message.reply_to_message
    if not text and reply_to is not None:
        text = (reply_to.text or reply_to.caption or "").strip()
    if not text and not is_private(update):
        await update.effective_message.reply_text(
            "📖 Напишіть слово або короткий вислів після команди: /explain ласий на гроші\n"
            "Або відповідайте командою /explain на повідомлення."
        )
        return
    if not text:
        await select_mode(update, context, EXPLAIN)
        return
    await run_explain(update, context, text)


async def run_explain(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
    from bot.handlers.remember import attach_actions
    from bot.handlers.translation import guard
    from bot.services.review import ASK_MEAN

    if len(text) > 120 or len(text.split()) > 8:
        await update.effective_message.reply_text(
            "📖 Надішліть одне слово або короткий вислів (до 8 слів). "
            "Довший текст просто надішліть без цієї кнопки — перекладу."
        )
        return
    if not await guard(update, context, text):
        return
    svc = services(context)
    started = time.monotonic()
    try:
        async with svc.concurrency():
            result = await svc.translation.explain_word(text, user_id(update))
    except ExplanationUnavailable as exc:
        messages = {
            "disabled": "🔒 Словникове пояснення зараз вимкнене: не налаштовано мовну модель.",
            "budget": "⏳ Денний ліміт пояснень вичерпано. Спробуйте завтра.",
            "parse": "😔 Не вдалося скласти надійне словникове пояснення. Спробуйте ще раз.",
            "provider": "😔 Сервіс пояснень зараз недоступний. Спробуйте пізніше.",
        }
        track(update, context, "explain", ok=False, chars=len(text), detail="unavailable")
        await update.effective_message.reply_text(messages.get(exc.reason, messages["provider"]))
        return
    elapsed = int((time.monotonic() - started) * 1000)
    svc.metrics.incr("requests.explain", elapsed)
    track(
        update,
        context,
        "explain",
        source="llm",
        ok=True,
        latency_ms=elapsed,
        chars=len(text),
    )
    heading = f"📖 <b>{esc_line(result.word)}</b>"
    if result.part_of_speech:
        heading += f" · <i>{esc_line(result.part_of_speech)}</i>"
    lines = [heading]
    if result.stress:
        lines.append(f"Наголос: <b>{esc_line(result.stress)}</b>")
    lines.append("")
    lines.extend(f"{index}. {esc(definition)}" for index, definition in enumerate(result.definitions, 1))
    lines += ["", f"💬 <i>{esc_line(result.example)}</i>"]
    if result.synonyms:
        lines.append(f"🔹 Синоніми: {esc(', '.join(result.synonyms))}")
    lines += ["", "<i>Пояснення: мовна модель (може помилятися)</i>"]
    from bot.handlers.bugs import report_button

    definition = "; ".join(result.definitions)
    markup = attach_actions(
        svc,
        tts_text=result.word,
        ask=ASK_MEAN,
        front=result.word,
        back=definition,
        note=result.example,
        report=report_button(svc, update, "explain", text, "llm"),
    )
    await reply_html(update.effective_message, "\n".join(lines), reply_markup=markup)


async def show_mistakes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    svc = services(context)
    items = svc.corrections.confirmed_for_user(user_id(update), limit=10)
    track(update, context, "mistakes")
    if not items:
        await reply_html(
            update.effective_message,
            "🗂 Тут з'являться помилки, які ви підтвердили кнопкою «✅ Це помилка» після перевірки тексту.",
        )
        return
    lines = ["🗂 <b>Мої помилки</b> (останні підтверджені):", ""]
    for i, c in enumerate(items, 1):
        lines.append(f"{i}. <s>{esc_line(c.original)}</s> → <b>{esc_line(c.replacement)}</b>")
        lines.append(f"   <i>{esc_line(c.explanation)}</i>")
    lines += ["", "🎯 Потренувати: /topics → «🗂 Мої помилки»"]
    await reply_html(update.effective_message, "\n".join(lines))


async def dispatch(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> bool:
    """Handle a mode button or a pending mode."""
    from bot.handlers.bugs import clear_pending, take_comment

    if text in BUTTONS or text in OLD_BUTTONS:
        context.user_data.pop(MODE_KEY, None)
        context.user_data.pop("await_check", None)
        clear_pending(context)
        if text in OLD_BUTTONS:
            await cmd_moved(update, context)
        else:
            await select_mode(update, context, BUTTONS[text])
        return True
    # Right after "🐞 Помилка" the next message is the comment (it was the
    # last thing the user asked for, so it wins over a pending mode).
    if await take_comment(update, context, text):
        return True
    mode = context.user_data.pop(MODE_KEY, None)
    if context.user_data.pop("await_check", False):
        mode = CHECK
    if mode == CHECK:
        from bot.handlers.correction import run_check

        await run_check(update, context, text)
        return True
    if mode == EXPLAIN:
        await run_explain(update, context, text)
        return True
    if mode == REMEMBER:
        from bot.handlers.remember import run_remember

        await run_remember(update, context, text)
        return True
    # A writing task waits for a text of a fitting length; shorter messages are
    # words looked up on the way, and go on to the translation.
    from bot.handlers.letters import take_letter

    return await take_letter(update, context, text)
