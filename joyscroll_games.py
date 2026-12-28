"""Joyscroll's games, made from every story the scraper publishes.

For each story: one trivia question, one Joyword answer (a positive 5-letter
word about the story) and one Crossjoy mini crossword built around words from
the story. All three are tied to the story, so the app can always say "Read
the story".

Then, once every story has had its turn, a hard set for the same stories: a
finer trivia question, a 6-letter Joyword and a bigger, 7×7 Crossjoy (see THE HARD SET below).

Runs at the end of every scrape (scraper.py) and by hand:

    python joyscroll_games.py              # make what recent stories are missing
    python joyscroll_games.py --dry-run    # same, but print instead of posting
    python joyscroll_games.py --limit 3    # at most three stories

What it works from is the API's own list of recent stories still missing a
piece (trivia.php?action=pending), so a story that failed in one scrape is
tried again in the next, and a story that fails twice in a week is left alone.
The easy and the hard set are asked for, and their failures counted, apart.
Stories from paywalled sources are never on that list: a game should lead to a
story the player can actually read.

Per story, at most these model calls (MAX_CALLS_PER_RUN caps the run):
  1. writer   — the trivia question, three Joyword candidates, and a few short
                words from the story for the crossword, each with a clue
  2. checker  — a different model family answers the question blind and flags
                anything wrong with it, and sorts every proposed word into
                positive / wholesome / excluded
  3. clues    — upbeat clues for the bank words the grid was filled with
  4. solver   — the checker model sees each clue and its length only, and must
                produce the answer; a clue it can't solve is rewritten once (5,
                6) and then falls back to the word's definition

The article's text is fetched once and kept in memory only. It is never
written to the database, a log or a file: trivia and clues are written fresh,
in Rally's own words, and link back to the source.
"""

import json
import os
import random
import re
import sys
import time
import unicodedata

import requests

import joyscroll_crossword as crossword

# ═══════════════════════════════════════════════════════════════
# CONFIGURATION
# ═══════════════════════════════════════════════════════════════

OPENROUTER_API_KEY = os.environ.get('OPENROUTER_API_KEY')
# The same attribution scraper.py sends: https://openrouter.ai/docs/app-attribution
OPENROUTER_ATTRIBUTION = {
    'HTTP-Referer': 'https://rally.news',
    'X-OpenRouter-Title': 'Rally',
}

NEWS_API_URL = os.environ.get('NEWS_API_URL')
_api_base = NEWS_API_URL.rsplit('/', 1)[0] if NEWS_API_URL else None
WORDS_API_URL = f"{_api_base}/words.php" if _api_base else None
CROSSWORDS_API_URL = f"{_api_base}/crosswords.php" if _api_base else None
TRIVIA_API_URL = f"{_api_base}/trivia.php" if _api_base else None

# Each key writes its own tables and nothing else (see api/_joyscroll.php).
WORDS_API_KEY = os.environ.get('JOYSCROLL_WORDS_API_KEY')
TRIVIA_API_KEY = os.environ.get('JOYSCROLL_TRIVIA_API_KEY')

# Model names are settings, not code: change them in the repo's Actions
# variables. The checker must be a different model family from the writer, so
# the two don't share the same blind spots.
WRITER_MODEL = os.environ.get('TRIVIA_WRITER_MODEL') or 'openai/gpt-4o-mini'
CHECKER_MODEL = os.environ.get('TRIVIA_CHECKER_MODEL') or 'mistralai/mistral-small-3.2-24b-instruct'

MAX_CALLS_PER_RUN = int(os.environ.get('JOYSCROLL_MAX_CALLS') or 120)
TIME_BUDGET_S = int(os.environ.get('JOYSCROLL_TIME_BUDGET') or 15 * 60)

USER_AGENT = 'RallyNewsBot/1.0 (+https://rally.news; good-news aggregator)'
# The full article is the best ground for a question. Below this, the page
# probably was not the article (a paywall, a consent wall) and the question is
# written from the publisher's own summary and opening paragraph instead.
FULL_TEXT_MIN = 800
FALLBACK_TEXT_MIN = 200
TEXT_MAX = 12000

STORY_WORD_DAYS = 14

# At least one story in this many gets a hard game (Sam, 2026-12-26). A
# minimum, not a limit: every story is tried once.
HARD_AT_LEAST_ONE_IN = 4
HARD_TRIES = 3

THEMES = ['nature', 'food', 'feelings', 'people', 'places', 'home', 'animals', 'music', 'arts',
          'sport', 'science', 'weather', 'time', 'play', 'travel', 'work', 'everyday']

ENABLE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'words', 'enable-3-5.txt')
# The hard Joywords' list. Kept apart: these never go into a crossword.
ENABLE_6_PATH = os.path.join(os.path.dirname(ENABLE_PATH), 'enable-6.txt')
# What hard grids are built from: common words first, then familiar ones.
COMMON_PATH = os.path.join(os.path.dirname(ENABLE_PATH), 'common-3-5.txt')
FAMILIAR_PATH = os.path.join(os.path.dirname(ENABLE_PATH), 'familiar-3-5.txt')


def load_dictionary(path=ENABLE_PATH):
    with open(path) as f:
        return {w.strip() for w in f if w.strip()}


# ═══════════════════════════════════════════════════════════════
# MODEL CALLS
# ═══════════════════════════════════════════════════════════════

class Budget:
    """Counts model calls and the clock, so a run can never run away."""

    def __init__(self, max_calls=MAX_CALLS_PER_RUN, seconds=TIME_BUDGET_S):
        self.max_calls = max_calls
        self.calls = 0
        self.deadline = time.time() + seconds
        # What OpenRouter says the calls cost, in US dollars — the real figure
        # for the log's summary line, not an estimate.
        self.cost = 0.0
        # Models that failed at the provider (an error status, a timeout) this
        # run. That is an outage, not a verdict on the story, so the run stops
        # without recording a reject and the stories wait for the next scrape.
        self.down = set()

    def can_call(self, n=1):
        return self.calls + n <= self.max_calls and time.time() < self.deadline

    def spend(self):
        self.calls += 1


def parse_json_reply(text):
    """The JSON object in a model's reply, tolerating code fences and chatter
    around it. None when there isn't one."""
    if not text:
        return None
    text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text.strip())
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else None
    except ValueError:
        pass
    start, end = text.find('{'), text.rfind('}')
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
        return value if isinstance(value, dict) else None
    except ValueError:
        return None


def call_json(model, prompt, budget, max_tokens=900, timeout=45):
    """One model call that must answer with a JSON object."""
    if not OPENROUTER_API_KEY or not budget.can_call() or model in budget.down:
        return None
    budget.spend()
    try:
        resp = requests.post(
            'https://openrouter.ai/api/v1/chat/completions',
            headers={
                'Authorization': f'Bearer {OPENROUTER_API_KEY}',
                'Content-Type': 'application/json',
                **OPENROUTER_ATTRIBUTION,
            },
            json={
                'model': model,
                'messages': [{'role': 'user', 'content': prompt}],
                'max_tokens': max_tokens,
                'temperature': 0.4,
                'response_format': {'type': 'json_object'},
                # Ask OpenRouter to report each call's cost, so a run can say
                # what it spent.
                'usage': {'include': True},
            },
            timeout=timeout,
        )
        if resp.status_code != 200:
            print(f"      ✗ {model}: {resp.status_code} {resp.text[:160]}")
            budget.down.add(model)
            return None
        data = resp.json()
        try:
            budget.cost += float((data.get('usage') or {}).get('cost') or 0)
        except (TypeError, ValueError):
            pass
        return parse_json_reply(data['choices'][0]['message']['content'])
    except Exception as e:
        print(f"      ✗ {model}: {type(e).__name__}: {e}")
        budget.down.add(model)
        return None


def outage(budget):
    """True (and says so) when a model failed at the provider this run."""
    if budget.down:
        print(f"      … {', '.join(sorted(budget.down))} unavailable — stopping; "
              f"these stories are retried next scrape")
        return True
    return False


# ═══════════════════════════════════════════════════════════════
# THE ARTICLE TEXT (in memory only)
# ═══════════════════════════════════════════════════════════════

