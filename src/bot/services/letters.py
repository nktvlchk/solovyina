"""🎓 Письмо B2: tasks in the format of the telc B2 writing test and the review.

The test has three parts: a formal e-mail (80+ words), a post with an opinion
(150+) and a short informal message (30+). Each part is graded A–D by three
criteria: the task, how the text is built (not for the message), correctness.
The tasks here are our own; nothing is copied from telc. The practice test does
not say how letters turn into points, so the bot shows the letters only.

The model reads the text, but whatever can be counted is decided here: the
number of words, how many points of the task are covered, and the grade that
follows from the parts of a criterion.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from bot.models.correction import CheckResult, ParseError, load_json_object, parse_check_response

GRADES = "ABCD"
MAX_CHARS = 4000  # one Telegram message
MAX_CORRECTIONS = 8
MAX_ADVICE = 3
STATUSES = ("full", "brief", "none")

# Parts of the second criterion, as the model names them and as the user sees them.
FORM = {
    "layout": "Обсяг і будова",
    "vocabulary": "Словник",
    "register": "Стиль",
    "logic": "Логіка",
    "linking": "Зв'язки",
}


@dataclass(frozen=True)
class Part:
    id: str
    title: str
    button: str
    min_words: int
    hint: str
    has_form: bool = True  # graded by the second criterion


PARTS = {
    part.id: part
    for part in (
        Part(
            "1",
            "Офіційний лист",
            "✉️ Офіційний лист · від 80 слів",
            80,
            "Потрібні тема, звертання і підпис. До кожного пункту додайте подробиці: дати, числа, приклади.",
        ),
        Part(
            "2",
            "Пост із власною думкою",
            "📣 Пост із думкою · від 150 слів",
            150,
            "Поділіть текст на абзаци, наведіть приклади за і проти.",
        ),
        Part(
            "3",
            "Коротке повідомлення",
            "💬 Повідомлення · від 30 слів",
            30,
            "Тон дружній, як у чаті.",
            has_form=False,
        ),
    )
}


@dataclass(frozen=True)
class Task:
    id: str
    text: str
    points: tuple[str, ...]

    @property
    def part(self) -> Part:
        return PARTS[self.id.partition("-")[0]]


_POST = (
    "ваша думка",
    "аргумент і приклад «за»",
    "аргумент і приклад «проти»",
    "наприкінці запитання або смілива теза, щоб читачі відповіли",
)
_REFUSAL = ("чому це неможливо", "що ви пропонуєте натомість")


def _tasks(part: str, rows) -> list[Task]:
    return [Task(f"{part}-{number}", text, points) for number, (text, points) in enumerate(rows, 1)]


TASKS = {
    task.id: task
    for task in (
        *_tasks(
            "1",
            (
                (
                    "Ваша компанія хоче замовити курс англійської для десяти працівників. "
                    "Напишіть до мовної школи.",
                    ("зручний розклад", "рівень працівників", "ціна і знижка для групи"),
                ),
                (
                    "Ви організовуєте дводенну конференцію на шістдесят учасників. Напишіть до готелю.",
                    ("номери для гостей", "зала й обладнання", "обіди та перерви на каву"),
                ),
                (
                    "Ваша фірма купила п'ять ноутбуків, але два з них не працюють. Напишіть до магазину.",
                    ("що саме не працює", "чого ви очікуєте від магазину", "до якого дня це потрібно"),
                ),
                (
                    "Ви хочете пройти практику в компанії, яка вам подобається. Напишіть до відділу кадрів.",
                    ("чому саме ця компанія", "ваш досвід і навички", "коли ви можете почати"),
                ),
                (
                    "Вас запросили виступити з доповіддю, але ви не зможете приїхати. "
                    "Напишіть організаторам.",
                    ("причина відмови", "хто може виступити замість вас", "які матеріали ви надішлете"),
                ),
                (
                    "Ви незадоволені фірмою, яка прибирає ваш офіс. Напишіть її керівникові.",
                    ("що саме не так", "приклади за останній місяць", "що має змінитися"),
                ),
                (
                    "До вас приїдуть партнери з-за кордону. "
                    "Напишіть до туристичної агенції й замовте екскурсію містом.",
                    ("дата і тривалість", "мова екскурсії", "що гості хочуть побачити"),
                ),
                (
                    "У вашому будинку немає контейнерів для сортування сміття. "
                    "Напишіть до управителя будинку.",
                    ("які контейнери потрібні", "де їх поставити", "як повідомити мешканців"),
                ),
                (
                    "Ви хочете два дні на тиждень працювати з дому. Напишіть своїй керівниці.",
                    ("причини", "як ви організуєте роботу", "пробний період"),
                ),
                (
                    "Служба доставки загубила посилку вашої компанії. Напишіть до неї.",
                    ("номер і дата замовлення", "що було в посилці", "якого рішення ви очікуєте"),
                ),
            ),
        ),
        *_tasks(
            "2",
            [
                (text, _POST)
                for text in (
                    "Чи варто компаніям переходити на чотириденний робочий тиждень?",
                    "Чи потрібно заборонити автомобілі в центрі великих міст?",
                    "Чи варто повністю перейти на роботу з дому?",
                    "Чи мають школи заборонити телефони на уроках?",
                    "Чи повинні магазини відмовитися від пластикових пакетів?",
                    "Чи може штучний інтелект замінити викладача мови?",
                    "Чи варто рік попрацювати, перш ніж вступати до університету?",
                    "Чи має громадський транспорт бути безкоштовним?",
                    "Чи варто переїжджати з великого міста в село?",
                    "Чи повинні компанії оплачувати працівникам заняття спортом?",
                )
            ],
        ),
        *_tasks(
            "3",
            [
                (text, _REFUSAL)
                for text in (
                    "Колега: Привіт! Презентація буде готова до п'ятниці?\nВи: Боюся, що ні.\n"
                    "Колега: Як це? Клієнт чекає саме на неї!",
                    "Подруга: Нагадую, у суботу їдемо в гори!\nВи: Ой, я не зможу.\n"
                    "Подруга: Чому? Ми ж уже забронювали будиночок.",
                    "Сусід: Зможеш завтра погодувати мого кота?\nВи: Завтра не вийде.\n"
                    "Сусід: Що ж робити? Я вже їду в аеропорт.",
                    "Колега: Підміниш мене в середу?\nВи: Ні, вибач.\n"
                    "Колега: А що сталося? Ми ж домовлялися!",
                    "Друг: Чекаю тебе в неділю, допоможеш із переїздом?\nВи: У неділю не можу.\n"
                    "Друг: Серйозно? Я більше нікого не кликав.",
                    "Одногрупниця: Зробимо сьогодні наш проєкт?\nВи: Сьогодні ніяк.\n"
                    "Одногрупниця: Але ж здавати вже післязавтра!",
                    "Колега: Кажуть, тебе не буде на святі відділу?\nВи: Так, не прийду.\n"
                    "Колега: Чому? Ми готували його цілий місяць.",
                    "Брат: Позичиш мені машину на вихідні?\nВи: Цього разу ні.\n"
                    "Брат: Чому? Я вже всім сказав, що ми поїдемо на море.",
                )
            ],
        ),
    )
}


def tasks_of(part_id: str) -> list[Task]:
    return [task for task in TASKS.values() if task.part.id == part_id]


def next_task(part_id: str, rng, seen: str = "") -> Task:
    """A random task of the part, not the one on the screen now."""
    pool = tasks_of(part_id)
    return rng.choice([task for task in pool if task.id != seen] or pool)


def count_words(text: str) -> int:
    return sum(1 for token in text.split() if any(char.isalnum() for char in token))


def looks_like_letter(text: str, part: Part) -> bool:
    """While writing, people look words up in the same chat. A short message is
    an ordinary one, and the task keeps waiting."""
    return count_words(text) >= max(8, part.min_words // 4)


def task_prompt(task: Task, text: str) -> str:
    points = "\n".join(f"- {point}" for point in task.points)
    return (
        f"<part>{task.part.id}</part>\n<task>\n{task.text}\n</task>\n<points>\n{points}\n</points>\n"
        f"<minimum_words>{task.part.min_words}</minimum_words>\n<words>{count_words(text)}</words>\n"
        f"<text>\n{text}\n</text>"
    )


# ------------------------------------------------------------------- review


@dataclass(frozen=True)
class Mark:
    grade: str
    comment: str = ""


@dataclass(frozen=True)
class PointMark:
    point: str
    status: str
    comment: str = ""


@dataclass(frozen=True)
class LetterReview:
    words: int
    points: tuple[PointMark, ...]
    task: Mark
    accuracy: Mark
    form: Mark | None = None
    form_parts: dict[str, Mark] = field(default_factory=dict)
    advice: tuple[str, ...] = ()
    check: CheckResult = field(default_factory=lambda: CheckResult(""))


def worst(*grades: str) -> str:
    return max(grades, key=GRADES.index)


def coverage_grade(statuses: list[str]) -> str:
    """The best grade the covered points allow."""
    full, missing = statuses.count("full"), statuses.count("none")
    if full == len(statuses):
        return "A"
    if missing == len(statuses):
        return "D"
    return "B" if not missing or full >= len(statuses) - 1 else "C"


def form_grade(grades: list[str]) -> str:
    """A: every part is A. D: any part is D. B: at least three are A or B."""
    if "D" in grades:
        return "D"
    if all(grade == "A" for grade in grades):
        return "A"
    return "B" if sum(grade in "AB" for grade in grades) >= 3 else "C"


def parse_mark(data) -> Mark:
    if not isinstance(data, dict):
        raise ParseError("a grade is missing")
    grade = str(data.get("grade", "")).strip().upper()
    if len(grade) != 1 or grade not in GRADES:
        raise ParseError("unknown grade")
    return Mark(grade, str(data.get("comment") or "").strip()[:300])


def parse_letter_review(raw: str, task: Task, text: str) -> LetterReview:
    data = load_json_object(raw)
    words = count_words(text)

    given = data.get("points")
    if not isinstance(given, list) or len(given) != len(task.points):
        raise ParseError("points do not match the task")
    points = []
    for point, item in zip(task.points, given, strict=True):
        status = str(item.get("status", "")).strip().lower() if isinstance(item, dict) else ""
        if status not in STATUSES:
            raise ParseError("unknown status of a point")
        points.append(PointMark(point, status, str(item.get("comment") or "").strip()[:300]))
    task_mark = parse_mark(data.get("task"))
    limit = coverage_grade([point.status for point in points])
    task_mark = Mark(worst(task_mark.grade, limit), task_mark.comment)

    form, parts = None, {}
    if task.part.has_form:
        marks = data.get("form")
        if not isinstance(marks, dict):
            raise ParseError("form is missing")
        parts = {name: parse_mark(marks.get(name)) for name in FORM}
        if words < task.part.min_words:
            layout = parts["layout"]
            parts["layout"] = Mark(worst(layout.grade, "B"), layout.comment)
        form = Mark(form_grade([mark.grade for mark in parts.values()]))

    advice = data.get("advice")
    advice = (
        [str(line).strip()[:300] for line in advice if str(line).strip()] if isinstance(advice, list) else []
    )
    return LetterReview(
        words=words,
        points=tuple(points),
        task=task_mark,
        accuracy=parse_mark(data.get("accuracy")),
        form=form,
        form_parts=parts,
        advice=tuple(advice[:MAX_ADVICE]),
        check=parse_check_response(raw, text, limit=MAX_CORRECTIONS),
    )
