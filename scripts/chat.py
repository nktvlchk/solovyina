#!/usr/bin/env python3
"""Talk to the whole bot in the terminal: no token, no network, nothing stored.

The real application with its real handlers runs against a stand-in for
Telegram, which prints what the user would see and refuses what Telegram
refuses: broken HTML, a text over 4096 characters, a button over 64 bytes, an
edit that changes nothing. The fakes of the unit tests accept all of that.

    python scripts/chat.py /start "🎓 Іспит B2" "tap:Читання"
    python scripts/chat.py --says answer.json /check "Я ходив в магазін."
    python scripts/chat.py --deck docs/deck.example.md --admin /grammar
    python scripts/chat.py --group "звичайне повідомлення" "/tr мне нужно идти"

A step is a message, or `tap:<part of a label>` for a button under a message
(the latest message that has it). The exit code is 1 if Telegram refused
something, a handler crashed or there was no button to tap.

Models: off by default. `--says` gives every model call the same answer (a
text or a file). `--live` uses the real services, with the keys that are set in
the environment: it costs money and sends the texts out, so use made-up ones.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
import time
from datetime import date
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from telegram import Update
from telegram.request import BaseRequest

from bot.app import build_application, build_services
from bot.config import Settings
from bot.logging_setup import setup_logging
from bot.providers.base import ProviderError
from bot.services.deck import DeckEditor
from bot.services.recorder import Recorder
from bot.services.tts import TtsError, TtsService
from bot.storage.repositories import DeckBatchRepository

USER = 1
GROUP = -1001
TAGS = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "a", "code", "pre", "blockquote"}
TAGS |= {"tg-spoiler", "span"}
KEYS = (
    "ANTHROPIC_API_KEY",
    "ELEVENLABS_API_KEY",
    "GOOGLE_TRANSLATE_API_KEY",
    "LLM_MODEL",
    "LLM_LESSON_MODEL",
)


class Refused(Exception):
    """Telegram would answer 400 Bad Request."""


class _Tags(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.open: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag not in TAGS:
            raise Refused(f"can't parse entities: unsupported tag <{tag}>")
        self.open.append(tag)

    def handle_endtag(self, tag):
        if not self.open or self.open.pop() != tag:
            raise Refused(f"can't parse entities: unexpected </{tag}>")


def visible(text: str, parse_mode: str | None) -> str:
    """The text without its tags; refuses HTML that Telegram cannot read."""
    if parse_mode != "HTML":
        return text
    if re.search(r"<(?![a-z/])", text):
        raise Refused("can't parse entities: a bare «<» in the text")
    tags = _Tags()
    tags.feed(text)
    tags.close()
    if tags.open:
        raise Refused(f"can't parse entities: <{tags.open[-1]}> is not closed")
    plain = re.sub(r"<[^>]+>", "", text)
    if "<" in plain:  # HTMLParser takes a tag cut at the end for a text
        raise Refused("can't parse entities: a tag is not finished")
    return unescape(plain)


def length(text: str) -> int:
    """Telegram counts UTF-16 units: an emoji is two."""
    return len(text.encode("utf-16-le")) // 2


class Phone(BaseRequest):
    """Telegram and the user's screen in one: keeps the messages, prints the changes."""

    def __init__(self, chat: dict, member: bool):
        self.chat, self.member = chat, member
        self.messages: dict[int, dict] = {}
        self.sent: dict[int, str] = {}  # the texts with their tags
        self.last_id = 0
        self.problems: list[str] = []

    @property
    def read_timeout(self) -> float:
        return 5.0

    async def initialize(self) -> None: ...

    async def shutdown(self) -> None: ...

    async def do_request(self, url, method, request_data=None, *args, **kwargs) -> tuple[int, bytes]:
        name = url.rsplit("/", 1)[-1]
        params = dict(request_data.parameters) if request_data else {}
        try:
            result = self.answer(name, params)
        except Refused as exc:
            print(f"  ⛔ Telegram refuses {name}: {exc}")
            # The bot expects this one: a second tap on the same button.
            if "not modified" not in str(exc):
                self.problems.append(f"{name}: {exc}")
            return 400, json.dumps({"ok": False, "error_code": 400, "description": str(exc)}).encode()
        return 200, json.dumps({"ok": True, "result": result}).encode()

    def answer(self, name: str, params: dict):
        if name == "getMe":
            return {"id": 42, "is_bot": True, "first_name": "Солов'їна", "username": "chat_test_bot"}
        if name == "getChatMember":
            user = {"id": USER, "is_bot": False, "first_name": "User"}
            return {"status": "member" if self.member else "left", "user": user}
        if name == "answerCallbackQuery":
            if params.get("text"):
                self._limit(params["text"], 200)
                print(f"  💡 {params['text']}")
            return True
        if name == "deleteMessage":
            self.messages.pop(int(params["message_id"]), None)
            print(f"  🗑 message {params['message_id']} deleted")
            return True
        if name in {"editMessageText", "editMessageReplyMarkup"}:
            return self._edit(name, params)
        if name.startswith("send") and name != "sendChatAction":
            return self._send(name, params)
        return True

    def _send(self, name: str, params: dict) -> dict:
        message = self.received("", bot=True)
        kind = name.removeprefix("send").lower()
        if kind == "message":
            message["text"] = self._text(params, 4096)
            note = ""
        elif kind == "poll":
            note = self._poll(params)
        else:
            note = f"[{kind}] {self._text(params, 1024, 'caption')}"
        if kind == "voice":
            message["voice"] = {"file_id": "f", "file_unique_id": "f", "duration": 1}
        self._keep(message, params, note)
        return message

    def _poll(self, params: dict) -> str:
        options = [option if isinstance(option, str) else option["text"] for option in params["options"]]
        self._limit(params["question"], 300)
        self._limit(params.get("explanation") or "", 200)
        for option in options:
            self._limit(option, 100)
        # The library sends the old parameter under its new name, as a list.
        right = params.get("correct_option_ids") or [params.get("correct_option_id")]
        marks = ["✅" if number in right else "▫️" for number in range(len(options))]
        lines = [f"{mark} {option}" for mark, option in zip(marks, options, strict=True)]
        return "\n     ".join([f"[poll] {params['question']}", *lines])

    def _edit(self, name: str, params: dict) -> dict:
        message = self.messages.get(int(params["message_id"]))
        if message is None:
            raise Refused("message to edit not found")
        before = self.sent[message["message_id"]]
        changed = {key: value for key, value in message.items() if key != "reply_markup"}
        if name == "editMessageText":
            changed["text"] = self._text(params, 4096)
        else:
            params = {**params, "text": before}
        old, new = _inline(message.get("reply_markup")), _inline(params.get("reply_markup"))
        if (params["text"], new) == (before, old):
            raise Refused("message is not modified")
        self._keep(changed, params, "", edited=True)
        return changed

    def _text(self, params: dict, limit: int, field: str = "text") -> str:
        text = visible(params.get(field) or "", params.get("parse_mode"))
        self._limit(text, limit)
        if field == "text" and not text.strip():
            raise Refused("message text is empty")
        return text

    @staticmethod
    def _limit(text: str, limit: int) -> None:
        if length(text) > limit:
            raise Refused(f"text is too long: {length(text)} of {limit}")

    def _keep(self, message: dict, params: dict, note: str, edited: bool = False) -> None:
        markup = params.get("reply_markup") or {}
        for button in _buttons(markup):
            size = len(button.get("callback_data", "").encode())
            if size > 64:
                raise Refused(f"button «{button['text']}» carries {size} bytes of 64")
        if "inline_keyboard" in markup:
            message["reply_markup"] = markup
        self.messages[message["message_id"]] = message
        self.sent[message["message_id"]] = params.get("text") or ""
        print(f"  {'✏️' if edited else '🤖'} [{message['message_id']}] {note or message.get('text', '')}")
        for row in markup.get("inline_keyboard") or markup.get("keyboard") or []:
            print("     " + " ".join(f"[{b if isinstance(b, str) else b['text']}]" for b in row))

    def received(self, text: str, bot: bool = False) -> dict:
        self.last_id += 1
        sender = {"id": 42 if bot else USER, "is_bot": bot, "first_name": "Bot" if bot else "User"}
        message = {"message_id": self.last_id, "date": int(time.time()), "chat": self.chat, "from": sender}
        return {**message, "text": text} if text else message

    def button(self, label: str) -> tuple[dict, dict] | None:
        for message in sorted(self.messages.values(), key=lambda m: -m["message_id"]):
            for button in _buttons(message.get("reply_markup") or {}):
                if label.lower() in button["text"].lower() and "callback_data" in button:
                    return message, button
        return None


