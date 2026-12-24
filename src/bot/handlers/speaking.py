"""🎙 Говоріння B2: a topic, a voice message, a review of the transcript (/speak).

The voice message goes to ElevenLabs, which returns the text; the provider asks
it to delete the transcript at once. The recording is never written to disk or
to the database, and a voice message nobody asked for is not sent anywhere.

The chosen topic and the end of the preparation are kept in the database: after
an update of the bot the topic still waits and the timer still rings.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot.formatting import esc, esc_line
from bot.handlers.correction import TYPE_LABELS, UNAVAILABLE_MESSAGES
from bot.handlers.util import has_real_user, reply_html, services, track, user_id
from bot.models.correction import Severity
from bot.services.correction import CheckUnavailable
from bot.services.speaking import (
    MAX_SECONDS,
    MIN_SECONDS,
    PARTS,
    TASKS,
    Part,
    Speech,
    SpeechReview,
    SpeechUnavailable,
    Task,
    next_task,
)
from bot.services.stress import Stress

logger = logging.getLogger(__name__)

make_rng = random.Random
KIND = "speaking"  # of the waiting task
BUSY_KEY = "speaking_busy"
TIMERS = "speaking_timers"  # in bot_data: user id -> the running preparation timer
BELL_GRACE_SECONDS = 600  # a bell missed while the bot was down still rings, if not too late
MAX_BYTES = 10_000_000
QUOTE_CHARS = 3500  # of one message with a transcript
LETTERS = {"A": "А", "B": "Б"}  # of the two topics, as the user sees them

WHERE = (
    "🔒 Запис розпізнає сервіс ElevenLabs. Щойно текст готовий, бот видаляє розшифровку звідти. "
    "Сам бот запису не зберігає."
)
WHERE_SHORT = "🔒 Запис піде в ElevenLabs лише для розпізнавання."
MENU = (
    "🎙 <b>Говоріння B2</b>\n\n"
    "Дам тему у форматі іспиту telc. Ви відповідаєте голосовим, а я показую розшифровку, "
    "оцінюю її за критеріями іспиту й виправляю помилки.\n\n"
    "На іспиті всі три частини разом тривають близько 15 хвилин, говорять у мікрофон, без співрозмовника.\n\n"
    f"{WHERE}"
)
LEGEND = (
    "A — майже в усьому добре, B — здебільшого так, C — здебільшого ні, D — зовсім ні. "
    "Оцінює мовна модель за розшифровкою. "
    "Вона може помилятися, а програма розпізнавання інколи сама виправляє мовця. "
    "На іспиті оцінюють люди."
)
STRESSED = (
    "<i>Прочитайте вголос, наголоси вже стоять. Вони зі словника: де можливі два або слова там немає, "
    "позначки не буде.</i>\n"
)
OFF = "🎙 Голосові зараз не розпізнаю. Напишіть, будь ласка, текстом."
NO_TASK = "🎙 Голосові розпізнаю лише в «Говорінні»: спершу оберіть тему."
NOT_YOURS = "🎙 Це переслане голосове. Надішліть, будь ласка, власне."
BUSY = "⏳ Ще слухаю попередній запис. Зачекайте, будь ласка."
TOO_SHORT = "Запис закороткий ({seconds} с). Говоріть приблизно {minutes} хв, тема чекає."
TOO_LONG = f"Запис задовгий. Можна до {MAX_SECONDS // 60} хвилин: на іспиті говорять 2–3."
FAILED = {
    "budget": "⏳ Денний ліміт розпізнавання вичерпано. Спробуйте завтра.",
    "provider": "😔 Не вдалося розпізнати запис. Перезаписувати не треба, натисніть кнопку.",
    "empty": "Майже не чути слів. Запишіть, будь ласка, ще раз ближче до мікрофона.",
    "download": "Не вдалося завантажити голосове. Перезаписувати не треба, натисніть кнопку.",
}


def _button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data)


def _minutes(count: int) -> str:
    return f"{count} хвилини" if count in (2, 3, 4) else f"{count} хвилин"


def available(svc) -> bool:
    return svc.speaking.enabled and svc.correction.enabled


def menu_keyboard() -> InlineKeyboardMarkup:
    icons = {"1": "💼", "2": "📣", "3": "🧭"}
    rows = [
        [_button(f"{icons[part.id]} {part.title} · {_minutes(part.minutes)}", f"sp:p:{part.id}")]
        for part in PARTS.values()
    ]
    return InlineKeyboardMarkup([*rows, [_button("⬅️ Назад", "ex:m")]])


def format_task(task: Task) -> str:
    part = task.part
    lines = [
        f"🎙 <b>{esc_line(part.title)}</b> · приблизно {_minutes(part.minutes)}",
        "",
        esc(part.instruction),
    ]
    if len(task.topics) > 1:
        lines += [
            "",
            *(
                f"<b>Тема {letter}.</b> {esc(topic)}"
                for letter, topic in zip(LETTERS.values(), task.topics, strict=False)
            ),
        ]
    else:
        lines += ["", f"<b>{esc(task.topics[0])}</b>"]
    lines += ["", f"💡 {esc(part.hint)}"]
    if part.preparation:
        lines.append(f"⏱ На іспиті є {_minutes(part.preparation)} на підготовку.")
    lines += ["", "<i>Натисніть на мікрофон біля поля вводу й запишіть одне голосове.</i>", "", WHERE_SHORT]
    return "\n".join(lines)


def task_keyboard(task: Task) -> InlineKeyboardMarkup:
    part = task.part
    rows = []
    if part.preparation:
        rows.append([_button(f"⏱ Почати підготовку · {_minutes(part.preparation)}", f"sp:t:{task.id}")])
    rows.append([_button("🔁 Інша тема", f"sp:p:{part.id}:{task.id}")])
    rows.append([_button("⬅️ Назад", "sp:m")])
    return InlineKeyboardMarkup(rows)


# ------------------------------------------------------- the task and the timer


def _wait_for(
    update: Update, context: ContextTypes.DEFAULT_TYPE, task: Task, bell_at: int | None = None
) -> None:
    _stop_timer(context, user_id(update))
    services(context).waiting.put(user_id(update), KIND, task.id, bell_at)


def waiting_task(svc, uid: int) -> Task | None:
    return TASKS.get(svc.waiting.get(uid, KIND))


def _timers(app) -> dict[int, asyncio.Task]:
    return app.bot_data.setdefault(TIMERS, {})


def _stop_timer(context: ContextTypes.DEFAULT_TYPE, uid: int) -> None:
    timer = _timers(context.application).pop(uid, None)
    if timer is not None:
        timer.cancel()
    services(context).waiting.drop_bell(uid)


async def _call_to_speak(app, bot, task: Task, uid: int, seconds: float) -> None:
    await asyncio.sleep(seconds)
    _timers(app).pop(uid, None)
    svc = app.bot_data["services"]
    svc.waiting.drop_bell(uid)
    if waiting_task(svc, uid) is task:
        with contextlib.suppress(TelegramError):
            await bot.send_message(  # a private chat has the id of the user
                uid, f"🔔 Час! Записуйте голосове, говоріть приблизно {_minutes(task.part.minutes)}."
            )


def resume_timers(app) -> None:
    """After a restart: ring when the time comes, or at once if it has just passed."""
    waiting, now = app.bot_data["services"].waiting, time.time()
    for uid, task_id, bell_at in waiting.bells():
        task = TASKS.get(task_id)
        if task is None or now - bell_at > BELL_GRACE_SECONDS:
            waiting.drop_bell(uid)
            continue
        ring = _call_to_speak(app, app.bot, task, uid, max(0.0, bell_at - now))
        _timers(app)[uid] = asyncio.create_task(ring)


async def cmd_speak(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not available(services(context)):
        await update.effective_message.reply_text("🔒 Говоріння зараз вимкнене.")
        return
    await reply_html(update.effective_message, MENU, reply_markup=menu_keyboard())


async def on_speaking_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """sp:m menu · sp:p:<part>[:<seen>] a topic · sp:t:<task> the timer ·
    sp:a:<task> the same again · sp:n menu below · sp:r:<key> try the recording again."""
    query = update.callback_query
    action, _, rest = query.data.partition(":")[2].partition(":")
    if not available(services(context)):
        await query.answer("Говоріння зараз вимкнене.")
        return
    if action == "r":
        await _again(update, context, rest)
        return
    await query.answer()
    if action == "p":
        part_id, _, seen = rest.partition(":")
        if part_id in PARTS:
            task = next_task(part_id, make_rng(), seen)
            _wait_for(update, context, task)
            await query.edit_message_text(
                format_task(task), parse_mode="HTML", reply_markup=task_keyboard(task)
            )
        return
    if action == "t" and rest in TASKS:
        task, uid = TASKS[rest], user_id(update)
        seconds = task.part.preparation * 60
        _wait_for(update, context, task, bell_at=int(time.time()) + seconds)
        _timers(context.application)[uid] = asyncio.create_task(
            _call_to_speak(context.application, context.bot, task, uid, seconds)
        )
        await update.effective_message.reply_text(
            f"⏱ Час пішов: {_minutes(task.part.preparation)}. Нагадаю, коли починати. "
            "Готові раніше? Записуйте голосове."
        )
        return
    if action == "a" and rest in TASKS:
        _wait_for(update, context, TASKS[rest])
        await reply_html(
            update.effective_message, format_task(TASKS[rest]), reply_markup=task_keyboard(TASKS[rest])
        )
        return
    if action == "n":  # under a review: the review stays, the menu comes below it
        await reply_html(update.effective_message, MENU, reply_markup=menu_keyboard())
        return
    _stop_timer(context, user_id(update))
    services(context).waiting.clear(user_id(update), KIND)
    await query.edit_message_text(MENU, parse_mode="HTML", reply_markup=menu_keyboard())


# -------------------------------------------------------------- the recording


def _forwarded_from_someone(message, uid: int) -> bool:
    """Another person's voice must not be sent to a third party on a whim."""
    origin = getattr(message, "forward_origin", None)
    sender = getattr(origin, "sender_user", None)
    return origin is not None and (sender is None or sender.id != uid)


