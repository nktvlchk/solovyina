"""scripts/chat.py: the whole bot against a stand-in for Telegram. Also a smoke
test of the main screens: here a broken tag or a big button is not forgiven."""

import json
import socket

import pytest
from scripts import chat

from tests.conftest import make_settings

DECK = str(chat.ROOT / "docs" / "deck.example.md")
CHECK = {
    "corrected_text": "Я ходив до магазину.",
    "corrections": [
        {
            "original": "в магазін",
            "replacement": "до магазину",
            "type": "grammar",
            "severity": "error",
            "explanation": "Рух до місця: до чого? <b> & до магазину.",
            "confidence": 0.9,
        }
    ],
}


@pytest.mark.parametrize(
    "steps",
    [
        ["/start", "/help", "/privacy", "/about", "/progress", "/remind", "/direction", "/mistakes"],
        ["🎓 Іспит B2", "tap:Читання", "tap:1.", "tap:a", "tap:Змінити", "tap:b"],
        ["/exam", "tap:Аудіювання", "tap:Назад"],
        ["--deck", DECK, "--member", "/words", "tap:кольори", "/grammar", "tap:Відмінки"],
        ["--admin", "/stats", "/bugs"],
        ["--says", json.dumps(CHECK), "/check Я ходив в магазін.", "tap:Це помилка", "tap:Це помилка"],
        ["собака", "tap:Помилка", "tap:Без коментаря", "/delete_my_data", "tap:Так"],
        ["<b>&", "x" * 5000],
    ],
    ids=["commands", "reading", "exam", "class", "admin", "check", "report", "odd-text"],
)
def test_no_problems_on_the_main_screens(steps, capsys):
    code = chat.main(steps)
    assert code == 0, capsys.readouterr().out


def test_the_bot_is_quiet_in_a_group(capsys):
    assert chat.main(["--group", "звичайне повідомлення"]) == 0
    assert "(no reply)" in capsys.readouterr().out


def test_class_topics_are_hidden_from_strangers(capsys):
    assert chat.main(["--deck", DECK, "/words"]) == 0
    assert "#кольори" not in capsys.readouterr().out


def test_a_missing_button_is_a_problem(capsys):
    assert chat.main(["/start", "tap:такої немає"]) == 1
    assert "no button" in capsys.readouterr().out


def test_a_crash_is_a_problem(monkeypatch, capsys):
    from bot.handlers import exam

    async def crash(*args, **kwargs):
        raise KeyError("x")

    monkeypatch.setattr(exam, "show_exam", crash)
    assert chat.main(["/exam"]) == 1
    assert "unhandled error: KeyError" in capsys.readouterr().out


@pytest.mark.parametrize("text", ["<b>a", "a</b>", "<b><i>a</b></i>", "<p>a</p>", "1 < 2", "a <b", "a </b"])
def test_html_that_telegram_cannot_read_is_refused(text):
    with pytest.raises(chat.Refused):
        chat.visible(text, "HTML")


def test_limits_are_those_of_telegram():
    phone = chat.Phone({"id": 1, "type": "private"}, member=False)
    with pytest.raises(chat.Refused, match="too long"):
        phone.answer("sendMessage", {"text": "🐦" * 2049})  # an emoji counts as two
    big = {"inline_keyboard": [[{"text": "a", "callback_data": "ї" * 33}]]}
    with pytest.raises(chat.Refused, match="66 bytes"):
        phone.answer("sendMessage", {"text": "a", "reply_markup": big})


def test_a_new_format_is_a_change_and_a_refused_edit_changes_nothing():
    phone = chat.Phone({"id": 1, "type": "private"}, member=False)
    ok = {"inline_keyboard": [[{"text": "a", "callback_data": "x"}]]}
    big = {"inline_keyboard": [[{"text": "b", "callback_data": "x" * 65}]]}
    sent = {"message_id": 1, "text": "слово", "parse_mode": "HTML", "reply_markup": ok}
    phone.answer("sendMessage", sent)
    with pytest.raises(chat.Refused, match="not modified"):
        phone.answer("editMessageText", sent)
    phone.answer("editMessageText", {**sent, "text": "<b>слово</b>"})
    with pytest.raises(chat.Refused, match="65 bytes"):
        phone.answer("editMessageText", {**sent, "text": "інше", "reply_markup": big})
    assert phone.messages[1]["text"] == "слово"
    assert phone.button("a")


def test_a_poll_is_shown_and_checked(capsys):
    assert chat.main(["--deck", DECK, "--member", "--group", "/quiz"]) == 0
    assert "✅" in capsys.readouterr().out
    phone = chat.Phone({"id": 1, "type": "supergroup"}, member=True)
    with pytest.raises(chat.Refused, match="too long"):
        phone.answer("sendPoll", {"question": "a", "options": ["x" * 101, "b"]})


def test_nothing_goes_to_the_network(monkeypatch):
    tried = []

    def connect(_socket, address):
        tried.append(address)
        raise OSError

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: connect(None, args))
    assert chat.main(["собака", "tap:Озвучити", "мне нужно идти", "/explain слово"]) == 0
    assert chat.main(["/listen", "tap:1.", "tap:Увімкнути запис"]) == 0
    assert not tried


def test_keys_are_not_taken_without_live(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    seen, settings = {}, make_settings()
    monkeypatch.setattr(chat.Settings, "from_env", lambda env: seen.update(env) or settings)
    assert chat.main(["/start"]) == 0
    assert "ANTHROPIC_API_KEY" not in seen
