# Deployment guide

This guide uses [Railway](https://railway.com). Any host that can run a
long-lived Python process works the same way.

> **Never put real tokens or keys in this repository** — not in code, not in
> docs, not in examples. They go only into the hosting provider's variables
> (or a local `.env`, which is git-ignored).

## Cost

Railway is a paid service with usage-based billing; trial and plan terms change.
Check the current prices before deploying: https://railway.com/pricing.
This guide intentionally gives no cost estimate.

## 1. Create a bot token

1. Open [@BotFather](https://t.me/BotFather), send `/newbot`.
2. Copy the token. Do not paste it into chats, issues, screenshots or files in the repo.

## 2. Deploy

1. Railway → **New Project** → **Deploy from GitHub repo** → select this repository.
2. Railway installs `requirements.txt` and runs the `worker` process from `Procfile`:
   `PYTHONPATH=src python -m bot`.

## 3. Set variables

Service → **Variables**:

| Variable | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | `your_telegram_bot_token` |
| `ANTHROPIC_API_KEY` | `your_anthropic_api_key` (optional) |
| `ELEVENLABS_API_KEY` | `your_elevenlabs_api_key` (optional, turns on «Говоріння») |
| `ADMIN_IDS` | `123456789` (optional, your numeric Telegram ID) |
| `DATABASE_PATH` | `/data/bot.sqlite3` (if you attach a volume, see below) |

All other variables have safe defaults (see `.env.example` and README).

### Persistent storage (optional)

Without a volume, the SQLite file is lost on every redeploy (settings,
feedback, daily model limit). To keep it, attach a Railway **Volume** mounted
at `/data` and set `DATABASE_PATH=/data/bot.sqlite3`.

**Copies.** Once a day the bot copies the database to `backups/` next to it
(`/data/backups/bot-2026-12-23.sqlite3`), checks the copy and keeps the last 7
days. `/delete_my_data` removes the user's rows from the copies too. The copies
are on the same volume: they help against a broken file or a bad release, not
against the loss of the volume. For that, add a bucket (below).

To go back to a copy, open the service's Console in Railway:

```
ls /data/backups
cp /data/backups/bot-2026-12-23.sqlite3 /data/restore.sqlite3
```

and restart the service. At start the bot checks the file, puts it in place of
the database and keeps the replaced one in `backups/before-restore-<date>.sqlite3`.
A file that is not a sound copy is renamed to `restore.broken` and not used.

**Copies in a bucket.** With a Railway **Bucket** in the same project the bot
also sends each daily copy there and keeps it for 7 days. Create a bucket (Create
→ Bucket) and add these variables to the bot's service, with the name of your
bucket instead of `Bucket`:

| Variable | Value |
|---|---|
| `BACKUP_BUCKET` | `${{Bucket.BUCKET}}` |
| `BACKUP_ENDPOINT` | `${{Bucket.ENDPOINT}}` |
| `BACKUP_REGION` | `${{Bucket.REGION}}` |
| `BACKUP_ACCESS_KEY_ID` | `${{Bucket.ACCESS_KEY_ID}}` |
| `BACKUP_SECRET_ACCESS_KEY` | `${{Bucket.SECRET_ACCESS_KEY}}` |

The log then says `copies in a bucket: on` and, once a day, `today's copy is in
the bucket`. Any other S3-compatible storage works if it takes the name of the
bucket in the host (`https://<bucket>.<endpoint>`); the text of `/privacy` names
Railway, so change it too.

If the volume is lost, attach a new one and, **within a week**, before the good
copies grow old, run in the service's Console:

```
python scripts/restore_copy.py
python scripts/restore_copy.py bot-2026-12-23.sqlite3
```

The first command lists the copies, the second one checks a copy and puts it next
to the database. Then restart the service.

Runtime files (`*.sqlite3`, `*.db`, `stats.json`, `favorites.json`, logs) must
never be committed; `.gitignore` and CI block them.

## 4. Check it works

1. **Deployments** shows *Active*.
2. In Telegram send `/start` to the bot.
3. **Logs**: you should see `dictionary: … headwords; model features: on/off`.

Logs contain technical events only (provider name, HTTP status, error class,
timings). They never contain message texts, and anything that looks like a
bot token or API key is replaced with `[REDACTED]`. Do not set
`LOG_LEVEL=DEBUG` in production.

## 5. If a token or key leaks

1. **Telegram:** @BotFather → `/revoke` → choose the bot. The old token stops
   working immediately. Then `/token` to get a new one.
2. Put the new value into Railway **Variables** (`TELEGRAM_BOT_TOKEN`) and
   redeploy. If you also run `drip.py` as a separate service, update it there too.
3. **Anthropic:** console.anthropic.com → API keys → delete the key, create a
   new one, update `ANTHROPIC_API_KEY`. ElevenLabs: Developers → API keys, the same way
   (`ELEVENLABS_API_KEY`).
4. Removing the value from the files is not enough: it stays in git history.
   Rotate first, then clean history if needed (see the pull request notes).

## Optional: spaced-repetition poster (`drip.py`)

A separate, stdlib-only process that posts study cards to a class chat **once
on each send day** — every day by default, or only the weekdays in `DRIP_DAYS`
(e.g. `mon,wed,thu,sat`) — one message, at a time drawn at random inside a
daily window (`08:00-20:00` by default). The message carries every card that
went out as new since the previous send day, plus reviews (after 4, 10, 21 and
45 days) up to four cards in total. Days without a send are caught up on the
next send day, not lost. `DRIP_OLD_CARDS=0` stops the undated cards (the old
queue) completely; dated cards are not affected.

The time of day is derived from the date, not from `random()`: every process
agrees on it, so a restart or a redeploy can neither move the send nor repeat
it. A send missed while the service was down is skipped, not caught up.

The deck itself is **not** stored in this public repository: class material
stays private. Put the deck file (Markdown format, see `docs/deck.example.md`)
into a **secret GitHub gist** and use its *Raw* URL.

Railway setup: a second service from this repository with
- Custom Start Command: `python drip.py`
- Variables: `TELEGRAM_BOT_TOKEN` (a bot that is a member of the chat),
  `DRIP_CHAT_ID`, `DRIP_DECK_URL` (raw gist URL), optionally `DRIP_START`,
  `DRIP_WINDOW` (e.g. `08:00-20:00`), `DRIP_SEED`, `DRIP_TZ`, `DRIP_DAYS`,
  `DRIP_OLD_CARDS`. Set the same `DRIP_DAYS` on the bot service, so cards from
  the class chat get dates on send days.
  `DRIP_SLOTS` from the old three-a-day schedule is ignored; the process logs a
  warning if it is still set.

The deck is re-downloaded before every send, so editing the gist updates the
cards without a redeploy. The gist *Raw* button gives a link pinned to one
revision (`.../raw/<sha>/deck.md`), which would keep serving the old file;
drip.py drops the `<sha>/` part on its own and logs a warning, so it always
reads the latest revision.

A card's first day comes from one of two places:

- **Its own date** in the id comment: `<!-- V31 2026-12-17 -->`. The bot
  writes this for cards from the class chat. Use it by hand too when you add
  homework: the card goes out as new on that date however long the deck is.
- **Its place in the queue**, for cards without a date: the *i*-th undated card
  is introduced `i` days after `DRIP_START`. Dated cards are not counted, so
  they never move the queue. Moving `DRIP_START` back by *n* days skips the
  first *n* undated cards.

Before dates existed, a card appended to a deck shorter than the number of days
since `DRIP_START` landed on a day that had already passed: it never went out as
new and only old reviews reached the chat. The chat ID is configuration, never
code.

### Lessons from the class chat

The simplest way in, with no extra rights in the class chat: **forward the
homework message to the bot** in a private chat. A forward of the teacher's own
message (their id in `TEACHER_IDS`, and Telegram shows who sent it) goes into
the deck at once. Any other forward — including one whose sender is hidden by
Telegram's forwarding privacy — gets a question with two buttons, «📚 У деку»
and «🔁 Перекласти» (or «Ні» for a photo), so a text forwarded just for
translation never ends up in the class deck. Photos of an album are collected
under one question and added as one batch. The waiting forward is kept in
memory only, for 15 minutes. Only `ADMIN_IDS` users get this; for everyone
else a forward is translated as before.

When `GITHUB_TOKEN` and `DECK_GIST_ID` are set on the **bot** service (not only
on the drip worker), an admin can also send `/learn` plus the lesson text, a
photo, or a PDF in a private chat. The model drafts cards, the code checks them
(Ukrainian only, a vocabulary card has one to five items, ids and emoji are
added by the code) and appends them to the gist with their own dates, from
tomorrow, on send days only (`DRIP_DAYS`), at most two new cards each. Nothing
already in the deck moves. If the draft is
unusable, the gist is left untouched.

The same thing happens on its own when a user listed in `TEACHER_IDS` posts in
`DRIP_CHAT_ID`. Only a word, a short word list, or a rule becomes cards.
Greetings and ordinary chat are ignored, and a word or rule already in the
deck is not added again. A vocabulary card holds one to five words, never
padded. The bot does not answer in the class chat. It sends a short note to
each `ADMIN_IDS` user only when cards were actually added.
`/repeat R14 R22 V07` or `/repeat #відмінки #складне` (admin, private; a hashtag
picks every card that carries it) puts cards back into the chat as new: shuffled, one a send day from tomorrow, each with the
header «🔁 Повторюємо складне». These repeats (`P01`, `P02`, …) have their own
allowance and never push lesson cards back. `/deck_undo` removes the last batch.

A handout can hold dozens of words. The model takes all of them (up to 40
cards per message, PDFs up to 20 MB, photos up to 5 MB) under one topic, and
reuses a topic the deck already has. To choose the topic yourself, send
`/learn #медицина` first: it applies to everything you send or forward in the
next 15 minutes. Only the first two cards of each batch are dated for the class
chat; the others get ids `T001`, `T002`, … without a date. `drip.py` never sends
`T` cards and does not count them in its queue; they are for 📚 Теми. So a big
handout does not flood the chat. `/retag V133 V134 #свідомість #медицина`
(admin, private) moves cards — by id, or every card with a hashtag — into the
topic named last.

A grammar handout (a case, a verb group…) becomes one **section** card, tagged
`#розділ`: the rule in full, split into parts with short headings, and every
exercise that has a clear answer (choose the form, put the word into a
sentence, find the mistake), each with all of its right forms, one to three
wrong ones and a short «why». The code checks every exercise on its own: one
without a gap, without a wrong form, or with a "wrong" form that is in fact
right (`учню` next to `учневі`) is skipped, and the admin's note says how many
were skipped; the rest of the section stays. A long part of a rule is split,
never cut. A section always gets a `T` id, `drip.py` skips any card tagged
`#розділ` whatever its id, and `/repeat` does not copy it into the chat. A
handout sent again adds only the exercises the deck does not have yet. The
format is plain Markdown (see `docs/deck.example.md`), so a section can also be
written or fixed by hand in the gist; an exercise that does not parse is not
shown, and the rest of the deck is unaffected.

A **ready section** needs no model: an admin sends it to the bot in a private
chat as a `.md` or `.txt` file (or as the text after `/learn`). It is written
word for word; the note says how many exercises were skipped. A file with the
same title and tags replaces the section and keeps its id, so a correction does
not make a second copy and does not reset anyone's progress. `/deck_undo`
removes sections that were just added, not ones that were only corrected. One
file (up to 700 KB) can hold many sections, separated by a line of `---`: they
are written together, or none of them if one is not a section. A hint in
brackets or a «why» written by hand may hold a Russian word (`(билет)`): that
is the point of an exercise on calques. The model's own exercises may not.

**Ready lists of words** go the same way: each list is a `📚 Title`, numbered
`1. слово — пояснення` lines and `#слова #тема` last, with `---` between lists.
Words the deck already has, in any topic, are left as they are; the rest get `T`
ids, so they are only in 📚 Теми. A line that is not a word refuses the whole
file, and `/deck_undo` removes what was added.

Handouts are read by a stronger model (`LLM_LESSON_MODEL`, default
`claude-sonnet-5-5`) than the one that checks texts (`LLM_MODEL`): small print,
tables and scans need it, and there are only a few handouts a week. A grammar
label glued to a word ("шия (f.)") is moved to the end of its explanation as
"(ж. р.)", so it is not part of the quiz answer. `/deck_remove V137-V140
T001-T040` (admin, private) deletes cards by id or range.
`/deck_fix_notes` (admin, private) finds explanations that contain the word
itself ("запаморочення — головокружіння, запаморочення") and asks the lesson
model for new ones in standard Ukrainian, without the word or its root. Until a
note is fixed, the quiz hides the word in it ("головокружіння, …").

`/deck` shows the current day, how many undated cards are still waiting, the
next free day and the last batch. `/deck_undo` removes that batch.

Telegram never gives a bot the chat history: it sees only messages posted after
it has access. For homework that is already in the chat, forward it to the bot
in a private chat after `/learn`.

This automatic path needs the bot to see the chat: Telegram only delivers
ordinary group messages to a bot that is an admin of the group, or whose
privacy mode is disabled in BotFather (`/setprivacy`, then the bot has to be
removed and added again). Without that, forward the homework instead.

If only one of `GITHUB_TOKEN` and `DECK_GIST_ID` is set, the bot starts anyway with the deck feature off and logs a warning.

Set `DRIP_START` and `DRIP_TZ` on the bot service to the same values as the
drip worker (`DRIP_CHAT_ID` is needed only for the automatic path). The token needs the GitHub **gist** scope only. The lesson text
is not stored; SQLite keeps the ids of the last batch so undo can find them.

### Topics, weekly goal and reminders

`/topics` ("📚 Теми") reads the same class deck, so it needs `GITHUB_TOKEN` and
`DECK_GIST_ID` on the bot service. Who gets in:

- `ADMIN_IDS` and `TEACHER_IDS` always;
- members of the class chat, if `DRIP_CHAT_ID` is set on the bot service and the
  bot is in that chat (it does not need to be an admin). The bot asks Telegram
  (getChatMember) once and remembers the answer for 6 hours.

Everyone else sees only their own words and mistakes there.

Quiz results, practice days and reminders live in SQLite, so attach the volume
(see *Persistent storage*); without it they reset on every redeploy.

Reminders (`/remind`) are off until a user turns them on. They use `DRIP_TZ`
for the hour. The check runs inside the bot every 5 minutes; no extra service.

`/quiz` works only in `DRIP_CHAT_ID`. With the bot's privacy mode on, Telegram
delivers a group command only when it names the bot (`/quiz@your_bot`, which
the command menu fills in), the same as `/tr`.

## Build note

If a build fails with "No GitHub artifact attestations found for python",
add the variable `MISE_PYTHON_GITHUB_ATTESTATIONS=false` to the service.
