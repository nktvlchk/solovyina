"""/compare: the same examples through the present model and the new one (admins only)."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from telegram import InlineKeyboardMarkup, InputFile, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot.handlers.admin import is_admin
from bot.handlers.util import button, reply_html, services, user_id
from bot.services import compare

logger = logging.getLogger(__name__)

RUNNING = "compare_running"  # in bot_data
STEP_SECONDS = 20  # between updates of the counter


def make_provider(svc, variant: compare.Variant, score: compare.Score):
    from bot.providers.anthropic import AnthropicProvider

    return AnthropicProvider(
        svc.settings.anthropic_api_key,
        variant.model,
        lesson_model=variant.model,
        count=score.count,
        effort=variant.effort,
    )


async def cmd_compare(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(context, user_id(update)):
        await update.effective_message.reply_text("Ця команда доступна лише адміністратору.")
        return
    svc = services(context)
    if not svc.settings.anthropic_api_key:
        await update.effective_message.reply_text("🔒 Немає ключа мовної моделі.")
        return
    total = sum(compare.size(variant) for variant in compare.variants(svc.settings.llm_lesson_model))
    await reply_html(
        update.effective_message,
        "⚖️ <b>Порівняння моделей</b>\n\n"
        "Проганяю ті самі приклади через Haiku 4.5 і Haiku 5.5: речення з помилкою, речення без помилок, "
        "фрази для перекладу й рідкісні слова. Відповіді відомі заздалегідь, рахує програма.\n\n"
        f"Це {total} запитів, приблизно пів долара й до 15 хвилин. Ботом тим часом можна користуватися.",
        reply_markup=InlineKeyboardMarkup([[button("▶️ Почати", "cmp:go")]]),
    )


async def on_compare_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not is_admin(context, user_id(update)):
        await query.answer()
        return
    data = context.application.bot_data
    if data.get(RUNNING):
        await query.answer("Порівняння вже йде.")
        return
    await query.answer()
    data[RUNNING] = True
    try:
        await _run(update, context)
    finally:
        data.pop(RUNNING, None)


async def _run(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    svc, message = services(context), update.effective_message
    chosen = compare.variants(svc.settings.llm_lesson_model)
    total, done = sum(map(compare.size, chosen)), [0]
    status = await message.reply_text(f"⏳ 0 з {total}")

    def tick() -> None:
        done[0] += 1

    async def show() -> None:
        while True:
            await asyncio.sleep(STEP_SECONDS)
            with contextlib.suppress(TelegramError):
                await status.edit_text(f"⏳ {done[0]} з {total}")

    counter = asyncio.create_task(show())
    try:
        scores = [compare.Score(variant) for variant in chosen]
        await asyncio.gather(
            *(
                compare.run(score.variant, make_provider(svc, score.variant, score), score, tick)
                for score in scores
            )
        )
    finally:
        counter.cancel()
    with contextlib.suppress(TelegramError):
        await status.delete()
    for score in scores:
        svc.metrics.incr(f"tokens.in:compare:{score.variant.model}", score.tokens_in)
        svc.metrics.incr(f"tokens.out:compare:{score.variant.model}", score.tokens_out)
    text = compare.summary(scores)
    logger.info("comparison done: %s", " | ".join(text.split("\n")[2:]))  # numbers only
    await reply_html(message, text)
    await message.reply_document(
        document=InputFile(compare.details(scores).encode(), filename="porivniannia.md"),
        caption="Приклади, де відповідь не така, як очікували.",
    )
