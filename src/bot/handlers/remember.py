"""📌 Запам'ятати: save a word or a phrase to the personal deck.

The deck is practised in 📚 Теми («Мої слова»). Also the row of buttons under
an answer: 🔊 · 📌 · 🐞.
"""

from __future__ import annotations

import json

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from bot.formatting import esc_line
from bot.handlers.util import reply_html, services, track, user_id
from bot.language import Direction
from bot.services.dictionary import normalize
from bot.services.review import ASK_MEAN, ASK_SAY
from bot.services.translation import TranslationUnavailable

REMEMBER_TOAST = {
    "saved": "📌 Додано в «Мої слова»",
    "updated": "📌 Оновив у «Моїх словах»",
    "exists": "📌 Вже є в «Моїх словах»",
    "rejected": "Не додаю: немає що запам'ятовувати",
}


def _pair_ok(front: str, back: str) -> bool:
    front_key, back_key = normalize(front), normalize(back)
    return bool(front_key and back_key and front_key != back_key)


def sides_from_pair(
    original: str,
    translation: str,
    direction: Direction,
    note: str = "",
) -> tuple[str, str, str, str] | None:
    """(ask, front, back, note). Front is what the learner should recall from."""
    if direction is Direction.AUTO or not _pair_ok(original, translation):
        return None
    ask = ASK_SAY if direction is Direction.RU_UK else ASK_MEAN
    return ask, original.strip(), translation.strip(), note.strip()


def sides_from_lookup(lookup) -> tuple[str, str, str, str] | None:
    back = ""
    if lookup.entries:
        targets: list[str] = []
        for entry in lookup.entries[:4]:
            target = entry.ru if lookup.direction is Direction.UK_RU else entry.uk
            if target and target not in targets:
                targets.append(target)
        back = "; ".join(targets)
    elif lookup.result is not None:
        back = lookup.result.text
    note = f"форма слова «{lookup.matched_form}»" if lookup.matched_form else ""
    return sides_from_pair(lookup.query, back, lookup.direction, note)


def _remember_button(svc, ask: str, front: str, back: str, note: str) -> InlineKeyboardButton | None:
    if ask not in (ASK_SAY, ASK_MEAN) or not _pair_ok(front, back):
        return None
    payload = json.dumps({"a": ask, "f": front, "b": back, "n": note}, ensure_ascii=False)
    key = svc.text_cache.put(payload)
    return InlineKeyboardButton("📌 Запам'ятати", callback_data=f"mem:{key}")


def attach_actions(
    svc,
    *,
    tts_text: str | None,
    ask: str = "",
    front: str = "",
    back: str = "",
    note: str = "",
    report: InlineKeyboardButton | None = None,
) -> InlineKeyboardMarkup | None:
    """🔊 and 📌 on one row. 🔊 stays first: existing buttons keep their place.
    🐞 Помилка, if given, goes on its own row below."""
    row: list[InlineKeyboardButton] = []
    if tts_text and 0 < len(tts_text) <= svc.settings.max_tts_length:
        row.append(InlineKeyboardButton("🔊 Озвучити", callback_data=f"tts:{svc.text_cache.put(tts_text)}"))
    remember = _remember_button(svc, ask, front, back, note)
    if remember is not None:
        row.append(remember)
    rows = [row] if row else []
    if report is not None:
        rows.append([report])
    return InlineKeyboardMarkup(rows) if rows else None


async def cmd_remember(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    from bot.handlers.modes import REMEMBER, select_mode
    from bot.handlers.util import command_text

    text = command_text(update)
    if not text:
        await select_mode(update, context, REMEMBER)
        return
    await run_remember(update, context, text)


async def run_remember(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
    from bot.handlers.translation import LAST_DIRECTION_KEY, _resolve_direction, guard

    if not await guard(update, context, text):
        return
    svc = services(context)
    uid = user_id(update)
    direction, _detected = _resolve_direction(svc, uid, text)
    if direction is Direction.AUTO:
        direction = context.user_data.get(LAST_DIRECTION_KEY, Direction.RU_UK)
        if direction is Direction.AUTO:
            direction = Direction.RU_UK
    message = update.effective_message
    try:
        async with svc.concurrency():
            if len(text.split()) == 1:
                lookup = await svc.translation.translate_word(text, direction, uid)
                sides = sides_from_lookup(lookup)
            else:
                result = await svc.translation.translate_phrase(text, direction, uid)
                sides = sides_from_pair(text, result.text, direction)
    except TranslationUnavailable:
        await reply_html(message, "😔 Не вдалося перекласти, тож не додав. Спробуйте пізніше.")
        return
    if sides is None:
        await reply_html(
            message,
            "Не бачу окремого перекладу, тому не додаю. Натисніть «📌 Запам'ятати» під готовою відповіддю.",
        )
        return
    ask, front, back, note = sides
    status = svc.cards.save_word(uid, ask, front, back, note)
    if status in REMEMBER_TOAST and status != "rejected":
        track(update, context, "remember", detail=status)
    if status == "saved":
        svc.metrics.incr("requests.remember")
    if status == "rejected":
        await reply_html(message, f"{REMEMBER_TOAST['rejected']}.")
        return
    await reply_html(
        message,
        f"<b>{REMEMBER_TOAST[status]}</b>\n\n<b>{esc_line(front)}</b> → <b>{esc_line(back)}</b>\n\n"
        "Потренувати: /topics",
    )


def _parse_payload(raw: str) -> tuple[str, str, str, str] | None:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    ask, front, back, note = data.get("a"), data.get("f"), data.get("b"), data.get("n") or ""
    if ask not in (ASK_SAY, ASK_MEAN) or not isinstance(front, str) or not isinstance(back, str):
        return None
    if not isinstance(note, str):
        return None
    return ask, front, back, note


async def on_remember_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None or not query.data:
        return
    raw = services(context).text_cache.get(query.data[4:])
    parsed = _parse_payload(raw) if raw else None
    if parsed is None:
        await query.answer("Кнопка застаріла. Надішліть слово ще раз.")
        return
    ask, front, back, note = parsed
    status = services(context).cards.save_word(user_id(update), ask, front, back, note)
    if status in ("saved", "updated", "exists"):
        track(update, context, "remember", detail=status)
    if status == "saved":
        services(context).metrics.incr("requests.remember")
    await query.answer(REMEMBER_TOAST.get(status, REMEMBER_TOAST["rejected"]))
