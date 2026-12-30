---
name: verify
description: Check a change in the running bot, not only in unit tests. Use after any change that a user can see (messages, buttons, commands, modes, exam tasks, practice, prompts), before opening a PR, and to reproduce a bug report.
---

# Verify a change in Solovyina

Unit tests call handlers with fakes that accept anything. `scripts/chat.py` runs the whole application with its real
handlers against a stand-in for Telegram that prints the screen and refuses what Telegram refuses (broken HTML, long
texts, big buttons, edits that change nothing). It needs no token and no network and takes about a second.

## 1. Walk the path of the user

Take the shortest path to the changed place, as a user would: from `/start` or a keyboard button, not by calling the handler.

```bash
source .venv/bin/activate   # set up: see CLAUDE.md
python scripts/chat.py /start "🎓 Іспит B2" "tap:Читання" "tap:1." "tap:a"
```

| To check | Command |
|---|---|
| words and translation without a model | `python scripts/chat.py собака` |
| class topics | `python scripts/chat.py --deck docs/deck.example.md /grammar /words` |
| admin commands | `python scripts/chat.py --admin /stats /bugs /journal` |
| a group chat | `python scripts/chat.py --group "звичайний текст" "/tr собака"`: the first gets no reply |
| a model answer | `python scripts/chat.py --says answer.json "/check Я ходив в магазін."` |

For `--says`, write the JSON that the prompt in `src/bot/providers/anthropic.py` asks for. Try a broken one too.

Read the output as the user would, against `docs/DESIGN.md`: is it clear what to do next, does «Назад» work, is the text
right Ukrainian? Exit code 1 and `PROBLEM:` mean that Telegram refused something or a handler crashed.
«message is not modified» alone is not a problem if the handler expects it.

## 2. Try to break it

Pick what fits the change: a second tap on the same button, a tap on an older message, another mode in the middle, an
empty and a very long text, `<b>` and `&` in the text, no model (the default), a model that answers nonsense.

## 3. Run the checks

Independent, so run them at the same time:

```bash
ruff check . & ruff format --check . & python scripts/build_dictionary.py --check & python scripts/check_secrets.py & pytest & wait
```

`wait` hides exit codes: read the output of each.

## 4. What this does not show

Say in the PR what stays unchecked:

- **quality of a prompt**: `--live` with `ANTHROPIC_API_KEY` in the environment (paid, made-up texts only), or
  `scripts/compare_models.py` for a change of model, or the workflow «Evaluate texts and translations» for the text check and the translations. Ask the owner before a paid run; never look for keys yourself.
- **voice, photos, PDFs, reminders, timers and `drip.py`**: unit tests only.
- **how it looks on a phone**: the owner checks the live bot after the merge.

Never start a second copy of the bot with the production token: two copies take updates from each other.
