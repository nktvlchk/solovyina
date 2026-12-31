# How the bot is evaluated

Two sets with known answers show whether a change made the bot better or worse. A weekly look at real translations finds
the mistakes the sets do not know yet, and those become new examples. The results, with the numbers and what was decided
because of them, are in [models.md](models.md).

| Part | What it checks | Who judges | When | Price |
|---|---|---|---|---|
| Translations, `scripts/evaluate_translation.py` | 60 translations, 30 each way | the program | before a new model or instruction | about $0.08 a run |
| Text check, `scripts/evaluate_check.py` | 16 texts, 10 of them with 54 mistakes | the program | the same | about $0.01 a run with Haiku |
| Journal, `/journal` | an admin's own translations | a model, then that admin | once a week | outside the bot's key |

```mermaid
flowchart TD
    bot["The bot translates"] --> journal["/journal<br>opt-in, 30 days"]
    journal --> review["Weekly review<br>picks what looks wrong"]
    review --> owner{"A mistake?"}
    owner -- yes --> set["The set<br>a new example in other words"]
    set --> run["A run<br>the program compares"]
    run -- "a better model or instruction" --> bot
```

## How an answer is judged

In the sets the answers are known, so the program compares them and no model judges another one: it is cheap, and the
same answer always gets the same verdict.

**A translation** is right if it has the word the example is about and none of the wrong ones:

| Text | Needed | Banned | Right | Wrong |
|---|---|---|---|---|
| Эта неделя пролетела совсем незаметно. | тиждень | неділ… | Цей тиждень пролетів… | Ця неділя пролетіла… |
| Лекция по физике начнётся в девять часов. | з фізики; о дев'ятій | | Лекція з фізики почнеться о дев'ятій… | Лекція по фізиці почнеться в дев'ять… |
| кмин | тмин | | тмин | камин |

Where the norm allows several ways to say it, all of them are listed. The texts go the way they go in the bot: the same
instruction, the same model, the same second try and the same model in reserve. The kinds: rare words, look-alikes with
another meaning, set phrases, negation, government, numbers and time, surzhyk, a few sentences at once.

**A checked text** gets two counts: how many of the mistakes were found (recall), and how many corrections were to the point
(precision). Both matter: a learner believes the bot, so a false correction is worse than a missed one.

**The weekly review** has no known answers, so there a model judges. It answers yes or no to four questions: is the meaning
kept, are all the words real and in the right language, is it free of calques, are the cases and the government right. It only
points at a translation. The owner decides whether it is a mistake.

## Run it

On GitHub: Actions → [Evaluate texts and translations](https://github.com/nktvlchk/solovyina/actions/workflows/evaluate.yml) → «Run workflow». It is paid, so
only by hand: once before a change and once after it. Without a change the numbers stay about the same.

- **Branch**: `main` for the bot as it is, the branch of the change for the new version.
- **texts**: `translations`, or `texts` for the text check (`sentences` and `all` add 140 short ones).
- **models**: several with a space between them.

| `models` for the translations | Who translates |
|---|---|
| `claude-haiku-5-5` | as in the bot: the stronger model, Haiku in reserve |
| `claude-haiku-5-5+claude-opus-5-6` | the model after «+» |
| `claude-haiku-5-5+claude-haiku-5-5` | the usual model alone |

The text check also takes open models from Nebius Token Factory, with a set amount of thinking
(`deepseek-ai/DeepSeek-V4.1-Flash-1017@low`), and several drafts of the instruction from `scripts/check_prompts/`. The bot does
not read the drafts: the one that wins goes into `CHECK_SYSTEM` with a new version.

The secrets are `ANTHROPIC_API_KEY` and, for the open models, `NEBIUS_API_KEY`. The report is on the page of the run, with every
wrong answer in full. It names who really answered: a stronger model that failed and was replaced does not go unnoticed.

## What it does not see

- A difference of one or two examples means nothing: the same model got 16 and then 15 of the same 17 short texts.
- A mistake other than the one the example is about, a clumsy sentence, an explanation that is wrong.
- The answers of the dictionary and of Wiktionary, which come before any model. The journal has them.
- Its own mistakes. The examples were written by Claude and have not been read by a native speaker.
- How good the weekly review is. That will show in the share of its findings that the owner confirms.

## Adding an example

- Translations go to `scripts/translation_examples.py`, texts to `scripts/check_texts.py`.
- Give a good sample and a typical bad one: a test checks that the program tells them apart.
- A single word must not be in the dictionary of the bot, or no model is ever asked about it. A test keeps it so.
- A good translation counted as wrong is a mistake of the set: add its wording.
- A real mistake becomes an example **in other words**. The repository is public: never the text of a user, nor of the journal.
- When an instruction is changed because of an example, test it on others: that one cannot show any longer whether it works.
