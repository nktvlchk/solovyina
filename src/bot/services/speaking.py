"""🎙 Говоріння B2: tasks in the format of the telc B2 speaking test and the review.

The test is three monologues recorded with a microphone: about one's work
(about 2 minutes, no preparation), an opinion (about 3 minutes, 5 to prepare)
and an own experience (about 2 minutes, 3 to prepare). In the last two the
candidate chooses one of two topics. There are four criteria: the task,
expression, correctness, pronunciation with intonation. The tasks here are our
own; nothing is copied from telc.

The bot reads a transcript, so it cannot judge the fourth criterion and says so.
What can be measured is measured here: the length, the words, the long pauses,
and the best grade a talk that is too short can get.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field, replace
from itertools import pairwise

from bot.models.correction import (
    CheckResult,
    CorrectionType,
    load_json_object,
    parse_check_response,
)
from bot.providers.base import ProviderError
from bot.services.letters import MAX_ADVICE, MAX_CORRECTIONS, Mark, count_words, parse_mark, worst
from bot.services.limits import SpeechBudget
from bot.storage.repositories import MetricsRepository

logger = logging.getLogger(__name__)

MIN_SECONDS = 20
MAX_SECONDS = 240  # the longest part takes about three minutes
MIN_WORDS = 15
LONG_PAUSE_SECONDS = 3.0
TOPIC_LETTERS = "AB"


@dataclass(frozen=True)
class Part:
    id: str
    title: str
    minutes: int  # how long to speak, about
    preparation: int  # minutes
    instruction: str
    hint: str


PARTS = {
    part.id: part
    for part in (
        Part(
            "1",
            "Про роботу",
            2,
            0,
            "Розкажіть про роботу. На підготовку часу немає.",
            "Не працюєте? Розкажіть про навчання або колишню роботу.",
        ),
        Part(
            "2",
            "Власна думка",
            3,
            5,
            "Оберіть одну тему й висловіть свою думку.",
            "План: думка, два аргументи з прикладами, що кажуть інші, висновок.",
        ),
        Part(
            "3",
            "Власний досвід",
            2,
            3,
            "Оберіть одну тему й розкажіть про свій досвід.",
            "План: коли і де це було, що сталося, що ви відчували, чого навчилися.",
        ),
    )
}


@dataclass(frozen=True)
class Task:
    id: str
    topics: tuple[str, ...]  # one, or two to choose from

    @property
    def part(self) -> Part:
        return PARTS[self.id.partition("-")[0]]


def _tasks(part: str, rows) -> list[Task]:
    return [Task(f"{part}-{number}", tuple(topics)) for number, topics in enumerate(rows, 1)]


TASKS = {
    task.id: task
    for task in (
        *_tasks(
            "1",
            (
                ("Розкажіть про свою роботу: що ви робите, з ким працюєте, за що відповідаєте.",),
                ("Опишіть свій звичайний робочий день — від ранку до вечора.",),
                ("Розкажіть про свій відділ: хто в ньому працює і що він робить для компанії.",),
                ("Розкажіть про компанію, у якій працюєте: чим вона займається і хто її клієнти.",),
                ("Розкажіть про проєкт, над яким працюєте зараз: мета, команда, терміни.",),
                ("Поясніть новому колезі, що варто знати про вашу роботу в перші дні.",),
            ),
        ),
        *_tasks(
            "2",
            (
                (
                    "Чи варто дітям молодшого віку мати власний смартфон? Поясніть чому.",
                    "Чи зможуть електромобілі повністю замінити звичайні авто? Що для цього потрібно?",
                ),
                (
                    "Чи повинна вища освіта бути безкоштовною? Хто має за неї платити?",
                    "Як соціальні мережі змінюють дружбу?",
                ),
                (
                    "Чи потрібні офіси, якщо багато справ можна робити з дому?",
                    "Чи треба обмежити кількість туристів у популярних містах? Як саме?",
                ),
                (
                    "Чи варто все життя працювати на одному місці? Які тут переваги й недоліки?",
                    "Що краще допомагає довкіллю: штрафи чи заохочення?",
                ),
                (
                    "Чи можна добре вивчити мову без викладача?",
                    "Чи мають музеї бути безкоштовними для всіх?",
                ),
                (
                    "Чи потрібно людям старшого віку опановувати нові технології? Хто має їм допомагати?",
                    "Чи варто брати кредит на велику покупку?",
                ),
                (
                    "Що важливіше в роботі: висока зарплата чи приємний колектив?",
                    "Чи слід заборонити рекламу шкідливої їжі?",
                ),
                (
                    "Як штучний інтелект змінить роботу за десять років? Кому варто хвилюватися?",
                    "Де краще виховувати дітей: у місті чи в селі?",
                ),
            ),
        ),
        *_tasks(
            "3",
            (
                (
                    "Розкажіть, як ви вчили іноземну мову: що допомагало, що заважало, чого ви досягли.",
                    "Розкажіть про подорож, яку ви довго пам'ятатимете: куди, з ким, що сталося.",
                ),
                (
                    "Розкажіть про свою першу роботу: як ви її знайшли, що робили, чого навчилися.",
                    "Розкажіть про переїзд: чому ви переїхали, що було складно, як ви облаштувалися.",
                ),
                (
                    "Розкажіть про людину, яка вплинула на ваш вибір професії.",
                    "Розкажіть про свято, яке у вашій родині відзначають по-особливому.",
                ),
                (
                    "Розкажіть про рішення, яке змінило ваше життя: варіанти, сумніви, результат.",
                    "Розкажіть про захоплення, якому ви присвячуєте вільний час.",
                ),
                (
                    "Розкажіть про спільну роботу, яка вдалася або не вдалася: завдання, ролі, висновки.",
                    "Розкажіть про покупку, якою ви дуже задоволені або про яку пошкодували.",
                ),
                (
                    "Розкажіть про помилку, яка вас чогось навчила.",
                    "Розкажіть про знайомство, яке переросло в дружбу.",
                ),
                (
                    "Розкажіть, як ви готувалися до важливого іспиту або співбесіди.",
                    "Розкажіть, як ви комусь допомогли або як хтось допоміг вам.",
                ),
                (
                    "Розкажіть про звичку, якої ви позбулися або якої набули.",
                    "Розкажіть про місто, у якому вам добре жилося: люди, транспорт, улюблені місця.",
                ),
            ),
        ),
    )
}


def tasks_of(part_id: str) -> list[Task]:
    return [task for task in TASKS.values() if task.part.id == part_id]


def next_task(part_id: str, rng, seen: str = "") -> Task:
    """A random task of the part, not the one on the screen now."""
    pool = tasks_of(part_id)
    return rng.choice([task for task in pool if task.id != seen] or pool)


# --------------------------------------------------------------- recognition


# «е-е», «м-м-м», «ааа», «ем»: one vowel or a hum, not a word («мм» may be millimetres).
_FILLER = re.compile(
    r"([еэаио])(?:-?\1)+(?:-?м)*|у(?:-у)+|у{3,}|м(?:-м)+|м{3,}|[еэа]-?м+|[гх]м+", re.IGNORECASE
)
_CUT_OFF = re.compile(r"\w-{2,}\W*$|\w–\W*$")
_EDGES = re.compile(r"^\W+|\W+$")
# Before these a comma is usually in its place even without the pause.
_COMMA_WORDS = (
    "що щоб який яка яке які якого якої яких якому якій яким якими якщо коли де куди звідки хто чого чому "
    "бо тому але а проте однак ніж як мов наче хоча поки тобто наприклад"
)
_AFTER_COMMA = frozenset(_COMMA_WORDS.split())
# «яяя» is «я», «керуююю» is «керую», but «працюююю» is «працюю».
_DRAWLS = (
    (re.compile(r"([аеєиіїоуя])\1{2,}", re.IGNORECASE), r"\1"),
    (re.compile(r"([аеєиіїоуя])ю{3,}", re.IGNORECASE), r"\1ю"),
    (re.compile(r"ю{3,}"), "юю"),
)


def tidy(transcript: str) -> tuple[str, int]:
    """The transcript without fillers, drawn-out sounds and words cut off in the
    middle, and the number of fillers: a quoted mistake should not read «довів,
    е-е-е, клієнту»."""
    kept: list[str] = []
    fillers = 0
    gap = False  # was something taken out right before this word
    for token in transcript.split():
        bare = _EDGES.sub("", token).lower()
        filler = bool(_FILLER.fullmatch(bare))
        fillers += filler
        if filler or _CUT_OFF.search(token):
            if kept and token[-1] in ".!?…" and kept[-1][-1] not in ".!?…":
                kept[-1] = kept[-1].rstrip(",;:") + token[-1]  # the sentence still ends here
            gap = True
            continue
        if gap and kept:
            if bare and _EDGES.sub("", kept[-1]).lower() == bare:
                kept.pop()  # «ніж, е-е-е, ніж нам»: the same word again after the pause
            elif bare not in _AFTER_COMMA:
                kept[-1] = kept[-1].rstrip(",")  # «вони, е-е-е, отримують»: a comma of the pause
        kept.append(token)
        gap = False
    text = " ".join(kept)
    for drawl, usual in _DRAWLS:
        text = drawl.sub(usual, text)
    return text, fillers


@dataclass(frozen=True)
class Speech:
    text: str
    seconds: int
    pauses: int = 0  # LONG_PAUSE_SECONDS or longer, between words
    fillers: int = 0
    heard: str = ""  # word for word, as the recogniser wrote it

    @classmethod
    def of(cls, transcript: str, seconds: int, pauses: int) -> Speech:
        text, fillers = tidy(transcript)
        return cls(text, seconds, pauses, fillers, " ".join(transcript.split()))

    @property
    def words(self) -> int:
        return count_words(self.text)

    @property
    def pace(self) -> int:
        """Words per minute."""
        return round(self.words * 60 / max(1, self.seconds))


def long_pauses(times: list[tuple[float, float]]) -> int:
    return sum(1 for (_, end), (start, _) in pairwise(times) if start - end >= LONG_PAUSE_SECONDS)


class SpeechUnavailable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason  # "disabled" | "budget" | "provider" | "empty"


class SpeakingService:
    """Voice message -> transcript. Neither is written to disk or the database."""

    def __init__(self, recognizer, budget: SpeechBudget | None, metrics: MetricsRepository):
        self.recognizer = recognizer
        self.budget = budget
        self.metrics = metrics

    @property
    def enabled(self) -> bool:
        return self.recognizer is not None and self.budget is not None

    def has_room(self, user_id: int, seconds: int) -> bool:
        return self.enabled and self.budget.has_room(user_id, seconds)

    async def listen(self, user_id: int, audio: bytes, seconds: int) -> Speech:
        if not self.enabled:
            raise SpeechUnavailable("disabled")
        if not self.budget.has_room(user_id, seconds):
            raise SpeechUnavailable("budget")
        started = time.monotonic()
        try:
            text, times = await self.recognizer.transcribe(audio)
        except ProviderError:
            self.metrics.incr("provider_error.speech")
            raise SpeechUnavailable("provider") from None
        self.budget.spend(user_id, seconds)
        self.metrics.incr("source.speech", int((time.monotonic() - started) * 1000))
        speech = Speech.of(text, seconds, long_pauses(times))
        if speech.words < MIN_WORDS:
            raise SpeechUnavailable("empty")
        return speech


# ------------------------------------------------------------------- review


@dataclass(frozen=True)
class SpeechReview:
    task: Mark
    expression: Mark
    accuracy: Mark
    topic: str = ""  # "A" or "B" when there was a choice
    advice: tuple[str, ...] = ()
    check: CheckResult = field(default_factory=lambda: CheckResult(""))


def speech_prompt(task: Task, speech: Speech) -> str:
    topics = "\n".join(
        f"{letter}: {topic}" if len(task.topics) > 1 else topic
        for letter, topic in zip(TOPIC_LETTERS, task.topics, strict=False)
    )
    return (
        f"<part>{task.part.id}</part>\n<task>\n{task.part.instruction}\n{topics}\n</task>\n"
        f"<expected_seconds>{task.part.minutes * 60}</expected_seconds>\n"
        f"<seconds>{speech.seconds}</seconds>\n<words>{speech.words}</words>\n"
        f"<words_per_minute>{speech.pace}</words_per_minute>\n"
        f"<long_pauses>{speech.pauses}</long_pauses>\n<fillers>{speech.fillers}</fillers>\n"
        f"<transcript>\n{speech.text}\n</transcript>"
    )


def length_grade(part: Part, seconds: int) -> str:
    """The best grade for the task that a talk of this length can get. telc gives
    no such rule, it only says how long to speak: this one is our own."""
    share = seconds / (part.minutes * 60)
    if share < 0.5:
        return "C"
    return "B" if share < 0.75 else "A"


# Marks nobody can hear: a «mistake» in them was made by the recogniser, not by the speaker.
_NOT_SPOKEN = {CorrectionType.SPELLING, CorrectionType.PUNCTUATION}
_SILENT = re.compile(r"[^\w\s]|_")
# The model answers in Latin letters, but may slip into Cyrillic ones.
_LETTERS = {"A": "A", "B": "B", "А": "A", "Б": "B", "В": "B"}
_APOSTROPHES = re.compile(r"[’ʼ`´′]")


_DRAWN_OUT = re.compile(r"(\w)\1+")


def _as_heard(text: str) -> str:
    """Two texts that sound the same become equal: «яяя» is «я»."""
    plain = _SILENT.sub(" ", _APOSTROPHES.sub("'", text)).lower()
    return " ".join(_DRAWN_OUT.sub(r"\1", plain).split())


def parse_speech_review(raw: str, task: Task, speech: Speech) -> SpeechReview:
    data = load_json_object(raw)
    marks = {name: parse_mark(data.get(name)) for name in ("task", "expression", "accuracy")}
    limit = length_grade(task.part, speech.seconds)
    task_mark = Mark(worst(marks["task"].grade, limit), marks["task"].comment)

    topic = _LETTERS.get(str(data.get("topic") or "").strip().upper(), "") if len(task.topics) > 1 else ""
    advice = data.get("advice")
    advice = (
        [str(line).strip()[:300] for line in advice if str(line).strip()] if isinstance(advice, list) else []
    )

    check = parse_check_response(raw, speech.text, limit=30)
    heard = tuple(
        fix
        for fix in check.corrections
        if fix.type not in _NOT_SPOKEN and _as_heard(fix.original) != _as_heard(fix.replacement)
    )[:MAX_CORRECTIONS]
    check = replace(check, corrections=heard, corrected_text=check.corrected_text if heard else speech.text)
    return SpeechReview(
        task=task_mark,
        expression=marks["expression"],
        accuracy=marks["accuracy"],
        topic=topic,
        advice=tuple(advice[:MAX_ADVICE]),
        check=check,
    )
