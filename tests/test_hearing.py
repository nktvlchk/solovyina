"""🎧 Аудіювання B2: the texts, the recordings, the way through a part."""

import asyncio
import itertools
import re
import subprocess
from types import SimpleNamespace

import pytest
from telegram.error import BadRequest

from bot.formatting import points
from bot.handlers import exam
from bot.handlers import hearing as hh
from bot.services import recorder as rec
from bot.services.hearing import PARTS, TASKS, next_task, put_mark, score, tasks_of
from bot.storage.database import Database
from bot.storage.repositories import RecordingsRepository
from tests.conftest import make_context, make_update


def speech(task):
    return " ".join(turn.text for turn in task.speech)


def right_marks(task):
    return "".join("t" if statement.right else "f" for statement in task.statements)


# ------------------------------------------------------------------ the texts


def test_three_variants_of_each_part_in_the_format_of_the_exam():
    assert [len(tasks_of(part)) for part in PARTS] == [3, 3]
    assert {task.size for task in tasks_of("1")} == {5} and {task.size for task in tasks_of("2")} == {10}
    assert all(len(task.speech) == 7 and not task.title for task in tasks_of("1"))  # hello, five, bye
    for task in tasks_of("2"):
        lows = [turn.low for turn in task.speech]
        assert lows == [number % 2 == 0 for number in range(len(lows))]  # they take turns, the host opens
        assert len({turn.speaker for turn in task.speech}) == 2


@pytest.mark.parametrize("task", TASKS.values(), ids=list(TASKS))
def test_statements_are_mixed_and_quotes_are_word_for_word(task):
    truths = [statement.right for statement in task.statements]
    assert 0.3 <= sum(truths) / len(truths) <= 0.6
    text = speech(task).casefold()
    for statement in task.statements:
        assert statement.text.endswith(".") and statement.text.casefold() not in text
        for quote in re.findall("«(.+?)»", statement.reason):
            assert quote.casefold().strip("… .") in text, quote


@pytest.mark.parametrize("task", TASKS.values(), ids=list(TASKS))
def test_the_script_is_easy_to_say_aloud(task):
    text = speech(task) + " ".join(statement.text for statement in task.statements)
    assert not re.search(r"[ыэёъЫЭЁЪa-zA-Z\d]", text)  # digits would be read in the wrong case
    assert 200 <= len(speech(task).split()) <= 450
    assert len(hh.format_speech(task)) < 4000 and len(hh.format_result(task, "t" * task.size)) < 4000


# ------------------------------------------------------------------ the recording


@pytest.mark.parametrize("task", TASKS.values(), ids=list(TASKS))
def test_pieces_fit_one_request_and_lose_nothing(task):
    parts = [part for turn in task.speech for part in rec.pieces(turn.text)]
    assert all(len(part) <= rec.LIMIT for part in parts)
    assert " ".join(parts) == speech(task)


def test_a_sentence_is_cut_only_when_it_is_long():
    assert rec.pieces("Так, звісно. А ви? Ні!") == ["Так, звісно.", "А ви?", "Ні!"]
    long = f"{'а' * 60}, {'б' * 60}, в."
    assert rec.pieces(long) == [f"{'а' * 60},", f"{'б' * 60}, в."]
    assert max(map(len, rec.pieces("слово " * 40))) <= rec.LIMIT  # not a single comma


def tone(text):
    """What gTTS gives, but a tone of 200 Hz: silence, a second of sound, silence."""
    from imageio_ffmpeg import get_ffmpeg_exe

    source = ["-f", "lavfi", "-i", "sine=frequency=200:sample_rate=24000:duration=1"]
    silence = ["-af", "adelay=500,apad=pad_dur=0.7"]
    command = [get_ffmpeg_exe(), "-loglevel", "error", *source, *silence, "-f", "mp3", "pipe:1"]
    return subprocess.run(command, capture_output=True, check=True).stdout


