"""🎙 Говоріння B2: topics, the rules the bot applies itself, and the way of a voice message."""

import asyncio
import json
import logging
import random
from types import SimpleNamespace

import httpx
import pytest

from bot.handlers import common, exam
from bot.handlers import letters as lh
from bot.handlers import speaking as sh
from bot.models.correction import ParseError
from bot.providers import elevenlabs
from bot.providers.base import ProviderError
from bot.providers.elevenlabs import ElevenLabsProvider
from bot.services.limits import SpeechBudget
from bot.services.speaking import (
    MAX_SECONDS,
    PARTS,
    TASKS,
    Speech,
    length_grade,
    long_pauses,
    next_task,
    parse_speech_review,
    speech_prompt,
    tasks_of,
    tidy,
)
from bot.services.stress import Stress
from tests.conftest import FakeLLM, FakeRecognizer, make_context, make_update

OPINION = TASKS["2-1"]
WORK = TASKS["1-1"]
TALK = (
    "На мою думку, дітям не треба мати смартфон у десять років. По-перше, вони багато часу дивляться "
    "у екран і мало гуляють. Наприклад, мій племінник приймає участь у грі до ночі, а вранці не може "
    "прокинутися в 7 годин. З іншого боку, батькам спокійніше, коли дитина на зв'язку."
)
SPEECH = Speech(TALK, 170, 1)


def answer(grades="BBB", corrections=None, **extra):
    task, expression, accuracy = grades
    if corrections is None:
        corrections = [fix("приймає участь", "бере участь", "calque")]
    data = {
        "topic": "A",
        "task": {"grade": task, "comment": "Думка зрозуміла."},
        "expression": {"grade": expression, "comment": "Лексика проста."},
        "accuracy": {"grade": accuracy, "comment": "Є калька."},
        "advice": ["Додайте висновок: «Отже, я вважаю, що…»"],
        "corrected_text": TALK.replace("приймає участь", "бере участь"),
        "corrections": corrections,
    }
    return json.dumps(data | extra, ensure_ascii=False)


def fix(original, replacement, kind="grammar", severity="error"):
    return {
        "original": original,
        "replacement": replacement,
        "type": kind,
        "severity": severity,
        "explanation": "Так правильно.",
        "confidence": 0.9,
    }


def labels(markup):
    return [button.text for row in markup.inline_keyboard for button in row]


def data_of(markup, start):
    return next(
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
        if button.callback_data.startswith(start)
    )


# ------------------------------------------------------------------- the tasks


def test_parts_follow_the_format_of_the_test():
    assert [(part.minutes, part.preparation) for part in PARTS.values()] == [(2, 0), (3, 5), (2, 3)]
    assert {part: len(tasks_of(part)) for part in PARTS} == {"1": 6, "2": 8, "3": 8}
    assert all(len(task.topics) == (1 if task.part.id == "1" else 2) for task in TASKS.values())
    for task in TASKS.values():
        assert len(f"sp:p:{task.part.id}:{task.id}".encode()) <= 64
        assert not set(sh.format_task(task).lower()) & set("ыэёъ")


def test_another_topic_is_never_the_same_one():
    assert all(next_task("2", random.Random(n), "2-3").id != "2-3" for n in range(40))


def test_long_pauses_are_counted_between_words():
    assert long_pauses([(0.0, 0.4), (0.9, 1.5), (4.5, 5.0), (12.0, 12.3)]) == 2
    assert long_pauses([]) == 0


@pytest.mark.parametrize(
    ("heard", "text", "fillers"),
    [
        ("Привіт! Е-е-е, ну що, яяя працюююю, е-е-е, керівником.", "Привіт! ну що, я працюю керівником.", 2),
        ("і миии влаштували в цьо-- цьому році стільки-тооо", "і ми влаштували в цьому році стільки-то", 0),
        ("Ііі, е-е-м, я керуююю, м-м.", "І я керую.", 2),
        ("це т-- дуже цікаво, ем, все", "це дуже цікаво все", 1),
        ("вони, е-е, отримують, е-е-е, це, а я думаю, е-е, що ні", "вони отримують це, а я думаю, що ні", 3),
        ("потрібен, ніж, е-е-е, ніж нам, дуже дуже", "потрібен, ніж нам, дуже дуже", 1),
        ("Ааа, хм. Мама — і ми, а не ум; 5 мм, він у Києві.", "Мама — і ми, а не ум; 5 мм, він у Києві.", 2),
    ],
)
def test_fillers_and_broken_words_are_taken_out(heard, text, fillers):
    assert tidy(heard) == (text, fillers)


