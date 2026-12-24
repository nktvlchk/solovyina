"""🎧 Аудіювання B2: tasks in the format of the telc B2 listening test.

About 20 minutes, two parts, 3 points for an answer, 45 of the 180 points:
  1. the news on the radio: five pieces and a statement about each;
  2. an interview and ten statements about it, in the order of the talk.
A statement is either right or wrong. At the exam a recording is played once.
The texts are our own (see hearing_texts.py), the voice is synthesised
(see recorder.py).

The answers travel in the buttons as a line of marks, one per statement:
"t" right, "f" wrong, "-" not answered yet.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from bot.services.exam_tasks import pick_next
from bot.services.hearing_texts import HOST, HOST_NAME, INTERVIEWS, NEWS

MINUTES = 20
RIGHT, WRONG, EMPTY = "t", "f", "-"


@dataclass(frozen=True)
class Part:
    id: str
    title: str
    seconds: int  # to read the statements before the recording


PARTS = {part.id: part for part in (Part("1", "Новини", 30), Part("2", "Інтерв'ю", 60))}


@dataclass(frozen=True)
class Turn:
    text: str
    speaker: str = ""  # only in an interview
    low: bool = False  # the voice of the host, to tell the two apart


@dataclass(frozen=True)
class Statement:
    text: str
    right: bool
    reason: str


@dataclass(frozen=True)
class Task:
    id: str
    speech: tuple[Turn, ...]
    statements: tuple[Statement, ...]
    title: str = ""  # of an interview

    @property
    def part(self) -> Part:
        return PARTS[self.id.partition("-")[0]]

    @property
    def variant(self) -> int:
        return int(self.id.partition("-")[2])

    @property
    def size(self) -> int:
        return len(self.statements)

    @property
    def version(self) -> str:
        """Changes with the words: a recording of the old text is not played."""
        words = "\n".join(f"{turn.low}:{turn.text}" for turn in self.speech)
        return hashlib.sha256(words.encode()).hexdigest()[:12]

    def key(self, number: int) -> str:
        """Of the stored result of one statement."""
        return f"hearing:{self.id}:{number}"


def _news(task_id: str) -> Task:
    pieces, statements = NEWS[task_id]
    return Task(task_id, tuple(Turn(piece) for piece in pieces), _statements(statements))


def _interview(task_id: str) -> Task:
    title, guest, turns, statements = INTERVIEWS[task_id]
    speech = tuple(Turn(text, HOST_NAME if who == HOST else guest, who == HOST) for who, text in turns)
    return Task(task_id, speech, _statements(statements), title)


def _statements(rows: tuple[tuple[str, bool, str], ...]) -> tuple[Statement, ...]:
    return tuple(Statement(*row) for row in rows)


TASKS = {task.id: task for task in (*map(_news, NEWS), *map(_interview, INTERVIEWS))}


def tasks_of(part_id: str) -> list[Task]:
    return [task for task in TASKS.values() if task.part.id == part_id]


def next_task(part_id: str, stats: dict, seen: str = "") -> Task:
    return pick_next(tasks_of(part_id), stats, seen)


def are_marks(task: Task, marks: str) -> bool:
    return len(marks) == task.size and set(marks) <= {RIGHT, WRONG, EMPTY}


def put_mark(marks: str, number: int, mark: str) -> str:
    return f"{marks[:number]}{mark}{marks[number + 1 :]}"


def unanswered(marks: str) -> list[int]:
    """Numbers as the reader sees them, from 1."""
    return [number for number, mark in enumerate(marks, 1) if mark == EMPTY]


def score(task: Task, marks: str) -> list[bool]:
    return [
        mark == (RIGHT if statement.right else WRONG)
        for mark, statement in zip(marks, task.statements, strict=True)
    ]
