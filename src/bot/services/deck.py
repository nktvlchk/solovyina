"""Read and update the private class deck.

The deck file stays in a secret gist. This process downloads it, appends
the new cards with their own first day (send days from tomorrow, at most
NEW_PER_DAY new cards each) and uploads the result.
A whole handout can give dozens of cards. Only the first TO_CHAT_PER_BATCH
of each batch go to the class chat; the rest get T ids and no date, drip.py
skips them, and they are practised in the bot only. A grammar section (the
whole rule and its exercises, see services/grammar.py) always gets a T id:
it is for practice in the bot and never for the chat, and /repeat does not copy
it there. A dated card does not depend on its place in the deck, so new cards
go out the next day even when the old undated queue has already run out.
Card text from the model is not written to SQLite; only the ids of the
last batch are kept, so /deck_undo can remove them.
"""

from __future__ import annotations

import asyncio
import random
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from bot.services import grammar
from bot.services.grammar import SECTION_TAG
from bot.services.grammar import is_section as _is_section_text
from bot.services.lesson_cards import (
    Draft,
    SectionDraft,
    assign_ids,
    only_new,
    parse_word_list,
    render_visible,
)
from bot.storage.repositories import DeckBatchRepository


class DeckError(Exception):
    """The deck was not changed."""


def _drip():
    """drip.py lives at the repo root and is not inside the bot package."""
    root = str(Path(__file__).resolve().parents[3])
    if root not in sys.path:
        sys.path.append(root)
    import drip

    return drip


# Dated cards per send day. drip.py sends every new card of a day, so this
# keeps one big lesson from crowding out all reviews.
NEW_PER_DAY = 2
# Repeats of hard old cards (/repeat) have their own allowance, so they mix
# with new lessons instead of queueing behind them.
REPEAT_PREFIX = "P"
REPEATS_PER_DAY = 1
# Cards of one batch that also go to the class chat; the others are topic-only.
TO_CHAT_PER_BATCH = 2
TOPIC_ONLY_PREFIX = "T"  # the same constant lives in drip.py
EVERY_DAY = frozenset(range(7))
_KIND_TAGS = frozenset({"#слова", "#правило", SECTION_TAG})


def is_repeat(card) -> bool:
    return str(card.id).startswith(REPEAT_PREFIX)


def is_topic_only(card) -> bool:
    return str(card.id).startswith(TOPIC_ONLY_PREFIX)


def is_section(card) -> bool:
    """A grammar section: never sent to the class chat, whatever its id."""
    return _is_section_text(card.text)


def topic_only_ids(existing: list[str], count: int) -> list[str]:
    numbers = [
        int(item[len(TOPIC_ONLY_PREFIX) :])
        for item in existing
        if item.startswith(TOPIC_ONLY_PREFIX) and item[len(TOPIC_ONLY_PREFIX) :].isdigit()
    ]
    start = max(numbers, default=0)
    return [f"{TOPIC_ONLY_PREFIX}{start + n:03d}" for n in range(1, count + 1)]


_RANGE = re.compile(r"^([A-Za-z]+)(\d+)-(?:\1)?(\d+)$")


def expand_ids(tokens: list[str], limit: int = 500) -> list[str]:
    """['V137-V140', 'T001-T003', 'R5'] -> ids, ranges expanded with the first id's padding."""
    ids: list[str] = []
    for raw in tokens:
        token = raw.strip().upper()
        if not token:
            continue
        match = _RANGE.fullmatch(token)
        if not match:
            ids.append(token)
            continue
        prefix, first, last = match.group(1), match.group(2), match.group(3)
        start, end = int(first), int(last)
        if end < start or end - start >= limit:
            ids.append(token)  # reported back as not found
            continue
        ids.extend(f"{prefix}{number:0{len(first)}d}" for number in range(start, end + 1))
    return ids


def with_topic(text: str, tag: str) -> str:
    """The card with its topic hashtag replaced by #tag; #слова / #правило stay."""
    lines = text.rstrip().splitlines()
    for index in range(len(lines) - 1, -1, -1):
        words = lines[index].split()
        if words and all(word.startswith("#") for word in words):
            kinds = [word for word in words if word.lower() in _KIND_TAGS]
            lines[index] = " ".join([*dict.fromkeys(kinds), f"#{tag}"])
            return "\n".join(lines)
    return f"{text.rstrip()}\n\n#{tag}"


