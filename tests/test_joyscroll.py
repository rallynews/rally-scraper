"""Tests for Joyscroll's games: the crossword builder and validator, the
checks on what the models write, and one whole story with the models and the
API faked. Run with:  python -m unittest discover tests
"""

import os
import random
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import joyscroll_crossword as cw  # noqa: E402
import joyscroll_games as games  # noqa: E402

DICT = games.load_dictionary()
DICT6 = games.load_dictionary(games.ENABLE_6_PATH)


class GridTests(unittest.TestCase):
    def test_every_pattern_has_only_long_enough_entries(self):
        for p in cw.PATTERNS_5 + [cw.PATTERN_4]:
            self.assertTrue(all(n >= cw.MIN_ENTRY for *_, n in cw.entries(p)), p)

    def test_patterns_are_symmetric(self):
        for p in cw.PATTERNS_5:
            flipped = [row[::-1] for row in reversed(p)]
            self.assertEqual(p, flipped)

    def test_numbering_matches_the_design_documents_grid(self):
        grid = ['##ski', '#spin', 'thank', 'word#', 'owe##']
        e = {(x['num'], x['dir']): x['answer'] for x in cw.number_entries(grid)}
        self.assertEqual(e[(1, 'across')], 'ski')
        self.assertEqual(e[(4, 'across')], 'spin')
        self.assertEqual(e[(5, 'across')], 'thank')
        self.assertEqual(e[(1, 'down')], 'spare')
        self.assertEqual(e[(3, 'down')], 'ink')
        self.assertEqual(e[(5, 'down')], 'two')
        self.assertEqual(len(e), 10)

    def test_validator_accepts_a_good_grid(self):
        grid = ['##ski', '#spin', 'thank', 'word#', 'owe##']
        words = {x['answer'] for x in cw.number_entries(grid)}
        self.assertEqual(cw.validate_grid(grid, words), [])

    def test_validator_rejects_unknown_words_repeats_and_bad_shapes(self):
        grid = ['##ski', '#spin', 'thank', 'word#', 'owe##']
        words = {x['answer'] for x in cw.number_entries(grid)} - {'ink'}
        self.assertTrue(any("'ink'" in p for p in cw.validate_grid(grid, words)))
        self.assertTrue(cw.validate_grid(['abc', 'def', 'ghi'], set()))
        self.assertTrue(cw.validate_grid(['ab1d', 'efgh', 'ijkl', 'mnop'], set()))
        square = ['card', 'area', 'rear', 'dart']  # every word twice
        self.assertTrue(any('twice' in p for p in cw.validate_grid(square, {'card', 'area', 'rear', 'dart'})))

    def test_fill_builds_a_valid_grid_around_the_story_word(self):
        rng = random.Random(7)
        bank = [w for w in sorted(DICT) if rng.random() < 0.5]
        grid = cw.build_grid(bank, ['bloom'], rng=rng)
        self.assertIsNotNone(grid)
        answers = [x['answer'] for x in cw.number_entries(grid)]
        self.assertIn('bloom', answers)
        self.assertEqual(cw.validate_grid(grid, set(bank) | {'bloom'}), [])

    def test_hard_patterns(self):
        self.assertEqual(len({tuple(p) for p in cw.PATTERNS_7}), 20)
        for p in cw.PATTERNS_7:
            self.assertEqual((len(p), {len(row) for row in p}), (7, {7}))
            self.assertEqual(p, [row[::-1] for row in reversed(p)])
            lengths = [n for *_, n in cw.entries(p)]
            self.assertTrue(all(cw.MIN_ENTRY <= n <= cw.MAX_ENTRY for n in lengths), p)
            self.assertIn(len(lengths), (14, 16))
            # In one piece: every white square can be reached from the first.
            white = {(r, c) for r in range(7) for c in range(7) if p[r][c] != '#'}
            reached, todo = set(), [min(white)]
            while todo:
                r, c = todo.pop()
                if (r, c) in white and (r, c) not in reached:
                    reached.add((r, c))
                    todo += [(r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)]
            self.assertEqual(reached, white)

    def test_hard_grid_is_7x7_or_nothing(self):
        rng = random.Random(7)
        # Six-letter words in the bank, or offered as story words, never get in.
        bank = rng.sample(sorted(DICT), 5000) + rng.sample(sorted(DICT6), 2000)
        grid = cw.build_grid(bank, ['bloom', 'garden'], rng=rng, hard=True)
        answers = [x['answer'] for x in cw.number_entries(grid)]
        self.assertEqual(len(grid), 7)
        self.assertIn('bloom', answers)
        self.assertLessEqual(max(map(len, answers)), 5)
        self.assertEqual(cw.validate_grid(grid, set(bank) | {'bloom'}), [])
        self.assertIsNone(cw.build_grid(bank, ['garden'], rng=rng, hard=True))
        # A bank that fills a 4×4 but no 7×7 gives no hard grid at all.
        small = ['cast', 'aloe', 'peas', 'ends', 'cape', 'alen', 'soad', 'tess']
        self.assertEqual(len(cw.build_grid(small, ['cast'], rng=rng)), 4)
        self.assertIsNone(cw.build_grid(small, ['cast'], rng=rng, hard=True))

    def test_validator_limits_entry_length(self):
        grid = ['.' * 7] + ['.######'] * 6
        grid = [row.replace('.', 'a') for row in grid]
        self.assertTrue(any('longer than 5' in p for p in cw.validate_grid(grid, {'aaaaaaa'})))
        self.assertTrue(cw.validate_grid(['abcdef'] * 6, set()))

    def test_fill_gives_up_cleanly_when_impossible(self):
        self.assertIsNone(cw.build_grid(['cat', 'dog'], ['bloom'], rng=random.Random(1)))
        self.assertIsNone(cw.build_grid(['cat'], [], rng=random.Random(1)))


