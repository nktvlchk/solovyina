"""🎙 Подкасти: podcast episodes in Ukrainian by topic, as links.

Only what a listener needs to choose is kept here: the title, the level the
author gives, the length and the link. The audio and the transcripts belong to
the authors and are not copied. Titles are as in the podcast feed, with typos
fixed. The list was put together on 23.12.2026.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Show:
    title: str
    heading: str  # above its episodes on a topic page
    base: str  # the link of an episode is base + slug


SLOW = Show(
    "Slow Ukrainian with Yevhen",
    "Короткі випуски",
    "https://podcasters.spotify.com/pod/show/slowukrainian/episodes/",
)
LESSONS = Show(
    "Ukrainian Lessons Podcast",
    "Довші випуски",
    "https://www.buzzsprout.com/1370836/episodes/",
)
SHOWS = (SLOW, LESSONS)


@dataclass(frozen=True)
class Episode:
    show: Show
    title: str
    minutes: int
    slug: str
    level: str = ""  # empty: the author does not give it

    @property
    def url(self) -> str:
        return self.show.base + self.slug


@dataclass(frozen=True)
class Topic:
    id: str
    title: str
    episodes: tuple[Episode, ...]


def _slow(title: str, level: str, minutes: int, slug: str) -> Episode:
    return Episode(SLOW, title, minutes, slug, level)


def _long(title: str, minutes: int, slug: str) -> Episode:
    return Episode(LESSONS, title, minutes, f"{slug}-ukrainian-lessons-podcast-season-6")


# The ids are in the buttons of messages already sent: do not reuse one for another topic.
TOPICS = {
    topic.id: topic
    for topic in (
        Topic(
            "work",
            "Робота",
            (
                _slow("Синдром самозванця", "B1", 6, "121-----Impostor-syndrome-B1-e2atm67"),
                _slow("Престиж професій", "B1", 10, "151-----Work-status-B1-e2h5kor"),
                _slow("Секрет успіху", "B1", 10, "144-----Secret-of-success-B1-e2fqlu0"),
                _slow("Підтримка авторів", "B1–B2", 8, "118-----Supporting-creators-B1-B2-e2aj2l8"),
                _slow("Як я викладав англійську", "", 9, "47---Yak-ya-vikladav-anhliysku-e1ui1e9"),
            ),
        ),
        Topic(
            "study",
            "Навчання",
            (
                _slow("Радикальна освіта", "B1–B2", 8, "149-----Radical-edication-B1-B2-e2gm4a6"),
                _slow(
                    "Пасивно-агресивна освіта",
                    "B1–B2",
                    8,
                    "142------Passive-agressive-education-B1-B2-e2f4v0o",
                ),
                _slow("Школа під час війни", "B1–B2", 10, "147-------School-at-war-B1-B2-e2geape"),
                _slow("Освіта в Україні", "", 11, "165------Education-in-Ukraine-e2lbe97"),
            ),
        ),
        Topic(
            "nature",
            "Довкілля",
            (
                _slow("Прісна вода", "A2–B1", 4, "133-----Fresh-water-A2-B1-e2dikk3"),
                _slow("Потоп у Києві", "A2–B1", 4, "67------Flood-in-Kyiv-A2-B1-e22pl9b"),
                _slow("Неефективне опалення", "B1", 8, "122-----Ineffective-heating-B1-e2ar3l5"),
                _slow("Чорнобиль", "B1", 10, "69----Chornobyl-B1-e2356qo"),
                _slow("Природні катастрофи", "", 9, "48---Prirodni-katastrofi-e1una6o"),
            ),
        ),
        Topic(
            "health",
            "Здоров'я й звички",
            (
                _slow("Корисні звички", "A2–B1", 12, "138-----Useful-habits-A2-B1-e2eldqh"),
                _slow("Звички, залежності", "B1", 9, "161------Habits--addictions-B1-e2jdop8"),
                _slow("Міф про застуду", "B1–B2", 4, "65------Myth-about-common-cold-B1-B2-e22adc8"),
                _slow("Вегетаріанство", "B1–B2", 8, "99----Vegetarianism-B1-B2-e27v10e"),
                _slow("Корисне харчування", "", 10, "46---Korisne-harchuvania-e1ttbjn"),
            ),
        ),
        Topic(
            "society",
            "Суспільство",
            (
                _slow("Еміграція з України", "A2–B1", 7, "115------Emigration-from-Ukraine-A2-B1-e2ae9nv"),
                _slow("Культурні відмінності", "B1", 7, "156-----Culture-differences-B1-e2j0u1n"),
                _slow(
                    "Моральна дилема корупції",
                    "B1",
                    13,
                    "152------Moral-dilemma-of-corruption-B1-e2hcp84",
                ),
                _slow("Заборонені теми", "B1–B2", 8, "186-----Taboo-topics-B1-B2-e3c5u2p"),
                _slow(
                    "Демократія чи монархія?",
                    "B1–B2",
                    11,
                    "185-------Demorcacy-or-monarchy--B1-B2-e3aa8n9",
                ),
                _long("Про моє життя у Швеції: частина друга", 25, "13969921-ulp-6-208"),
                _long("Декомунізація, деколонізація, дерусифікація", 29, "14352461-ulp-6-216"),
                _long("Як змінилася мовна ситуація в Україні", 31, "13786367-ulp-6-204"),
            ),
        ),
        Topic(
            "travel",
            "Подорожі й міста",
            (
                _slow("Львів", "A2–B1", 7, "96----A2-B1-e27k9o8"),
                _slow(
                    "Туристичний потенціал України",
                    "B1",
                    12,
                    "183------Tourist-potential-of-Ukraine-B1-e2ulons",
                ),
                _slow("Одеса", "B1–B2", 7, "93----B1-B2-e278tqg"),
            ),
        ),
        Topic(
            "daily",
            "Щоденне життя",
            (
                _slow("Побутові новини", "B1–B2", 7, "164-----Daily-routine-B1-B2-e2kuv8g"),
                _slow("Книжковий ринок", "B1–B2", 10, "103-----Book-market-B1-B2-e28k3a6"),
                _slow("Уроки водіння", "B1–B2", 14, "162-----Driving-lessons-B1-B2-e2jges3"),
                _slow("Я обдурив таксиста", "", 6, "78------I-lied-to-a-taxi-driver-e25khl5"),
                _slow("Чайові", "", 13, "75----Tips-e24micu"),
                _long("Емоції під час війни", 30, "14318488-ulp-6-215"),
            ),
        ),
        Topic(
            "tech",
            "Технології",
            (
                _slow("Суперперекладач", "A2–B1", 6, "112-----Super-translate-A2-B1-e29f7h3"),
                _slow(
                    "Технології дитинства, частина 1",
                    "A2–B1",
                    6,
                    "80------1-Technologies-of-my-childhood-p-1-A2-B1-e2621a2",
                ),
                _slow(
                    "Технології дитинства, частина 2",
                    "A2–B1",
                    7,
                    "81------2-Technologies-of-my-childhood-p-2-A2-B1-e266vjg",
                ),
                _slow("Штучний інтелект", "", 10, "45---Shtuchniy-intelekt-e1tk0hm"),
            ),
        ),
        Topic(
            "culture",
            "Культура й свята",
            (
                _slow("Український дубляж", "A2–B1", 7, "85-----2-1-e26imop"),
                _slow("Збереження традицій", "B1", 9, "182-----Saving-traditions-1-e2tea4l"),
                _slow("Опенгаймер", "B1–B2", 9, "104----Oppenheimer-B1-B2-e28n0qi"),
                _slow("Українські імена", "B1–B2", 16, "184-----Ukrainian-names-B1-B2-e2v1060"),
                _long("Про Крим: гастрономічні традиції", 27, "14537133-ulp-6-220-4"),
                _long("Символи Різдва в Україні", 28, "14186828-ulp-6-214"),
            ),
        ),
        Topic(
            "language",
            "Мова",
            (
                _slow("Звертання на ви", "B1–B2", 11, "168------Polite-speech-B1-B2-e2mivoc"),
                _slow(
                    "Помилки, які роблять українці",
                    "B1–B2",
                    17,
                    "172-------Mistakes-Ukrainians-make-B1-B2-e2nhncf",
                ),
                _long("Наголос в українській мові", 28, "14093092-ulp-6-211"),
                _long("Милозвучність української мови", 28, "14173512-ulp-6-213"),
                _long("Бавовна, паляниця, 4.5.0 та інші слова війни", 29, "13890574-ulp-6-207-4-5-0"),
                _long("Мовний закон 2019 року", 30, "13884477-ulp-6-206-2019"),
            ),
        ),
    )
}