async def on_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    voice = getattr(message, "voice", None) if message is not None else None
    if voice is None or not has_real_user(update):
        return
    svc = services(context)
    if not available(svc):
        await message.reply_text(OFF)
        return
    task = waiting_task(svc, user_id(update))
    if task is None:
        await message.reply_text(
            NO_TASK, reply_markup=InlineKeyboardMarkup([[_button("🎙 Обрати тему", "sp:n")]])
        )
        return
    if _forwarded_from_someone(message, user_id(update)):
        await message.reply_text(NOT_YOURS)
        return
    seconds = _seconds(voice.duration)
    if seconds < MIN_SECONDS:
        await message.reply_text(TOO_SHORT.format(seconds=seconds, minutes=task.part.minutes))
        return
    if seconds > MAX_SECONDS or (voice.file_size or 0) > MAX_BYTES:
        await message.reply_text(TOO_LONG)
        return
    _stop_timer(context, user_id(update))
    await run_speech(update, context, {"task": task.id, "seconds": seconds, "file": voice.file_id})


def _seconds(duration) -> int:
    """PTB returns a number or a timedelta, depending on its settings."""
    return int(duration.total_seconds() if hasattr(duration, "total_seconds") else duration)


async def _again(update: Update, context: ContextTypes.DEFAULT_TYPE, key: str) -> None:
    query = update.callback_query
    raw = services(context).text_cache.get(key)
    if raw is None:
        await query.answer("Ця кнопка вже не діє. Надішліть голосове ще раз.")
        return
    if context.user_data.get(BUSY_KEY):
        await query.answer("Ще слухаю.")
        return
    await query.answer()
    await run_speech(update, context, json.loads(raw))


