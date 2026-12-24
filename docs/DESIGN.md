# Design principles

How the bot looks and speaks. The screen is a phone, the interface is messages and buttons.

## Words

- Everything the user reads is in Ukrainian; the exception is a translation into Russian. Address: «ви».
- Everyday words, short sentences, a calm and friendly tone: no hype and no reproach. An error message says what to do next.
- One name for one thing. The names of sections are those on the keyboard: «Слова», «Граматика», «Іспит B2», «Перевір
  мене», «Поясни слово», «Запам'ятати». If one changes, `/help`, `/start`, prompts and both READMEs change too.
- Numbers agree with nouns: use `plural()` from `formatting.py` (1 слово, 2 слова, 5 слів).

## Messages

- The answer first, then the source, then the buttons.
- Bold for what to look at, italics for notes and doubts, ~~strikethrough~~ for what was wrong. One emoji at the start
  of a heading or a button, as an icon and not as decoration.
- One screen, one task. A text longer than a phone screen is split into parts with «Далі».
- **In place or as a new message?** Moving through a menu edits the message. New content that must be read comes as a
  new message: a text that changed in place went unnoticed (#57).
- What was answered stays visible, shrunk to one line, with a way to change it while that is still allowed.
- A wait of more than a second shows «⏳ …», which disappears when the answer comes.

## Buttons

- The six buttons of the keyboard are the whole menu. A new feature goes inside one of them, not next to them.
- A page opened from a menu has «⬅️ Назад».
- Every tap gets an answer: a changed message or a short notice. Two quick taps, a tap on an old message and a tap after
  a restart of the bot must not break anything.
- What cannot be undone asks first (`/delete_my_data`).
- An unavailable feature is not shown. If it is reached from an old button, it says why it is closed.

## Limits of Telegram

4096 characters in a message, 1024 in a caption, 200 in a notice, 64 bytes in a button's data. All text from users and
services goes through `esc()` or `esc_line()`; replies go through `reply_html()`, which splits long ones.
`scripts/chat.py` refuses what Telegram would refuse.