def fetch_article_text(url):
    """The article's main text, fetched once, or '' when it can't be had.
    Never stored anywhere — the caller keeps it in memory for one story."""
    try:
        resp = requests.get(url, timeout=15, headers={'User-Agent': USER_AGENT})
        if not resp.ok or 'html' not in resp.headers.get('Content-Type', 'text/html'):
            return ''
        page = resp.text
    except Exception:
        return ''
    try:
        import trafilatura  # optional: better main-text extraction
        text = trafilatura.extract(page, include_comments=False, include_tables=False) or ''
    except Exception:
        text = ''
    if not text:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(page, 'html.parser')
        for tag in soup(['script', 'style', 'nav', 'header', 'footer', 'aside', 'form']):
            tag.decompose()
        paragraphs = [p.get_text(' ', strip=True) for p in soup.find_all('p')]
        text = '\n'.join(p for p in paragraphs if len(p) > 40)
    return re.sub(r'[ \t]+', ' ', text).strip()[:TEXT_MAX]


def story_text(article, fetch=fetch_article_text):
    """(text, origin) to write the question from: the full article when it can
    be read, otherwise the publisher's summary and opening paragraph the
    scraper already holds. ('', reason) when there is too little of either."""
    full = fetch(article.get('url', ''))
    if len(full) >= FULL_TEXT_MIN:
        return full, 'article'
    parts = [article.get('title', ''), article.get('summary', ''), article.get('content', '')]
    fallback = '\n'.join(p.strip() for p in parts if p and p.strip())
    if len(fallback) >= FALLBACK_TEXT_MIN:
        return fallback, 'summary'
    return '', f"article text {len(full)} chars, summary {len(fallback)} chars"


def normalise(text):
    """For the quote check: quotes, dashes and whitespace made uniform, case folded."""
    text = unicodedata.normalize('NFKC', text or '')
    text = re.sub(r'[‘’‚′`]', "'", text)
    text = re.sub(r'[“”„″]', '"', text)
    text = re.sub(r'[‐-―−]', '-', text)
    return re.sub(r'\s+', ' ', text).strip().lower()


def quote_found(support, text):
    """True when the writer's supporting sentence really is in the text. A
    trailing full stop is forgiven, since models add or drop one."""
    s = normalise(support).rstrip('.')
    return len(s) >= 20 and s in normalise(text)


# ═══════════════════════════════════════════════════════════════
# PROMPTS
# ═══════════════════════════════════════════════════════════════

def writer_prompt(article, text, needs):
    want = []
    if needs.get('trivia'):
        want.append('"trivia": {"kind": "choice", "question": "...", "options": ["...", "...", "...", "..."], '
                    '"answer_index": <0-3>, "explanation": "<one line>", '
                    '"support": "<one exact sentence copied from the article that proves the answer>"}')
    if needs.get('word'):
        want.append('"joyword": [{"word": "<five letters>", "definition": "<one line, without the word>", '
                    f'"theme": "<one of {", ".join(THEMES)}>", "clue": "<crossword clue pointing at this story>"}}, '
                    '... three candidates, best first]')
    if needs.get('crossword'):
        want.append('"story_words": [{"word": "<3 to 5 letters>", "definition": "<one line, without the word>", '
                    '"clue": "<crossword clue pointing at this story>"}, ... four to six]')
    return f"""You make games for Joyscroll, a good-news app from Rally. Every game links back to the story it came from, so it should make people curious about the good news without needing them to have read it.

Story headline: {article.get('title', '')}
Publisher: {article.get('source', '')}

Article text:
\"\"\"
{text}
\"\"\"

Reply with one JSON object with these keys:
{{{', '.join(want)}}}

Rules for the trivia question:
- About the good news in this story, written fresh in plain words. Never copy a sentence of the article into the question, options or explanation.
- Fair to someone who has not read the story yet, gettable by someone who has. One option clearly right, the others plausible but wrong.
- No time-relative words (this year, currently, recently, now). No fear, blame or negative framing.
- Not answerable from general knowledge alone.
- "support" is the exception: it must be one sentence copied exactly from the article text.

Rules for words:
- Real, common English words, lowercase letters only, no names, no abbreviations.
- Positive or pleasant, and tied to what happened in the story (bloom, cheer, share, heal, plant, glow…). Nothing sad, violent, crude, medical or political.
- Clues: upbeat, under 12 words, point at the story in your own words ("What the town's new orchard did in spring"), never quote the article, never contain the answer.
"""


def checker_prompt(article, text, trivia, words):
    parts = []
    if trivia:
        opts = trivia['options']
        lines = '\n'.join(f'{i}: {o}' for i, o in enumerate(opts))
        parts.append(f"""TRIVIA — answer it from the article, then judge it:
Question: {trivia['question']}
Options:
{lines}
Return "trivia": {{"answer_index": <your answer>, "answer_stated_in_text": true/false, "exactly_one_defensible": true/false, "time_relative_wording": true/false, "negative_or_fearful": true/false, "answerable_from_general_knowledge": true/false, "reason": "<one line>"}}""")
    if words:
        parts.append(f"""WORDS — sort each into exactly one tier:
"positive" = clearly uplifting; "wholesome" = a pleasant or neutral everyday word; "excluded" = negative, sad, violent, crude, medical, political, a slur, a name, or a word most people wouldn't know.
Words: {', '.join(words)}
Return "words": {{"<word>": "<tier>", ...}}""")
    return f"""You check games for a good-news app. Be strict.

Story headline: {article.get('title', '')}

Article text:
\"\"\"
{text}
\"\"\"

{chr(10).join(parts)}

Reply with one JSON object containing the keys asked for."""


def clue_prompt(items, story_title):
    lines = '\n'.join(f'- {w} ({len(w)} letters){": " + d if d else ""}' for w, d in items)
    return f"""Write a short, upbeat crossword clue for each word below, for a mini crossword about the good-news story "{story_title}". Dictionary-style clues are fine; under 12 words; never contain the word itself or a form of it.

{lines}

Reply with one JSON object: {{"clues": {{"<word>": "<clue>", ...}}}}"""


def solver_prompt(clues):
    lines = '\n'.join(f'{i}. {c} ({n} letters)' for i, (c, n) in enumerate(clues, 1))
    return f"""Solve these crossword clues. Each answer is one common English word of the length shown.

{lines}

Reply with one JSON object: {{"answers": ["<answer 1>", "<answer 2>", ...]}} in the same order, lowercase."""


# ═══════════════════════════════════════════════════════════════
# CHECKS (pure)
# ═══════════════════════════════════════════════════════════════

def clean_trivia(raw):
    """The writer's trivia — always four options — shaped and validated, or (None, reason)."""
    if not isinstance(raw, dict):
        return None, 'no trivia in the reply'
    q = str(raw.get('question') or '').strip()
    expl = str(raw.get('explanation') or '').strip()
    support = str(raw.get('support') or '').strip()
    options = [str(o).strip() for o in (raw.get('options') or [])]
    if len(options) != 4 or any(not o for o in options) or len({o.lower() for o in options}) != 4:
        return None, 'needs four different options'
    try:
        answer = int(raw.get('answer_index'))
    except (TypeError, ValueError):
        return None, 'no answer index'
    if not 0 <= answer < len(options):
        return None, 'answer index out of range'
    if not q or not expl or len(q) > 300 or len(expl) > 300:
        return None, 'question or explanation missing or too long'
    if re.search(r'\b(this year|currently|recently|right now|nowadays)\b', q, re.I):
        return None, 'time-relative wording'
    return {'kind': 'choice', 'question': q, 'options': options, 'answer_index': answer,
            'explanation': expl, 'support': support}, ''


def judge_trivia(trivia, verdict):
    """'' when the checker agrees and every flag is clean, else the reason."""
    if not isinstance(verdict, dict):
        return 'checker gave no verdict'
    try:
        their = int(verdict.get('answer_index'))
    except (TypeError, ValueError):
        return 'checker gave no answer'
    if their != trivia['answer_index']:
        return f"checker answered {their}, writer {trivia['answer_index']}: {verdict.get('reason', '')}"[:300]
    must_true = ['answer_stated_in_text', 'exactly_one_defensible']
    must_false = ['time_relative_wording', 'negative_or_fearful', 'answerable_from_general_knowledge']
    for k in must_true:
        if verdict.get(k) is not True:
            return f"{k} is not true: {verdict.get('reason', '')}"[:300]
    for k in must_false:
        if verdict.get(k) is not False:
            return f"{k} is not false: {verdict.get('reason', '')}"[:300]
    return ''


def word_ok(word, dictionary, length=None):
    w = (word or '').strip().lower()
    return bool(re.fullmatch(r'[a-z]+', w)) and w in dictionary and (length is None or len(w) == length)


