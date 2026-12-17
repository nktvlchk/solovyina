"""Opt-in reminders: only when useful, and they pause themselves when ignored."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from telegram.error import Forbidden

from bot.handlers import reminders
from bot.handlers.reminders import PAUSE_AFTER, plan, run_reminders
from bot.storage.repositories import Reminder
from tests.conftest import make_context, make_update

TZ = ZoneInfo("Europe/Lisbon")
WED = date(2026, 12, 16)


def _at(day: date, hour: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour, 5, tzinfo=TZ)


def _reminder(hour=13, ignored=0, last=None, enabled=True) -> Reminder:
    return Reminder(1, hour, enabled, ignored, last.isoformat() if last else None)


class FakeBot:
    def __init__(self, fail=None):
        self.sent: list[tuple[int, str]] = []
        self.fail = fail

    async def send_message(self, chat_id, text, **kwargs):
        if self.fail:
            raise self.fail
        self.sent.append((chat_id, text))


def test_not_before_the_hour_and_once_a_day():
    assert not plan(_reminder(hour=13), _at(WED, 12), set()).send
    assert plan(_reminder(hour=13), _at(WED, 13), set()).send
    assert not plan(_reminder(hour=13, last=WED), _at(WED, 18), set()).send
    assert not plan(_reminder(enabled=False), _at(WED, 18), set()).send
    # Too late in the day (bot was down): skip rather than ping at night.
    assert not plan(_reminder(hour=9), _at(WED, 22), set()).send


def test_not_when_already_practised_or_goal_met():
    assert not plan(_reminder(), _at(WED, 14), {WED}).send
    fri = WED + timedelta(days=2)
    this_week = {WED - timedelta(days=2), WED - timedelta(days=1), WED}
    assert not plan(_reminder(), _at(fri, 14), this_week, goal=3).send
    last_week = {day - timedelta(days=7) for day in this_week}
    assert plan(_reminder(), _at(fri, 14), last_week, goal=3).send


def test_ignored_reminders_add_up_and_pause():
    yesterday = WED - timedelta(days=1)
    step = plan(_reminder(ignored=0, last=yesterday), _at(WED, 14), set())
    assert step.send and step.ignored == 1
    answered = plan(_reminder(ignored=2, last=yesterday), _at(WED, 14), {yesterday})
    assert answered.send and answered.ignored == 0
    paused = plan(_reminder(ignored=PAUSE_AFTER - 1, last=yesterday), _at(WED, 14), set())
    assert paused.pause and not paused.send


async def test_run_sends_once_and_then_pauses_itself(make_services):
    svc = make_services()
    svc.reminders.set_hour(1, 9)
    bot = FakeBot()
    day = WED
    for _ in range(PAUSE_AFTER):
        assert await run_reminders(bot, svc, _at(day, 10)) == 1
        assert await run_reminders(bot, svc, _at(day, 11)) == 0  # once a day
        day += timedelta(days=1)
    assert len(bot.sent) == PAUSE_AFTER
    assert "Кілька питань" in bot.sent[0][1]
    assert await run_reminders(bot, svc, _at(day, 10)) == 0
    assert "паузу" in bot.sent[-1][1] and "провин" not in bot.sent[-1][1]
    assert not svc.reminders.get(1).enabled


async def test_practice_resets_the_ignored_count(make_services):
    svc = make_services()
    svc.reminders.set_hour(1, 9)
    bot = FakeBot()
    await run_reminders(bot, svc, _at(WED, 10))
    svc.activity.mark(1, WED)
    await run_reminders(bot, svc, _at(WED + timedelta(days=1), 10))
    assert svc.reminders.get(1).ignored == 0


async def test_blocked_bot_turns_reminders_off(make_services):
    svc = make_services()
    svc.reminders.set_hour(1, 9)
    await run_reminders(FakeBot(fail=Forbidden("blocked")), svc, _at(WED, 10))
    assert not svc.reminders.get(1).enabled


async def test_command_and_buttons(make_services):
    svc = make_services()
    ctx = make_context(svc)
    update = make_update("/remind")
    await reminders.cmd_remind(update, ctx)
    sent = update.effective_message.sent[-1]
    assert "вимкнені" in sent["text"] and "паузу" in sent["text"]
    pick = make_update(callback="rm:19")
    await reminders.on_remind_callback(pick, ctx)
    assert svc.reminders.get(1).hour == 19 and svc.reminders.get(1).enabled
    assert "19:00" in pick.callback_query.edited_text[-1]
    off = make_update(callback="rm:off")
    await reminders.on_remind_callback(off, ctx)
    assert not svc.reminders.get(1).enabled
    odd = make_update(callback="rm:4")
    await reminders.on_remind_callback(odd, ctx)
    assert not svc.reminders.get(1).enabled


def test_reminder_names_new_lesson_topics():
    text = reminders.reminder_text(["медицина", "кольори", "час"], "Цей тиждень: ●○○ 1/3 дні")
    assert "#медицина, #кольори" in text and "#час" not in text
