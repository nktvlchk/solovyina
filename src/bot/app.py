"""Wiring: build services and the Telegram application."""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date

from telegram import BotCommandScopeAllGroupChats
from telegram.error import TelegramError
from telegram.ext import Application, ApplicationBuilder

from bot.config import Settings
from bot.providers.base import ProviderError, make_client
from bot.providers.bucket import Bucket
from bot.providers.mymemory import MyMemoryProvider
from bot.providers.wiktionary import WiktionaryProvider
from bot.services import spending
from bot.services.correction import CorrectionService
from bot.services.dictionary import Dictionary
from bot.services.limits import ConcurrencyLimiter, LlmBudget, RateLimiter, SpeechBudget
from bot.services.recorder import Recorder
from bot.services.speaking import SpeakingService
from bot.services.stress import Stress
from bot.services.translation import TranslationService
from bot.services.tts import TtsService
from bot.storage.backup import apply_pending_restore, make_copy
from bot.storage.database import Database
from bot.storage.offsite import OffsiteCopies
from bot.storage.repositories import (
    ActivityRepository,
    AnalyticsRepository,
    BugReportsRepository,
    CardsRepository,
    CorrectionsRepository,
    DeckBatchRepository,
    MetricsRepository,
    PracticeLogRepository,
    PrivacyRepository,
    QuizProgressRepository,
    QuizRoundsRepository,
    RecordingsRepository,
    RemindersRepository,
    SavedWordsRepository,
    SettingsRepository,
    TranslationJournalRepository,
    WaitingTasksRepository,
)

logger = logging.getLogger(__name__)


class TextCache:
    """Short-lived in-memory map short_key -> text (for button payloads).
    Keeps Telegram callback_data tiny and keeps text out of the database."""

    def __init__(self, size: int = 2000):
        self._data: OrderedDict[str, str] = OrderedDict()
        self._size = size

    def put(self, text: str) -> str:
        # Random, not a counter: after a restart an old button must not
        # resolve to someone else's new text.
        key = secrets.token_urlsafe(6)
        self._data[key] = text
        if len(self._data) > self._size:
            self._data.popitem(last=False)
        return key

    def get(self, key: str) -> str | None:
        return self._data.get(key)


@dataclass
class Services:
    settings: Settings
    db: Database
    dictionary: Dictionary
    translation: TranslationService
    correction: CorrectionService
    speaking: SpeakingService
    tts: TtsService
    user_settings: SettingsRepository
    saved_words: SavedWordsRepository
    cards: CardsRepository
    corrections: CorrectionsRepository
    practice: PracticeLogRepository
    metrics: MetricsRepository
    privacy: PrivacyRepository
    rate_limiter: RateLimiter
    concurrency: ConcurrencyLimiter
    analytics: AnalyticsRepository | None = None
    bug_reports: BugReportsRepository | None = None
    journal: TranslationJournalRepository | None = None
    text_cache: TextCache = field(default_factory=TextCache)
    stress: Stress = field(default_factory=Stress.load)
    http_client: object = None
    deck: object = None
    quiz_progress: QuizProgressRepository | None = None
    quiz_rounds: QuizRoundsRepository | None = None
    activity: ActivityRepository | None = None
    reminders: RemindersRepository | None = None
    recordings: RecordingsRepository | None = None
    waiting: WaitingTasksRepository | None = None
    recorder: Recorder = field(default_factory=Recorder)
    offsite: OffsiteCopies | None = None
    # A copy that is being made must not bring back a user who is being deleted.
    backup_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    topic_deck: object = None  # DeckCache over `deck`, made on first use


def _deck_editor(settings: Settings, db: Database):
    if not settings.github_token or not settings.deck_gist_id:
        return None
    from zoneinfo import ZoneInfo

    from bot.services.deck import DeckEditor, GistDeck

    return DeckEditor(
        GistDeck(settings.github_token, settings.deck_gist_id, settings.deck_gist_file),
        DeckBatchRepository(db),
        settings.drip_start,
        ZoneInfo(settings.drip_tz),
        days=settings.drip_days,
    )