def clue_ok(clue, word):
    """A clue that doesn't give the answer away and isn't overlong."""
    c = clue.strip() if isinstance(clue, str) else ''
    if not c or len(c.split()) > 14 or len(c) > 120:
        return False
    stem = word[:4] if len(word) > 4 else word
    return stem.lower() not in c.lower()


def pick_joyword(candidates, known, tiers, dictionary, length=5):
    """The first candidate that is a real word of this length, not excluded, and not
    already some other story's word. Returns (entry, tier) or (None, reason)."""
    for c in candidates or []:
        if not isinstance(c, dict):
            continue
        w = str(c.get('word') or '').strip().lower()
        if not word_ok(w, dictionary, length):
            continue
        k = known.get(w)
        if k:
            if k['tier'] == 'excluded' or k['status'] != 'live' or k.get('article_id'):
                continue
            tier = k['tier']
        else:
            tier = tiers.get(w)
            if tier not in ('positive', 'wholesome'):
                continue
        return {**c, 'word': w}, tier
    return None, f'no usable {length}-letter candidate (all unknown, excluded or already used)'


# ═══════════════════════════════════════════════════════════════
# API
# ═══════════════════════════════════════════════════════════════

def api(url, key, payload, dry_run=False):
    if dry_run and payload.get('action') not in ('pending', 'known'):
        print(f"      (dry run) {payload.get('action')} → {url.rsplit('/', 1)[-1]}: "
              f"{json.dumps({k: v for k, v in payload.items() if k != 'action'})[:300]}")
        return {'success': True}
    try:
        resp = requests.post(url, json=payload, headers={'X-Api-Key': key}, timeout=60)
        data = resp.json() if resp.content else {}
        if not resp.ok:
            print(f"      ✗ {url.rsplit('/', 1)[-1]} {payload.get('action')}: {resp.status_code} {data.get('error', '')}")
        return data if resp.ok else None
    except Exception as e:
        print(f"      ✗ {url.rsplit('/', 1)[-1]} {payload.get('action')}: {type(e).__name__}: {e}")
        return None


def reject(article, stage, reason, model=None, dry_run=False, difficulty='easy'):
    print(f"      ✗ {stage}: {reason}")
    api(TRIVIA_API_URL, TRIVIA_API_KEY,
        {'action': 'reject', 'article_url': article['url'], 'stage': stage, 'reason': reason[:500], 'model': model,
         **({'difficulty': difficulty} if difficulty != 'easy' else {})},
        dry_run)


# ═══════════════════════════════════════════════════════════════
# ONE STORY
# ═══════════════════════════════════════════════════════════════

def clues_in(reply):
    """The {word: clue} in a model's reply; {} when it sent some other shape."""
    clues = (reply or {}).get('clues')
    return clues if isinstance(clues, dict) else {}


def solve_and_fix_clues(entries, clue_for, defs, budget, title):
    """Check every clue by having the checker solve it blind, from the clue and
    the answer's length alone. Clues it gets wrong are rewritten once and
    checked again; still wrong, the word's definition stands in. Returns
    {word: clue}, or None when a word is left with no usable clue."""
    words = [e['answer'] for e in entries]

    def unsolved(ws):
        if not ws:
            return set()
        reply = call_json(CHECKER_MODEL, solver_prompt([(clue_for[w], len(w)) for w in ws]), budget, 400)
        answers = (reply or {}).get('answers')
        if not isinstance(answers, list) or len(answers) != len(ws):
            return set(ws)
        return {w for w, a in zip(ws, answers) if str(a).strip().lower() != w}

    def use_definition(w):
        d = defs.get(w, '').strip().rstrip('.')
        if clue_ok(d, w):
            clue_for[w] = d
            return True
        return False

    for w in words:
        if not clue_ok(clue_for.get(w), w):
            use_definition(w)
    wrong = unsolved([w for w in words if w in clue_for]) | {w for w in words if w not in clue_for}
    if wrong:
        fixed = call_json(WRITER_MODEL, clue_prompt([(w, defs.get(w, '')) for w in sorted(wrong)], title)
                          + '\nThe previous clues could not be solved: make each one point at exactly that word.',
                          budget, 400)
        for w, c in clues_in(fixed).items():
            if w in wrong and clue_ok(c, w):
                clue_for[w] = c.strip()
        retry = [w for w in wrong if clue_ok(clue_for.get(w), w)]
        wrong = unsolved(retry) | (wrong - set(retry))
    for w in wrong:
        if not use_definition(w):
            return None
    return clue_for


# Words too plain to be what a story is about.
PLAIN_WORDS = set("""about above after again also amid among and any are back been being both but can came come could days did does
done down each else even ever every few first for four from gave get gets give goes going gone good got had has have her here
hers him his how into its just last less like long look lot made make makes many may men met more most much must near need
never new next nine not now off often old once one only onto other our out over own part per put said same saw say says see
seen set she should since six some soon still such take taken ten than that the their them then there these they thing this
those three time times told too took two under until upon use used very was way week well went were what when where which
while who whom whose why will with would year years yet you your""".split())


def rescue_crossword(article, text, known, recent, rng):
    """A Crossjoy that needs no model, for a story left without any game: a grid
    around a word from the story itself, filled only with bank words whose
    definition can stand as their clue. Returns (grid, {word: clue}, story
    words), or None when no word of the story fits."""
    clue_for = {}
    for w, k in known.items():
        clue = str(k.get('definition') or '').strip().rstrip('.')
        if k.get('status') == 'live' and k.get('tier') in ('positive', 'wholesome') \
                and crossword.MIN_ENTRY <= len(w) <= crossword.MAX_ENTRY and clue_ok(clue, w):
            clue_for[w] = clue
    body = re.findall(r"(?<![\w'’-])[a-z]{3,5}(?![\w'’-])", '\n'.join([text, article.get('summary') or '']))
    title = re.findall(r"(?<![\w'’-])[a-z]{3,5}(?![\w'’-])", (article.get('title') or '').lower())
    usable = lambda words: [w for w in dict.fromkeys(words) if w in clue_for and w not in PLAIN_WORDS]
    often = sorted(usable(body), key=lambda w: -body.count(w))[:20]
    # Headline words the article also uses in lower case come first: those are
    # words, not names. Then the article's own, then the rest of the headline.
    # The search gives up on an unlucky order, so each is given a few.
    for seeds in ([w for w in usable(title) if w in body], often, usable(title)):
        for _ in range(4 if seeds else 0):
            grid = crossword.build_grid(list(clue_for), seeds, recent, rng)
            if grid:
                return grid, clue_for, set(seeds)
    return None


# The most calls one story's easy set makes: writer, checker, clues, solver,
# rewrite, solver.
EASY_CALLS = 6


