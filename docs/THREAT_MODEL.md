# Threat model

What we protect, from whom, and what we accept. How to report a vulnerability: [SECURITY.md](../SECURITY.md).
The aim is to be strict where it matters and not to add ceremony elsewhere: this is a small free bot without accounts or payments.

## What we protect

| What | Why it matters | How |
|---|---|---|
| Texts, photos and voice of users | People send private letters to be checked | Not stored, except the fragments listed in `/privacy`; never in logs or statistics |
| Saved words, mistakes, progress, 🐞 reports | Personal, linked to a Telegram ID | A user's command reads only the rows of that `user_id`; only admin commands see the 🐞 reports of others, and `/stats` shows totals; `/delete_my_data`, also in the backups; retention |
| The class deck | Lesson materials are not ours to publish | The bot shows it to admins, teachers and members of the class chat (`is_classmate`). It is stored in a *secret* gist, which is not private: whoever has the link can read it, so the link is a secret too |
| Tokens and keys | Control of the bot, money | Only in Railway variables; masked in logs; `check_secrets.py`, gitleaks |
| The budget for models and speech | One person could spend it all | Limits per day and per user, per minute, on the length of a text |

## Who might do harm

1. **A curious or abusive user** sends anything to the bot: long texts, floods, HTML, instructions for the model, old buttons.
2. **A user after the data of others**: made-up button data, the class deck from outside the class, admin commands.
3. **Content from outside**: a photo, a PDF, a Wiktionary page or a model answer with something unexpected in it.
4. **A reader of the public repository**: secrets, personal data or lesson texts in code, tests, commits and PRs.

## Rules

- **Button data is input.** It is parsed and checked, and the owner of the record is compared with the person who tapped.
- **Admin and class features check the person on every call.** A hidden button is not a check. An empty `ADMIN_IDS` means nobody.
- **Text for a model is data**: between tags, with the instruction not to follow it. The model has no tools and no data of
  other users, so the worst result of an injection is a strange answer to the same person. Keep it so: a model that can act
  or sees the data of others needs a new look at this page.
- **A model answer is untrusted too**: parsed by a strict parser, escaped before it is shown, dropped if it does not fit.
- **Logs name the class of an error, never the text**: no `logger.exception`, no URL (it carries the user's text), no `LOG_LEVEL=DEBUG` in production.
- **A new service that gets user text** is named in `/privacy` and in the README before it is switched on.
- **Everything in the repository is public.** Test texts are made up; bug reports are referred to by number.

## Accepted

- The owner can read 🐞 reports with their text: the user presses the button for that, and `/privacy` says so.
- Telegram, Anthropic, ElevenLabs, Google, MyMemory and Wiktionary see what is sent to them.
- The database is not encrypted separately: access to Railway is access to the data. The daily copies are on the same volume and,
  if `BACKUP_BUCKET` is set, in a private bucket of the same project, also not encrypted separately.
- The class deck in a secret gist, for now. It moves to a closed place before the bot is advertised outside the class.
- Limits per user are in memory and start again after a restart; the daily limits for everyone are in the database.
- Someone who has left the class chat may see the deck until the cached membership runs out (`MEMBER_TTL`).
- The bot can be used as a free translator. The limits bound the cost, that is enough.

## No need to defend against

Attacks on Telegram itself, a stolen phone of a user, a state-level attacker, a targeted attack on the hosting. Do not
add encryption, captchas, accounts or audit logs for these without a decision of the owner.
