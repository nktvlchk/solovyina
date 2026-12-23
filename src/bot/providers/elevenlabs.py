"""ElevenLabs Speech to Text: a voice message -> the words with their times.

ElevenLabs keeps every transcript in the history of the account until it is
deleted, so each one is deleted right after it is read. Logs contain only the
status and the exception class: never the text, the audio or the id.
"""

from __future__ import annotations

import asyncio
import logging
import re

import httpx

from bot.providers.base import RETRY_STATUSES, ProviderError

logger = logging.getLogger(__name__)

URL = "https://api.elevenlabs.io/v1/speech-to-text"
TIMEOUT = httpx.Timeout(120.0, connect=10.0)
DELETE_TIMEOUT = httpx.Timeout(20.0, connect=10.0)
DELETE_ATTEMPTS = 3
BACKOFF_SECONDS = 1.0
_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")


class ElevenLabsProvider:
    name = "elevenlabs"

    def __init__(self, client: httpx.AsyncClient, api_key: str, model: str = "scribe_v3"):
        self._client = client
        self._headers = {"xi-api-key": api_key}
        self._model = model

    async def transcribe(self, audio: bytes) -> tuple[str, list[tuple[float, float]]]:
        """The text exactly as spoken (fillers and false starts stay) and the
        start and end of every word in seconds."""
        data = await self._recognise(audio)
        await self._delete(data.get("transcription_id"))
        text = data.get("text")
        if not isinstance(text, str):
            raise ProviderError(self.name, "no text in the answer")
        return text, _word_times(data.get("words"))

    async def _recognise(self, audio: bytes) -> dict:
        fields = {
            "model_id": self._model,
            "language_code": "uk",
            "timestamps_granularity": "word",
            "tag_audio_events": "false",
            "no_verbatim": "false",
            "diarize": "false",
        }
        reason = "unknown"
        for attempt in range(2):
            try:
                response = await self._client.post(
                    URL,
                    headers=self._headers,
                    data=fields,
                    files={"file": ("voice.ogg", audio, "audio/ogg")},
                    timeout=TIMEOUT,
                )
            except httpx.HTTPError as exc:
                # No second try: the recording may have arrived and been charged for.
                reason = type(exc).__name__
                break
            if response.status_code == 200:
                try:
                    data = response.json()
                except ValueError:
                    data = None
                if isinstance(data, dict):
                    return data
                reason = "invalid JSON"
                break
            reason = f"HTTP {response.status_code}"
            if response.status_code not in RETRY_STATUSES:
                break
            if attempt == 0:
                await asyncio.sleep(BACKOFF_SECONDS)
        logger.warning("%s failed: %s", self.name, reason)
        raise ProviderError(self.name, reason)

    async def _delete(self, transcription_id) -> None:
        """Never raises: the user gets the review even if the clean-up failed."""
        if not isinstance(transcription_id, str) or not _ID.fullmatch(transcription_id):
            logger.warning("%s: the answer has no usable id, the transcript was not deleted", self.name)
            return
        reason = "unknown"
        for attempt in range(DELETE_ATTEMPTS):
            if attempt:
                await asyncio.sleep(BACKOFF_SECONDS * attempt)
            try:
                response = await self._client.delete(
                    f"{URL}/transcripts/{transcription_id}", headers=self._headers, timeout=DELETE_TIMEOUT
                )
            except httpx.HTTPError as exc:
                reason = type(exc).__name__
                continue
            if response.is_success or response.status_code == 404:
                return
            reason = f"HTTP {response.status_code}"
        logger.warning("%s: a transcript was not deleted (%s)", self.name, reason)


def _word_times(words) -> list[tuple[float, float]]:
    times = []
    for word in words if isinstance(words, list) else []:
        if not isinstance(word, dict) or word.get("type", "word") != "word":
            continue
        start, end = word.get("start"), word.get("end")
        if isinstance(start, int | float) and isinstance(end, int | float):
            times.append((float(start), float(end)))
    return times
