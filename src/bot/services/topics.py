"""Practice by topic: the class deck and the user's own words and mistakes.

The class deck (the private gist that drip.py and /learn use) is read as it
is; nothing from it is written to SQLite. A word or a rule becomes a quiz
item with a short hash as its key, and only that key and the right/wrong
counts are stored per user.

The menu has sections, each item belongs to exactly one (see `Scope`):
  * words of the class, by topic (#медицина);
  * grammar of the class, by topic, with the cases one level deeper
    (відмінки > давальний), and the rules themselves to read;
  * the user's own words (📌) and confirmed mistakes (✅ Це помилка).

What a card gives:
  * a vocabulary card ("1. лі́кар — людина, яка лікує.") gives one item per
    numbered line;
  * a rule card gives one item when it has a "❌ … / ✅ …" pair;
  * a grammar section (#розділ, see services/grammar.py) gives its rule to
    read, in parts, and one item per exercise. An exercise may have several
    right answers (учневі and учню): each of them counts;
  * the topic is the card's first hashtag other than #слова / #правило / #розділ.
Repeats of old cards (ids P01, P02, …) are copies and are skipped.

A session starts with something the user already got right (or the easiest
thing there is), then the words they missed, then new ones, then the ones
they know, oldest first. Answers are one tap: 2–4 options.
"""

from __future__ import annotations

import hashlib
import html
import random
import re
import time
from dataclasses import dataclass, replace

from bot.language import Lang, detect_language
from bot.services import grammar
from bot.services.card_repair import without_stray_code
from bot.services.review import ASK_SAY
from bot.storage.repositories import Card, ItemStats

SESSION_SIZE = 8
SHORT_SESSION = 5  # first time, or back after a long pause
MASTERED_STREAK = 2  # right answers in a row
NO_TOPIC = "інше"
KIND_TAGS = frozenset({"#слова", "#правило", grammar.SECTION_TAG})
MY_WORDS = "Мої слова"  # with a space: a hashtag can never be the same
MY_MISTAKES = "Мої помилки"
CASES_TOPIC = "відмінки"
CASES = grammar.CASES
LETTERS = ("А", "Б", "В", "Г")
POLL_OPTION_LIMIT = 100
POLL_QUESTION_LIMIT = 300
POLL_EXPLANATION_LIMIT = 200
BUTTON_LIMIT = 24  # a longer option is cut on a phone: list it in the text instead
OWN_NOTE_LIMIT = 160

_VOCAB = re.compile(r"^\s*\d+[.)]\s+(.+?)\s+[—–-]\s+(.+?)\s*$")
_LEGACY_ID = re.compile(r"^[RVP]\d+\s+·\s+")
_TITLE_MARKS = "🧠📚📘🔤 "
_REPEAT_MARK = "🔁 Повторюємо складне"
_DECLENSION = re.compile(r"відмін(ок|к|ю)")  # not "відмінність"
_CASE_STEMS = {name[:-2]: name for name in CASES}  # давальн(ий), давальн(ого)…

# Everyday pairs that fill the wrong options while a personal list is short.
_FILLERS = (
    ("тиждень", "неделя"),
    ("чекати", "ждать"),
    ("шукати", "искать"),
    ("запитувати", "спрашивать"),
    ("зустріти", "встретить"),
    ("мріяти", "мечтать"),
    ("гарний", "красивый"),
    ("корисний", "полезный"),
    ("швидкий", "быстрый"),
    ("цікавий", "интересный"),
    ("дешевий", "дешёвый"),
    ("подорож", "путешествие"),
    ("цукор", "сахар"),
    ("олівець", "карандаш"),
    ("парасолька", "зонт"),
    ("сорочка", "рубашка"),
    ("черга", "очередь"),
    ("відпустка", "отпуск"),
    ("посмішка", "улыбка"),
    ("шкарпетки", "носки"),
    ("помилка", "ошибка"),
    ("гроші", "деньги"),
    ("дозвілля", "досуг"),
    ("незабаром", "скоро"),
    ("на жаль", "к сожалению"),
    ("мені байдуже", "мне всё равно"),
    ("доброго ранку", "доброе утро"),
    ("у жодному разі", "ни в коем случае"),
    ("зачекайте хвилинку", "подождите минутку"),
    ("не варто хвилюватися", "не стоит волноваться"),
    ("коли починається вистава", "когда начинается спектакль"),
    ("мені треба купити квитки", "мне нужно купить билеты"),
    ("я сьогодні трохи запізнюся", "я сегодня немного опоздаю"),
    ("давайте зустрінемось біля входу", "давайте встретимся у входа"),
    ("я вже третій день шукаю ключі", "я уже третий день ищу ключи"),
)


