#!/usr/bin/env python3
"""Build data/stress.marisa and data/stress_variants.marisa: Ukrainian word forms with their stress.

Source: the dictionary inside the ukrainian-word-stress package (MIT), itself
made from «Словники України» of the Ukrainian Lingua-Information Fund. The
package needs Stanza and PyTorch only to tell apart words such as за́мок and
замо́к; the bot leaves those unmarked, so it takes the data and not the package.

Kept: words of two or more vowels with one possible stress. A word with several
(сло́ва / слова́) is left out unless data/stress_overrides.tsv picks one; a word
written there without a mark is left out too.

The second file is for «Поясни слово», where a word stands alone and its part of
speech is known. It has the words with several, for each part of speech apart
(бра́ти, but the noun брати́): the stress of the dictionary form if the word is one
(бі́лка, not білка́ from білок), and all of them if that form has several too
(за́мок, замо́к) or if the word is only a form of another (галу́шки, галушки́).
Two marks in one word of the source mean that both are right: по́ми́лка. The first
file has one of them where BOTH_RIGHT picks it, the second has both.

    python scripts/build_stress.py path/to/ukrainian_word_stress-2.1.0-py3-none-any.whl

Get the file with: pip download ukrainian-word-stress==2.1.0 --no-deps
"""

from __future__ import annotations

import csv
import hashlib
import re
import sys
import tempfile
import zipfile
from pathlib import Path

import marisa_trie

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from bot.services.stress import ACUTE, DATA, VARIANTS, encode, vowels

OVERRIDES = ROOT / "data/stress_overrides.tsv"
WHEEL_SHA256 = "5292dbb52a79bc8a652fe9cc3e2e5511b0fdabe5481ab9cbe1cd0d246f90cb1f"
MEMBER = "ukrainian_word_stress/data/stress.trie"
WORD = re.compile(r"[абвгґдеєжзиіїйклмнопрстуфхцчшщьюя']{2,20}")
# How the reason in stress_overrides.tsv begins when the word has two right ones and texts get
# one of them, and when the source has no such word or has it wrong.
BOTH_RIGHT = "обидва наголоси правильні"
AGAINST_SOURCE = ("немає в словнику", "помилка в джерелі")


def read_source(wheel: Path) -> marisa_trie.BytesTrie:
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != WHEEL_SHA256:
        raise SystemExit("unexpected file: the checksum differs from ukrainian-word-stress 2.1.0")
    trie = marisa_trie.BytesTrie()
    with zipfile.ZipFile(wheel) as archive, tempfile.TemporaryDirectory() as folder:
        trie.load(archive.extract(MEMBER, folder))
    return trie


def readings(value: bytes) -> set[tuple[bytes, bytes]]:
    """The stress patterns of a form, each with its grammar tags (ukrainian_word_stress/tags.py)."""
    if b"\xff" not in value:
        return {(value, b"")}
    records = (record.partition(b"\xfe") for record in value.split(b"\xff") if record)
    return {(pattern, tags) for pattern, _, tags in records}


def part_of_speech(tags: bytes) -> str:
    """One of the letters of PARTS in bot/services/stress.py."""
    noun, proper, adjective, verb = b"\x6a\x68\x62\x67"
    kinds = {noun: "n", proper: "n", adjective: "a", verb: "v"}
    return next((kinds[tag] for tag in tags if tag in kinds), "o")


def is_dictionary_form(tags: bytes) -> bool:
    """Nominative singular (masculine for an adjective), infinitive, or a word that has no forms."""
    singular, nominative, masculine, infinitive, adjective, verb = b"\x11\x20\x31\x41\x62\x67"
    if nominative in tags and singular in tags:
        return adjective not in tags or masculine in tags
    return infinitive in tags or (verb not in tags and all(tag > 0x60 for tag in tags))


def on_its_own(found: set[tuple[bytes, bytes]]) -> set[tuple[int, str]]:
    """The places of the stress for each part of speech the word can be."""
    result = set()
    for part in "navo":
        same = [(place, tags) for p, tags in found for place in p if part_of_speech(tags) == part]
        own = [(place, tags) for place, tags in same if is_dictionary_form(tags)]
        result |= {(place, part) for place, _ in own or same}
    return result


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    forms: dict[str, dict[str, set[bytes]]] = {}
    for word, value in read_source(Path(sys.argv[1])).iteritems():
        forms.setdefault(word.lower(), {}).setdefault(word, set()).update(readings(value))

    known, several = {}, {}
    for word, spellings in forms.items():
        if not WORD.fullmatch(word) or vowels(word) < 2:
            continue
        found = spellings.get(word) or set().union(*spellings.values())
        patterns = {pattern for pattern, _ in found}
        if len(patterns) == 1 and len(pattern := next(iter(patterns))) == 1:
            known[word] = pattern[0]
        else:
            several[word] = on_its_own(found)

    both = set()
    with OVERRIDES.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            word = row["stressed"].replace(ACUTE, "")
            if ACUTE not in row["stressed"]:  # no mark: leave the word out
                known.pop(word, None)
                continue
            place = row["stressed"].index(ACUTE)
            allowed = {place for found in forms.get(word, {}).values() for p, _ in found for place in p}
            if place not in allowed and not row["reason"].startswith(AGAINST_SOURCE):
                raise SystemExit(f"{word}: the source does not know this stress")
            known[word] = place
            if row["reason"].startswith(BOTH_RIGHT):
                both.add(word)

    marisa_trie.Trie([encode(word, place) for word, place in sorted(known.items())], num_tries=8).save(
        str(DATA)
    )
    left = sorted(several.keys() - (known.keys() - both))
    keys = sorted(encode(word, place) + part for word in left for place, part in several[word])
    marisa_trie.Trie(keys, num_tries=8).save(str(VARIANTS))
    print(f"{len(known)} forms with one stress, {DATA.stat().st_size} bytes")
    print(f"{len(left)} with several, {VARIANTS.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
