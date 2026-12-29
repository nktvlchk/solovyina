import json

import pytest
from telegram.error import RetryAfter

from bot.handlers import correction as ch
from bot.models.correction import (
    ParseError,
    Severity,
    parse_check_response,
    parse_short_check,
)
from tests.conftest import FakeLLM, make_context, make_update

TEXT = "Я ходив в магазін і купив молоко."


def _resp(corrections, corrected="Я ходив у магазин і купив молоко."):
    return json.dumps({"corrected_text": corrected, "corrections": corrections}, ensure_ascii=False)


GOOD = {
    "original": "магазін",
    "replacement": "магазин",
    "type": "spelling",
    "severity": "error",
    "explanation": "Пишется через и.",
    "confidence": 0.95,
}


def test_parse_valid():
    result = parse_check_response(_resp([GOOD]), TEXT)
    assert len(result.corrections) == 1
    c = result.corrections[0]
    assert c.severity is Severity.ERROR and c.replacement == "магазин" and len(c.id) <= 10


def test_no_errors_answer():
    result = parse_check_response(_resp([], corrected=TEXT), TEXT)
    assert result.corrections == () and result.corrected_text == TEXT
    assert result.has_errors is False


def test_style_is_never_an_error():
    item = {**GOOD, "type": "style", "severity": "error"}
    assert parse_check_response(_resp([item]), TEXT).corrections[0].severity is Severity.SUGGESTION


def test_hallucinated_fragment_dropped():
    item = {**GOOD, "original": "чого немає в тексті"}
    assert parse_check_response(_resp([item]), TEXT).corrections == ()


def test_noop_correction_dropped():
    item = {**GOOD, "replacement": "магазін"}
    assert parse_check_response(_resp([item]), TEXT).corrections == ()


def test_all_corrections_kept_and_errors_first():
    items = [
        {**GOOD, "original": "Я", "replacement": "я", "type": "style", "severity": "suggestion"},
        {**GOOD, "original": "ходив", "replacement": "ходив би"},
        {**GOOD, "original": "в", "replacement": "у", "type": "grammar"},
        GOOD,
        {**GOOD, "original": "купив", "replacement": "придбав", "type": "style"},
    ]
    items += [
        {**GOOD, "original": w, "replacement": w + "!"}
        for w in ("і", "молоко", "ходив в", "в магазін", "купив молоко")
    ]
    result = parse_check_response(_resp(items), TEXT)
    assert len(result.corrections) == 10
    assert all(c.severity is Severity.ERROR for c in result.corrections[:8])


def test_fenced_json_accepted():
    assert parse_check_response("```json\n" + _resp([GOOD]) + "\n```", TEXT).corrections


@pytest.mark.parametrize("raw", ["", "not json", "{bad json}", "[1,2]", '{"corrections": []}'])
def test_invalid_output_raises(raw):
    with pytest.raises(ParseError):
        parse_check_response(raw, TEXT)


# ------------------------------------------------------------- handler


async def test_check_handler_shows_corrections_with_buttons(make_services):
    svc = make_services(llm=FakeLLM(check=_resp([GOOD])), ANTHROPIC_API_KEY="k")
    update = make_update()
    await ch.run_check(update, make_context(svc), TEXT)
    sent = update.effective_message.sent[1:]  # [0] is the "checking…" status
    assert update.effective_message.deleted
    assert "магазин" in sent[0]["text"]
    fb = sent[1]["reply_markup"].inline_keyboard
    labels = [b.text for row in fb for b in row]
    assert labels == ["✅ Це помилка", "✍️ Лише стиль", "❌ Тут немає помилки"]
    assert all(len(b.callback_data.encode()) <= 64 for row in fb for b in row)


async def test_check_handler_no_errors(make_services):
    svc = make_services(llm=FakeLLM(check=_resp([], corrected=TEXT)), ANTHROPIC_API_KEY="k")
    update = make_update()
    await ch.run_check(update, make_context(svc), TEXT)
    sent = update.effective_message.sent[1:]
    assert "Помилок не знайдено" in sent[0]["text"]
    assert len(sent) == 1


async def test_bad_model_output_never_shown_raw(make_services):
    svc = make_services(llm=FakeLLM(check='{"oops": <raw>'), ANTHROPIC_API_KEY="k")
    update = make_update()
    await ch.run_check(update, make_context(svc), TEXT)
    msg = update.effective_message.edited[-1]
    assert "oops" not in msg and "{" not in msg


async def test_check_disabled_without_key(make_services):
    svc = make_services()
    update = make_update("/check")
    await ch.cmd_check(update, make_context(svc, args=["текст"]))
    assert "вимкнена" in update.effective_message.sent[-1]["text"]