def build_services(
    settings: Settings, llm=None, wiktionary=None, mymemory=None, google=None, recognizer=None
) -> Services:
    apply_pending_restore(settings.database_path, date.today())
    db = Database(settings.database_path)
    metrics = MetricsRepository(db)
    corrections = CorrectionsRepository(db)
    dictionary = Dictionary.load(settings.dictionary_path)
    client = None
    if wiktionary is None or mymemory is None:
        client = make_client(settings.http_timeout_seconds)
    wiktionary = wiktionary or WiktionaryProvider(client)
    mymemory = mymemory or MyMemoryProvider(client)
    if google is None and settings.google_translate_api_key:
        from bot.providers.google import GoogleTranslateProvider

        client = client or make_client(settings.http_timeout_seconds)
        google = GoogleTranslateProvider(client, settings.google_translate_api_key)
    if recognizer is None and settings.elevenlabs_api_key:
        from bot.providers.elevenlabs import ElevenLabsProvider

        client = client or make_client(settings.http_timeout_seconds)
        recognizer = ElevenLabsProvider(client, settings.elevenlabs_api_key, settings.elevenlabs_model)
    offsite = None
    if settings.backup_bucket:
        client = client or make_client(settings.http_timeout_seconds)
        offsite = OffsiteCopies(
            Bucket(
                client,
                settings.backup_bucket,
                settings.backup_endpoint,
                settings.backup_region,
                settings.backup_access_key_id,
                settings.backup_secret_access_key,
            )
        )
    if llm is None and settings.llm_enabled:
        from bot.providers.anthropic import AnthropicProvider

        llm = AnthropicProvider(
            settings.anthropic_api_key,
            settings.llm_model,
            lesson_model=settings.llm_lesson_model,
            count=spending.counter(metrics),
        )
    budget = (
        LlmBudget(metrics, settings.llm_daily_limit, settings.llm_user_daily_limit)
        if llm is not None
        else None
    )
    logger.info(
        "dictionary: %d headwords; model features: %s; google translate: %s; speech: %s; "
        "copies in a bucket: %s",
        len(dictionary),
        getattr(llm, "model", "on") if llm is not None else "off (no ANTHROPIC_API_KEY)",
        "on" if google is not None else "off (no GOOGLE_TRANSLATE_API_KEY)",
        "on" if recognizer is not None else "off (no ELEVENLABS_API_KEY)",
        "on" if offsite is not None else "off",
    )
    return Services(
        settings=settings,
        db=db,
        dictionary=dictionary,
        translation=TranslationService(dictionary, wiktionary, mymemory, llm, budget, metrics, google),
        correction=CorrectionService(llm, budget, corrections, metrics, settings.store_raw_text),
        speaking=SpeakingService(
            recognizer,
            SpeechBudget(
                metrics, settings.speech_daily_minutes * 60, settings.speech_user_daily_minutes * 60
            ),
            metrics,
        ),
        tts=TtsService(settings.max_tts_length),
        user_settings=SettingsRepository(db),
        saved_words=SavedWordsRepository(db),
        cards=CardsRepository(db),
        corrections=corrections,
        practice=PracticeLogRepository(db),
        metrics=metrics,
        privacy=PrivacyRepository(db),
        rate_limiter=RateLimiter(settings.user_rate_limit_per_minute),
        concurrency=ConcurrencyLimiter(settings.max_concurrent_requests),
        http_client=client,
        analytics=AnalyticsRepository(db),
        bug_reports=BugReportsRepository(db),
        journal=TranslationJournalRepository(db),
        deck=_deck_editor(settings, db),
        quiz_progress=QuizProgressRepository(db),
        quiz_rounds=QuizRoundsRepository(db),
        activity=ActivityRepository(db),
        reminders=RemindersRepository(db),
        recordings=RecordingsRepository(db),
        waiting=WaitingTasksRepository(db),
        offsite=offsite,
    )


async def _retention_loop(services: Services) -> None:
    while True:
        try:
            removed = services.privacy.purge_older_than(services.settings.retention_days)
            services.analytics.purge_older_than(services.settings.retention_days)
            services.waiting.purge()
            if removed:
                logger.info("retention: removed %d old corrections", removed)
        except Exception as exc:  # never crash the bot because of cleanup
            logger.warning("retention failed: %s", type(exc).__name__)
        await asyncio.sleep(6 * 3600)


async def make_todays_copy(services: Services, today: date) -> None:
    """One checked copy of the database a day, kept for a week, on the volume and in the bucket."""
    try:
        async with services.backup_lock:
            if await asyncio.to_thread(make_copy, services.db, today):
                logger.info("backup: today's copy is ready")
            if services.offsite and await services.offsite.send(services.db.path, today):
                logger.info("backup: today's copy is in the bucket")
    except ProviderError as exc:
        logger.warning("backup: not sent, will try again in an hour: %s", exc)
    except Exception as exc:  # never crash the bot because of a copy
        logger.warning("backup failed: %s", type(exc).__name__)


