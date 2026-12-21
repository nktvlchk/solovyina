"""Rewrite quiz hints that give the answer away.

Older cards (and an occasional new one) explain a word with the word itself:
"запаморочення — головокружіння, запаморочення". /deck_fix_notes finds such
lines in the class deck, asks the lesson model for new explanations in
batches, checks them, and writes the deck back. Only the note after " — "
changes; ids, dates and everything else in the card stay as they are.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from bot.services.grammar import is_section
from bot.services.lesson_cards import _FENCE_RE, _ukrainian
from bot.services.topics import gives_away

BATCH = 40
MAX_NOTE = 160
_LINE = re.compile(r"^(\s*\d+[.)]\s+)(.+?)(\s+[—–-]\s+)(.+?)\s*$")


@dataclass(frozen=True)
class Weak:
    card_id: str
    word: str
    note: str


def find_weak(cards) -> list[Weak]:
    """Vocabulary lines whose explanation contains the word or its root."""
    found = []
    for card in cards:
        if str(card.id).startswith("P") or is_section(card.text):
            continue  # repeats are copies; their originals get fixed. Sections have no glosses.
        for line in card.text.splitlines():
            match = _LINE.match(line)
            if match and gives_away(match.group(2), match.group(4)):
                found.append(Weak(card.id, match.group(2).strip(), match.group(4).strip()))
    return found


def parse_notes(raw: str, weak: list[Weak]) -> dict[tuple[str, str], str]:
    """{(card_id, word): new note} for the answers that pass the checks."""
    cleaned = _FENCE_RE.sub("", raw or "").strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    try:
        data = json.loads(cleaned[start : end + 1]) if start >= 0 and end > start else None
    except (ValueError, TypeError):
        return {}
    notes = data.get("notes") if isinstance(data, dict) else None
    if not isinstance(notes, list) or len(notes) != len(weak):
        return {}
    fixed = {}
    for item, note in zip(weak, notes, strict=True):
        if not isinstance(note, str):
            continue
        note = " ".join(note.split())
        if not note or len(note) > MAX_NOTE or not _ukrainian(note) or gives_away(item.word, note):
            continue
        fixed[(item.card_id, item.word)] = note
    return fixed


def apply_notes(text: str, card_id: str, fixes: dict[tuple[str, str], str]) -> str:
    lines = []
    for line in text.splitlines():
        match = _LINE.match(line)
        key = (card_id, match.group(2).strip()) if match else None
        if key in fixes:
            line = f"{match.group(1)}{match.group(2)}{match.group(3)}{fixes[key]}"
        lines.append(line)
    return "\n".join(lines)
