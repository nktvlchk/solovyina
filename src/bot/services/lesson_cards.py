"""Turn one lesson into deck cards. The model proposes the words; this module
decides whether they are safe to publish and how they look in the chat.

A failed check produces no cards. Callers must not write the deck in that case.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass

from bot.providers.base import ProviderError

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)
_RUSSIAN_ONLY = set("ыэёъ")
_TAG_RE = re.compile(r"^[а-яіїєґ0-9'’-]{1,24}$")
_ID_RE = re.compile(r"^([RV])(\d+)$")

MAX_CARDS = 40  # a full handout page; the rest of a long PDF is dropped, not padded
_KIND_TAGS = frozenset({"слова", "правило"})
_CHATTER = frozenset(
    {
        "привіт",
        "вітаю",
        "добрий день",
        "добрий ранок",
        "доброго ранку",
        "добрий вечір",
        "дякую",
        "спасибі",
        "ок",
        "окей",
        "так",
        "ні",
        "добре",
        "гаразд",
        "клас",
        "супер",
        "гарно",
        "молодці",
        "до зустрічі",
        "до побачення",
        "на зв'язку",
        "+",
        "++",
    }
)
_VOCAB_LINE = re.compile(r"(?m)^\d+\.\s+(.+?)\s+[—–-]\s+")
_TITLE_LINE = re.compile(r"(?m)^[🧠📚]\s+(?:[A-Za-z]\d+\s+·\s+)?(.+?)\s*$")


class LessonRejected(ValueError):
    """The model output must not be written into the deck."""


class LessonUnavailable(Exception):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class RuleDraft:
    title: str
    body: str
    wrong: str
    right: str
    tag: str


@dataclass(frozen=True)
class VocabDraft:
    title: str
    tag: str
    items: tuple[tuple[str, str], ...]


Draft = RuleDraft | VocabDraft


def looks_like_lesson(text: str) -> bool:
    """A lone word or a real message. Greetings and one-word chatter are not lessons."""
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return False
    folded = cleaned.lower().strip("!?.…, ")
    if folded in _CHATTER:
        return False
    if re.fullmatch(r"https?://\S+", cleaned):
        return False
    return re.search(r"[а-яіїєґ]", cleaned, re.IGNORECASE) is not None


def _key(value: str) -> str:
    text = value.lower().replace("\u0301", "").replace("’", "'").replace("ʼ", "'")
    return " ".join(text.split())


def only_new(existing_texts: list[str], drafts: tuple[Draft, ...]) -> tuple[Draft, ...]:
    """Drop words and rule titles the deck already has. Do not invent replacements."""
    known_words: set[str] = set()
    known_titles: set[str] = set()
    for text in existing_texts:
        known_words.update(_key(match.group(1)) for match in _VOCAB_LINE.finditer(text))
        known_titles.update(_key(match.group(1)) for match in _TITLE_LINE.finditer(text))
    kept: list[Draft] = []
    for draft in drafts:
        if isinstance(draft, RuleDraft):
            title = _key(draft.title)
            if title in known_titles:
                continue
            known_titles.add(title)
            kept.append(draft)
            continue
        items = tuple(item for item in draft.items if _key(item[0]) not in known_words)
        if not items:
            continue
        known_words.update(_key(word) for word, _note in items)
        kept.append(VocabDraft(draft.title, draft.tag, items))
    return tuple(kept)


def _ukrainian(text: str) -> bool:
    return bool(text) and not any(char in _RUSSIAN_ONLY for char in text.lower())


def _short(value: object, limit: int) -> str:
    return " ".join(str(value).split())[:limit]


def _tag(value: object) -> str:
    """One hashtag word. Anything unusable becomes no tag rather than a rejected lesson."""
    raw = str(value or "").strip().lstrip("#").split()
    if not raw:
        return ""
    tag = raw[0].lower().replace("_", "-").strip(".,;:")
    return tag if _TAG_RE.fullmatch(tag) and tag not in _KIND_TAGS else ""


def forced_tag(text: str) -> str:
    """A leading #тема chosen by the admin ("/learn #медицина ..."), or ""."""
    first = (text or "").split(maxsplit=1)
    return _tag(first[0]) if first and first[0].startswith("#") else ""


# A grammar label glued to the word on a handout: "шия (f.)", "лікар (ч.)".
_GENDER_MARK = re.compile(r"\s*[(\[]\s*(m|f|n|pl|ч|ж|с|мн)\.?\s*(?:р\.?)?\s*[)\]]\s*$", re.IGNORECASE)
_GENDER_LABEL = {
    "m": "(ч. р.)",
    "ч": "(ч. р.)",
    "f": "(ж. р.)",
    "ж": "(ж. р.)",
    "n": "(с. р.)",
    "с": "(с. р.)",
    "pl": "(мн.)",
    "мн": "(мн.)",
}


def clean_item(word: str, note: str) -> tuple[str, str]:
    """Move a gender label from the word to the end of the note, in Ukrainian.

    The word is what the quiz asks for; "волосся (n.)" would show the label as
    part of the answer.
    """
    match = _GENDER_MARK.search(word)
    if not match:
        return word, note
    label = _GENDER_LABEL[match.group(1).lower()]
    word = word[: match.start()].strip()
    if label not in note:
        note = f"{note.rstrip()} {label}".strip()
    return word, note


def _pair(wrong: object, right: object) -> tuple[str, str]:
    """A wrong/right example; half a pair is dropped, not shown."""
    bad, good = _short(wrong, 160), _short(right, 160)
    if bool(bad) != bool(good):
        return "", ""
    return bad, good


