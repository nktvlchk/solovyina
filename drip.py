#!/usr/bin/env python3
"""Spaced-repetition drip for a Ukrainian class chat.

Posts one message on each send day (every day, or the weekdays in
DRIP_DAYS) into a Telegram chat, at a time drawn at random inside a daily
window (08:00-20:00 by default). Stateless: both the time
of day and the cards that go out are pure functions of the calendar, so
restarts and redeploys never shift, lose or duplicate a send. Stdlib only.

Every card goes out once as new and then repeats after 4, 10, 21 and 45
days. A card's first day is either:
  * its own date, written in the id comment: <!-- V31 2026-12-17 -->.
    The bot uses this for homework taken from the class chat, so new
    words go out the next day however long the deck already is;
  * or, without a date, its place in the queue: the i-th undated card
    (0-based) goes out on day i after DRIP_START. Dated cards are not
    counted in that queue, so adding them never shifts the others.
Cards whose id starts with T are for practice in the bot (📚 Теми) only:
the bot adds them from long handouts, and this worker never sends them nor
counts them in the queue. The same goes for a grammar section (a card whose
tag line has #розділ: a whole rule with its exercises), whatever its id.
Everything due since the previous send day goes out together in a single
message, so days without a send are caught up, never lost, and the chat
gets one notification per send day. New cards always go in; reviews fill
the rest of the message up to MAX_PER_MESSAGE.

Deck sources (first one set wins):
  DRIP_DECK_URL   URL of a deck file, e.g. the raw URL of a secret GitHub
                  gist. Keeps class material out of the public repository.
                  Re-downloaded before each slot; the last good copy is
                  reused if the download fails. A gist "Raw" link pinned to
                  one revision (.../raw/<40 hex>/deck.md) is unpinned
                  automatically, so edits to the gist are always picked up.
  DRIP_DECK       local path (default: deck.json next to this file)

Deck formats:
  * Markdown: cards between <!-- CARDS_START --> and <!-- CARDS_END -->,
    separated by a line with "---". Each card carries an id and is otherwise
    a ready message. Preferred: the id on its own comment line, which is
    stripped before sending, optionally with the card's first day:
        <!-- R03 -->
        🧠 Title
        <!-- V31 2026-12-17 -->
        📚 Title
    Legacy, still accepted: the id inside the visible first line,
    "🧠 R01 · Title" or "📚 V01 · Title".
  * JSON: {"cards": [{"id", "type", "title", "body", "example"}]}.

Other env vars:
  TELEGRAM_BOT_TOKEN (or BOT_TOKEN / TELEGRAM_TOKEN)  bot token (required)
  DRIP_CHAT_ID    target chat id, e.g. -100XXXXXXXXXX (required)
  DRIP_START      date of the first send, YYYY-MM-DD (default: 2026-10-08)
  DRIP_WINDOW     local window for the daily send (default: 08:00-20:00).
                  The minute inside it is drawn from the date, so every day
                  gets a different time and every process agrees on it.
  DRIP_SEED       optional string mixed into that draw: change it to reshuffle
                  the times without touching the schedule of the cards
  DRIP_DAYS       send days, e.g. mon,wed,thu,sat (default: every day)
  DRIP_OLD_CARDS  0 to stop sending undated cards (the old queue) at all,
                  new ones and reviews alike; dated cards are unaffected
  DRIP_TZ         IANA timezone (default: Europe/Lisbon)
  DRIP_SEND_NOW   if 1, send today's cards once at boot and exit
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

log = logging.getLogger("drip")

API = "https://api.telegram.org/bot{token}/{method}"

# Intervals in days: today, +4d, +10d, +21d, +45d.
REPEAT_OFFSETS = [0, 4, 10, 21, 45]
# Ids of cards that live only in the bot's topic practice (see the docstring).
TOPIC_ONLY_PREFIX = "T"
# The tag of a grammar section, also for the bot's topic practice only.
SECTION_TAG = "#розділ"
# A day's message holds every new card plus reviews up to this many cards in
# total. Reviews are ranked by PRIORITY, so the 4-day one is skipped first —
# it is the cheapest to lose.
MAX_PER_MESSAGE = 4
PRIORITY = [0, 45, 21, 10, 4]
DEFAULT_WINDOW = "08:00-20:00"
WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
EVERY_DAY = frozenset(range(7))

SEPARATOR = "\n\n➖➖➖\n\n"
TELEGRAM_LIMIT = 4096

_MD_HEADER = re.compile(r"^\S+\s+([RV]\d+)\s+·", re.UNICODE)
# Preferred form: the id sits on its own comment line and is never sent to the chat.
# An optional date after the id is the card's first day: <!-- V31 2026-12-17 -->.
_MD_ID_COMMENT = re.compile(
    r"^<!--\s*([A-Za-z0-9][A-Za-z0-9_.-]*)(?:\s+(\d{4}-\d{2}-\d{2}))?\s*-->[ \t]*\n", re.UNICODE
)
# A gist raw link copied from the "Raw" button is pinned to one revision.
_PINNED_GIST = re.compile(r"^(https://gist\.githubusercontent\.com/[^/]+/[0-9a-fA-F]+/raw/)[0-9a-f]{40}/")


@dataclass(frozen=True)
class Card:
    id: str
    text: str  # plain text, escaped at render time
    first_day: date | None = None  # own first day; None = by place in the queue


@dataclass(frozen=True)
class Config:
    token: str
    chat_id: str
    tz: ZoneInfo
    window: tuple[int, int]  # minutes after midnight, start <= end
    seed: str
    start: date
    deck_url: str | None
    deck_path: Path
    days: frozenset[int] = EVERY_DAY  # date.weekday() values
    old_cards: bool = True


def parse_window(raw: str) -> tuple[int, int]:
    """'08:00-20:00' -> (480, 1200), in minutes after midnight."""
    try:
        first, last = (part.strip() for part in raw.split("-", 1))
        start, end = (int(h) * 60 + int(m) for h, m in (part.split(":") for part in (first, last)))
    except ValueError:
        raise ValueError(f"DRIP_WINDOW must look like 08:00-20:00, got {raw!r}") from None
    if not 0 <= start <= end < 24 * 60:
        raise ValueError(f"DRIP_WINDOW must be a same-day window inside 00:00-23:59, got {raw!r}")
    return start, end


def parse_days(raw: str) -> frozenset[int]:
    """'mon,wed,thu,sat' -> {0, 2, 3, 5}. Empty means every day."""
    names = [part.strip().lower()[:3] for part in raw.replace(" ", ",").split(",") if part.strip()]
    if not names:
        return EVERY_DAY
    unknown = [name for name in names if name not in WEEKDAYS]
    if unknown:
        raise ValueError(f"DRIP_DAYS: unknown day {unknown[0]!r}; use mon,tue,wed,thu,fri,sat,sun")
    return frozenset(WEEKDAYS[name] for name in names)


def parse_flag(raw: str | None, default: bool) -> bool:
    value = (raw or "").strip().lower()
    if not value:
        return default
    return value not in {"0", "false", "no", "off"}


def load_config(env: dict[str, str] | None = None) -> Config:
    env = dict(os.environ) if env is None else env
    token = next(
        (
            env[n].strip()
            for n in ("TELEGRAM_BOT_TOKEN", "BOT_TOKEN", "TELEGRAM_TOKEN", "TG_TOKEN")
            if env.get(n)
        ),
        "",
    )
    if not token:
        sys.exit("No bot token: set TELEGRAM_BOT_TOKEN in the environment.")
    chat_id = env.get("DRIP_CHAT_ID", "").strip()
    if not chat_id:
        sys.exit("No target chat: set DRIP_CHAT_ID in the environment.")
    if env.get("DRIP_SLOTS"):
        log.warning("DRIP_SLOTS is no longer used: one message a day goes out inside DRIP_WINDOW")
    return Config(
        token=token,
        chat_id=chat_id,
        tz=ZoneInfo(env.get("DRIP_TZ", "Europe/Lisbon")),
        window=parse_window(env.get("DRIP_WINDOW") or DEFAULT_WINDOW),
        seed=env.get("DRIP_SEED", ""),
        start=date.fromisoformat(env.get("DRIP_START", "2026-10-08")),
        deck_url=unpin_gist_url((env.get("DRIP_DECK_URL") or "").strip()) or None,
        deck_path=Path(env.get("DRIP_DECK") or Path(__file__).with_name("deck.json")),
        days=parse_days(env.get("DRIP_DAYS") or ""),
        old_cards=parse_flag(env.get("DRIP_OLD_CARDS"), True),
    )


def unpin_gist_url(url: str) -> str:
    """Point a revision-pinned gist raw link at the latest revision.

    The "Raw" button of a gist gives .../raw/<commit>/deck.md, which keeps
    serving that one revision forever: new cards would never reach the chat.
    """
    unpinned = _PINNED_GIST.sub(r"\1", url)
    if unpinned != url:
        log.warning("DRIP_DECK_URL was pinned to one gist revision; using the latest one instead")
    return unpinned


# ------------------------------------------------------------------ decks


def parse_markdown_deck(text: str) -> list[Card]:
    if "<!-- CARDS_START -->" not in text:
        raise ValueError("markdown deck has no <!-- CARDS_START --> marker")
    body = text.split("<!-- CARDS_START -->", 1)[1].split("<!-- CARDS_END -->", 1)[0]
    cards = []
    for chunk in re.split(r"\n-{3,}\n", "\n" + body + "\n"):
        chunk = chunk.strip()
        if not chunk:
            continue
        comment = _MD_ID_COMMENT.match(chunk)
        first_day = None
        if comment:
            card_id, text = comment.group(1), chunk[comment.end() :].strip()
            if not text:
                raise ValueError(f"card {card_id} has no text after the id comment")
            if comment.group(2):
                try:
                    first_day = date.fromisoformat(comment.group(2))
                except ValueError:
                    raise ValueError(f"card {card_id} has a bad date: {comment.group(2)}") from None
        else:
            header = _MD_HEADER.match(chunk)  # legacy form: id inside the visible header
            if not header:
                raise ValueError(f"card without an id header: {chunk[:40]!r}")
            card_id, text = header.group(1), chunk
        cards.append(Card(id=card_id, text=text, first_day=first_day))
    ids = [c.id for c in cards]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate card ids")
    return cards


def parse_json_deck(text: str) -> list[Card]:
    cards = []
    for i, card in enumerate(json.loads(text)["cards"], 1):
        kind = "📘 ПРАВИЛО" if card.get("type") == "rule" else "🔤 СЛОВО"
        lines = [kind, card["title"], card["body"]]
        if card.get("example"):
            lines.append(card["example"])
        cards.append(Card(id=str(card.get("id", i)), text="\n".join(lines)))
    return cards


def parse_deck(text: str) -> list[Card]:
    stripped = text.lstrip()
    cards = parse_json_deck(text) if stripped.startswith("{") else parse_markdown_deck(text)
    if not cards:
        raise ValueError("deck is empty")
    return cards


def fetch_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "solovyina-drip/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8")


class DeckSource:
    def __init__(self, config: Config, fetch=fetch_text):
        self.config = config
        self._fetch = fetch
        self._last: list[Card] | None = None

    def load(self) -> list[Card]:
        try:
            if self.config.deck_url:
                text = self._fetch(self.config.deck_url)
            else:
                text = self.config.deck_path.read_text(encoding="utf-8")
            self._last = parse_deck(text)
        except Exception as error:
            if self._last is None:
                raise
            log.error("deck reload failed, keeping the previous copy: %s", type(error).__name__)
        return self._last


# --------------------------------------------------------------- schedule


def slot_minute(config: Config, day: date) -> int:
    """The day's send time, in minutes after midnight.

    Drawn from the date (and DRIP_SEED), not from random(): the same day
    always resolves to the same minute, so a restart cannot move it.
    """
    start, end = config.window
    digest = hashlib.sha256(f"{config.seed}|{day.isoformat()}".encode()).digest()
    return start + int.from_bytes(digest[:8], "big") % (end - start + 1)


def slot_datetime(config: Config, day: date) -> datetime:
    minute = slot_minute(config, day)
    return datetime(day.year, day.month, day.day, minute // 60, minute % 60, tzinfo=config.tz)


def slot_number(config: Config, day: date) -> int:
    """Day counter since START: day 0 introduces the first card."""
    return (day - config.start).days


def next_slot(config: Config, now: datetime) -> tuple[datetime, int]:
    """The next send strictly after `now`, on a send day, with its day number."""
    for offset in range(9):
        day = now.date() + timedelta(days=offset)
        if day.weekday() not in config.days:
            continue
        moment = slot_datetime(config, day)
        if moment > now:
            return moment, slot_number(config, day)
    raise RuntimeError("no upcoming slot found")


def previous_send_day(config: Config, day: date) -> date:
    """The last send day before `day` (at most a week back)."""
    for back in range(1, 8):
        earlier = day - timedelta(days=back)
        if earlier.weekday() in config.days:
            return earlier
    return day - timedelta(days=7)


def first_days(cards: list[Card], start: date | None) -> list[int]:
    """Day number of each card's first send.

    A dated card uses its own date. Undated cards keep their place in the
    queue counted among undated cards only, so dated cards added anywhere in
    the deck never move them.
    """
    days, position = [], 0
    for card in cards:
        if card.first_day is None:
            days.append(position)
            position += 1
        elif start is None:
            raise ValueError("dated cards need the schedule start")
        else:
            days.append((card.first_day - start).days)
    return days


def topic_only(card: Card) -> bool:
    """For 📚 Теми in the bot only: a T id, or a grammar section."""
    if card.id.startswith(TOPIC_ONLY_PREFIX):
        return True
    lines = [line.split() for line in card.text.strip().splitlines() if line.strip()]
    tags = lines[-1] if lines else []
    return all(word.startswith("#") for word in tags) and SECTION_TAG in [w.lower() for w in tags]


def due_window(
    cards: list[Card], first: int, last: int, start: date | None = None, *, old_cards: bool = True
) -> list[tuple[Card, int]]:
    """Cards due on any day from `first` to `last` (inclusive), each once,
    paired with the offset that scheduled them.

    A window longer than one day catches up the days without a send. Every
    new card is included; reviews fill the rest up to MAX_PER_MESSAGE.
    """
    cards = [card for card in cards if not topic_only(card)]
    new, reviews = [], []
    for card, intro in zip(cards, first_days(cards, start), strict=True):
        if card.first_day is None and not old_cards:
            continue
        if first <= intro <= last:
            new.append((card, 0))
            continue
        for offset in PRIORITY[1:]:
            if first <= intro + offset <= last:
                reviews.append((card, offset))
                break
    reviews.sort(key=lambda pair: PRIORITY.index(pair[1]))  # stable: deck order within an offset
    return new + reviews[: max(0, MAX_PER_MESSAGE - len(new))]


def due_cards(cards: list[Card], number: int, start: date | None = None) -> list[tuple[Card, int]]:
    """Cards due on day `number` alone (see due_window)."""
    return due_window(cards, number, number, start)


def render_card(card: Card, offset: int) -> str:
    text = html.escape(card.text, quote=False)
    return text if offset == 0 else f"🔁 <i>повторення</i>\n{text}"


def render_message(picked: list[tuple[Card, int]]) -> tuple[str, list[str]]:
    """One message a day: everything due, in priority order, that fits.

    Returns the message and the ids left out because of Telegram's limit —
    `picked` is already sorted by PRIORITY, so the cheapest reviews go first.
    """
    text, dropped = "", []
    for card, offset in picked:
        part = render_card(card, offset)
        candidate = f"{text}{SEPARATOR}{part}" if text else part
        if len(candidate) <= TELEGRAM_LIMIT:
            text = candidate
        elif text:
            dropped.append(card.id)
        else:
            text = part[:TELEGRAM_LIMIT]
    return text, dropped


# --------------------------------------------------------------- telegram


def send(config: Config, text: str) -> bool:
    payload = json.dumps(
        {"chat_id": config.chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    ).encode("utf-8")
    url = API.format(token=config.token, method="sendMessage")
    for attempt in range(1, 4):
        request = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                json.load(response)
            return True
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", "replace")[:300]
            log.error("sendMessage failed (attempt %s): %s %s", attempt, error.code, body)
            if error.code in (400, 403):
                return False  # bad chat id or bot not in the chat — retrying won't help
        except Exception as error:  # network hiccup
            log.error("sendMessage failed (attempt %s): %s", attempt, type(error).__name__)
        time.sleep(5 * attempt)
    return False


def check_chat(config: Config) -> None:
    url = API.format(token=config.token, method="getChat") + f"?chat_id={config.chat_id}"
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            chat = json.load(response)["result"]
        log.info("target chat: %s", chat.get("title") or chat.get("username"))
    except urllib.error.HTTPError as error:
        log.error("cannot reach the chat: HTTP %s — add the bot to the chat or fix DRIP_CHAT_ID", error.code)
    except Exception as error:
        log.error("cannot reach the chat: %s", type(error).__name__)


def run_slot(config: Config, cards: list[Card], number: int) -> None:
    day = config.start + timedelta(days=number)
    first = (previous_send_day(config, day) - config.start).days + 1
    picked = due_window(cards, first, number, config.start, old_cards=config.old_cards)
    if not picked:
        log.info("day %s: nothing due", number)
        return
    message, dropped = render_message(picked)
    if dropped:
        log.warning("day %s: dropped for length: %s", number, ", ".join(dropped))
    ids = ", ".join(card.id for card, _ in picked if card.id not in dropped)
    if send(config, message):
        log.info("day %s: sent %s", number, ids)
    else:
        log.error("day %s: delivery failed: %s", number, ids)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    config = load_config()
    source = DeckSource(config)
    cards = source.load()
    start, end = config.window
    days = ",".join(name for name, number in WEEKDAYS.items() if number in config.days)
    log.info(
        "deck: %s cards (%s topic-only) from %s | start %s | days %s | old cards %s"
        " | window %02d:%02d-%02d:%02d | tz %s",
        len(cards),
        sum(1 for card in cards if topic_only(card)),
        "URL" if config.deck_url else config.deck_path.name,
        config.start,
        days,
        "on" if config.old_cards else "off",
        start // 60,
        start % 60,
        end // 60,
        end % 60,
        config.tz.key,
    )
    check_chat(config)

    if os.environ.get("DRIP_SEND_NOW") == "1":
        now = datetime.now(config.tz)
        number = max(0, slot_number(config, now.date()))
        log.info("DRIP_SEND_NOW: sending day %s once", number)
        run_slot(config, cards, number)
        return

    while True:
        moment, number = next_slot(config, datetime.now(config.tz))
        wait = (moment - datetime.now(config.tz)).total_seconds()
        log.info("next send (day %s) at %s (in %.0f min)", number, moment.isoformat(), wait / 60)
        while wait > 0:
            time.sleep(min(wait, 300))  # wake periodically so clock changes are picked up
            wait = (moment - datetime.now(config.tz)).total_seconds()
        cards = source.load()  # pick up deck edits without a restart
        run_slot(config, cards, number)
        time.sleep(90)  # never fire the same day twice


if __name__ == "__main__":
    main()
