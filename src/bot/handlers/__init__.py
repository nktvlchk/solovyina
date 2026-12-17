from __future__ import annotations

import contextlib
import logging

from telegram import Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from bot.handlers import (
    admin,
    bugs,
    common,
    correction,
    feedback,
    ingest,
    modes,
    picture,
    practice,
    reminders,
    review,
    topics,
    translation,
)

logger = logging.getLogger(__name__)

# Private chats get everything. In groups the bot stays silent unless asked:
# only /tr, /check, /say, /explain, /quiz (class chat only) and the admin-only
# /del get a reply.
# One extra handler watches the class chat for the teacher's lessons and
# updates the deck without sending anything back into that chat.
PRIVATE = filters.ChatType.PRIVATE
ANY_CHAT = filters.ChatType.PRIVATE | filters.ChatType.GROUPS


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    # Exception class only: tracebacks may contain user text.
    logger.error("unhandled error: %s", type(context.error).__name__)
    if isinstance(update, Update) and update.effective_message:
        with contextlib.suppress(Exception):
            await update.effective_message.reply_text("⚠️ Щось пішло не так. Спробуйте ще раз пізніше.")


def register_handlers(app: Application) -> None:
    app.add_handler(CommandHandler("start", common.cmd_start, filters=PRIVATE))
    app.add_handler(CommandHandler("help", common.cmd_help, filters=PRIVATE))
    app.add_handler(CommandHandler("privacy", common.cmd_privacy, filters=PRIVATE))
    app.add_handler(CommandHandler("about", common.cmd_about, filters=PRIVATE))
    app.add_handler(CommandHandler("delete_my_data", common.cmd_delete_my_data, filters=PRIVATE))
    app.add_handler(CommandHandler("direction", translation.cmd_direction, filters=PRIVATE))
    app.add_handler(CommandHandler("check", correction.cmd_check, filters=ANY_CHAT))
    app.add_handler(CommandHandler("say", modes.cmd_say, filters=ANY_CHAT))
    app.add_handler(CommandHandler("explain", modes.cmd_explain, filters=ANY_CHAT))
    app.add_handler(CommandHandler("del", admin.cmd_delete_bot_message, filters=ANY_CHAT))
    app.add_handler(CommandHandler(["tr", "translate"], translation.cmd_translate, filters=ANY_CHAT))
    app.add_handler(CommandHandler("mistakes", modes.cmd_mistakes, filters=PRIVATE))
    app.add_handler(CommandHandler("review", review.cmd_review, filters=PRIVATE))
    app.add_handler(CommandHandler("practice", practice.cmd_practice, filters=PRIVATE))
    app.add_handler(CommandHandler("progress", practice.cmd_progress, filters=PRIVATE))
    app.add_handler(CommandHandler("remember", review.cmd_remember, filters=PRIVATE))
    app.add_handler(CommandHandler("topics", topics.cmd_topics, filters=PRIVATE))
    app.add_handler(CommandHandler("quiz", topics.cmd_quiz, filters=ANY_CHAT))
    app.add_handler(CommandHandler("remind", reminders.cmd_remind, filters=PRIVATE))
    app.add_handler(CommandHandler("stats", admin.cmd_stats, filters=PRIVATE))
    app.add_handler(CommandHandler("export_stats", admin.cmd_export_stats, filters=PRIVATE))
    app.add_handler(CommandHandler("bugs", bugs.cmd_bugs, filters=PRIVATE))
    app.add_handler(CommandHandler("export_bugs", bugs.cmd_export_bugs, filters=PRIVATE))
    # Tappable /done_12 and /reopen_12 from the /bugs list (admin only).
    app.add_handler(
        MessageHandler(PRIVATE & filters.Regex(r"^/(done|reopen)_\d+(@\w+)?$"), bugs.on_status_command)
    )
    app.add_handler(CommandHandler("learn", ingest.cmd_learn, filters=PRIVATE))
    app.add_handler(CommandHandler("deck", ingest.cmd_deck, filters=PRIVATE))
    app.add_handler(CommandHandler("deck_undo", ingest.cmd_deck_undo, filters=PRIVATE))
    app.add_handler(CommandHandler("repeat", ingest.cmd_repeat, filters=PRIVATE))
    app.add_handler(CommandHandler("retag", ingest.cmd_retag, filters=PRIVATE))
    app.add_handler(CommandHandler("deck_remove", ingest.cmd_deck_remove, filters=PRIVATE))
    app.add_handler(CommandHandler("deck_fix_notes", ingest.cmd_deck_fix_notes, filters=PRIVATE))

    app.add_handler(CallbackQueryHandler(common.on_delete_callback, pattern=r"^del:"))
    app.add_handler(CallbackQueryHandler(translation.on_direction_callback, pattern=r"^dir[01]:"))
    app.add_handler(CallbackQueryHandler(translation.on_tts_callback, pattern=r"^tts:"))
    app.add_handler(CallbackQueryHandler(feedback.on_feedback_callback, pattern=r"^fb:"))
    app.add_handler(CallbackQueryHandler(bugs.on_report_callback, pattern=r"^bug:"))
    app.add_handler(CallbackQueryHandler(bugs.on_prompt_callback, pattern=r"^bug[sx]:"))
    app.add_handler(CallbackQueryHandler(review.on_review_callback, pattern=r"^rv:"))
    app.add_handler(CallbackQueryHandler(review.on_remember_callback, pattern=r"^mem:"))
    app.add_handler(CallbackQueryHandler(practice.on_practice_callback, pattern=r"^pr:"))
    app.add_handler(CallbackQueryHandler(topics.on_topics_callback, pattern=r"^tq:"))
    app.add_handler(CallbackQueryHandler(reminders.on_remind_callback, pattern=r"^rm:"))
    app.add_handler(CallbackQueryHandler(ingest.on_forward_callback, pattern=r"^lsn:"))

    app.add_handler(MessageHandler(PRIVATE & filters.PHOTO, picture.on_photo))
    app.add_handler(MessageHandler(PRIVATE & filters.Document.ALL, ingest.on_private_document))
    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS
            & (filters.TEXT | filters.PHOTO | filters.Document.ALL)
            & ~filters.COMMAND,
            ingest.on_class_message,
        )
    )
    app.add_handler(MessageHandler(PRIVATE & filters.TEXT & ~filters.COMMAND, translation.on_text))
    app.add_error_handler(on_error)
