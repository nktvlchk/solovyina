#!/usr/bin/env python3
"""Compare models on examples with a known answer, before the bot changes its model.

The instructions, the limits and the parsers are those the bot works with, so
the result says how the bot itself would do with another model. An answer is
checked by the program: no model judges another one.

    ANTHROPIC_API_KEY=... python scripts/compare_models.py claude-haiku-5-5 claude-haiku-4-5-20251001

Costs a few cents to a few dimes and takes some minutes. Results: docs/models.md.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from scripts import compare_examples as data

from bot.models.correction import ParseError, Severity, parse_check_response
from bot.providers.base import ProviderError
from bot.services.spending import cost, dollars
from bot.services.translation import _parse_auto

AT_ONCE = 2  # requests to one model at a time
TRIES = 6
PAUSE_SECONDS = 20  # after a refused request, most likely the limit per minute


@dataclass(frozen=True)
class Example:
    text: str
    method: str  # of the provider
    judge: Callable[[str], str | None]  # None: the answer is right, otherwise what is wrong with it


@dataclass
class Score:
    model: str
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
    return "not noticed" if corrected == sentence else corrected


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
    "mistakes corrected, round 2": _wrong(data.WRONG_2),
    "right sentences left alone, round 2": _right(data.RIGHT_2),
    "mistakes corrected, round 1": _wrong(data.WRONG),
    "right sentences left alone, round 1": _right(data.RIGHT),
    "phrases translated well": _translated(data.PHRASES),
    "rare words translated": _translated(data.WORDS),
}
SIZE = sum(map(len, GROUPS.values()))


async def run(provider, score: Score) -> Score:
    """All examples through one provider. `score.count` must be the counter of the provider."""
    gate = asyncio.Semaphore(AT_ONCE)

    async def one(group: str, example: Example) -> None:
        async with gate:
            note = await _ask(provider, score, example)
            if note is None:
                score.right[group] += 1
            else:
                score.notes.append(f"[{group}] {example.text}: {note}")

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
            return "unreadable answer"
    score.dead = not score.seconds
    score.failed += 1
    return "no answer"


def report(score: Score) -> str:
    """The numbers, then every example that went wrong, for a person to look at."""
    middle = sorted(score.seconds)[len(score.seconds) // 2] if score.seconds else 0
    price = cost(score.model, score.tokens_in, score.tokens_out)
    lines = [f"## {score.model}", ""]
    lines += [f"- {group}: {score.right[group]} of {len(examples)}" for group, examples in GROUPS.items()]
    lines.append(f"- no answer or an unreadable one: {score.failed}")
    lines.append(
        f"- usual answer: {middle:.1f} s, all: {dollars(price) if price is not None else 'price unknown'}"
    )
    return "\n".join([*lines, "", *(f"  - {note}" for note in sorted(score.notes)), ""])


async def main(models: list[str], key: str) -> None:
    from bot.providers.anthropic import AnthropicProvider

    scores = [Score(model) for model in models]
    print(f"{SIZE * len(models)} requests…", file=sys.stderr)
    await asyncio.gather(
        *(
            run(AnthropicProvider(key, score.model, lesson_model=score.model, count=score.count), score)
            for score in scores
        )
    )
    for score in scores:
        print(report(score))


if __name__ == "__main__":
    if len(sys.argv) < 2 or not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1:], os.environ["ANTHROPIC_API_KEY"]))
