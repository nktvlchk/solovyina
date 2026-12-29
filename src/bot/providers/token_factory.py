"""Open models on Nebius Token Factory, through its OpenAI-compatible API.

For now only scripts/evaluate_check.py uses it, on our own examples: no text of
a user goes there. Logs contain only the status and the exception class.
"""

from __future__ import annotations

import logging

import httpx

from bot.providers.anthropic import CHECK_SYSTEM
from bot.providers.base import ProviderError

logger = logging.getLogger(__name__)

# The common address. A regional one is a little faster but stops working when
# Nebius moves the model: docs.tokenfactory.nebius.com/public-serverless
URL = "https://api.tokenfactory.nebius.com/v1/chat/completions"
TIMEOUT = httpx.Timeout(240.0, connect=10.0)
MAX_TOKENS = 16000  # thinking counts too: with a small limit the answer comes back empty
EFFORTS = ("none", "low", "high", "max")  # "none" switches thinking off, if the model can do without


class TokenFactoryProvider:
    name = "token_factory"

    def __init__(
        self, client: httpx.AsyncClient, api_key: str, model: str, effort: str | None = None, count=None
    ):
        self._client = client
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self.model = model
        self.effort = effort  # None: as the model does by itself
        self._count = count  # (kind, model, input tokens, output tokens), see services/spending.py

    async def check(self, text: str, system: str = CHECK_SYSTEM) -> str:
        return await self._ask(system, f"<text>\n{text}\n</text>", kind="check")

    async def _ask(self, system: str, user: str, kind: str) -> str:
        body: dict = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": MAX_TOKENS,
            "temperature": 1.0,  # what the makers of these models recommend
        }
        if self.effort:
            body["reasoning_effort"] = self.effort
        try:
            response = await self._client.post(URL, headers=self._headers, json=body, timeout=TIMEOUT)
        except httpx.HTTPError as exc:
            raise self._failed(type(exc).__name__) from None
        if response.status_code != 200:
            raise self._failed(f"HTTP {response.status_code}")
        try:
            data = response.json()
            choice = data["choices"][0]
            answer = (choice["message"].get("content") or "").strip()
            usage = data.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise self._failed("unexpected answer") from None
        if self._count is not None:
            # Counted before the check below: an answer that is all thinking is paid for too.
            self._count(kind, self.model, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        if not answer:
            raise self._failed(f"empty answer, {choice.get('finish_reason', 'unknown')}")
        return answer

    def _failed(self, reason: str) -> ProviderError:
        logger.warning("token factory request failed: %s", reason)
        return ProviderError(self.name, reason)
