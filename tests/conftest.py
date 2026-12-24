"""Shared fixtures. Unit tests never touch the network: any socket connect
raises, and every external provider is a fake."""

from __future__ import annotations

import json
import socket
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot.app import build_services
from bot.config import Settings
from bot.models.translation import Source, TranslationResult, WiktionaryEntry
from bot.providers.base import ProviderError


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def guard(*args, **kwargs):
        raise RuntimeError("network access in unit tests is forbidden")

    monkeypatch.setattr(socket.socket, "connect", guard)
    monkeypatch.setattr(socket.socket, "connect_ex", guard)
    monkeypatch.setattr(socket, "create_connection", guard)


class FakeWiktionary:
    def __init__(self, entries: dict[str, WiktionaryEntry] | None = None, fail: bool = False):
        self.entries = entries or {}
        self.fail = fail
        self.calls: list[str] = []

    async def lookup(self, word: str):
        self.calls.append(word)
        if self.fail:
            raise ProviderError("wiktionary", "timeout")
        return self.entries.get(word)


class FakeMyMemory:
    def __init__(self, answers: dict[str, str] | None = None, fail: bool = False):
        self.answers = answers or {}
        self.fail = fail
        self.calls: list[tuple[str, str, str]] = []

    async def translate(self, text, source, target):
        self.calls.append((text, source, target))
        if self.fail or text not in self.answers:
            raise ProviderError("mymemory", "HTTP 503")
        return TranslationResult(text=self.answers[text], source=Source.MYMEMORY)


class FakeLLM:
    model = "fake-model"
    lesson_model = "fake-strong"

    def __init__(self, translate="", check="", fail=False, auto="", explain="", image="", lesson=""):
        self._translate, self._check, self.fail = translate, check, fail
        self._auto = auto
        self._explain = explain
        self._image = image
        self._lesson = lesson
        self.calls: list[str] = []
        self.seen_image = b""
        self.seen_caption = ""
        self.seen_lesson = ""
        self.seen_topics: tuple = ()
        self.notes = None
        self.letters: list[str] = []  # answers of review_letter, one per call

    async def translate(self, text, source, target, careful=False):
        self.calls.append("translate")
        self.careful = careful
        if self.fail:
            raise ProviderError("anthropic", "APIError")
        return self._translate

    async def translate_auto(self, text, careful=False):
        self.calls.append("auto")
        self.careful = careful
        if self.fail or not self._auto:
            raise ProviderError("anthropic", "APIError")
        return self._auto

    async def explain_word(self, word):
        self.calls.append("explain")
        if self.fail:
            raise ProviderError("anthropic", "APIError")
        return self._explain

    async def lesson_cards(self, text, topics=()):
        self.calls.append("lesson")
        self.seen_lesson = text
        self.seen_topics = tuple(topics)
        if self.fail:
            raise ProviderError("anthropic", "APIError")
        return self._lesson

    async def rewrite_notes(self, pairs):
        self.calls.append("notes")
        self.seen_pairs = list(pairs)
        if self.notes is None:
            return json.dumps(
                {"notes": [f"нове пояснення {i}" for i in range(len(pairs))]}, ensure_ascii=False
            )
        return self.notes

    async def lesson_media(self, data, media_type, caption="", topics=()):
        self.calls.append("lesson-media")
        self.seen_topics = tuple(topics)
        self.seen_image = bytes(data)
        self.seen_caption = caption
        if self.fail:
            raise ProviderError("anthropic", "APIError")
        return self._lesson

    async def describe_image(self, image, media_type, caption=""):
        self.calls.append("image")
        self.seen_image = bytes(image)
        self.seen_caption = caption
        if self.fail or media_type != "image/jpeg":
            raise ProviderError("anthropic", "APIError")
        return self._image

    async def review_letter(self, prompt, careful=True):
        self.calls.append("letter-careful" if careful else "letter")
        self.seen_letter = prompt
        if self.fail or not self.letters:
            raise ProviderError("anthropic", "APIError")
        return self.letters.pop(0)

    async def review_speech(self, prompt, careful=True):
        self.calls.append("speech-careful" if careful else "speech")
        self.seen_speech = prompt
        if self.fail or not self.letters:
            raise ProviderError("anthropic", "APIError")
        return self.letters.pop(0)

    async def check(self, text):
        self.calls.append("check")
        if self.fail:
            raise ProviderError("anthropic", "APIError")
        return self._check


class FakeRecognizer:
    """Speech to text: the same words for every recording."""

    def __init__(self, text="", times=()):
        self.text, self.times = text, list(times)
        self.fail = False
        self.heard: list[bytes] = []

    async def transcribe(self, audio):
        self.heard.append(audio)
        if self.fail:
            raise ProviderError("elevenlabs", "HTTP 500")
        return self.text, self.times


def make_settings(**overrides) -> Settings:
    env = {"TELEGRAM_BOT_TOKEN": "123456:TEST", "DATABASE_PATH": ":memory:"}
    env.update({k: str(v) for k, v in overrides.items()})
    return Settings.from_env(env)


@pytest.fixture
def make_services():
    def _make(llm=None, wiktionary=None, mymemory=None, google=None, recognizer=None, **settings):
        return build_services(
            make_settings(**settings),
            llm=llm,
            wiktionary=wiktionary or FakeWiktionary(),
            mymemory=mymemory or FakeMyMemory(),
            google=google,
            recognizer=recognizer,
        )

    return _make


# ----------------------------------------------------------- Telegram fakes


class FakeMessage:
    def __init__(self, text: str = "", user_id: int = 1):
        self.text = text
        self.reply_to_message = None
        self.sent: list[dict] = []
        self.voices: list[dict] = []
        self.deleted = False
        self.edited: list[str] = []
        self.reply_text = AsyncMock(side_effect=self._reply)
        self.reply_voice = AsyncMock(side_effect=self._voice)

    async def _reply(self, text, **kwargs):
        self.sent.append({"text": text, **kwargs})
        return FakeStatus(self)

    async def _voice(self, voice, **kwargs):
        data = voice if isinstance(voice, bytes | str) else voice.read()  # str: a file id
        self.voices.append({"data": data, **kwargs})
        return SimpleNamespace(voice=SimpleNamespace(file_id="voice-file"))


class FakeStatus:
    def __init__(self, parent):
        self.parent = parent

    async def edit_text(self, text, **kwargs):
        self.parent.edited.append(text)
        self.parent.edited_markup = kwargs.get("reply_markup")

    async def delete(self):
        self.parent.deleted = True


class FakeQuery:
    def __init__(self, data: str, message: FakeMessage):
        self.data = data
        self.message = message
        self.answers: list[str] = []
        self.edited_text: list[str] = []
        self.markup = None  # keyboard of the last edit_message_text
        self.markups: list = []

    async def answer(self, text=None, **kwargs):
        self.answers.append(text)

    async def edit_message_text(self, text, **kwargs):
        self.edited_text.append(text)
        self.markup = kwargs.get("reply_markup")

    async def edit_message_reply_markup(self, reply_markup=None, **kwargs):
        self.markups.append(reply_markup)


def make_update(text: str = "", user_id: int = 1, callback: str | None = None):
    message = FakeMessage(text, user_id)
    query = FakeQuery(callback, message) if callback else None
    return SimpleNamespace(
        effective_message=message,
        effective_user=SimpleNamespace(id=user_id),
        callback_query=query,
    )


def make_context(services, args=None, user_data=None):
    return SimpleNamespace(
        application=SimpleNamespace(bot_data={"services": services}),
        user_data={} if user_data is None else user_data,
        args=args or [],
    )
