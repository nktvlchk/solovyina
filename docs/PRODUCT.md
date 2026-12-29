# Product principles

What decides an argument about a feature. What the bot can do today is in the [README](../README.md).

## For whom

A person who grew up with Russian and is moving to Ukrainian: understands almost everything, writes with calques, wrong
cases and doubtful stress. Two smaller groups use the same bot: a class with its teacher, and people preparing for telc B2.

The question we answer is not «what does it mean» but «how would a native speaker say it» and «what exactly did I get wrong».

## Principles

1. **A plain message just works.** Text without a command is translated. No mode to switch on, no question that the bot can answer itself.
2. **An honest answer over a confident one.** Every answer names the source that really produced it. A stress we do not
   know is not shown. «Not checked by a native speaker» and «may be wrong» are said to the user, not only in the docs.
3. **A false correction is worse than a missed one.** A learner believes the bot. «No mistakes» is a good answer, style is
   never called an error, and parallel forms (учневі / учню) are both right.
4. **Every correction with a reason.** «Перевір мене» lists all the mistakes it finds, the most important first; the exam tasks up to eight. The corrected text is the user's own text with the listed fixes.
5. **Facts from data, wording from the model.** Dictionary, stress and answer keys come from files. The model is for
   what needs understanding.
6. **Practice is short and kind.** One tap, at most eight questions, a clear end. A missed week does not burn the streak,
   and reminders are opt-in and pause themselves.
7. **Quiet in groups.** The bot answers there only when asked and never posts on its own (`drip.py` is a separate, optional worker).
8. **Works without paid services.** Without a model key the dictionary, practice, reading and listening stay.
9. **Exam tasks are our own.** The format of telc, never its texts. We do not promise that our grades match an examiner's.

## Not doing

For now: a full course, a voice tutor, a score for pronunciation.

And the bot is not a replacement for a teacher or a translator, and not a chat about anything.

## How we know it works

The share of «це помилка» against «тут немає помилки» by model and prompt version, the 🐞 reports, returning users, weeks
with the goal met. All of it is in `/stats` and `/bugs`, without texts of messages in the statistics.
