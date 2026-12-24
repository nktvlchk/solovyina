"""Stress marks: from the dictionary, and only where there is one possible place."""

import csv
import random

import pytest

from bot.services.stress import ACUTE, DATA, Stress

OVERRIDES = DATA.with_name("stress_overrides.tsv")


@pytest.fixture(scope="module")
def stress():
    return Stress.load()


@pytest.mark.parametrize(
    ("plain", "marked"),
    [
        ("Офіси потрібні, але не всім.", "О́фіси потрі́бні, але́ не всім."),
        ("сім'я, П’ятниця, відеозв'язок", "сім'я́, П’я́тниця, відеозв'язо́к"),
        ("По-перше, онлайн-освіта", "По-пе́рше, онла́йн-осві́та"),
        ("знання, спина, новий, одинадцять, воду", "знання́, спи́на, нови́й, одина́дцять, во́ду"),
        ("як він і Project Owner: 250 ліцензій", "як він і Project Owner: 250 ліце́нзій"),
        ("Ма́ма вже вдома", "Ма́ма вже вдо́ма"),
    ],
)
def test_words_get_their_stress(stress, plain, marked):
    assert stress.mark(plain) == marked


def test_words_with_two_places_or_unknown_ones_stay_unmarked(stress):
    for word in ("слова", "замок", "взяла", "апсел", "все-таки", "відеодзвінках"):
        assert stress.mark(word) == word


def test_pronouns_move_the_stress_after_a_preposition(stress):
    assert stress.mark("Мене бачить, до мене йде. Тому я в тому домі.") == (
        "Мене́ ба́чить, до ме́не йде. Тому́ я в то́му до́мі."
    )
    assert stress.mark("пишемо одне одному, один до одного, одного разу") == (
        "пи́шемо одне́ о́дному, оди́н до о́дного, одного́ ра́зу"
    )


def test_nothing_but_the_marks_is_added(stress):
    words = ["Київ", "п’ять", "—", "12:30", "Exness", "ще", "робота,", "\n", "«офіс»", "це…"]
    for seed in range(20):
        text = " ".join(random.Random(seed).sample(words, len(words)))
        assert stress.mark(text).replace(ACUTE, "") == text


def test_every_override_is_in_the_built_file(stress):
    with OVERRIDES.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    assert len(rows) > 200 and all(row["reason"] for row in rows)
    for row in rows:
        assert stress.mark(row["stressed"].replace(ACUTE, "")) == row["stressed"]


def test_without_the_file_the_text_stays_as_it_is(tmp_path):
    off = Stress.load(tmp_path / "missing")
    assert not off.enabled and off.mark("Офіси потрібні") == "Офіси потрібні"


def test_a_word_is_shown_with_its_stress_only_when_it_is_certain():
    stress = Stress.load()
    # Words that both models got wrong on 24.12.2026, see docs/models.md.
    for right in (
        "фарту́х", "одина́дцять", "по́друга", "руко́пис", "нена́видіти", "озна́ка",
        "котри́й", "при́ятель", "кропива́", "дочка́",
    ):  # fmt: skip
        assert stress.word(right.replace("\u0301", "")) == right
    assert stress.word("замок") == ""  # за́мок or замо́к
    assert stress.word("кіт") == "" and stress.word("зюзюкало") == ""
    assert stress.word("руда кропива") in ("", "руда́ кропива́")
    assert Stress(None).word("подруга") == ""


def test_a_word_with_two_stresses_has_both(stress):
    assert stress.variants("замок") == ["за́мок", "замо́к"]
    assert stress.variants("Вигода") == ["Ви́года", "Виго́да"]
    for word in ("подруга", "зюзюкало", "кіт", "руда кропива", ""):  # one, none, no choice, a phrase
        assert stress.variants(word) == []
    assert Stress(None).variants("замок") == []


@pytest.mark.parametrize(
    ("word", "part", "marked"),
    [
        ("білка", "іменник, ж. р.", ["бі́лка"]),  # білка́ is a form of білок
        ("вина", "іменник", ["вина́"]),  # ви́на is the plural
        ("голуб", "іменник", ["го́луб"]),  # голу́б is a form of a verb
        ("брати", "дієслово", ["бра́ти"]),
        ("брати", "Іменник (множина)", ["брати́"]),
        ("брати", "", ["бра́ти", "брати́"]),  # the part of speech is not known
        ("брати", "прислівник", ["бра́ти", "брати́"]),  # or is not one the dictionary has
        ("хороше", "прикметник", ["хоро́ше"]),
        ("хороше", "прислівник", ["хо́роше"]),
        ("хороше", "", ["хо́роше", "хоро́ше"]),
        ("видати", "дієслово", ["ви́дати", "вида́ти"]),  # two verbs
        ("галушки", "іменник", ["галу́шки", "галушки́"]),  # a form: one галу́шки, many галушки́
        ("захисник", "іменник", ["захи́сник", "захисни́к"]),  # two marks in the source: both are right
        ("ядерний", "прикметник", ["я́дерний", "яде́рний"]),
    ],
)
def test_a_word_on_its_own_has_the_stress_of_its_dictionary_form(stress, word, part, marked):
    assert stress.variants(word, part) == marked and stress.word(word) == ""


def test_where_both_are_right_a_text_gets_one_and_a_word_on_its_own_both(stress):
    assert stress.mark("помилка") == "поми́лка"
    assert stress.variants("помилка", "іменник") == ["по́милка", "поми́лка"]
    assert stress.mark("обід") == "обі́д" and stress.variants("обід") == []  # «о́бід» is another, rare word
