"""Bright Spots, part two: Signs of Progress, the rich-text intro and the
calendar's drafts. Run with: python -m unittest discover tests
Nothing here touches the network."""

import os
import sys
import json
import datetime
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import progress     # noqa: E402
import newsletter   # noqa: E402
from test_newsletter import NEWS, _draft   # noqa: E402

TODAY = datetime.date(2026, 12, 16)
SPEC = {m["id"]: m for m in progress.METRICS}


def yearly(start, values):
    return [(start + i, v) for i, v in enumerate(values)]


class EvaluateTests(unittest.TestCase):
    def test_steady_fall_passes_over_the_fixed_window(self):
        s = yearly(1995, [90 - i * 2 for i in range(31)])          # 1995–2025
        win, why = progress.evaluate(s, SPEC["child_mortality"], TODAY)
        self.assertIsNone(why)
        self.assertEqual(win[0][0], 2000)                          # since 2000, always
        self.assertEqual(win[-1][0], 2025)

    def test_current_year_is_never_counted(self):
        s = yearly(2000, [50 - i for i in range(27)])              # runs to 2026
        win, _ = progress.evaluate(s, SPEC["child_mortality"], TODAY)
        self.assertEqual(win[-1][0], 2025)

    def test_latest_figure_turning_back_fails(self):
        s = yearly(2000, [50 - i for i in range(24)] + [40])       # 2024 jumps back up
        win, why = progress.evaluate(s, SPEC["child_mortality"], TODAY)
        self.assertIsNone(win)
        self.assertIn("turned back", why)

    def test_old_data_fails(self):
        s = yearly(1990, [50 - i for i in range(30)])              # ends 2019
        self.assertIsNone(progress.evaluate(s, SPEC["child_mortality"], TODAY)[0])

    def test_spike_in_the_middle_fails_the_trend(self):
        # NYC-like: 346 → 277 over ten years, but a big rise in between.
        s = yearly(2015, [346, 332, 278, 300, 303, 456, 476, 433, 385, 363, 277])
        win, why = progress.evaluate(s, SPEC["city_homicides"], TODAY)
        self.assertIsNone(win)
        self.assertIn("trend", why)

    def test_inflation_must_come_back_toward_two_percent(self):
        months = [f"{2023 + (i // 12)}-{i % 12 + 1:02d}" for i in range(47)]   # to 2026-11
        good = [(m, 8 - i * 0.13) for i, m in enumerate(months)]
        good = [(m, max(v, 2.1)) for m, v in good]
        self.assertIsNotNone(progress.evaluate(good, SPEC["inflation"], TODAY)[0])
        rising = good[:-5] + [(m, 2.1 + i * 0.5) for i, (m, _) in enumerate(good[-5:])]
        self.assertIsNone(progress.evaluate(rising, SPEC["inflation"], TODAY)[0])

    def test_second_source_disagreeing_drops_a_chart(self):
        win = yearly(2000, [50, 45, 40, 35])
        self.assertIsNone(progress.contradicted(win, {2003: 35.5}, SPEC["child_mortality"]))
        self.assertIn("disagrees", progress.contradicted(win, {2003: 45}, SPEC["child_mortality"]))
        self.assertIn("newer", progress.contradicted(win, {2004: 40}, SPEC["child_mortality"]))


def cand(mid, key, world=False, group=None):
    spec = SPEC[mid]
    win = yearly(2015, [10, 9, 8, 7, 6])
    c = progress.build_candidate(spec, key, "Place" if not world else "worldwide", win, TODAY)
    if group:
        c["group"] = group
    return c


