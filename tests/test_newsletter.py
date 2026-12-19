"""Bright Spots themed sections and Around The World. Run with:
python -m unittest discover tests
"""

import os
import random
import sys
import json
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import newsletter  # noqa: E402


def art(title, category="world", summary="A nice thing happened.", region=None, **kw):
    a = {"title": title, "category": category, "summary": summary,
         "url": f"https://example.com/{title.replace(' ', '-')}", "source": "Example"}
    if region:
        a["region"] = region
    a.update(kw)
    return a


NEWS = [
    art("Puppy rescued from well", "entertainment", "A dog was saved by firefighters."),
    art("Couple marries after 60 years", "entertainment", "Love story of high school sweethearts."),
    art("Wind power record in Denmark", "climate", "Renewable energy hits new high.", region="Europe"),
    art("Senate passes bipartisan bill", "politics", "A new law gets broad support.", region="North America"),
    art("Museum opens craft exhibit", "arts", "Pottery and knitting on show."),
    art("Kenya plants a million trees", "climate", "Forest restoration.", region="Africa"),
    art("Japan robot helps elderly", "ai", "Tech innovation in care homes.", region="Asia"),
    art("Brazil reef recovers", "climate", "Coral reef restoration.", region="South America"),
    art("Kiwi bird numbers rise", "climate", "Wildlife in New Zealand.", region="Oceania"),
    art("Original piece", "world", "Staff written.", rally_originals="1"),
]


def failing_ai(*a, **k):
    raise RuntimeError("no network")


class ThemedTests(unittest.TestCase):
    def test_fallback_picks_three_distinct_articles(self):
        with mock.patch.object(newsletter, "ai", failing_ai):
            out = newsletter.pick_themed(NEWS, exclude=set(), rng=random.Random(1))
        self.assertEqual(len(out), 3)
        self.assertEqual(len({t for t, _ in out}), 3)
        self.assertEqual(len({id(a) for _, a in out}), 3)
        for theme, _ in out:
            self.assertIn(theme, newsletter.THEMES)
        self.assertNotIn("Original piece", [a["title"] for _, a in out])

    def test_ai_picks_are_used(self):
        rng = random.Random(3)
        chosen = random.Random(3).sample(list(newsletter.THEMES), len(newsletter.THEMES))[:3]
        reply = '{"%s": 1, "%s": 2, "%s": 5}' % tuple(chosen)
        with mock.patch.object(newsletter, "ai", lambda *a, **k: reply):
            out = newsletter.pick_themed(NEWS, exclude=set(), rng=rng)
        self.assertEqual([t for t, _ in out], chosen)
        self.assertEqual([a["title"] for _, a in out],
                         ["Puppy rescued from well", "Couple marries after 60 years",
                          "Museum opens craft exhibit"])

    def test_excluded_articles_are_skipped(self):
        exclude = {a["url"] for a in NEWS[:5]}
        with mock.patch.object(newsletter, "ai", failing_ai):
            out = newsletter.pick_themed(NEWS, exclude=exclude, rng=random.Random(2))
        for _, a in out:
            self.assertNotIn(a["url"], exclude)


class WorldTests(unittest.TestCase):
    def test_stored_regions_fill_every_region_without_ai(self):
        with mock.patch.object(newsletter, "ai", failing_ai):
            out = newsletter.pick_world(NEWS, exclude=set())
        self.assertEqual([r for r, _ in out], list(newsletter.REGIONS))
        for region, a in out:
            self.assertEqual(a["region"], region)

    def test_ai_cannot_contradict_stored_region(self):
        # AI puts the Denmark (Europe) story under Asia; it must be rejected and
        # Asia filled from the stored region instead.
        with mock.patch.object(newsletter, "ai", lambda *a, **k: '{"Asia": 3, "Europe": 3}'):
            out = dict(newsletter.pick_world(NEWS, exclude=set()))
        self.assertEqual(out["Asia"]["title"], "Japan robot helps elderly")
        self.assertEqual(out["Europe"]["title"], "Wind power record in Denmark")

    def test_ai_assigns_untagged_stories(self):
        news = [art("Story in Peru"), art("Story in India")]
        with mock.patch.object(newsletter, "ai",
                               lambda *a, **k: '{"South America": 1, "Asia": 2, "Europe": null}'):
            out = newsletter.pick_world(news, exclude=set())
        self.assertEqual([(r, a["title"]) for r, a in out],
                         [("South America", "Story in Peru"), ("Asia", "Story in India")])