class CheckTests(unittest.TestCase):
    def test_quote_check_forgives_typography_not_wording(self):
        text = 'Neighbours planted 40 fruit trees where cars used to idle — and the harvest is “shared”.'
        self.assertTrue(games.quote_found('neighbours planted 40 fruit trees where cars used to idle - and the harvest is "shared"', text))
        self.assertFalse(games.quote_found('Neighbours planted 50 fruit trees where cars used to idle', text))
        self.assertFalse(games.quote_found('trees', text))

    def test_clean_trivia(self):
        ok, _ = games.clean_trivia({'question': 'What did they plant?', 'options': ['A', 'B', 'C', 'D'],
                                    'answer_index': 1, 'explanation': 'Trees.', 'support': 'x'})
        self.assertEqual(ok['options'], ['A', 'B', 'C', 'D'])
        self.assertEqual(ok['kind'], 'choice')
        bad, why = games.clean_trivia({'question': 'Q?', 'options': ['A', 'A', 'C', 'D'], 'answer_index': 0,
                                       'explanation': 'x'})
        self.assertIsNone(bad)
        # No options means no question: true/false is retired, it's always four.
        tf, why = games.clean_trivia({'question': 'They planted trees.', 'answer_index': 0, 'explanation': 'Yes.'})
        self.assertIsNone(tf)
        self.assertIn('four', why)
        two, _ = games.clean_trivia({'question': 'Did they plant trees?', 'options': ['True', 'False'],
                                     'answer_index': 0, 'explanation': 'Yes.'})
        self.assertIsNone(two)
        timely, why = games.clean_trivia({'question': 'What opened this year?', 'options': ['A', 'B', 'C', 'D'],
                                          'answer_index': 0, 'explanation': 'x'})
        self.assertIsNone(timely)
        self.assertIn('time', why)

    def test_judge_trivia(self):
        t = {'answer_index': 1}
        clean = {'answer_index': 1, 'answer_stated_in_text': True, 'exactly_one_defensible': True,
                 'time_relative_wording': False, 'negative_or_fearful': False,
                 'answerable_from_general_knowledge': False}
        self.assertEqual(games.judge_trivia(t, clean), '')
        self.assertIn('checker answered', games.judge_trivia(t, {**clean, 'answer_index': 2}))
        self.assertIn('negative', games.judge_trivia(t, {**clean, 'negative_or_fearful': True}))
        self.assertIn('answer_stated', games.judge_trivia(t, {**clean, 'answer_stated_in_text': None}))

    def test_clue_ok(self):
        self.assertTrue(games.clue_ok('What the orchard did in spring', 'bloom'))
        self.assertFalse(games.clue_ok('Blooming lovely', 'bloom'))
        self.assertFalse(games.clue_ok('', 'bloom'))

    def test_pick_joyword_skips_used_excluded_and_made_up_words(self):
        known = {
            'cheer': {'tier': 'positive', 'status': 'live', 'article_id': 9},     # another story's
            'gloom': {'tier': 'excluded', 'status': 'hidden', 'article_id': None},
            'share': {'tier': 'wholesome', 'status': 'live', 'article_id': None},  # a seed word, free
        }
        cands = [{'word': 'cheer'}, {'word': 'gloom'}, {'word': 'zzzzz'}, {'word': 'share'}]
        pick, tier = games.pick_joyword(cands, known, {}, DICT)
        self.assertEqual((pick['word'], tier), ('share', 'wholesome'))
        pick, tier = games.pick_joyword([{'word': 'bloom'}], {}, {'bloom': 'positive'}, DICT)
        self.assertEqual((pick['word'], tier), ('bloom', 'positive'))
        pick, why = games.pick_joyword([{'word': 'bloom'}], {}, {'bloom': 'excluded'}, DICT)
        self.assertIsNone(pick)

    def test_parse_json_reply(self):
        self.assertEqual(games.parse_json_reply('```json\n{"a": 1}\n```'), {'a': 1})
        self.assertEqual(games.parse_json_reply('Sure! {"a": 2} hope that helps'), {'a': 2})
        self.assertIsNone(games.parse_json_reply('no json'))


def shift(word, by=1):
    """The fake models' code for an answer inside a clue: each letter moved
    along the alphabet, so the fake solver can read it back and the clue never
    contains the word itself."""
    return ''.join(chr((ord(c) - 97 + by) % 26 + 97) for c in word)


ARTICLE_TEXT = (
    'A small town turned its empty car park into a community orchard. '
    'Neighbours planted forty fruit trees where cars used to idle. '
    'The first harvest was shared with every family on the street, and local children now climb the apple trees after school. '
) * 6