def make_games(article, ctx, budget, rng, dry_run=False, fetch=fetch_article_text):
    """Trivia, Joyword answer and crossword for one story — whichever it still needs."""
    needs = article.get('needs') or {'trivia': True, 'word': True, 'crossword': True}
    print(f"\n  ▸ {article.get('title', '')[:70]}  (needs {', '.join(k for k, v in needs.items() if v and not k.startswith('hard_'))})")
    if not budget.can_call(EASY_CALLS):
        print('      … model-call budget or time used up for this run')
        return False
    # Whether the story has any game yet: every story should end up with one.
    article['has_game'] = not all(needs.get(k) for k in ('trivia', 'word', 'crossword'))

    def rescued():
        """The model-free Crossjoy, only for a story that would have nothing."""
        if article['has_game']:
            return False
        found = rescue_crossword(article, text, ctx['known'], ctx['recent'], rng)
        if not found:
            return False
        grid, clue_for, mine = found
        clues = [{'num': e['num'], 'dir': e['dir'], 'row': e['row'], 'col': e['col'], 'clue': clue_for[e['answer']],
                  **({'article_url': article['url']} if e['answer'] in mine else {})}
                 for e in crossword.number_entries(grid)]
        if api(CROSSWORDS_API_URL, WORDS_API_KEY, {'action': 'add', 'article_url': article['url'],
                                                  'size': len(grid), 'grid': grid, 'clues': clues}, dry_run):
            article['has_game'] = True
            print(f"      ✓ crossword {len(grid)}×{len(grid)}, plain clues so the story has a game: {' / '.join(grid)}")
        return article['has_game']

    text, origin = story_text(article, fetch)
    if not text:
        reject(article, 'fetch', origin, dry_run=dry_run)
        rescued()
        return True
    print(f"      text: {len(text)} chars from the {origin}")

    draft = call_json(WRITER_MODEL, writer_prompt(article, text, needs), budget, 1100)
    if outage(budget):
        return False
    if not draft:
        reject(article, 'writer', 'writer gave no usable reply', WRITER_MODEL, dry_run)
        rescued()
        return True

    trivia, why = (None, '')
    if needs.get('trivia'):
        trivia, why = clean_trivia(draft.get('trivia'))
        if trivia and not quote_found(trivia['support'], text):
            trivia, why = None, 'supporting sentence is not in the article'
            reject(article, 'quote', why, WRITER_MODEL, dry_run)
        elif not trivia:
            reject(article, 'writer', why, WRITER_MODEL, dry_run)

    dictionary = ctx['dictionary']
    known = ctx['known']
    candidates = [c for c in (draft.get('joyword') or []) if isinstance(c, dict)] if needs.get('word') else []
    story_words = [c for c in (draft.get('story_words') or []) if isinstance(c, dict)] if needs.get('crossword') else []
    proposed = sorted({str(c.get('word') or '').strip().lower() for c in candidates + story_words}
                      - set(known))
    proposed = [w for w in proposed if word_ok(w, dictionary)]

    verdict = call_json(CHECKER_MODEL, checker_prompt(article, text, trivia, proposed), budget, 700) \
        if (trivia or proposed) else {}
    if outage(budget):
        return False
    if verdict is None:
        verdict = {}
    tiers = {w: t for w, t in (verdict.get('words') or {}).items()
             if isinstance(w, str) and t in ('positive', 'wholesome', 'excluded')}

    # ── Trivia ──
    if trivia:
        problem = judge_trivia(trivia, verdict.get('trivia'))
        if problem:
            reject(article, 'checker', problem, CHECKER_MODEL, dry_run)
        else:
            sent = api(TRIVIA_API_URL, TRIVIA_API_KEY, {
                'action': 'add', 'article_url': article['url'], 'kind': trivia['kind'],
                'question': trivia['question'], 'options': trivia['options'],
                'answer_index': trivia['answer_index'], 'explanation': trivia['explanation'],
                'writer_model': WRITER_MODEL, 'checker_model': CHECKER_MODEL,
            }, dry_run)
            article['has_game'] = article['has_game'] or bool(sent)
            article['easy_question'] = trivia['question']  # the hard one asks something else
            print(f"      ✓ trivia ({trivia['kind']}): {trivia['question'][:70]}")

    # Every newly judged word goes into the bank — excluded ones too, so they
    # are never proposed again. Only the Joyword answer is linked to the story.
    joyword, tier_or_why = pick_joyword(candidates, known, tiers, dictionary) if needs.get('word') else (None, '')
    defs = {}
    for c in candidates + story_words:
        w = str(c.get('word') or '').strip().lower()
        if w and c.get('definition'):
            defs.setdefault(w, str(c['definition']).strip())
    for w, k in known.items():
        if k.get('definition'):
            defs.setdefault(w, k['definition'])
    themes = {str(c.get('word') or '').strip().lower(): c.get('theme') for c in candidates}
    new_words = [{'word': w, 'tier': t, 'theme': themes.get(w) if themes.get(w) in THEMES else None,
                  'definition': defs.get(w), 'added_by': 'job'}
                 for w, t in tiers.items() if w in proposed and (not joyword or w != joyword['word'])]
    if joyword:
        new_words.append({'word': joyword['word'], 'tier': tier_or_why,
                          'theme': joyword.get('theme') if joyword.get('theme') in THEMES else None,
                          'definition': joyword.get('definition'), 'article_url': article['url'], 'added_by': 'job'})
    if new_words:
        sent = api(WORDS_API_URL, WORDS_API_KEY, {'action': 'add', 'words': new_words}, dry_run)
        article['has_game'] = article['has_game'] or bool(sent and joyword)
        for nw in new_words:
            known[nw['word']] = {'tier': nw['tier'], 'status': 'hidden' if nw['tier'] == 'excluded' else 'live',
                                 'definition': nw.get('definition'), 'article_id': None,
                                 'created_at': None, 'theme': nw.get('theme')}
        if joyword:
            known[joyword['word']]['article_id'] = article.get('id') or -1
    if needs.get('word'):
        if joyword:
            print(f"      ✓ Joyword: {joyword['word'].upper()}")
        else:
            reject(article, 'word', tier_or_why, WRITER_MODEL, dry_run)

    # ── Crossword ──
    if needs.get('crossword'):
        live = lambda w: known.get(w, {}).get('status') == 'live' and known[w].get('tier') in ('positive', 'wholesome')
        story_clues = {}
        for c in ([joyword] if joyword else []) + story_words + candidates:
            w = str((c or {}).get('word') or '').strip().lower()
            if w and live(w) and 3 <= len(w) <= 5 and clue_ok(c.get('clue'), w):
                story_clues.setdefault(w, c['clue'].strip())
        bank = [w for w in known if live(w) and 3 <= len(w) <= 5]
        grid = crossword.build_grid(bank, list(story_clues), ctx['recent'], rng) if story_clues else None
        if not grid:
            if not rescued():
                reject(article, 'crossword', 'no story word could be built into a grid' if story_clues
                       else 'no usable story words', dry_run=dry_run)
            return True
        entries = crossword.number_entries(grid)
        clue_for = {e['answer']: story_clues[e['answer']] for e in entries if e['answer'] in story_clues}
        others = [e['answer'] for e in entries if e['answer'] not in clue_for]
        if others:
            reply = call_json(WRITER_MODEL, clue_prompt([(w, defs.get(w, '')) for w in others],
                                                        article.get('title', '')), budget, 500)
            for w, c in clues_in(reply).items():
                if w in others and clue_ok(c, w):
                    clue_for[w] = c.strip()
        checked = solve_and_fix_clues(entries, clue_for, defs, budget, article.get('title', ''))
        if outage(budget):
            return False
        if not checked:
            if rescued():
                return True
            if time.time() >= budget.deadline:
                print('      … out of time — this story is tried again next scrape')
                return False
            reject(article, 'crossword', 'some entries have no solvable clue', CHECKER_MODEL, dry_run)
            return True
        clues = [{'num': e['num'], 'dir': e['dir'], 'row': e['row'], 'col': e['col'], 'clue': checked[e['answer']],
                  **({'article_url': article['url']} if e['answer'] in story_clues else {})}
                 for e in entries]
        if api(CROSSWORDS_API_URL, WORDS_API_KEY, {'action': 'add', 'article_url': article['url'],
                                                  'size': len(grid), 'grid': grid, 'clues': clues}, dry_run):
            article['has_game'] = True
        print(f"      ✓ crossword {len(grid)}×{len(grid)}: {' / '.join(grid)}")
    return True


# ═══════════════════════════════════════════════════════════════
# THE HARD SET
# ═══════════════════════════════════════════════════════════════
# A second, harder game of each kind for the same story: trivia on a finer
# detail, a 6-letter Joyword, a 7×7 Crossjoy (its size is what makes it hard; the
# clues are as clear as an easy one's — Sam, 2026-12-26). Made after
# every easy game of the run, so the easy ones always have first call on the
# budget. The content rules are the same.

HARD_LENGTH = 6
# The most calls one story's hard set usually makes: writer, checker (asked again
# when it gives no verdict on the trivia), headline test, a second question's
# check and headline test, clues, solver, rewrite, solver. A grid with a word nobody can solve is refilled without it, up to
# HARD_GRIDS grids in all and four more calls each time.
HARD_CALLS = 10
HARD_GRIDS = 3

TIME_RELATIVE = re.compile(r'\b(this (?:year|month|week|season|christmas|easter|holiday|spring|summer|autumn|fall|winter)|last (?:year|month|week)|next (?:year|month|week)|'
                           r'currently|recently|right now|nowadays|today|yesterday|tomorrow)\b', re.I)

# What the checker may find wrong with a hard question. It names the ones that
# apply: a page of true/false flags, some good when true and some when false,
# is easy for a small model to fill in backwards.
TRIVIA_PROBLEMS = {
    'negative': 'the question, an option or the explanation is negative, fearful, blaming or sad',
    'general_knowledge': 'most adults would know the answer without the article',
    'trick': 'it turns on wording or a technicality instead of something the story says',
    'gives_away': 'the question or the shape of the options gives the answer away',
}


# Six-letter words with nothing in them to guess at: never a hard Joyword.
PLAIN_SIX = set("""across action actual afford almost always amount annual anyone appear around attend became become
before behind better beyond bottom called cannot caused coming common decide during either enough entire except expect
facing figure former having inside itself latest likely listed longer mainly making matter method mostly moving nearly
number obtain office others partly people period person placed policy rather reason recent remain report result second
seemed should showed simply single system taking though toward trying unless update useful using versus wanted within
""".split())


