"""Weekly goal and streak.

A day counts when the user answered at least one practice question that day
(topic quiz, /practice or /review), in the bot's local time zone. The goal is
a number of such days per week (Monday to Sunday), not a daily streak: losing
a long daily streak is a common reason people quit a learning app, and a class
that meets twice a week does not need daily pressure.

Streak rules, oldest week first:
  * a week that met the goal adds one;
  * a missed week uses the freeze, if there is one, and keeps the streak
    without adding to it; without a freeze the streak starts again from zero;
  * a streak starts with one freeze, and a used freeze comes back after
    FREEZE_REFILL weeks that met the goal;
  * the current week can only add: it is not over, so it never breaks anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

WEEKLY_GOAL = 3
FREEZE_REFILL = 3
RETURNING_AFTER_DAYS = 14


def local_today(tz_name: str, now: datetime | None = None) -> date:
    """Today in the bot's time zone (DRIP_TZ): practice days and reminders use it."""
    tz = ZoneInfo(tz_name)
    return (now.astimezone(tz) if now is not None else datetime.now(tz)).date()


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


@dataclass(frozen=True)
class WeekStatus:
    done: int  # practice days in the current week
    goal: int
    streak: int  # weeks, the current one included once it met the goal
    frozen: bool  # the last finished week was missed and the freeze saved the streak

    @property
    def met(self) -> bool:
        return self.done >= self.goal


def week_status(days: set[date], today: date, goal: int = WEEKLY_GOAL) -> WeekStatus:
    goal = max(1, goal)
    current = week_start(today)
    per_week: dict[date, int] = {}
    for day in days:
        if day <= today:
            per_week[week_start(day)] = per_week.get(week_start(day), 0) + 1
    done = per_week.get(current, 0)
    met_weeks = {week for week, count in per_week.items() if count >= goal}
    streak, freeze, since_freeze, frozen = 0, 1, 0, False
    if met_weeks:
        week = min(met_weeks)
        while week < current:
            if week in met_weeks:
                streak += 1
                frozen = False
                if freeze == 0:
                    since_freeze += 1
                    if since_freeze >= FREEZE_REFILL:
                        freeze, since_freeze = 1, 0
            elif streak and freeze:
                freeze, since_freeze, frozen = 0, 0, True
            else:
                streak, freeze, since_freeze, frozen = 0, 1, 0, False
            week += timedelta(days=7)
    if done >= goal:
        streak += 1
    return WeekStatus(done=done, goal=goal, streak=streak, frozen=frozen)


def is_returning(last_day: date | None, today: date) -> bool:
    """Back after a long pause: start short and easy."""
    return last_day is not None and (today - last_day).days >= RETURNING_AFTER_DAYS


def weeks_word(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return "тиждень"
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return "тижні"
    return "тижнів"


def format_week(status: WeekStatus) -> str:
    """'Цей тиждень: ●●○ 2/3 дні · 🔥 серія 4 тижні' (plain text, no HTML)."""
    dots = "●" * min(status.done, status.goal) + "○" * max(0, status.goal - status.done)
    line = f"Цей тиждень: {dots} {min(status.done, status.goal)}/{status.goal} дні"
    if status.met:
        line += " ✅"
    if status.streak >= 2:
        line += f" · 🔥 серія {status.streak} {weeks_word(status.streak)}"
    if status.frozen and status.streak:
        line += "\n🧊 Минулий тиждень пропущено — серію збережено."
    return line