class WholeStoryTest(unittest.TestCase):
    """One story through make_games, with the models and the API faked."""

    def setUp(self):
        self.posted = []
        self._api, self._call = games.api, games.call_json
        self._urls = (games.WORDS_API_URL, games.CROSSWORDS_API_URL, games.TRIVIA_API_URL)
        games.WORDS_API_URL, games.CROSSWORDS_API_URL, games.TRIVIA_API_URL = (
            'https://api.test/words.php', 'https://api.test/crosswords.php', 'https://api.test/trivia.php')
        rng = random.Random(3)
        bank = [w for w in sorted(DICT) if rng.random() < 0.5]
        self.known = {w: {'tier': 'wholesome', 'status': 'live', 'article_id': None, 'created_at': None,
                          'definition': f'meaning of {shift(w)}'} for w in bank}
        for w in ('bloom', 'tree', 'gloom'):
            self.known.pop(w, None)

        def fake_api(url, key, payload, dry_run=False):
            self.posted.append((url.rsplit('/', 1)[-1], payload))
            return {'success': True}

        def fake_call(model, prompt, budget, max_tokens=900, timeout=45):
            budget.spend()
            if 'Solve these crossword clues' in prompt:
                # The fake solver gets every clue right: the clue texts below
                # all end with the answer in shift() code, which it reads back.
                import re
                lines = re.findall(r'^\d+\. (.*) \((\d+) letters\)$', prompt, re.M)
                return {'answers': [shift(clue.split()[-1], -1) for clue, _ in lines]}
            if 'Write a short, upbeat crossword clue' in prompt:
                import re
                words = re.findall(r'^- ([a-z]+) \(', prompt, re.M)
                return {'clues': {w: f'Clue for {shift(w)}' for w in words}}
            if 'You check games' in prompt:
                return {'trivia': {'answer_index': 1, 'answer_stated_in_text': True, 'exactly_one_defensible': True,
                                   'time_relative_wording': False, 'negative_or_fearful': False,
                                   'answerable_from_general_knowledge': False},
                        'words': {'bloom': 'positive', 'tree': 'wholesome', 'gloom': 'excluded'}}
            return {
                'trivia': {'kind': 'choice', 'question': 'What did the town plant in its old car park?',
                           'options': ['Wildflowers', 'Fruit trees', 'A maze', 'Sunflowers'], 'answer_index': 1,
                           'explanation': 'Neighbours planted fruit trees where cars once idled.',
                           'support': 'Neighbours planted forty fruit trees where cars used to idle.'},
                'joyword': [{'word': 'bloom', 'definition': 'To flower.', 'theme': 'nature',
                             'clue': 'What the orchard did in ' + shift('bloom')}],
                'story_words': [{'word': 'tree', 'definition': 'A tall plant.', 'clue': 'Forty went in, ' + shift('tree')},
                                {'word': 'gloom', 'clue': 'x ' + shift('gloom')}],
            }

        games.api, games.call_json = fake_api, fake_call

    def tearDown(self):
        games.api, games.call_json = self._api, self._call
        games.WORDS_API_URL, games.CROSSWORDS_API_URL, games.TRIVIA_API_URL = self._urls

    def test_one_story_gets_all_three(self):
        article = {'id': 1, 'url': 'https://ex.com/orchard', 'title': 'Town plants orchard', 'source': 'Src',
                   'needs': {'trivia': True, 'word': True, 'crossword': True}}
        ctx = {'dictionary': DICT, 'known': self.known, 'recent': set()}
        games.make_games(article, ctx, games.Budget(20, 600), random.Random(5),
                         fetch=lambda url: ARTICLE_TEXT)
        by = {}
        for endpoint, payload in self.posted:
            by.setdefault((endpoint, payload['action']), []).append(payload)
        self.assertNotIn(('trivia.php', 'reject'), by, by.get(('trivia.php', 'reject')))
        trivia = by[('trivia.php', 'add')][0]
        self.assertEqual(trivia['kind'], 'choice')
        self.assertEqual(len(trivia['options']), 4)
        self.assertEqual(trivia['options'][trivia['answer_index']], 'Fruit trees')
        added = {w['word']: w for w in by[('words.php', 'add')][0]['words']}
        self.assertEqual(added['bloom']['article_url'], 'https://ex.com/orchard')
        self.assertEqual(added['gloom']['tier'], 'excluded')
        self.assertNotIn('article_url', added['tree'])
        grid_post = by[('crosswords.php', 'add')][0]
        bank = {w for w, k in self.known.items() if k['status'] == 'live' and k['tier'] != 'excluded'}
        self.assertEqual(cw.validate_grid(grid_post['grid'], bank), [])
        answers = {(e['dir'], e['row'], e['col']): e['answer'] for e in cw.number_entries(grid_post['grid'])}
        story = {e['answer'] for e in cw.number_entries(grid_post['grid'])} & {'bloom', 'tree'}
        self.assertTrue(story, 'the grid is built around a story word')
        for clue in grid_post['clues']:
            answer = answers[(clue['dir'], clue['row'], clue['col'])]
            self.assertEqual('article_url' in clue, answer in {'bloom', 'tree'})
            if answer == 'bloom':
                self.assertEqual(clue['clue'], 'What the orchard did in ' + shift('bloom'))
        self.assertNotIn('children now climb', str(by))  # article text never posted

    def test_unreadable_story_is_rejected_at_fetch(self):
        article = {'id': 2, 'url': 'https://ex.com/x', 'title': 'T', 'summary': 'short',
                   'needs': {'trivia': True, 'word': True, 'crossword': True}}
        ctx = {'dictionary': DICT, 'known': self.known, 'recent': set()}
        games.make_games(article, ctx, games.Budget(20, 600), random.Random(1), fetch=lambda url: '')
        self.assertEqual([(e, p['action'], p['stage']) for e, p in self.posted], [('trivia.php', 'reject', 'fetch')])

    def test_a_story_is_never_left_without_a_game(self):
        """Whatever fails — the page, the writer, or every game it wrote — the
        story still gets a crossword around one of its own words."""
        good = games.call_json
        no_writer = lambda model, prompt, *a, **k: None
        hopeless = lambda model, prompt, *a, **k: {} if 'You make games' not in prompt else {
            'story_words': [{'word': 'tree', 'clue': 'x'}]}
        # Words no definition can stand in for make the ordinary grid fail.
        for w in sorted(self.known)[::2]:
            self.known[w] = {**self.known[w], 'definition': None}
        for w in ('tree', 'plant', 'share', 'apple'):
            self.known[w] = {'tier': 'wholesome', 'status': 'live', 'article_id': None, 'definition': 'Something good'}
        usable = {w for w, k in self.known.items() if k['definition']}
        for name, call, text in (('page', good, ''), ('writer', no_writer, ARTICLE_TEXT), ('all', hopeless, ARTICLE_TEXT)):
            with self.subTest(name):
                self.posted.clear()
                games.call_json = call
                article = {'id': 4, 'url': 'https://ex.com/orchard', 'title': 'Neighbours Plant and Share Apple Orchard', 'source': 'Src',
                           'needs': {'trivia': True, 'word': True, 'crossword': True}}
                games.make_games(article, {'dictionary': DICT, 'known': self.known, 'recent': set()},
                                 games.Budget(20, 600), random.Random(5), fetch=lambda url: text)
                post, = [p for e, p in self.posted if (e, p['action']) == ('crosswords.php', 'add')]
                self.assertEqual(cw.validate_grid(post['grid'], usable), [])
                self.assertTrue(any('article_url' in c for c in post['clues']))
                self.assertTrue(all(c['clue'] for c in post['clues']))
                self.assertTrue(article['has_game'])

    def test_a_story_with_a_game_gets_no_plain_crossword(self):
        games.call_json = lambda *a, **k: None
        article = {'id': 5, 'url': 'https://ex.com/orchard', 'title': 'One Tree Grows a Town',
                   'needs': {'trivia': False, 'word': True, 'crossword': True}}
        games.make_games(article, {'dictionary': DICT, 'known': self.known, 'recent': set()},
                         games.Budget(20, 600), random.Random(5), fetch=lambda url: ARTICLE_TEXT)
        self.assertEqual([p['action'] for _, p in self.posted], ['reject'])

    def test_rescue_avoids_plain_words_and_names(self):
        for w in ('about', 'grace', 'tree', 'apple'):
            self.known[w] = {'tier': 'wholesome', 'status': 'live', 'article_id': None, 'definition': 'Something'}
        article = {'title': 'Grace: about one apple'}
        *_, mine = games.rescue_crossword(article, 'She said Grace grew an apple. It was about time.', self.known, set(),
                                          random.Random(2))
        self.assertEqual(mine, {'apple'})

    def test_a_model_outage_stops_the_run_without_rejecting_the_story(self):
        writer = games.call_json

        def checker_down(model, prompt, budget, max_tokens=900, timeout=45):
            if model == games.CHECKER_MODEL:
                budget.spend()
                budget.down.add(model)
                return None
            return writer(model, prompt, budget, max_tokens, timeout)

        games.call_json = checker_down
        article = {'id': 3, 'url': 'https://ex.com/orchard', 'title': 'Town plants orchard', 'source': 'Src',
                   'needs': {'trivia': True, 'word': True, 'crossword': True}}
        ctx = {'dictionary': DICT, 'known': self.known, 'recent': set()}
        carry_on = games.make_games(article, ctx, games.Budget(20, 600), random.Random(5),
                                    fetch=lambda url: ARTICLE_TEXT)
        self.assertFalse(carry_on)
        self.assertEqual(self.posted, [])


