import asyncio
import json

from bot.handlers import modes
from bot.handlers import translation as th
from bot.models.correction import Verdict
from bot.models.translation import WiktionaryEntry
from bot.services import translation
from tests.conftest import FakeLLM, FakeMyMemory, FakeWiktionary, make_context, make_update

EXPLANATION = json.dumps(
    {
        "word": "кіт",
        "part_of_speech": "іменник",
        "definitions": ["Свійська тварина родини котових."],
        "example": "Кіт спить на дивані.",
        "synonyms": ["котик"],
    },
    ensure_ascii=False,
)


def _labels(markup):
    rows = getattr(markup, "keyboard", None) or markup.inline_keyboard
    return [getattr(button, "text", button) for row in rows for button in row]


def test_keyboard_has_six_buttons():
    assert _labels(modes.modes_keyboard()) == [
        "📚 Слова",
        "🧠 Граматика",
        "🎓 Іспит B2",
        "✍️ Перевір мене",
        "📖 Поясни слово",
        "📌 Запам'ятати",
    ]


async def test_plain_phrase_and_say_are_the_same_translation(make_services):
    auto = json.dumps({"source": "ru", "translation": "Як справи?"}, ensure_ascii=False)
    for text, handler in (("как дела", th.on_text), ("/say как дела", th.cmd_translate)):
        llm = FakeLLM(auto=auto)
        svc = make_services(llm=llm, ANTHROPIC_API_KEY="k")
        update = make_update(text)
        await handler(update, make_context(svc))
        assert "Як справи?" in update.effective_message.sent[-1]["text"]
        assert llm.calls == ["auto"]


async def test_buttons_of_the_old_keyboard_bring_the_new_one_and_are_not_translated(make_services):
    for text in ("📚 Теми", "💬 Як сказати?", "🗂 Мої помилки", "🃏 Повторити", "🎯 Тренування"):
        llm = FakeLLM(auto="{}")
        ctx = make_context(make_services(llm=llm, ANTHROPIC_API_KEY="k"))
        ctx.user_data[modes.MODE_KEY] = modes.CHECK
        update = make_update(text)
        await th.on_text(update, ctx)
        notice, menu = update.effective_message.sent
        assert "Меню змінилося" in notice["text"]
        assert _labels(notice["reply_markup"])[0] == "📚 Слова"
        assert "Тренування" in menu["text"]
        assert llm.calls == [] and modes.MODE_KEY not in ctx.user_data


async def test_removed_commands_and_their_old_buttons_point_to_topics(make_services):
    update = make_update("/review")
    await modes.cmd_moved(update, make_context(make_services()))
    assert "Тренування" in update.effective_message.sent[-1]["text"]
    press = make_update(callback="rv:3:15")
    await modes.on_moved_callback(press, make_context(make_services()))
    assert "/topics" in press.callback_query.answers[-1]


async def test_check_button_routes_next_message(make_services):
    resp = json.dumps({"corrected_text": "Добре.", "corrections": []})
    llm = FakeLLM(check=resp)
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k")
    ctx = make_context(svc)
    await th.on_text(make_update("✍️ Перевір мене"), ctx)
    await th.on_text(make_update("Добре."), ctx)
    assert llm.calls == ["check"]


async def test_explain_word(make_services):
    svc = make_services(llm=FakeLLM(explain=EXPLANATION), ANTHROPIC_API_KEY="k")
    ctx = make_context(svc)
    await th.on_text(make_update("📖 Поясни слово"), ctx)
    update = make_update("кіт")
    await th.on_text(update, ctx)
    text = update.effective_message.sent[-1]["text"]
    assert "Свійська тварина" in text
    assert "Кіт спить" in text
    assert "іменник" in text
    assert "кот</" not in text
    assert svc.analytics.export_rows()[-1]["event"] == "explain"


async def test_explain_command(make_services):
    svc = make_services(llm=FakeLLM(explain=EXPLANATION), ANTHROPIC_API_KEY="k")
    update = make_update("/explain кіт")
    await modes.cmd_explain(update, make_context(svc))
    assert "Свійська тварина" in update.effective_message.sent[-1]["text"]


async def test_explain_short_expression(make_services):
    explanation = json.dumps(
        {
            "word": "ласий на гроші",
            "part_of_speech": "стійкий вислів",
            "definitions": ["Той, хто надмірно прагне грошей."],
            "example": "Він був ласий на легкі гроші.",
            "synonyms": ["жадібний"],
        },
        ensure_ascii=False,
    )
    svc = make_services(llm=FakeLLM(explain=explanation), ANTHROPIC_API_KEY="k")
    update = make_update("/explain ласий на гроші")
    await modes.cmd_explain(update, make_context(svc))
    text = update.effective_message.sent[-1]["text"]
    assert "надмірно прагне грошей" in text
    assert "Жадный" not in text


async def _stress_shown(make_services, word, wiktionary):
    entry = json.loads(EXPLANATION) | {"word": word, "stress": "подру́га"}
    svc = make_services(llm=FakeLLM(explain=json.dumps(entry)), wiktionary=wiktionary, ANTHROPIC_API_KEY="k")
    update = make_update(f"/explain {word}")
    await modes.cmd_explain(update, make_context(svc))
    text = update.effective_message.sent[-1]["text"]
    assert "подру́га" not in text  # what the model says is not shown
    return next((line for line in text.split("\n") if line.startswith("Наголос")), "")