async def _backup_loop(services: Services) -> None:
    while True:
        await make_todays_copy(services, date.today())
        await asyncio.sleep(3600)


async def _repair_cards(services: Services) -> None:
    from bot.services.card_repair import repair_cards

    try:
        await repair_cards(services.cards, services.translation)
    except Exception as exc:  # never crash the bot because of a clean-up
        logger.warning("card repair failed: %s", type(exc).__name__)


async def _set_description(bot) -> None:
    """What a new person reads before the first message. Only when it has changed."""
    try:
        if (await bot.get_my_short_description()).short_description != ABOUT:
            await bot.set_my_short_description(ABOUT)
        if (await bot.get_my_description()).description != DESCRIPTION:
            await bot.set_my_description(DESCRIPTION)
    except TelegramError as exc:  # the bot works with the old text too
        logger.warning("description not set: %s", type(exc).__name__)


def build_application(settings: Settings, services: Services | None = None) -> Application:
    from bot.handlers import register_handlers

    services = services or build_services(settings)

    async def post_init(app: Application) -> None:
        app.bot_data["retention_task"] = asyncio.create_task(_retention_loop(services))
        app.bot_data["backup_task"] = asyncio.create_task(_backup_loop(services))
        app.bot_data["repair_task"] = asyncio.create_task(_repair_cards(services))
        from bot.handlers.reminders import reminder_loop
        from bot.handlers.speaking import resume_timers

        app.bot_data["reminder_task"] = asyncio.create_task(reminder_loop(app.bot, services))
        resume_timers(app)
        await app.bot.set_my_commands(COMMANDS)
        await app.bot.set_my_commands(GROUP_COMMANDS, scope=BotCommandScopeAllGroupChats())
        await _set_description(app.bot)

    async def post_shutdown(app: Application) -> None:
        for name in ("retention_task", "backup_task", "repair_task", "reminder_task"):
            task = app.bot_data.get(name)
            if task:
                task.cancel()
        for task in app.bot_data.get("speaking_timers", {}).values():
            task.cancel()
        if services.http_client is not None:
            await services.http_client.aclose()
        services.db.close()

    app = (
        ApplicationBuilder()
        .token(settings.telegram_bot_token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .concurrent_updates(True)
        .build()
    )
    app.bot_data["services"] = services
    register_handlers(app)
    return app


# On the bot's page and next to a link to it: up to 120 characters.
ABOUT = "Переходите на українську? Перекладу, виправлю помилки й допоможу підготуватися до іспиту B2."
# In an empty chat, above the «Start» button: up to 512 characters. The class
# topics are not promised here: only the class sees them.
DESCRIPTION = (
    "Переходите з російської на українську? Я Солов'їна, допоможу 🐦\n\n"
    "💬 Напишіть слово чи фразу — перекладу.\n"
    "✍️ Надішліть свій текст — покажу помилки й поясню чому.\n"
    "🎓 Готуєтеся до іспиту B2? Є читання, аудіювання, письмо й говоріння.\n\n"
    "Натисніть кнопку внизу й напишіть перше слово."
)

# The command menu of a private chat. /tr is not here: a plain message is
# translated anyway. /read, /listen, /letter and /speak open parts of /exam, /topics both kinds
# of practice: they work, but the menu stays short.
COMMANDS = [
    ("words", "Слова: тренування за темами"),
    ("grammar", "Граматика: правила і вправи"),
    ("exam", "Підготовка до іспиту B2"),
    ("check", "Перевір мене: перевірка тексту"),
    ("explain", "Пояснити слово українською"),
    ("remember", "Запам'ятати слово"),
    ("mistakes", "Мої помилки списком"),
    ("progress", "Прогрес за тиждень"),
    ("remind", "Нагадування потренуватися"),
    ("direction", "Напрям перекладу"),
    ("help", "Як користуватися"),
    ("start", "Почати"),
    ("privacy", "Які дані обробляються"),
    ("delete_my_data", "Видалити мої дані"),
    ("about", "Про проєкт і джерела"),
]
# In a group the bot answers only to these.
GROUP_COMMANDS = [
    ("tr", "Перекласти текст (або відповідь на повідомлення)"),
    ("check", "Перевірка тексту"),
    ("explain", "Пояснити слово українською"),
    ("quiz", "Питання з уроків (у чаті класу)"),
]