class HardGridSizeTest(unittest.TestCase):
    def test_the_fullest_layouts_come_first(self):
        shapes = set()
        for seed in range(12):
            grid = cw.build_grid(DICT, ['bloom'], rng=random.Random(seed), hard=True)
            self.assertEqual(cw.validate_grid(grid, DICT), [])
            self.assertGreaterEqual(sum(c != '#' for row in grid for c in row), 29)
            shapes.add(tuple(re.sub('[a-z]', '.', row) for row in grid))
        self.assertGreater(len(shapes), 2)  # and they still vary


class HardWordsTest(unittest.TestCase):
    def test_hard_grids_use_common_words(self):
        common, familiar = games.hard_pools(DICT)
        self.assertTrue(common < familiar < DICT)
        for word in ('gowan', 'maars', 'olios', 'javas', 'beer', 'bra'):
            self.assertIn(word, DICT)
            self.assertNotIn(word, familiar)
        self.assertIn('tree', common)
        self.assertEqual(games.hard_pools([]), [set(), set()])

    def test_questions_are_about_the_news(self):
        ok = {'question': 'Which tree went in first?', 'options': ['Apple', 'Pear', 'Plum', 'Cherry'], 'answer_index': 1,
              'explanation': 'It led the way.', 'support': 'Neighbours planted the pear tree before the others.'}
        clean = lambda q: games.clean_hard_trivia({**ok, 'question': q}, HardCheckTests.TEXT, random.Random(1))
        self.assertTrue(clean(ok['question'])[0])
        got = games.clean_hard_trivia({**ok, 'question': 'Got a tree? Plant it. ' + ok['question']}, HardCheckTests.TEXT,
                                      random.Random(1), 'Got a tree? Plant it')
        self.assertEqual(got[0]['question'], ok['question'])
        for q in ('How many trees were mentioned?', 'Which tree does the article name first?', 'Neighbours plant a tree'):
            self.assertIsNone(clean(q)[0], q)


