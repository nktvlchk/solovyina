"""Weekly goal and streak: forgiving by design."""

from datetime import date, datetime, timedelta, timezone

from bot.services.habits import (
    FREEZE_REFILL,
    format_week,
    is_returning,
    local_today,
    week_start,
    week_status,
)

MON = date(2026, 12, 14)  # a Monday


def _week(monday: date, count: int) -> set[date]:
    return {monday + timedelta(days=i) for i in range(count)}


def _weeks(*counts: int, last_monday: date = MON) -> set[date]:
    """Practice days for consecutive weeks ending with the week of `last_monday`."""
    days: set[date] = set()
    for back, count in enumerate(reversed(counts)):
        days |= _week(last_monday - timedelta(weeks=back), count)
    return days


def test_week_start_is_monday():
    assert week_start(date(2026, 12, 17)) == MON
    assert week_start(MON) == MON


def test_current_week_counts_days_and_meets_goal():
    status = week_status(_week(MON, 2), MON + timedelta(days=3), goal=3)
    assert (status.done, status.met, status.streak) == (2, False, 0)
    status = week_status(_week(MON, 3), MON + timedelta(days=3), goal=3)
    assert (status.done, status.met, status.streak) == (3, True, 1)


def test_unfinished_current_week_never_breaks_the_streak():
    days = _weeks(3, 3, 0)
    assert week_status(days, MON, goal=3).streak == 2


def test_one_missed_week_is_forgiven_two_are_not():
    frozen = week_status(_weeks(3, 3, 0, 1), MON + timedelta(days=2), goal=3)
    assert frozen.streak == 2 and frozen.frozen
    broken = week_status(_weeks(3, 3, 0, 0, 1), MON + timedelta(days=2), goal=3)
    assert broken.streak == 0 and not broken.frozen
    again = week_status(_weeks(3, 3, 0, 0, 3), MON + timedelta(days=2), goal=3)
    assert again.streak == 1


def test_freeze_comes_back_after_enough_good_weeks():
    # met, miss (freeze), met x FREEZE_REFILL (refill), miss (freeze again), current
    counts = [3, 0] + [3] * FREEZE_REFILL + [0, 0]
    assert week_status(_weeks(*counts), MON, goal=3).streak == 1 + FREEZE_REFILL
    # without the refill, the second miss ends the streak
    short = [3, 0] + [3] * (FREEZE_REFILL - 1) + [0, 0]
    assert week_status(_weeks(*short), MON, goal=3).streak == 0


def test_future_days_are_ignored():
    assert week_status({MON + timedelta(days=5)}, MON, goal=1).done == 0


def test_format_week_is_short_and_shows_streak_only_when_it_matters():
    line = format_week(week_status(_week(MON, 1), MON + timedelta(days=1), goal=3))
    assert line == "Цей тиждень: ●○○ 1/3 дні"
    line = format_week(week_status(_weeks(3, 3, 3), MON + timedelta(days=4), goal=3))
    assert "✅" in line and "серія 3 тижні" in line
    frozen = format_week(week_status(_weeks(3, 3, 0, 0), MON, goal=3))
    assert "🧊" in frozen and "збережено" in frozen


def test_returning_after_a_long_pause():
    today = date(2026, 12, 17)
    assert not is_returning(None, today)
    assert not is_returning(today - timedelta(days=13), today)
    assert is_returning(today - timedelta(days=14), today)


def test_local_today_uses_the_bot_time_zone():
    late = datetime(2026, 12, 17, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
    assert local_today("Europe/Lisbon", late) == date(2026, 12, 18)