def plan_days(
    start: date, today: date, cards, count: int, days=EVERY_DAY, *, repeats: bool = False
) -> list[date]:
    """First days for `count` new cards: send days (`days`, weekday numbers)
    from tomorrow, at most NEW_PER_DAY lesson cards on each, or with
    repeats=True at most REPEATS_PER_DAY repeat cards. The two kinds do not
    take each other's places.

    Tomorrow, not today: today's send may already have gone out, and a card
    dated for a past send would never be shown as new. `start` is unused and
    kept so callers read the same in every schedule.
    """
    limit = REPEATS_PER_DAY if repeats else NEW_PER_DAY
    taken: dict[date, int] = {}
    for card in cards:
        if getattr(card, "first_day", None) is not None and is_repeat(card) == repeats:
            taken[card.first_day] = taken.get(card.first_day, 0) + 1
    planned: list[date] = []
    day = today + timedelta(days=1)
    while len(planned) < count:
        if day.weekday() in days and taken.get(day, 0) < limit:
            taken[day] = taken.get(day, 0) + 1
            planned.append(day)
        else:
            day += timedelta(days=1)
    return planned


def replace_cards(document: str, cards) -> str:
    start, end = "<!-- CARDS_START -->", "<!-- CARDS_END -->"
    if start not in document or end not in document:
        raise DeckError("markers")
    head, rest = document.split(start, 1)
    _, tail = rest.split(end, 1)
    body = "\n\n---\n\n".join(f"<!-- {_label(card)} -->\n{card.text.strip()}" for card in cards)
    return f"{head}{start}\n\n{body}\n\n{end}{tail}"


def _hashtags(text: str) -> set[str]:
    return {word.lower().rstrip(".,;:") for word in text.split() if word.startswith("#")}


def _title(text: str) -> str:
    line = _without_repeat_mark(text).strip().splitlines()[0] if text.strip() else ""
    return line.lstrip("🧠📚 ").strip()


def _without_repeat_mark(text: str) -> str:
    mark = "🔁 Повторюємо складне\n"
    return text[len(mark) :] if text.startswith(mark) else text


def _label(card) -> str:
    day = getattr(card, "first_day", None)
    return f"{card.id} {day.isoformat()}" if day else card.id


def load_cards(document: str):
    try:
        return _drip().parse_deck(document)
    except Exception as exc:
        raise DeckError("unreadable deck") from exc


@dataclass(frozen=True)
class SectionNote:
    """What the admin hears about one grammar section of a batch."""

    id: str
    title: str
    parts: int  # parts of the rule
    exercises: int
    dropped: int = 0  # exercises the checks threw out


@dataclass(frozen=True)
class Added:
    ids: tuple[str, ...]  # cards that go to the class chat
    first_day: date | None
    last_day: date | None
    total: int
    topic_only: tuple[str, ...] = ()  # cards for practice in the bot only, sections included
    topic: str = ""
    sections: tuple[SectionNote, ...] = ()


