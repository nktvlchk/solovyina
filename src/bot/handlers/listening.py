"""🎙 Подкасти: a topic, then episodes with links (in 🎧 Аудіювання).

Open to everyone: the list holds nothing from the class deck.
"""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from bot.formatting import esc_line
from bot.handlers.util import track
from bot.services.listening import SHOWS, TOPICS, Episode, Topic

MENU = (
    "🎙 <b>Подкасти за темами</b>\n\n"
    "Повільною українською, рівні від A2 до B2. "
    "Оберіть тему — покажу випуски з посиланнями."
)
HINT = "Почули незнайоме слово? Напишіть його сюди — перекладу."


def _button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data)


def menu_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        _button(f"{topic.title} · {len(topic.episodes)}", f"ls:t:{topic.id}") for topic in TOPICS.values()
    ]
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    return InlineKeyboardMarkup([*rows, [_button("⬅️ Назад", "hr:m")]])


def format_episode(episode: Episode) -> str:
    facts = " · ".join(filter(None, (episode.level, f"{episode.minutes} хв")))
    return f'• <a href="{episode.url}">{esc_line(episode.title)}</a> · {facts}'


def format_topic(topic: Topic) -> str:
    lines = [f"🎙 <b>{esc_line(topic.title)}</b>"]
    for show in SHOWS:
        episodes = [episode for episode in topic.episodes if episode.show is show]
        if episodes:
            lines += ["", f"<b>{esc_line(show.heading)}</b> · {esc_line(show.title)}"]
            lines += [format_episode(episode) for episode in episodes]
    lines += ["", f"<i>{HINT}</i>"]
    return "\n".join(lines)


async def on_listen_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """ls:m the menu in place · ls:t:<topic> its episodes."""
    query = update.callback_query
    await query.answer()
    action, _, rest = query.data.partition(":")[2].partition(":")
    topic = TOPICS.get(rest) if action == "t" else None
    track(update, context, "listen")
    if topic is None:  # also a topic that is gone
        await query.edit_message_text(MENU, parse_mode="HTML", reply_markup=menu_keyboard())
        return
    await query.edit_message_text(
        format_topic(topic),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([[_button("⬅️ Назад", "ls:m")]]),
        disable_web_page_preview=True,
    )
