from __future__ import annotations

import asyncio
import contextlib
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot import __version__
from bot.handlers.modes import modes_keyboard
from bot.handlers.speaking import available
from bot.handlers.util import reply_html, services, track, user_id
from bot.providers.base import ProviderError
from bot.storage.backup import KEEP_DAYS, forget_user
from bot.storage.database import Database
from bot.storage.repositories import AnalyticsRepository, PrivacyRepository

logger = logging.getLogger(__name__)

PROJECT_URL = "https://github.com/nktvlchk/solovyina"


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    svc = services(context)
    track(update, context, "start")
    if list(getattr(context, "args", None) or [])[:1] == ["topics"]:
        # t.me/<bot>?start=topics from a quiz in the class chat: straight to the topics.
        from bot.handlers.topics import show_menu

        await show_menu(update, context)
        return
    speaking = available(svc)
    text = (
        "👋 <b>Солов'їна</b> — помічник для переходу на українську\n\n"
        "💬 <b>Просто напишіть</b> слово чи фразу — перекладу між українською та російською.\n\n"
        "📚 <b>Слова</b> і 🧠 <b>Граматика</b> — тренування: теми з уроків, ваші слова й помилки. "
        "Відповідь одним дотиком.\n"
        f"🎓 <b>Іспит B2</b> — читання, аудіювання, письмо {'й говоріння ' if speaking else ''}з оцінкою.\n"
    )
    if svc.correction.enabled:
        text += "✍️ <b>Перевір мене</b> — перевірю ваш український текст і поясню 1–3 головні помилки.\n"
    text += (
        "📖 <b>Поясни слово</b> — значення, наголос і приклад українською.\n"
        "📌 <b>Запам'ятати</b> — слово чи фраза потрапить у «Мої слова».\n"
        "🖼 Фото — прочитаю напис і коротко поясню слова.\n\n"
        "Усе інше: /help. Що бот зберігає: /privacy.\n"
        "Бот не замінює викладача чи професійного перекладача."
    )
    await reply_html(update.effective_message, text, reply_markup=modes_keyboard())


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    svc = services(context)
    max_len = svc.settings.max_input_length
    text = (
        "📖 <b>Як користуватися</b>\n\n"
        "• Просто напишіть фразу російською або українською — перекладу в інший бік. "
        "Мову визначає Claude, перекладає природно.\n"
        "• Звичайне повідомлення з одним словом — переклад із локального словника і Wiktionary.\n"
        "• «Поясни слово» або /explain — визначення слова чи короткого вислову "
        "українською, а не переклад російською.\n"
        "• «📌 Запам'ятати» під відповіддю, на клавіатурі або /remember — слово потрапить у «Мої слова».\n"
        "• Фото в особистому чаті — прочитаю, що на ньому, і коротко поясню українські слова. "
        "Зображення не зберігається.\n"
        "• Якщо Claude недоступний — Google Translate або MyMemory.\n"
        "• Під відповіддю завжди вказано фактичне джерело.\n"
        "• 🔊 — озвучка лише за натисканням кнопки (Google TTS).\n"
        "• 🐞 Помилка — якщо відповідь неправильна: натисніть і, якщо хочете, "
        "напишіть, що саме не так (або «Скасувати»).\n\n"
        "Мову визначаю автоматично лише як підказку. Якщо не впевнений — запитаю. "
        "Напрям можна закріпити: /direction.\n\n"
        "📚 <b>Слова</b> (/words) і 🧠 <b>Граматика</b> (/grammar) — головне тренування. "
        "Питання йдуть по колу без повторів, відповідь одним дотиком, пояснення одразу після неї.\n"
        "• 📌 «Мої слова» — усе, що ви попросили запам'ятати. Вони в «Словах».\n"
        "• 🗂 «Мої помилки» — виправлення, які ви підтвердили кнопкою «✅ Це помилка». Вони в «Граматиці».\n"
        "• Теми з уроків відкриті для всіх. У граматиці можна відкрити окрему тему "
        "чи відмінок, почитати правило й потренувати його.\n"
        "🎓 <b>Іспит B2</b> (/exam) — читання, аудіювання, подкасти за темами, письмо, "
        f"{'говоріння, ' if available(svc) else ''}"
        "а ще слова.\n"
        "🗂 <b>/mistakes</b> — останні підтверджені помилки списком.\n"
        "📈 <b>/progress</b> — вірні відповіді за 7 днів і найчастіші типи помилок.\n"
        "🗓 <b>Тижнева ціль</b> — три дні з тренуванням на тиждень. "
        "Серія — скільки тижнів поспіль ціль виконана; пропуск одного тижня "
        "серію не обнулить.\n"
        "🔔 <b>/remind</b> — нагадування раз на день у вибрану годину; після кількох "
        "пропущених поспіль бот сам ставить їх на паузу.\n\n"
    )
    if svc.correction.enabled:
        text += (
            "✍️ <b>/check</b> текст — перевірка українського тексту. Під кожним "
            "виправленням є кнопки «✅ Це помилка», «❌ Тут немає помилки», "
            "«✍️ Лише стиль» — ваша оцінка допомагає міряти якість.\n"
            "🎓 <b>/letter</b> — письмо для іспиту B2: офіційний лист, пост із думкою або коротке "
            "повідомлення. Даю завдання, а потім оцінюю текст за критеріями іспиту.\n"
        )
        if available(svc):
            text += (
                "🎙 <b>/speak</b> — говоріння для іспиту B2: робота, власна думка або досвід. "
                "Даю тему, ви надсилаєте голосове, я показую розшифровку, оцінку й виправлення.\n"
            )
        text += "\n"
    else:
        text += "✍️ Перевірка тексту зараз вимкнена (немає ключа мовної моделі).\n\n"
    text += f"Максимальна довжина повідомлення: {max_len} символів.\n/about — джерела та ліцензії."
    await reply_html(update.effective_message, text)


