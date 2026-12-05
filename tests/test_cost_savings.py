"""The two changes that cut the scraper's model calls: scores remembered between
runs (score_cache.py) and the one-call duplicate check (dedupe.py).
Run with:  python -m unittest discover tests
"""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dedupe  # noqa: E402
import editorial_filter  # noqa: E402
import score_cache  # noqa: E402


class ScoreCacheTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, 'score_cache.json')

    def tearDown(self):
        self.dir.cleanup()

    def test_round_trip(self):
        cache = {}
        score_cache.put(cache, 'prompt A', [8, 7, 9], now=1000)
        score_cache.save(cache, self.path)
        loaded = score_cache.load(self.path, now=2000)
        self.assertEqual(score_cache.get(loaded, 'prompt A'), [8, 7, 9])
        self.assertIsNone(score_cache.get(loaded, 'prompt B'))

    def test_a_changed_prompt_is_a_miss(self):
        cache = {}
        score_cache.put(cache, 'filter v1 + story', [8, 8])
        self.assertIsNone(score_cache.get(cache, 'filter v2 + story'))

    def test_expired_entries_are_dropped(self):
        cache = {}
        score_cache.put(cache, 'old', [5], now=0)
        score_cache.put(cache, 'new', [6], now=score_cache.MAX_AGE_S)
        score_cache.save(cache, self.path)
        loaded = score_cache.load(self.path, now=score_cache.MAX_AGE_S + 10)
        self.assertIsNone(score_cache.get(loaded, 'old'))
        self.assertEqual(score_cache.get(loaded, 'new'), [6])

    def test_missing_or_damaged_file_is_an_empty_cache(self):
        self.assertEqual(score_cache.load(self.path), {})
        with open(self.path, 'w') as f:
            f.write('{not json')
        self.assertEqual(score_cache.load(self.path), {})
        with open(self.path, 'w') as f:
            json.dump({'k': 'not an entry', 'j': {'scores': 'x', 'ts': 1}}, f)
        self.assertEqual(score_cache.load(self.path), {})

    def test_remembered_scores_evaluate_like_fresh_ones(self):
        config = editorial_filter.validate_config(dict(editorial_filter.DEFAULTS))
        answers = [8] * len(config['questions'])
        cache = {}
        prompt = editorial_filter.build_prompt(config, 'A title', 'A summary')
        score_cache.put(cache, prompt, answers)
        score_cache.save(cache, self.path)
        remembered = score_cache.get(score_cache.load(self.path), prompt)
        self.assertEqual(editorial_filter.evaluate(config, remembered),
                         editorial_filter.evaluate(config, answers))


class DedupeTests(unittest.TestCase):
    recent = [{'title': f'Story {i}', 'summary': f'About thing {i}'} for i in range(1, 26)]

    def test_prompt_lists_at_most_twenty_numbered_articles(self):
        prompt = dedupe.build_prompt('New', 'Summary', self.recent)
        self.assertIn('20. Story 20', prompt)
        self.assertNotIn('21. Story 21', prompt)
        self.assertIn('Title: New', prompt)

    def test_parse_reply(self):
        self.assertEqual(dedupe.parse_reply('7', 20), 7)
        self.assertEqual(dedupe.parse_reply('Article 3', 20), 3)
        self.assertEqual(dedupe.parse_reply(' 12.', 20), 12)
        self.assertIsNone(dedupe.parse_reply('NONE', 20))
        self.assertIsNone(dedupe.parse_reply('None of them', 20))
        self.assertIsNone(dedupe.parse_reply('21', 20))
        self.assertIsNone(dedupe.parse_reply('0', 20))
        self.assertIsNone(dedupe.parse_reply('', 20))
        self.assertIsNone(dedupe.parse_reply(None, 20))


if __name__ == '__main__':
    unittest.main()
