"""A private S3-compatible bucket (Railway Storage Buckets): list, put, get, delete.

Four requests signed with AWS Signature Version 4 do not need an SDK. Object
names are plain (`bot-2026-12-23.sqlite3`), so nothing in a URL has to be escaped.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

from bot.providers.base import RETRY_STATUSES, ProviderError

logger = logging.getLogger(__name__)

NAME = "bucket"
TIMEOUT = httpx.Timeout(30.0, connect=5.0)  # a whole database, not a short answer
_PLAIN = re.compile(r"[A-Za-z0-9._-]+")
_KEY = re.compile(r"<Key>([^<]+)</Key>")


def _hmac(key: bytes, text: str) -> bytes:
    return hmac.new(key, text.encode(), hashlib.sha256).digest()


def signed_headers(
    method: str,
    host: str,
    path: str,
    query: str,
    body: bytes,
    *,
    region: str,
    access_key_id: str,
    secret_access_key: str,
    now: datetime,
) -> dict[str, str]:
    """The headers of one request. `query` is already sorted and escaped."""
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    scope = f"{stamp[:8]}/{region}/s3/aws4_request"
    headers = {"host": host, "x-amz-content-sha256": hashlib.sha256(body).hexdigest(), "x-amz-date": stamp}
    names = ";".join(headers)
    lines = "".join(f"{name}:{value}\n" for name, value in headers.items())
    request = "\n".join([method, path, query, lines, names, headers["x-amz-content-sha256"]])
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(request.encode()).hexdigest()])
    key = f"AWS4{secret_access_key}".encode()
    for part in (stamp[:8], region, "s3", "aws4_request"):
        key = _hmac(key, part)
    signature = _hmac(key, to_sign).hex()
    return headers | {
        "authorization": f"AWS4-HMAC-SHA256 Credential={access_key_id}/{scope}, "
        f"SignedHeaders={names}, Signature={signature}"
    }


class Bucket:
    def __init__(
        self,
        client: httpx.AsyncClient,
        name: str,
        endpoint: str,
        region: str,
        access_key_id: str,
        secret_access_key: str,
        backoff: float = 0.5,
    ):
        self._client = client
        self._host = f"{name}.{urlsplit(endpoint).netloc}"
        self._sign = {
            "region": region,
            "access_key_id": access_key_id,
            "secret_access_key": secret_access_key,
        }
        self._backoff = backoff

    async def names(self, prefix: str) -> list[str]:
        """Up to a thousand names, which is far more than a week of copies."""
        response = await self._send("GET", "", query=f"list-type=2&prefix={prefix}")
        if "<ListBucketResult" not in response.text:
            raise ProviderError(NAME, "unexpected list")
        return sorted(_KEY.findall(response.text))

    async def put(self, name: str, body: bytes) -> None:
        await self._send("PUT", name, body)

    async def get(self, name: str) -> bytes:
        return (await self._send("GET", name)).content

    async def delete(self, name: str) -> None:
        await self._send("DELETE", name)

    async def _send(self, method: str, name: str, body: bytes = b"", query: str = "") -> httpx.Response:
        if name and not _PLAIN.fullmatch(name):
            raise ProviderError(NAME, "unexpected name")
        url = f"https://{self._host}/{name}" + (f"?{query}" if query else "")
        reason = "unknown"
        for attempt in range(3):
            if attempt:
                await asyncio.sleep(self._backoff * 2 ** (attempt - 1))
            headers = signed_headers(
                method, self._host, f"/{name}", query, body, now=datetime.now(UTC), **self._sign
            )
            try:
                response = await self._client.request(
                    method, url, content=body, headers=headers, timeout=TIMEOUT
                )
            except httpx.HTTPError as exc:
                reason = type(exc).__name__
                continue
            if response.is_success:
                return response
            reason = f"HTTP {response.status_code}"
            if response.status_code not in RETRY_STATUSES:
                break
        logger.warning("%s: %s failed: %s", NAME, method, reason)
        raise ProviderError(NAME, reason)
