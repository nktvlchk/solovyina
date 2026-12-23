"""🎧 Слухати: the catalogue is well formed, the menu opens, a topic gives links."""

import re

from bot.handlers import listening as ls
from bot.handlers import topics
from bot.services.listening import LESSONS, SHOWS, SLOW, TOPICS
from tests.conftest import make_context, make_update

EPISODES = [episode for topic in TOPICS.values() for episode in topic.episodes]


def _buttons(markup):
    return [button for row in markup.inline_keyboard for button in row]


def test_every_episode_can_be_opened_once():
    urls = [episode.url for episode in EPISODES]
    assert len(set(urls)) == len(urls)
    for url in urls:
        assert re.fullmatch(r"https://[\w./-]+", url), url
    # The id Spotify and Buzzsprout find an episode by.
    assert all(re.search(r"-e\w{6}$", episode.slug) for episode in EPISODES if episode.show is SLOW)
    assert all(
        re.match(r"\d{8}-ulp-6-2\d\d-", episode.slug) for episode in EPISODES if episode.show is LESSONS
    )


def test_titles_levels_and_lengths_are_plausible():
    for episode in EPISODES:
        assert not re.search(r"[ыэёъЫЭЁЪ]", episode.title), episode.title
        assert episode.level in {"", "A2–B1", "B1", "B1–B2"}
        assert 3 <= episode.minutes <= 35


def test_inside_a_topic_easier_and_shorter_come_first():
    order = ["A2–B1", "B1", "B1–B2", ""]
    for topic in TOPICS.values():
        assert topic.episodes
        keys = [(SHOWS.index(e.show), order.index(e.level), e.minutes) for e in topic.episodes]
        assert keys == sorted(keys), topic.title


def test_pages_and_buttons_fit_telegram():
    for topic in TOPICS.values():
        assert len(ls.format_topic(topic)) < 4096
    for button in _buttons(ls.menu_keyboard()):
        assert len(button.callback_data.encode()) <= 64


async def test_command_shows_the_topics(make_services):
    update = make_update("/listen")
    await ls.cmd_listen(update, make_context(make_services()))
    sent = update.effective_message.sent[-1]
    assert "Слухати" in sent["text"]
    labels = [button.text for button in _buttons(sent["reply_markup"])]
    assert f"Робота · {len(TOPICS['work'].episodes)}" in labels
    assert labels[-1] == "⬅️ Назад"


async def test_a_topic_lists_links_with_level_and_length(make_services):
    update = make_update(callback="ls:t:society")
    await ls.on_listen_callback(update, make_context(make_services()))
    text = update.callback_query.edited_text[-1]
    assert "Короткі випуски</b> · Slow Ukrainian with Yevhen" in text
    assert "Довші випуски</b> · Ukrainian Lessons Podcast" in text
    assert re.search(r'<a href="https://\S+">Заборонені теми</a> · B1–B2 · 8 хв', text)
    assert re.search(r">Як змінилася мовна ситуація в Україні</a> · 31 хв", text)
    assert [button.callback_data for button in _buttons(update.callback_query.markup)] == ["ls:m"]


async def test_back_and_a_topic_that_is_gone_show_the_menu(make_services):
    for data in ("ls:m", "ls:t:old", "ls:t"):
        update = make_update(callback=data)
        await ls.on_listen_callback(update, make_context(make_services()))
        assert update.callback_query.edited_text == [ls.MENU]


async def test_the_topics_menu_opens_it_even_when_empty(make_services):
    update = make_update("/topics", user_id=2)
    await topics.cmd_topics(update, make_context(make_services()))
    sent = update.effective_message.sent[-1]
    assert "Поки що порожньо" in sent["text"]
    assert [button.callback_data for button in _buttons(sent["reply_markup"])] == ["ls:m"]


async def test_use_is_counted_without_the_topic(make_services):
    svc = make_services()
    ctx = make_context(svc)
    await ls.cmd_listen(make_update("/listen"), ctx)
    await ls.on_listen_callback(make_update(callback="ls:t:work"), ctx)
    rows = [row for row in svc.analytics.export_rows() if row["event"] == "listen"]
    assert [row["detail"] for row in rows] == [None, None]
