"""🎓 Іспит B2: writing and listening for everyone, the words for the class."""

from bot.handlers import exam, hearing, topics
from bot.handlers import listening as ls
from bot.services.topics import WORDS, Scope
from tests.conftest import FakeLLM, make_context, make_update
from tests.test_topics import _ctx, _svc

DECK = """# deck
<!-- CARDS_START -->

---

<!-- V01 -->
📚 Робота

1. графік — розклад роботи.
2. звіт — опис зробленого.

#слова #робота

---

<!-- V02 -->
📚 Діловий лист

1. вкладення — файл, доданий до листа.
2. адресат — той, кому пишуть.

#слова #діловий_лист

---

<!-- V03 -->
📚 Кольори

1. синій — колір неба.
2. жовтий — колір сонця.

#слова #кольори

---
"""


def _buttons(markup):
    return [(button.text, button.callback_data) for row in markup.inline_keyboard for button in row]


def _exam_svc(make_services, **settings):
    svc = _svc(make_services, **settings)
    svc.deck.store.text = DECK
    return svc


async def test_everyone_gets_writing_and_listening(make_services):
    update = make_update("/exam", user_id=9)
    await exam.cmd_exam(update, make_context(make_services(llm=FakeLLM(), ANTHROPIC_API_KEY="k")))
    sent = update.effective_message.sent[-1]
    assert _buttons(sent["reply_markup"]) == [
        ("📰 Читання", "rd:m"),
        ("🎧 Аудіювання", "hr:m"),
        ("✉️ Письмо", "lt:m"),
    ]
    assert "Слова для іспиту" not in sent["text"]


async def test_no_writing_without_the_model(make_services):
    update = make_update("/exam", user_id=9)
    await exam.cmd_exam(update, make_context(make_services()))
    sent = update.effective_message.sent[-1]
    assert _buttons(sent["reply_markup"]) == [("📰 Читання", "rd:m"), ("🎧 Аудіювання", "hr:m")]
    assert "Письмо" not in sent["text"]


async def test_class_members_also_get_the_words_for_the_exam(make_services):
    ctx = _ctx(_exam_svc(make_services))
    page = make_update("/exam")
    await exam.cmd_exam(page, ctx)
    assert ("📚 Слова для іспиту", "ex:w") in _buttons(page.effective_message.sent[-1]["reply_markup"])
    words = make_update(callback="ex:w")
    await exam.on_exam_callback(words, ctx)
    # Only the topics that help at the exam, in the order of the page; not #кольори.
    assert _buttons(words.callback_query.markup) == [
        ("#діловий_лист · 0/2", f"tq:o:{Scope(WORDS, ('діловий_лист',)).id}"),
        ("#робота · 0/2", f"tq:o:{Scope(WORDS, ('робота',)).id}"),
        ("⬅️ Назад", "ex:m"),
    ]
    await topics.on_topics_callback(make_update(callback=f"tq:o:{Scope(WORDS, ('робота',)).id}"), ctx)
    assert ctx.user_data[topics.SESSION]["scope"] == Scope(WORDS, ("робота",))


async def test_a_copied_button_does_not_open_the_class_words(make_services):
    ctx = _ctx(_exam_svc(make_services))
    update = make_update(callback="ex:w", user_id=2)
    await exam.on_exam_callback(update, ctx)
    text = update.callback_query.edited_text[-1]
    assert text.startswith("🎓 <b>Іспит B2</b>") and "Слова для іспиту" not in text


async def test_listening_goes_back_to_the_exam(make_services):
    ctx = make_context(make_services())
    menu = make_update(callback="ls:m")
    await ls.on_listen_callback(menu, ctx)
    part = make_update(callback=menu.callback_query.markup.inline_keyboard[-1][0].callback_data)
    await hearing.on_hearing_callback(part, ctx)
    back = part.callback_query.markup.inline_keyboard[-1][0].callback_data
    page = make_update(callback=back)
    await exam.on_exam_callback(page, ctx)
    assert page.callback_query.edited_text[-1].startswith("🎓 <b>Іспит B2</b>")