def test_words_are_counted_without_fillers():
    speech = Speech.of("Я, е-е, працюю, м-м, вдома", 60, 0)
    assert (speech.words, speech.fillers, speech.heard) == (3, 2, "Я, е-е, працюю, м-м, вдома")
    assert "<fillers>2</fillers>" in speech_prompt(WORK, speech)
    review = parse_speech_review(answer(corrections=[]), WORK, speech)
    assert "«Е-е» та «м-м»: 2" in sh.format_review(WORK, speech, review)


@pytest.mark.parametrize(("seconds", "best"), [(200, "A"), (135, "A"), (134, "B"), (90, "B"), (89, "C")])
def test_a_short_talk_cannot_get_the_best_grade(seconds, best):
    assert length_grade(PARTS["2"], seconds) == best
    review = parse_speech_review(answer("AAA"), OPINION, Speech(TALK, seconds))
    assert review.task.grade == best and review.accuracy.grade == "A"


def test_the_model_sees_what_was_measured():
    prompt = speech_prompt(OPINION, SPEECH)
    assert "A: Чи варто дітям" in prompt and "B: Чи зможуть" in prompt
    assert "<expected_seconds>180</expected_seconds>" in prompt and "<long_pauses>1</long_pauses>" in prompt
    assert "A:" not in speech_prompt(WORK, SPEECH)


def test_only_what_can_be_heard_is_corrected():
    given = [
        fix("По-перше, вони", "По-перше вони"),  # a comma
        fix("в 7 годин", "в сім годин", "spelling"),  # digits come from the recogniser
        fix("зв'язку", "зв’язку"),  # another apostrophe
        fix("На мою думку", "на мою думку"),
        fix("гуляють", "гуляююють"),  # drawn out
        fix("приймає участь", "бере участь", "calque"),
        fix("цього немає в тексті", "і це теж"),
    ]
    review = parse_speech_review(answer(corrections=given), OPINION, SPEECH)
    assert [item.replacement for item in review.check.corrections] == ["бере участь"]


def test_without_real_mistakes_the_text_stays_as_it_was():
    review = parse_speech_review(
        answer(corrections=[fix("По-перше, вони", "По-перше вони")]), OPINION, SPEECH
    )
    assert not review.check.corrections and review.check.corrected_text == TALK
    text, found = sh.format_fixes(review, Stress.load())
    assert found == "✅ <b>Помилок не знайдено.</b>" and "ді́тям" in text and "Ваш текст" in text
    assert sh.format_fixes(review, Stress(None)) == [found]


@pytest.mark.parametrize(("given", "topic"), [("a", "A"), ("Б", "B"), ("В", "B"), ("A|B", ""), (None, "")])
def test_the_topic_is_read_in_both_alphabets(given, topic):
    assert parse_speech_review(answer(topic=given), OPINION, SPEECH).topic == topic
    assert parse_speech_review(answer(topic=given), WORK, SPEECH).topic == ""


@pytest.mark.parametrize("broken", ["не JSON", answer("BB?"), answer(expression=None)])
def test_an_unreadable_answer_is_refused(broken):
    with pytest.raises(ParseError):
        parse_speech_review(broken, OPINION, SPEECH)


def test_the_review_names_the_criterion_it_cannot_judge():
    text = sh.format_review(OPINION, SPEECH, parse_speech_review(answer(), OPINION, SPEECH))
    assert "Власна думка</b> · тема А" in text and "✅ 2:50, на іспиті приблизно 3:00" in text
    assert "довгих пауз: 1" in text and "4. Вимова та інтонація</b>\nНе оцінюю" in text
    assert "⚠️ 1:00" in sh.format_review(
        OPINION, Speech(TALK, 60), parse_speech_review(answer(), OPINION, Speech(TALK, 60))
    )


