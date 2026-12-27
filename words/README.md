# Word lists

`enable-3-5.txt` — every 3–5 letter word in **ENABLE** (Enhanced North
American Benchmark Lexicon, version 2, by Alan Beale and M. Cooke), lowercase
a–z, one per line. ENABLE is in the **public domain**. Copied from
<https://github.com/dolph/dictionary/blob/master/enable1.txt> on 2026-10-25.

It is the raw material for Joyscroll's word bank: `joyscroll_words_seed.py`
has a model sort each word into positive / wholesome / excluded once, and the
crossword fill (`joyscroll_crossword.py`) only ever uses the first two. It is
also the dictionary every word a model proposes is checked against, so a made-up
word never reaches a grid or a Joyword answer.

`enable-6.txt` — every 6-letter word of the same list (15,232), copied on
2026-12-25. Hard Joywords are checked against it. It is a separate file on
purpose: these words are never sorted by the seed and never go into a crossword.

`common-3-5.txt` (2,566 words) and `familiar-3-5.txt` (5,801, which include the
first) — the ENABLE words above that are also in **SCOWL**'s frequency levels 10–20
and 10–35, English and American spellings, from the Debian package
`scowl` 2020.12.07 on 2026-12-26. A hard Crossjoy is built from the common words,
then the familiar ones, so it never turns on a word like *gowan* or *maars*.
SCOWL's notice, which must stay with the lists:

> Copyright 2000-2011 by Kevin Atkinson. Permission to use, copy, modify,
> distribute and sell these word lists, the associated scripts, the output
> created from the scripts, and its documentation for any purpose is hereby
> granted without fee, provided that the above copyright notice appears in all
> copies and that both that copyright notice and this permission notice appear in
> supporting documentation. Kevin Atkinson makes no representations about the
> suitability of this array for any purpose. It is provided "as is" without
> express or implied warranty.
