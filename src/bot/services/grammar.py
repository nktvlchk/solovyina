"""Grammar sections of the class deck: the whole rule and its exercises.

A section is one card of the deck, plain Markdown that a person can read and
edit in the gist (see docs/deck.example.md):

    <!-- T050 -->
    📘 Давальний відмінок

    🔹 Коли вживаємо
    Відповідає на питання «кому?», «чому?».

    🔹 Закінчення в однині
    Чоловічий рід: -ові, -еві, -єві або -у, -ю: братові, брату.

    ✏️ Вставте слово
    1. Я подарував ___ книжку. (брат)
    ✅ братові | брату
    ❌ брата | братом
    💡 Брат — чоловічий рід: -ові або -у, обидві форми правильні.

    #розділ #відмінки #давальний

The kind tag #розділ marks a section. The bot gives sections T ids, and
drip.py does not send a card with #розділ to the class chat whatever its id.

Exercises come under one of three headings, which give their type:
«✏️ Оберіть форму», «✏️ Вставте слово», «✏️ Знайдіть помилку». An exercise
is a numbered line with the sentence (one ___ gap) and, in brackets, the word
in its dictionary form; then ✅ every right answer, ❌ wrong forms, 💡 why.
A «форма» exercise may have no sentence ("1. (Андрій)"). In a «помилка»
exercise the first wrong form stands in the sentence and the user taps it.

An exercise that does not hold together (no gap, no wrong form, a wrong form
that is also right…) is skipped, never shown; the rest of the section stays.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SECTION_TAG = "#розділ"
CASES = ("називний", "родовий", "давальний", "знахідний", "орудний", "місцевий", "кличний")

FORM, INSERT, ERROR = "форма", "вставити", "помилка"
KINDS = (FORM, INSERT, ERROR)
HEADINGS = {FORM: "✏️ Оберіть форму", INSERT: "✏️ Вставте слово", ERROR: "✏️ Знайдіть помилку"}
GAP = "___"

TITLE_MARK = "📘"
PART_MARK = "🔹"
EXERCISE_MARK = "✏️"
RIGHT_MARK, WRONG_MARK, WHY_MARK = "✅", "❌", "💡"

MAX_ANSWERS = 3  # right forms of one gap; with at least one wrong they fit four buttons
MAX_WRONG = 3
MAX_OPTION = 60
MAX_SENTENCE = 240
MAX_WHY = 240
MAX_HEADING = 60
MAX_PART = 3000  # a longer part of a rule is split into several, never cut
MAX_PARTS = 24
MAX_EXERCISES = 80

_RUSSIAN_ONLY = set("ыэёъ")
_GAP = re.compile(r"_{2,}")
_NUMBERED = re.compile(r"^\s*(\d+)[.)]\s*(.*)$")
_BASE = re.compile(r"^(.*?)\s*\(([^()]*)\)\s*$")
_SPLIT = re.compile(r"\s*\|\s*|\s+/\s+")
_WORD = re.compile(r"[\w'’ʼ\u0301-]+", re.UNICODE)
_LONG_ENDINGS = ("ові", "еві", "єві")


def fold(text: str) -> str:
    """Lower case, no stress marks, one kind of apostrophe, single spaces."""
    folded = text.lower().replace("\u0301", "").replace("’", "'").replace("ʼ", "'")
    return " ".join(folded.strip(" .,;:!?").split())


def ukrainian(text: str) -> bool:
    return not any(char in _RUSSIAN_ONLY for char in text.lower())


_DASHES = re.compile(r"^-{3,}$")


def deck_safe(text: str) -> str:
    """Text that cannot break the deck file: no HTML comments (the card ids
    and the CARDS markers are comments)."""
    return text.replace("<!--", "").replace("-->", "→")


def one_line(value: object, limit: int) -> str:
    return " ".join(deck_safe(str(value or "")).split())[:limit].strip()


def text_block(value: object) -> str:
    """Several lines kept as lines, spaces collapsed, at most one empty line in
    a row. A line of dashes would end the card in the deck file: it goes."""
    lines: list[str] = []
    for raw in deck_safe(str(value or "")).replace("\r", "").split("\n"):
        line = " ".join(raw.split())
        if _DASHES.fullmatch(line):
            continue
        if line or (lines and lines[-1]):
            lines.append(line)
    return "\n".join(lines).strip()


def split_text(text: str, limit: int) -> list[str]:
    """Pieces of at most `limit` characters, cut between lines, or between
    words inside a line that is longer than that. Nothing is dropped."""
    pieces: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            cut = line.rfind(" ", 0, limit)
            cut = cut if cut > 0 else limit
            if current:
                pieces.append(current)
                current = ""
            pieces.append(line[:cut].rstrip())
            line = line[cut:].lstrip()
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            pieces.append(current)
            current = line
        else:
            current = candidate
    if current.strip():
        pieces.append(current)
    return [piece.strip("\n") for piece in pieces if piece.strip()]


def _parallel_word(one: str, other: str) -> bool:
    for long, short in ((one, other), (other, one)):
        for ending in _LONG_ENDINGS:
            stem = long[: -len(ending)]
            if long.endswith(ending) and len(stem) >= 2 and short in (stem + "у", stem + "ю"):
                return True
    return False


def parallel(one: str, other: str) -> bool:
    """True for the two forms that are both right in the dative (and the
    locative) of masculine nouns: братові / брату, учневі / учню,
    Андрієві / Андрію, also inside a phrase («моєму братові» / «моєму брату»).
    Such a form is never offered as a wrong option."""
    first, second = fold(one).split(), fold(other).split()
    if len(first) != len(second) or first == second:
        return False
    return all(a == b or _parallel_word(a, b) for a, b in zip(first, second, strict=True))


@dataclass(frozen=True)
class Exercise:
    kind: str
    sentence: str  # with one ___ gap; may be empty for FORM
    base: str  # the word in its dictionary form; may be empty for ERROR
    answers: tuple[str, ...]
    wrong: tuple[str, ...]
    why: str = ""

    def filled(self, word: str) -> str:
        return self.sentence.replace(GAP, word, 1)

    @property
    def key(self) -> str:
        """What makes two exercises the same one. A form without a sentence
        ("Андрій") is told apart by its answers: the dative and the vocative
        of one name are two exercises."""
        parts = [self.kind, fold(self.sentence), fold(self.base)]
        if not self.sentence:
            parts += sorted(fold(answer) for answer in self.answers)
        return "|".join(parts)


def _forms(values, limit: int) -> list[str]:
    """Distinct forms; "братові | брату" in one string is two forms, as in the deck file."""
    forms: list[str] = []
    for value in (piece for raw in values or () for piece in _SPLIT.split(str(raw or ""))):
        form = one_line(value, MAX_OPTION + 1)
        if not form or len(form) > MAX_OPTION or GAP in form or "_" in form:
            continue
        if fold(form) and fold(form) not in {fold(seen) for seen in forms}:
            forms.append(form)
    return forms[:limit]


def make_exercise(
    kind: str,
    sentence: object,
    base: object,
    answers,
    wrong,
    why: object = "",
    *,
    need_why: bool = False,
) -> Exercise | None:
    """A checked exercise, or None when it does not hold together.

    A wrong form equal to a right one, or a parallel right form (учню next to
    учневі), is dropped from the wrong forms; an exercise left without any
    wrong form is dropped whole."""
    if kind not in KINDS:
        return None
    sentence = _GAP.sub(GAP, one_line(sentence, MAX_SENTENCE + 1))
    base = one_line(base, MAX_OPTION + 1)
    why = one_line(why, MAX_WHY + 1)
    if len(sentence) > MAX_SENTENCE or len(base) > MAX_OPTION or len(why) > MAX_WHY:
        return None
    gaps = sentence.count(GAP)
    if kind == FORM and sentence and gaps != 1:
        return None
    if kind != FORM and gaps != 1:
        return None
    if kind in (FORM, INSERT) and not base:
        return None
    if need_why and not why:
        return None
    right = _forms(answers, MAX_ANSWERS + 1)
    if not right or len(right) > MAX_ANSWERS:
        return None
    folded = {fold(form) for form in right}
    bad = [
        form
        for form in _forms(wrong, 10)
        if fold(form) not in folded and not any(parallel(form, answer) for answer in right)
    ][:MAX_WRONG]
    if not bad:
        return None
    # A person may write the hint or the "why" with a Russian word («билет»):
    # that is the point of an exercise on calques. From the model it is an error.
    checked = (sentence, *right, *bad, *((base, why) if need_why else ()))
    if not all(ukrainian(text) for text in checked):
        return None
    return Exercise(kind, sentence, base, tuple(right), tuple(bad), why)


@dataclass(frozen=True)
class Section:
    title: str
    parts: tuple[tuple[str, str], ...] = ()  # (heading, text); the first heading may be ""
    exercises: tuple[Exercise, ...] = ()
    tags: tuple[str, ...] = field(default=())  # topic hashtags without "#": ("відмінки", "давальний")


def _hashtags(line: str) -> list[str] | None:
    words = line.split()
    if words and all(word.startswith("#") for word in words):
        return [word.lower().rstrip(".,;:") for word in words]
    return None


def is_section(text: str) -> bool:
    """A card is a section when its tag line (the last one) has #розділ."""
    return SECTION_TAG in last_tags(text)


