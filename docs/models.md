# Which model does what, and why

The usual model (`LLM_MODEL`) translates phrases, checks short texts, explains words and reads photos.
The stronger one (`LLM_LESSON_MODEL`) grades letters and talks, reads lesson handouts and translates single words.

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
«Evaluate the text check» → «Run workflow». It needs the secret `ANTHROPIC_API_KEY`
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

By hand in the playground, 29.12.2026, one text with nine mistakes, twice: DeepSeek V4.1 Flash 1017 found all nine both
times but took 22 to 94 seconds. Haiku found all nine in the same
text with every instruction, in 4 to 5 seconds, so there is no reason to change the model for now.