# In the bank, but not for a hard grid in a good-news app for all ages.
NOT_IN_GRIDS = set('ale ales bar bars beer beers bong booze bra bras drunk gin gins keg kegs lager pub pubs rum rums tipsy vodka wine '
                   'wines'.split())


def hard_pools(live_words):
    """The live words a hard grid may use, best pool first: common words, then
    familiar ones. A rarer word nobody could solve would only sink the grid."""
    allowed = set(live_words) - NOT_IN_GRIDS
    return [allowed & load_dictionary(COMMON_PATH), allowed & load_dictionary(FAMILIAR_PATH)]


def inflected(word):
    """True for a plural, -ed, -ing or -ly form of a shorter word (hippos, guided,
    freely): a duller answer than the word itself."""
    small = load_small_words()
    for ending in ('s', 'es', 'ed', 'd', 'ing', 'ly'):
        if word.endswith(ending) and not word.endswith('ss') and (
                word[:-len(ending)] in small or ending == 'ing' and word[:-3] + 'e' in small):
            return True
    return False


_small_words = None


def load_small_words():
    global _small_words
    if _small_words is None:
        _small_words = load_dictionary()
    return _small_words


def by_character(candidates, tiers, known):
    """Joyword candidates with the most to them first: uplifting words before
    merely pleasant ones, whole words before inflected ones, and otherwise in the
    writer's order. Plain ones are dropped."""
    tier = lambda w: known.get(w, {}).get('tier') or tiers.get(w)
    return sorted((c for c in candidates if c['word'] not in PLAIN_SIX),
                  key=lambda c: (tier(c['word']) != 'positive', inflected(c['word'])))


def told_by_headline(answer, title):
    """True when most of the answer's own words are in the headline, which the
    player can see: "pygmy hippo" under "Rare pygmy hippo born at zoo"."""
    words = lambda t: {w[:5] for w in re.findall(r'[a-z0-9]+', normalise(t))
                       if w not in PLAIN_WORDS and (len(w) > 2 or w.isdigit())}
    mine = words(answer)
    return bool(mine) and len(mine & words(title)) / len(mine) >= 0.6


def headline_prompt(title, trivia):
    lines = '\n'.join(f'{i}: {o}' for i, o in enumerate(trivia['options']))
    return f"""You have seen only this news headline, not the article: "{title}"

Question: {trivia['question']}
{lines}

Which option is right? Say whether the headline or common knowledge really tells you ("sure") or you are guessing ("guess").
Reply with one JSON object: {{"answer_index": <0-3>, "confidence": "sure" or "guess"}}"""


def too_easy(trivia, title, budget):
    """True when the checker, shown the headline alone, is sure of the right answer."""
    reply = call_json(CHECKER_MODEL, headline_prompt(title, trivia), budget, 100) or {}
    return str(reply.get('answer_index')) == str(trivia['answer_index']) \
        and str(reply.get('confidence')).strip().lower() == 'sure'


def story_six_letter_words(text, dictionary, known, limit=30):
    """Six-letter words the article itself uses that no story has yet, most
    used first: real words of the right length for the writer to choose from."""
    counts = {}
    for w in re.findall(r"(?<![\w'’-])[a-z]{6}(?![\w'’-])", text):
        k = known.get(w)
        if w in dictionary and w not in PLAIN_SIX and not (k and (k['tier'] == 'excluded' or k['status'] != 'live' or k.get('article_id'))):
            counts[w] = counts.get(w, 0) + 1
    return sorted(counts, key=lambda w: -counts[w])[:limit]


def hard_writer_prompt(article, text, needs, easy_question='', word_ideas=()):
    want, rules = [], []
    if needs.get('trivia'):
        want.append('"trivia": [{"question": "...", "options": ["...", "...", "...", "..."], '
                    '"answer_index": <0-3>, "explanation": "<one line>", '
                    '"support": "<one exact sentence copied from the article that proves the answer>"}, '
                    '... three questions about three different details, best first]')
        rules.append(f"""Rules for the trivia questions:
- HARD: ask about a finer detail from deep in the article (a number, a place, a method, who did what, what came first). The headline is shown with the question, so nothing in the headline may be the answer, and no one should be able to work the answer out from it.{f'''
- Players may already have had this easier question, so ask about something else: "{easy_question}"''' if easy_question else ''}
- Exactly one option is right, and the article says so outright. The three wrong options are close: the same kind of thing, the same length and tone, each one tempting, each one clearly wrong. No wrong option may overlap with the right one or be partly true: if the answer is "Christmas gifts", then "toys" is not a wrong option. Never "all of them" or "none of them".
- At most one of the three questions may have a number for its answer; ask who, where, what or how instead. Ask about what happened, never about the article itself ("mentioned", "according to the story").
- Not answerable from general knowledge. No tricks of wording.
- Written fresh in plain words. Never copy a sentence of the article into the question, options or explanation.
- No time-relative words (this year, this Christmas, currently, recently, today). No fear, blame or negative framing.
- "support" is the exception: it must be one sentence copied exactly from the article text.""")
    if needs.get('word'):
        want.append('"joyword": [{"word": "<six letters>", "definition": "<one line, without the word>", '
                    f'"theme": "<one of {", ".join(THEMES)}>"}}, ... eight candidates, best first]')
        rules.append(f"""Rules for "joyword":
- Exactly SIX letters, like garden, spring, bright or wonder. Count them.
- Tied to what happened in the story, and a word with some character: something you can picture or feel (meadow, candle, breeze, wonder), not a plain working word (attend, during, people).
- Whole words, not plurals or -ed, -ing or -ly forms.{f'''
- Six-letter words from the article, to use where they are pleasant: {", ".join(word_ideas)}. Add your own.''' if word_ideas else ''}""")
    if needs.get('crossword'):
        want.append('"story_words": [{"word": "<3 to 5 letters>", "definition": "<one line, without the word>", '
                    '"clue": "<crossword clue pointing at this story>"}, ... six to eight]')
        rules.append(f"""Rules for "story_words":
- 3, 4 or 5 letters, never longer. Tied to what happened in the story.
- Clues: under 12 words, never contain the answer, never quote the article. {CLEAR}""")
    return f"""You make the HARD games for Joyscroll, a good-news app from Rally. Every game links back to the story it came from, so it should make people curious about the good news.

Story headline: {article.get('title', '')}
Publisher: {article.get('source', '')}

Article text:
\"\"\"
{text}
\"\"\"

Reply with one JSON object with these keys:
{{{', '.join(want)}}}

{chr(10).join(rules)}

Every word you propose: a real, common English word, lowercase letters only, no names, no abbreviations; positive or pleasant, nothing sad, violent, crude, medical or political.
"""


CLEAR = ("Clear, upbeat and fair: someone who sees only the clue and the number of letters should land on exactly this "
         "word. Suitable for all ages: nothing suggestive, medical or sad.")


def hard_clue_prompt(items, story_title):
    lines = '\n'.join(f'- {w} ({len(w)} letters){": " + d if d else ""}' for w, d in items)
    return f"""Write a crossword clue for each word below, for a big crossword about the good-news story "{story_title}". Dictionary-style clues are fine. {CLEAR} Under 12 words; never contain the word itself or a form of it.

{lines}

Reply with one JSON object: {{"clues": {{"<word>": "<clue>", ...}}}}"""


def reclue_prompt(items):
    lines = '\n'.join(f'- {w} ({len(w)} letters){": " + d if d else ""}' for w, d in items)
    return f"""These crossword answers had clues nobody could solve. For each word write two new, different clues that point at exactly that word and no other of its length. {CLEAR} Under 12 words; never contain the word itself or a form of it.

{lines}

Reply with one JSON object: {{"clues": {{"<word>": ["<clue>", "<another clue>"], ...}}}}"""


def hard_solver_prompt(clues):
    lines = '\n'.join(f'{i}. {c} ({n} letters)' for i, (c, n) in enumerate(clues, 1))
    return f"""Solve these crossword clues. Each answer is one common English word of exactly the length shown.

{lines}

Reply with one JSON object: {{"answers": {{"1": "<answer>", "2": "<answer>", ...}}}}, lowercase, one for every number."""