def _buttons(markup: dict) -> list[dict]:
    return [button for row in markup.get("inline_keyboard") or [] for button in row]


def _inline(markup: dict | None) -> list:
    return (markup or {}).get("inline_keyboard") or []


class Off:
    """A free service (Wiktionary, MyMemory) that is out of reach."""

    def __init__(self, name: str):
        self.name = name

    def __getattr__(self, _method):
        async def fail(*_args, **_kwargs):
            raise ProviderError(self.name, "offline")

        return fail


class Says:
    """A model that gives the same answer to everything."""

    model = lesson_model = "canned"

    def __init__(self, answer: str):
        self._answer = answer

    def __getattr__(self, _method):
        async def answer(*_args, **_kwargs):
            return self._answer

        return answer


def _no_voice(*_args):
    raise TtsError("offline")


class FileDeck:
    """The class deck from a file. Changes stay in memory."""

    def __init__(self, path: Path):
        self.text = path.read_text(encoding="utf-8")

    async def read(self) -> str:
        return self.text

    async def write(self, text: str) -> None:
        self.text = text


class Crashes(logging.Handler):
    """The bot hides a crash behind «Щось пішло не так»; here it must be seen."""

    def __init__(self, phone: Phone):
        super().__init__(logging.ERROR)
        self.phone = phone

    def emit(self, record: logging.LogRecord) -> None:
        self.phone.problems.append(record.getMessage())