class HtmlTests(unittest.TestCase):
    def test_sections_sit_between_cry_and_friends(self):
        themed = [("Stories of Love", NEWS[1])]
        world = [("Europe", NEWS[2])]
        cry = {"content": "Good things today.", "stories": []}
        friends = [{"name": "Friend", "link": "https://friend.example"}]
        out = newsletter.build_html(NEWS[0], NEWS[3:4], ["Label:"], "Intro", cry, friends, {},
                                    themed=themed, world=world)
        i_cry = out.index("Rallying Cry:")
        i_theme = out.index("Stories of Love")
        i_world = out.index("Around The World")
        i_friends = out.index("Friends of The Bright Spots")
        self.assertTrue(i_cry < i_theme < i_world < i_friends)
        self.assertIn("Love story of high school sweethearts.", out)
        self.assertIn(newsletter.reader_url("entertainment", NEWS[1]["title"]), out)

    def test_sections_left_out_when_empty(self):
        out = newsletter.build_html(NEWS[0], [], [], "Intro", None, [], {})
        self.assertNotIn(">Around The World<", out)


    def test_ai_notice_only_on_ai_version(self):
        draft = newsletter.issue_from_parts(NEWS[0], NEWS[3:4], ["Label:"], "Intro", None, [], {})
        self.assertIn("compiled by AI", newsletter.render_html(draft))
        edited = newsletter.apply_edits(draft, {})
        self.assertNotIn("compiled by AI", newsletter.render_html(edited))


def _draft():
    cry = {"content": "Good things this week.", "stories": []}
    friends = [{"name": "Friend", "link": "https://friend.example"}]
    return newsletter.issue_from_parts(
        NEWS[0], NEWS[3:5], ["For policy fans:", "Art lovers:"], "AI intro.", cry, friends, {},
        themed=[("Stories of Love", NEWS[1])], world=[("Europe", NEWS[2])],
        closing="AI closing.", issue_date=newsletter.datetime.date(2026, 12, 12))


class EditTests(unittest.TestCase):
    def test_edits_change_copy_but_never_links(self):
        draft = _draft()
        edits = {
            "subject": "My subject", "intro": "My intro.", "closing": "",
            "featured_title": "My headline", "more_heading": "Also lovely",
            "cry_content": "My cry.", "cry_note": "",
            "more": [{"label": "Hey:", "title": "New title", "url": "javascript:alert(1)"}],
            "themed": [{"theme": "Love!", "title": ""}],
            "world": [{"region": "Europa", "title": "Danish wind"}],
            "friends": [{"name": "New friend", "link": "https://new.example"},
                        {"name": "Bad", "link": "javascript:alert(1)"}],
        }
        out = newsletter.apply_edits(draft, edits)
        self.assertEqual(out["subject"], "My subject")
        self.assertEqual(out["closing"], "")          # optional: may be emptied
        self.assertEqual(out["themed"][0]["title"], draft["themed"][0]["title"])  # required: kept
        self.assertEqual(out["more"][0]["url"], draft["more"][0]["url"])
        self.assertEqual(out["more"][1], draft["more"][1])
        self.assertEqual(out["friends"], [{"name": "New friend", "link": "https://new.example"}])
        self.assertFalse(out["ai_notice"])
        html_out = newsletter.render_html(out)
        for text in ("My intro.", "My headline", "Also lovely", "My cry.", "Love!", "Europa:", "New friend"):
            self.assertIn(text, html_out)
        self.assertNotIn("AI closing.", html_out)
        self.assertNotIn("javascript:", html_out)
        self.assertEqual(draft["intro"], "AI intro.")   # the draft itself is untouched

    def test_braces_in_edits_cannot_reach_brevo_templating(self):
        out = newsletter.apply_edits(_draft(), {"intro": "{{ contact.EMAIL }}", "subject": "Hi {{ x }}"})
        rendered = newsletter.render_html(out)
        self.assertNotIn("{{ contact", rendered)
        self.assertEqual(rendered.count("{{"), 1)   # only Brevo's own {{ unsubscribe }}
        self.assertEqual(newsletter.safe_subject(out["subject"]), "Hi (( x ))")


class CheckTests(unittest.TestCase):
    def test_check_fixes_typos_and_rejects_rewrites(self):
        draft = _draft()
        edited = newsletter.apply_edits(draft, {"intro": "Its a grate week.",
                                                "featured_title": "A headlin"})
        fields = dict(newsletter._check_fields(edited, draft))
        # Unchanged publisher headlines are not sent to the check.
        self.assertNotIn(("more", 0, "title"), fields)
        self.assertIn(("featured", "title"), fields)

        def fake(prompt, max_tokens, temperature, validate):
            payload = json.loads(prompt[prompt.index("{"):])
            reply = {}
            for k, v in payload.items():
                if "Its a grate week." in v:    # the intro, as rich text
                    reply[k] = v.replace("Its a grate week.", "It’s a great week.")
                elif v == "A headlin":
                    reply[k] = "A completely different and much longer headline than before"
                else:
                    reply[k] = v
            return validate(json.dumps(reply)), "mistral"

        with mock.patch.object(newsletter, "ai_with_model", fake):
            out, model = newsletter.check_issue(edited, draft)
        self.assertEqual(model, "mistral")
        self.assertEqual(out["intro"], "It’s a great week.")
        self.assertEqual(out["featured"]["title"], "A headlin")   # rewrite refused

    def test_check_failure_sends_as_written(self):
        draft = _draft()
        edited = newsletter.apply_edits(draft, {"intro": "Typo'd intro"})
        with mock.patch.object(newsletter, "ai_with_model", mock.Mock(side_effect=RuntimeError("down"))):
            out, model = newsletter.check_issue(edited, draft)
        self.assertIsNone(model)
        self.assertEqual(out, edited)

    def test_model_fallback_order(self):
        calls = []

        def call(model, *a):
            calls.append(model)
            if model == newsletter.AI_MODELS[0]:
                raise RuntimeError("mistral down")
            return "ok"

        with mock.patch.object(newsletter, "_ai_call", call), \
             mock.patch.object(newsletter, "OPENROUTER_API_KEY", "k"):
            self.assertEqual(newsletter.ai("x"), "ok")
        self.assertEqual(calls, newsletter.AI_MODELS[:2])
        self.assertTrue(newsletter.AI_MODELS[0].startswith("mistralai/"))


