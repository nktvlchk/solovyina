"""Practice by topic over the class deck.

The class deck (the private gist that drip.py and /learn use) is read as it
is; nothing from it is written to SQLite. A word or a rule becomes a quiz
item with a short hash as its key, and only that key and the right/wrong
counts are stored per user.

What a card gives:
  * a vocabulary card ("1. лі́кар — людина, яка лікує.") gives one item per
    numbered line;
  * a rule card gives one item when it has a "❌ … / ✅ …" pair;
  * the topic is the card's first hashtag other than #слова / #правило.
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
from dataclasses import dataclass

from bot.storage.repositories import ItemStats

SESSION_SIZE = 8
SHORT_SESSION = 5  # first time, or back after a long pause
MASTERED_STREAK = 2  # right answers in a row
NO_TOPIC = "інше"
KIND_TAGS = frozenset({"#слова", "#правило"})
LETTERS = ("А", "Б", "В", "Г")
POLL_OPTION_LIMIT = 100
POLL_QUESTION_LIMIT = 300
POLL_EXPLANATION_LIMIT = 200

_VOCAB = re.compile(r"^\s*\d+[.)]\s+(.+?)\s+[—–-]\s+(.+?)\s*$")
_LEGACY_ID = re.compile(r"^[RVP]\d+\s+·\s+")
_TITLE_MARKS = "🧠📚📘🔤 "
_REPEAT_MARK = "🔁 Повторюємо складне"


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


@dataclass(frozen=True)
class RuleItem:
    key: str
    topic: str
    title: str
    body: str
    wrong: str
    right: str


Item = VocabItem | RuleItem


def _topic(text: str) -> str:
    for word in text.split():
        if word.startswith("#"):
            tag = word.lower().rstrip(".,;:")
            if tag not in KIND_TAGS and len(tag) > 1:
                return tag[1:]
    return NO_TOPIC


def _title(first_line: str) -> str:
    return _LEGACY_ID.sub("", first_line.strip().lstrip(_TITLE_MARKS)).strip()


def _rule(text: str, topic: str) -> RuleItem | None:
    lines = [line.strip() for line in text.splitlines()]
    wrong = next((line[1:].strip() for line in lines if line.startswith("❌")), "")
    right = next((line[1:].strip() for line in lines if line.startswith("✅")), "")
    if not wrong or not right or norm(wrong) == norm(right):
        return None
    content = [line for line in lines if line]
    title = _title(content[0]) if content else ""
    body = " ".join(
        line
        for line in content[1:]
        if not line.startswith(("❌", "✅", "#")) and not line.startswith(_REPEAT_MARK)
    )
    if not title:
        return None
    return RuleItem(_key("r", norm(title), norm(right)), topic, title, body, wrong, right)


def extract_items(cards) -> list[Item]:
    """Quiz items from drip.Card objects, newest card last, one item per key."""
    found: dict[str, Item] = {}
    for card in cards:
        if str(card.id).startswith("P"):
            continue
        text = card.text
        if text.startswith(_REPEAT_MARK):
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
            found[rule.key] = rule
    return list(found.values())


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
        return self._cards

    async def items(self) -> list[Item]:
        await self.cards()
        return self._items

    def forget(self) -> None:
        self._cards = None


def topics(items: list[Item]) -> list[tuple[str, int]]:
    """(topic, item count), the topic of the newest lesson first."""
    last_seen: dict[str, int] = {}
    counts: dict[str, int] = {}
    for index, item in enumerate(items):
        last_seen[item.topic] = index
        counts[item.topic] = counts.get(item.topic, 0) + 1
    ordered = sorted(counts, key=lambda name: (name == NO_TOPIC, -last_seen[name]))
    return [(name, counts[name]) for name in ordered]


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


def questions_word(count: int) -> str:
    """1 питання, 2 питання, 5 питань."""
    if 1 <= count % 10 <= 4 and not 11 <= count % 100 <= 14:
        return "питання"
    return "питань"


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


def _vocab_pool(item: VocabItem, items: list[Item], rng: random.Random, attr: str) -> list[str]:
    vocab = [other for other in items if isinstance(other, VocabItem) and other.key != item.key]
    same = [getattr(other, attr) for other in vocab if other.topic == item.topic]
    other = [getattr(other, attr) for other in vocab if other.topic != item.topic]
    rng.shuffle(same)
    rng.shuffle(other)
    return same + other


def _esc(text: str) -> str:
    return html.escape(text, quote=False)


def make_question(item: Item, items: list[Item], rng: random.Random) -> Question | None:
    """A 2–4 option question about `item`; None if no fair wrong option exists."""
    if isinstance(item, RuleItem):
        options = [item.wrong, item.right]
        rng.shuffle(options)
        listed = "\n".join(f"{LETTERS[i]}) {_esc(text)}" for i, text in enumerate(options))
        prompt = f"🧠 <b>{_esc(item.title)}</b>\n\nЯк правильно?\n\n{listed}"
        return Question(
            item.key,
            prompt,
            tuple(options),
            LETTERS[: len(options)],
            options.index(item.right),
            f"<b>{_esc(item.right)}</b>",
            _esc(item.body),
        )
    by_word = rng.random() < 0.5
    for attempt in (by_word, not by_word):
        if attempt:  # meaning shown, pick the word
            wrong = _distractors(_vocab_pool(item, items, rng, "word"), item.word, 3, rng)
            if not wrong:
                continue
            options = [*wrong, item.word]
            rng.shuffle(options)
            prompt = f"Яке слово означає:\n\n<i>{_esc(masked_note(item.word, item.note))}</i>"
            return Question(
                item.key,
                prompt,
                tuple(options),
                tuple(options),
                options.index(item.word),
                f"<b>{_esc(item.word)}</b>",
                f"{_esc(item.word)} — {_esc(item.note)}",
            )
        hint = masked_note(item.word, item.note)
        wrong = _distractors(_vocab_pool(item, items, rng, "note"), hint, 3, rng)
        if not wrong:
            continue
        options = [*wrong, hint]
        rng.shuffle(options)
        listed = "\n".join(f"{LETTERS[i]}) {_esc(text)}" for i, text in enumerate(options))
        prompt = f"Що означає <b>{_esc(item.word)}</b>?\n\n{listed}"
        return Question(
            item.key,
            prompt,
            tuple(options),
            LETTERS[: len(options)],
            options.index(hint),
            f"<b>{_esc(item.note)}</b>",
            "",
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


def make_poll(items: list[Item], rng: random.Random, topic: str | None = None) -> Poll | None:
    """One quiz poll for the class chat: a word by its meaning, or a short rule pair."""
    chosen = [item for item in items if topic is None or item.topic == topic]
    rng.shuffle(chosen)
    for item in chosen:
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