async def run_speech(update: Update, context: ContextTypes.DEFAULT_TYPE, job: dict) -> None:
    """`job`: the task, the length, the Telegram file and, on a second try after
    the recording was read, the transcript itself."""
    from bot.handlers.translation import guard

    message = update.effective_message
    if context.user_data.get(BUSY_KEY):
        await message.reply_text(BUSY)
        return
    if not await guard(update, context, ""):
        return
    context.user_data[BUSY_KEY] = True
    try:
        await _run(update, context, job)
    finally:
        context.user_data.pop(BUSY_KEY, None)


async def _run(update: Update, context: ContextTypes.DEFAULT_TYPE, job: dict) -> None:
    svc, uid = services(context), user_id(update)
    message, task = update.effective_message, TASKS[job["task"]]
    if not svc.correction.has_room(uid):  # before the recording is sent and paid for
        track(update, context, "speaking", ok=False, detail="budget")
        await message.reply_text(UNAVAILABLE_MESSAGES["budget"])
        return
    status = await message.reply_text("⏳ Слухаю… Це може тривати до двох хвилин.")
    started = time.monotonic()

    async def fail(text: str, reason: str, retry: bool) -> None:
        track(
            update,
            context,
            "speaking",
            ok=False,
            detail="budget" if reason == "budget" else "unavailable",
        )
        markup = None
        if retry:
            key = svc.text_cache.put(json.dumps(job, ensure_ascii=False))
            markup = InlineKeyboardMarkup([[_button("🔁 Спробувати ще раз", f"sp:r:{key}")]])
        await status.edit_text(text, reply_markup=markup)

    if "text" in job:
        speech = Speech.of(job["text"], job["seconds"], job["pauses"])
    else:
        try:
            tg_file = await context.bot.get_file(job["file"])
            audio = bytes(await tg_file.download_as_bytearray())
        except TelegramError as exc:
            logger.warning("voice download failed: %s", type(exc).__name__)
            await fail(FAILED["download"], "download", retry=True)
            return
        try:
            async with svc.concurrency():
                speech = await svc.speaking.listen(uid, audio, job["seconds"])
        except SpeechUnavailable as exc:
            await fail(FAILED.get(exc.reason, OFF), exc.reason, retry=exc.reason == "provider")
            return
        for chunk in _transcript(speech.heard):
            await reply_html(message, chunk)
        await status.delete()
        status = await message.reply_text("⏳ Оцінюю…")
        job = {**job, "text": speech.heard, "pauses": speech.pauses}

    try:
        async with svc.concurrency():
            review = await svc.correction.review_speech(uid, task, speech)
    except CheckUnavailable as exc:
        text = UNAVAILABLE_MESSAGES.get(exc.reason, UNAVAILABLE_MESSAGES["provider"])
        await fail(f"{text}\n\nРозшифровка вже є, перезаписувати не треба.", exc.reason, retry=True)
        return
    if waiting_task(svc, uid) is task:
        svc.waiting.clear(uid, KIND)
    elapsed = int((time.monotonic() - started) * 1000)
    svc.metrics.incr("requests.speaking", elapsed)
    fixes = review.check.corrections
    track(
        update,
        context,
        "speaking",
        ok=True,
        latency_ms=elapsed,
        chars=len(speech.text),
        detail="has_errors" if fixes else "no_errors",
    )
    await status.delete()
    await reply_html(message, format_review(task, speech, review))
    *before, last = format_fixes(review, svc.stress)
    for text in before:
        await reply_html(message, text)
    await reply_html(message, last, reply_markup=_review_keyboard(update, svc, task, speech, review))


