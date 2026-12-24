# Solovyina (Солов'їна)

A Telegram bot for Russian speakers who are switching to Ukrainian. Python 3.11+, python-telegram-bot, SQLite, Claude.
One maintainer, a public repository, a live bot with real users.

**A merge to `main` deploys to production (Railway).** Never push to `main` or deploy. Open a PR and ask the owner:
merge it only after a clear «yes» to this very PR.

**The plan is not in this repository.** It is `claude/roadmap.md` in the owner's Claude project «Бот Солов'їна». If you
cannot read it, ask the owner what is planned before anything bigger than a fix. One session works on the bot at a
time: look at the open PRs and fresh branches first.

## Read before you change

- what the bot is for and what it will not do: [docs/PRODUCT.md](docs/PRODUCT.md)
- messages, buttons, wording: [docs/DESIGN.md](docs/DESIGN.md)
- user data, access, secrets, prompts: [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md)
- which model does what: [docs/models.md](docs/models.md); dictionaries: [data/README.md](data/README.md)
- features in detail, all variables: [README.md](README.md)

## Set up and check

```bash
python3.11 -m venv .venv && source .venv/bin/activate && pip install -r requirements-dev.txt

ruff check . && ruff format --check .
pytest                                       # no network, no keys
python scripts/build_dictionary.py --check
python scripts/check_secrets.py
```

CI runs these on 3.11 and 3.12, plus `pip-audit` and gitleaks. A change that a user can see is also checked in the
running bot: use the `verify` skill (`python scripts/chat.py /start`).

## Where things are

- `src/bot/handlers/` is Telegram only; the logic goes to `services/`, external APIs to `providers/`, SQL to `storage/`.
- A new command or button prefix is registered in `handlers/__init__.py`; the command menu is in `app.py`.
- `drip.py` is a separate worker that posts cards to the class chat. It shares the format of the deck with the bot.

## Easy to get wrong

- **Generated files.** Never edit `data/dictionary.tsv` or `data/*.marisa`. A wrong word: a row with a `reason` in
  `data/overrides.tsv`, then `python scripts/build_dictionary.py`. A wrong stress: `data/stress_overrides.tsv`, see `data/README.md`.
- **Prompts.** A changed prompt gets a new `*_PROMPT_VERSION`: `/stats` compares quality by version. Fix a kind of
  mistake, not one word, and test on examples the prompt does not name.
- **The database has no migrations**, only `CREATE TABLE IF NOT EXISTS`: a new column will not appear in the live one.
  Add a table, or write the migration with a test on an old file.
- **A new table with user data** also goes to `PrivacyRepository.delete_user` and the retention, the text of `/privacy`
  and the privacy section of the README.
- **Restarts.** Every deploy restarts the bot: `user_data` and `TextCache` are lost. What must survive goes into the
  button's data or the database.
- **The class deck.** `drip.py` sends undated cards by their place in the deck: delete one, and every card after it
  shifts in the class chat. Correct or hide a card, do not delete it. Never write to the class chat, and never put
  old material into its queue.
- **Lesson materials belong to the teacher**: not in the repository, tests or PRs, and not to any model or service
  that the bot does not use already.
- **Ukrainian written by a model** (exam texts, rules, words) is marked as not read by a native speaker until one has read it.
- **Two READMEs.** A change of a feature goes to `README.md` and `README.uk.md`.
- A bug fix comes with a test that fails without it.

## Pull requests

One topic per PR, in Ukrainian or English. Say what changes for the user, how it was checked and what was **not** checked
(a live model, a real voice, a native speaker). Never quote users' messages, names or Telegram IDs: refer to a bug report by its number.
