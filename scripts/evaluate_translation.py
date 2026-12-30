#!/usr/bin/env python3
"""How well does the bot translate? Counted on translations with a known answer.

Run it before the translation gets another model or another instruction, and
compare the tables:

    ANTHROPIC_API_KEY=... python scripts/evaluate_translation.py claude-haiku-5-5

or press «Run workflow» in Actions → «Evaluate texts and translations» on GitHub
and choose the texts «translations». To try another instruction, change it on a
branch and choose that branch there.

The texts go the way they go in the bot: to the stronger model, to the usual one if
it does not answer, and once more if the answer is unusable. Another stronger model
is named after «+»: claude-haiku-5-5+claude-sonnet-5-6. To see how the usual one
translates, name it twice: claude-haiku-5-5+claude-haiku-5-5.

The answer is compared with the known one by the program: no model judges another
one. So it sees only the mistake an example is about, not a clumsy sentence. The
dictionary of the bot and Wiktionary, which answer many single words before any
model does, are not tried here.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from scripts import evaluate_check as common
from scripts.translation_examples import TO_RUSSIAN, TO_UKRAINIAN, Example

from bot.config import DEFAULT_DICTIONARY, Settings
from bot.language import Direction
from bot.providers.anthropic import AUTO_TRANSLATE_PROMPT_VERSION, AnthropicProvider
from bot.providers.base import ProviderError
from bot.services.dictionary import Dictionary
from bot.services.spending import cost, dollars
from bot.services.translation import TranslationService

_WORD = re.compile(r"[\w']+")
NAMES = {Direction.UK_RU: "з української", Direction.RU_UK: "українською"}


@dataclass(frozen=True)
class Case:
    direction: Direction
    kind: str
    example: Example


CASES = tuple(
    Case(direction, kind, example)
    for direction, kinds in ((Direction.UK_RU, TO_RUSSIAN), (Direction.RU_UK, TO_UKRAINIAN))
    for kind, examples in kinds.items()
    for example in examples
)


@dataclass
class Result:
    name: str  # as given: usual, or usual+stronger
    asked: Counter = field(default_factory=Counter)  # (direction, kind) -> how many
    right: Counter = field(default_factory=Counter)
    failed: int = 0  # no answer, or one the bot would not show
    seconds: list[float] = field(default_factory=list)
    used: dict[str, list[int]] = field(default_factory=dict)  # model -> answers, tokens in, tokens out
    notes: list[str] = field(default_factory=list)
    heard: dict[str, str] = field(default_factory=dict)  # text -> the last answer of the model, as it came
    dead: str = ""  # why the model is not asked any more

    def count(self, _kind: str, model: str, tokens_in: int, tokens_out: int) -> None:
        used = self.used.setdefault(model, [0, 0, 0])
        for place, amount in enumerate((1, tokens_in, tokens_out)):
            used[place] += amount

    def again(self) -> int:
        """How many times the first answer was unusable and the bot asked once more."""
        return max(0, len(self.seconds) - sum(self.asked.values()))

    def price(self) -> float | None:
        prices = [cost(model, *tokens) for model, (_, *tokens) in self.used.items()]
        return None if None in prices else sum(prices)


def plain(text: str) -> str:
    """Words with one space around each: no case, no punctuation, one apostrophe, е for ё."""
    text = re.sub("[’ʼ`‘]", "'", text.casefold()).replace("ё", "е")
    return f" {' '.join(_WORD.findall(text))} "


def _has(text: str, option: str) -> bool:
    """`option` is the beginning of a word, with a space at the end a whole one."""
    start = plain(option)
    return (start if option.endswith(" ") else start.rstrip()) in text


def is_right(answer: str, example: Example) -> bool:
    text = plain(answer)
    return all(any(_has(text, option) for option in group) for group in example.needed) and not any(
        _has(text, option) for option in example.banned
    )


class Patient:
    """The provider of the bot, asked again when the server is busy."""

    def __init__(self, provider, result: Result):
        self.provider, self.result = provider, result
        self.model = provider.model

    async def translate_auto(self, text: str, careful: bool = False) -> str:
        return await self._ask("translate_auto", text, careful=careful)

    async def translate(self, text: str, source: str, target: str, careful: bool = False) -> str:
        return await self._ask("translate", text, source, target, careful=careful)

    async def _ask(self, method: str, *args, careful: bool) -> str:
        for attempt in range(common.TRIES):
            if self.result.dead:
                break
            if attempt:
                await asyncio.sleep(common.PAUSE_SECONDS)
            started = time.monotonic()
            try:
                answer = await getattr(self.provider, method)(*args, careful=careful)
            except ProviderError as exc:
                if common._HOPELESS.fullmatch(exc.reason):
                    self.result.dead = exc.reason
                continue
            self.result.seconds.append(time.monotonic() - started)
            self.result.heard[args[0]] = " ".join(answer.split())
            return answer
        raise ProviderError("evaluation", self.result.dead or "no answer")


class NoLimit:
    """Instead of the daily limit of the bot."""

    async def try_consume(self, _user_id: int | None = None) -> bool:
        return True


async def evaluate(provider, runs: int, result: Result, cases: tuple[Case, ...] = CASES) -> Result:
    """Every case `runs` times. `result.count` must be the counter of the provider."""
    dictionary = Dictionary.load(DEFAULT_DICTIONARY)
    service = TranslationService(dictionary, None, None, llm=Patient(provider, result), llm_budget=NoLimit())
    gate = asyncio.Semaphore(common.AT_ONCE)

    async def one(case: Case) -> None:
        async with gate:
            answer = await service.translate_auto(case.example.text)
        group = case.direction, case.kind
        result.asked[group] += 1
        if answer is None:
            result.failed += 1
            heard = result.heard.get(case.example.text)
            result.notes.append(
                f"немає відповіді: «{case.example.text}»"
                + (f", модель написала непридатне: «{heard}»" if heard else "")
            )
            return
        translation, direction = answer
        if direction is case.direction and is_right(translation.text, case.example):
            result.right[group] += 1
            return
        result.notes.append(
            f"«{case.example.text}» → «{translation.text}», "
            + ("не та мова, " if direction is not case.direction else "")
            + f"наприклад: «{case.example.right}»"
        )

    await asyncio.gather(*(one(case) for _ in range(runs) for case in cases))
    return result


def _of(part: Counter, whole: Counter, direction: Direction | None = None) -> str:
    counts = [
        sum(number for (way, _), number in counter.items() if direction in (None, way))
        for counter in (part, whole)
    ]
    return f"{counts[0]} з {counts[1]}"


def report(results: list[Result], runs: int) -> str:
    """Two tables for a person, then every translation that is not right."""
    lines = [
        "# Переклад: порівняння моделей",
        "",
        f"Прикладів: {len(CASES)}, прогонів: {runs}, інструкція: {AUTO_TRANSLATE_PROMPT_VERSION}.",
        "",
        "| Модель | Вірно | З української | Українською | Без відповіді | Перепитували | Зазвичай "
        "| Хто відповідав | Ціна |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for item in results:
        if item.dead and not item.seconds:
            lines.append(f"| {item.name} | не відповідає: {item.dead} | | | | | | | |")
            continue
        price = item.price()
        share = common._share(sum(item.right.values()), sum(item.asked.values()))
        cells = (
            item.name,
            f"{_of(item.right, item.asked)} ({share})",
            _of(item.right, item.asked, Direction.UK_RU),
            _of(item.right, item.asked, Direction.RU_UK),
            f"{item.failed} (зупинено: {item.dead})" if item.dead else str(item.failed),
            str(item.again()),
            common._at(item.seconds, 0.5),
            ", ".join(f"{model}: {used[0]}" for model, used in sorted(item.used.items())),
            dollars(price) if price is not None else "невідома",
        )
        lines.append(f"| {' | '.join(cells)} |")
    alive = [item for item in results if item.seconds]
    if alive:
        lines += [
            "",
            f"| Що перевіряємо | {' | '.join(item.name for item in alive)} |",
            f"|---|{'---|' * len(alive)}",
        ]
        for group in dict.fromkeys((case.direction, case.kind) for case in CASES):
            numbers = " | ".join(f"{item.right[group]} з {item.asked[group]}" for item in alive)
            lines.append(f"| {NAMES[group[0]]}: {group[1]} | {numbers} |")
    lines += [
        "",
        "Програма бачить лише ту помилку, заради якої приклад написано. Різниця в один-два приклади "
        "нічого не означає. «Не вірно» теж буває помилкою набору: якщо переклад добрий, його варіант треба "
        "дописати в `scripts/translation_examples.py`.",
    ]
    for item in alive:
        if item.notes:
            lines += ["", f"<details><summary>{item.name}: що не так</summary>", ""]
            lines += [
                f"- {note}" + (f" ×{times}" if times > 1 else "")
                for note, times in sorted(Counter(item.notes).items())
            ]
            lines += ["", "</details>"]
    return "\n".join(lines)


def make_provider(name: str, keys, result: Result) -> AnthropicProvider:
    usual, _, strong = name.partition("+")
    if not re.fullmatch(r"claude-[\w.-]+(\+claude-[\w.-]+)?", name):
        raise SystemExit(
            f"«{name}»: translations are tried only with models of Claude, usual or usual+stronger"
        )
    if not keys.get("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY is not set")
    strong = strong or Settings.llm_lesson_model
    return AnthropicProvider(keys["ANTHROPIC_API_KEY"], usual, lesson_model=strong, count=result.count)


async def main(args: argparse.Namespace, keys=os.environ) -> int:
    results = [Result(name) for name in args.models or [Settings.llm_model]]
    providers = [make_provider(result.name, keys, result) for result in results]
    print(f"{len(CASES) * args.runs * len(results)} translations…", file=sys.stderr)
    await asyncio.gather(
        *(evaluate(provider, args.runs, result) for provider, result in zip(providers, results, strict=True))
    )
    print(report(results, args.runs))
    return 0 if any(result.seconds for result in results) else 1


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("models", nargs="*", help="usual or usual+stronger; without a name, that of the bot")
    parser.add_argument("--runs", type=int, choices=range(1, 6), default=1)
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(asyncio.run(main(arguments())))
