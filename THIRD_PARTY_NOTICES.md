# Third-party notices

This project is distributed under the **GNU General Public License, version 2 or
(at your option) any later version** (see `LICENSE`). The license was chosen
because the bundled dictionary data comes from a GPL-2.0 project (Apertium,
below). A permissive license such as MIT would not be compatible with
redistributing that data.

### Compatibility note

`python-telegram-bot` is LGPL-3.0, which is compatible with GPL-3.0 but not with
GPL-2.0-only. The project code is therefore licensed "GPL-2.0-or-later", so the
running program can be distributed under GPL-3.0. Upstream Apertium ships the
GPL-2 text without stating "only" or "or later"; the dictionary is a data file
read at runtime, not linked code. If you need certainty for commercial reuse,
ask the Apertium maintainers to confirm "GPL-2.0-or-later" for this pair.

## Bundled data

### Ukrainian word stress

| | |
|---|---|
| Project | ukrainian-word-stress 2.1.0 by lang-uk |
| Upstream | https://github.com/lang-uk/ukrainian-word-stress, https://pypi.org/project/ukrainian-word-stress/2.1.0/ |
| Bundled as | `data/stress.marisa`: only the word forms with one stress, without grammar tags, plus the choices in `data/stress_overrides.tsv`; `data/stress_variants.marisa`: the forms with several |
| SHA-256 of the source wheel | `5292dbb52a79bc8a652fe9cc3e2e5511b0fdabe5481ab9cbe1cd0d246f90cb1f` |
| License | MIT, Copyright (c) 2022 lang-uk (text below) |
| Data | The upstream dictionary says it was made from «Словники України» of the Ukrainian Lingua-Information Fund, NAS of Ukraine. Its own repository has no license file; the MIT license is that of the package that ships it |

```
MIT License

Copyright (c) 2022 lang-uk

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Apertium rus-ukr bilingual dictionary

| | |
|---|---|
| Project | apertium-rus-ukr — Apertium language pair Russian ↔ Ukrainian |
| Upstream | https://github.com/apertium/apertium-rus-ukr |
| File | `apertium-rus-ukr.rus-ukr.dix` |
| Bundled as | `data/sources/apertium/apertium-rus-ukr.rus-ukr.dix` (unmodified) |
| Verified against | upstream `master`, commit `1e8ad9857c14da1d076e17c8247d020e6038b38d` (checked 2026-10-10): byte-identical except for a trailing newline |
| SHA-256 of bundled file | `4c29e20504cb0ad25525b874067071ab423f72045af840897a2df05a044a3f20` |
| License | GNU GPL version 2 (`COPYING` in the upstream repository) |
| Copyright | 2009–2017 Francis M. Tyers, Jim O'Regan, Kevin Brubeck Unhammer, Kirill Krylov, Jonathan North Washington, Anthony J. Bentley, Trond Trosterud, Nicolas Vion, John Lyell (from upstream `AUTHORS`) |

`data/dictionary.tsv` is a derived work generated from this file by
`scripts/build_dictionary.py`; it is distributed under the same GPL terms.
Rows from this source are marked `source=apertium`.

### Manual dictionary entries

`data/sources/manual_dictionary.tsv` (rows marked `source=manual`) was migrated
from the former `big_dictionary.py`. **Its origin is not documented** (the owner
does not remember how it was compiled). It is
not claimed as original work of this project. See `data/README.md` — the owner
must confirm the origin before this data can be treated as cleared.

### Spaced-repetition deck

The class card deck used by `drip.py` is derived from course materials and is
therefore **not** distributed with this project. It is loaded at runtime from
a private location (`DRIP_DECK_URL`). `docs/deck.example.md` contains only
synthetic example cards.

## External services used at runtime (not bundled)

| Service | Used for | Terms / license |
|---|---|---|
| Wiktionary (ru.wiktionary.org, MediaWiki API) | stress, definitions, examples | Text: [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) and GFDL. Content shown to users is attributed to Wiktionary. [Terms of Use](https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use) |
| MyMemory (api.mymemory.translated.net) | phrase translation | [Terms](https://mymemory.translated.net/doc/spec.php), free anonymous quota per day |
| Google Cloud Translation API (optional, official) | fallback translation | [Terms](https://cloud.google.com/terms) |
| Google Text-to-Speech (unofficial endpoint, via `gTTS`) | audio for a phrase on demand, the recordings of the listening tasks | Not an official API |
| Anthropic API (optional) | text checking, natural phrasing | [Anthropic Commercial Terms](https://www.anthropic.com/legal/commercial-terms) |
| Telegram Bot API | messaging | [Telegram Bot Terms](https://telegram.org/tos/bots) |

## Python dependencies

| Package | License |
|---|---|
| python-telegram-bot | LGPL-3.0 |
| gTTS | MIT |
| marisa-trie | MIT; the bundled marisa-trie C++ library is BSD-2-Clause or LGPL-2.1-or-later |
| imageio-ffmpeg | BSD-2-Clause; the package brings an [FFmpeg](https://ffmpeg.org/legal.html) program (GPL-3.0-or-later), run as a separate process |
| httpx | BSD-3-Clause |
| python-dotenv | BSD-3-Clause |
| anthropic | MIT |