class GistDeck:
    """GitHub gist read/write. The token is sent only as a header."""

    def __init__(
        self, token: str, gist_id: str, filename: str = "deck.md", client: httpx.AsyncClient | None = None
    ):
        self._token = token
        self._gist_id = gist_id
        self._filename = filename
        self._client = client

    async def read(self) -> str:
        payload = await self._request("GET", f"https://api.github.com/gists/{self._gist_id}")
        files = payload.get("files") if isinstance(payload, dict) else None
        if not isinstance(files, dict) or not files:
            raise DeckError("gist has no files")
        chosen = files.get(self._filename)
        if chosen is None and len(files) == 1:
            chosen = next(iter(files.values()))
        content = chosen.get("content") if isinstance(chosen, dict) else None
        if not isinstance(chosen, dict) or chosen.get("truncated") or not isinstance(content, str):
            raise DeckError("gist file is unusable")
        return content

    async def write(self, text: str) -> None:
        await self._request(
            "PATCH",
            f"https://api.github.com/gists/{self._gist_id}",
            {"files": {self._filename: {"content": text}}},
        )

    async def _request(self, method: str, url: str, payload: dict | None = None) -> dict:
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "solovyina-bot",
        }
        try:
            if self._client is not None:
                response = await self._client.request(method, url, headers=headers, json=payload)
            else:
                async with httpx.AsyncClient(timeout=30) as client:
                    response = await client.request(method, url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise DeckError(type(exc).__name__) from None
        if response.status_code >= 400:
            raise DeckError(f"gist {response.status_code}")
        try:
            body = response.json()
        except ValueError:
            raise DeckError("gist response") from None
        return body if isinstance(body, dict) else {}


class DeckEditor:
    def __init__(self, store, batches: DeckBatchRepository, start: date, tz: ZoneInfo, *, days=EVERY_DAY):
        self.store = store
        self.batches = batches
        self.start = start
        self.tz = tz
        self.days = frozenset(days)
        self.last_repeat: list = []  # (new id, source id, title, day) of the last /repeat
        self._lock = asyncio.Lock()

    async def add(self, drafts: tuple[Draft, ...], *, today: date | None = None) -> Added | None:
        if not drafts:
            return None
        async with self._lock:
            document = await self.store.read()
            cards = load_cards(document)
            drafts = only_new([card.text for card in cards], drafts)
            if not drafts:
                return None
            day = today or datetime.now(self.tz).date()
            existing = [card.id for card in cards]
            chat = [n for n, draft in enumerate(drafts) if not isinstance(draft, SectionDraft)]
            chat = chat[:TO_CHAT_PER_BATCH]
            to_chat = tuple(drafts[n] for n in chat)
            extra = tuple(draft for n, draft in enumerate(drafts) if n not in chat)
            assigned = assign_ids(existing, to_chat)
            days = plan_days(self.start, day, cards, len(assigned), self.days)
            fresh = [
                _drip().Card(card_id, text, first_day=first)
                for (card_id, text), first in zip(assigned, days, strict=True)
            ]
            quiet = [
                _drip().Card(card_id, render_visible(draft))
                for card_id, draft in zip(topic_only_ids(existing, len(extra)), extra, strict=True)
            ]
            updated = cards + fresh + quiet
            await self.store.write(replace_cards(document, updated))
            ids = tuple(card.id for card in fresh)
            self.batches.set([*ids, *(card.id for card in quiet)])
            tags = {draft.tag for draft in drafts}
            sections = tuple(
                SectionNote(card.id, draft.title, len(draft.parts), len(draft.exercises), draft.dropped)
                for card, draft in zip(quiet, extra, strict=True)
                if isinstance(draft, SectionDraft)
            )
            return Added(
                ids,
                days[0] if days else None,
                days[-1] if days else None,
                len(updated),
                topic_only=tuple(card.id for card in quiet),
                topic=tags.pop() if len(tags) == 1 else "",
                sections=sections,
            )

    async def put_words(self, text: str) -> tuple[dict[str, int], int]:
        """Write ready lists of words (one or several, separated by lines of
        dashes) into the deck for practice in the bot only: T ids, never the class chat.

        A word the deck already has, in any topic, is left as it is. Returns
        (how many new words in each topic, how many were already there)."""
        lists = [parse_word_list(chunk) for chunk in grammar.split_sections(text)]
        if not lists or None in lists:
            raise ValueError("not a list of words")
        async with self._lock:
            document = await self.store.read()
            cards = load_cards(document)
            fresh = only_new([card.text for card in cards], tuple(lists))
            added: dict[str, int] = {}
            for draft in fresh:
                added[draft.tag] = added.get(draft.tag, 0) + len(draft.items)
            known = sum(len(draft.items) for draft in lists) - sum(added.values())
            if fresh:
                ids = topic_only_ids([card.id for card in cards], len(fresh))
                new = [
                    _drip().Card(card_id, render_visible(draft))
                    for card_id, draft in zip(ids, fresh, strict=True)
                ]
                await self.store.write(replace_cards(document, cards + new))
                self.batches.set(ids)
            return added, known

    async def put_sections(self, text: str) -> list[tuple[SectionNote, bool]]:
        """Write ready grammar sections into the deck as they are, without the model.

        `text` holds one section or several, separated by lines of dashes; all
        of them are written at once or, if one is not a section, none is. A
        section with the same title and tags is replaced in place and keeps its
        id, so a corrected file does not make a second copy, and answers to
        unchanged exercises still count. Returns (what was written, is it new)
        for each section."""
        ready = []
        for chunk in grammar.split_sections(text):
            section = grammar.parse_section(chunk)
            if section is None or not (section.parts or section.exercises):
                raise ValueError("not a grammar section")
            dropped = len(grammar.exercise_numbers(chunk)) - len(section.exercises)
            ready.append((section, dropped))
        if not ready:
            raise ValueError("empty")
        async with self._lock:
            document = await self.store.read()
            updated = load_cards(document)
            places: dict[tuple, int] = {}
            for index, card in enumerate(updated):
                old = grammar.parse_section(card.text)
                if old is not None:
                    places.setdefault((grammar.fold(old.title), old.tags), index)
            results = []
            for section, dropped in ready:
                same = (grammar.fold(section.title), section.tags)
                clean = grammar.render_section(section)
                new = same not in places
                if new:
                    card_id = topic_only_ids([card.id for card in updated], 1)[0]
                    places[same] = len(updated)
                    updated.append(_drip().Card(card_id, clean))
                else:
                    card = updated[places[same]]
                    card_id = card.id
                    updated[places[same]] = _drip().Card(card_id, clean, first_day=card.first_day)
                note = SectionNote(
                    card_id, section.title, len(section.parts), len(section.exercises), dropped
                )
                results.append((note, new))
            await self.store.write(replace_cards(document, updated))
            # /deck_undo deletes the last batch: it must not delete a section that was only corrected.
            self.batches.set([note.id for note, new in results if new])
            return results

    async def repeat(
        self, ids: list[str], *, today: date | None = None, shuffle=random.shuffle
    ) -> tuple[Added | None, list[str]]:
        """Copy cards into the deck again as repeats, shuffled, one a send day
        from tomorrow. `ids` holds card ids (R14) and/or hashtags (#відмінки):
        a hashtag picks every card that carries it, except earlier repeats.
        Grammar sections are for practice in the bot only and are never copied: a hashtag
        skips them, an id is reported back as not found.
        Returns (what was added, ids or tags not found)."""
        async with self._lock:
            document = await self.store.read()
            cards = load_cards(document)
            by_id = {card.id: card for card in cards}
            picked: dict[str, object] = {}
            missing = []
            for token in (raw.strip() for raw in ids):
                if not token:
                    continue
                if token.startswith("#"):
                    tag = token.lower()
                    hits = [
                        c
                        for c in cards
                        if not is_repeat(c) and not is_section(c) and tag in _hashtags(c.text)
                    ]
                    if not hits:
                        missing.append(token)
                    for card in hits:
                        picked.setdefault(card.id, card)
                elif token.upper() in by_id and not is_section(by_id[token.upper()]):
                    picked.setdefault(token.upper(), by_id[token.upper()])
                else:
                    missing.append(token.upper())
            found = list(picked.values())
            if not found:
                return None, missing
            shuffle(found)
            day = today or datetime.now(self.tz).date()
            days = plan_days(self.start, day, cards, len(found), self.days, repeats=True)
            number = max(
                (
                    int(card.id[len(REPEAT_PREFIX) :])
                    for card in cards
                    if is_repeat(card) and card.id[1:].isdigit()
                ),
                default=0,
            )
            fresh = []
            for card, first in zip(found, days, strict=True):
                number += 1
                text = "🔁 Повторюємо складне\n" + _without_repeat_mark(card.text)
                fresh.append(_drip().Card(f"{REPEAT_PREFIX}{number:02d}", text, first_day=first))
            updated = cards + fresh
            await self.store.write(replace_cards(document, updated))
            added_ids = tuple(card.id for card in fresh)
            self.batches.set(list(added_ids))
            self.last_repeat = [
                (new.id, old.id, _title(old.text), new.first_day)
                for new, old in zip(fresh, found, strict=True)
            ]
            return Added(added_ids, days[0], days[-1], len(updated)), missing

    async def retag(self, tokens: list[str], tag: str) -> tuple[list[str], list[str]]:
        """Move cards into topic #tag. `tokens` are card ids (V133) and/or
        hashtags (#свідомість: every card with it). Returns (changed ids, not found)."""
        async with self._lock:
            document = await self.store.read()
            cards = load_cards(document)
            by_id = {card.id: card for card in cards}
            wanted: set[str] = set()
            missing = []
            for token in (raw.strip() for raw in tokens):
                if not token:
                    continue
                if token.startswith("#"):
                    hits = {card.id for card in cards if token.lower() in _hashtags(card.text)}
                    if not hits:
                        missing.append(token)
                    wanted |= hits
                elif token.upper() in by_id:
                    wanted.add(token.upper())
                else:
                    missing.append(token.upper())
            changed = []
            updated = []
            for card in cards:
                if card.id in wanted:
                    text = with_topic(card.text, tag)
                    if text != card.text:
                        changed.append(card.id)
                    card = _drip().Card(card.id, text, first_day=card.first_day)
                updated.append(card)
            if changed:
                await self.store.write(replace_cards(document, updated))
            return changed, missing

    async def fix_notes(self, rewrite) -> tuple[int, int, list[tuple[str, str]]]:
        """Rewrite explanations that give the word away.

        `rewrite(batch)` gets a list of notes.Weak and returns {(card_id, word): note}.
        Returns (fixed, found, a few (word, new note) examples).
        """
        from bot.services.notes import BATCH, apply_notes, find_weak

        document = await self.store.read()
        weak = find_weak(load_cards(document))
        if not weak:
            return 0, 0, []
        fixes: dict[tuple[str, str], str] = {}
        for start in range(0, len(weak), BATCH):
            fixes.update(await rewrite(weak[start : start + BATCH]))
        if not fixes:
            return 0, len(weak), []
        async with self._lock:  # re-read: the deck may have changed while the model wrote
            document = await self.store.read()
            cards = load_cards(document)
            updated = [
                _drip().Card(card.id, apply_notes(card.text, card.id, fixes), first_day=card.first_day)
                for card in cards
            ]
            await self.store.write(replace_cards(document, updated))
        examples = [(word, note) for (_card, word), note in list(fixes.items())[:3]]
        return len(fixes), len(weak), examples

    async def remove(self, tokens: list[str]) -> tuple[list[str], list[str]]:
        """Delete cards by id or range (V137-V140, T001-T040). Returns (removed, not found)."""
        async with self._lock:
            wanted = expand_ids(tokens)
            document = await self.store.read()
            cards = load_cards(document)
            present = {card.id for card in cards}
            removed = [card.id for card in cards if card.id in wanted]
            missing = [card_id for card_id in wanted if card_id not in present]
            kept = [card for card in cards if card.id not in set(removed)]
            if removed and not kept:
                raise DeckError("empty")
            if removed:
                await self.store.write(replace_cards(document, kept))
                self.batches.set([card_id for card_id in self.batches.get() if card_id not in removed])
            return removed, missing

    async def undo(self) -> tuple[str, ...]:
        async with self._lock:
            ids = self.batches.get()
            if not ids:
                return ()
            wanted = set(ids)
            document = await self.store.read()
            cards = load_cards(document)
            kept = [card for card in cards if card.id not in wanted]
            removed = tuple(card.id for card in cards if card.id in wanted)
            if removed and not kept:
                raise DeckError("empty")
            if removed:
                await self.store.write(replace_cards(document, kept))
            self.batches.clear()
            return removed

    async def status(self, *, today: date | None = None) -> tuple[int, int, int, date, list[str]]:
        """(day number, deck size, undated cards still waiting, next free day, last ids)."""
        everything = load_cards(await self.store.read())
        # What drip.py sends: no topic-only cards, no grammar sections.
        cards = [card for card in everything if not is_topic_only(card) and not is_section(card)]
        day = today or datetime.now(self.tz).date()
        number = (day - self.start).days
        waiting = sum(
            1
            for card, first in zip(cards, _drip().first_days(cards, self.start), strict=True)
            if card.first_day is None and first > number
        )
        next_day = plan_days(self.start, day, cards, 1, self.days)[0]
        return number, len(everything), waiting, next_day, self.batches.get()