def hard_checker_prompt(article, text, trivia, words):
    parts = []
    if trivia:
        lines = '\n'.join(f'{i}: {o}' for i, o in enumerate(trivia['options']))
        problems = '\n'.join(f'  "{k}": {v}' for k, v in TRIVIA_PROBLEMS.items())
        parts.append(f"""TRIVIA — check this question against the article alone:
Question: {trivia['question']}
Options:
{lines}
Explanation shown afterwards: {trivia['explanation']}
Return "trivia": {{"options": [<for each option in order: "right", "arguable" or "wrong">], "stated": <true if the article states the answer outright, false if it has to be guessed or worked out>, "problems": [<the names that apply from the list below, or nothing>], "reason": "<one line>"}}
An option is "arguable" when a fair player could defend it: the article says it too, it overlaps with the right answer, or it is partly true.
Possible problems:
{problems}""")
    if words:
        parts.append(f"""WORDS — sort each into exactly one tier:
"positive" = clearly uplifting; "wholesome" = a pleasant or neutral everyday word; "excluded" = negative, sad, violent, crude, medical, political, a slur, a name, or a word most people wouldn't know.
Words: {', '.join(words)}
Return "words": {{"<word>": "<tier>", ...}}""")
    return f"""You check hard games for a good-news app. Be strict.

Story headline: {article.get('title', '')}

Article text:
\"\"\"
{text}
\"\"\"

{chr(10).join(parts)}

Reply with one JSON object containing the keys asked for."""


def hard_trivia_verdict(reply):
    """The checker's verdict on the trivia, wherever it put it, or None."""
    reply = reply or {}
    v = reply.get('trivia') if isinstance(reply.get('trivia'), dict) else reply
    return v if isinstance(v.get('options'), list) else None


def judge_hard_trivia(trivia, verdict):
    """'' when the article states the writer's answer, no other option could be
    called right and nothing else is wrong; else the reason."""
    if not verdict:
        return 'checker gave no verdict'
    reason = str(verdict.get('reason') or '')
    marks = [str(m).strip().lower() for m in verdict['options']]
    if len(marks) != len(trivia['options']):
        return 'checker did not judge every option'
    if marks != ['right' if i == trivia['answer_index'] else 'wrong' for i in range(len(marks))]:
        return f"not one clear answer ({', '.join(marks)}; writer's is {trivia['answer_index']}): {reason}"[:300]
    if verdict.get('stated') is not True:
        return f'the article does not state the answer: {reason}'[:300]
    problems = verdict.get('problems')
    if not isinstance(problems, list):
        return 'checker gave no list of problems'
    if problems:
        return f"{', '.join(str(p) for p in problems)}: {reason}"[:300]
    return ''


def clean_hard_trivia(raw, text, rng, title=''):
    """One of the writer's hard questions, checked and with its options shuffled (a
    writer favours some positions), or (None, stage, reason)."""
    trivia, why = clean_trivia(raw)
    if not trivia:
        return None, 'writer', why
    # The writer sometimes puts the headline, already shown above it, in front.
    headline = title.strip()
    if headline and trivia['question'].lower().startswith(headline.lower()):
        trivia['question'] = trivia['question'][len(headline):].lstrip(' .:–—-')
    if not trivia['question'].endswith('?'):
        return None, 'writer', 'not a question'
    if re.search(r'\b(mentioned|named|listed|described|quoted|(this|the) (article|story|report|text|piece))\b',
                 trivia['question'], re.I):
        return None, 'writer', 'asks about the article, not the news'
    if TIME_RELATIVE.search(' '.join([trivia['question'], trivia['explanation'], *trivia['options']])):
        return None, 'writer', 'time-relative wording'
    if any(re.match(r'(all|none|both|neither|any) of (them|these|the above)\b', o, re.I) for o in trivia['options']):
        return None, 'writer', 'an all-of-them or none-of-them option'
    if not quote_found(trivia['support'], text):
        return None, 'quote', 'supporting sentence is not in the article'
    if told_by_headline(trivia['options'][trivia['answer_index']], title):
        return None, 'writer', 'the headline gives the answer'
    right = trivia['options'][trivia['answer_index']]
    rng.shuffle(trivia['options'])
    trivia['answer_index'] = trivia['options'].index(right)
    return trivia, '', ''


def blind_solve(pairs, budget):
    """The checker solves (word, clue) pairs blind, from the clue and the
    answer's length alone. Returns the pairs it got right."""
    if not pairs:
        return set()
    reply = call_json(CHECKER_MODEL, hard_solver_prompt([(c, len(w)) for w, c in pairs]), budget, 900)
    answers = (reply or {}).get('answers')
    if isinstance(answers, list):
        answers = {str(i): a for i, a in enumerate(answers, 1)} if len(answers) == len(pairs) else {}
    if not isinstance(answers, dict):
        return set()
    return {(w, c) for i, (w, c) in enumerate(pairs, 1) if str(answers.get(str(i)) or '').strip().lower() == w}


def solved_clues(words, clue_for, defs, budget):
    """A clue for every word that the checker has solved blind: the first one,
    or a rewritten one, or the word's definition — whichever it solves first in
    that order. Unlike the easy set, nothing unsolved is ever used. Returns
    ({word: clue}, [words left without one])."""
    first = [(w, clue_for[w]) for w in words if clue_ok(clue_for.get(w), w)]
    out = dict(blind_solve(first, budget))
    left = [w for w in words if w not in out]
    if left and not budget.down:
        reply = call_json(WRITER_MODEL, reclue_prompt([(w, defs.get(w, '')) for w in left]), budget, 900)
        new = (reply or {}).get('clues')
        new = new if isinstance(new, dict) else {}
        pairs = []
        for w in left:
            options = new.get(w)
            options = options if isinstance(options, list) else [options]
            options = [o.strip() for o in options if isinstance(o, str)] + [defs.get(w, '').strip().rstrip('.')]
            pairs += [(w, o) for o in dict.fromkeys(options) if clue_ok(o, w)]
        # Out of order, so one word's clues don't sit together and hint at it.
        right = blind_solve(sorted(pairs, key=lambda p: p[1]), budget)
        for w, c in pairs:
            if (w, c) in right:
                out.setdefault(w, c)
    return out, [w for w in words if w not in out]


def easy_question(article):
    """The story's easy trivia question, so the hard one asks something else:
    from this run, or from the website. '' when there is none to be had."""
    if article.get('easy_question') or not _api_base or not article.get('id'):
        return article.get('easy_question') or ''
    try:
        resp = requests.get(f"{_api_base}/story.php", params={'id': article['id']}, timeout=20,
                            headers={'User-Agent': USER_AGENT})
        return str(resp.json().get('trivia_question') or '') if resp.ok else ''
    except Exception:
        return ''


def hard_needs(article):
    """Which hard games the API says this story lacks. None at all from an API
    that doesn't know about hard games."""
    needs = article.get('needs') or {}
    return {k: bool(needs.get(f'hard_{k}')) for k in ('trivia', 'word', 'crossword')}


def show(lines):
    """A finished hard game in full, for someone reading a dry run."""
    for line in lines:
        print(f"        │ {line}")


