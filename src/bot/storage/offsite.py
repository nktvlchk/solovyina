"""The daily copies once more, in a bucket: they outlive the volume of the database.

The bucket is never made to look like the volume. After the loss of a volume the
bot starts with an empty database, and that must not push out the good copies:
a copy leaves the bucket only because of its age, and today's is not sent twice.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from datetime import date
from pathlib import Path

from bot.providers.bucket import Bucket
from bot.storage.backup import clean_copy, copies, copy_name, is_copy, is_old

logger = logging.getLogger(__name__)

PREFIX = "bot-"


class OffsiteCopies:
    def __init__(self, bucket: Bucket):
        self.bucket = bucket
        self._done: date | None = None

    async def names(self) -> list[str]:
        """The copies in the bucket, oldest first. Any other file there is left alone."""
        return [name for name in await self.bucket.names(PREFIX) if is_copy(name)]

    async def send(self, db_path: str | Path, today: date) -> bool:
        """Today's copy goes to the bucket if it is not there; then the old ones are deleted."""
        if self._done == today:
            return False
        name = copy_name(today)
        local = next((path for path in copies(db_path) if path.name == name), None)
        if local is None:
            return False
        there = await self.names()
        if name not in there:
            await self.bucket.put(name, await asyncio.to_thread(local.read_bytes))
        for old in there:
            if is_old(old, today):
                await self.bucket.delete(old)
        self._done = today
        return name not in there

    async def forget_user(self, delete) -> None:
        """Delete one user's rows from every copy in the bucket. Raises ProviderError.

        The copies are changed there and not replaced with the ones on the volume:
        after the loss of a volume there are none."""
        with tempfile.TemporaryDirectory() as folder:
            for name in await self.names():
                path = Path(folder) / name
                path.write_bytes(await self.bucket.get(name))
                if await asyncio.to_thread(clean_copy, path, delete):
                    await self.bucket.put(name, path.read_bytes())
                else:
                    await self.bucket.delete(name)
