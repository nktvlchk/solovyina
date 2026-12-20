"""Words saved as "uk" by the old Wiktionary parser."""

from bot.services.card_repair import repair_cards, without_stray_code
from bot.services.review import ASK_MEAN, ASK_SAY
from bot.services.topics import personal_items
from tests.conftest import FakeLLM


def test_only_a_separate_code_is_removed():
    assert without_stray_code("uk") == ""
    assert without_stray_code("uk забывать") == "забывать"
    assert without_stray_code("uk заботиться; стараться; uk uk работать") == "заботиться; стараться; работать"
    assert without_stray_code("купить домен .uk") == "купить домен .uk"
    assert without_stray_code("совет") == "совет"


async def test_saved_cards_are_repaired(make_services):
    svc = make_services(llm=FakeLLM(translate="позаботиться"))
    svc.cards.save_word(1, ASK_MEAN, "подбати", "uk")
    svc.cards.save_word(1, ASK_MEAN, "забувати", "uk забывать")
    svc.cards.save_word(1, ASK_MEAN, "опікуватися", "uk стараться за неї|Автор}}; uk готовить")
    svc.cards.save_word(2, ASK_MEAN, "порада", "совет")
    svc.cards.save_word(2, ASK_SAY, "домен uk", "домен юкей")
    key = personal_items(svc.cards.deck(1))[0].key
    assert await repair_cards(svc.cards, svc.translation) == 3
    assert [card.back for card in svc.cards.deck(1)] == ["позаботиться", "забывать", "опекать"]
    assert [card.back for card in svc.cards.deck(2)] == ["совет", "домен юкей"]
    assert key in {item.key for item in personal_items(svc.cards.deck(1))}  # progress is kept
    assert await repair_cards(svc.cards, svc.translation) == 0


async def test_card_without_a_translation_is_not_asked(make_services):
    svc = make_services()  # no provider answers
    svc.cards.save_word(1, ASK_MEAN, "подбати", "uk")
    assert await repair_cards(svc.cards, svc.translation) == 0
    assert personal_items(svc.cards.deck(1)) == []
    assert [card.front for card in svc.cards.deck(1)] == ["подбати"]