async def test_full_text_not_stored_by_default(make_services):
    svc = make_services(llm=FakeLLM(check=_resp([GOOD])), ANTHROPIC_API_KEY="k")
    await svc.correction.check(1, TEXT)
    rows = svc.db.query("SELECT original, raw_text, model, prompt_version FROM corrections")
    assert rows[0]["raw_text"] is None
    assert rows[0]["original"] == "магазін"
    assert rows[0]["model"] == "fake-model" and rows[0]["prompt_version"].startswith("check-")


async def test_full_text_stored_only_when_enabled(make_services):
    svc = make_services(llm=FakeLLM(check=_resp([GOOD])), ANTHROPIC_API_KEY="k", STORE_RAW_TEXT="true")
    await svc.correction.check(1, TEXT)
    assert svc.db.query("SELECT raw_text FROM corrections")[0]["raw_text"] == TEXT


def test_two_right_forms_are_not_a_mistake():
    text = "Ми вчились у київ."
    given = [
        {**GOOD, "original": "вчились", "replacement": "вчилися"},
        {**GOOD, "original": "київ", "replacement": "Київ"},
    ]
    assert [c.replacement for c in parse_check_response(_resp(given), text).corrections] == ["Київ"]


def test_every_correcting_prompt_knows_what_a_calque_is():
    from bot.providers.anthropic import CHECK_SYSTEM, CORRECTION_RULES, LETTER_SYSTEM, SPEECH_SYSTEM

    assert all(CORRECTION_RULES in prompt for prompt in (CHECK_SYSTEM, LETTER_SYSTEM, SPEECH_SYSTEM))


def test_the_examples_in_the_check_prompt_follow_its_own_rules():
    from bot.providers.anthropic import CHECK_SYSTEM

    _, *examples = CHECK_SYSTEM.split("<text>\n")
    examples = [part for part in examples if "</text>\n{" in part]
    assert len(examples) == 3
    for example in examples:
        text, answer = example.split("\n</text>\n")
        answer = answer.split("\n")[0]
        assert parse_short_check(answer, text).corrected_text == json.loads(answer)["corrected_text"]


def test_both_exam_prompts_use_the_same_scale():
    from bot.providers.anthropic import GRADE_SCALE, LETTER_SYSTEM, SPEECH_SYSTEM

    assert GRADE_SCALE in LETTER_SYSTEM and GRADE_SCALE in SPEECH_SYSTEM


def test_check_prompt_requires_ukrainian_explanations():
    from bot.providers.anthropic import CHECK_PROMPT_VERSION, CHECK_SYSTEM

    assert "in Ukrainian only, never in Russian" in CHECK_SYSTEM
    assert "in Russian>" not in CHECK_SYSTEM
    assert CHECK_PROMPT_VERSION == "check-v10"


def _fix(original, replacement):
    return {**GOOD, "original": original, "replacement": replacement}


def test_corrected_text_is_built_from_the_listed_fixes():
    text = "Суп недостатно солоний. Огірки свіжи, а вовк в лісі."
    fixes = [_fix("недостатно", "недостатньо"), _fix("свіжи", "свіжі"), _fix("в", "у")]
    # the model's own full version keeps one mistake and brings in another
    raw = _resp(fixes, corrected="Суп недостаточно солоний. Огірки свіжи, а вовк у лісі.")
    result = parse_short_check(raw, text)
    assert result.corrected_text == "Суп недостатньо солоний. Огірки свіжі, а вовк у лісі."


def test_five_mistakes_are_all_fixed():
    text = "Сусіди добри, як янгол. Хочу получити книжки цікави. Друзі-лікар."
    pairs = [
        ("добри", "добрі"),
        ("янгол", "янголи"),
        ("получити", "отримати"),
        ("цікави", "цікаві"),
        ("лікар", "лікарі"),
    ]
    result = parse_short_check(_resp([_fix(a, b) for a, b in pairs]), text)
    assert result.corrected_text == "Сусіди добрі, як янголи. Хочу отримати книжки цікаві. Друзі-лікарі."
    assert len(result.corrections) == 5


def test_russian_text_keeps_the_translation_of_the_model():
    raw = _resp([_fix("Что это такое", "Що це таке")], corrected="Що це таке? Я не знаю.")
    assert (
        parse_short_check(raw, "Что это такое? Я не знаю, объясни.").corrected_text
        == "Що це таке? Я не знаю."
    )


async def test_a_flood_limit_does_not_cut_the_list(make_services, monkeypatch):
    waited = []

    async def sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(ch.asyncio, "sleep", sleep)
    svc = make_services(llm=FakeLLM(check=_resp([GOOD])), ANTHROPIC_API_KEY="k")
    update = make_update()
    reply = update.effective_message.reply_text
    failed = []

    async def flaky(text, **kwargs):
        if "Помилка</b>" in text and not failed:
            failed.append(True)
            raise RetryAfter(3)
        return await reply(text, **kwargs)

    update.effective_message.reply_text = flaky
    await ch.run_check(update, make_context(svc), TEXT)
    assert len(waited) == 1
    assert "магазин" in update.effective_message.sent[-1]["text"]
