"""/progress and the log of right and wrong answers behind it."""

import datetime as dt

from bot.handlers import common, progress
from bot.models.correction import Correction, CorrectionType, Severity, Verdict
from tests.conftest import make_context, make_update


def confirm(svc, original: str, replacement: str, type_: str, user_id: int = 1) -> None:
    correction = Correction(
        id=f"c-{original}",
        original=original,
        replacement=replacement,
        type=CorrectionType(type_),
        severity=Severity.ERROR,
        explanation="пояснення",
        confidence=0.9,
    )
    svc.corrections.add(user_id, correction, "fake-model", "check-v3")
    svc.corrections.set_verdict(correction.id, user_id, Verdict.ERROR)


async def test_progress_and_week_window(make_services):
    svc = make_services()
    confirm(svc, "в", "у", "grammar")
    confirm(svc, "магазін", "магазин", "spelling")
    old = dt.datetime.now(dt.UTC) - dt.timedelta(days=8)
    svc.practice.record(1, True, now=old)
    svc.practice.record(1, True)
    svc.practice.record(1, False)
    update = make_update("/progress")
    await progress.cmd_progress(update, make_context(svc))
    text = update.effective_message.sent[-1]["text"]
    assert "1 із 2 вірних" in text
    assert "граматика" in text and "орфографія" in text
    assert "Цей тиждень" in text


async def test_progress_without_answers_shows_where_to_start(make_services):
    update = make_update("/progress")
    await progress.cmd_progress(update, make_context(make_services()))
    assert "/topics" in update.effective_message.sent[-1]["text"]


async def test_delete_and_retention_cover_the_log(make_services):
    svc = make_services()
    svc.practice.record(1, True)
    svc.practice.record(2, False)
    await common.on_delete_callback(make_update(callback="del:yes", user_id=1), make_context(svc))
    left = svc.db.query("SELECT user_id FROM practice_log")
    assert [row["user_id"] for row in left] == [2]

    svc.practice.record(1, True)
    svc.db.execute("UPDATE practice_log SET created_at = datetime('now', '-400 days')")
    svc.privacy.purge_older_than(180)
    assert svc.db.query("SELECT COUNT(*) AS n FROM practice_log")[0]["n"] == 0


async def test_privacy_copy_mentions_practice(make_services):
    svc = make_services()
    privacy = make_update("/privacy")
    await common.cmd_privacy(privacy, make_context(svc))
    text = privacy.effective_message.sent[-1]["text"]
    assert "результати тренувань" in text and "не саме слово" in text and "Мої слова" in text
    prompt = make_update("/delete_my_data")
    await common.cmd_delete_my_data(prompt, make_context(svc))
    assert "результати тренувань" in prompt.effective_message.sent[-1]["text"]
