#!/usr/bin/env python3
"""How well does a model check a text? Counted on texts with a known answer.

Run it before «Перевір мене» gets another model, another instruction or another
amount of thinking, and compare the tables:

    NEBIUS_API_KEY=... python scripts/evaluate_check.py \\
        deepseek-ai/DeepSeek-V4.1-Flash-1017@none deepseek-ai/DeepSeek-V4.1-Flash-1017@low

or press «Run workflow» in Actions → «Evaluate texts and translations» on GitHub.

A model with «/» in its name is asked on Token Factory, `claude-…` at Anthropic.
What follows «@» is how much an open model thinks: none, low, high, max. The
answer goes through the parser of the bot and is compared with the known one by
the program: no model judges another one. So it does not see whether an
explanation is right, only a person does.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from scripts import check_texts, compare_examples

from bot.models.correction import ParseError, Severity, find_fragment, parse_short_check
from bot.providers.anthropic import CHECK_PROMPT_VERSION, CHECK_SYSTEM, AnthropicProvider
from bot.providers.base import ProviderError, make_client
from bot.providers.token_factory import EFFORTS, TokenFactoryProvider
from bot.services.spending import cost, dollars

PROMPTS = Path(__file__).resolve().parent / "check_prompts"  # drafts; the bot does not use them
AT_ONCE = 4  # requests to one model at a time
TRIES = 4
PAUSE_SECONDS = 20  # after a refused request, most likely the limit per minute
# A wrong key or name: another try will not help. Token Factory gives a status, Anthropic a class.
_HOPELESS = re.compile(r"HTTP 4(?!29|08)\d\d|(Authentication|PermissionDenied|NotFound|BadRequest)Error")


@dataclass(frozen=True)
class Case:
    text: str
    mistakes: tuple[tuple[str, tuple[str, ...]], ...] = ()  # (wrong fragment, what may replace it)


TEXTS = tuple(Case(text, mistakes) for text, mistakes in check_texts.WITH_MISTAKES) + tuple(
    Case(text) for text in check_texts.WITHOUT_MISTAKES
)
SENTENCES = tuple(
    Case(text, ((wrong, right),)) for text, wrong, right in compare_examples.WRONG + compare_examples.WRONG_2
) + tuple(Case(text) for text in compare_examples.RIGHT + compare_examples.RIGHT_2)
SETS = {"texts": TEXTS, "sentences": SENTENCES, "all": TEXTS + SENTENCES}


@dataclass
class Result:
    name: str  # as given: model@effort
    prompt: str = ""  # version of the instruction
    mistakes: int = 0  # in all texts of all runs
    found: int = 0  # corrected, and correctly
    spoiled: int = 0  # «mistakes» that are none, and mistakes replaced with another mistake
    failed: int = 0  # no answer, or one that cannot be read
    seconds: list[float] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    notes: list[str] = field(default_factory=list)
    dead: str = ""  # why the model is not asked any more

    def count(self, _kind: str, _model: str, tokens_in: int, tokens_out: int) -> None:
        self.tokens_in += tokens_in
        self.tokens_out += tokens_out


def _same_apostrophe(text: str) -> str:
    return text.casefold().replace("’", "'").replace("ʼ", "'")


def _corrected(text: str, wrong: str, right: tuple[str, ...]) -> bool:
    text = _same_apostrophe(f"{text} ")
    return any(_same_apostrophe(option) in text for option in right) and _same_apostrophe(wrong) not in text


def judge(raw: str, case: Case, result: Result) -> None:
    """Counts what one answer found and what it spoiled. ParseError: it cannot be read."""
    check = parse_short_check(raw, case.text)
    places = {
        wrong: (case.text.index(wrong), case.text.index(wrong) + len(wrong)) for wrong, _ in case.mistakes
    }
    touched = set()
    for fix in check.corrections:
        span = find_fragment(case.text, fix.original, [])
        here = {wrong for wrong, (start, end) in places.items() if span and span[0] < end and start < span[1]}
        touched |= here
        # Advice on style is allowed, a «mistake» where there is none is not.
        if not here and fix.severity is Severity.ERROR:
            result.spoiled += 1
            result.notes.append(f"зайве: «{fix.original}» → «{fix.replacement}»")
    for wrong, right in case.mistakes:
        if _corrected(check.corrected_text, wrong, right):
            result.found += 1
        elif wrong in touched:
            result.spoiled += 1
            result.notes.append(f"виправлено неправильно: «{wrong.strip()}», треба «{right[0]}»")
        else:
            result.notes.append(f"пропущено: «{wrong.strip()}» → «{right[0]}»")


async def evaluate(provider, cases: tuple[Case, ...], runs: int, system: str, result: Result) -> Result:
    """Every case `runs` times. `result.count` must be the counter of the provider."""
    gate = asyncio.Semaphore(AT_ONCE)

    async def one(case: Case) -> None:
        async with gate:
            result.mistakes += len(case.mistakes)
            raw = await _ask(provider, case.text, system, result)
            try:
                if raw is None:
                    raise ParseError("no answer")
                judge(raw, case, result)
            except ParseError as exc:
                result.failed += 1
                result.notes.append(f"немає відповіді ({exc}): «{case.text[:40]}…»")

    await asyncio.gather(*(one(case) for _ in range(runs) for case in cases))
    return result


async def _ask(provider, text: str, system: str, result: Result) -> str | None:
    for attempt in range(TRIES):
        if result.dead:
            return None
        if attempt:
            await asyncio.sleep(PAUSE_SECONDS)
        started = time.monotonic()
        try:
            raw = await provider.check(text, system)
        except ProviderError as exc:
            if _HOPELESS.fullmatch(exc.reason):
                result.dead = exc.reason
            continue
        result.seconds.append(time.monotonic() - started)
        return raw
    return None


def _share(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "—"


def _at(seconds: list[float], share: float) -> str:
    return f"{sorted(seconds)[min(int(len(seconds) * share), len(seconds) - 1)]:.1f} с" if seconds else "—"


def report(results: list[Result], texts: str, runs: int) -> str:
    """A table for a person, then everything that went wrong, model by model."""
    lines = [
        "# Перевірка тексту: порівняння моделей",
        "",
        f"Набір «{texts}», прогонів: {runs}.",
        "",
        "| Модель | Інструкція | Знайшла помилок | Правки по ділу | Зіпсувала "
        "| Без відповіді | Зазвичай | Найдовші 10% | Ціна |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for item in results:
        if item.dead and not item.seconds:
            lines.append(f"| {item.name} | {item.prompt} | не відповідає: {item.dead} | | | | | | |")
            continue
        price = cost(item.name.split("@")[0], item.tokens_in, item.tokens_out)
        lines.append(
            f"| {item.name} | {item.prompt} "
            f"| {item.found} з {item.mistakes} ({_share(item.found, item.mistakes)}) "
            f"| {_share(item.found, item.found + item.spoiled)} | {item.spoiled} "
            f"| {item.failed}{f' (зупинено: {item.dead})' if item.dead else ''} "
            f"| {_at(item.seconds, 0.5)} | {_at(item.seconds, 0.9)} "
            f"| {dollars(price) if price is not None else 'невідома'} |"
        )
    lines += [
        "",
        "«Знайшла помилок» — це повнота (recall), «Правки по ділу» — точність (precision). "
        "«Зіпсувала» — скільки разів назвала помилкою правильне або замінила помилку іншою. "
        "Чи правильні пояснення, програма не бачить: їх читає людина.",
    ]
    for item in results:
        if item.notes and item.seconds:
            counted = sorted({note: item.notes.count(note) for note in item.notes}.items())
            lines += ["", f"<details><summary>{item.name}, {item.prompt}: що не так</summary>", ""]
            lines += [f"- {note}" + (f" ×{times}" if times > 1 else "") for note, times in counted]
            lines += ["", "</details>"]
    return "\n".join(lines)


def read_prompt(name: str) -> tuple[str, str]:
    """(version, text): of the bot, or a draft from check_prompts/."""
    if name == "bot":
        return f"{CHECK_PROMPT_VERSION}, з бота", CHECK_SYSTEM
    drafts = {path.stem: path for path in PROMPTS.glob("*.txt")}
    if name not in drafts:
        raise SystemExit(f"No instruction «{name}». There are: bot, {', '.join(sorted(drafts))}")
    return name, drafts[name].read_text(encoding="utf-8").strip()


def make_provider(name: str, client, keys, result: Result):
    model, _, effort = name.partition("@")
    if "/" in model:
        if effort and effort not in EFFORTS:
            raise SystemExit(f"«{effort}» in {name}: use one of {', '.join(EFFORTS)}")
        if not keys.get("NEBIUS_API_KEY"):
            raise SystemExit("NEBIUS_API_KEY is not set")
        return TokenFactoryProvider(client, keys["NEBIUS_API_KEY"], model, effort or None, result.count)
    if effort:
        raise SystemExit(f"{name}: the bot sets the thinking of Claude itself, leave out «@{effort}»")
    if not keys.get("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY is not set")
    return AnthropicProvider(keys["ANTHROPIC_API_KEY"], model, count=result.count)


async def main(args: argparse.Namespace, keys=os.environ) -> int:
    prompts = [read_prompt(name) for name in args.prompt.split(",")]
    cases = SETS[args.texts]
    async with make_client(60.0) as client:
        jobs = []
        for name in args.models:
            for version, system in prompts:
                result = Result(name, version)
                jobs.append((make_provider(name, client, keys, result), system, result))
        print(f"{len(cases) * args.runs * len(jobs)} requests…", file=sys.stderr)
        await asyncio.gather(
            *(evaluate(provider, cases, args.runs, system, result) for provider, system, result in jobs)
        )
    results = [result for _, _, result in jobs]
    print(report(results, args.texts, args.runs))
    return 0 if any(result.seconds for result in results) else 1


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("models", nargs="+", help="model or model@effort")
    parser.add_argument("--texts", choices=SETS, default="texts")
    parser.add_argument("--prompt", default="bot", help="bot, check-v8…; several with a comma")
    parser.add_argument("--runs", type=int, choices=range(1, 6), default=2)
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(asyncio.run(main(arguments())))
