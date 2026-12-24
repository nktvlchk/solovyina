"""Comparing models on examples with a known answer (/compare, admins only).

The prompts, the limits and the parsers are those the bot works with, so the
result says how the bot itself would do with another model. An answer is
checked by the program: no model judges another one.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from bot.models.correction import ParseError, Severity, parse_check_response
from bot.providers.base import ProviderError
from bot.services.compare_data import PHRASES, RIGHT, WORDS, WRONG
from bot.services.spending import cost, dollars
from bot.services.translation import _parse_auto

AT_ONCE = 2  # requests of one variant at a time: people use the bot meanwhile
TRIES = 6
PAUSE_SECONDS = 20  # after a refused request, most likely the limit per minute


@dataclass(frozen=True)
class Variant:
    title: str
    model: str
    effort: str | None = None
    words_only: bool = False


def variants(strong: str) -> tuple[Variant, ...]:
    return (
        Variant("Haiku 4.5", "claude-haiku-4-5-20251001"),
        Variant("Haiku 5.5", "claude-haiku-5-5"),
        Variant("Haiku 5.5, думає", "claude-haiku-5-5", effort="low"),
        Variant("Слова зараз", strong, effort="low", words_only=True),
    )


@dataclass
class Score:
    variant: Variant
    fixed: int = 0  # mistakes corrected as they should be
    spoiled: int = 0  # right sentences with a «mistake» found
    phrases: int = 0
    words: int = 0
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
    """None if the mistake is corrected, otherwise what the model made of the sentence."""
    corrected = parse_check_response(raw, sentence).corrected_text
    if _has(corrected, right) and not _has(f"{corrected} ", (wrong,)):
        return None
    return "не помітив" if corrected == sentence else corrected


def judge_right(raw: str, sentence: str) -> str | None:
    """None if the sentence is left alone; advice on style is allowed."""
    errors = [
        fix for fix in parse_check_response(raw, sentence).corrections if fix.severity is Severity.ERROR
    ]
    return "; ".join(f"{fix.original} → {fix.replacement}" for fix in errors) or None


def judge_translation(raw: str, needed: tuple[str, ...], banned: tuple[str, ...] = ()) -> str | None:
    answer = _parse_auto(raw)
    if answer is None:
        raise ParseError("unreadable translation")
    return None if _has(answer[1], needed) and not _has(answer[1], banned) else answer[1]


async def run(variant: Variant, provider, score: Score, tick: Callable[[], None] = lambda: None) -> Score:
    """All examples through one provider. `score.count` must be the counter of the provider."""
    gate = asyncio.Semaphore(AT_ONCE)

    async def one(name: str, ask, judge, good) -> None:
        async with gate:
            for attempt in range(0 if score.dead else TRIES):
                started = time.monotonic()
                try:
                    problem = judge(await ask())
                except ProviderError:
                    if attempt + 1 < TRIES:
                        await asyncio.sleep(PAUSE_SECONDS)
                    continue
                except ParseError:
                    score.failed += 1
                    score.notes.append(f"{name}: відповідь не читається")
                else:
                    score.seconds.append(time.monotonic() - started)
                    good(problem is None)
                    if problem is not None:
                        score.notes.append(f"{name}: {problem}")
                break
            else:
                score.dead = not score.seconds
                score.failed += 1
                score.notes.append(f"{name}: немає відповіді")
        tick()

    def add(name: str):
        def good(ok: bool) -> None:
            # «spoiled» counts the bad ones, the rest count the good ones
            setattr(score, name, getattr(score, name) + (ok != (name == "spoiled")))

        return good

    jobs = [
        one(
            f"[слово] {word}",
            lambda word=word: provider.translate_auto(word),
            lambda raw, needed=needed: judge_translation(raw, needed),
            add("words"),
        )
        for word, needed in WORDS
    ]
    if not variant.words_only:
        jobs += [
            one(
                f"[помилка] {sentence}",
                lambda sentence=sentence: provider.check(sentence),
                lambda raw, case=(sentence, wrong, right): judge_wrong(raw, *case),
                add("fixed"),
            )
            for sentence, wrong, right in WRONG
        ]
        jobs += [
            one(
                f"[без помилок] {sentence}",
                lambda sentence=sentence: provider.check(sentence),
                lambda raw, sentence=sentence: judge_right(raw, sentence),
                add("spoiled"),
            )
            for sentence in RIGHT
        ]
        jobs += [
            one(
                f"[переклад] {phrase}",
                lambda phrase=phrase: provider.translate_auto(phrase),
                lambda raw, needed=needed, banned=banned: judge_translation(raw, needed, banned),
                add("phrases"),
            )
            for phrase, needed, banned in PHRASES
        ]
    await asyncio.gather(*jobs)
    return score


def size(variant: Variant) -> int:
    return len(WORDS) if variant.words_only else len(WORDS) + len(WRONG) + len(RIGHT) + len(PHRASES)


def summary(scores: list[Score]) -> str:
    lines = ["⚖️ <b>Порівняння моделей</b>"]
    for score in scores:
        lines += ["", f"<b>{score.variant.title}</b>"]
        if not score.variant.words_only:
            lines += [
                f"• виправив помилок: {score.fixed} з {len(WRONG)}",
                f"• зіпсував правильних речень: {score.spoiled} з {len(RIGHT)}",
                f"• добре переклав фраз: {score.phrases} з {len(PHRASES)}",
            ]
        lines.append(f"• переклав рідкісних слів: {score.words} з {len(WORDS)}")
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