def _review_keyboard(update: Update, svc, task: Task, speech: Speech, review: SpeechReview):
    from bot.handlers.bugs import report_button

    rows = []
    errors = [fix.id for fix in review.check.corrections if fix.severity is Severity.ERROR]
    if errors:
        key = svc.text_cache.put(json.dumps(errors))
        rows.append([_button(f"🗂 Додати в «Мої помилки» · {len(errors)}", f"lt:s:{key}")])
    rows.append([_button("🔁 Ще раз", f"sp:a:{task.id}"), _button("🎙 Нова тема", "sp:n")])
    report = report_button(svc, update, "speaking", speech.text, "llm")
    if report is not None:
        rows.append([report])
    return InlineKeyboardMarkup(rows)


# ------------------------------------------------------------------- the texts


def _quotes(text: str) -> list[str]:
    """Folded quotes, each short enough for one message: a tag must not be cut."""
    chunks, current = [], ""
    for word in esc(text).split():
        if current and len(current) + len(word) + 1 > QUOTE_CHARS:
            chunks.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    return [f"<blockquote expandable>{chunk}</blockquote>" for chunk in [*chunks, current]]


def _transcript(text: str) -> list[str]:
    first, *rest = _quotes(text)
    return [f"📝 <b>Що я почув</b>\n{first}", *rest]


