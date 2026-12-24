"""Stress marks for Ukrainian text: офіси потрібні -> о́фіси потрі́бні.

The marks come from a dictionary (data/stress.marisa, see scripts/build_stress.py),
never from the language model, which invents them. A word that can be stressed
in two ways (сло́ва / слова́), or is not in the dictionary, stays unmarked: no
mark is better than a wrong one. Two small rules need the word before:

* мене́, but до ме́не; тому́, but у то́му;
* одному́, but одне о́дному.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import marisa_trie

logger = logging.getLogger(__name__)

DATA = Path(__file__).resolve().parents[3] / "data" / "stress.marisa"
VARIANTS = DATA.with_name("stress_variants.marisa")  # for a word on its own, see below
ACUTE = "\u0301"
_VOWELS = "аеєиіїоуюя"
_LETTERS = "абвгґдеєжзиіїйклмнопрстуфхцчшщьюя'"
# One byte a letter instead of two makes the file a fifth smaller.
_CODES = str.maketrans(_LETTERS, "abcdefghijklmnopqrstuvwxyzABCDEFGH"[: len(_LETTERS)])
_WORD = re.compile(rf"[а-щьюяєіїґА-ЩЬЮЯЄІЇҐ{ACUTE}]+(?:['’ʼ][а-щьюяєіїґА-ЩЬЮЯЄІЇҐ{ACUTE}]+)*")
_APOSTROPHES = re.compile("[’ʼ]")

# Parts of speech in the file of variants; "o" is any other.
PARTS = {"ім": "n", "прикм": "a", "дієприкм": "a", "дієсл": "v"}

_BEFORE_PRONOUNS = (
    "без біля в від для до за заради з замість зі із коло крім між на навколо над о об перед під після по "
    "при про проти серед у через щодо"
)
_PREPOSITIONS = frozenset(_BEFORE_PRONOUNS.split())
# After a preposition the stress of these moves to the first syllable.
_MOVING = frozenset(
    ("мене", "тебе", "себе", "того", "тому", "цього", "цьому", "кого", "кому", "чого", "чому")
)
_ONE = frozenset(("один", "одна", "одне", "одні"))
_ANOTHER = frozenset(("одного", "одному", "одним", "одній", "одну", "одною", "одної", "одних"))
_UNSTRESSED = frozenset(("таки",))  # все-таки


def vowels(word: str) -> int:
    return sum(letter in _VOWELS for letter in word)


def encode(word: str, place: int) -> str:
    """The word and how many vowels follow the stressed one; `place` is where the mark goes."""
    return f"{word.translate(_CODES)}{vowels(word[place:])}"


def _place(word: str, after: int) -> int:
    """Where the mark goes when `after` vowels follow the stressed one."""
    places = [index + 1 for index, letter in enumerate(word) if letter in _VOWELS]
    return places[-1 - after]


class Stress:
    def __init__(self, trie: marisa_trie.Trie | None, variants: marisa_trie.Trie | None = None):
        self._trie = trie
        self._variants = variants

    @classmethod
    def load(cls, path: Path = DATA, variants: Path = VARIANTS) -> Stress:
        """Without the file the bot works as before, only without the marks."""
        try:
            return cls(marisa_trie.Trie().mmap(str(path)), marisa_trie.Trie().mmap(str(variants)))
        except (OSError, RuntimeError) as exc:
            logger.warning("stress marks are off: %s", type(exc).__name__)
            return cls(None)

    @property
    def enabled(self) -> bool:
        return self._trie is not None

    def _find(self, word: str, before: list[str]) -> int | None:
        """Where the mark goes in a lower-case word, given the words before it."""
        last = before[-1] if before else ""
        if word in _MOVING and last in _PREPOSITIONS:
            return _place(word, vowels(word) - 1)
        if word in _ANOTHER:
            earlier = before[-2] if len(before) > 1 and last in _PREPOSITIONS else last
            if earlier in _ONE:
                return _place(word, vowels(word) - 1)
        count = vowels(word)
        if count < 2 or word in _UNSTRESSED:
            return None
        code = word.translate(_CODES)
        for after in range(count):
            if f"{code}{after}" in self._trie:
                return _place(word, after)
        return None

    def word(self, text: str) -> str:
        """A word or a short expression with its marks, or nothing if any of them is not certain."""
        marked = self.mark(text)
        longer = [
            part for part in re.findall(r"[^\W\d_]+(?:['’ʼ][^\W\d_]+)*", text) if vowels(part.lower()) > 1
        ]
        return marked if longer and marked.count(ACUTE) == len(longer) else ""

    def variants(self, word: str, part_of_speech: str = "") -> list[str]:
        """For a word on its own, if it has more than one: за́мок and замо́к, по́милка and
        поми́лка, but only бі́лка, because білка́ is a form of another word. Ask this before
        word(), which knows one of the two right ones. scripts/build_stress.py picks them."""
        plain = _APOSTROPHES.sub("'", word.lower())
        if self._variants is None:
            return []
        found: dict[str, set[int]] = {}
        for after in range(vowels(plain)):
            for key in self._variants.keys(f"{plain.translate(_CODES)}{after}"):
                found.setdefault(key[-1], set()).add(_place(plain, after))
        name = part_of_speech.lower()
        part = next(
            (letter for start, letter in PARTS.items() if name.startswith(start)), "o" if name else ""
        )
        places = sorted(found.get(part) or set().union(*found.values()))
        return [word[:place] + ACUTE + word[place:] for place in places]

    def mark(self, text: str) -> str:
        if self._trie is None:
            return text
        before: list[str] = []

        def one(match: re.Match) -> str:
            shown = match.group()
            word = _APOSTROPHES.sub("'", shown.lower())
            place = None if ACUTE in shown else self._find(word, before)
            before.append(word.replace(ACUTE, ""))
            del before[:-2]
            return shown if place is None else shown[:place] + ACUTE + shown[place:]

        return _WORD.sub(one, text)