class PickTests(unittest.TestCase):
    def setUp(self):
        self.cands = ([cand("hdi", k) for k in ("USA", "KEN", "IND", "BRA", "FRA")]
                      + [cand("hdi", "WLD", True), cand("solar_prices", "WLD", True),
                         cand("homicide_rate", "JPN"), cand("electrification", "KEN"),
                         cand("child_mortality", "WLD", True), cand("conflicts", "Europe (UCDP)")])

    def test_three_kinds_and_one_worldwide(self):
        for d in ("2027-01-02", "2027-01-09", "2027-01-16", "2027-01-23"):
            items, alts = progress.pick(self.cands, d)
            self.assertEqual(len(items), 3)
            self.assertTrue(any(c["world"] for c in items))
            self.assertEqual(len({c["group"] for c in items}), 3)
            self.assertTrue(set(c["id"] for c in alts).isdisjoint(c["id"] for c in items))

    def test_nothing_used_within_the_month_comes_back(self):
        used = [c["id"] for c in self.cands if c["world"]][:2]
        for d in ("2027-01-02", "2027-01-09"):
            items, alts = progress.pick(self.cands, d, used_keys=used)
            self.assertTrue(set(used).isdisjoint(c["id"] for c in items + alts))

    def test_no_worldwide_chart_means_no_section(self):
        self.assertEqual(progress.pick([c for c in self.cands if not c["world"]], "2027-01-02"), ([], []))

    def test_same_issue_picks_the_same(self):
        self.assertEqual(progress.pick(self.cands, "2027-01-02"), progress.pick(self.cands, "2027-01-02"))


class LineTests(unittest.TestCase):
    def test_generated_line_numbers_all_check_out(self):
        for mid in ("child_mortality", "life_expectancy", "electrification", "hdi", "homicide_rate", "solar_prices"):
            c = cand(mid, "WLD", True)
            self.assertEqual(progress.unverified_numbers(c["line"], c), [], c["line"])

    def test_a_made_up_number_is_caught(self):
        c = cand("child_mortality", "WLD", True)
        self.assertEqual(progress.unverified_numbers("Child deaths down 75% since 2015", c), ["75"])

    def test_custom_chart_needs_source_link_and_points(self):
        ok = {"line": "Trains on time: 80% → 95%", "source": "Rail office", "url": "https://rail.example/stats",
              "points": [["2015", 80], ["2025", "95"]], "world": False}
        self.assertIsNotNone(progress.custom_item(ok))
        for bad in ({**ok, "url": "javascript:x"}, {**ok, "source": ""}, {**ok, "points": [["2015", 80]]}):
            self.assertIsNone(progress.custom_item(bad))

    def test_chart_png(self):
        png = progress.chart_png([5, 4, 4.5, 3, 2])
        self.assertTrue(png.startswith(b"\x89PNG"))


class RecheckTests(unittest.TestCase):
    def test_failing_chart_is_swapped_for_an_alternate(self):
        items = [cand("child_mortality", "WLD", True), cand("hdi", "KEN"), cand("homicide_rate", "JPN")]
        alts = [cand("solar_prices", "WLD", True)]
        bad = yearly(2000, [50 - i for i in range(25)] + [60])
        data = {"child_mortality": {"WLD": bad}, "hdi": {"KEN": [(y, 0.5 + (y - 2000) / 100) for y in range(2000, 2026)]},
                "homicide_rate": {"JPN": yearly(2014, [1.0 - i * 0.05 for i in range(12)])},
                "solar_prices": {"WLD": yearly(2014, [3 - i * 0.25 for i in range(12)])}}
        specs = [{**m, "fetch": (lambda mid=m["id"]: data.get(mid, {}))} for m in progress.METRICS]
        with mock.patch.object(progress, "METRICS", specs):
            out = progress.recheck(items, alts, TODAY, log=lambda *a: None)
        ids = [c["id"] for c in out]
        self.assertNotIn("child_mortality:WLD", ids)
        self.assertIn("solar_prices:WLD", ids)
        self.assertEqual(len(out), 3)

    def test_region_chart_kept_when_main_source_is_down(self):
        # The stand-in source has no World Bank regions: that's "can't tell".
        items = [cand("child_mortality", "SSF")]

        def down():
            raise RuntimeError("World Bank down")
        specs = [{**m, "fetch": down, "fallback": {**m["fallback"], "fetch": lambda: {"WLD": []}}}
                 if m["id"] == "child_mortality" else m for m in progress.METRICS]
        with mock.patch.object(progress, "METRICS", specs):
            out = progress.recheck(items, [], TODAY, log=lambda *a: None)
        self.assertEqual([c["id"] for c in out], ["child_mortality:SSF"])