def last_tags(text: str) -> list[str]:
    """The hashtags of the last line, if it holds nothing else."""
    for line in reversed(text.strip().splitlines()):
        if line.strip():
            return _hashtags(line.strip()) or []
    return []


def _exercise_lines(kind: str, lines: list[str]) -> Exercise | None:
    head = _NUMBERED.match(lines[0])
    rest = head.group(2).strip() if head else ""
    match = _BASE.match(rest)
    sentence, base = (match.group(1), match.group(2)) if match else (rest, "")
    answers: list[str] = []
    wrong: list[str] = []
    why = ""
    for line in lines[1:]:
        if line.startswith(RIGHT_MARK):
            answers += _SPLIT.split(line[len(RIGHT_MARK) :].strip())
        elif line.startswith(WRONG_MARK):
            wrong += _SPLIT.split(line[len(WRONG_MARK) :].strip())
        elif line.startswith(WHY_MARK):
            why = f"{why} {line[len(WHY_MARK) :].strip()}".strip()
    return make_exercise(kind, sentence, base, answers, wrong, why)


def _without_mark(heading: str) -> str:
    return fold(heading.replace(EXERCISE_MARK[0], "").replace("\ufe0f", ""))


def _kind_of(heading: str) -> str:
    folded = _without_mark(heading)
    for kind, text in HEADINGS.items():
        if folded == _without_mark(text):
            return kind
    if "помилк" in folded:
        return ERROR
    if "форм" in folded:
        return FORM
    return INSERT


