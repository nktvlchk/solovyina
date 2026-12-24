"""Comparing models on examples with a known answer (/compare, admins only).

The prompts, the limits and the parsers are those the bot works with, so the
result says how the bot itself would do with another model. An answer is
checked by the program: no model judges another one.
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from bot.models.correction import ParseError, Severity, parse_check_response
from bot.models.explanation import ExplanationParseError, parse_explanation
from bot.providers.base import ProviderError
from bot.services import compare_data as data
from bot.services.spending import cost, dollars
from bot.services.translation import _parse_auto

AT_ONCE = 2  # requests of one variant at a time: people use the bot meanwhile
TRIES = 6
PAUSE_SECONDS = 20  # after a refused request, most likely the limit per minute


@dataclass(frozen=True)
class Variant:
    title: str
    model: str


VARIANTS = (
    Variant("Зараз: Haiku 4.5", "claude-haiku-4-5-20251001"),
    Variant("План: Haiku 5.5", "claude-haiku-5-5"),
)


@dataclass(frozen=True)
class Example:
    text: str
    method: str  # of the provider
    judge: Callable[[str], str | None]  # None: the answer is right, otherwise what is wrong with it


@dataclass
class Score:
    variant: Variant
    right: Counter = field(default_factory=Counter)  # group -> how many
    dead: bool = False  # the very first example got no answer: the rest are not tried
    failed: int = 0  # no answer, or one that cannot be read
    seconds: list[float] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    notes: list[str] = field(default_factory=list)  # every example that went wrong

    def count(self, _kind: str, _model: str, tokens_in: int, tokens_out: int) -> None:
        self.tokens_in += tokens_in
        self.tokens_out += tokens_out


def _has(text: str, options: tuple[str, ...]) -> bool:
    text = text.casefold().replace("’", "'")
    return any(option.casefold() in text for option in options)


def judge_wrong(raw: str, sentence: str, wrong: str, right: tuple[str, ...]) -> str | None:
    corrected = parse_check_response(raw, sentence).corrected_text
    if _has(corrected, right) and not _has(f"{corrected} ", (wrong,)):
        return None
    return "не помітив" if corrected == sentence else corrected


def judge_right(raw: str, sentence: str) -> str | None:
    """Advice on style is allowed, a «mistake» is not."""
    fixes = parse_check_response(raw, sentence).corrections
    errors = [fix for fix in fixes if fix.severity is Severity.ERROR]
    return "; ".join(f"{fix.original} → {fix.replacement}" for fix in errors) or None


def judge_translation(raw: str, needed: tuple[str, ...], banned: tuple[str, ...] = ()) -> str | None:
    answer = _parse_auto(raw)
    if answer is None:
        raise ParseError("unreadable translation")
    return None if _has(answer[1], needed) and not _has(answer[1], banned) else answer[1]


def judge_stress(raw: str, word: str, stressed: str) -> str | None:
    try:
        told = parse_explanation(raw, word).stress
    except ExplanationParseError as exc:
        raise ParseError(str(exc)) from None
    return None if told.casefold() == stressed else told or "без наголосу"


def _wrong(examples) -> tuple[Example, ...]:
    return tuple(Example(row[0], "check", lambda raw, row=row: judge_wrong(raw, *row)) for row in examples)


def _right(examples) -> tuple[Example, ...]:
    return tuple(Example(text, "check", lambda raw, text=text: judge_right(raw, text)) for text in examples)


def _translated(examples) -> tuple[Example, ...]:
    return tuple(
        Example(row[0], "translate_auto", lambda raw, row=row: judge_translation(raw, *row[1:]))
        for row in examples
    )


GROUPS = {
    "виправив помилок, нові приклади": _wrong(data.WRONG_2),
    "не зіпсував правильних, нові приклади": _right(data.RIGHT_2),
    "виправив помилок, минулі приклади": _wrong(data.WRONG),
    "не зіпсував правильних, минулі приклади": _right(data.RIGHT),
    "добре переклав фраз": _translated(data.PHRASES),
    "переклав рідкісних слів": _translated(data.WORDS),
    "правильний наголос у «Поясни слово»": tuple(
        Example(row[0], "explain_word", lambda raw, row=row: judge_stress(raw, *row)) for row in data.STRESSED
    ),
}
SIZE = sum(map(len, GROUPS.values()))


async def run(provider, score: Score, tick: Callable[[], None] = lambda: None) -> Score:
    """All examples through one provider. `score.count` must be the counter of the provider."""
    gate = asyncio.Semaphore(AT_ONCE)

    async def one(group: str, example: Example) -> None:
        async with gate:
            note = await _ask(provider, score, example)
            if note is None:
                score.right[group] += 1
            else:
                score.notes.append(f"[{group}] {example.text}: {note}")
        tick()

    await asyncio.gather(*(one(group, example) for group, examples in GROUPS.items() for example in examples))
    return score


async def _ask(provider, score: Score, example: Example) -> str | None:
    for attempt in range(0 if score.dead else TRIES):
        if attempt:
            await asyncio.sleep(PAUSE_SECONDS)
        started = time.monotonic()
        try:
            raw = await getattr(provider, example.method)(example.text)
        except ProviderError:
            continue
        score.seconds.append(time.monotonic() - started)
        try:
            return example.judge(raw)
        except ParseError:
            score.failed += 1
            return "відповідь не читається"
    score.dead = not score.seconds
    score.failed += 1
    return "немає відповіді"


def summary(scores: list[Score]) -> str:
    lines = ["⚖️ <b>Порівняння моделей</b>"]
    for score in scores:
        lines += ["", f"<b>{score.variant.title}</b>"]
        lines += [f"• {group}: {score.right[group]} з {len(examples)}" for group, examples in GROUPS.items()]
        if score.failed:
            lines.append(f"• без відповіді: {score.failed}")
        middle = sorted(score.seconds)[len(score.seconds) // 2] if score.seconds else 0
        price = cost(score.variant.model, score.tokens_in, score.tokens_out)
        paid = f", {dollars(price)} за все" if price is not None else ""
        lines.append(f"• звичайна відповідь: {middle:.1f} с{paid}".replace(".", ",", 1))
    return "\n".join(lines)


def details(scores: list[Score]) -> str:
    """Every example that went wrong, for a person to look at."""
    parts = ["# Порівняння моделей: де відповідь не така, як очікували"]
    for score in scores:
        notes = [f"- {note}" for note in sorted(score.notes)] or ["Усе як треба."]
        parts += ["", f"## {score.variant.title} ({score.variant.model})", "", *notes]
    return "\n".join(parts) + "\n"