def test_a_long_transcript_is_cut_between_words_and_keeps_its_tags():
    chunks = sh._transcript("слово & " * 900)
    assert len(chunks) == 4
    for chunk in chunks:
        assert len(chunk) <= 4096 and chunk.count("<blockquote") == chunk.count("</blockquote>") == 1


# ------------------------------------------------------------------- the flow


class FakeBot:
    def __init__(self):
        self.asked: list[str] = []
        self.sent: list[tuple[int, str]] = []

    async def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))

    async def get_file(self, file_id):
        self.asked.append(file_id)

        async def download():
            return bytearray(b"OggS")

        return SimpleNamespace(download_as_bytearray=download)


@pytest.fixture
def ready(make_services):
    llm, recognizer = FakeLLM(), FakeRecognizer(TALK, [(0.0, 1.0), (5.0, 6.0)])
    svc = make_services(llm=llm, recognizer=recognizer, ANTHROPIC_API_KEY="k")
    ctx = make_context(svc)
    ctx.bot = FakeBot()
    return SimpleNamespace(llm=llm, recognizer=recognizer, svc=svc, ctx=ctx)


def voice(seconds=170, user_id=1, size=100_000, origin=None):
    update = make_update(user_id=user_id)
    update.effective_message.voice = SimpleNamespace(duration=seconds, file_size=size, file_id="F1")
    update.effective_message.forward_origin = origin
    return update


async def choose(ctx, task=OPINION):
    await sh.on_speaking_callback(make_update(callback=f"sp:a:{task.id}"), ctx)


async def test_a_voice_message_becomes_a_transcript_a_review_and_corrections(ready):
    await choose(ready.ctx)
    ready.llm.letters = [answer()]
    ready.recognizer.text = TALK.replace("у грі", "у, е-е, грі")
    update = voice()
    await sh.on_voice(update, ready.ctx)
    sent = [message["text"] for message in update.effective_message.sent]
    assert sent[1].startswith("📝 <b>Що я почув</b>\n<blockquote expandable>На мою думку")
    assert "е-е" in sent[1] and "е-е" not in ready.llm.seen_speech.split("<transcript>")[1]
    assert "1. Завдання: B" in sent[3] and "довгих пауз: 1" in sent[3]
    assert "бере́ у́часть" in sent[4] and "приймає участь" in sent[5]
    assert labels(update.effective_message.sent[-1]["reply_markup"]) == [
        "🗂 Додати в «Мої помилки» · 1",
        "🔁 Ще раз",
        "🎙 Нова тема",
        "🐞 Помилка",
    ]
    assert ready.recognizer.heard == [b"OggS"] and ready.ctx.user_data == {}
    assert ready.svc.waiting.get(1, sh.KIND) is None
    # One tap puts the mistake into «Мої помилки», the same way as after a letter.
    save = make_update(callback=data_of(update.effective_message.sent[-1]["reply_markup"], "lt:s:"))
    await lh.on_letter_callback(save, ready.ctx)
    assert save.callback_query.answers == ["Додано: 1. Тренуйте в «🧠 Граматика»."]


async def test_nothing_of_the_talk_reaches_the_database(ready):
    await choose(ready.ctx)
    ready.llm.letters = [answer()]
    await sh.on_voice(voice(), ready.ctx)
    dump = "\n".join(ready.svc.db._conn.iterdump())
    assert "приймає участь" in dump  # the corrected fragment only
    assert "племінник" not in dump and "батькам спокійніше" not in dump


async def test_a_voice_message_without_a_task_goes_nowhere(ready):
    update = voice()
    await sh.on_voice(update, ready.ctx)
    assert update.effective_message.sent[0]["text"] == sh.NO_TASK
    assert ready.ctx.bot.asked == [] and ready.recognizer.heard == []


@pytest.mark.parametrize(
    ("update", "text"),
    [
        (voice(seconds=5), "Запис закороткий (5 с)"),
        (voice(seconds=MAX_SECONDS + 1), "Запис задовгий"),
        (voice(size=50_000_000), "Запис задовгий"),
        (voice(origin=SimpleNamespace(sender_user=SimpleNamespace(id=2))), "переслане"),
        (voice(origin=SimpleNamespace(sender_user_name="Хтось")), "переслане"),
    ],
)
async def test_recordings_that_are_not_sent_on(ready, update, text):
    await choose(ready.ctx)
    await sh.on_voice(update, ready.ctx)
    assert text in update.effective_message.sent[0]["text"]
    assert ready.ctx.bot.asked == [] and ready.svc.waiting.get(1, sh.KIND)


