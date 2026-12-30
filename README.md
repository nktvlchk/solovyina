<img src="docs/logo.png" alt="Solovyina logo" width="96" align="right">

# Solovyina (Солов'їна)

**Try it in Telegram: [@solovyinamova_bot](https://t.me/solovyinamova_bot)**

*Ukrainian is often called «солов'їна мова», the nightingale language.*

**English** · [Українська](README.uk.md)

A Telegram assistant for Russian speakers who are switching to Ukrainian and
want to write more naturally, understand their mistakes and remember the
corrections.

It is a learning aid. It does **not** replace a professional translator or a
teacher, and its model-based checks can be wrong.

<img src="docs/demo.svg" alt="Illustrative mock-up of a text check with feedback buttons (synthetic text)" width="360">

*The screenshot is a mock-up with synthetic text, not a real conversation.*

## The problem

Many people who grew up with Russian now want to use Ukrainian every day. The
hard part is not vocabulary but the small things: calques from Russian, case
government, the `у/в` alternation, stress. Generic translators answer
"what does it mean", not "how would a native speaker say it" or "what exactly
did I get wrong".

## Demo scenario

1. `/start` shows the mode buttons on the keyboard.
2. Any plain message → `мне нужно отпроситься с работы` → a natural Ukrainian
   phrasing (uk ⇄ ru), with the source of the answer, 🔊 and 📌 buttons.
3. **✍️ Перевір мене** → `Я ходив в магазін.` → the corrected text and an
   explanation of every mistake. Every correction has its own buttons:
   `✅ Це помилка` · `❌ Тут немає помилки` · `✍️ Лише стиль`.
4. **📌 Запам'ятати** → the word or phrase goes to «Мої слова».
5. **📚 Слова** (`/words`) and **🧠 Граматика** (`/grammar`) → the heart of the
   bot: one-tap questions with the reason right after the answer, a progress bar
   per topic, up to eight questions at a time.
   * Your own cards come first and are open to everyone: «📌 Мої слова» in
     «Слова», «🗂 Мої помилки» in «Граматика»;
   * below them, open to everyone, the topics of the lessons:
     #медицина, #кольори… and Відмінки › давальний…. A grammar topic has the
     whole rule to read part by part (📖) and exercises to practise (▶️): choose
     the form, put the word into a sentence, find the mistake. When two forms are
     right (учневі and учню), both count.
6. **🎓 Іспит B2** (`/exam`) → everything for the telc B2 exam on one page:
   reading, listening, writing and speaking tasks in the format of the test,
   podcast episodes by topic and the words that help at the exam.
7. `/remind` → an opt-in daily reminder at a chosen hour that pauses itself
   when it keeps being ignored. `/progress` is the last 7 days.

The keyboard has six buttons: Слова, Граматика, Іспит B2, Перевір мене, Поясни слово, Запам'ятати.

## Features (what the code really does)

| Feature | How |
|---|---|
| Translation ru ⇄ uk | Claude detects the language and translates; dictionary for single known words, then Wiktionary for a word it has as Ukrainian and not as Russian; Google Translate / MyMemory as fallback |
| `/check` | explanations in Ukrainian only |
| "Перевір мене" (`/check`) | model returns validated JSON: no cap on corrections, corrected text built from them, error vs style, "no errors" allowed |
| B2 reading (`/read`, «📰 Читання» in 🎓 Іспит B2) | The three parts of the telc B2 reading test, five questions each: ten headings for five short passages, one heading of three for a passage, and an article with five sentences to finish. Three variants of every part, about 3500 words; all texts are our own, people and places are invented, nothing is copied from telc. **Not yet read by a native speaker.** An answered question shrinks to one line with a button to change the answer, the next one comes as a new message. Nothing is said until the last question, as at the exam; then the bot shows the score, the time and why each answer is right, and brings back the passages with a mistake. No model is asked: every question has one marked answer. The answers so far travel in the buttons, so a restart of the bot loses nothing. Results count towards `/progress` and the weekly goal |
| B2 writing (`/letter`, «✉️ Письмо» in 🎓 Іспит B2) | A task in the format of the telc B2 writing test: a formal e-mail (80+ words), a post with an opinion (150+) or a short message (30+). The tasks are our own, nothing is copied from telc. The model grades the text A–D by the three criteria of the test and gives up to 8 corrections; the bot itself counts the words, limits the first grade by the points covered and derives the second one from its five parts. No points are shown: the practice test does not say how letters turn into points. A message too short to be the text is translated as usual while the task waits (up to 6 hours; its id is kept in the database, so an update of the bot does not lose it). The errors go to «Мої помилки» with one tap. Not compared with grades of real examiners |
| B2 speaking (`/speak`, «🎙 Говоріння» in 🎓 Іспит B2) | Three kinds of monologue as in the telc B2 speaking test: work (about 2 minutes), an opinion (about 3, with 5 to prepare) and an own experience (about 2, with 3 to prepare); the last two offer two topics to choose from. The chosen topic and the preparation timer survive a restart of the bot. The topics are our own. The user answers with a voice message; ElevenLabs turns it into text word for word, and the bot asks it to delete the transcript at once. The user sees the transcript, grades A–D for the task, expression and correctness, and up to 8 corrections. Pronunciation and intonation are the fourth criterion of the test: the bot reads only the text, so it says that it does not grade them. The corrected text comes back with stress marks, ready to be read aloud; they come from a dictionary, and a word with two possible stresses stays unmarked. The bot itself measures the length, the pace and the pauses of 3+ seconds; a talk under 75% of the time gets at most B for the task, under 50% at most C (our own rule, telc gives none). Fillers («е-е») and words cut off in the middle are shown in the transcript but taken out before the review, and counted. Punctuation, spelling and digits come from the recogniser and are never counted as mistakes. The recogniser may also silently repair a mistake: in one test recording it kept 9 of 10. Not compared with grades of real examiners. Hidden without `ELEVENLABS_API_KEY` |
| B2 listening (`/listen`, «🎧 Аудіювання» in 🎓 Іспит B2) | The two parts of the telc B2 listening test: the news with five statements and an interview with ten, right or wrong. Three variants of each part, 2 to 3.5 minutes long; the scripts are our own, people and places are invented, nothing is copied from telc. **Not yet read by a native speaker.** The statements are read first, then comes a voice message, and the answers can be given while it plays; after the check the bot shows the points, why each statement is right or wrong, and the script. The bot cannot stop anyone from playing the recording twice, it only says that the exam does not allow it. The voice is gTTS: the script is cut at the ends of sentences, the pauses are set by the bot, and the host of an interview is the same voice lowered with ffmpeg (from the `imageio-ffmpeg` package). A recording is made once, while the first listener reads the statements; after that Telegram keeps it and the database holds its file id. Results count towards `/progress` and the weekly goal |
| Podcasts («🎙 Подкасти за темами» in «🎧 Аудіювання») | Episodes in slow Ukrainian by topic: title, the level given by the author, length and a link. Open to everyone. Only links: the audio and the transcripts are not copied. No questions about the episodes |
| Feedback per correction | stored with model name and prompt version, re-voting allowed, no duplicates |
| "Мої помилки" (`/mistakes`) | corrections you confirmed as errors |
| Own topics («Мої слова», «Мої помилки») | Words saved with 📌 or `/remember` and corrections confirmed as errors, practised in 📚 Слова and 🧠 Граматика by anyone. A word is asked from either side; while the list is short, wrong options come from a small built-in list of everyday pairs. Words are mixed with words and phrases with phrases. Other users never see them |
| Progress (`/progress`) | Right and wrong answers of the last 7 days, the most frequent kinds of confirmed mistakes, the weekly goal. The log stores only right/wrong |
| Class topics (📚 Слова `/words`, 🧠 Граматика `/grammar`; `/topics` opens a menu with both) | One-tap quizzes over the class deck in two sections. «Слова»: vocabulary by the card's hashtag. «Граматика»: rules and grammar sections by hashtag, one level deeper for the cases and for every topic that has a grammar section with a second hashtag (#дієслова #наказовий_спосіб). A case is taken from a hashtag (#давальний) or from the title of a rule about cases. A topic page opens the rules (📖, also those without an example pair) or practice. A grammar section (`#розділ`, format in `docs/deck.example.md`) holds the whole rule, read in parts of about one phone screen each (a long part is split, never cut, to fit Telegram's 4096 characters), and its exercises: choose the form, put the word into a sentence, find the wrong word; after the answer, a short «why» about that word. An exercise lists every right form: all of them are shown and each counts (учневі and учню); a form that is right too is never offered as a wrong option, and the class-chat poll shows only one of them. A word is asked by its meaning or the other way round (2–4 options), an old rule card by its ❌/✅ pair. A topic is practised in rounds: every word once, no repeats, in chunks of 8 questions (5 for a first session or after a pause of 14+ days) with «▶️ Далі» between them. A chunk opens with something the user already got right; a new round starts with the words missed in the last one. Two right answers in a row = mastered. Only a hash of the item and right/wrong counts are stored, never the lesson text. Open to everyone in a private chat |
| Weekly goal | 3 days with any practice per Monday–Sunday week, shown with the streak in weeks in `/topics`, `/progress` and after each session. A streak has one freeze: one missed week keeps it; the freeze comes back after 3 weeks that met the goal |
| Reminders (`/remind`) | Opt-in, 9:00 / 13:00 / 19:00 (`DRIP_TZ`). At most one a day, never on a day the user already practised or once the weekly goal is met; names the topic of homework added in the last days. After 3 ignored reminders in a row they pause themselves and say so once |
| `/quiz [#тема]` in the class chat | Posts one anonymous quiz poll from the class deck, with a button that opens `/topics` in the bot. Only in `DRIP_CHAT_ID` and only when someone sends the command: the bot never posts there on its own |
| "Поясни слово" (`/explain`) | Ukrainian dictionary-style definition of a word or short expression, with part of speech, stress, example and synonyms; never a Russian translation. The stress comes from the dictionary of `data/stress.marisa`, not from the model, which put it wrong in 8 words of 12; a word whose dictionary form has several possible stresses (за́мок, замо́к) is shown with all of them, a word the dictionary does not know is looked up in Wiktionary (shown with a link), and if it is not there either, the answer has no stress |
| Photo in a private chat | Claude reads one image and explains the Ukrainian words on it. The file and caption are not stored |
| Class deck (forward, `/learn`, teacher posts) | An admin forwards the homework to the bot (the teacher's own message goes in at once, anything else asks first), or the teacher's post is picked up in the class chat if the bot can see it. Words and rules become cards in the private gist. A handout (photo, album or PDF up to 20 MB) gives every word and set phrase on it, up to 40 cards, all under one topic: the model reuses a topic the deck already has, or the admin names it with `/learn #тема` (for 15 minutes). A grammar handout becomes a section: the rule in full, split into parts, and every exercise with a clear answer; each exercise is checked on its own, a bad one is skipped and counted in the admin's note, the rest stays. A ready section sent by an admin as a `.md` or `.txt` file (format in `docs/deck.example.md`) is written word for word, without the model; a corrected file replaces the section with the same title and tags. One file can hold many sections, separated by `---`: they are written at once, or none if one is not a section. A file of word lists (`#слова #тема`) is taken the same way; words the deck already has are left as they are. Sent again, a handout adds only the exercises the deck does not have yet. The first 2 word or rule cards of a batch are dated from tomorrow, so `drip.py` sends them as new the next day; the rest get `T` ids, `drip.py` skips them, and they are practised in the bot only. A grammar section always gets a `T` id, and `drip.py` skips any card tagged `#розділ`; `/repeat` does not copy sections into the chat. `/retag V133 #свідомість #медицина` moves cards into one topic. Other chat is ignored, and duplicates are skipped. The bot does not reply in the class chat |
| Audio | 🔊 under a translation: gTTS, **only on button press**, generated in memory (no temp files); speech synthesis, not pronunciation assessment |
| Direction | auto-detection is only a hint; `unknown` → the bot asks; `/direction` pins it |
| Privacy | `/privacy`, `/delete_my_data`, retention, no names/usernames/message history |
| "🐞 Помилка" (report a wrong answer) | Button under answers in private chats (translation, "Поясни слово", photo, `/check` summary). Pressing it saves the request, the answer as shown, the feature and the source; the bot then asks what exactly is wrong. The next message becomes the comment, or the user presses "Без коментаря" / "Скасувати" (cancel deletes the report). Admin review: `/bugs` (open reports, tap `/done_<id>` to close), `/bugs done`, `/export_bugs` (CSV, no Telegram IDs) |
| Product analytics | `/stats [days]` for `ADMIN_IDS`: active/new/returning users, actions by feature, translation sources, share of "error / not an error / style" ratings, quality per model and prompt version; `/export_stats` sends a CSV of pseudonymous events for 30 days. Wrong answers of the users are shown as accuracy, not as failures of the bot |
| Spending | `/stats` also shows what the Claude calls cost, by feature and model: the tokens of every answer are added up per day (no text, no user), the prices are in `src/bot/services/spending.py` |
| Bot description | The «About» line and the text of an empty chat live in `src/bot/app.py` (`ABOUT`, `DESCRIPTION`); the bot sends them to Telegram at the start if they have changed, so an edit made in @BotFather is overwritten |

Commands: `/words`, `/grammar`, `/topics`, `/exam`, `/read`, `/listen`, `/letter`, `/speak`, `/check`, `/explain`, `/remember`, `/mistakes`, `/progress`,
`/remind`, `/direction`, `/help`, `/start`, `/privacy`, `/delete_my_data`, `/about`,
`/stats`, `/bugs`, `/export_bugs` (admin).
`/review` and `/practice` were removed: they, and the buttons of the old keyboard,
bring the new keyboard and the menu of `/topics`. `/say` does the same as `/tr`.

**In group chats** the bot stays silent unless asked: it ignores ordinary
messages and answers only `/tr` (translate the text after the command, or the
message you reply to), `/check`, `/explain` and, in the class chat only,
`/quiz`. The optional `drip.py` worker can
post study cards into the same group once a day, at a time drawn at random
inside a daily window.

## Architecture

```
src/bot/
  main.py, app.py, config.py      entry point, wiring, env validation
  handlers/                       Telegram only: common, translation, modes,
                                  correction, topics, exam and its four parts,
                                  class deck (ingest), admin, …
  services/                       business logic: dictionary, translation chain,
                                  correction, tts, limits, class deck, topics
                                  (quiz items, sessions), exam tasks, habits
                                  (weekly goal)
  providers/                      external APIs: wiktionary, mymemory, google,
                                  anthropic, elevenlabs, storage bucket (shared
                                  HTTP helper with timeouts/retries)
  storage/                        SQLite + repositories
  models/                         TranslationResult, Correction, parsing
  language.py, formatting.py      detection, HTML escaping, message splitting
data/                             dictionary, stress marks + sources (see data/README.md)
scripts/                          dictionary and stress builds, checks, chat.py, model
                                  comparisons, restore_copy.py
tests/                            pytest, no network
drip.py                           optional spaced-repetition poster for a class chat (deck hosted privately)
```

Every translation returns `TranslationResult(text, source, confidence, metadata)`
where `source` is the provider that actually produced the answer.

## Translation order

**Main path (any text, direction not pinned):** Claude detects whether the
text is Russian or Ukrainian and translates it into the other language in one
call. No language question is asked.

**Single word with an exact dictionary hit:** answered locally (instant, free,
several meanings, part of speech) plus Wiktionary stress/definitions.

**Fallback (no `ANTHROPIC_API_KEY`, budget exhausted, or a pinned direction):**
Claude → Google Translate (official API, if `GOOGLE_TRANSLATE_API_KEY` is set) →
MyMemory. Every answer must look like the target language (e.g. no `ы/э/ё/ъ`
in a Ukrainian result), otherwise the next provider is tried. If the language
was only guessed, the opposite direction is tried too.

Providers are called one after another, never in parallel "just in case".
If a provider returns the input unchanged, it is not treated as a translation.

## Run locally

Requires Python 3.11+.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env          # put your own token in .env
PYTHONPATH=src python -m bot
```

## Environment variables

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | **yes** | — | from @BotFather |
| `ANTHROPIC_API_KEY` | no (recommended) | — | Claude: main translator, `/check`, `/explain` |
| `GOOGLE_TRANSLATE_API_KEY` | no | — | official Google Cloud Translation API as fallback |
| `ELEVENLABS_API_KEY` | no | — | speech to text for `/speak`. Give the key access to Speech to Text only. Turn off training on your data in the ElevenLabs account first (Terms and privacy → Data use) |
| `ELEVENLABS_MODEL` | no | `scribe_v3` | recognition model |
| `SPEECH_DAILY_MINUTES` | no | `30` | max minutes of speech recognised per day (all users) |
| `SPEECH_USER_DAILY_MINUTES` | no | `15` | max minutes per user per day (in memory) |
| `REDIRECT_TO_BOT` | no | — | redirect mode for a retired bot: answers everything with "moved to @…" |
| `LLM_MODEL` | no | `claude-haiku-5-5` | the usual model: translates phrases, checks short texts, explains words, reads photos (stored with each correction). It thinks a little before checking a text or explaining a word and not at all before translating. Why this one: [docs/models.md](docs/models.md). To compare another one with it: `scripts/compare_models.py` |
| `LLM_LESSON_MODEL` | no | `claude-sonnet-5-5` | model that grades letters and talks, reads lesson handouts (photos, PDFs) for the class deck and translates words and short phrases (up to 4 words), where the small model invents look-alikes; if it fails, `LLM_MODEL` is tried. Set it to the same value as `LLM_MODEL` to use one model |
| `LLM_DAILY_LIMIT` | no | `500` | max paid model calls per day (all users) |
| `LLM_USER_DAILY_LIMIT` | no | `60` | max model calls per user per day (in memory) |
| `ADMIN_IDS` | no | — | comma-separated Telegram IDs allowed to use `/stats`, `/bugs` and the deck commands |
| `GITHUB_TOKEN`, `DECK_GIST_ID` | no | — | the class deck in a private gist, both or none; the token needs only the gist scope ([DEPLOY_GUIDE.md](DEPLOY_GUIDE.md)) |
| `DECK_GIST_FILE` | no | `deck.md` | name of the deck file in that gist |
| `TEACHER_IDS` | no | — | Telegram IDs whose homework goes into the deck |
| `DRIP_CHAT_ID` | no | — | the class chat: teacher's posts and `/quiz` |
| `DRIP_START`, `DRIP_DAYS` | no | `2026-10-08`, every day | dates of new cards, the same values as for `drip.py` |
| `DRIP_TZ` | no | `Europe/Lisbon` | time zone of the deck dates and reminders |
| `DATABASE_PATH` | no | `data/runtime/bot.sqlite3` | SQLite file (git-ignored) |
| `BACKUP_BUCKET`, `BACKUP_ENDPOINT`, `BACKUP_ACCESS_KEY_ID`, `BACKUP_SECRET_ACCESS_KEY` | no | — | a private S3-compatible bucket for the daily copies of the database, all four or none ([DEPLOY_GUIDE.md](DEPLOY_GUIDE.md)) |
| `BACKUP_REGION` | no | `auto` | region of that bucket |
| `DICTIONARY_PATH` | no | `data/dictionary.tsv` | generated dictionary file |
| `STORE_RAW_TEXT` | no | `false` | store the full checked text (off by default) |
| `RETENTION_DAYS` | no | `180` | stored corrections are deleted after this |
| `MAX_INPUT_LENGTH` | no | `1000` | max characters per message |
| `MAX_TTS_LENGTH` | no | `300` | max characters for audio |
| `USER_RATE_LIMIT_PER_MINUTE` | no | `20` | per-user request limit |
| `MAX_CONCURRENT_REQUESTS` | no | `8` | concurrent external requests |
| `LOG_LEVEL` | no | `INFO` | logging level |

The bot exits with a clear message if `TELEGRAM_BOT_TOKEN` is missing; it never
prints the value.

## Deployment

See [DEPLOY_GUIDE.md](DEPLOY_GUIDE.md). Secrets live only in the hosting
provider's variables, never in the repository.

## Privacy

* Processed: the text you send and your numeric Telegram ID.
* Sent to third parties: Wiktionary (single words), MyMemory (translation),
  Anthropic (checks/phrasing, if enabled), Google TTS (only when 🔊 is pressed),
  ElevenLabs (voice messages sent as an answer in `/speak`, if enabled). ElevenLabs
  keeps transcripts in the account history until they are deleted, so the bot
  deletes each one right after reading it and logs a warning if that fails. Its
  documentation does not say whether the audio goes with the transcript. Voice
  messages sent without a chosen topic, or forwarded from someone else, are not
  sent anywhere.
* Stored: chosen direction; for checks only the corrected fragments, the
  explanation, model name, prompt version and your rating; own words and mistakes
  (the fragment or word and the answer); a product-analytics
  log of actions (feature, source, direction, success, latency, text length,
  rating) under a salted pseudonymous key, never the Telegram ID or the text;
  quiz results as a hash of the word or rule plus right/wrong counts; the dates of practice days; the reminder hour, if
  reminders are on; the id of the task chosen in `/letter` or `/speak`, for less than
  a day;
  aggregated counters; reports from the "🐞 Помилка" button (only when it is
  pressed): the request, the bot's answer and the user's comment — for photos
  only the answer, never the image or caption, for `/speak` the start of the
  transcript, never the recording.
* Not stored: names, usernames, message history, full texts (unless
  `STORE_RAW_TEXT=true`).
* Logs contain no message text (library loggers that could print updates are
  kept at WARNING even with `LOG_LEVEL=DEBUG`); tokens/keys are redacted,
  tracebacks included.
* A copy of the database is made every day and kept for 7 days: next to the
  database and, if `BACKUP_BUCKET` is set, in a private bucket of the hosting.
* `/delete_my_data` removes everything linked to your ID, from the copies too. If
  the bucket cannot be reached at that moment, the bot says so; old records are
  purged after `RETENTION_DAYS`.

## Limitations

* Language detection is heuristic; Ukrainian and Russian share most letters.
* The local dictionary has no inflection tables; inflected forms are matched
  approximately and labeled as such.
* MyMemory has an anonymous daily quota; when it is exhausted phrases fall back
  to the model (if configured) or fail with a clear message.
* gTTS uses an unofficial Google endpoint and may stop working.
* Model checks can miss mistakes or flag correct text. Quality has **not been
  measured yet**; the feedback buttons exist to measure it.
* Wiktionary coverage of Ukrainian is partial.

## Data sources and licenses

The project is licensed under **GPL-2.0-or-later** ([LICENSE](LICENSE)),
because the dictionary is built from GPL-2.0 data.

* **Apertium rus-ukr** — https://github.com/apertium/apertium-rus-ukr, GPL-2.0;
  bundled unmodified in `data/sources/apertium/`.
* **Wiktionary** (ru.wiktionary.org) — fetched at runtime, CC BY-SA 4.0,
  attributed in every reply that uses it.
* **Manual dictionary entries** — origin not documented yet; see
  [data/README.md](data/README.md).
* External services: [MyMemory](https://mymemory.translated.net/doc/spec.php),
  [Anthropic](https://www.anthropic.com/legal/commercial-terms),
  [Telegram Bot API](https://core.telegram.org/bots/api), gTTS.

Details: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Testing

```bash
ruff check . && ruff format --check .
python scripts/build_dictionary.py --check   # dictionary is reproducible
pytest                                       # no network, no real keys
pip-audit -r requirements.txt
python scripts/check_secrets.py
python scripts/chat.py /start                 # talk to the whole bot in the terminal, offline
```

Principles of the project: [product](docs/PRODUCT.md), [design](docs/DESIGN.md), [threat model](docs/THREAT_MODEL.md).

CI runs all of the above on every pull request
([.github/workflows/ci.yml](.github/workflows/ci.yml)), plus gitleaks.

## Roadmap

1. Measure check quality: share of confirmed errors and false corrections
   per model / prompt version (data is already collected).
2. Word forms in "Поясни слово" (declension/conjugation from an open source).

Out of scope for now: a full course, a voice tutor, pronunciation scoring.