def _clock(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def _length_line(part: Part, speech: Speech) -> str:
    enough = "✅" if speech.seconds >= part.minutes * 60 * 0.75 else "⚠️"
    line = f"{enough} {_clock(speech.seconds)}, на іспиті приблизно {part.minutes}:00"
    line += f"\nСлів: {speech.words}, темп: {speech.pace} за хвилину"
    if speech.pauses:
        line += f", довгих пауз: {speech.pauses}"
    return line + (f"\n«Е-е» та «м-м»: {speech.fillers}" if speech.fillers else "")


def format_review(task: Task, speech: Speech, review: SpeechReview) -> str:
    part = task.part
    topic = f" · тема {LETTERS[review.topic]}" if review.topic else ""
    lines = [f"🎙 <b>{esc_line(part.title)}</b>{topic}", _length_line(part, speech)]
    for number, (name, mark) in enumerate(
        (("Завдання", review.task), ("Мовні засоби", review.expression), ("Правильність", review.accuracy)), 1
    ):
        lines += ["", f"<b>{number}. {name}: {mark.grade}</b>"]
        if mark.comment:
            lines.append(esc_line(mark.comment))
    lines += ["", "<b>4. Вимова та інтонація</b>", "Не оцінюю: читаю лише розшифровку."]
    if review.advice:
        best = {review.task.grade, review.expression.grade, review.accuracy.grade} == {"A"}
        lines += ["", f"<b>{'Що ще можна покращити' if best else 'Що підніме оцінку'}</b>"]
        lines += [f"{index}. {esc_line(line)}" for index, line in enumerate(review.advice, 1)]
    lines += ["", f"<i>{LEGEND}</i>"]
    return "\n".join(lines)


def _to_read_aloud(title: str, text: str, stress: Stress) -> list[str]:
    first, *rest = _quotes(stress.mark(text))
    return [f"✍️ <b>{title}</b>\n{STRESSED if stress.enabled else ''}{first}", *rest]


def format_fixes(review: SpeechReview, stress: Stress) -> list[str]:
    fixes, text = review.check.corrections, review.check.corrected_text
    if not fixes:
        found = "✅ <b>Помилок не знайдено.</b>"
        return [*_to_read_aloud("Ваш текст", text, stress), found] if stress.enabled else [found]
    lines = ["<b>Головні виправлення</b>"]
    for index, fix in enumerate(fixes, 1):
        kind = TYPE_LABELS.get(fix.type.value, fix.type.value)
        if fix.severity is Severity.SUGGESTION:
            kind = f"порада, {kind}"
        lines += [
            f"{index}. <s>{esc_line(fix.original)}</s> → <b>{esc_line(fix.replacement)}</b> · <i>{kind}</i>",
            esc_line(fix.explanation),
        ]
    return [*_to_read_aloud("Як це звучало б без помилок", text, stress), "\n".join(lines)]