async def test_own_forwarded_voice_message_is_accepted(ready):
    await choose(ready.ctx)
    ready.llm.letters = [answer()]
    await sh.on_voice(voice(origin=SimpleNamespace(sender_user=SimpleNamespace(id=1))), ready.ctx)
    assert ready.recognizer.heard


async def test_after_a_failure_the_same_recording_can_be_tried_again(ready):
    await choose(ready.ctx)
    ready.recognizer.fail = True
    update = voice()
    await sh.on_voice(update, ready.ctx)
    message = update.effective_message
    assert message.edited == [sh.FAILED["provider"]] and ready.svc.metrics.total(SpeechBudget.METRIC) == 0
    ready.recognizer.fail = False
    ready.llm.letters = ["зламана відповідь", "і ця"]
    again = make_update(callback=data_of(message.edited_markup, "sp:r:"))
    await sh.on_speaking_callback(again, ready.ctx)
    assert "перезаписувати не треба" in again.effective_message.edited[-1]
    # The transcript is known by now: the third try costs no recognition.
    ready.llm.letters = [answer()]
    last = make_update(callback=data_of(again.effective_message.edited_markup, "sp:r:"))
    await sh.on_speaking_callback(last, ready.ctx)
    assert "1. Завдання: B" in last.effective_message.sent[1]["text"]
    assert len(ready.recognizer.heard) == 2 and ready.svc.metrics.total(SpeechBudget.METRIC) == 170


async def test_an_old_retry_button_says_so(ready):
    update = make_update(callback="sp:r:gone")
    await sh.on_speaking_callback(update, ready.ctx)
    assert "вже не діє" in update.callback_query.answers[0]


async def test_silence_is_not_graded(ready):
    await choose(ready.ctx)
    ready.recognizer.text = "е-е"
    update = voice()
    await sh.on_voice(update, ready.ctx)
    assert update.effective_message.edited == [sh.FAILED["empty"]]
    assert ready.llm.calls == [] and update.effective_message.edited_markup is None


async def test_a_second_recording_waits_for_the_first(ready):
    await choose(ready.ctx)
    ready.ctx.user_data[sh.BUSY_KEY] = True
    update = voice()
    await sh.on_voice(update, ready.ctx)
    assert update.effective_message.sent[0]["text"] == sh.BUSY and not ready.recognizer.heard


async def test_daily_limits_come_before_the_recording_is_sent(make_services):
    recognizer = FakeRecognizer(TALK)
    svc = make_services(
        llm=FakeLLM(), recognizer=recognizer, ANTHROPIC_API_KEY="k", SPEECH_USER_DAILY_MINUTES=2
    )
    ctx = make_context(svc)
    ctx.bot = FakeBot()
    await choose(ctx)
    update = voice()
    await sh.on_voice(update, ctx)
    assert update.effective_message.edited == [sh.FAILED["budget"]] and not recognizer.heard
    # No model call left: the recording is not sent either.
    svc = make_services(llm=FakeLLM(), recognizer=recognizer, ANTHROPIC_API_KEY="k", LLM_DAILY_LIMIT=0)
    ctx = make_context(svc)
    await choose(ctx)
    await sh.on_voice(voice(), ctx)
    assert not recognizer.heard


def test_the_budget_counts_seconds_for_the_user_and_for_everyone(make_services):
    budget = SpeechBudget(make_services().metrics, daily_seconds=300, user_daily_seconds=200)
    budget.spend(1, 150)
    assert budget.has_room(1, 50) and not budget.has_room(1, 51)
    assert budget.has_room(2, 150) and not budget.has_room(2, 151)


# -------------------------------------------------------------------- the timer