class HardCheckTests(unittest.TestCase):
    TRIVIA = {'question': 'Which tree went in first?', 'options': ['Apple', 'Pear', 'Plum', 'Cherry'], 'answer_index': 1,
              'explanation': 'The pear led the way.', 'support': 'Neighbours planted the pear tree before the others.'}
    TEXT = 'It was a fine day. Neighbours planted the pear tree before the others. Then they rested.'

    def test_dictionaries_are_apart(self):
        self.assertEqual({len(w) for w in DICT}, {3, 4, 5})
        self.assertEqual({len(w) for w in DICT6}, {6})
        self.assertEqual(len(DICT6), 15232)

    def test_question_is_cleaned_and_shuffled_without_losing_the_answer(self):
        spots = set()
        for seed in range(12):
            t, _, why = games.clean_hard_trivia(self.TRIVIA, self.TEXT, random.Random(seed))
            self.assertEqual(why, '')
            self.assertEqual(t['options'][t['answer_index']], 'Pear')
            spots.add(t['answer_index'])
        self.assertGreater(len(spots), 1)
        for change, stage in (({'question': 'Which tree went in today?'}, 'writer'),
                              ({'options': ['Apple', 'Pear', 'Plum', 'All of them']}, 'writer'),
                              ({'support': 'A sentence the article never had in it.'}, 'quote'),
                              ({'options': ['Apple', 'Pear']}, 'writer')):
            t, got, why = games.clean_hard_trivia({**self.TRIVIA, **change}, self.TEXT, random.Random(1))
            self.assertIsNone(t)
            self.assertEqual(got, stage, why)

    def test_exactly_one_stated_answer(self):
        good = {'options': ['wrong', 'right', 'wrong', 'wrong'], 'stated': True, 'problems': [], 'reason': 'ok'}
        judge = lambda **v: games.judge_hard_trivia(self.TRIVIA, {**good, **v})
        self.assertEqual(judge(), '')
        for bad in ({'options': ['wrong', 'right', 'right', 'wrong']}, {'options': ['arguable', 'right', 'wrong', 'wrong']},
                    {'options': []}, {'options': ['right', 'wrong', 'wrong', 'wrong']}, {'options': ['right']}, {'stated': False}, {'stated': None},
                    {'problems': ['negative']}, {'problems': None}):
            self.assertTrue(judge(**bad), bad)
        self.assertTrue(games.judge_hard_trivia(self.TRIVIA, None))
        # A verdict left at the top level still counts; a missing one doesn't.
        self.assertEqual(games.hard_trivia_verdict(good), good)
        self.assertIsNone(games.hard_trivia_verdict({'words': {}}))
        self.assertIsNone(games.hard_trivia_verdict(None))

    def test_the_headline_must_not_give_the_answer(self):
        for answer, title in (('Pygmy hippo', 'Watch: Rare pygmy hippo born at Virginia zoo'),
                              ('Christmas gifts', 'Christmas gifts bring cheer to children'),
                              ('To fly over military bases', "UK Defense Ministry 'allows' Santa to fly over military bases")):
            self.assertTrue(games.told_by_headline(answer, title), answer)
        for answer, title in (('Altar servers walked with a cross', 'In pictures: Churches across Pakistan mark Christmas'),
                              ('Forty', 'Town plants orchard')):
            self.assertFalse(games.told_by_headline(answer, title), answer)
        got = games.clean_hard_trivia(self.TRIVIA, self.TEXT, random.Random(1), 'Pear tree planted by neighbours')
        self.assertEqual(got[0], None)

    def test_joywords_with_character_come_first(self):
        tiers = {'meadow': 'wholesome', 'hippos': 'positive', 'wonder': 'positive', 'attend': 'positive', 'guided': 'wholesome'}
        order = games.by_character([{'word': w} for w in ('attend', 'guided', 'meadow', 'hippos', 'wonder')], tiers, {})
        self.assertEqual([c['word'] for c in order], ['wonder', 'hippos', 'meadow', 'guided'])

    def test_pick_joyword_by_length(self):
        cands = [{'word': 'bloom'}, {'word': 'gardens'}, {'word': 'garden'}]
        tiers = {'bloom': 'positive', 'garden': 'wholesome'}
        self.assertEqual(games.pick_joyword(cands, {}, tiers, DICT6, 6)[0]['word'], 'garden')
        self.assertEqual(games.pick_joyword(cands, {}, tiers, DICT)[0]['word'], 'bloom')

    def test_word_ideas_come_from_the_story_and_are_free(self):
        known = {'spring': {'tier': 'positive', 'status': 'live', 'article_id': 4},
                 'summer': {'tier': 'positive', 'status': 'live', 'article_id': None},
                 'murder': {'tier': 'excluded', 'status': 'hidden', 'article_id': None}}
        text = "The garden grew in spring and summer. A garden, not murder; Monica's garden-party zzzzzz."
        self.assertEqual(games.story_six_letter_words(text, DICT6, known), ['garden', 'summer'])

    def test_nothing_unsolved_is_used(self):
        """bloom is solved first time; petal by its rewrite; plant by its
        definition; stone by nothing at all."""
        calls = []

        def fake(model, prompt, budget, *_, **__):
            calls.append(model)
            if 'nobody could solve' in prompt:
                return {'clues': {'petal': ['Still baffling', 'solvable two'], 'plant': 'Baffling too'}}
            lines = re.findall(r'^(\d+)\. (.*) \((\d+) letters\)$', prompt, re.M)
            answers = {'solvable one': 'bloom', 'solvable two': 'petal', 'Factory': 'plant'}
            return {'answers': {n: answers.get(c, 'wrong') for n, c, _ in lines}}
        original, games.call_json = games.call_json, fake
        try:
            defs = {'plant': 'Factory.', 'stone': 'A rock'}
            clues, left = games.solved_clues(['bloom', 'petal', 'plant', 'stone'],
                                             {'bloom': 'solvable one', 'petal': 'Baffling', 'plant': 'Plant pot'},
                                             defs, games.Budget(20, 600))
        finally:
            games.call_json = original
        self.assertEqual(clues, {'bloom': 'solvable one', 'petal': 'solvable two', 'plant': 'Factory'})
        self.assertEqual(left, ['stone'])
        self.assertEqual(len(calls), 3)


