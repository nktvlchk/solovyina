# Which model does what, and why

The usual model (`LLM_MODEL`) checks short texts, explains words and reads photos.
The stronger one (`LLM_LESSON_MODEL`) translates, grades letters and talks and reads lesson handouts. Until 30.12.2026 it
translated only up to four words, and the usual one the rest.

## Round 1, 24.12.2026

112 examples with a known answer (`scripts/compare_examples.py`), the bot's own instructions and parsers, one run. The examples were written by
Claude and have not been read by a native speaker. A difference of one or two examples means nothing.

| | Haiku 4.5 | Haiku 5.5, no thinking | Haiku 5.5, low effort | Sonnet 5.5, low effort |
|---|---|---|---|---|
| mistakes corrected, of 40 | 34 | 30 | 34 | — |
| right sentences left alone, of 40 | 38 | 40 | 40 | — |
| phrases translated well, of 20 | 19 | 20 | 19 | — |
| rare words translated, of 12 | 5 | 10 | 10 | 11 |
| usual answer | 0.7 s | 0.6 s | 0.8 s | 0.8 s |
| price of the run | $0.11 | $0.012 | $0.018 | $0.019 (12 words) |

Two right answers that the program had counted as wrong («п'ять книжок», «здати екзамен») are counted as right here.

What came out of it:

- a little thinking for checking a text and explaining a word, none for translations (`THINKS_ABOUT`);
- single words stay with the stronger model;
- what the models missed (the case a verb asks for, the hour, set phrases copied from Russian) is named in the
  instruction (`CORRECTION_RULES`), to be tested on new examples, not on the same ones.

## Round 2, 24.12.2026

The same day, with the new instruction. 60 new sentences, half of the mistakes of kinds the instruction does not
name; the old examples again; 12 words for the stress. Haiku 5.5 with the thinking described above.

| | Haiku 4.5 | Haiku 5.5 |
|---|---|---|
| mistakes corrected, new examples, of 30 | 23 | 25 |
| right sentences left alone, new examples, of 30 | 23 | 30 |
| mistakes corrected, old examples, of 40 | 36 | 40 |
| right sentences left alone, old examples, of 40 | 37 | 40 |
| phrases translated well, of 20 | 18 | 20 |
| rare words translated, of 12 | 4 | 10 |
| stress in «Поясни слово», of 12 | 4 | 4 |
| no answer or an unreadable one | 3 | 0 |
| usual answer | 0.8 s | 1.0 s |
| price of the run | $0.23 | $0.034 |

What came out of it:

- `LLM_MODEL` is Haiku 5.5 now. Haiku 4.5 «corrected» right sentences: «нашим собакою» into «нашою собакою»,
  «збігаються» into the calque «співпадають»;
- the stress in «Поясни слово» comes from the dictionary, which has all 12 right;
- still missed by the new one: «вибачаюся», «на українській мові», «приведу приклад», «скільки зараз часу»,
  «у випадку пожежі». For the next version of the instruction, with new examples to test it.

## The text check on its own

`scripts/evaluate_check.py` counts how well a model checks a text: how many mistakes it finds (recall), how many of its
corrections are to the point (precision), how long it takes and what it costs. It takes models of Claude and open ones
from Nebius Token Factory, with a different amount of thinking, and several instructions at once. On GitHub: Actions →
«Evaluate texts and translations» → «Run workflow». It needs the secret `ANTHROPIC_API_KEY`
for Claude and `NEBIUS_API_KEY` for the open models, which cost more to run.

- `scripts/check_texts.py`: 10 whole texts with 54 mistakes and 6 without any. Sentences with one mistake each
  (`compare_examples.py`) did not show that the bot stopped after three corrections.
- `scripts/check_prompts/`: drafts of the instruction. The bot does not read them; the one that wins goes into
  `CHECK_SYSTEM` with a new version.
- The texts were written by Claude and have not been read by a native speaker. The program does not see whether an
  explanation is right.

Haiku 5.5, 29.12.2026. The first three lines are the first set of 45 mistakes, once; the last two are the set as it is
now, twice.

| Instruction | Found | Right things called a mistake | Usual answer |
|---|---|---|---|
| check-v7 | 36 of 45 | 7 | 5.3 s |
| check-v8 | 35 of 45 | 0 | 4.3 s |
| check-v9 | 36 of 45 | 0 | 4.8 s |
| check-v9 | 96 of 108 | 1 | 3.9 s |
| check-v10 | 97 of 108 | 0 | 3.8 s |

- v8 and v9 stopped the quibbles: у / в, уже / вже, «..», a hyphen for a dash, plain quotation marks. Two corrections the
  program had counted against them were right, the example allowed them.
- v10 adds numerals, government and two examples. It does not find noticeably more than v9: the choice between them is
  a matter of one mistake. The bot has v10.
- Still missed: «болить спину», «вболівати за нами», «який вистачить», now and then «два гола», «три тижня».

Five models by hand, 29.12.2026: two texts with nine mistakes each. Text A is a real message, so only the numbers are
here; text B is invented. A pair of numbers is two runs. The time is from the playground for the open models and from
the API for Haiku.

| Model | Text A, check-v7 | Called a mistake for nothing in A | Text B | Usual answer |
|---|---|---|---|---|
| DeepSeek V4.1 Flash 1017 | 8 of 9 | 0 | 9 and 9 of 9 | 22 to 94 s |
| GLM-5.3-Flash | 8 of 9 | 2 | 8 and 8 of 9 | 37 to 94 s |
| Haiku 5.5 | 5 of 9 | 0 | 9 of 9 | 3 to 5 s |
| Kimi K3.1 Pro | 5 of 9 | 2 | not tried | not measured |
| Nemotron 3.5 Super VL | 4 of 9 | 2 | not tried | not measured |

- With check-v10 Haiku finds 6 of 9 in text A, in the running bot, once. The open models were not tried with v10.
- Text B: the open models had check-v8, Haiku had v7, v8 and v9 and found all nine with each.
- On the real message DeepSeek and GLM were stronger than Haiku, on the invented one Haiku was level with DeepSeek. Two
  texts are too few to say more.
- Haiku stays because of the time: nobody waits a minute in a chat. DeepSeek with less thinking
  (`reasoning_effort`) was not tried: it may be faster, and that could change the choice.

## The translations on their own

`scripts/evaluate_translation.py` counts how many of 60 translations are right (`scripts/translation_examples.py`), 30
from Ukrainian and 30 into it: rare words, look-alikes with another meaning, government, set phrases, numbers and time,
negation, surzhyk, a few sentences at once. On GitHub: Actions → «Evaluate texts and translations» → «Run workflow» →
texts: `translations`.

- When: before the translation gets another model or another instruction, twice, with the old one and with the new one.
  Without a change the numbers stay about the same, so there is no need to run it every week. A changed instruction is
  tried on its branch: choose the branch in «Run workflow».
- The texts go as in the bot: to the stronger model, and to the usual one if it does not answer. The table names who
  answered, so a stronger model that fails and is replaced by the usual one does not go unnoticed.
- Why a new set: the usual model had 19 or 20 of the 20 old phrases right, and 6 of the 12 old words are in the
  dictionary, so the bot never asks a model about them. The single words here are not in it, and a test keeps it so.
- Another model to translate with is named after «+»: `claude-haiku-5-5+claude-opus-5-6`. Opus costs twice as much as
  Sonnet: something to measure against once in a while, not every time.
- What it does not see: a mistake other than the one the example is about, a clumsy sentence, the answers of the
  dictionary and of Wiktionary. The examples were written by Claude and have not been read by a native speaker.
- A good translation counted as wrong is a mistake of the set: add its wording to the example.
- A real mistake of the bot becomes an example in other words, never the text of a user.

30.12.2026, one run each, instruction auto-translate-v3:

| | As the bot was: Haiku 5.5, short texts Sonnet 5.5 | Sonnet 5.5 for everything | Opus 5.6 for everything |
|---|---|---|---|
| right, of 60 | 54 (53 before one good wording was added to the set) | 57 | 59 |
| longer texts, of 43 | 38 | 42 | 42 |
| up to four words, of 17 | 16 | 15 | 17 |
| no usable answer | 2 | 0 | 0 |
| asked once more, because the first answer was unusable | 6 | never | never |
| usual answer | 0.6 s | 0.6 s | 0.8 s |
| price of the run | $0.026 | $0.084 | $0.16 |

- The short texts are Sonnet's in both of the first two columns: 16 and 15 is the difference between two runs of the
  same model.
- What Haiku gets wrong here is mostly the direction, not the words. An announcement of three sentences came back in
  Ukrainian with one phrase in another order: the bot notices an exact copy and asks once more, but not such a one.
- The two missing answers and the six repeated questions are most likely exact copies too. The first run did not write
  them down, so this is a guess; the report shows them now.
- Surzhyk with only one or two Russian words is taken for Ukrainian and translated into Russian: two examples of five with
  Haiku, one with Sonnet and with Opus. The instruction says otherwise.
- Government, set phrases and negation: all right with all three. Rare words: 13, 12 and 14 of 14. Sonnet misspelt «на
  ощупь» both times and once gave a narrower word for «ковзанка».
- One run each: a difference of one or two examples means nothing.

What came out of it: all translations go to the stronger model. A translation costs about $0.0014 there, the answer comes
as fast, and Opus was no better on the longer texts. If Sonnet does not answer, Haiku does, as before.
