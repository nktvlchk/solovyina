"""The recordings of «🎧 Аудіювання»: a script in, a Telegram voice message out.

The bot has one Ukrainian voice (gTTS). To make a talk of two people out of it,
the host is lowered with ffmpeg, which comes as a package (imageio-ffmpeg).
gTTS takes 100 characters at a time and cuts a longer text at every comma, so
the script is cut here instead: at the ends of sentences, at commas only when a
sentence is too long. The silence around each piece is replaced with pauses of
a known length.

A recording takes up to a minute to make, so it is started while the statements
are being read, and Telegram keeps the result (see RecordingsRepository).
"""

from __future__ import annotations

import array
import asyncio
import io
import logging
import re
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from bot.services.hearing import Task

logger = logging.getLogger(__name__)

RATE = 24_000  # samples a second: gTTS gives as many
LIMIT = 100  # characters in one request
LOW = 0.8  # the host's voice: how much lower than the original
QUIET = 300  # of 32767: below it is silence
PAUSES = {"comma": 0.12, "sentence": 0.4, "turn": 0.6, "news": 1.5}  # seconds


class RecordingError(Exception):
    pass


@dataclass(frozen=True)
class Recording:
    data: bytes  # OGG with Opus, as Telegram wants a voice message
    seconds: int


def pieces(text: str) -> list[str]:
    """The text in parts of up to LIMIT characters that can be said in one breath."""
    parts: list[str] = []
    for sentence in re.split(r"(?<=[.!?…])\s+(?=[^\sа-яґєії])", text.strip()):
        parts += _join(re.split(r"(?<=[,:;—])\s+", sentence)) if len(sentence) > LIMIT else [sentence]
    return parts


def _join(clauses: list[str]) -> list[str]:
    parts = [""]
    for clause in clauses:
        for bit in [clause] if len(clause) <= LIMIT else clause.split():
            longer = f"{parts[-1]} {bit}".strip()
            if len(longer) <= LIMIT:
                parts[-1] = longer
            else:
                parts.append(bit)
    return parts


def _say(text: str) -> bytes:
    from gtts import gTTS

    buffer = io.BytesIO()
    gTTS(text=text, lang="uk", lang_check=False, timeout=10).write_to_fp(buffer)
    return buffer.getvalue()


def _ffmpeg(data: bytes, *options: str) -> bytes:
    from imageio_ffmpeg import get_ffmpeg_exe

    command = [get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", *options, "pipe:1"]
    done = subprocess.run(command, input=data, capture_output=True, timeout=60, check=True)  # noqa: S603
    return done.stdout


def _samples(sound: bytes, low: bool) -> array.array:
    """The sound without the silence around it, lowered if it is the host."""
    steps = [f"aresample={RATE}"]
    if low:  # slower and lower, then as fast as it was
        steps += [f"asetrate={round(RATE * LOW)}", f"aresample={RATE}", f"atempo={1 / LOW}"]
    options = ("-i", "pipe:0", "-af", ",".join(steps), "-ac", "1", "-f", "s16le")
    samples = array.array("h", _ffmpeg(sound, *options))
    if sys.byteorder == "big":
        samples.byteswap()
    return _trimmed(samples)


def _trimmed(samples: array.array) -> array.array:
    step = RATE // 100
    loud = [at for at in range(0, len(samples), step) if max(map(abs, samples[at : at + step])) > QUIET]
    if not loud:
        raise RecordingError("silence instead of speech")
    return samples[max(0, loud[0] - step) : loud[-1] + 2 * step]


def _script(task: Task) -> Iterator[tuple[str, bool, float]]:
    """What to say, in which voice, and the pause after it."""
    between = PAUSES["turn" if task.title else "news"]
    for turn in task.speech:
        parts = pieces(turn.text)
        for number, part in enumerate(parts, 1):
            if number == len(parts):
                pause = between
            else:
                pause = PAUSES["sentence" if part[-1] in ".!?…»" else "comma"]
            yield part, turn.low, pause


def record(task: Task, say: Callable[[str], bytes] = _say) -> Recording:
    samples = array.array("h")
    for text, low, pause in _script(task):
        samples += _samples(_twice(say, text), low)
        samples += array.array("h", bytes(2 * round(RATE * pause)))
    seconds = round(len(samples) / RATE)
    if sys.byteorder == "big":
        samples.byteswap()
    options = ("-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "pipe:0", "-c:a", "libopus", "-b:a", "32k")
    return Recording(_ffmpeg(samples.tobytes(), *options, "-f", "ogg"), seconds)


def _twice(say: Callable[[str], bytes], text: str) -> bytes:
    """Dozens of requests in a row: one that fails is not the end."""
    try:
        return say(text)
    except Exception:
        time.sleep(1)
        return say(text)


class Recorder:
    """Makes each recording once, however many people wait for it."""

    def __init__(self, make: Callable[[Task], Recording] = record, timeout: float = 150):
        self._make = make
        self._timeout = timeout
        self._jobs: dict[str, asyncio.Task[Recording | None]] = {}

    def prepare(self, task: Task) -> asyncio.Task[Recording | None]:
        """Start in the background, or join what is running or ready."""
        job = self._jobs.get(task.id)
        if job is None:
            job = self._jobs[task.id] = asyncio.create_task(self._run(task))
        return job

    async def _run(self, task: Task) -> Recording | None:
        started = time.monotonic()
        try:
            made = await asyncio.wait_for(asyncio.to_thread(self._make, task), self._timeout)
        except Exception as exc:
            logger.warning("recording %s failed: %s", task.id, type(exc).__name__)
            self.forget(task)  # the next tap tries again
            return None
        logger.info("recording %s: %d s, made in %.0f s", task.id, made.seconds, time.monotonic() - started)
        return made

    def is_ready(self, task: Task) -> bool:
        job = self._jobs.get(task.id)
        return job is not None and job.done()

    async def get(self, task: Task) -> Recording:
        made = await asyncio.shield(self.prepare(task))
        if made is None:
            raise RecordingError("not made")
        return made

    def forget(self, task: Task) -> None:
        """Telegram has it now, or it was not made."""
        self._jobs.pop(task.id, None)