def parse_section(text: str) -> Section | None:
    """The section in a card's text, or None if the card is not a section."""
    if not is_section(text):
        return None
    lines = [line.rstrip() for line in text.strip().splitlines()]
    tags = tuple(
        tag[1:] for tag in (_hashtags(lines[-1].strip()) or []) if tag != SECTION_TAG and len(tag) > 1
    )
    body = lines[:-1]
    title = ""
    while body and not title:
        title = body.pop(0).strip().lstrip(TITLE_MARK).strip()
    parts: list[tuple[str, list[str]]] = []
    exercises: list[Exercise] = []
    kind: str | None = None  # None while reading the rule
    block: list[str] = []

    def close_block() -> None:
        if kind is not None and block:
            exercise = _exercise_lines(kind, block)
            if exercise is not None:
                exercises.append(exercise)
        block.clear()

    for raw in body:
        line = raw.strip()
        if line.startswith(PART_MARK):
            close_block()
            kind = None
            parts.append((line[len(PART_MARK) :].strip(), []))
        elif line.startswith(EXERCISE_MARK[0]):  # with or without the emoji selector
            close_block()
            kind = _kind_of(line)
        elif kind is None:
            if not parts:
                parts.append(("", []))
            parts[-1][1].append(line)
        elif _NUMBERED.match(line):
            close_block()
            block.append(line)
        elif line and block:
            block.append(line)
    close_block()
    cleaned = tuple((heading, text_block("\n".join(part))) for heading, part in parts)
    cleaned = tuple((heading, text) for heading, text in cleaned if text)
    if not title:
        return None
    return Section(title, cleaned, tuple(exercises), tags)


def split_sections(text: str) -> list[str]:
    """The sections of one file: they are separated by a line of dashes, as in the deck."""
    chunks = re.split(r"\n-{3,}[ \t]*\n", "\n" + text.replace("\r\n", "\n") + "\n")
    return [chunk.strip() for chunk in chunks if chunk.strip()]


def exercise_numbers(text: str) -> list[int]:
    """Numbers of all exercises written in a section's text, good or not."""
    numbers: list[int] = []
    inside = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith(PART_MARK):
            inside = False
        elif line.startswith(EXERCISE_MARK[0]):
            inside = True
        elif inside and (match := _NUMBERED.match(line)):
            numbers.append(int(match.group(1)))
    return numbers


def render_section(section: Section) -> str:
    """The card text, without the id comment."""
    lines = [f"{TITLE_MARK} {section.title}"]
    for heading, text in section.parts:
        lines.append("")
        if heading:
            lines.append(f"{PART_MARK} {heading}")
        lines.append(text)
    kind = None
    for number, exercise in enumerate(section.exercises, 1):
        if exercise.kind != kind:
            kind = exercise.kind
            lines += [HEADINGS[kind]] if not lines[-1] else ["", HEADINGS[kind]]
        head = f"{number}. {exercise.sentence}".rstrip()
        if exercise.base or head.endswith(")"):
            head += f" ({exercise.base})"  # "()" keeps a sentence's own brackets from reading as the word
        lines += [
            head,
            f"{RIGHT_MARK} " + " | ".join(exercise.answers),
            f"{WRONG_MARK} " + " | ".join(exercise.wrong),
        ]
        if exercise.why:
            lines.append(f"{WHY_MARK} {exercise.why}")
        lines.append("")
    while lines and not lines[-1]:
        lines.pop()
    tags = " ".join([SECTION_TAG, *(f"#{tag}" for tag in section.tags)])
    return "\n".join([*lines, "", tags])
