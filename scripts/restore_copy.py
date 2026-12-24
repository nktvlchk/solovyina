#!/usr/bin/env python3
"""Bring a copy of the database back from the bucket. Run it where the bot runs.

    python scripts/restore_copy.py                          # which copies there are
    python scripts/restore_copy.py bot-2026-12-23.sqlite3   # take this one

The copy is checked and put next to the database as `restore.sqlite3`. Nothing
changes until the bot is restarted: then it takes the file's place, and the
replaced database stays in `backups/` (see DEPLOY_GUIDE.md).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src")]

from dotenv import load_dotenv

from bot.config import ConfigError, Settings
from bot.providers.base import ProviderError, make_client
from bot.providers.bucket import Bucket
from bot.storage.backup import RESTORE_NAME, BadCopy, check_copy


async def restore(bucket: Bucket, database: Path, name: str | None) -> str:
    names = await bucket.names("bot-")
    if name is None:
        return "\n".join(names) or "There are no copies in the bucket."
    if name not in names:
        raise ValueError(f"There is no {name} in the bucket.")
    draft = database.parent / "restore.tmp"
    draft.parent.mkdir(parents=True, exist_ok=True)
    try:
        draft.write_bytes(await bucket.get(name))
        check_copy(draft)
        draft.replace(database.parent / RESTORE_NAME)
    finally:
        draft.unlink(missing_ok=True)
    return f"{name} is ready. Restart the bot to use it."


async def run(settings: Settings, name: str | None) -> str:
    async with make_client(settings.http_timeout_seconds) as client:
        bucket = Bucket(
            client,
            settings.backup_bucket,
            settings.backup_endpoint,
            settings.backup_region,
            settings.backup_access_key_id,
            settings.backup_secret_access_key,
        )
        return await restore(bucket, settings.database_path, name)


def main() -> int:
    load_dotenv()
    try:
        settings = Settings.from_env()
        if not settings.backup_bucket:
            raise ConfigError("the BACKUP_… variables are not set")
        print(asyncio.run(run(settings, sys.argv[1] if len(sys.argv) > 1 else None)))
    except BadCopy as exc:
        print(f"The copy is not usable: {exc}", file=sys.stderr)
        return 1
    except (ConfigError, ProviderError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
