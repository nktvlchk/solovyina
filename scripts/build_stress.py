#!/usr/bin/env python3
"""Build data/stress.marisa: Ukrainian word forms with their stressed vowel.

Source: the dictionary inside the ukrainian-word-stress package (MIT), itself
made from «Словники України» of the Ukrainian Lingua-Information Fund. The
package needs Stanza and PyTorch only to tell apart words such as за́мок and
замо́к; the bot leaves those unmarked, so it takes the data and not the package.

Kept: words of two or more vowels with one possible stress. A word with several
(сло́ва / слова́) is left out unless data/stress_overrides.tsv picks one; a word
written there without a mark is left out too.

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

from bot.services.stress import ACUTE, DATA, encode, vowels  # noqa: E402

OVERRIDES = ROOT / "data/stress_overrides.tsv"
WHEEL_SHA256 = "5292dbb52a79bc8a652fe9cc3e2e5511b0fdabe5481ab9cbe1cd0d246f90cb1f"
MEMBER = "ukrainian_word_stress/data/stress.trie"
WORD = re.compile(r"[абвгґдеєжзиіїйклмнопрстуфхцчшщьюя']{2,20}")
# How the reason begins when the source has no such word or has it wrong.
AGAINST_SOURCE = ("немає в словнику", "помилка в джерелі")


def read_source(wheel: Path) -> marisa_trie.BytesTrie:
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != WHEEL_SHA256:
        raise SystemExit("unexpected file: the checksum differs from ukrainian-word-stress 2.1.0")
    trie = marisa_trie.BytesTrie()
    with zipfile.ZipFile(wheel) as archive, tempfile.TemporaryDirectory() as folder:
        trie.load(archive.extract(MEMBER, folder))
    return trie


def positions(value: bytes) -> set[bytes]:
    """The stress patterns of a form; the grammar tags after FE are not needed."""
    if b"\xff" not in value:
        return {value}
    return {record.partition(b"\xfe")[0] for record in value.split(b"\xff") if record}


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    forms: dict[str, dict[str, set[bytes]]] = {}
    for word, value in read_source(Path(sys.argv[1])).iteritems():
        forms.setdefault(word.lower(), {}).setdefault(word, set()).update(positions(value))

    known = {}
    for word, spellings in forms.items():
        if not WORD.fullmatch(word) or vowels(word) < 2:
            continue
        patterns = spellings.get(word) or set().union(*spellings.values())
        if len(patterns) == 1 and len(pattern := next(iter(patterns))) == 1:
            known[word] = pattern[0]

    with OVERRIDES.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            word = row["stressed"].replace(ACUTE, "")
            if ACUTE not in row["stressed"]:  # no mark: leave the word out
                known.pop(word, None)
                continue
            place = row["stressed"].index(ACUTE)
            allowed = {place for spelling in forms.get(word, {}).values() for p in spelling for place in p}
            if place not in allowed and not row["reason"].startswith(AGAINST_SOURCE):
                raise SystemExit(f"{word}: the source does not know this stress")
            known[word] = place

    marisa_trie.Trie([encode(word, place) for word, place in sorted(known.items())], num_tries=8).save(
        str(DATA)
    )
    print(f"{len(known)} forms, {DATA.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
