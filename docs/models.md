# Which model does what, and why

The usual model (`LLM_MODEL`) translates phrases, checks short texts, explains words and reads photos.
The stronger one (`LLM_LESSON_MODEL`) grades letters and talks, reads lesson handouts and translates single words.

## Round 1, 24.12.2026

112 examples with a known answer, the bot's own instructions and parsers, one run. The examples were written by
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
