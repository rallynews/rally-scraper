"""Remembers the filter's scores between runs, so a story is judged once.

The scraper runs about six times a day and looks at every story from the last
48 hours. Only stories that were *published* are skipped on the next run, so
everything the filter turned away used to be scored again on every run until it
aged out: up to a dozen identical calls for the same story, each carrying the
whole filter prompt. Scoring is most of what a run spends on the model.

A cached score is keyed by a hash of the exact prompt the model would be sent.
That prompt contains the filter version's wording, questions and examples as
well as the story's title and summary, so any change to the filter or to the
story produces a different key and a fresh score. Nothing has to be invalidated
by hand when a new filter version is deployed.

Only usable answers are stored. A call that failed is tried again next run.

The file lives outside git: the workflow restores it from the Actions cache
before the scrape and saves it again afterwards. A missing or damaged file just
means an empty cache, and the run scores everything, exactly as before.
"""

import hashlib
import json
import os
import time

PATH = os.environ.get('SCORE_CACHE_PATH') or 'score_cache.json'

# Stories older than 48 hours are never scored (scraper.is_recent), so an entry
# is useless once its story has aged out. A day's margin covers clock skew and
# feeds that report odd publication times.
MAX_AGE_S = 72 * 3600


def key_for(prompt):
    return hashlib.sha256(prompt.encode('utf-8')).hexdigest()


def load(path=PATH, now=None):
    """Read the cache, dropping expired or malformed entries."""
    now = time.time() if now is None else now
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    kept = {}
    for key, entry in data.items():
        if not isinstance(entry, dict):
            continue
        scores, ts = entry.get('scores'), entry.get('ts')
        if not isinstance(scores, list) or not isinstance(ts, (int, float)):
            continue
        if now - ts > MAX_AGE_S:
            continue
        kept[key] = entry
    return kept


def get(cache, prompt):
    entry = cache.get(key_for(prompt))
    return list(entry['scores']) if entry else None


def put(cache, prompt, scores, now=None):
    cache[key_for(prompt)] = {
        'scores': list(scores),
        'ts': int(time.time() if now is None else now),
    }


def save(cache, path=PATH):
    """Write the cache. Never fails the run: losing it only costs money."""
    try:
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(cache, f, separators=(',', ':'))
        os.replace(tmp, path)
    except OSError as e:
        print(f"Warning: could not save the score cache: {e}")