def with_progress(draft=None):
    d = draft or _draft()
    items = [cand("child_mortality", "WLD", True), cand("hdi", "KEN"), cand("homicide_rate", "JPN")]
    d["progress"] = {"heading": "Signs of Progress", "items": items,
                     "alternates": [cand("solar_prices", "WLD", True), cand("electrification", "KEN")]}
    for c in items:
        c["chart_url"] = "https://rally.news/api/brightspots.php?action=chart&id=" + "a" * 64
    return d


class ProgressEditTests(unittest.TestCase):
    def test_swap_reword_and_custom(self):
        d = with_progress()
        e = {"progress": {"heading": "Good trends", "items": [
            {"ref": "solar_prices:WLD", "line": "Solar is far cheaper than in 2015"},
            {"ref": "hdi:KEN", "line": "Kenya’s HDI is up 400%"},          # a made-up number
            {"ref": "custom", "line": "Trains on time: 80% → 95%", "source": "Rail office",
             "url": "https://rail.example", "points": [["2015", 80], ["2025", 95]], "world": False},
        ]}}
        out = newsletter.apply_edits(d, e)
        p = out["progress"]
        self.assertEqual(p["heading"], "Good trends")
        self.assertEqual([c["id"].split(":")[0] for c in p["items"]], ["solar_prices", "hdi", "custom"])
        self.assertEqual(p["items"][0]["line"], "Solar is far cheaper than in 2015")
        self.assertEqual(p["items"][1]["line"], d["progress"]["items"][1]["line"])   # kept the drafted one
        html_out = newsletter.render_html(out)
        self.assertIn("Trains on time", html_out)
        self.assertIn("Rail office", html_out)
        self.assertNotIn("custom", html_out.lower().replace("customize", ""))       # not marked differently

    def test_no_worldwide_chart_keeps_the_drafted_ones(self):
        d = with_progress()
        e = {"progress": {"items": [{"ref": "hdi:KEN"}, {"ref": "electrification:KEN"}, {"ref": "homicide_rate:JPN"}]}}
        out = newsletter.apply_edits(d, e)
        self.assertEqual(out["progress"]["items"], d["progress"]["items"])

    def test_section_sits_between_intro_and_featured(self):
        out = newsletter.render_html(with_progress())
        i_intro = out.index("AI intro.")
        i_prog = out.index("Signs of Progress")
        i_feat = out.index(NEWS[0]["title"])
        self.assertTrue(i_intro < i_prog < i_feat)
        self.assertEqual(out.count('action=chart&amp;id='), 3)
        self.assertIn('alt="Deaths of children under five worldwide', out)


