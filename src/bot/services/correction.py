"""'Перевір мене': model-based check with a strict structured result."""

from __future__ import annotations

import logging
import time

from bot.models.correction import CheckResult, ParseError, parse_check_response
from bot.providers.anthropic import CHECK_PROMPT_VERSION, LETTER_PROMPT_VERSION, SPEECH_PROMPT_VERSION
from bot.providers.base import ProviderError
from bot.services.letters import LetterReview, Task, parse_letter_review, task_prompt
from bot.services.limits import LlmBudget
from bot.services.speaking import Speech, SpeechReview, parse_speech_review, speech_prompt
from bot.services.speaking import Task as SpeakingTask
from bot.storage.repositories import CorrectionsRepository, MetricsRepository

logger = logging.getLogger(__name__)


class CheckUnavailable(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason  # "disabled" | "budget" | "provider" | "parse"


class CorrectionService:
    def __init__(
        self,
        llm,
        budget: LlmBudget | None,
        corrections: CorrectionsRepository,
        metrics: MetricsRepository,
        store_raw_text: bool = False,
    ):
        self.llm = llm
        self.budget = budget
        self.corrections = corrections
        self.metrics = metrics
        self.store_raw_text = store_raw_text

    @property
    def enabled(self) -> bool:
        return self.llm is not None

    def has_room(self, user_id: int) -> bool:
        """Is there a model call left for today? Asked before something that costs money too."""
        return self.budget is not None and self.budget.has_room(user_id)

    async def check(self, user_id: int, text: str) -> CheckResult:
        if self.llm is None or self.budget is None:
            raise CheckUnavailable("disabled")
        if not await self.budget.try_consume(user_id):
            raise CheckUnavailable("budget")
        started = time.monotonic()
        try:
            raw = await self.llm.check(text)
        except ProviderError:
            self.metrics.incr("provider_error.llm")
            raise CheckUnavailable("provider") from None
        self.metrics.incr("source.llm", int((time.monotonic() - started) * 1000))
        try:
            result = parse_check_response(raw, text)
        except ParseError as exc:
            logger.warning("check: model output rejected (%s)", exc)
            self.metrics.incr("provider_error.llm_parse")
            raise CheckUnavailable("parse") from None
        self._store(user_id, result, text, CHECK_PROMPT_VERSION, self.llm.model)
        return result

    def _store(self, user_id: int, result: CheckResult, text: str, prompt_version: str, model: str) -> None:
        for correction in result.corrections:
            self.corrections.add(
                user_id,
                correction,
                model=model,
                prompt_version=prompt_version,
                raw_text=text if self.store_raw_text else None,
            )

    async def review_letter(self, user_id: int, task: Task, text: str) -> LetterReview:
        """Grades a B2 text."""
        prompt = task_prompt(task, text)
        return await self._review(
            user_id,
            "letter",
            LETTER_PROMPT_VERSION,
            text,
            lambda careful: self.llm.review_letter(prompt, careful),
            lambda raw: parse_letter_review(raw, task, text),
        )

    async def review_speech(self, user_id: int, task: SpeakingTask, speech: Speech) -> SpeechReview:
        """Grades a B2 monologue by its transcript."""
        prompt = speech_prompt(task, speech)
        return await self._review(
            user_id,
            "speaking",
            SPEECH_PROMPT_VERSION,
            speech.text,
            lambda careful: self.llm.review_speech(prompt, careful),
            lambda raw: parse_speech_review(raw, task, speech),
        )

    async def _review(self, user_id: int, kind: str, version: str, text: str, ask, parse):
        """The stronger model first; if it fails or its answer cannot be read,
        the usual one."""
        if self.llm is None or self.budget is None:
            raise CheckUnavailable("disabled")
        if not await self.budget.try_consume(user_id):
            raise CheckUnavailable("budget")
        started = time.monotonic()
        reason = "provider"
        for careful in (True, False):
            try:
                review = parse(await ask(careful))
            except ProviderError:
                self.metrics.incr("provider_error.llm")
                reason = "provider"
            except ParseError as exc:
                logger.warning("%s: model output rejected (%s)", kind, exc)
                self.metrics.incr("provider_error.llm_parse")
                reason = "parse"
            else:
                self.metrics.incr("source.llm", int((time.monotonic() - started) * 1000))
                # Who really answered: the quality in /stats is counted by model.
                model = self.llm.lesson_model if careful else self.llm.model
                self._store(user_id, review.check, text, version, model)
                return review
        raise CheckUnavailable(reason)