async def cmd_privacy(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    svc = services(context)
    raw = "так (STORE_RAW_TEXT=true)" if svc.settings.store_raw_text else "ні"
    speaking = available(svc)
    text = (
        "🔒 <b>Приватність</b>\n\n"
        "<b>Що обробляється:</b> текст, який ви надсилаєте, фото в особистому чаті, "
        f"{'голосові в «Говорінні», ' if speaking else ''}"
        "повідомлення викладача з класового чату, якщо це увімкнено, "
        "і ваш числовий Telegram ID.\n\n"
        "<b>Кому передається текст:</b>\n"
        "• Wiktionary (ru.wiktionary.org) — окреме слово;\n"
        "• Anthropic — переклад, якщо слова немає в словнику, "
        f"/check, /letter{' і розшифровка голосового з /speak' if speaking else ''}, "
        "словникові пояснення, природні формулювання, "
        "фото, яке ви надсилаєте для розбору, "
        "і матеріал уроку, з якого збираються картки "
        "(лише якщо функцію увімкнено);\n"
        + (
            "• ElevenLabs — голосове, яке ви надсилаєте в «Говорінні», щоб отримати текст. "
            "Щойно текст готовий, бот видаляє розшифровку в ElevenLabs;\n"
            if speaking
            else ""
        )
        + "• Google Translate і MyMemory (translated.net) — запасний переклад;\n"
        "• Google TTS — лише коли ви натискаєте 🔊.\n\n"
        "<b>Що зберігається:</b>\n"
        "• вибраний напрям перекладу;\n"
        f"• для /check і /letter{', а також /speak' if speaking else ''} — лише виправлені фрагменти "
        "(було / стало / пояснення) "
        "і ваша оцінка кнопками;\n"
        "• «Мої слова» і «Мої помилки»: слово або фрагмент помилки та відповідь;\n"
        "• результати тренувань: лише «вірно» чи «ні» і код питання (не саме слово);\n"
        "• дні, коли ви тренувалися (для тижневої цілі), і години нагадувань, якщо ви їх увімкнули;\n"
        "• якщо ви натиснули «🐞 Помилка» під відповіддю — ваш запит, відповідь бота "
        "і ваш коментар, щоб розібрати помилку (для фото — лише відповідь, без зображення"
        f"{'; для голосового — початок розшифровки, без запису' if speaking else ''});\n"
        "• журнал перекладів: лише власні переклади адміністратора, якщо він сам його ввімкнув, "
        f"{svc.journal.KEEP_DAYS} днів. Перекладів інших людей у ньому немає;\n"
        f"• номер завдання, яке ви обрали в «Письмі»{' чи «Говорінні»' if speaking else ''}, "
        "щоб воно не загубилося після оновлення бота; не довше доби;\n"
        "• номери карток останньої партії в колоді уроків, без тексту уроку;\n"
        f"• повний текст повідомлення: {raw};\n"
        "• журнал дій для покращення бота: яка функція, джерело, час відповіді, оцінки — "
        "під псевдонімом, без вашого Telegram ID і без текстів повідомлень;\n"
        "• агреговані лічильники;\n"
        "• щоденна копія всіх цих даних на тому самому сервері"
        f"{' і в закритому сховищі того ж хостингу (Railway)' if svc.offsite else ''}, {KEEP_DAYS} днів "
        "(/delete_my_data стирає ваші дані і з копій).\n\n"
        "<b>Що НЕ зберігається:</b> ім'я, username, історія повідомлень, "
        f"фото і підписи до них{', голосові' if speaking else ''}.\n\n"
        f"<b>Строк зберігання:</b> {svc.settings.retention_days} днів, потім автоматичне видалення. "
        "Слова, які ви тренуєте, лишаються, доки ви ними користуєтесь. "
        "Результати тренувань видаляються разом із рештою даних.\n"
        "<b>Видалити все зараз:</b> /delete_my_data"
    )
    await reply_html(update.effective_message, text)


async def cmd_about(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    speech = "• ElevenLabs — розпізнавання голосових у «Говорінні»\n" if available(services(context)) else ""
    text = (
        f"ℹ️ <b>Солов'їна</b> (v{__version__})\n\n"
        "Telegram-помічник для російськомовних, які переходять на українську: "
        "писати природніше, розуміти свої помилки й запам'ятовувати виправлення.\n\n"
        "<b>Джерела даних:</b>\n"
        "• Apertium rus-ukr — GPL-2.0, github.com/apertium/apertium-rus-ukr\n"
        "• Wiktionary — CC BY-SA 4.0\n"
        "• ukrainian-word-stress (MIT), за «Словниками України» УМІФ НАН України — наголоси\n"
        "• Google Translate, MyMemory — запасний переклад\n"
        "• Anthropic Claude — перевірка тексту та пояснення слів (може помилятися)\n"
        f"{speech}\n"
        f"Код: {PROJECT_URL} (GPL-2.0-or-later)\n"
        "Це навчальний інструмент, а не заміна викладачу чи перекладачу."
    )
    await reply_html(update.effective_message, text)


async def cmd_delete_my_data(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🗑 Так, видалити", callback_data="del:yes"),
                InlineKeyboardButton("Скасувати", callback_data="del:no"),
            ]
        ]
    )
    await reply_html(
        update.effective_message,
        "Видалити всі збережені дані про вас (налаштування, виправлення, оцінки, слова, "
        "картки, результати тренувань, нагадування, звіти про помилки)? "
        "Це незворотно.",
        reply_markup=keyboard,
    )