class RichIntroTests(unittest.TestCase):
    def test_sanitizer(self):
        h = newsletter.rich_html('<p onclick="x">Hi <b>you</b> <a href="javascript:alert(1)">bad</a> '
                                 '<a href="https://ok.example">ok</a></p><script>alert(1)</script>'
                                 '<div>Second</div><img src=x><ul><li>One</li></ul>')
        self.assertEqual(h, '<p>Hi <b>you</b> bad <a href="https://ok.example">ok</a></p>'
                            '<p>Second</p><ul><li>One</li></ul>')

    def test_edited_intro_renders_paragraphs_and_links(self):
        out = newsletter.apply_edits(_draft(), {"intro_html": "<p>One</p><p>Two <a href='https://x.example'>link</a></p>"})
        self.assertEqual(out["intro"], "One Two link")
        html_out = newsletter.render_html(out)
        self.assertIn(">One</p>", html_out)
        self.assertIn('href="https://x.example" class="dm-g"', html_out)

    def test_check_keeps_formatting(self):
        d = _draft()
        edited = newsletter.apply_edits(d, {"intro_html": "<p>Its <b>grate</b>.</p>"})

        def fake(fix):
            def f(prompt, max_tokens, temperature, validate):
                payload = json.loads(prompt[prompt.index("{"):])
                return validate(json.dumps({k: fix(v) for k, v in payload.items()})), "mistral"
            return f

        with mock.patch.object(newsletter, "ai_with_model", fake(lambda v: v.replace("Its <b>grate</b>", "It’s <b>great</b>"))):
            out, _ = newsletter.check_issue(edited, d)
        self.assertEqual(out["intro_html"], "<p>It’s <b>great</b>.</p>")
        # A "fix" that drops the bold is refused.
        with mock.patch.object(newsletter, "ai_with_model", fake(lambda v: v.replace("Its <b>grate</b>", "It’s great"))):
            out, _ = newsletter.check_issue(edited, d)
        self.assertEqual(out["intro_html"], "<p>Its <b>grate</b>.</p>")

    def test_check_never_changes_a_charts_numbers(self):
        d = with_progress()
        e = {"progress": {"items": [{"ref": c["id"], "line": c["line"] + " "} for c in d["progress"]["items"]]}}
        edited = newsletter.apply_edits(d, e)
        edited["progress"]["items"][0]["line"] = "Child deths worldwide: down 52% since 2000"

        def f(prompt, max_tokens, temperature, validate):
            payload = json.loads(prompt[prompt.index("{"):])
            return validate(json.dumps({k: v.replace("deths", "deaths").replace("52", "53") for k, v in payload.items()})), "m"

        with mock.patch.object(newsletter, "ai_with_model", f):
            out, _ = newsletter.check_issue(edited, d)
        self.assertEqual(out["progress"]["items"][0]["line"], "Child deths worldwide: down 52% since 2000")


class DraftRunTests(unittest.TestCase):
    """The draft job: Friday's automatic draft, and the calendar's requests."""

    def run_draft(self, rows, requests, requests_only=False):
        calls = []

        def fake(method, action, **data):
            calls.append((action, data.get("issue_date"), data.get("draft_source"), data.get("story_mode")))
            if action == "issue":
                return 200, {"issue": rows.get(data["issue_date"])}
            if action == "claim_drafts":
                return 200, {"requests": requests}
            if action == "used":
                return 200, {"stories": [], "progress": []}
            return 200, {"success": True}

        composed = []

        def compose(issue_date, story_mode="week", theme="", used=None):
            composed.append((str(issue_date), story_mode, theme))
            return _draft()

        with mock.patch.object(newsletter, "BRIGHTSPOTS_API_KEY", "k"), \
             mock.patch.object(newsletter, "bs_api", fake), \
             mock.patch.object(newsletter, "compose_issue", compose), \
             mock.patch.object(newsletter, "REQUESTS_ONLY", requests_only), \
             mock.patch.object(newsletter, "issue_date_for", lambda mode, now=None: datetime.date(2026, 12, 19)):
            newsletter.run_draft()
        return composed, calls

    def test_friday_drafts_tomorrow_and_requests(self):
        composed, calls = self.run_draft({}, [{"issue_date": "2027-01-09", "story_mode": "theme", "theme": "Oceans"}])
        self.assertEqual(composed, [("2026-12-19", "week", ""), ("2027-01-09", "theme", "Oceans")])
        drafts = [c for c in calls if c[0] == "draft"]
        self.assertEqual([(c[1], c[2]) for c in drafts], [("2026-12-19", "auto"), ("2027-01-09", "studio")])

    def test_friday_leaves_a_studio_draft_alone(self):
        rows = {"2026-12-19": {"draft": {"x": 1}, "replaceable": True, "draft_source": "studio"}}
        composed, _ = self.run_draft(rows, [])
        self.assertEqual(composed, [])

    def test_requests_only(self):
        composed, _ = self.run_draft({}, [{"issue_date": "2027-01-02", "story_mode": "evergreen", "theme": None}],
                                     requests_only=True)
        self.assertEqual(composed, [("2027-01-02", "evergreen", "")])


if __name__ == "__main__":
    unittest.main()