async def test_the_stress_is_from_the_dictionary_not_from_the_model(make_services):
    wiktionary = FakeWiktionary()
    assert await _stress_shown(make_services, "подруга", wiktionary) == "Наголос: <b>по́друга</b>"
    both = await _stress_shown(make_services, "замок", wiktionary)
    assert both == "Наголос: <b>за́мок</b> або <b>замо́к</b> <i>(у словнику є обидва)</i>"
    both = await _stress_shown(make_services, "помилка", wiktionary)
    assert both == "Наголос: <b>по́милка</b> або <b>поми́лка</b> <i>(у словнику є обидва)</i>"
    assert await _stress_shown(make_services, "кіт", wiktionary) == ""
    assert wiktionary.calls == []  # asked only when the dictionary has nothing


async def test_a_word_that_is_not_in_the_dictionary_is_looked_up_in_wiktionary(make_services):
    page = WiktionaryEntry("зюзюкало", "ім.", ("что-то",), stress="зюзю́кало", url="https://x/y")
    shown = await _stress_shown(make_services, "зюзюкало", FakeWiktionary({"зюзюкало": page}))
    assert shown == 'Наголос: <b>зюзю́кало</b> (<a href="https://x/y">Вікісловник</a>)'
    unmarked = WiktionaryEntry("зюзюкало", "ім.", ("что-то",))
    for wiktionary in (FakeWiktionary({"зюзюкало": unmarked}), FakeWiktionary(), FakeWiktionary(fail=True)):
        assert await _stress_shown(make_services, "зюзюкало", wiktionary) == ""
        assert wiktionary.calls == ["зюзюкало"]


async def test_the_answer_does_not_wait_for_a_silent_wiktionary(make_services, monkeypatch):
    class Silent(FakeWiktionary):
        async def lookup(self, word):
            await asyncio.sleep(60)

    monkeypatch.setattr(translation, "STRESS_WAIT_SECONDS", 0.01)
    assert await _stress_shown(make_services, "зюзюкало", Silent()) == ""


async def test_explain_never_falls_back_to_russian_translation(make_services):
    svc = make_services()
    update = make_update("/explain кіт")
    await modes.cmd_explain(update, make_context(svc))
    text = update.effective_message.sent[-1]["text"]
    assert "вимкнене" in text
    assert "кот" not in text


async def test_explain_rejects_long_text(make_services):
    update = make_update("/explain це надто довгий текст який вже не є коротким словниковим висловом")
    await modes.cmd_explain(update, make_context(make_services()))
    text = update.effective_message.sent[-1]["text"]
    assert "до 8 слів" in text and "перекладу" in text


async def test_my_mistakes_lists_only_confirmed(make_services):
    resp = json.dumps(
        {
            "corrected_text": "у магазин",
            "corrections": [
                {
                    "original": "в",
                    "replacement": "у",
                    "type": "grammar",
                    "severity": "error",
                    "explanation": "чергування у/в",
                    "confidence": 0.9,
                },
                {
                    "original": "магазин",
                    "replacement": "крамницю",
                    "type": "style",
                    "severity": "suggestion",
                    "explanation": "стиль",
                    "confidence": 0.5,
                },
            ],
        },
        ensure_ascii=False,
    )
    svc = make_services(llm=FakeLLM(check=resp), ANTHROPIC_API_KEY="k")
    result = await svc.correction.check(1, "в магазин")
    svc.corrections.set_verdict(result.corrections[0].id, 1, Verdict.ERROR)
    svc.corrections.set_verdict(result.corrections[1].id, 1, Verdict.STYLE)
    update = make_update("/mistakes")
    await modes.cmd_mistakes(update, make_context(svc))
    text = update.effective_message.sent[-1]["text"]
    assert "чергування" in text and "крамницю" not in text


async def test_my_mistakes_empty(make_services):
    svc = make_services()
    update = make_update("/mistakes")
    await modes.cmd_mistakes(update, make_context(svc))
    assert "Тут з'являться" in update.effective_message.sent[-1]["text"]


async def test_tr_translates_text_after_command(make_services):
    svc = make_services(mymemory=FakeMyMemory({"как дела": "як справи"}))
    update = make_update("/tr как дела")
    await th.cmd_translate(update, make_context(svc))
    assert "як справи" in update.effective_message.sent[-1]["text"]


async def test_tr_translates_replied_message(make_services):
    svc = make_services(mymemory=FakeMyMemory({"как дела": "як справи"}))
    update = make_update("/tr", user_id=2)
    update.effective_message.reply_to_message = make_update("как дела").effective_message
    await th.cmd_translate(update, make_context(svc))
    assert "як справи" in update.effective_message.sent[-1]["text"]


async def test_tr_without_text_explains_usage(make_services):
    update = make_update("/tr")
    await th.cmd_translate(update, make_context(make_services()))
    assert "/tr" in update.effective_message.sent[-1]["text"]