async def test_the_timer_calls_when_the_preparation_is_over(ready, monkeypatch):
    waited = []

    async def sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(sh.asyncio, "sleep", sleep)
    update = make_update(callback=f"sp:t:{OPINION.id}")
    await sh.on_speaking_callback(update, ready.ctx)
    await ready.ctx.application.bot_data[sh.TIMERS][1]
    assert waited == [300] and "Час пішов: 5 хвилин" in update.effective_message.sent[0]["text"]
    [(chat, text)] = ready.ctx.bot.sent
    assert chat == 1 and "приблизно 3 хвилини" in text
    assert ready.svc.waiting.bells() == [] and ready.svc.waiting.get(1, sh.KIND) == OPINION.id


async def test_the_timer_stops_when_the_recording_or_another_topic_comes(ready):
    for stop in (voice(), make_update(callback="sp:p:2"), make_update(callback="sp:m")):
        ready.llm.letters = [answer()]
        await sh.on_speaking_callback(make_update(callback=f"sp:t:{OPINION.id}"), ready.ctx)
        timer = ready.ctx.application.bot_data[sh.TIMERS][1]
        handler = sh.on_speaking_callback if stop.callback_query else sh.on_voice
        await handler(stop, ready.ctx)
        await asyncio.sleep(0)
        assert timer.cancelled() and ready.ctx.application.bot_data[sh.TIMERS] == {}
        assert ready.svc.waiting.bells() == []  # nor will it ring after a restart