def make_hard_games(article, ctx, budget, rng, dry_run=False, fetch=fetch_article_text, again=False):
    """The hard trivia, Joyword and crossword for one story — whichever it still
    lacks. False when the run should stop.

    Whatever fails is recorded as one reject for the story, not one per game: a
    story is left alone after two, and one bad try shouldn't use both up. For
    the same reason nothing is recorded for a further try in the same run
    (`again`), which keeps the crossword clues already solved."""
    needs = hard_needs(article)
    print(f"\n  ▸ HARD{' AGAIN' if again else ''} {article.get('title', '')[:70]}  (needs {', '.join(k for k, v in needs.items() if v)})")
    if not budget.can_call(HARD_CALLS):
        print('      … model-call budget or time used up for this run')
        return False
    failed = []
    tally = ctx.setdefault('hard_tally', {})

    def result(game, problem=None, stage=None, model=None):
        made, tried = tally.get(game, (0, 0))
        tally[game] = (made + (problem is None), tried + 1)
        article['hard_made'] = article.get('hard_made', 0) + (problem is None)
        if problem is not None:
            failed.append((stage, problem, model))

    def finish():
        if failed and time.time() >= budget.deadline:
            print('      … out of time — this story is tried again next scrape')
            return False
        if failed and again:
            print('      ✗ ' + '; '.join(f'{s}: {p}' for s, p, _ in failed))
        elif failed:
            reject(article, failed[0][0], '; '.join(f'{s}: {p}' for s, p, _ in failed) if len(failed) > 1 else failed[0][1],
                   failed[0][2], dry_run, 'hard')
        return True

    text, origin = story_text(article, fetch)
    if not text:
        failed.append(('fetch', origin, None))
        return finish()
    print(f"      text: {len(text)} chars from the {origin}")
    if needs['trivia'] and origin != 'article':
        # A summary has no finer detail to ask about. Only counted against the
        # story when there is nothing else to make for it.
        print('      … too short for a hard question')
        needs['trivia'] = False
        if not any(needs.values()):
            failed.append(('fetch', 'only a summary to go on, too short for a hard question', None))
            return finish()

    known, dictionary, six = ctx['known'], ctx['dictionary'], ctx['hard_dictionary']
    ideas = story_six_letter_words(text, six, known) if needs['word'] else []
    draft = call_json(WRITER_MODEL, hard_writer_prompt(article, text, needs,
                                                       easy_question(article) if needs['trivia'] else '', ideas),
                      budget, 1800)
    if outage(budget):
        return False
    if not draft:
        failed.append(('writer', 'writer gave no usable reply', WRITER_MODEL))
        return finish()

    trivia, spare = None, []
    if needs['trivia']:
        # The writer's questions that hold up, any with a number for its answer last:
        # guessing among four numbers is the dullest kind.
        drafts = draft.get('trivia')
        stage, why = 'writer', 'no trivia in the reply'
        for raw in drafts if isinstance(drafts, list) else [drafts]:
            good, bad_stage, bad = clean_hard_trivia(raw, text, rng, article.get('title', ''))
            if good:
                spare.append(good)
            else:
                stage, why = bad_stage, bad
        spare.sort(key=lambda t: bool(re.search(r'\d', t['options'][t['answer_index']])))
        trivia = spare.pop(0) if spare else None
        if not trivia:
            result('trivia', why, stage, WRITER_MODEL)

    def listed(key):
        value = draft.get(key)
        return [{**c, 'word': str(c.get('word') or '').strip().lower()}
                for c in (value if isinstance(value, list) else []) if isinstance(c, dict)]
    candidates = [c for c in listed('joyword') if word_ok(c['word'], six, HARD_LENGTH)] if needs['word'] else []
    story_words = [c for c in listed('story_words') if word_ok(c['word'], dictionary)] if needs['crossword'] else []
    proposed = sorted({c['word'] for c in candidates + story_words} - set(known))

    reply = {}
    if trivia or proposed:
        reply = call_json(CHECKER_MODEL, hard_checker_prompt(article, text, trivia, proposed), budget, 1000) or {}
        if trivia and not hard_trivia_verdict(reply) and not budget.down:
            # No verdict is the checker's slip, not the question's fault.
            second = call_json(CHECKER_MODEL, hard_checker_prompt(article, text, trivia,
                                                                 [] if reply.get('words') else proposed), budget, 1000) or {}
            reply = {'words': reply.get('words') or second.get('words'), 'trivia': hard_trivia_verdict(second)}
    if outage(budget):
        return False
    tiers = reply.get('words') if isinstance(reply.get('words'), dict) else {}
    tiers = {w: t for w, t in tiers.items() if w in proposed and t in ('positive', 'wholesome', 'excluded')}

    # ── Trivia ──
    if trivia:
        verdict = hard_trivia_verdict(reply)
        while True:
            problem = judge_hard_trivia(trivia, verdict)
            if not problem and too_easy(trivia, article.get('title', ''), budget):
                problem = 'the headline alone gives the answer'
            if outage(budget):
                return False
            if not problem or not spare:
                break
            # One more of the writer's questions, then leave it.
            print(f"      hard trivia turned down: {trivia['question']} — {problem[:120]}")
            trivia, spare = spare[0], []
            verdict = hard_trivia_verdict(call_json(CHECKER_MODEL, hard_checker_prompt(article, text, trivia, []),
                                                    budget, 1000))
            if outage(budget):
                return False
        if problem:
            print(f"      hard trivia turned down: {trivia['question']} ({trivia['options'][trivia['answer_index']]})")
            result('trivia', problem, 'checker', CHECKER_MODEL)
        elif api(TRIVIA_API_URL, TRIVIA_API_KEY, {
                'action': 'add', 'difficulty': 'hard', 'article_url': article['url'], 'kind': 'choice',
                'question': trivia['question'], 'options': trivia['options'],
                'answer_index': trivia['answer_index'], 'explanation': trivia['explanation'],
                'writer_model': WRITER_MODEL, 'checker_model': CHECKER_MODEL}, dry_run):
            result('trivia')
            print(f"      ✓ hard trivia: {trivia['question'][:70]}")
            if dry_run:
                show([trivia['question']]
                     + [f"{'→' if i == trivia['answer_index'] else ' '} {o}" for i, o in enumerate(trivia['options'])]
                     + [trivia['explanation']])

    # ── Joyword, and every newly judged word into the bank ──
    joyword, tier_or_why = pick_joyword(by_character(candidates, tiers, known), known, tiers, six, HARD_LENGTH) \
        if needs['word'] else (None, '')
    defs = {}
    for c in candidates + story_words:
        if c.get('definition'):
            defs.setdefault(c['word'], str(c['definition']).strip())
    for w, k in known.items():
        if k.get('definition'):
            defs.setdefault(w, k['definition'])
    themes = {c['word']: c.get('theme') for c in candidates if c.get('theme') in THEMES}
    new_words = [{'word': w, 'tier': t, 'theme': themes.get(w), 'definition': defs.get(w), 'added_by': 'job'}
                 for w, t in tiers.items() if not joyword or w != joyword['word']]
    if joyword:
        new_words.append({'word': joyword['word'], 'tier': tier_or_why, 'theme': themes.get(joyword['word']),
                          'definition': defs.get(joyword['word']), 'article_url': article['url'], 'added_by': 'job'})
    saved = api(WORDS_API_URL, WORDS_API_KEY, {'action': 'add', 'words': new_words}, dry_run) if new_words else {}
    if saved:
        for nw in new_words:
            known[nw['word']] = {'tier': nw['tier'], 'status': 'hidden' if nw['tier'] == 'excluded' else 'live',
                                 'definition': nw.get('definition'), 'article_id': None,
                                 'created_at': None, 'theme': nw.get('theme')}
        if joyword:
            known[joyword['word']]['article_id'] = article.get('id') or -1
    if needs['word']:
        if joyword and saved:
            result('Joyword')
            print(f"      ✓ hard Joyword: {joyword['word'].upper()}")
            if dry_run:
                show([f"{joyword['word'].upper()}: {defs.get(joyword['word'], 'no definition')}"])
        elif not joyword:
            print(f"      6-letter candidates: {', '.join(c['word'] for c in candidates) or 'none of the right length'}")
            result('Joyword', tier_or_why, 'word', WRITER_MODEL)

    # ── Crossword ──
    if needs['crossword']:
        live = lambda w: known.get(w, {}).get('status') == 'live' and known[w].get('tier') in ('positive', 'wholesome')
        story_clues = {}
        solved = article.setdefault('hard_solved', {})
        # Words that defeated every clue, for this run: they'd defeat players too.
        hopeless = ctx.setdefault('hard_unsolved', set())
        for c in story_words:
            if live(c['word']) and c['word'] not in NOT_IN_GRIDS:
                clue = str(c.get('clue') or '').strip()
                story_clues.setdefault(c['word'], clue if clue_ok(clue, c['word']) else '')
        pools = hard_pools(w for w in known if live(w))
        for attempt in range(HARD_GRIDS):
            seeds = [w for w in story_clues if w not in hopeless]
            grid = None
            for pool in pools if seeds else []:
                grid = grid or crossword.build_grid(pool - hopeless, seeds, set(solved) or ctx['recent'], rng, hard=True)
            if not grid:
                result('Crossjoy', 'no story word could be built into a 7×7 grid' if story_clues
                       else 'no usable story words', 'crossword')
                return finish()
            entries = crossword.number_entries(grid)
            words = [e['answer'] for e in entries if e['answer'] not in solved]
            clue_for = {w: story_clues[w] for w in words if story_clues.get(w)}
            unclued = [(w, defs.get(w, '')) for w in words if w not in clue_for]
            reply = call_json(WRITER_MODEL, hard_clue_prompt(unclued, article.get('title', '')), budget, 900) \
                if unclued else {}
            new = (reply or {}).get('clues')
            for w, c in (new if isinstance(new, dict) else {}).items():
                if w in words and w not in clue_for and isinstance(c, str) and clue_ok(c, w):
                    clue_for[w] = c.strip()
            clues, unsolved = solved_clues(words, clue_for, defs, budget)
            if outage(budget):
                return False
            solved.update(clues)
            if not unsolved:
                break
            print(f"      no clue could be solved for {', '.join(unsolved)}")
            # Only when the solver had its say: out of calls or time proves nothing.
            if not budget.can_call(4) or attempt == HARD_GRIDS - 1:
                result('Crossjoy', f"no clue the checker could solve for {', '.join(unsolved)}", 'crossword', CHECKER_MODEL)
                return finish()
            # Most of a grid unsolved is a bad reply, not bad words: don't blame them.
            if len(unsolved) <= len(entries) // 2:
                hopeless.update(unsolved)
        clues = solved
        if api(CROSSWORDS_API_URL, WORDS_API_KEY, {
                'action': 'add', 'difficulty': 'hard', 'article_url': article['url'], 'size': len(grid), 'grid': grid,
                'clues': [{'num': e['num'], 'dir': e['dir'], 'row': e['row'], 'col': e['col'], 'clue': clues[e['answer']],
                           **({'article_url': article['url']} if e['answer'] in story_clues else {})}
                          for e in entries]}, dry_run):
            result('Crossjoy')
            print(f"      ✓ hard crossword 7×7: {' / '.join(grid)}")
            if dry_run:
                show([' '.join(row).upper().replace('#', '·') for row in grid]
                     + [f"{e['num']} {e['dir']}: {clues[e['answer']]} → {e['answer'].upper()}"
                        + (' (the story)' if e['answer'] in story_clues else '') for e in entries])
    return finish()