def _answer(value: str) -> str:
    path = Path(value)
    try:
        return path.read_text(encoding="utf-8") if path.is_file() else value
    except OSError:  # a long answer is not a file name
        return value


def make_app(args: argparse.Namespace, phone: Phone):
    env = {"TELEGRAM_BOT_TOKEN": "42:CHAT", "DATABASE_PATH": ":memory:", "DRIP_CHAT_ID": str(GROUP)}
    if args.admin:
        env["ADMIN_IDS"] = str(USER)
    if args.live:
        env.update({key: os.environ[key] for key in KEYS if os.environ.get(key)})
    settings = Settings.from_env(env)
    free = {} if args.live else {"wiktionary": Off("wiktionary"), "mymemory": Off("mymemory")}
    services = build_services(settings, llm=Says(_answer(args.says)) if args.says else None, **free)
    if not args.live:  # the voice comes from Google
        services.tts = TtsService(settings.max_tts_length, synth=_no_voice)
        services.recorder = Recorder(make=_no_voice)
    if args.deck:
        services.deck = DeckEditor(
            FileDeck(args.deck), DeckBatchRepository(services.db), date.today(), ZoneInfo(settings.drip_tz)
        )
    app = build_application(settings, services)
    app.bot._request = (phone, phone)  # the only place where the bot meets the network
    return app, services


async def talk(args: argparse.Namespace) -> list[str]:
    private = {"id": USER, "type": "private", "first_name": "User"}
    phone = Phone(
        {"id": GROUP, "type": "supergroup", "title": "Клас"} if args.group else private, args.member
    )
    crashes = Crashes(phone)
    app, services = make_app(args, phone)
    await app.initialize()
    logging.getLogger("bot").addHandler(crashes)
    try:
        for number, step in enumerate(args.steps, 1):
            print(f"\n👤 {step}")
            update: dict = {"update_id": number}
            if step.startswith("tap:"):
                found = phone.button(step.removeprefix("tap:").strip())
                if found is None:
                    phone.problems.append(f"no button for «{step}»")
                    print("  ⛔ no such button")
                    break
                message, button = found
                user = {"id": USER, "is_bot": False, "first_name": "User"}
                query = {"id": str(number), "from": user, "chat_instance": "1"}
                update["callback_query"] = {**query, "message": message, "data": button["callback_data"]}
            else:
                message = phone.received(step)
                if step.startswith("/"):
                    size = length(step.split()[0])
                    message["entities"] = [{"type": "bot_command", "offset": 0, "length": size}]
                update["message"] = message
            before = phone.last_id
            await app.process_update(Update.de_json(update, app.bot))
            if phone.last_id == before and "message" in update:
                print("  (no reply)")
    finally:
        logging.getLogger("bot").removeHandler(crashes)
        for task in app.bot_data.get("speaking_timers", {}).values():
            task.cancel()
        await app.shutdown()
        if services.http_client is not None:
            await services.http_client.aclose()
        services.db.close()
    return phone.problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("steps", nargs="+", help="a message, or tap:<part of a button's label>")
    model = parser.add_mutually_exclusive_group()
    model.add_argument("--says", metavar="TEXT|FILE", help="the answer of every model call")
    model.add_argument("--live", action="store_true", help="real services, keys from the environment (paid)")
    parser.add_argument("--deck", type=Path, metavar="FILE", help="class deck, e.g. docs/deck.example.md")
    parser.add_argument("--admin", action="store_true", help="the user is in ADMIN_IDS")
    parser.add_argument("--member", action="store_true", help="the user is in the class chat")
    parser.add_argument("--group", action="store_true", help="talk in the class chat, not in private")
    args = parser.parse_args(argv)
    problems = asyncio.run(talk(args))
    for problem in problems:
        print(f"\nPROBLEM: {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    setup_logging("WARNING")
    sys.exit(main())