async def test_after_an_update_of_the_bot_the_topic_and_the_timer_are_still_there(ready, monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(sh.time, "time", lambda: now[0])
    await sh.on_speaking_callback(make_update(callback=f"sp:t:{OPINION.id}"), ready.ctx)
    ready.ctx.application.bot_data[sh.TIMERS][1].cancel()  # what the end of the old process does
    ready.svc.waiting.put(2, sh.KIND, OPINION.id, bell_at=int(now[0]) + 60)  # rings while the bot is down
    ready.svc.waiting.put(3, sh.KIND, OPINION.id, bell_at=int(now[0]) - 3600)  # too long ago
    ready.svc.waiting.put(4, sh.KIND, "9-9", bell_at=int(now[0]) + 60)  # no such task any more

    now[0] += 120
    waited = []

    async def sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(sh.asyncio, "sleep", sleep)
    app = SimpleNamespace(bot_data={"services": ready.svc}, bot=ready.ctx.bot)  # a new process
    sh.resume_timers(app)
    await asyncio.gather(*app.bot_data[sh.TIMERS].values())
    assert sorted(waited) == [0, 180]
    assert sorted(chat for chat, _ in ready.ctx.bot.sent) == [1, 2] and ready.svc.waiting.bells() == []
    # The memory of the new process is empty, but the voice message finds its topic.
    ctx = make_context(ready.svc)
    ctx.bot = ready.ctx.bot
    ready.llm.letters = [answer()]
    await sh.on_voice(voice(), ctx)
    assert ready.recognizer.heard == [b"OggS"]


# ------------------------------------------------------------------ where it is


async def test_the_section_is_on_the_exam_page_only_with_a_key(ready, make_services):
    update = make_update("/exam", user_id=9)
    await exam.cmd_exam(update, ready.ctx)
    assert labels(update.effective_message.sent[0]["reply_markup"]) == [
        "📰 Читання",
        "🎧 Аудіювання",
        "✉️ Письмо",
        "🎙 Говоріння",
    ]
    ctx = make_context(make_services(llm=FakeLLM(), ANTHROPIC_API_KEY="k"))
    for handler, text in ((sh.cmd_speak, "вимкнене"), (sh.on_voice, "не розпізнаю")):
        update = voice()
        await handler(update, ctx)
        assert text in update.effective_message.sent[0]["text"]
    privacy = make_update()
    await common.cmd_privacy(privacy, ctx)
    assert "ElevenLabs" not in privacy.effective_message.sent[0]["text"]


async def test_people_are_told_where_the_recording_goes_before_they_record(ready):
    menu = make_update()
    await sh.cmd_speak(menu, ready.ctx)
    privacy = make_update()
    await common.cmd_privacy(privacy, ready.ctx)
    for text in (
        menu.effective_message.sent[0]["text"],
        sh.format_task(OPINION),
        privacy.effective_message.sent[0]["text"],
    ):
        assert "ElevenLabs" in text


async def test_a_topic_page_offers_the_timer_only_when_there_is_time_to_prepare(ready):
    update = make_update(callback="sp:p:2")
    await sh.on_speaking_callback(update, ready.ctx)
    assert labels(update.callback_query.markup)[0] == "⏱ Почати підготовку · 5 хвилин"
    update = make_update(callback="sp:p:1")
    await sh.on_speaking_callback(update, ready.ctx)
    assert labels(update.callback_query.markup) == ["🔁 Інша тема", "⬅️ Назад"]


# ---------------------------------------------------------------- the provider


KEY = "sk_" + "0" * 24
RESULT = {
    "language_code": "ukr",
    "text": "Добрий день",
    "transcription_id": "abc-123",
    "words": [
        {"text": "Добрий", "start": 0.1, "end": 0.5, "type": "word"},
        {"text": " ", "start": 0.5, "end": 0.6, "type": "spacing"},
        {"text": "день", "start": 0.6, "end": 1.0, "type": "word"},
        {"text": "?", "type": "word"},
    ],
}


@pytest.fixture
def api(monkeypatch):
    """The provider over a fake server; `calls` are (method, path) pairs."""

    async def no_sleep(_):
        return None

    monkeypatch.setattr(elevenlabs.asyncio, "sleep", no_sleep)
    calls, bodies = [], []

    def make(convert, delete=lambda: httpx.Response(200, json={})):
        def handler(request):
            assert request.headers["xi-api-key"] == KEY
            calls.append((request.method, request.url.path))
            bodies.append(request.content)
            return delete() if request.method == "DELETE" else convert()

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return ElevenLabsProvider(client, KEY)

    return SimpleNamespace(make=make, calls=calls, bodies=bodies)


CONVERT = ("POST", "/v1/speech-to-text")
DELETE = ("DELETE", "/v1/speech-to-text/transcripts/abc-123")


async def test_a_transcript_is_deleted_right_after_it_is_read(api):
    text, times = await api.make(lambda: httpx.Response(200, json=RESULT)).transcribe(b"OggS")
    assert (text, times) == ("Добрий день", [(0.1, 0.5), (0.6, 1.0)])
    assert api.calls == [CONVERT, DELETE]
    for part in (
        b"scribe_v3",
        b'name="language_code"\r\n\r\nuk',
        b'name="no_verbatim"\r\n\r\nfalse',
        b"OggS",
    ):
        assert part in api.bodies[0]


async def test_a_failed_clean_up_is_tried_again_and_logged_without_the_id(api, caplog):
    with caplog.at_level(logging.WARNING):
        provider = api.make(lambda: httpx.Response(200, json=RESULT), lambda: httpx.Response(500))
        assert (await provider.transcribe(b"x"))[0] == "Добрий день"
    assert api.calls == [CONVERT, DELETE, DELETE, DELETE]
    assert "was not deleted (HTTP 500)" in caplog.text
    assert "abc-123" not in caplog.text and "Добрий" not in caplog.text and KEY not in caplog.text


@pytest.mark.parametrize("wrong_id", [None, "", "../../voices/1", 7])
async def test_a_strange_id_never_gets_into_the_address(api, caplog, wrong_id):
    provider = api.make(lambda: httpx.Response(200, json=RESULT | {"transcription_id": wrong_id}))
    await provider.transcribe(b"x")
    assert api.calls == [CONVERT] and "no usable id" in caplog.text


@pytest.mark.parametrize(("status", "tries"), [(401, 1), (422, 1), (429, 2), (503, 2)])
async def test_only_a_busy_server_is_asked_twice(api, status, tries):
    with pytest.raises(ProviderError, match=f"HTTP {status}"):
        await api.make(lambda: httpx.Response(status)).transcribe(b"x")
    assert api.calls == [CONVERT] * tries


async def test_a_lost_connection_is_not_repeated(api):
    def lost():
        raise httpx.ReadTimeout("slow")

    with pytest.raises(ProviderError, match="ReadTimeout"):
        await api.make(lost).transcribe(b"x")
    assert api.calls == [CONVERT]  # the recording may have been charged for already