def test_the_host_sounds_lower_but_not_slower():
    sound = tone("")
    heard = {}
    for low in (False, True):
        samples = rec._samples(sound, low)
        assert 0.95 < len(samples) / rec.RATE < 1.15  # the silence around is gone
        middle = samples[rec.RATE // 4 : 3 * rec.RATE // 4]
        heard[low] = 2 * sum(a < 0 <= b for a, b in itertools.pairwise(middle))
    assert heard[False] == pytest.approx(200, abs=8) and heard[True] == pytest.approx(160, abs=8)


def test_a_recording_is_a_telegram_voice_of_the_right_length(monkeypatch):
    sound, calls = tone(""), []

    def say(text):
        calls.append(text)
        if len(calls) == 1:
            raise OSError("one request failed")
        return sound

    monkeypatch.setattr(rec.time, "sleep", lambda seconds: None)
    task = TASKS["1-1"]
    made = rec.record(task, say)
    assert made.data.startswith(b"OggS") and b"OpusHead" in made.data[:100]
    said = len(calls) - 1
    assert calls[0] == calls[1] and said == sum(len(rec.pieces(turn.text)) for turn in task.speech)
    assert said < made.seconds < said * 2.2


def test_silence_is_not_a_recording():
    with pytest.raises(rec.RecordingError):
        rec._trimmed(rec.array.array("h", [0] * rec.RATE))


async def test_everyone_waits_for_the_same_recording():
    made = []

    def make(task):
        made.append(task.id)
        return rec.Recording(b"OggS", 60)

    recorder = rec.Recorder(make)
    task = TASKS["1-1"]
    recorder.prepare(task)
    assert [await recorder.get(task), await recorder.get(task)] == [rec.Recording(b"OggS", 60)] * 2
    assert made == ["1-1"] and recorder.is_ready(task)
    recorder.forget(task)
    assert not recorder.is_ready(task)


async def test_after_a_failure_the_next_tap_tries_again():
    answers = [OSError("no network"), rec.Recording(b"OggS", 60)]

    def make(task):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    recorder = rec.Recorder(make)
    with pytest.raises(rec.RecordingError):
        await recorder.get(TASKS["1-1"])
    assert (await recorder.get(TASKS["1-1"])).seconds == 60


def test_a_recording_of_the_old_text_is_not_played():
    files = RecordingsRepository(Database(":memory:"))
    files.save("1-1", "old", "file:1")
    assert files.get("1-1", "old") == "file:1"
    assert files.get("1-1", "new") is None and files.get("1-2", "old") is None
    files.save("1-1", "new", "file:2")
    assert files.get("1-1", "new") == "file:2"
    files.forget("1-1")
    assert files.get("1-1", "new") is None
    assert len({task.version for task in TASKS.values()}) == len(TASKS)


# ------------------------------------------------------------------ the way through


@pytest.fixture
def ctx(make_services):
    svc = make_services()
    ctx = make_context(svc)
    ctx.svc, ctx.made = svc, []

    def make(task):
        ctx.made.append(task.id)
        return rec.Recording(b"OggS", 90)

    svc.recorder = rec.Recorder(make)
    return ctx


def buttons(markup):
    return [(button.text, button.callback_data) for row in markup.inline_keyboard for button in row]


def data_of(markup, text):
    return next(data for label, data in buttons(markup) if text in label)


async def press(ctx, data):
    update = make_update(callback=data)
    await hh.on_hearing_callback(update, ctx)
    return update


async def test_the_menu_has_both_parts_and_the_podcasts(ctx):
    update = make_update("/listen")
    await hh.cmd_listen(update, ctx)
    sent = update.effective_message.sent[0]
    assert "Аудіювання B2" in sent["text"]
    assert buttons(sent["reply_markup"]) == [
        ("📻 1. Новини · 0/3", "hr:p:1"),
        ("🎤 2. Інтерв'ю · 0/3", "hr:p:2"),
        ("🎙 Подкасти за темами", "ls:m"),
        ("⬅️ Назад", "ex:m"),
    ]
    page = make_update("/exam")
    await exam.cmd_exam(page, ctx)
    assert ("🎧 Аудіювання", "hr:m") in buttons(page.effective_message.sent[0]["reply_markup"])


async def test_statements_then_the_recording_then_the_answers(ctx):
    task = TASKS["2-1"]
    opened = (await press(ctx, "hr:p:2")).effective_message.sent[-1]
    assert "60 секунд" in opened["text"] and task.statements[9].text in opened["text"]
    assert [label for label, _ in buttons(opened["reply_markup"])] == ["🎧 Увімкнути запис", "⬅️ Назад"]
    played = await press(ctx, data_of(opened["reply_markup"], "Увімкнути"))
    assert ctx.made == ["2-1"]  # begun when the task was opened, not once more
    voice = played.effective_message.voices[0]
    assert voice["data"] == b"OggS" and voice["duration"] == 90
    assert "поки слухаєте" in played.callback_query.edited_text[-1]
    markup = played.callback_query.markup
    assert [len(row) for row in markup.inline_keyboard] == [4, 4, 4, 4, 4, 1]
    assert all(len(data.encode()) <= 64 for _, data in buttons(markup))
    for number, statement in enumerate(task.statements, 1):
        answer = "так" if statement.right else "ні"
        update = await press(ctx, data_of(markup, f"{number} {answer}"))
        markup = update.callback_query.markup
        assert f"● {number} {answer}" in [label for label, _ in buttons(markup)]
        assert "✅" not in update.callback_query.edited_text[-1]  # nothing is said before the check
    checked = (await press(ctx, data_of(markup, "Перевірити"))).callback_query
    assert "10 з 10" in checked.edited_text[-1] and "30 балів із 30" in checked.edited_text[-1]
    assert next_task("2", ctx.svc.quiz_progress.stats(1)).id == "2-2"
    assert ctx.svc.practice.week(1) == (10, 10)
    text = (await press(ctx, data_of(checked.markup, "Текст"))).effective_message.sent[-1]["text"]
    assert "<b>Богдан:</b>" in text and "<b>Оксана:</b>" in text


async def test_the_second_listener_gets_the_kept_file(ctx):
    await press(ctx, "hr:l:1-1:abc")
    again = await press(ctx, "hr:l:1-1:abd")
    assert ctx.made == ["1-1"] and again.effective_message.voices[0]["data"] == "voice-file"
    assert again.effective_message.sent == []  # nothing to wait for
    # Telegram no longer knows the file: made once more, without a word about it
    update = make_update(callback="hr:l:1-1:abe")
    reply = update.effective_message.reply_voice.side_effect

    async def refuse(voice, **kwargs):
        if isinstance(voice, str):
            raise BadRequest("wrong file identifier")
        return await reply(voice, **kwargs)

    update.effective_message.reply_voice.side_effect = refuse
    await hh.on_hearing_callback(update, ctx)
    assert ctx.made == ["1-1", "1-1"] and update.effective_message.voices[0]["data"] == b"OggS"


async def test_no_recording_is_said_plainly_and_the_button_stays(ctx):
    def broken(task):
        raise OSError("no network")

    ctx.svc.recorder = rec.Recorder(broken)
    update = await press(ctx, "hr:l:1-1:abc")
    texts = [sent["text"] for sent in update.effective_message.sent]
    assert texts == [hh.WAIT, hh.FAILED] and update.effective_message.deleted
    assert update.callback_query.edited_text == [] and ctx.user_data[hh.PLAYING] == set()


async def test_two_taps_send_one_recording(ctx):
    gate = asyncio.Event()

    class Slow:
        def is_ready(self, task):
            return False

        async def get(self, task):
            await gate.wait()
            return rec.Recording(b"OggS", 90)

        def forget(self, task):
            pass

    ctx.svc.recorder = Slow()
    first = asyncio.create_task(press(ctx, "hr:l:1-1:abc"))
    await asyncio.sleep(0)
    second = await press(ctx, "hr:l:1-1:abc")
    gate.set()
    assert len((await first).effective_message.voices) == 1
    assert second.effective_message.voices == [] and second.callback_query.answers == ["Запис уже готується."]


async def test_quick_taps_are_not_lost_and_an_answer_can_be_changed(ctx):
    empty = "-----"
    await press(ctx, f"hr:a:1-1:0t:{empty}:abc")
    # tapped before the message was edited, so the button still carries the empty line
    update = await press(ctx, f"hr:a:1-1:1f:{empty}:abc")
    assert data_of(update.callback_query.markup, "Перевірити") == "hr:c:1-1:tf---:abc"
    update = await press(ctx, "hr:a:1-1:0f:tf---:abc")
    assert data_of(update.callback_query.markup, "Перевірити") == "hr:c:1-1:ff---:abc"
    left = await press(ctx, "hr:c:1-1:ff---:abc")
    assert (
        left.callback_query.answers == ["Ще без відповіді: 3, 4, 5."] and not left.callback_query.edited_text
    )
    # another attempt begins anew; after a restart the buttons are enough
    update = await press(ctx, "hr:a:1-1:4t:--t--:abd")
    assert data_of(update.callback_query.markup, "Перевірити") == "hr:c:1-1:--t-t:abd"


async def test_the_last_edit_shows_every_tap_even_if_the_first_is_slow(ctx):
    shown = []

    def tap(number, delay):
        update = make_update(callback=f"hr:a:1-1:{number}t:-----:abc")

        async def edit(text, reply_markup=None, **kwargs):
            await asyncio.sleep(delay)
            shown.append(data_of(reply_markup, "Перевірити"))

        update.callback_query.edit_message_text = edit
        return hh.on_hearing_callback(update, ctx)

    await asyncio.gather(tap(0, 0.02), tap(1, 0))
    assert shown[-1] == "hr:c:1-1:tt---:abc"


async def test_the_result_shows_what_was_wrong_and_counts_once(ctx):
    task = TASKS["1-1"]
    marks = put_mark(right_marks(task), 1, "t")
    assert score(task, marks) == [True, False, True, True, True]
    for _ in range(2):
        text = (await press(ctx, f"hr:c:1-1:{marks}:abc")).callback_query.edited_text[-1]
    assert "4 з 5" in text and "12 балів із 15" in text and "ви відповіли «так»" in text
    assert text.count("❌") == 1 and task.statements[1].reason in text
    assert ctx.svc.practice.week(1) == (4, 5)
    rows = [row for row in ctx.svc.analytics.export_rows() if row["event"] == "hearing"]
    assert len(rows) == 1


@pytest.mark.parametrize(
    "data", ["hr:l:9-9:a", "hr:a:1-1:9t:-----:a", "hr:a:1-1:0t:---:a", "hr:c:1-1:x:a", "hr:"]
)
async def test_an_old_button_opens_the_menu(ctx, data):
    update = await press(ctx, data)
    assert "Аудіювання B2" in update.callback_query.edited_text[-1]


def test_points_are_declined():
    assert [points(n) for n in (0, 1, 3, 12, 15, 21, 24, 30)] == [
        "0 балів", "1 бал", "3 бали", "12 балів", "15 балів", "21 бал", "24 бали", "30 балів",
    ]  # fmt: skip


async def test_voice_is_not_required_in_the_answer_of_telegram(ctx):
    update = make_update(callback="hr:l:1-1:abc")
    update.effective_message.reply_voice.side_effect = None
    update.effective_message.reply_voice.return_value = SimpleNamespace(voice=None)
    await hh.on_hearing_callback(update, ctx)
    assert ctx.svc.recordings.get("1-1", TASKS["1-1"].version) is None
