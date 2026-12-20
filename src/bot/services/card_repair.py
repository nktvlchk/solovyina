"""Repair of words saved while the Wiktionary parser leaked a language code.

Such cards in «Мої слова» have "uk" for a translation ("подбати" -> "uk") or in
front of it ("забувати" -> "uk забывать"), sometimes with the end of a template
("… за неї|Автор}}"). Runs once at start; a repaired card
no longer matches, so later starts find nothing to do.
"""

from __future__ import annotations

import logging
import re

from bot.language import Direction
from bot.services.dictionary import normalize
from bot.services.translation import TranslationUnavailable

logger = logging.getLogger(__name__)

# A separate token only: ".uk" in a saved phrase is left alone.
_STRAY_CODE = re.compile(r"(?:(?<=[\s;])|^)uk(?=[\s;]|$)")


def without_stray_code(text: str) -> str:
    if not _STRAY_CODE.search(text):
        return text
    parts = (" ".join(part.split()) for part in _STRAY_CODE.sub("", text).split(";"))
    return "; ".join(part for part in parts if part)


async def repair_cards(cards, translation) -> int:
    """Drops the stray code; a card with nothing usable left is translated again.
    If that fails now, the card stays hidden from practice until the next start."""
    repaired = 0
    for user_id, card in cards.with_wiki_leftovers():
        back = "" if "}}" in card.back else without_stray_code(card.back)
        if back == card.back:
            continue
        if not back:
            try:
                lookup = await translation.translate_word(card.front, Direction.UK_RU, user_id)
            except TranslationUnavailable:
                continue
            back = lookup.result.text
        if normalize(back) == normalize(card.front):
            continue
        cards.set_back(user_id, card.id, back)
        repaired += 1
    if repaired:
        logger.info("card repair: %d cards fixed", repaired)
    return repaired