class ScheduleTests(unittest.TestCase):
    def test_issue_dates(self):
        berlin = newsletter.TZ
        fri = newsletter.datetime.datetime(2026, 12, 11, 8, 0, tzinfo=berlin)
        sat = newsletter.datetime.datetime(2026, 12, 12, 11, 0, tzinfo=berlin)
        wed = newsletter.datetime.datetime(2026, 12, 9, 11, 0, tzinfo=berlin)
        self.assertEqual(str(newsletter.issue_date_for("draft", fri)), "2026-12-12")
        self.assertEqual(str(newsletter.issue_date_for("send", sat)), "2026-12-12")
        # A stray send on another day never uses up Saturday's issue.
        self.assertEqual(str(newsletter.issue_date_for("send", wed)), "2026-12-09")

    def test_week_of_news(self):
        now = newsletter.datetime.datetime(2026, 12, 11, 7, 0, tzinfo=newsletter.datetime.timezone.utc)
        news = [
            art("Old", timestamp="2026-12-01T10:00:00Z", positivity_score="9"),
            art("Mid", timestamp="2026-12-06T10:00:00Z", positivity_score="6"),
            art("New", timestamp="2026-12-10T10:00:00Z", positivity_score="8"),
            art("Undated"),
        ]
        out = [a["title"] for a in newsletter.week_of_news(news, now)]
        self.assertEqual(out, ["New", "Mid", "Undated"])


class TestSendOnce(unittest.TestCase):
    """A send whose record never reached rally.news must not go out twice."""

    def _row(self):
        draft = newsletter.issue_from_parts(NEWS[0], NEWS[1:3], ["A", "B"], "Hi", None, [], {})
        return {"issue_date": "2026-12-12", "status": "draft", "draft": draft}

    def _api(self, sent_status=200):
        calls = []

        def fake(method, action, **data):
            calls.append(action)
            if action in ("issue", "claim_send"):
                return 200, {"issue": self._row()}
            if action == "sent":
                return sent_status, {}
            return 200, {}
        return fake, calls

    def setUp(self):
        p = mock.patch.object(newsletter, "berlin_today", lambda: newsletter.datetime.date(2026, 12, 12))
        p.start()
        self.addCleanup(p.stop)

    def test_never_sends_on_another_day(self):
        fake, calls = self._api()
        with mock.patch.object(newsletter, "BRIGHTSPOTS_API_KEY", "k"), \
             mock.patch.object(newsletter, "bs_api", fake), \
             mock.patch.object(newsletter, "berlin_today", lambda: newsletter.datetime.date(2026, 12, 14)), \
             mock.patch.object(newsletter, "compose_issue") as compose, \
             mock.patch.object(newsletter, "send_campaign") as send:
            with self.assertRaises(SystemExit):
                newsletter.run_send()
        send.assert_not_called()
        compose.assert_not_called()
        self.assertEqual(calls, [])

    def test_skips_when_brevo_already_sent(self):
        fake, calls = self._api()
        with mock.patch.object(newsletter, "BRIGHTSPOTS_API_KEY", "k"), \
             mock.patch.object(newsletter, "bs_api", fake), \
             mock.patch.object(newsletter, "already_sent_campaign", return_value=77), \
             mock.patch.object(newsletter, "send_campaign") as send:
            newsletter.run_send()
        send.assert_not_called()
        self.assertIn("sent", calls)

    def test_failed_record_retries_then_stops_loudly(self):
        fake, calls = self._api(sent_status=500)
        with mock.patch.object(newsletter, "BRIGHTSPOTS_API_KEY", "k"), \
             mock.patch.object(newsletter, "bs_api", fake), \
             mock.patch.object(newsletter, "already_sent_campaign", return_value=None), \
             mock.patch.object(newsletter, "send_campaign", return_value=88) as send, \
             mock.patch.object(newsletter.time, "sleep"):
            with self.assertRaises(SystemExit):
                newsletter.run_send()
        send.assert_called_once()
        self.assertEqual(calls.count("sent"), 4)


if __name__ == "__main__":
    unittest.main()
