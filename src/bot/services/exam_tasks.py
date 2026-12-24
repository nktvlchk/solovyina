"""Choosing a task, the same for all parts of «🎓 Іспит B2»."""

from __future__ import annotations

POINTS = 3  # for a right answer in the reading and listening parts of telc B2


def is_done(task, stats: dict) -> bool:
    """Every question of the task has been answered at least once."""
    return all(task.key(number) in stats for number in range(task.size))


def pick_next(pool: list, stats: dict, seen: str = ""):
    """The first task not done yet, or the one after `seen` when all are."""
    fresh = [task for task in pool if task.id != seen and not is_done(task, stats)]
    if fresh:
        return fresh[0]
    ids = [task.id for task in pool]
    return pool[(ids.index(seen) + 1) % len(pool)] if seen in ids else pool[0]


def pick_random(pool: list, rng, seen: str = ""):
    """Any task but the one on the screen now."""
    return rng.choice([task for task in pool if task.id != seen] or pool)