# Small topics of the class deck shown inside a bigger one, so that the menu
# has a few full topics and not dozens of five-word ones. The deck keeps its
# hashtags; a new lesson with an old hashtag lands in the same place.
SAME_TOPIC = {
    "люди": "людина",
    "професії": "робота",
    "свята": "традиції",
    "література": "культура",
    "україна": "культура",
    "довкілля": "природа",
    "осінь": "природа",
    "зима": "природа",
    "пори_року": "час",
    "місяці": "час",
    "дні_тижня": "час",
    "рух": "дії",
    "здоров'я": "медицина",
    "предмети": "побут",
    "стани": "почуття",
    "ознаки": "оцінка",
    "обставини": "прислівники",
    "частотність": "прислівники",
    "інформація": "навчання",
    "мовлення": "навчання",
    "текст": "навчання",
    "основна_лексика": "лексика",
}
# The same for short rule cards, where the deck has the section they belong to.
RULE_HOME = {
    "порівняння": ("прикметники", "ступені"),
    "фемінітиви": ("іменники", "фемінітиви"),
    "час": ("числівники", "котра_година"),
    "кальки": ("лексика", "антисуржик"),
    "граматика": ("дієслова", "теперішній_час"),
    "керування": (CASES_TOPIC,),
    "чергування": (CASES_TOPIC,),
    "абетка": ("правопис",),
}


# Old short rule cards of the class deck that say nothing its full sections do
# not say. 📖 Правила skips them when the topic has a section. They stay in the
# deck, because the class chat still gets them by their place in the queue, and
# their example pairs are still asked.
REPEATED_RULES = frozenset(
    f"R{number:02}"
    for number in (
        *(9, 11, 12, 14, 15, 17, 18, 20, 28, 29, 30, 31, 32, 33, 35, 37, 38, 41, 42, 47, 48),
        *(51, 52, 53, 56, 57, 59, 64, 65, 67, 68, 69, 70, 71, 73, 74, 76, 77, 79, 80, 82, 83),
        *(85, 88, 89, 90, 93, 94, 95, 97, 98, 99, 106, 111, 112, 116, 117, 118),
    )
)


def topic_name(tag: str) -> str:
    """The topic a hashtag is shown under."""
    tag = tag.replace("’", "'").replace("ʼ", "'")
    return SAME_TOPIC.get(tag, tag)


def norm(text: str) -> str:
    folded = text.lower().replace("\u0301", "").replace("’", "'").replace("ʼ", "'")
    return " ".join(folded.strip(" .,;:!?").split())