class HardStoryTest(WholeStoryTest):
    """The hard set, from the API's list to what is posted back."""

    # The easy set's own tests run once, above.
    test_one_story_gets_all_three = test_unreadable_story_is_rejected_at_fetch = None
    test_a_story_is_never_left_without_a_game = test_a_story_with_a_game_gets_no_plain_crossword = None
    test_rescue_avoids_plain_words_and_names = None
    test_a_model_outage_stops_the_run_without_rejecting_the_story = None

    def setUp(self):
        super().setUp()
        self.prompts, self.extra_trivia = [], []
        self.headline = {'answer_index': 0, 'confidence': 'guess'}
        easy_call = games.call_json

        def fake(model, prompt, budget, max_tokens=900, timeout=45):
            self.prompts.append(prompt)
            if 'You make the HARD games' in prompt:
                budget.spend()
                return {
                    'trivia': self.extra_trivia + [{'question': 'What stood where the trees now grow?',
                               'options': ['A car park', 'A bus depot', 'A petrol station', 'A bike shed'], 'answer_index': 0,
                               'explanation': 'Cars once idled there.',
                               'support': 'Neighbours planted forty fruit trees where cars used to idle.'}],
                    'joyword': [{'word': 'gardens', 'definition': 'x'}, {'word': 'grower', 'definition': 'One who tends plants.',
                                                                         'theme': 'nature'}],
                    'story_words': [{'word': 'bloom', 'definition': 'To flower.', 'clue': 'Prime of youth, ' + shift('bloom')},
                                    {'word': 'garden', 'clue': 'too long'}]}
            if 'You check hard games' in prompt:
                budget.spend()
                return self.checker(prompt)
            if 'only this news headline' in prompt:
                budget.spend()
                return self.headline
            if 'for a big crossword' in prompt:
                budget.spend()
                return {'clues': {w: f'Clue for {shift(w)}' for w in re.findall(r'^- ([a-z]+) \(', prompt, re.M)}}
            return easy_call(model, prompt, budget, max_tokens, timeout)

        games.call_json = fake
        self.checker = self.agree
        self._question, games.easy_question = games.easy_question, lambda a: a.get('easy_question') or ''

    def tearDown(self):
        games.easy_question = self._question
        super().tearDown()

    def agree(self, prompt):
        words = re.search(r'^Words: (.*)$', prompt, re.M)
        right = re.search(r'^(\d): A car park$', prompt, re.M)
        return {'trivia': {'options': ['right' if i == int(right[1]) else 'wrong' for i in range(4)], 'stated': True, 'problems': [],
                           'reason': ''} if right else None,
                'words': {w: 'positive' for w in words[1].split(', ')} if words else {}}

    def make(self, needs=('trivia', 'word', 'crossword'), budget=None):
        article = {'id': 1, 'url': 'https://ex.com/orchard', 'title': 'Town plants orchard', 'source': 'Src',
                   'easy_question': 'What did the town plant?', 'needs': {f'hard_{k}': True for k in needs}}
        self.ctx = {'dictionary': DICT, 'hard_dictionary': DICT6, 'known': self.known, 'recent': set()}
        self.budget = budget or games.Budget(20, 600)
        return games.make_hard_games(article, self.ctx, self.budget, random.Random(5), fetch=lambda url: ARTICLE_TEXT)

    def sent(self, endpoint, action):
        return [p for e, p in self.posted if (e, p['action']) == (endpoint, action)]

    def test_hard_set(self):
        self.assertTrue(self.make())
        self.assertEqual(self.sent('trivia.php', 'reject'), [])
        trivia, = self.sent('trivia.php', 'add')
        self.assertEqual((trivia['difficulty'], trivia['options'][trivia['answer_index']]), ('hard', 'A car park'))
        self.assertIn('What did the town plant?', self.prompts[0])
        words = {w['word']: w for w in self.sent('words.php', 'add')[0]['words']}
        self.assertEqual([w for w in words if words[w].get('article_url')], ['grower'])
        self.assertNotIn('garden', words)  # offered for the grid, but too long for it
        grid, = self.sent('crosswords.php', 'add')
        self.assertEqual((grid['difficulty'], grid['size'], len(grid['grid'])), ('hard', 7, 7))
        bank = {w for w, k in self.known.items() if k['status'] == 'live'}
        self.assertEqual(cw.validate_grid(grid['grid'], bank), [])
        self.assertEqual(len(grid['clues']), len(cw.number_entries(grid['grid'])))
        self.assertEqual(sum('article_url' in c for c in grid['clues']), 1)
        self.assertLessEqual(self.budget.calls, games.HARD_CALLS)
        self.assertNotIn('children now climb', str(self.posted))

    def test_only_what_is_missing(self):
        self.make(needs=('word',))
        self.assertEqual({(e, p['action']) for e, p in self.posted}, {('words.php', 'add')})
        self.assertNotIn('"trivia"', self.prompts[0])

    def test_missing_verdict_is_asked_for_again(self):
        answers = [lambda p: {'words': self.agree(p)['words']}, self.agree]
        self.checker = lambda p: answers.pop(0)(p)
        self.make()
        self.assertEqual(len(self.sent('trivia.php', 'add')), 1)
        self.assertEqual(len(self.sent('crosswords.php', 'add')), 1)
        self.assertLessEqual(self.budget.calls, games.HARD_CALLS)

    def test_a_question_the_headline_answers_is_turned_down(self):
        spot = lambda p: {'answer_index': int(re.search(r'^(\d): A car park$', p, re.M)[1]), 'confidence': 'sure'}
        fake = games.call_json
        games.call_json = lambda m, p, *a, **k: spot(p) if 'only this news headline' in p else fake(m, p, *a, **k)
        self.make(needs=('trivia',))
        self.assertEqual(self.sent('trivia.php', 'add'), [])
        self.assertIn('headline', self.sent('trivia.php', 'reject')[0]['reason'])

    def test_the_next_question_is_used_when_the_first_fails(self):
        self.extra_trivia = [{'question': 'What did the town plant?', 'options': ['An orchard', 'A lawn', 'A hedge', 'A maze'],
                              'answer_index': 0, 'explanation': 'x', 'support': 'not in the article at all, sorry'}]
        self.make(needs=('trivia',))
        self.assertEqual(self.sent('trivia.php', 'add')[0]['question'], 'What stood where the trees now grow?')

    def test_another_question_is_tried_when_the_checker_says_no(self):
        self.extra_trivia = [{'question': 'Who shared the fruit?', 'options': ['Neighbours', 'Teachers', 'Bakers', 'Farmers'],
                              'answer_index': 0, 'explanation': 'Together.',
                              'support': 'Neighbours planted forty fruit trees where cars used to idle.'}]
        agree = self.agree
        self.checker = lambda p: agree(p) if 'A car park' in p else {
            'words': {}, 'trivia': {'options': ['right'] * 4, 'stated': True, 'problems': []}}
        self.make(needs=('trivia',))
        self.assertEqual(self.sent('trivia.php', 'add')[0]['question'], 'What stood where the trees now grow?')
        self.assertEqual(self.sent('trivia.php', 'reject'), [])
        self.assertLessEqual(self.budget.calls, games.HARD_CALLS)

    def test_a_summary_is_too_short_for_hard_trivia(self):
        article = {'id': 1, 'url': 'https://ex.com/o', 'title': 'Town plants orchard', 'summary': ARTICLE_TEXT[:400],
                   'needs': {'hard_trivia': True, 'hard_word': True, 'hard_crossword': False}}
        games.make_hard_games(article, {'dictionary': DICT, 'hard_dictionary': DICT6, 'known': self.known, 'recent': set()},
                              games.Budget(20, 600), random.Random(5), fetch=lambda url: '')
        self.assertEqual({(e, p['action']) for e, p in self.posted}, {('words.php', 'add')})

    def test_a_failure_after_a_missing_verdict_is_still_recorded(self):
        answers = [lambda p: {'words': {}}, lambda p: {'trivia': {'options': ['wrong'] * 4, 'stated': True, 'problems': []}}]
        self.checker = lambda p: answers.pop(0)(p)
        self.make(needs=('trivia',))
        self.assertEqual(len(self.sent('trivia.php', 'reject')), 1)

    def test_two_failures_are_one_hard_reject(self):
        self.checker = lambda p: {**self.agree(p), 'words': {}, 'trivia': {'options': ['right'] * 4, 'stated': True, 'problems': []}}
        self.known = {}
        self.make()
        reject, = self.sent('trivia.php', 'reject')
        self.assertEqual((reject['difficulty'], reject['stage']), ('hard', 'checker'))
        self.assertIn('word:', reject['reason'])
        self.assertIn('crossword:', reject['reason'])

    def test_running_out_records_nothing(self):
        self.assertFalse(self.make(budget=games.Budget(games.HARD_CALLS - 1, 600)))
        self.assertFalse(self.make(budget=games.Budget(50, -1)))
        budget = games.Budget(50, 600)
        self.checker = lambda p: setattr(budget, 'deadline', 0) or {}
        self.assertFalse(self.make(budget=budget))
        self.assertEqual(self.posted, [])

    def run_with(self, articles, max_calls=200):
        fake_api, order = games.api, []

        def listing(url, key, payload, dry_run=False):
            if payload['action'] == 'pending':
                self.pending = payload
                return {'articles': articles}
            if payload['action'] == 'known':
                return {'words': [{'word': w, **k} for w, k in self.known.items()]}
            order.append((payload.get('difficulty', 'easy'), payload['action'], payload.get('article_url')))
            return fake_api(url, key, payload, dry_run)
        saved = {k: getattr(games, k) for k in ('OPENROUTER_API_KEY', 'NEWS_API_URL', 'WORDS_API_KEY', 'TRIVIA_API_KEY',
                                                'fetch_article_text', 'MAX_CALLS_PER_RUN', 'Budget')}
        self.fetched = []
        try:
            for k in ('OPENROUTER_API_KEY', 'NEWS_API_URL', 'WORDS_API_KEY', 'TRIVIA_API_KEY'):
                setattr(games, k, 'x')
            games.api = listing
            games.fetch_article_text = lambda url: self.fetched.append(url) or ARTICLE_TEXT
            games.Budget = lambda: saved['Budget'](max_calls, 600)
            return games.run(), order
        finally:
            games.api = fake_api
            for k, v in saved.items():
                setattr(games, k, v)

    def test_run_makes_every_easy_game_first(self):
        needs = {'trivia': True, 'word': False, 'crossword': False, 'hard_trivia': True, 'hard_word': False, 'hard_crossword': False}
        articles = [{'id': i, 'url': f'https://ex.com/{i}', 'title': f'T{i}', 'needs': dict(needs)} for i in (1, 2)]
        out, order = self.run_with(articles)
        self.assertIs(self.pending['hard'], True)
        self.assertEqual([d for d, a, _ in order], ['easy', 'easy', 'hard', 'hard'])
        self.assertEqual(sorted(self.fetched), ['https://ex.com/1', 'https://ex.com/2'])  # once each
        self.assertEqual((out['stories'], out['hard_stories']), (2, 2))
        # With room for the easy games alone, that is all it makes.
        for a in articles:
            a.pop('easy_question', None)
        out, order = self.run_with(articles, max_calls=8)
        self.assertEqual([d for d, *_ in order], ['easy', 'easy'])

    def test_an_unreadable_word_bank_costs_no_story_a_try(self):
        self.known = None
        articles = [{'id': 1, 'url': 'https://ex.com/1', 'title': 'T1', 'needs': {'trivia': True, 'word': True, 'crossword': True}}]
        fake = games.api
        games_api = lambda url, key, payload, dry_run=False: \
            {'articles': articles} if payload['action'] == 'pending' else self.posted.append(payload)
        saved = {k: getattr(games, k) for k in ('OPENROUTER_API_KEY', 'NEWS_API_URL', 'WORDS_API_KEY', 'TRIVIA_API_KEY')}
        try:
            for k in saved:
                setattr(games, k, 'x')
            games.api = games_api
            self.assertEqual(games.run(), {'stories': 0, 'calls': 0})
        finally:
            games.api = fake
            for k, v in saved.items():
                setattr(games, k, v)
        self.assertEqual([p['action'] for p in self.posted], ['known'])

    def test_clues_in_the_wrong_shape_are_no_clues(self):
        for reply in (None, {}, {'clues': ['a', 'b']}, {'clues': 'x'}):
            self.assertEqual(games.clues_in(reply), {})
        self.assertFalse(games.clue_ok(['A flower'], 'bloom'))

    def hard_stories(self, n):
        needs = {k: k.startswith('hard_') for k in ('trivia', 'word', 'crossword', 'hard_trivia', 'hard_word', 'hard_crossword')}
        return [{'id': i, 'url': f'https://ex.com/{i}', 'title': f'T{i}', 'needs': dict(needs)} for i in range(1, n + 1)]

    def failing(self, times):
        """A checker that passes nothing the first `times` it is asked."""
        self.known.clear()  # no bank, so no crossword either
        left = [times]

        def checker(prompt):
            left[0] -= 1
            if left[0] >= 0:
                return {'trivia': {'options': ['wrong'] * 4, 'stated': True, 'problems': []}, 'words': {}}
            return self.agree(prompt)
        self.checker = checker

    def test_one_story_in_four_gets_a_hard_game(self):
        for stories, first_round_fails, want in ((8, 8, 2), (5, 5, 2), (1, 1, 1), (8, 10, 2)):
            with self.subTest(stories=stories, fails=first_round_fails):
                self.failing(first_round_fails)
                self.posted.clear()
                self.run_with(self.hard_stories(stories))
                made = {p['article_url'] for p in self.sent('trivia.php', 'add')}
                self.assertEqual(len(made), want)
                # Further tries in the same run are not counted against a story.
                rejects = [p['article_url'] for p in self.sent('trivia.php', 'reject')]
                self.assertEqual(len(rejects), len(set(rejects)))

    def test_no_more_tries_than_needed(self):
        self.run_with(self.hard_stories(4))
        self.assertEqual(sum('You make the HARD games' in p for p in self.prompts), 4)
        self.failing(10 ** 6)
        self.prompts.clear()
        self.run_with(self.hard_stories(2))
        self.assertEqual(sum('You make the HARD games' in p for p in self.prompts), 2 * games.HARD_TRIES)

    def solver(self, wrong):
        """A solver that never gets the words wrong(answers) picks."""
        call = games.call_json

        def fake(model, prompt, *a, **k):
            reply = call(model, prompt, *a, **k)
            if 'Solve these crossword clues' in prompt:
                reply['answers'] = ['no' if w in wrong(reply['answers']) else w for w in reply['answers']]
            return reply
        games.call_json = fake

    def test_a_word_nobody_solves_is_swapped_out(self):
        stuck = []

        def wrong(answers):
            if not stuck:
                stuck.append(next(w for w in answers if w != 'bloom'))
            return stuck
        self.solver(wrong)
        self.make(needs=('crossword',), budget=games.Budget(50, 600))
        grid, = self.sent('crosswords.php', 'add')
        self.assertNotIn(stuck[0], {e['answer'] for e in cw.number_entries(grid['grid'])})
        self.assertEqual(self.ctx['hard_unsolved'], set(stuck))
        asked = [set(re.findall(r'^- ([a-z]+) \(', p, re.M)) for p in self.prompts if 'for a big crossword' in p]
        self.assertEqual(len(asked), 2)
        self.assertFalse(asked[0] & asked[1])  # solved words keep their clue

    def test_a_useless_solver_blames_no_words(self):
        self.solver(lambda answers: answers)
        self.make(needs=('crossword',), budget=games.Budget(50, 600))
        self.assertEqual(self.sent('crosswords.php', 'add'), [])
        self.assertEqual(self.ctx['hard_unsolved'], set())
        self.assertEqual(sum('for a big crossword' in p for p in self.prompts), games.HARD_GRIDS)
        self.assertEqual(len(self.sent('trivia.php', 'reject')), 1)

    def test_an_api_without_hard_games_gets_none(self):
        out, order = self.run_with([{'id': 1, 'url': 'https://ex.com/1', 'title': 'T',
                                     'needs': {'trivia': True, 'word': False, 'crossword': False}}])
        self.assertEqual((out['hard_stories'], {d for d, *_ in order}), (0, {'easy'}))


if __name__ == '__main__':
    unittest.main()
