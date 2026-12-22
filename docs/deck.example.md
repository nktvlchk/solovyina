# Example deck for drip.py (synthetic)

Real class decks are not stored in this repository: host them privately
(for example in a secret GitHub gist) and point DRIP_DECK_URL to the raw URL.

A card without a date goes out by its place in the queue. Put a date after the
id to choose the day it goes out as new, for example `<!-- V02 2026-12-17 -->`
(the bot does this for homework from the class chat).
Cards with ids starting with `T` (`<!-- T001 -->`) are for the bot's topic
practice only: drip.py never sends them.

A grammar section (the last card below, tag `#розділ`) holds a whole rule and
its exercises for «📚 Теми › Граматика». drip.py never sends it, whatever its
id; the bot gives it a `T` id. Its parts:

* `📘 Title` on the first line;
* the rule in parts, each under a `🔹 Heading` line, as long as it needs to be;
* exercises under `✏️ Оберіть форму`, `✏️ Вставте слово` or
  `✏️ Знайдіть помилку` (the heading gives the type). An exercise is a numbered
  line with the sentence, `___` for the gap and the word in its dictionary form
  in brackets; then `✅` every right answer (`|` between them: each one counts),
  `❌` one to three wrong forms, `💡` why this answer. A form without a sentence
  is written `5. (Андрій)`. In «Знайдіть помилку» the first wrong form stands in
  the sentence and the learner taps it;
* the tags last: `#розділ`, the topic, the case (`#давальний`) or another
  subtopic (`#дієслова #наказовий_спосіб`): it opens inside the topic, together
  with the short rule cards that have the same two tags. `_` is shown as a space.

An exercise that does not hold together (no gap, no wrong form, a wrong form
that is also right) is skipped; the rest of the section stays. The example is
written for this repository, not taken from class material, and needs a native
speaker's proofreading before it is used for teaching.

<!-- CARDS_START -->

---

🧠 R01 · Кличний відмінок

Звертаючись до людини, ставимо ім'я у кличний відмінок.

❌ Олена, привіт!
✅ Олено, привіт!

#правило #кличний

---

📚 V01 · Кольори

1. блаки́тний — світлий синій колір, як ясне небо.
2. си́ній — колір між блакитним і фіолетовим.
3. жо́втий — колір сонця.
4. зеле́ний — колір трави.
5. роже́вий — світлий відтінок червоного.

#слова #кольори

---

<!-- V02 2026-12-17 -->
📚 Медицина

1. лі́кар — людина, яка лікує.
2. лі́ки — те, що допомагає одужати.

#слова #медицина

---

<!-- T001 -->
📘 Давальний відмінок

🔹 Коли вживаємо
Давальний відмінок відповідає на питання «кому?», «чому?».
Він називає того, кому щось дають, кажуть, показують чи допомагають: подарувати сестрі, сказати братові, допомогти мамі.
Зверніть увагу: дякувати кому? — дякую тобі, дякую вам.

🔹 Закінчення в однині
Жіночий рід: -і, -ї — мамі, сестрі, Марії.
Чоловічий рід: -ові, -еві, -єві або -у, -ю — братові або брату, учневі або учню, Андрієві або Андрію. Обидві форми правильні.
Середній рід: -у, -ю — селу, морю.
Перед -і г, к, х змінюються на з, ц, с: подруга — подрузі, дочка — дочці.

🔹 Множина
Для всіх родів: -ам, -ям — братам, сестрам, учням, морям.

🔹 Займенники
я — мені, ти — тобі, він — йому, вона — їй, ми — нам, ви — вам, вони — їм.

✏️ Вставте слово
1. Я подарував ___ книжку. (брат)
✅ братові | брату
❌ брата | братом
💡 Брат — чоловічий рід: -ові або -у, обидві форми правильні.

2. Учителька пояснила ___ нове правило. (учень)
✅ учневі | учню
❌ учня | учнем
💡 Учень у давальному: -еві або -ю, обидві форми правильні.

✏️ Оберіть форму
3. Ми щонеділі телефонуємо ___. (бабуся)
✅ бабусі
❌ бабусю | бабусею
💡 Бабуся — жіночий рід на -я: у давальному -і.

4. Допоможіть, будь ласка, ___. (подруга)
✅ подрузі
❌ подруги | подругі
💡 Перед -і г змінюється на з: подруга — подрузі.

5. (Андрій)
✅ Андрієві | Андрію
❌ Андрія
💡 Андрій — чоловічий рід на -й: -єві або -ю.

✏️ Знайдіть помилку
6. Дякую ___ за допомогу. (ти)
✅ тобі
❌ тебе
💡 Дякувати кому? Отже, давальний: тобі, а не «тебе».

7. Мама купила ___ морозиво. (діти)
✅ дітям
❌ дітей | дітями
💡 Купити кому? У множині давальний має закінчення -ам, -ям: дітям.

#розділ #відмінки #давальний

<!-- CARDS_END -->