def _delete_from_copy(copy: Database, uid: int) -> None:
    PrivacyRepository(copy).delete_user(uid)
    AnalyticsRepository(copy).delete_user(uid)


async def _delete_from_copies(svc, query, uid: int) -> bool:
    """False if the copies in the bucket could not be reached."""

    def delete(copy: Database) -> None:
        _delete_from_copy(copy, uid)

    if svc.offsite:  # up to a week of files to fetch and send back
        with contextlib.suppress(TelegramError):
            await query.edit_message_text("⏳ Видаляю, зокрема з резервних копій…")
    async with svc.backup_lock:
        await asyncio.to_thread(forget_user, svc.db.path, delete)
        if svc.offsite:
            try:
                await svc.offsite.forget_user(delete)
            except (ProviderError, OSError) as exc:
                logger.warning("a user is not deleted from the copies in the bucket: %s", type(exc).__name__)
                return False
    return True


async def on_delete_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    if query.data != "del:yes":
        await query.edit_message_text("Скасовано. Нічого не видалено.")
        return
    svc = services(context)
    uid = user_id(update)
    counts = svc.privacy.delete_user(uid)
    if svc.analytics is not None:
        counts["events"] = svc.analytics.delete_user(uid)
    context.user_data.clear()
    total = sum(counts.values())
    if not await _delete_from_copies(svc, query, uid):
        await query.edit_message_text(
            f"⚠️ Видалено записів: {total}. Але до резервних копій у сховищі зараз не дістатися. "
            f"Спробуйте /delete_my_data ще раз трохи згодом. Якщо ні — за {KEEP_DAYS} днів "
            "ці копії видаляться самі."
        )
        return
    await query.edit_message_text(
        f"✅ Видалено записів: {total}. Агреговані лічильники не містять ваших даних."
    )
