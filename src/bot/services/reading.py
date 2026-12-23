"""📰 Читання B2: tasks in the format of the telc B2 reading test.

40 minutes, three parts of five questions, 3 points each, 45 of the 180 points:
  1. five short passages and ten headings: find the heading of each;
  2. five short passages with three headings each;
  3. an article and five sentences to finish, three endings each.
The texts are our own (see reading_texts.py).

A question has exactly one right option, so the bot checks it itself; no model
is asked. The answers given so far travel in the buttons, not in memory: an
update of the bot in the middle of a task loses nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

from bot.services.reading_texts import ARTICLES, CHOICES, HEADINGS

POINTS = 3
MINUTES = 40
LETTERS = "abcdefghij"
_ALPHABET = "абвгґдеєжзиіїйклмнопрстуфхцчшщьюя"
_ORDER = {letter: index for index, letter in enumerate(_ALPHABET)}


@dataclass(frozen=True)
class Part:
    id: str
    title: str
    instruction: str


PARTS = {
    part.id: part
    for part in (
        Part("1", "Заголовки", "Прочитайте текст і оберіть заголовок зі списку. П'ять заголовків зайві."),
        Part("2", "Один із трьох", "Прочитайте текст і оберіть заголовок, який передає головну думку."),
        Part("3", "Стаття", "Прочитайте статтю, а потім закінчіть речення так, щоб вони їй відповідали."),
    )
}


@dataclass(frozen=True)
class Question:
    text: str  # a passage, or the beginning of a sentence
    options: tuple[str, ...]
    right: int
    reason: str


@dataclass(frozen=True)
class Task:
    id: str
    questions: tuple[Question, ...]
    title: str = ""  # of the article
    article: tuple[str, ...] = ()

    @property
    def part(self) -> Part:
        return PARTS[self.id.partition("-")[0]]

    @property
    def variant(self) -> int:
        return int(self.id.partition("-")[2])

    @property
    def size(self) -> int:
        return len(self.questions)

    def key(self, number: int) -> str:
        """Of the stored result of one question."""
        return f"reading:{self.id}:{number}"


def _alphabetical(text: str) -> list[int]:
    return [_ORDER.get(letter, -1) for letter in text.lower()]


def _headings(task_id: str) -> Task:
    passages, extra = HEADINGS[task_id]
    options = tuple(sorted([heading for heading, _, _ in passages] + list(extra), key=_alphabetical))
    return Task(
        task_id,
        tuple(Question(text, options, options.index(heading), reason) for heading, reason, text in passages),
    )


def _question(text: str, marked: tuple[str, ...], reason: str) -> Question:
    right = [index for index, option in enumerate(marked) if option.startswith("+")]
    if len(right) != 1:
        raise ValueError("exactly one option must be marked as right")
    return Question(text, tuple(option.removeprefix("+") for option in marked), right[0], reason)


TASKS = {
    task.id: task
    for task in (
        *(_headings(task_id) for task_id in HEADINGS),
        *(Task(task_id, tuple(_question(*row) for row in rows)) for task_id, rows in CHOICES.items()),
        *(
            Task(task_id, tuple(_question(*row) for row in rows), title, article)
            for task_id, (title, article, rows) in ARTICLES.items()
        ),
    )
}


def tasks_of(part_id: str) -> list[Task]:
    return [task for task in TASKS.values() if task.part.id == part_id]


def read_answers(task: Task, letters: str) -> list[int] | None:
    """The options behind the letters of a button. None: not from this task."""
    if len(letters) > len(task.questions):
        return None
    answers = [LETTERS.find(letter) for letter in letters]
    if any(
        not 0 <= answer < len(question.options)
        for answer, question in zip(answers, task.questions, strict=False)
    ):
        return None
    return answers


def score(task: Task, answers: list[int]) -> list[bool]:
    return [answer == question.right for answer, question in zip(answers, task.questions, strict=True)]


def is_done(task: Task, stats: dict) -> bool:
    return all(task.key(number) in stats for number in range(task.size))


def next_task(part_id: str, stats: dict, seen: str = "") -> Task:
    return pick(tasks_of(part_id), stats, seen)


def pick(pool: list, stats: dict, seen: str = ""):
    """The first task not done yet, or the one after `seen` when all are."""
    fresh = [task for task in pool if task.id != seen and not is_done(task, stats)]
    if fresh:
        return fresh[0]
    ids = [task.id for task in pool]
    return pool[(ids.index(seen) + 1) % len(pool)] if seen in ids else pool[0]