def fill_check(known, recent, rng, tries=20):
    """How often a 7×7 fills from the live bank, seeded with bank words. No
    model calls: printed in a dry run, to be sure the bank is big enough."""
    bank = [w for w, k in known.items() if k.get('status') == 'live' and k.get('tier') in ('positive', 'wholesome')
            and crossword.MIN_ENTRY <= len(w) <= crossword.MAX_ENTRY]
    if len(bank) < 5:
        return 0, 0
    start, filled = time.time(), 0
    pools = hard_pools(bank)
    for _ in range(tries):
        seeds = rng.sample(bank, 5)
        filled += any(crossword.build_grid(pool, seeds, recent, rng, hard=True) for pool in pools)
    print(f"  7×7 fill check on the live bank ({len(bank)} words, {len(pools[0])} of them common and "
          f"{len(pools[1])} familiar): {filled} of {tries} filled, {(time.time() - start) / tries:.2f}s each")
    plain = sum(clue_ok(str(known[w].get('definition') or '').strip().rstrip('.'), w) for w in bank)
    print(f"  {plain} of them have a definition that can stand as a clue, for the plain crossword a story "
          f"gets when nothing else works")
    return filled, tries


# ═══════════════════════════════════════════════════════════════
# THE RUN
# ═══════════════════════════════════════════════════════════════

def run(dry_run=False, limit=None):
    """Make the games recent stories are missing. Safe to call at the end of
    every scrape: it does nothing (and says so) when it isn't configured."""
    print("\n" + "─" * 60)
    print("JOYSCROLL GAMES")
    missing = [n for n, v in (('OPENROUTER_API_KEY', OPENROUTER_API_KEY), ('NEWS_API_URL', NEWS_API_URL),
                              ('JOYSCROLL_WORDS_API_KEY', WORDS_API_KEY),
                              ('JOYSCROLL_TRIVIA_API_KEY', TRIVIA_API_KEY)) if not v]
    if missing:
        print(f"  Skipped: {', '.join(missing)} not set")
        return {'stories': 0, 'calls': 0, 'skipped': True}

    pending = api(TRIVIA_API_URL, TRIVIA_API_KEY, {'action': 'pending', 'hours': 48, 'limit': 40, 'hard': True})
    articles = (pending or {}).get('articles') or []
    if limit is not None:
        articles = articles[:limit]
    print(f"  {len(articles)} recent stories are missing a game")
    if not articles:
        return {'stories': 0, 'calls': 0}

    bank = api(WORDS_API_URL, WORDS_API_KEY, {'action': 'known'})
    if bank is None:
        # Without it every story would fail its crossword, and be left alone for a week.
        print("  The word bank couldn't be read — these stories are tried again next scrape")
        return {'stories': 0, 'calls': 0}
    known_rows = bank.get('words') or []
    known = {r['word']: r for r in known_rows if isinstance(r, dict) and r.get('word')}
    # Words from the last fortnight's stories are tried first in every grid.
    cutoff = time.strftime('%Y-%m-%d', time.gmtime(time.time() - STORY_WORD_DAYS * 86400))
    recent = {w for w, r in known.items() if len(w) <= crossword.MAX_ENTRY and r.get('article_id') and str(r.get('created_at') or '') >= cutoff}
    live_bank = sum(1 for r in known.values() if r.get('status') == 'live' and r.get('tier') != 'excluded'
                    and len(r['word']) <= crossword.MAX_ENTRY)
    print(f"  Word bank: {len(known)} known, {live_bank} live")
    if live_bank < 1500:
        print("  ⚠ The bank is small — run the word seed (Actions ▸ Joyscroll word seed) or grids will often fail")

    ctx = {'dictionary': load_dictionary(), 'hard_dictionary': load_dictionary(ENABLE_6_PATH),
           'known': known, 'recent': recent}
    budget = Budget()
    rng = random.Random()
    if dry_run:
        fill_check(known, recent, rng)

    # A story in both sets has its page fetched once. In memory only.
    texts = {}

    def fetch(url):
        if url not in texts:
            texts[url] = fetch_article_text(url)
        return texts[url]

    # Every easy game first, so a hard one never takes an easy one's budget.
    easy = [a for a in articles if any((a.get('needs') or {}).get(k, 'needs' not in a) for k in ('trivia', 'word', 'crossword'))]
    hard = [a for a in articles if any(hard_needs(a).values())]
    done, going = 0, True
    for article in easy:
        going = make_games(article, ctx, budget, rng, dry_run, fetch)
        if not going:
            break
        done += 1
    easy_calls, easy_cost = budget.calls, budget.cost
    hard_done, tried = 0, []
    for article in hard if going else []:
        if not make_hard_games(article, ctx, budget, rng, dry_run, fetch):
            break
        hard_done += 1
        tried.append(article)
    # Counted over the stories that had no hard game before this run.
    new = [a for a in tried if all(hard_needs(a).values())]
    target = -(-len(new) // HARD_AT_LEAST_ONE_IN)
    has_hard = lambda: sum(1 for a in new if a.get('hard_made'))
    if hard_done == len(tried) and not budget.down:
        for article in [a for a in new if not a.get('hard_made')] * (HARD_TRIES - 1):
            if has_hard() >= target:
                break
            if not article.get('hard_made') and not make_hard_games(article, ctx, budget, rng, dry_run, fetch, again=True):
                break

    def summary(name, stories, calls, cost):
        each = f" — {calls / stories:.1f} calls and ${cost / stories:.5f} a story" if stories else ''
        print(f"  {name}: {stories} stories worked, {calls} model calls, ${cost:.4f}{each}")

    print()
    summary('Easy set', done, easy_calls, easy_cost)
    summary('Hard set', hard_done, budget.calls - easy_calls, budget.cost - easy_cost)
    if ctx.get('hard_tally'):
        print('    made: ' + ', '.join(f'{game} {made} of {tried}' for game, (made, tried) in ctx['hard_tally'].items()))
    without = [a for a in easy[:done] if not a.get('has_game')]
    print(f"  Stories with at least one game: {done - len(without)} of {done} worked"
          + ''.join(f"\n    ⚠ none for: {a.get('title', '')[:70]}" for a in without))
    if new:
        print(f"  New stories with at least one hard game: {has_hard()} of {len(new)} tried "
              f"({'meets' if has_hard() >= target else '⚠ BELOW'} the 1 in {HARD_AT_LEAST_ONE_IN} minimum)")
    if hard_done < len(hard):
        print(f"    {len(hard) - hard_done} stories still wait for their hard set")
    print(f"  Joyscroll games: {len(articles)} stories listed, {budget.calls} model calls "
          f"(cap {budget.max_calls}), ${budget.cost:.4f}")
    return {'stories': done, 'hard_stories': hard_done, 'calls': budget.calls, 'cost': budget.cost}


if __name__ == '__main__':
    args = sys.argv[1:]
    lim = None
    if '--limit' in args:
        lim = int(args[args.index('--limit') + 1])
    run(dry_run='--dry-run' in args, limit=lim)