def _key(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


_WORD = re.compile(r"[\w'’ʼ\u0301-]+", re.UNICODE)


def _stems(word: str) -> list[str]:
    """Roots of a word or phrase, enough to spot it inside an explanation."""
    stems = []
    for token in _WORD.findall(norm(word)):
        token = token.strip("'-")
        if len(token) >= 4:
            stems.append(token[: max(4, len(token) - 3)])
    return stems


def gives_away(word: str, note: str) -> bool:
    """True when the explanation contains the word itself (or its root)."""
    stems = _stems(word)
    return any(token.startswith(stem) for token in _WORD.findall(norm(note)) for stem in stems)


def masked_note(word: str, note: str) -> str:
    """The explanation with the word (and words of its root) replaced by "…"."""
    stems = _stems(word)
    if not stems:
        return note

    def hide(match: re.Match) -> str:
        token = norm(match.group(0)).strip("'-")
        return "…" if any(token.startswith(stem) for stem in stems) else match.group(0)

    return _WORD.sub(hide, note)


def _has_hint(word: str, note: str) -> bool:
    """Something is left to guess from once the word itself is hidden."""
    return any(len(token) >= 3 for token in _WORD.findall(masked_note(word, note).replace("…", " ")))


@dataclass(frozen=True)
class VocabItem:
    key: str
    topic: str
    word: str
    note: str
    # The user's own word: `translated` when the note is its translation, not a
    # definition in Ukrainian; `card_id` is its row in the personal deck.
    own: bool = False
    translated: bool = False
    example: str = ""
    card_id: int = 0

    @property
    def section(self) -> str:
        return OWN_WORDS if self.own else WORDS

    @property
    def path(self) -> tuple[str, ...]:
        return () if self.own else (self.topic,)


@dataclass(frozen=True)
class RuleItem:
    key: str
    topic: str
    title: str
    body: str
    wrong: str
    right: str
    tags: tuple[str, ...] = ()
    own: bool = False
    card_id: int = 0
    # A grammar section: its rule in parts, (heading, text), and how many exercises it has.
    parts: tuple[tuple[str, str], ...] = ()
    exercises: int = 0
    sub: str = ""  # its subtopic: «наказовий_спосіб» inside «дієслова»
    full: str = ""  # a short card as written, with every ✅ and ❌ line, to read in 📖
    card: str = ""  # its id in the class deck: R14

    @property
    def section(self) -> str:
        return OWN_MISTAKES if self.own else GRAMMAR

    @property
    def path(self) -> tuple[str, ...]:
        return () if self.own else grammar_path(self)


@dataclass(frozen=True)
class ExerciseItem:
    """One exercise of a grammar section of the class deck."""

    key: str
    topic: str
    title: str  # the section's title
    exercise: grammar.Exercise
    tags: tuple[str, ...] = ()
    sub: str = ""
    own = False  # never the user's own

    @property
    def section(self) -> str:
        return GRAMMAR

    @property
    def path(self) -> tuple[str, ...]:
        return grammar_path(self)


Item = VocabItem | RuleItem | ExerciseItem

# Sections of the menu.
WORDS, GRAMMAR, OWN_WORDS, OWN_MISTAKES, ALL = "w", "g", "mw", "mm", "all"


@dataclass(frozen=True)
class Scope:
    """What to practise: a section, or a topic (and a subtopic) inside it."""

    section: str = ALL
    path: tuple[str, ...] = ()

    def has(self, item: Item) -> bool:
        if self.section == ALL:
            return True
        return item.section == self.section and item.path[: len(self.path)] == self.path

    @property
    def id(self) -> str:
        """Short id for callback_data: the same after a restart."""
        return _key("scope", self.section, *self.path)[:10]

    @property
    def round(self) -> str:
        """Key of the round in SQLite. Word topics keep the key they always had."""
        if self.section == ALL:
            return round_key(None)
        if self.section == WORDS and len(self.path) == 1:
            return round_key(self.path[0])
        return round_key("/".join((self.section, *self.path)))


def grammar_path(item: RuleItem | ExerciseItem) -> tuple[str, ...]:
    """(topic,) or, for a rule about one case, ("відмінки", "давальний").

    The case comes from a hashtag, or from the title of a rule that is about
    cases ("Давальний відмінок: учневі"). Any other topic has a second level
    where the deck has a grammar section for it (see `_subtopic`):
    ("дієслова", "наказовий_спосіб")."""
    if item.sub:
        return (item.topic, item.sub)
    for tag in item.tags:
        if tag in CASES:
            return (CASES_TOPIC, tag)
    title = norm(item.title)
    if CASES_TOPIC not in item.tags and not _DECLENSION.search(title):
        return (item.topic,)
    for word in _WORD.findall(title):
        for stem, name in _CASE_STEMS.items():
            if word.startswith(stem):
                return (CASES_TOPIC, name)
    return (CASES_TOPIC,)


def subtopics(scope: Scope, items: list[Item]) -> list[Scope]:
    """One level deeper: newest lesson first, the cases in their usual order."""
    depth = len(scope.path)
    last_seen: dict[tuple[str, ...], int] = {}
    for index, item in enumerate(items):
        if scope.has(item) and len(item.path) > depth:
            last_seen[item.path[: depth + 1]] = index

    def order(path: tuple[str, ...]) -> tuple:
        name = path[-1]
        seen = last_seen[path] if depth else -last_seen[path]  # inside a topic: as in a textbook
        return (name == NO_TOPIC, CASES.index(name) if name in CASES and depth else -1, seen)

    return [Scope(scope.section, path) for path in sorted(last_seen, key=order)]


def find_scope(scope_id: str, items: list[Item]) -> Scope | None:
    """The scope behind a button, if it still exists."""
    found = [Scope(name) for name in (ALL, WORDS, GRAMMAR, OWN_WORDS, OWN_MISTAKES)]
    for item in items:
        found += [Scope(item.section, item.path[:depth]) for depth in range(1, len(item.path) + 1)]
    return next((scope for scope in found if scope.id == scope_id), None)


def _topic(text: str) -> str:
    for word in text.split():
        if word.startswith("#"):
            tag = word.lower().rstrip(".,;:")
            if tag not in KIND_TAGS and len(tag) > 1:
                return topic_name(tag[1:])
    return NO_TOPIC


def _title(first_line: str) -> str:
    return _LEGACY_ID.sub("", first_line.strip().lstrip(_TITLE_MARKS)).strip()


def _tags(text: str) -> tuple[str, ...]:
    tags = (word.lower().rstrip(".,;:") for word in text.split() if word.startswith("#"))
    return tuple(tag[1:] for tag in tags if tag not in KIND_TAGS and len(tag) > 1)


def _rule(text: str, topic: str) -> RuleItem | None:
    """A rule card. Without a ❌/✅ pair it can be read but not asked."""
    lines = [line.strip() for line in text.splitlines()]
    wrong = next((line[1:].strip() for line in lines if line.startswith("❌")), "")
    right = next((line[1:].strip() for line in lines if line.startswith("✅")), "")
    if not wrong or not right or norm(wrong) == norm(right):
        if "#правило" not in text.lower():
            return None
        wrong = right = ""
    content = [line for line in lines if line]
    title = _title(content[0]) if content else ""
    body = " ".join(
        line
        for line in content[1:]
        if not line.startswith(("❌", "✅", "#")) and not line.startswith(_REPEAT_MARK)
    )
    full = "\n".join(line for line in content[1:] if not line.startswith(("#", _REPEAT_MARK)))
    if not title or not (full or right):
        return None
    key = _key("r", norm(title), norm(right))
    return RuleItem(key, topic, title, body, wrong, right, _tags(text), full=full)


def extract_rules(cards) -> list[RuleItem]:
    """Every rule of the deck to read, also those without an example pair, but
    not the old short ones that a full section of the same topic repeats."""
    rules = [item for item in _extract(cards) if isinstance(item, RuleItem)]
    full = {rule.path[:1] for rule in rules if rule.parts}
    return [rule for rule in rules if rule.card not in REPEATED_RULES or rule.path[:1] not in full]


def extract_items(cards) -> list[Item]:
    """Quiz items from drip.Card objects, newest card last, one item per key."""
    return [item for item in _extract(cards) if not isinstance(item, RuleItem) or item.right]


def _subtopic(tags: tuple[str, ...], known=None) -> str:
    """The second hashtag names a subtopic: #дієслова #наказовий_спосіб. A short
    rule card gets one only when a section has the same pair (`known`)."""
    if len(tags) < 2 or tags[1] in CASES or (known is not None and tags[:2] not in known):
        return ""
    return tags[1]


def _section_items(card, section: grammar.Section) -> list[Item]:
    """The section's rule (to read, if it has one) and one item per exercise."""
    topic = section.tags[0] if section.tags else NO_TOPIC
    sub = _subtopic(section.tags)
    rule = RuleItem(
        _key("s", str(card.id)),
        topic,
        section.title,
        "",
        "",
        "",
        section.tags,
        parts=section.parts,
        exercises=len(section.exercises),
        sub=sub,
    )
    found: list[Item] = [rule] if section.parts else []
    path = "/".join(grammar_path(rule))
    for exercise in section.exercises:
        key = _key("x", path, exercise.key)
        found.append(ExerciseItem(key, topic, section.title, exercise, section.tags, sub))
    return found


def _extract(cards) -> list[Item]:
    found: dict[str, Item] = {}
    for card in cards:
        if str(card.id).startswith("P"):
            continue
        text = card.text
        if text.startswith(_REPEAT_MARK):
            continue
        if grammar.is_section(text):
            section = grammar.parse_section(text)
            for item in _section_items(card, section) if section is not None else []:
                found.pop(item.key, None)  # the newest card wins, and moves to the end
                found[item.key] = item
            continue
        topic = _topic(text)
        words = [m for m in (_VOCAB.match(line) for line in text.splitlines()) if m]
        if words:
            for match in words:
                word, note = match.group(1).strip(), match.group(2).strip()
                if norm(word) and note and _has_hint(word, note):
                    key = _key("v", norm(word))
                    found.pop(key, None)  # the newest card wins, and moves to the end
                    found[key] = VocabItem(key, topic, word, note)
            continue
        rule = _rule(text, topic)
        if rule is not None:
            found.pop(rule.key, None)
            found[rule.key] = replace(rule, card=str(card.id))
    known = {item.tags[:2] for item in found.values() if isinstance(item, ExerciseItem) and item.sub}
    homes = {item.topic for item in found.values() if isinstance(item, ExerciseItem)}
    return [
        _at_home(replace(item, sub=_subtopic(item.tags, known)), known, homes)
        if isinstance(item, RuleItem) and not item.sub
        else item
        for item in found.values()
    ]


def _at_home(rule: RuleItem, known: set[tuple[str, ...]], homes: set[str]) -> RuleItem:
    """A short rule of a tiny topic, moved to the section about the same thing (RULE_HOME)."""
    home = RULE_HOME.get(rule.topic, ())
    if rule.sub or grammar_path(rule) != (rule.topic,):
        return rule
    if len(home) == 2 and home in known:
        return replace(rule, topic=home[0], sub=home[1])
    if len(home) == 1 and home[0] in homes:
        return replace(rule, topic=home[0])
    return rule


def personal_items(cards: list[Card], labels: dict[int, str] | None = None) -> list[Item]:
    """The user's own deck as quiz items: saved words, then confirmed mistakes.

    `labels` names the kind of a mistake ("граматика") by card id."""
    words: list[Item] = []
    mistakes: list[Item] = []
    for card in cards:
        if card.kind == "mistake":
            if card.front.strip() != card.back.strip():
                title = (labels or {}).get(card.id) or "ваша помилка"
                mistakes.append(
                    RuleItem(
                        _key("pm", card.source_key),
                        MY_MISTAKES,
                        title[:1].upper() + title[1:],
                        card.note,
                        card.front,
                        card.back,
                        own=True,
                        card_id=card.id,
                    )
                )
            continue
        say = card.ask == ASK_SAY
        word, note = (card.back, card.front) if say else (card.front, card.back)
        if not norm(word) or not norm(note) or norm(word) == norm(note):
            continue
        if not without_stray_code(note):  # no translation yet, see card_repair
            continue
        words.append(
            VocabItem(
                _key("pw", card.source_key),
                MY_WORDS,
                word,
                _clip(note, OWN_NOTE_LIMIT),
                own=True,
                translated=say or detect_language(note).lang is not Lang.UK,
                example=card.note,
                card_id=card.id,
            )
        )
    return words + mistakes


def card_topics(cards) -> list[str]:
    """Every topic hashtag in the deck, the newest card's first."""
    names: list[str] = []
    for card in reversed(list(cards)):
        name = _topic(card.text)
        if name != NO_TOPIC and name not in names:
            names.append(name)
    return names


def recent_topics(cards, today, days: int = 3) -> list[str]:
    """Topics of lesson cards dated from `days` ago on: homework that has just come in.

    New homework is dated from tomorrow onwards (see services/deck.py), so
    this also catches cards that are not due in the chat yet.
    """
    names: list[str] = []
    for card in cards:
        first = getattr(card, "first_day", None)
        if first is None or str(card.id).startswith("P") or (today - first).days > days:
            continue
        name = _topic(card.text)
        if name != NO_TOPIC and name not in names:
            names.append(name)
    return names


class DeckCache:
    """The class deck, read at most once per `ttl` seconds.

    `read` is an async callable returning drip.Card objects. A failed read
    keeps serving the last good copy, so a GitHub hiccup does not stop a quiz.
    """

    def __init__(self, read, ttl: float = 600.0, clock=time.monotonic, owner=None):
        self.owner = owner  # the DeckEditor this cache reads through
        self._read = read
        self._ttl = ttl
        self._clock = clock
        self._cards: list | None = None
        self._items: list[Item] = []
        self._rules: list[RuleItem] = []
        self._at = 0.0

    async def cards(self) -> list | None:
        now = self._clock()
        if self._cards is None or now - self._at >= self._ttl:
            try:
                cards = await self._read()
            except Exception:
                if self._cards is None:
                    raise
                self._at = now  # try again after another ttl, not on every tap
                return self._cards
            self._cards, self._items, self._at = list(cards), extract_items(cards), now
            self._rules = extract_rules(cards)
        return self._cards

    async def items(self) -> list[Item]:
        await self.cards()
        return self._items

    async def rules(self) -> list[RuleItem]:
        await self.cards()
        return self._rules

    def forget(self) -> None:
        self._cards = None


def round_key(topic: str | None) -> str:
    """Key of a topic's round in SQLite: a hash, not the topic's name."""
    return _key("round", topic or "*")


def mastered(stats: ItemStats | None) -> bool:
    return stats is not None and stats.streak >= MASTERED_STREAK


def progress(items: list[Item], stats: dict[str, ItemStats]) -> tuple[int, int]:
    """(mastered, total) for these items."""
    return sum(1 for item in items if mastered(stats.get(item.key))), len(items)


def score(items: list[Item], stats: dict[str, ItemStats]) -> float:
    """Share of the way to mastering these items: one right answer is half of an item."""
    if not items:
        return 0.0
    steps = sum(min(stats[item.key].streak, MASTERED_STREAK) for item in items if item.key in stats)
    return steps / (MASTERED_STREAK * len(items))


def bar(share: float, width: int = 8) -> str:
    share = min(max(share, 0.0), 1.0)
    filled = round(width * share)
    if share > 0 and not filled:
        filled = 1
    return "▓" * filled + "░" * (width - filled)


def pick_session(
    items: list[Item],
    stats: dict[str, ItemStats],
    size: int,
    rng: random.Random,
    *,
    easy_first: int = 1,
) -> list[Item]:
    """Easy first, then missed, new, half-known and known items.

    `easy_first` items the user already answered right open the session
    (more of them for someone coming back after a pause).
    """
    if not items or size <= 0:
        return []

    def shuffled(group: list[Item]) -> list[Item]:
        group = list(group)
        rng.shuffle(group)
        return group

    known = [item for item in items if item.key in stats and stats[item.key].streak > 0]
    weak = [item for item in items if item.key in stats and stats[item.key].streak == 0]
    new = [item for item in items if item.key not in stats]
    opening = sorted(shuffled(known), key=lambda item: -stats[item.key].streak)[:easy_first]
    if not opening:
        opening = shuffled(new or items)[:1]
    taken = {item.key for item in opening}

    def last(item: Item) -> str:
        return stats[item.key].last_at if item.key in stats else ""

    rest = (
        sorted(shuffled(weak), key=last)
        + shuffled(new)
        + sorted(shuffled([i for i in known if not mastered(stats.get(i.key))]), key=last)
        + sorted(shuffled([i for i in known if mastered(stats.get(i.key))]), key=last)
    )
    session = list(opening)
    for item in rest:
        if len(session) >= size:
            break
        if item.key not in taken:
            taken.add(item.key)
            session.append(item)
    return session


# ----------------------------------------------------------------- questions


@dataclass(frozen=True)
class Question:
    key: str
    prompt: str  # HTML, without the session header
    options: tuple[str, ...]  # plain text, in the order shown
    buttons: tuple[str, ...]  # button labels, same order
    correct: int
    answer: str  # HTML: the right answer
    explanation: str  # HTML, may be empty
    card_id: int = 0  # the user's own card, if the question is about one
    also: tuple[int, ...] = ()  # other options that are right too (учневі and учню)

    def right(self, option: int) -> bool:
        return option == self.correct or option in self.also


def _distractors(pool: list[str], exclude: str, count: int, rng: random.Random) -> list[str]:
    seen = {norm(exclude)}
    picked = []
    for value in pool:
        key = norm(value)
        if key and key not in seen:
            seen.add(key)
            picked.append(value)
        if len(picked) >= count:
            break
    rng.shuffle(picked)
    return picked


VERB, ADJECTIVE, OTHER = "verb", "adjective", "other"
_UK_INFINITIVE = re.compile(r"(ти|тися|тись)$")
_INFINITIVE = re.compile(r"(ти|тися|тись|ть|ться|чь|чься)$")  # Ukrainian or Russian
_NOT_VERBS = frozenset({"діти", "мати"})  # their translations end like infinitives too
_ADJECTIVE = re.compile(r"(ий|ній)$")


def part_of_speech(word: str, note: str) -> str:
    """A rough part of speech, enough to keep a verb's wrong options verbs.

    Plural nouns also end in -ти (діти, квіти), so a verb needs an infinitive
    at the start of its note too: a translation («позаботиться») or a
    definition («навести аргументи…») has one."""
    first = (norm(word).split() or [""])[0]
    if first not in _NOT_VERBS and _UK_INFINITIVE.search(first):
        opening = [token.strip("'-") for token in _WORD.findall(norm(note))[:3]]
        return VERB if any(len(t) > 3 and _INFINITIVE.search(t) for t in opening) else OTHER
    if " " not in norm(word) and _ADJECTIVE.search(first):
        return ADJECTIVE
    return OTHER


def _vocab_pool(item: VocabItem, items: list[Item], rng: random.Random, attr: str) -> list[str]:
    """Wrong options of the same kind as the right one, so that none stands out."""
    vocab = [
        other
        for other in items
        if isinstance(other, VocabItem)
        and (item.own or not other.own)
        and (attr == "word" or other.translated == item.translated)
        and norm(other.word) != norm(item.word)
        and norm(other.note) != norm(item.note)
    ]
    speech = part_of_speech(item.word, item.note)
    alike: dict[str, bool] = {}  # is this option the same part of speech as the answer

    def value(word: str, note: str) -> str:
        text = (word if attr == "word" else note).replace("\u0301", "" if item.own else "\u0301")
        alike[text] = alike.get(text, False) or part_of_speech(word, note) == speech
        return text

    same = [value(other.word, other.note) for other in vocab if other.topic == item.topic]
    other = [value(other.word, other.note) for other in vocab if other.topic != item.topic]
    rng.shuffle(same)
    rng.shuffle(other)
    if not item.own:
        # The sort is stable: within one part of speech the topic's own words come first.
        return sorted(same + other, key=lambda text: not alike[text])
    fillers = []
    if attr == "word" or item.translated:
        pairs = [pair for pair in _FILLERS if norm(item.word) != pair[0] and norm(item.note) != pair[1]]
        fillers = [value(*pair) for pair in pairs]
        rng.shuffle(fillers)
    # The class deck marks the stress and the user's own words do not: value() drops it.
    pool = same + other + fillers
    size = len(getattr(item, attr).split())

    def unlike(text: str) -> tuple[bool, bool, int]:
        words = len(text.split())
        return ((words > 1) != (size > 1), not alike[text], abs(words - size) // 2)

    return sorted(pool, key=unlike)  # words with words, phrases with phrases of a similar length


def _hint(item: VocabItem) -> str:
    """The note as the question shows it. A translation is shown whole: a
    related Russian word is not a giveaway but the thing to recall from."""
    if item.translated or not _has_hint(item.word, item.note):
        return item.note
    return masked_note(item.word, item.note)


def _esc(text: str) -> str:
    return html.escape(text, quote=False)


def _listed(options: list[str]) -> str:
    return "\n".join(f"{LETTERS[i]}) {_esc(text)}" for i, text in enumerate(options))


def _with_answers(exercise: grammar.Exercise) -> str:
    """HTML: the sentence with the right answer in bold, the other right forms in brackets."""
    first = exercise.sentence.startswith(grammar.GAP)  # the answer opens the sentence
    words = [
        f"<b>{_esc(answer[:1].upper() + answer[1:] if first else answer)}</b>" for answer in exercise.answers
    ]
    shown = words[0] + (f" (або {' або '.join(words[1:])})" if len(words) > 1 else "")
    if not exercise.sentence:
        return shown
    before, after = (_esc(piece) for piece in exercise.sentence.split(grammar.GAP, 1))
    return f"{before}{shown}{after}"


def _gap_line(exercise: grammar.Exercise) -> str:
    """HTML: the sentence with its gap, and the word to put there."""
    base = f"(<b>{_esc(exercise.base)}</b>)" if exercise.base else ""
    if not exercise.sentence:
        return f"<b>{_esc(exercise.base)}</b> → ___"
    return f"{_esc(exercise.sentence)} {base}".rstrip()


def _error_options(exercise: grammar.Exercise, rng: random.Random) -> tuple[list[str], int] | None:
    """Words of the sentence with the mistake, in their order, and which one is wrong."""
    before, after = exercise.sentence.split(grammar.GAP, 1)
    taken = {grammar.fold(form) for form in (*exercise.answers, *exercise.wrong)}

    def words(text: str) -> list[str]:
        found = []
        for word in _WORD.findall(text):
            word = word.strip("'’ʼ-")
            if len(word.replace("\u0301", "")) >= 3 and grammar.fold(word) not in taken:
                taken.add(grammar.fold(word))
                found.append(word)
        return found

    left, right = words(before), words(after)
    others = left + right
    if not others:
        return None
    chosen = sorted(rng.sample(range(len(others)), min(3, len(others))))
    first = [others[n] for n in chosen if n < len(left)]
    last = [others[n] for n in chosen if n >= len(left)]
    return [*first, exercise.wrong[0], *last], len(first)


def _exercise_question(item: ExerciseItem, rng: random.Random) -> Question:
    exercise = item.exercise
    why = _esc(exercise.why)
    if exercise.kind == grammar.ERROR:
        found = _error_options(exercise, rng)
        if found is not None:
            options, correct = found
            fixed = " або ".join(f"<b>{_esc(answer)}</b>" for answer in exercise.answers)
            prompt = (
                "✏️ <b>Знайдіть помилку.</b> Яке слово вжито неправильно?\n\n"
                f"<i>{_esc(exercise.filled(exercise.wrong[0]))}</i>"
            )
            buttons = tuple(options)
            if max(len(text) for text in options) > BUTTON_LIMIT:
                prompt += f"\n\n{_listed(options)}"
                buttons = LETTERS[: len(options)]
            return Question(
                item.key,
                prompt,
                tuple(options),
                buttons,
                correct,
                f"<s>{_esc(exercise.wrong[0])}</s> → {fixed}\n{_with_answers(exercise)}",
                why,
            )
    room = 4 - len(exercise.answers)
    wrong = list(exercise.wrong)
    rng.shuffle(wrong)
    options = [*exercise.answers, *wrong[:room]]
    rng.shuffle(options)
    if exercise.kind == grammar.FORM and not exercise.sentence:
        # No sentence to show which form is wanted: the section's title says it.
        ask = f"✏️ <b>Оберіть форму</b> · {_esc(item.title)}:"
    elif exercise.kind == grammar.FORM:
        ask = "✏️ <b>Оберіть форму:</b>"
    else:
        ask = "✏️ <b>Вставте слово:</b>"
    prompt = f"{ask}\n\n{_gap_line(exercise)}"
    buttons = tuple(options)
    if max(len(text) for text in options) > BUTTON_LIMIT:
        prompt += f"\n\n{_listed(options)}"
        buttons = LETTERS[: len(options)]
    right = [options.index(answer) for answer in exercise.answers]
    return Question(
        item.key,
        prompt,
        tuple(options),
        buttons,
        right[0],
        _with_answers(exercise),  # every right form, so none of them looks like a mistake
        why,
        also=tuple(right[1:]),
    )


def make_question(item: Item, items: list[Item], rng: random.Random) -> Question | None:
    """A 2–4 option question about `item`; None if no fair wrong option exists."""
    if isinstance(item, ExerciseItem):
        return _exercise_question(item, rng)
    if isinstance(item, RuleItem):
        options = [item.wrong, item.right]
        rng.shuffle(options)
        prompt = f"🧠 <b>{_esc(item.title)}</b>\n\nЯк правильно?\n\n{_listed(options)}"
        return Question(
            item.key,
            prompt,
            tuple(options),
            LETTERS[: len(options)],
            options.index(item.right),
            f"<b>{_esc(item.right)}</b>",
            _esc(item.body),
            item.card_id,
        )
    hint = _hint(item)
    example = f"\n{_esc(item.example)}" if item.example else ""
    by_word = rng.random() < 0.5
    for attempt in (by_word, not by_word):
        if attempt:  # meaning shown, pick the word
            wrong = _distractors(_vocab_pool(item, items, rng, "word"), item.word, 3, rng)
            if not wrong:
                continue
            options = [*wrong, item.word]
            rng.shuffle(options)
            ask = "Як це українською:" if item.translated else "Яке слово означає:"
            prompt = f"{ask}\n\n<i>{_esc(hint)}</i>"
            buttons = tuple(options)
            if max(len(text) for text in options) > BUTTON_LIMIT:
                prompt += f"\n\n{_listed(options)}"
                buttons = LETTERS[: len(options)]
            return Question(
                item.key,
                prompt,
                tuple(options),
                buttons,
                options.index(item.word),
                f"<b>{_esc(item.word)}</b>",
                f"{_esc(item.word)} — {_esc(item.note)}{example}",
                item.card_id,
            )
        wrong = _distractors(_vocab_pool(item, items, rng, "note"), hint, 3, rng)
        if not wrong:
            continue
        options = [*wrong, hint]
        rng.shuffle(options)
        prompt = f"Що означає <b>{_esc(item.word)}</b>?\n\n{_listed(options)}"
        return Question(
            item.key,
            prompt,
            tuple(options),
            LETTERS[: len(options)],
            options.index(hint),
            f"<b>{_esc(item.note)}</b>",
            example.strip(),
            item.card_id,
        )
    return None


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0]
    return cut + "…"


@dataclass(frozen=True)
class Poll:
    question: str
    options: tuple[str, ...]
    correct: int
    explanation: str


def has_topic(item: Item, topic: str) -> bool:
    """`/quiz #давальний`: the item's topic, or any hashtag of its card."""
    return topic == item.topic or topic in getattr(item, "tags", ())


def _exercise_poll(item: ExerciseItem, rng: random.Random) -> Poll | None:
    """A poll has exactly one right option: the first answer; the other right
    forms are left out, never offered as wrong."""
    exercise = item.exercise
    if exercise.kind == grammar.ERROR:
        return None
    options = [exercise.answers[0], *exercise.wrong]
    if max(len(option) for option in options) > POLL_OPTION_LIMIT:
        return None
    rng.shuffle(options)
    if exercise.sentence:
        base = f" ({exercise.base})" if exercise.base else ""
        question = f"✏️ {exercise.sentence}{base}"
    else:
        question = f"✏️ {item.title}: {exercise.base} → ?"
    if len(question) > POLL_QUESTION_LIMIT:
        return None
    others = exercise.answers[1:]
    note = f"Також правильно: {', '.join(others)}. " if others else ""
    explanation = _clip(f"{note}{exercise.why}".strip(), POLL_EXPLANATION_LIMIT)
    return Poll(question, tuple(options), options.index(exercise.answers[0]), explanation)


def make_poll(items: list[Item], rng: random.Random, topic: str | None = None) -> Poll | None:
    """One quiz poll for the class chat: a word by its meaning, a short rule
    pair, or a grammar exercise (not a «find the mistake» one)."""
    chosen = [item for item in items if topic is None or has_topic(item, topic)]
    rng.shuffle(chosen)
    for item in chosen:
        if isinstance(item, ExerciseItem):
            poll = _exercise_poll(item, rng)
            if poll is not None:
                return poll
            continue
        if isinstance(item, RuleItem):
            if max(len(item.wrong), len(item.right)) > POLL_OPTION_LIMIT:
                continue
            options = [item.wrong, item.right]
            rng.shuffle(options)
            question = _clip(f"🧠 {item.title}: як правильно?", POLL_QUESTION_LIMIT)
            return Poll(question, tuple(options), options.index(item.right), _clip(item.body, 200))
        wrong = _distractors(_vocab_pool(item, items, rng, "word"), item.word, 3, rng)
        wrong = [word for word in wrong if len(word) <= POLL_OPTION_LIMIT]
        if not wrong or len(item.word) > POLL_OPTION_LIMIT:
            continue
        options = [*wrong, item.word]
        rng.shuffle(options)
        question = _clip(f"📚 Яке слово означає: «{masked_note(item.word, item.note)}»?", POLL_QUESTION_LIMIT)
        explanation = _clip(f"{item.word} — {item.note}", POLL_EXPLANATION_LIMIT)
        return Poll(question, tuple(options), options.index(item.word), explanation)
    return None