def _card_drafts(card: dict, topic: str = "") -> list[Draft]:
    """Drafts from one model card; an unusable card gives none.

    `topic` (one for the whole message) wins over a per-card tag, so one
    lesson does not end up spread over several topics.
    """
    kind = str(card.get("type", "")).strip()
    title = _short(card.get("title", ""), 80)
    tag = topic or _tag(card.get("tag", ""))
    if not title:
        return []
    if kind == "rule":
        body = _short(card.get("body", ""), 500)
        if not body:
            return []
        wrong, right = _pair(card.get("wrong", ""), card.get("right", ""))
        return [RuleDraft(title, body, wrong, right, tag)]
    if kind != "vocab" or not isinstance(card.get("items"), list):
        return []
    items: list[tuple[str, str]] = []
    for item in card["items"]:
        if isinstance(item, dict):
            word, note = clean_item(_short(item.get("word", ""), 60), _short(item.get("note", ""), 160))
            if word and note:
                items.append((word, note))
    chunks = [tuple(items[i : i + 5]) for i in range(0, len(items), 5)]
    if len(chunks) == 1:
        return [VocabDraft(title, tag, chunks[0])]
    return [VocabDraft(f"{title} — {n}", tag, chunk) for n, chunk in enumerate(chunks, 1)]


def parse_lesson(raw: str, topic: str = "") -> tuple[Draft, ...]:
    """Validated drafts from the model's JSON.

    The JSON itself must parse. Inside it, a card that cannot be used (no
    title, Russian letters, an unknown type) is dropped, a vocabulary card
    with more than five words is split, and at most MAX_CARDS are kept. If
    the model sent cards but none is usable, the lesson is rejected.
    Every card gets one tag: `topic` if the admin chose it, else the
    message's "topic" from the model, else the card's own "tag".
    """
    cleaned = _FENCE_RE.sub("", (raw or "").strip())
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        raise LessonRejected("no JSON object")
    try:
        data = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LessonRejected("invalid JSON") from exc
    cards = data.get("cards") if isinstance(data, dict) else None
    if not isinstance(cards, list):
        raise LessonRejected("no card list")
    if not cards:
        return ()
    topic = _tag(topic) or _tag(data.get("topic", ""))
    drafts: list[Draft] = []
    for card in cards:
        if not isinstance(card, dict):
            continue
        for draft in _card_drafts(card, topic):
            if _ukrainian(render_visible(draft)):
                drafts.append(draft)
    if not drafts:
        raise LessonRejected("no usable card")
    return tuple(drafts[:MAX_CARDS])


def render_visible(draft: Draft) -> str:
    """The chat text. The card id is not included; the deck file stores it separately."""
    if isinstance(draft, RuleDraft):
        lines = [f"🧠 {draft.title}", "", draft.body]
        if draft.wrong:
            lines += ["", f"❌ {draft.wrong}", f"✅ {draft.right}"]
        lines += ["", "#правило" + (f" #{draft.tag}" if draft.tag else "")]
        return "\n".join(lines)
    lines = [f"📚 {draft.title}", ""]
    lines.extend(f"{index}. {word} — {note}" for index, (word, note) in enumerate(draft.items, 1))
    lines += ["", "#слова" + (f" #{draft.tag}" if draft.tag else "")]
    return "\n".join(lines)


def _max_number(existing: list[str], prefix: str) -> int:
    numbers = []
    for item in existing:
        match = _ID_RE.fullmatch(item)
        if match and match.group(1) == prefix:
            numbers.append(int(match.group(2)))
    return max(numbers, default=0)


def assign_ids(existing: list[str], drafts: tuple[Draft, ...]) -> list[tuple[str, str]]:
    """(id, visible text) continuing R and V numbers already in the deck."""
    rule_n = _max_number(existing, "R")
    vocab_n = _max_number(existing, "V")
    assigned: list[tuple[str, str]] = []
    for draft in drafts:
        if isinstance(draft, RuleDraft):
            rule_n += 1
            card_id = f"R{rule_n:02d}"
        else:
            vocab_n += 1
            card_id = f"V{vocab_n:02d}"
        assigned.append((card_id, render_visible(draft)))
    return assigned


async def request_drafts(
    llm,
    budget,
    user_id: int,
    metrics=None,
    *,
    text="",
    data=b"",
    media_type="",
    caption="",
    topics=(),
    topic="",
):
    """Cards from one lesson. `topics`: the deck's existing topics, offered to
    the model so the same subject keeps one name; `topic`: the admin's choice."""
    if llm is None or budget is None or not hasattr(llm, "lesson_cards"):
        raise LessonUnavailable("disabled")
    if not await budget.try_consume(user_id):
        raise LessonUnavailable("budget")
    try:
        if data:
            raw = await llm.lesson_media(data, media_type, caption, topics=tuple(topics))
        else:
            raw = await llm.lesson_cards(text, topics=tuple(topics))
    except ProviderError:
        if metrics is not None:
            metrics.incr("provider_error.llm")
        raise LessonUnavailable("provider") from None
    try:
        return parse_lesson(raw, topic)
    except LessonRejected as exc:
        # The reason is a fixed phrase from this module, never lesson text.
        logging.getLogger(__name__).warning("lesson cards rejected: %s", exc)
        if metrics is not None:
            metrics.incr("provider_error.llm_parse")
        raise LessonUnavailable("parse") from None
