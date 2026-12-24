"""Copies of the database in a bucket: sent once a day, cleaned on request, brought back."""

import logging
import sqlite3
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from scripts.restore_copy import restore

from bot.app import make_todays_copy
from bot.config import Settings
from bot.handlers import common
from bot.providers.base import ProviderError
from bot.providers.bucket import Bucket, signed_headers
from bot.storage import backup
from bot.storage.offsite import OffsiteCopies
from tests.conftest import make_context, make_update

DAY = date(2026, 12, 23)
BACKUP = {
    "BACKUP_BUCKET": "box",
    "BACKUP_ENDPOINT": "https://storage.example.com",
    "BACKUP_ACCESS_KEY_ID": "test-id",
    "BACKUP_SECRET_ACCESS_KEY": "test-secret",
}


class Storage:
    """The other side: keeps the files and answers like S3."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.requests: list[tuple[str, str]] = []
        self.failures: list[int] = []  # statuses to answer with first
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "box.storage.example.com" and request.url.scheme == "https"
        assert "Credential=test-id/" in request.headers["authorization"]
        name = request.url.path.lstrip("/")
        self.requests.append((request.method, name))
        if self.down:
            raise httpx.ConnectError("no route")
        if self.failures:
            return httpx.Response(self.failures.pop(0))
        if request.method == "PUT":
            self.files[name] = request.content
        elif request.method == "DELETE":
            self.files.pop(name, None)
            return httpx.Response(204)
        elif not name:
            prefix = request.url.params["prefix"]
            keys = "".join(f"<Contents><Key>{n}</Key></Contents>" for n in self.files if n.startswith(prefix))
            return httpx.Response(200, text=f"<ListBucketResult>{keys}</ListBucketResult>")
        elif name not in self.files:
            return httpx.Response(404)
        else:
            return httpx.Response(200, content=self.files[name])
        return httpx.Response(200)

    def bucket(self) -> Bucket:
        client = httpx.AsyncClient(transport=httpx.MockTransport(self))
        return Bucket(client, "box", "https://storage.example.com", "auto", "test-id", "test-secret", 0)


@pytest.fixture
def storage() -> Storage:
    return Storage()


@pytest.fixture
def svc(make_services, tmp_path, storage):
    services = make_services(DATABASE_PATH=str(tmp_path / "bot.sqlite3"))
    services.offsite = OffsiteCopies(storage.bucket())
    for user in (5, 6):
        _add_user(services, user)
    return services


def _add_user(svc, user) -> None:
    svc.db.execute("INSERT INTO user_settings(user_id, direction) VALUES (?, ?)", (user, "auto"))


def _users(content: bytes, tmp_path) -> set[int]:
    path = tmp_path / "look.sqlite3"
    path.write_bytes(content)
    conn = sqlite3.connect(path)
    try:
        return {row[0] for row in conn.execute("SELECT user_id FROM user_settings")}
    finally:
        conn.close()


async def _delete_my_data(svc, user: int) -> list[str]:
    shown = []

    async def answer():
        return None

    async def edit(text, **_kwargs):
        shown.append(text)

    update = make_update("", user_id=user)
    update.callback_query = SimpleNamespace(data="del:yes", answer=answer, edit_message_text=edit)
    await common.on_delete_callback(update, make_context(svc))
    return shown


@pytest.mark.parametrize(
    ("method", "path", "query", "body", "signature"),
    [
        (
            "PUT",
            "/bot-2026-12-23.sqlite3",
            "",
            b"copy",
            "53ea66169b95beab08dc103a4f717545553c4544f17c409168add628bc064b53",
        ),
        (
            "GET",
            "/",
            "list-type=2&prefix=bot-",
            b"",
            "3458c5be7d1ea43bf38c70b64466d206b8cf5d7e454ff4602cf570d587e0cb22",
        ),
    ],
)
def test_the_signature_is_the_one_amazons_library_makes(method, path, query, body, signature):
    headers = signed_headers(  # the expected values come from botocore, S3SigV4Auth
        method,
        "box.storage.example.com",
        path,
        query,
        body,
        region="auto",
        access_key_id="test-id",
        secret_access_key="test-secret",
        now=datetime(2026, 12, 23, 10, tzinfo=UTC),
    )
    assert headers["authorization"].endswith(f"Signature={signature}")


async def test_a_short_failure_is_tried_again_and_a_refusal_is_not(storage, caplog):
    storage.failures = [503, 500]
    await storage.bucket().put("bot-2026-12-23.sqlite3", b"copy")
    assert storage.files == {"bot-2026-12-23.sqlite3": b"copy"}
    storage.requests.clear()
    storage.failures = [403]
    with pytest.raises(ProviderError, match="HTTP 403"):
        await storage.bucket().names("bot-")
    assert len(storage.requests) == 1
    assert "test-secret" not in caplog.text and "example.com" not in caplog.text


async def test_one_copy_a_day_and_a_week_of_them(svc, storage, tmp_path):
    for n in range(10):
        await make_todays_copy(svc, DAY + timedelta(days=n))
    assert sorted(storage.files) == [path.name for path in backup.copies(svc.db.path)]
    assert len(storage.files) == 7
    assert _users(storage.files["bot-2027-01-01.sqlite3"], tmp_path) == {5, 6}
    storage.requests.clear()
    await make_todays_copy(svc, DAY + timedelta(days=9))
    assert not storage.requests  # nothing to do until tomorrow


async def test_a_failed_copy_is_sent_an_hour_later(svc, storage):
    storage.down = True
    await make_todays_copy(svc, DAY)
    assert not storage.files and len(backup.copies(svc.db.path)) == 1
    storage.down = False
    await make_todays_copy(svc, DAY)
    assert list(storage.files) == ["bot-2026-12-23.sqlite3"]


async def test_an_empty_database_after_a_lost_volume_does_not_push_out_the_copies(
    make_services, svc, storage, tmp_path
):
    await make_todays_copy(svc, DAY - timedelta(days=1))
    await make_todays_copy(svc, DAY)
    fresh = make_services(DATABASE_PATH=str(tmp_path / "new" / "bot.sqlite3"))
    fresh.offsite = OffsiteCopies(storage.bucket())
    await make_todays_copy(fresh, DAY)
    assert len(storage.files) == 2
    _add_user(fresh, 5)
    await _delete_my_data(fresh, 5)  # and a request in that state cleans them, not deletes
    for content in storage.files.values():
        assert _users(content, tmp_path) == {6}


async def test_delete_my_data_reaches_the_bucket(svc, storage, tmp_path):
    svc.db.execute(
        "INSERT INTO saved_words(user_id, word, translation) VALUES (5, 'дуже-рідкісне-слово', 'x')"
    )
    await make_todays_copy(svc, DAY)
    assert "дуже-рідкісне-слово".encode() in storage.files["bot-2026-12-23.sqlite3"]
    storage.files["bot-2026-12-22.sqlite3"] = b"damaged" * 1000
    storage.files["bot-notes.txt"] = b"not ours"
    shown = await _delete_my_data(svc, 5)
    assert shown[-1].startswith("✅")
    # The damaged copy cannot be cleaned, so it is not kept; a file that is not a copy is not touched.
    assert sorted(storage.files) == ["bot-2026-12-23.sqlite3", "bot-notes.txt"]
    content = storage.files["bot-2026-12-23.sqlite3"]
    assert _users(content, tmp_path) == {6}
    assert "дуже-рідкісне-слово".encode() not in content  # not in the free pages either


async def test_the_user_is_told_when_the_bucket_cannot_be_reached(svc, storage, tmp_path):
    await make_todays_copy(svc, DAY)
    storage.down = True
    shown = await _delete_my_data(svc, 5)
    assert shown[-1].startswith("⚠️") and "/delete_my_data" in shown[-1]
    assert not svc.db.query("SELECT 1 FROM user_settings WHERE user_id = 5")
    storage.down = False
    assert (await _delete_my_data(svc, 5))[-1].startswith("✅")
    assert _users(storage.files["bot-2026-12-23.sqlite3"], tmp_path) == {6}


async def test_a_deleted_row_does_not_travel_into_a_new_copy(svc, storage):
    svc.db.execute("UPDATE user_settings SET direction = 'дуже-рідкісне-слово' WHERE user_id = 5")
    await _delete_my_data(svc, 5)
    await make_todays_copy(svc, DAY)
    assert "дуже-рідкісне-слово".encode() not in storage.files["bot-2026-12-23.sqlite3"]


async def test_bringing_a_copy_back(svc, storage, tmp_path):
    await make_todays_copy(svc, DAY)
    storage.files["bot-2026-12-22.sqlite3"] = b"damaged" * 1000
    bucket, database = storage.bucket(), tmp_path / "new" / "bot.sqlite3"
    assert (await restore(bucket, database, None)).split() == sorted(storage.files)
    with pytest.raises(backup.BadCopy):
        await restore(bucket, database, "bot-2026-12-22.sqlite3")
    with pytest.raises(ValueError):
        await restore(bucket, database, "bot-2020-01-01.sqlite3")
    assert not list(database.parent.iterdir())
    await restore(bucket, database, "bot-2026-12-23.sqlite3")
    assert backup.apply_pending_restore(database, DAY)
    assert _users(database.read_bytes(), tmp_path) == {5, 6}


def test_all_the_settings_or_none(make_services, caplog):
    env = {"TELEGRAM_BOT_TOKEN": "42:TEST"}
    settings = Settings.from_env(env | BACKUP)
    assert (settings.backup_bucket, settings.backup_region) == ("box", "auto")
    assert "test-secret" not in repr(settings) and "test-id" not in repr(settings)
    assert not caplog.records
    for wrong in ({"BACKUP_BUCKET": ""}, {"BACKUP_ENDPOINT": "http://storage.example.com"}):
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            assert not Settings.from_env(env | BACKUP | wrong).backup_bucket
        assert "copies in a bucket are off" in caplog.text and "test-secret" not in caplog.text
    assert make_services(**BACKUP).offsite and not make_services().offsite


async def test_privacy_names_the_bucket_only_when_it_is_used(make_services):
    for settings, named in ((BACKUP, True), ({}, False)):
        update = make_update("/privacy")
        await common.cmd_privacy(update, make_context(make_services(**settings)))
        assert ("закритому сховищі" in update.effective_message.sent[0]["text"]) is named
