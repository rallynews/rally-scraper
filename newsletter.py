#!/usr/bin/env python3
"""
Bright Spots — the weekly newsletter for Rally News, sent every Saturday.

Philosophy: AI-compiled, NOT AI-generated. Real, human-written journalism that
the scraper surfaced over the past week is poured into a fixed template. An LLM
writes only small pieces of copy: the intro paragraph, the closing line and the
lead-in labels before each "More Good News" headline. It also picks (but never
writes) the featured story, the three randomly chosen themed sections (see
THEMES) and the one-per-region "Around The World" list. Everything else is real
article titles, summaries, the scraper's latest Rallying Cry, and the
newsletters listed in Studio ▸ Promotion ▸ Swaps ("Friends of The Bright Spots").

The week, run by cron-job.org through the GitHub API (see BRIGHTSPOTS-CRON.md):

  MODE=draft  Friday morning. Builds the AI version of Saturday's issue and
              stores it on rally.news (api/brightspots.php), where it appears in
              Studio ▸ Promotion ▸ Bright Spots with every piece of copy editable.
  MODE=check  Started by Studio when an editor submits, until Saturday 00:00
              Berlin time. Applies the edits, runs a spelling and grammar check
              (AI_MODELS, Mistral first) and stores the finished edited version.
  MODE=send   Saturday 11:00 Berlin time (the default mode). Sends the edited
              version if one was submitted in time — without the AI notice at
              the foot — or else the unedited AI version, with it. If the check
              never ran it runs here. A day's issue is only ever sent once.
  MODE=preview  Build the AI version and write newsletter_preview.html. Sends
              nothing and stores nothing. (DRY_RUN=1 does the same.)

Data source: the LIVE rally.news API (news.php / rallying-cry.php / friends.php),
NOT the committed JSON files in the repo (those are frozen snapshots).

Send: creates a Brevo "email campaign" and sends it immediately to the
BrightSpot list (ID 2).

Required environment variables (GitHub Actions secrets):
  NEWS_API_URL         e.g. https://rally.news/api/news.php  (base is derived from this)
  OPENROUTER_API_KEY   for the AI copy and the spelling check
  BREVO_API_KEY        for sending
  BRIGHTSPOTS_API_KEY  the shared key for api/brightspots.php (draft, check, send)

Optional:
  MODE                 draft | check | send | preview   (default: send)
  DRY_RUN=1            same as MODE=preview
"""

import os
import re
import sys
import html
import json
import copy
import random
import time
import datetime
import urllib.parse
from zoneinfo import ZoneInfo

import requests

# ─────────────────────────────────────────────────────────────────────────────
# Config
# ─────────────────────────────────────────────────────────────────────────────
NEWS_API_URL = os.environ.get("NEWS_API_URL", "https://rally.news/api/news.php")
API_BASE = NEWS_API_URL.rsplit("/", 1)[0]          # -> https://rally.news/api
NEWS_URL = f"{API_BASE}/news.php"
RALLYING_URL = f"{API_BASE}/rallying-cry.php"
FRIENDS_URL = f"{API_BASE}/friends.php"
BRIGHTSPOTS_URL = f"{API_BASE}/brightspots.php"
BRIGHTSPOTS_API_KEY = os.environ.get("BRIGHTSPOTS_API_KEY", "")

# Bright Spots runs on Berlin time: drafted Friday morning, editable until
# Saturday 00:00, sent Saturday 11:00. ZoneInfo handles CET/CEST.
TZ = ZoneInfo("Europe/Berlin")
# How far back the issue's stories reach. The API is newest-first, ~60 a day.
WEEK_DAYS = 7
NEWS_FETCH_LIMIT = 800
# How many "Friends of The Bright Spots" each issue shows, picked at random from
# the list so a long list rotates. Mirrors PER_ISSUE in Studio's swaps.js.
FRIENDS_PER_ISSUE = 3

# Themed sections: each issue picks THEMES_PER_ISSUE of these at random and
# fills each with the article that fits it best. The keywords/categories are
# only the fallback used when the AI pick is unavailable.
THEMES = {
    "Happy & Human": {
        "cats": {"world", "entertainment"},
        "kw": ["kindness", "volunteer", "community", "hero", "donat", "rescue", "helped",
               "neighbour", "neighbor", "stranger", "charity", "inspir"]},
    "Thriving Planet": {
        "cats": {"climate"},
        "kw": ["climate", "renewable", "solar", "wind power", "forest", "ocean", "reef",
               "conservation", "species", "emission", "restor", "rewild", "clean energy"]},
    "Politics Doesn't Have to be Scary": {
        "cats": {"politics"},
        "kw": ["bill", "law", "vote", "bipartisan", "council", "government", "senate",
               "parliament", "mayor", "policy", "election"]},
    "Stories of Love": {
        "cats": set(),
        "kw": ["love", "wedding", "married", "couple", "romance", "proposal", "anniversary",
               "sweetheart", "reunite"]},
    "Animals We Can't Get Enough Of": {
        "cats": set(),
        "kw": ["dog", "cat", "puppy", "kitten", "animal", "bird", "whale", "dolphin",
               "elephant", "panda", "otter", "zoo", "wildlife", "pet", "turtle", "bear"]},
    "The Religious Spirit": {
        "cats": {"religion"},
        "kw": ["church", "faith", "pope", "mosque", "temple", "prayer", "spiritual",
               "religious", "synagogue", "monk", "pilgrim"]},
    "The Opportunities of Tech": {
        "cats": {"ai", "transportation"},
        "kw": ["ai", "robot", "tech", "app", "software", "innovation", "startup", "electric",
               "battery", "breakthrough", "space", "satellite"]},
    "World Peace": {
        "cats": {"world"},
        "kw": ["peace", "ceasefire", "treaty", "agreement", "reconcil", "diplomac", "truce",
               "talks", "cooperation", "refugee"]},
    "Arts and Crafts": {
        "cats": {"arts"},
        "kw": ["art", "artist", "craft", "museum", "paint", "sculpt", "gallery", "exhibit",
               "knit", "pottery", "music", "theatre", "theater", "festival"]},
    "Family & Friends": {
        "cats": set(),
        "kw": ["family", "friend", "mother", "father", "mom", "dad", "grand", "sibling",
               "brother", "sister", "daughter", "son", "kids", "children", "baby"]},
}
THEMES_PER_ISSUE = 3

# "Around The World": one story per region. Same regions, in the same order, as
# source_directory.RALLY_REGIONS (the values the scraper stores in `region`).
REGIONS = ("North America", "South America", "Europe", "Africa", "Asia", "Oceania")

OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
# OpenRouter app attribution: https://openrouter.ai/docs/app-attribution
OPENROUTER_ATTRIBUTION = {"HTTP-Referer": "https://rally.news", "X-OpenRouter-Title": "Rally"}
BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "")
DRY_RUN = os.environ.get("DRY_RUN", "").strip() not in ("", "0", "false", "False")
MODE = (os.environ.get("MODE", "").strip().lower() or "send")
if DRY_RUN:
    MODE = "preview"

# Brevo
SENDER = {"name": "Rally News", "email": "brightspots@rally.news"}
LIST_ID = 2  # BrightSpot

# Brand / design
# The ONLY background colour in the email is the Rallying Cry box (BOX_BG).
# Everything else is transparent so the reader's email client theme shows through.
RALLY_GREEN = "#5A775E"
TEXT = "#1A1A1A"
MUTED = "#777777"
RULE = "#E5E5E5"
BOX_BG = "#EDF1ED"           # light green-grey, Rallying Cry box only
LOGO_URL = "https://rally.news/images/icons/brightspots.png"
HOME_URL = "https://rally.news/"
# /app sends iPhones to the App Store, Android to Google Play, and anyone else
# to the pitch page with both badges.
APP_URL = "https://rally.news/app"
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
SERIF = "Georgia,'Times New Roman',serif"
INCLUDE_FEATURED_IMAGE = False   # flip to True if you ever want the lead image

# Dark-mode equivalents (used in the @media CSS block only)
DM_TEXT = "#E8E8E8"
DM_MUTED = "#AAAAAA"
DM_GREEN = "#90C296"         # lighter green, legible on dark backgrounds
DM_BOX   = "#1E3020"         # dark green for the Rallying Cry box
DM_RULE  = "#3A3A3A"

# Same models, same order, as AI_MODELS in scraper.py: Mistral first, the rest
# only step in when the one before fails.
AI_MODELS = [
    "mistralai/mistral-small-3.2-24b-instruct",
    "google/gemini-2.0-flash-001",
    "openai/o1-mini",
    "openai/gpt-4o-mini",
    "meta-llama/llama-3.3-70b-instruct",
]
OR_MODEL = AI_MODELS[0]

# ─────────────────────────────────────────────────────────────────────────────
# Small helpers
# ─────────────────────────────────────────────────────────────────────────────
def clean(s: str) -> str:
    """For DISPLAY text: strip HTML tags, decode entities (twice, the data is
    sometimes double-escaped e.g. &amp;amp;), collapse whitespace."""
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(html.unescape(s))
    return re.sub(r"\s+", " ", s).strip()


def esc(s: str) -> str:
    """Escape for safe insertion into our HTML."""
    return (s.replace("&", "&amp;").replace("<", "&lt;")
             .replace(">", "&gt;").replace('"', "&quot;")
             .replace("{", "&#123;").replace("}", "&#125;"))


def reader_url(category: str, raw_title: str) -> str:
    """Build a rally.news Reader View URL. Mirrors EXACTLY how the live site
    encodes titles: decode entities once, replace spaces with '+', then
    percent-encode the whole thing (so a space becomes %2B).
    Verified against live homepage links."""
    title = html.unescape(raw_title or "")
    enc = urllib.parse.quote(title.replace(" ", "+"), safe="")
    return f"https://rally.news/categories/{category}/?article={enc}"


def get_json(url, **params):
    r = requests.get(url, params=params or None, timeout=30)
    r.raise_for_status()
    return r.json()


_SYSTEM_PROMPT = ("You are a concise editor for a positive-news email brand "
                  "called Bright Spots. Output ONLY what is asked — no preamble, "
                  "no markdown, no quotation marks around your answer.")


def _ai_call(model, prompt, max_tokens, temperature):
    r = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": f"Bearer {OPENROUTER_API_KEY}",
                 "Content-Type": "application/json",
                 **OPENROUTER_ATTRIBUTION},
        json={
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
        },
        timeout=60,
    )
    r.raise_for_status()
    out = (r.json()["choices"][0]["message"]["content"] or "").strip()
    if not out:
        raise ValueError("empty reply")
    return out


def ai_with_model(prompt, max_tokens=300, temperature=0.7, validate=None):
    """Try each of AI_MODELS in order; return (reply, model) from the first that
    answers (and whose reply `validate` accepts, when given — it may return a
    parsed value, which is then returned instead of the text). Raises when every
    model fails; callers catch and fall back so a flaky model never blocks a send."""
    if not OPENROUTER_API_KEY:
        raise RuntimeError("OPENROUTER_API_KEY not set")
    last = None
    for model in AI_MODELS:
        try:
            out = _ai_call(model, prompt, max_tokens, temperature)
            return (validate(out) if validate else out), model
        except Exception as e:
            print(f"[warn] model {model} failed: {e}", file=sys.stderr)
            last = e
    raise RuntimeError(f"all AI models failed: {last}")


def ai(prompt: str, max_tokens: int = 300, temperature: float = 0.7) -> str:
    """One piece of copy, Mistral first with the scraper's fallbacks behind it."""
    return ai_with_model(prompt, max_tokens, temperature)[0]


def parse_api_entry(entry):
    """The PHP backend may store the entire POSTed JSON payload as a single
    text string in the `content` column.  The AI model may also wrap the JSON
    in markdown code fences (```json ... ```), and the stored value may be
    truncated (MySQL field length limit).  Handle all three cases:
      1. Complete fenced JSON   → strip fences, json.loads, unpack
      2. Truncated fenced JSON  → strip opening fence only, regex-extract content
      3. Complete bare JSON     → json.loads, unpack
    """
    if not entry:
        return entry
    raw = entry.get("content", "")
    # Strip opening code fence regardless of whether the closing fence exists
    # (truncated content may be missing the closing fence)
    stripped = re.sub(r"^```(?:json)?\s*", "", raw.strip())
    stripped = re.sub(r"\s*```\s*$", "", stripped)  # closing fence if present

    if not stripped.startswith("{"):
        return entry

    # Fast path: complete, valid JSON
    try:
        inner = json.loads(stripped)
        if isinstance(inner, dict) and "content" in inner:
            return {
                "date": entry.get("date"),
                "timestamp": entry.get("timestamp"),
                "content": inner.get("content", ""),
                "stories": inner.get("stories") or entry.get("stories") or [],
            }
    except (json.JSONDecodeError, ValueError):
        pass

    # Slow path: JSON is truncated — regex-extract just the "content" value.
    # Pattern matches the string value of the "content" key, handling \" escapes.
    m = re.search(r'"content"\s*:\s*"((?:[^"\\]|\\.)*)"', stripped)
    if m:
        raw_val = m.group(1)
        try:
            # Decode JSON string escapes (\" → ", \n → newline, etc.)
            content_text = json.loads(f'"{raw_val}"')
        except (json.JSONDecodeError, ValueError):
            content_text = raw_val
        return {
            "date": entry.get("date"),
            "timestamp": entry.get("timestamp"),
            "content": content_text,
            "stories": entry.get("stories") or [],
        }

    return entry


# ─────────────────────────────────────────────────────────────────────────────
# Data selection
# ─────────────────────────────────────────────────────────────────────────────

# Category tiers used as a fallback when AI selection fails.
_FEATURED_TIER1 = {"world", "climate", "business", "ai"}
_FEATURED_TIER2 = {"politics", "transportation", "arts", "religion"}
# entertainment (sports lives here) is lowest priority for featured

# Broad interest clusters used to maximise diversity in the three "more" picks.
_MORE_CLUSTERS = [
    {"world", "climate", "politics"},
    {"business", "ai", "transportation"},
    {"entertainment", "arts", "religion"},
]


def _ai_pick_featured(candidates):
    """Ask the LLM to choose the best featured story from a shortlist.
    Returns the chosen article dict, or None on any failure."""
    lines = "\n".join(
        f"{i+1}. [{a.get('category', '')}] {clean(a.get('title', ''))}"
        for i, a in enumerate(candidates)
    )
    try:
        raw = ai(
            "From the numbered stories below choose the ONE that best fits as the "
            "featured story for an international positive-news email. "
            "Prioritise worldwide or international significance — climate, business, "
            "science, AI, or celebrity news. Avoid personal interest stories, local "
            "sports, recipes, or stories with only regional appeal. "
            "Reply with ONLY the number (e.g. ‘3’), nothing else.\n\n" + lines,
            max_tokens=10,
            temperature=0.2,
        )
        m = re.search(r"\d+", raw)
        if m:
            idx = int(m.group()) - 1
            if 0 <= idx < len(candidates):
                return candidates[idx]
    except Exception as e:
        print(f"[warn] featured AI selection failed: {e}", file=sys.stderr)
    return None


def _fallback_featured(candidates):
    """Rule-based featured pick when AI is unavailable: tier-1 categories first."""
    for tier in (_FEATURED_TIER1, _FEATURED_TIER2):
        for a in candidates:
            if a.get("category") in tier:
                return a
    return candidates[0]


def _parse_ts(value):
    """An API timestamp as an aware UTC datetime, or None if it can't be read."""
    if not value:
        return None
    try:
        ts = datetime.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=datetime.timezone.utc)
    return ts


def _score(a):
    try:
        return float(a.get("positivity_score"))
    except (TypeError, ValueError):
        return 0.0


def week_of_news(news, now=None, days=WEEK_DAYS):
    """The past `days` days of stories, strongest first.

    Bright Spots is weekly, so its picks span the whole week rather than the
    latest scrape. Stories are ordered by positivity_score (highest first; the
    sort is stable, so equal or missing scores keep the API's newest-first
    order). That ordering is what the pickers' shortlists (the first 15, 40 or
    80 stories) are cut from. A story whose timestamp can't be read is kept."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    cutoff = now - datetime.timedelta(days=days)
    keep = [a for a in news if (_parse_ts(a.get("timestamp")) or now) >= cutoff]
    return sorted(keep, key=lambda a: -_score(a))


def issue_date_for(mode, now=None):
    """The Saturday an issue belongs to, as a date (Berlin time).

    A draft is for the coming Saturday (tomorrow, on Friday). A send is always
    for today: on a Saturday that is the drafted issue; on any other day there
    is no draft, so a stray send still goes out unedited and can never use up
    the coming Saturday's issue."""
    today = (now or datetime.datetime.now(TZ)).astimezone(TZ).date()
    if mode == "draft":
        return today + datetime.timedelta(days=(5 - today.weekday()) % 7)
    return today


def pick_articles(news):
    """
    Featured: AI picks the most internationally significant story from up to 15
    candidates (prioritising climate, business, world, science/AI, celebrity);
    falls back to category-tier rules if the AI call fails.

    More: 3 additional articles chosen to span a wide range of reader interests.
    A cluster-based pass ensures one pick per broad theme (global affairs /
    economy+tech / culture+lifestyle), with fallback passes to top up to 3.
    """
    if not news:
        return None, []

    # Rally Originals are staff-written pieces, not scraped journalism — exclude
    # them from the newsletter's article picks entirely. The API returns this
    # flag as a string ("0"/"1") since the PHP backend uses emulated prepares,
    # so compare against the stringified value rather than Python truthiness.
    news = [a for a in news if str(a.get("rally_originals", 0)).strip() not in ("1", "true", "True")]
    if not news:
        return None, []

    candidates = [a for a in news if clean(a.get("summary") or a.get("content"))]
    if not candidates:
        candidates = list(news)

    featured = _ai_pick_featured(candidates[:15]) or _fallback_featured(candidates)

    used_cats = {featured.get("category")}
    pool = [a for a in news if a is not featured]
    more = []

    # First pass: one article per broad interest cluster
    for cluster in _MORE_CLUSTERS:
        if len(more) == 3:
            break
        for a in pool:
            if a in more:
                continue
            c = a.get("category")
            if c and c in cluster and c not in used_cats:
                more.append(a)
                used_cats.add(c)
                break

    # Second pass: any remaining unused category
    if len(more) < 3:
        for a in pool:
            if a in more:
                continue
            c = a.get("category")
            if c and c not in used_cats:
                more.append(a)
                used_cats.add(c)
            if len(more) == 3:
                break

    # Final fallback: any distinct article so the section is never short
    if len(more) < 3:
        for a in pool:
            if a not in more:
                more.append(a)
            if len(more) == 3:
                break

    return featured, more


def _is_original(a):
    return str(a.get("rally_originals", 0)).strip() in ("1", "true", "True")


def _summary(a):
    return clean(a.get("summary") or a.get("content") or "")


def _numbered(articles, with_region=False):
    lines = []
    for i, a in enumerate(articles):
        tag = f"[{a.get('category', '')}]"
        if with_region and a.get("region") in REGIONS:
            tag += f" [{a['region']}]"
        lines.append(f"{i+1}. {tag} {clean(a.get('title', ''))} — {_summary(a)[:160]}")
    return "\n".join(lines)


def _ai_json(prompt, max_tokens=200):
    raw = ai(prompt, max_tokens=max_tokens, temperature=0.2)
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip()).strip()
    m = re.search(r"\{.*\}", raw, re.S)
    return json.loads(m.group() if m else raw)


def _theme_score(a, spec):
    """Fallback fit score: keyword hits (short keywords must be whole words),
    plus a point for a matching category."""
    text = f"{clean(a.get('title', ''))} {_summary(a)}".lower()
    words = set(re.findall(r"[a-z']+", text))
    hits = sum(1 for k in spec["kw"] if (k in words if len(k) <= 3 else k in text))
    return hits * 2 + (1 if a.get("category") in spec["cats"] else 0)


def pick_themed(news, exclude, k=THEMES_PER_ISSUE, rng=random):
    """Randomly choose k themes and the article that best fits each.

    Returns [(theme, article), ...]. The AI matches stories to themes; a keyword
    and category score is the fallback. A theme that nothing fits is swapped for
    another so the issue still gets k sections when the pool allows."""
    pool = [a for a in news if not _is_original(a) and a.get("url") not in exclude
            and _summary(a)][:40]
    if not pool:
        return []
    order = rng.sample(list(THEMES), len(THEMES))
    chosen, spare = order[:k], order[k:]

    picks = {}
    try:
        got = _ai_json(
            "Below are numbered good-news stories, then section themes for a positive-news "
            "email. For EACH theme pick the ONE story that fits it best. Use a story only "
            "once. If no story genuinely fits a theme, use null for it.\n\nThemes: "
            + json.dumps(chosen) + "\n\nStories:\n" + _numbered(pool)
            + "\n\nReply with ONLY a JSON object mapping each theme to a story number, "
            'e.g. {"Theme A": 4, "Theme B": null}.',
            max_tokens=150)
        for theme in chosen:
            n = got.get(theme)
            if isinstance(n, (int, str)) and str(n).strip().isdigit():
                idx = int(n) - 1
                if 0 <= idx < len(pool) and pool[idx] not in picks.values():
                    picks[theme] = pool[idx]
    except Exception as e:
        print(f"[warn] themed AI selection failed: {e}", file=sys.stderr)

    # Keyword fallback for any theme the AI left empty; a theme nothing fits is
    # swapped for a spare one.
    result, taken = [], set()
    queue = list(chosen)
    while queue and len(result) < k:
        theme = queue.pop(0)
        art = picks.get(theme)
        if art is None or id(art) in taken:
            reserved = {id(x) for t, x in picks.items() if t in queue}
            scored = [(_theme_score(x, THEMES[theme]), -i, x) for i, x in enumerate(pool)
                      if id(x) not in taken and id(x) not in reserved]
            best = max(scored, key=lambda x: x[:2], default=None)
            art = best[2] if best and best[0] > 0 else None
        if art is None:
            if spare:
                queue.append(spare.pop(0))
            continue
        result.append((theme, art))
        taken.add(id(art))
    return result


def pick_world(news, exclude):
    """One story per region, as [(region, article), ...] in REGIONS order.

    Uses the article's stored `region` (set by the scraper) where the API serves
    it; the AI assigns regions to the rest. Regions with no story are left out."""
    pool = [a for a in news if not _is_original(a) and a.get("url") not in exclude][:80]
    if not pool:
        return []
    picks = {}
    try:
        got = _ai_json(
            "Below are numbered good-news stories. Some are tagged with the world region "
            "they cover. For EACH of these regions pick the ONE most uplifting, interesting "
            "story that takes place in or mainly affects that region: "
            + ", ".join(REGIONS) + ". A story tagged with a region may only be used for that "
            "region. Use each story once. Use null if no story fits a region.\n\nStories:\n"
            + _numbered(pool, with_region=True)
            + "\n\nReply with ONLY a JSON object mapping each region to a story number.",
            max_tokens=150)
        for region in REGIONS:
            n = got.get(region)
            if isinstance(n, (int, str)) and str(n).strip().isdigit():
                idx = int(n) - 1
                if not 0 <= idx < len(pool):
                    continue
                a = pool[idx]
                if a.get("region") in REGIONS and a["region"] != region:
                    continue  # contradicts the scraper's own region
                if a not in picks.values():
                    picks[region] = a
    except Exception as e:
        print(f"[warn] world AI selection failed: {e}", file=sys.stderr)

    # Fill gaps from the stored region (newest first).
    for region in REGIONS:
        if region in picks:
            continue
        for a in pool:
            if a.get("region") == region and a not in picks.values():
                picks[region] = a
                break
    return [(r, picks[r]) for r in REGIONS if r in picks]


def cry_story_link(story, url_to_article):
    """Prefer an in-ecosystem Reader View link (needs the article's category,
    recovered by matching the story URL against the news feed); fall back to the
    original source URL the cry stored."""
    title = clean(story.get("title", ""))
    src = story.get("url", "")
    match = url_to_article.get(src)
    if match:
        href = reader_url(match["category"], story.get("title", ""))
    elif urllib.parse.urlsplit(src).scheme in ("http", "https"):
        href = src
    else:
        href = "https://rally.news"
    return href, title


# ─────────────────────────────────────────────────────────────────────────────
# AI micro-copy (with safe fallbacks)
# ─────────────────────────────────────────────────────────────────────────────
def make_intro(items):
    lines = "\n".join(f"{i+1}. {clean(a.get('title',''))}" for i, a in enumerate(items))
    try:
        return ai(
            "Write a single warm paragraph (2–3 sentences) that briefly previews "
            "the four good-news stories below, from the past week, for the top of a "
            "positive-news email that arrives on Saturday morning. Flow them together "
            "naturally; do NOT use a list. Do not write ‘newsletter’ or ‘in this edition’.\n\n"
            + lines,
            max_tokens=180,
        )
    except Exception as e:
        print(f"[warn] intro AI failed: {e}", file=sys.stderr)
        return ("A few bright spots to start your weekend — a handful of genuinely good "
                "stories from trusted newsrooms around the world this week.")


CLOSING_FALLBACK = "That’s it for this week. Thanks for reading, and have a bright weekend."


def make_closing(items):
    lines = "\n".join(f"{i+1}. {clean(a.get('title',''))}" for i, a in enumerate(items))
    try:
        return ai(
            "Write a warm one- or two-sentence sign-off for the end of a weekly "
            "positive-news email that arrives on Saturday morning. You may nod to one "
            "of the stories below, but do not summarise them. Do not write "
            "‘newsletter’, do not sign a name, no emoji.\n\n" + lines,
            max_tokens=90,
        )
    except Exception as e:
        print(f"[warn] closing AI failed: {e}", file=sys.stderr)
        return CLOSING_FALLBACK


def make_labels(more):
    items = "\n".join(
        f"{i+1}. [{a.get('category','')}] {clean(a.get('title',''))}" for i, a in enumerate(more)
    )
    fallback = ["Also good today:", "Worth a smile:", "More good news:"]
    try:
        raw = ai(
            "For each story below write a short, friendly lead-in phrase (2–5 words) "
            "that would sit just before the headline in a good-news email, matched to "
            "the story’s category and tone. Style examples: ‘For sports fans:’, "
            "‘Foodies will love’, ‘Good climate news:’. "
            "Return ONLY a JSON array of strings, in order, nothing else.\n\n" + items,
            max_tokens=120, temperature=0.8,
        )
        raw = re.sub(r"^```(?:json)?|```$", "", raw.strip()).strip()
        labels = json.loads(raw)
        labels = [str(x).strip() for x in labels][: len(more)]
        while len(labels) < len(more):
            labels.append(fallback[len(labels) % 3])
        return labels
    except Exception as e:
        print(f"[warn] labels AI failed: {e}", file=sys.stderr)
        return [fallback[i % 3] for i in range(len(more))]


# ─────────────────────────────────────────────────────────────────────────────
# The issue: everything an email is made of, as plain data
# ─────────────────────────────────────────────────────────────────────────────
# An issue is a JSON-safe dict. The draft job stores the AI version on
# rally.news; Studio edits its copy (see EDITABLE in apply_edits) and the send
# job renders whichever version goes out. Links come only from the draft —
# never from an edit — and every string is escaped when rendered.
DEFAULT_HEADINGS = {
    "more_heading": "More Good News This Week",
    "world_heading": "Around The World",
    "friends_heading": "Friends of The Bright Spots",
    "friends_intro": "Here are some other awesome positive newsletters we think you might love:",
    "cry_heading": "The Latest Rallying Cry:",
    "cry_note": "Here’s an AI-generated overview of recent good news stories.",
}


def safe_href(u):
    u = (u or "").strip()
    return u if urllib.parse.urlsplit(u).scheme in ("http", "https") else HOME_URL


def issue_from_parts(featured, more, labels, intro, cry, friends, url_to_article,
                     used_urls=None, themed=None, world=None, closing=None,
                     subject=None, issue_date=None):
    """Turn the picked articles and the AI copy into an issue dict."""
    issue_date = issue_date or datetime.datetime.now(TZ).date()
    cry_out = None
    if cry and clean(cry.get("content", "")):
        stories = []
        for st in cry.get("stories", []) or []:
            if used_urls and st.get("url") in used_urls:
                continue  # already featured in the main content
            href, title = cry_story_link(st, url_to_article)
            if title:
                stories.append({"title": title, "href": href})
        cry_out = {"heading": DEFAULT_HEADINGS["cry_heading"], "note": DEFAULT_HEADINGS["cry_note"],
                   "content": clean(cry["content"]), "stories": stories}
    return {
        "version": 1,
        "issue_date": issue_date.isoformat(),
        "date_label": issue_date.strftime("%A, %B %-d, %Y"),
        "subject": subject or build_subject(featured),
        "intro": intro,
        "featured": {"title": clean(featured.get("title", "")),
                     "source": clean(featured.get("source", "")),
                     "summary": clean(featured.get("summary") or featured.get("content") or ""),
                     "url": reader_url(featured.get("category", ""), featured.get("title", "")),
                     "image_url": featured.get("image_url") or ""},
        "more_heading": DEFAULT_HEADINGS["more_heading"],
        "more": [{"label": label, "title": clean(a.get("title", "")),
                  "url": reader_url(a.get("category", ""), a.get("title", ""))}
                 for a, label in zip(more, labels)],
        "cry": cry_out,
        "themed": [{"theme": theme, "title": clean(a.get("title", "")), "summary": _summary(a),
                    "url": reader_url(a.get("category", ""), a.get("title", ""))}
                   for theme, a in themed or []],
        "world_heading": DEFAULT_HEADINGS["world_heading"],
        "world": [{"region": region, "title": clean(a.get("title", "")),
                   "url": reader_url(a.get("category", ""), a.get("title", ""))}
                  for region, a in world or []],
        "friends_heading": DEFAULT_HEADINGS["friends_heading"],
        "friends_intro": DEFAULT_HEADINGS["friends_intro"],
        "friends": [{"name": clean(f.get("name", "")), "link": (f.get("link") or "").strip()}
                    for f in friends or []],
        "closing": closing if closing is not None else CLOSING_FALLBACK,
        "ai_notice": True,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Edits from Studio
# ─────────────────────────────────────────────────────────────────────────────
# Which edit fields may be blank. A blank one leaves its line out of the email;
# a blank required one (a headline, the subject, a heading) keeps the draft's.
_OPTIONAL = {"intro", "closing", "friends_intro", "cry_note", "label"}


def _edit_text(value, fallback, key):
    if not isinstance(value, str):
        return fallback
    v = clean(value)
    if not v and key not in _OPTIONAL:
        return fallback
    return v


def apply_edits(draft, edits):
    """The edited version: the draft with Studio's edits laid over it.

    Only copy changes. Which stories appear, and every link, stay as drafted
    (Friends of The Bright Spots excepted — those are chosen in Studio). A
    submitted edit means a person has read and approved the issue, so the AI
    notice at the foot comes off."""
    out = copy.deepcopy(draft)
    e = edits if isinstance(edits, dict) else {}   # PHP may send an empty set as []
    for key in ("subject", "intro", "closing", "more_heading", "world_heading",
                "friends_heading", "friends_intro"):
        if key in e:
            out[key] = _edit_text(e[key], out.get(key, ""), key)
    if "featured_title" in e:
        out["featured"]["title"] = _edit_text(e["featured_title"], out["featured"]["title"], "title")
    if out.get("cry"):
        for key, field in (("cry_heading", "heading"), ("cry_note", "note"), ("cry_content", "content")):
            if key in e:
                out["cry"][field] = _edit_text(e[key], out["cry"][field], key)
    for section, fields in (("more", ("label", "title")), ("themed", ("theme", "title")),
                            ("world", ("region", "title"))):
        rows = e.get(section)
        if not isinstance(rows, list):
            continue
        for row, ed in zip(out.get(section, []), rows):
            if isinstance(ed, dict):
                for f in fields:
                    if f in ed:
                        row[f] = _edit_text(ed[f], row[f], f)
    if isinstance(e.get("friends"), list):
        friends, seen = [], set()
        for fr in e["friends"]:
            if not isinstance(fr, dict):
                continue
            name, link = clean(fr.get("name", "")), (fr.get("link") or "").strip()
            if name and link.lower().startswith(("http://", "https://")) and link.lower() not in seen:
                seen.add(link.lower())
                friends.append({"name": name, "link": link})
        out["friends"] = friends
    out["ai_notice"] = False
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Spelling and grammar check of the edited version
# ─────────────────────────────────────────────────────────────────────────────
def _check_fields(issue, draft):
    """(path, text) for every string the check should read: all the AI-written
    copy, plus anything an editor changed. A publisher's headline left as it was
    is the publisher's, and is left alone."""
    always = {("intro",), ("closing",), ("cry", "content")}
    paths = [("subject",), ("intro",), ("closing",), ("more_heading",), ("world_heading",),
             ("friends_heading",), ("friends_intro",), ("featured", "title")]
    if issue.get("cry"):
        paths += [("cry", "heading"), ("cry", "note"), ("cry", "content")]
    for i, _ in enumerate(issue.get("more", [])):
        paths += [("more", i, "label"), ("more", i, "title")]
        always.add(("more", i, "label"))
    for i, _ in enumerate(issue.get("themed", [])):
        paths += [("themed", i, "theme"), ("themed", i, "title")]
    for i, _ in enumerate(issue.get("world", [])):
        paths += [("world", i, "region"), ("world", i, "title")]
    out = []
    for p in paths:
        text, before = _get(issue, p), _get(draft, p)
        if isinstance(text, str) and text.strip() and (p in always or text != before):
            out.append((p, text))
    return out


def _get(obj, path):
    for k in path:
        try:
            obj = obj[k]
        except (KeyError, IndexError, TypeError):
            return None
    return obj


def _set(obj, path, value):
    for k in path[:-1]:
        obj = obj[k]
    obj[path[-1]] = value


def _plausible_fix(before, after):
    """A spelling fix changes a string a little. Anything else — a rewrite, a
    reply that dropped half the text — is thrown away and the editor's text kept."""
    if not isinstance(after, str) or not after.strip():
        return False
    a, b = len(before), len(after.strip())
    return abs(a - b) <= max(12, a * 0.25)


def check_issue(issue, draft):
    """Spelling, grammar and punctuation check of the edited version. Returns
    (checked_issue, model or None). Never raises: if every model fails, the
    editor's text goes out exactly as written."""
    fields = _check_fields(issue, draft)
    out = copy.deepcopy(issue)
    if not fields:
        return out, None
    payload = {str(i): text for i, (_, text) in enumerate(fields)}

    def validate(raw):
        raw = re.sub(r"^```(?:json)?|```$", "", raw.strip()).strip()
        m = re.search(r"\{.*\}", raw, re.S)
        got = json.loads(m.group() if m else raw)
        if not isinstance(got, dict) or set(got) != set(payload):
            raise ValueError("reply did not keep the same keys")
        return got

    try:
        got, model = ai_with_model(
            "Proofread each value in the JSON object below. These are lines from a "
            "positive-news email that a human editor has already written and approved. "
            "Fix ONLY spelling, grammar, punctuation and typos. Do NOT rephrase, shorten, "
            "expand, change the tone or the meaning, or alter names, numbers or facts. Keep "
            "the writer’s variety of English (British or American). If a value is already "
            "correct, return it unchanged. Reply with ONLY a JSON object with exactly the "
            "same keys.\n\n" + json.dumps(payload, ensure_ascii=False),
            max_tokens=4000, temperature=0, validate=validate)
    except Exception as e:
        print(f"[warn] spelling check failed, sending as written: {e}", file=sys.stderr)
        return out, None
    changed = 0
    for i, (path, before) in enumerate(fields):
        after = got.get(str(i))
        if _plausible_fix(before, after):
            if after.strip() != before:
                changed += 1
            _set(out, path, clean(after))
        else:
            print(f"[warn] check reply for {'.'.join(map(str, path))} looked like a rewrite; kept as written",
                  file=sys.stderr)
    print(f"Spelling check by {model}: {changed} of {len(fields)} lines corrected.")
    return out, model


# ─────────────────────────────────────────────────────────────────────────────
# HTML assembly (pure function — easy to preview/test)
# ─────────────────────────────────────────────────────────────────────────────
# Dark-mode CSS class legend (applied alongside inline styles):
#   dm-t  → main text colour        light: #1A1A1A  dark: #E8E8E8
#   dm-m  → muted text colour       light: #777777  dark: #AAAAAA
#   dm-g  → green accent colour     light: #5A775E  dark: #90C296
#   dm-b  → Rallying Cry box bg     light: #EDF1ED  dark: #1E3020
#   dm-r  → horizontal rule border  light: #E5E5E5  dark: #3A3A3A
def build_html(featured, more, labels, intro, cry, friends, url_to_article, used_urls=None,
               themed=None, world=None, closing=None):
    """Render straight from picked articles (used by tests and previews)."""
    return render_html(issue_from_parts(featured, more, labels, intro, cry, friends,
                                        url_to_article, used_urls, themed=themed,
                                        world=world, closing=closing))


def render_html(issue):
    today = issue.get("date_label") or datetime.date.today().strftime("%A, %B %-d, %Y")
    intro = issue.get("intro", "")
    fe = issue["featured"]
    f_title, f_source, f_summary = fe.get("title", ""), fe.get("source", ""), fe.get("summary", "")
    f_url = safe_href(fe.get("url"))
    f_head = f"From {f_source}, {f_title}" if f_source else f_title

    # Featured (optional) image
    img_block = ""
    if INCLUDE_FEATURED_IMAGE and fe.get("image_url"):
        img_block = (
            f'<tr><td style="padding:0 0 18px;">'
            f'<img src="{esc(safe_href(fe["image_url"]))}" width="600" alt="" '
            f'style="display:block;width:100%;max-width:600px;height:auto;border:0;border-radius:6px;"></td></tr>'
        )

    # "More Good News" rows
    more_rows = ""
    for row in issue.get("more", []):
        label = row.get("label", "")
        label_html = (f'<strong class="dm-g" style="color:{RALLY_GREEN};">{esc(label)}</strong> '
                      if label else "")
        more_rows += (
            f'<tr><td class="dm-t" style="padding:7px 0;font:16px/1.5 {FONT};color:{TEXT};">'
            f'{label_html}'
            f'<a href="{esc(safe_href(row.get("url")))}" class="dm-t" style="color:{TEXT};text-decoration:underline;">{esc(row.get("title", ""))}</a>'
            f'</td></tr>'
        )
    more_heading = esc(issue.get("more_heading") or DEFAULT_HEADINGS["more_heading"])

    # Rallying Cry box
    cry_block = ""
    cry = issue.get("cry")
    if cry and cry.get("content"):
        stories_li = "".join(
            f'<li style="margin:4px 0;">'
            f'<a href="{esc(safe_href(st.get("href")))}" class="dm-g" style="color:{RALLY_GREEN};text-decoration:underline;">{esc(st.get("title", ""))}</a>'
            f'</li>'
            for st in cry.get("stories", []) if st.get("title")
        )
        stories_ul = (
            f'<ul class="dm-t" style="margin:12px 0 0;padding-left:20px;font:15px/1.5 {FONT};color:{TEXT};">{stories_li}</ul>'
            if stories_li else ""
        )
        note = cry.get("note", "")
        cry_block = (
            f'<tr><td style="padding:8px 0 28px;">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
            f'class="dm-b" style="background:{BOX_BG};border-radius:8px;">'
            f'<tr><td style="padding:22px 24px;">'
            f'<p class="dm-t" style="margin:0 0 10px;font:16px/1.5 {FONT};color:{TEXT};">'
            f'<strong class="dm-g" style="color:{RALLY_GREEN};">{esc(cry.get("heading", ""))}</strong> '
            f'{esc(note)}</p>'
            f'<p class="dm-t" style="margin:0;font:17px/1.6 {SERIF};color:{TEXT};">{esc(cry["content"])}</p>'
            f'{stories_ul}'
            f'</td></tr></table></td></tr>'
        )

    # Themed sections (randomly chosen each issue) — headline, summary, link.
    themed_block = ""
    for row in issue.get("themed", []):
        u = esc(safe_href(row.get("url")))
        themed_block += (
            f'<tr><td class="dm-g" style="padding:0 0 6px;font:bold 13px/1.3 {FONT};color:{RALLY_GREEN};'
            f'text-transform:uppercase;letter-spacing:.6px;">{esc(row.get("theme", ""))}</td></tr>'
            f'<tr><td class="dm-t" style="padding:0 0 6px;font:bold 19px/1.3 {SERIF};color:{TEXT};">'
            f'<a href="{u}" class="dm-t" style="color:{TEXT};text-decoration:none;">{esc(row.get("title", ""))}</a></td></tr>'
            f'<tr><td class="dm-t" style="padding:0 0 8px;font:16px/1.6 {FONT};color:{TEXT};">{esc(row.get("summary", ""))}</td></tr>'
            f'<tr><td style="padding:0 0 26px;">'
            f'<a href="{u}" class="dm-g" style="font:bold 15px/1 {FONT};color:{RALLY_GREEN};text-decoration:none;">Read on Rally &rarr;</a>'
            f'</td></tr>'
        )

    # Around The World — one story per region.
    world_block = ""
    world_rows = ""
    for row in issue.get("world", []):
        world_rows += (
            f'<tr><td class="dm-t" style="padding:7px 0;font:16px/1.5 {FONT};color:{TEXT};">'
            f'<strong class="dm-g" style="color:{RALLY_GREEN};">{esc(row.get("region", ""))}:</strong> '
            f'<a href="{esc(safe_href(row.get("url")))}" class="dm-t" style="color:{TEXT};text-decoration:underline;">{esc(row.get("title", ""))}</a>'
            f'</td></tr>'
        )
    if world_rows:
        world_block = (
            f'<tr><td class="dm-r" style="padding:0 0 6px;border-top:1px solid {RULE};"></td></tr>'
            f'<tr><td class="dm-t" style="padding:14px 0 6px;font:bold 18px/1.3 {SERIF};color:{TEXT};">{esc(issue.get("world_heading") or DEFAULT_HEADINGS["world_heading"])}</td></tr>'
            f'<tr><td style="padding:0 0 28px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">{world_rows}</table></td></tr>'
        )

    # Friends of The Bright Spots — other positive newsletters (Studio ▸ Promotion ▸ Swaps).
    # Left out entirely when the list is empty.
    friends_li = ""
    for fr in issue.get("friends", []):
        name, link = clean(fr.get("name", "")), (fr.get("link") or "").strip()
        if not name or not link.lower().startswith(("http://", "https://")):
            continue
        friends_li += (
            f'<li style="margin:4px 0;">'
            f'<a href="{esc(link)}" class="dm-g" style="color:{RALLY_GREEN};text-decoration:underline;">{esc(name)}</a>'
            f'</li>'
        )
    friends_block = ""
    if friends_li:
        f_intro = issue.get("friends_intro", "")
        friends_block = (
            f'<tr><td class="dm-t" style="padding:0 0 8px;font:bold 18px/1.3 {SERIF};color:{TEXT};">{esc(issue.get("friends_heading") or DEFAULT_HEADINGS["friends_heading"])}</td></tr>'
            + (f'<tr><td class="dm-t" style="padding:0 0 4px;font:16px/1.6 {FONT};color:{TEXT};">{esc(f_intro)}</td></tr>'
               if f_intro else "")
            + f'<tr><td style="padding:0 0 28px;">'
            f'<ul class="dm-t" style="margin:4px 0 0;padding-left:20px;font:16px/1.6 {FONT};color:{TEXT};">{friends_li}</ul>'
            f'</td></tr>'
        )

    # Closing line (left out when blank)
    closing = issue.get("closing", "")
    closing_block = (
        f'<tr><td class="dm-t" style="padding:0 0 26px;font:17px/1.6 {FONT};color:{TEXT};">{esc(closing)}</td></tr>'
        if closing else ""
    )

    intro_block = (
        f'<tr><td class="dm-t" style="padding:0 0 26px;font:17px/1.6 {FONT};color:{TEXT};">{esc(intro)}</td></tr>'
        if intro else ""
    )

    # AI transparency note — only on the unedited AI version.
    ai_note_block = ""
    if issue.get("ai_notice", True):
        ai_note_block = (
            f'<tr><td class="dm-m dm-r" style="padding:20px 0 0;border-top:1px solid {RULE};font:13px/1.6 {FONT};color:{MUTED};">\n'
            f'    <b>The news in this email was made by people, but the newsletter was compiled by AI.</b>\n'
            f'    We&#8217;re a very small team at Rally with limited resources. We aim to hire full time editors\n'
            f'    in the future, but for now, our newsletters are put together by AI. The actual news, however,\n'
            f'    is always made by humans.\n'
            f'  </td></tr>'
        )

    return f"""\
<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<meta name="color-scheme" content="light dark">
<title>Bright Spots</title>
<style type="text/css">
@media (prefers-color-scheme:dark){{
  .dm-t{{color:{DM_TEXT} !important}}
  .dm-m{{color:{DM_MUTED} !important}}
  .dm-g{{color:{DM_GREEN} !important}}
  .dm-b{{background-color:{DM_BOX} !important}}
  .dm-r{{border-color:{DM_RULE} !important}}
}}
</style>
</head>
<body style="margin:0;padding:0;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
<tr><td align="center" style="padding:24px 12px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:600px;">

  <!-- Masthead: logo only, no header bar -->
  <tr><td align="center" style="padding:8px 0 4px;">
    <img src="{LOGO_URL}" alt="Bright Spots" width="600"
         style="display:block;width:100%;max-width:600px;height:auto;border:0;">
  </td></tr>
  <tr><td align="center" class="dm-m" style="padding:0 0 22px;font:13px/1.4 {FONT};color:{MUTED};letter-spacing:.3px;">{today}</td></tr>

  <!-- Intro paragraph -->
  {intro_block}

  <!-- Featured -->
  {img_block}
  <tr><td class="dm-t" style="padding:0 0 8px;font:bold 23px/1.3 {SERIF};color:{TEXT};">
    <a href="{esc(f_url)}" class="dm-t" style="color:{TEXT};text-decoration:none;">{esc(f_head)}</a>
  </td></tr>
  <tr><td class="dm-t" style="padding:0 0 12px;font:16px/1.6 {FONT};color:{TEXT};">{esc(f_summary)}</td></tr>
  <tr><td style="padding:0 0 30px;">
    <a href="{esc(f_url)}" class="dm-g" style="font:bold 15px/1 {FONT};color:{RALLY_GREEN};text-decoration:none;">Continue Reading &rarr;</a>
  </td></tr>

  <!-- More Good News -->
  <tr><td class="dm-r" style="padding:0 0 6px;border-top:1px solid {RULE};"></td></tr>
  <tr><td class="dm-t" style="padding:14px 0 6px;font:bold 18px/1.3 {SERIF};color:{TEXT};">{more_heading}</td></tr>
  <tr><td><table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">{more_rows}</table></td></tr>
  <tr><td style="padding:14px 0 30px;">
    <a href="{HOME_URL}" class="dm-g" style="font:bold 15px/1 {FONT};color:{RALLY_GREEN};text-decoration:none;">Continue reading good news &rarr;</a>
  </td></tr>

  <!-- Rallying Cry (only coloured box) -->
  {cry_block}

  <!-- Themed sections -->
  {themed_block}

  <!-- Around The World -->
  {world_block}

  <!-- Friends of The Bright Spots -->
  {friends_block}

  <!-- Closing line -->
  {closing_block}

  <!-- App promo -->
  <tr><td class="dm-r" style="padding:8px 0 0;border-top:1px solid {RULE};"></td></tr>
  <tr><td align="center" class="dm-t" style="padding:22px 0 6px;font:italic 16px/1.5 {SERIF};color:{TEXT};">
    Want more good news?
    <a href="{APP_URL}" class="dm-g" style="color:{RALLY_GREEN};text-decoration:underline;">Download the Rally News app</a>
    to stay even happier every day.
  </td></tr>

  <!-- AI transparency note (unedited AI version only) -->
  {ai_note_block}

  <!-- Footer -->
  <tr><td align="center" class="dm-m" style="padding:24px 0 8px;font:12px/1.6 {FONT};color:{MUTED};">
    You&#8217;re receiving this because you subscribed to Bright Spots from Rally News.<br>
    <a href="{{{{ unsubscribe }}}}" class="dm-m" style="color:{MUTED};text-decoration:underline;">Unsubscribe</a>
    &nbsp;&middot;&nbsp; <a href="{HOME_URL}" class="dm-m" style="color:{MUTED};text-decoration:underline;">rally.news</a>
  </td></tr>

</table></td></tr></table>
</body></html>"""


def pick_friends(friends, k=FRIENDS_PER_ISSUE):
    """Up to k different newsletters, at random, from the Swaps list. Rows with
    no name or no web link are skipped; the same link never appears twice."""
    seen, usable = set(), []
    for fr in friends:
        name = clean((fr or {}).get("name", ""))
        link = ((fr or {}).get("link") or "").strip()
        if not name or not link.lower().startswith(("http://", "https://")) or link.lower() in seen:
            continue
        seen.add(link.lower())
        usable.append({"name": name, "link": link})
    return random.sample(usable, min(k, len(usable)))


def build_subject(featured):
    t = clean(featured.get("title", ""))
    if len(t) > 90:
        t = t[:87].rstrip() + "…"
    return f"Bright Spots: {t} & 2 more pieces of good news."


def safe_subject(subject):
    """Brevo reads {{ }} in a subject as template code; an edited subject could
    contain braces, so they're swapped for brackets at send time."""
    s = clean(subject).replace("{", "(").replace("}", ")")
    return s[:250] or "Bright Spots"


# ─────────────────────────────────────────────────────────────────────────────
# Brevo send
# ─────────────────────────────────────────────────────────────────────────────
def already_sent_campaign(issue_date):
    """The id of a Bright Spots campaign for this issue that Brevo has already
    sent (or is sending), else None. Campaign names are "Bright Spots <date>",
    so a re-run after a send whose record never reached rally.news can't email
    the list a second time. If Brevo can't be asked, returns None and the send
    goes ahead as before."""
    name = f"Bright Spots {issue_date}"
    try:
        r = requests.get(
            "https://api.brevo.com/v3/emailCampaigns",
            headers={"api-key": BREVO_API_KEY, "accept": "application/json"},
            params={"type": "classic", "limit": 50, "sort": "desc", "excludeHtmlContent": "true"},
            timeout=60,
        )
        r.raise_for_status()
        for c in r.json().get("campaigns") or []:
            if c.get("name") == name and c.get("status") in ("sent", "in_process", "queued"):
                return c.get("id")
    except Exception as e:
        print(f"[warn] couldn't check Brevo for an earlier send: {e}", file=sys.stderr)
    return None


def report_sent(issue_date, version, campaign_id, html_out, tries=4, wait=10):
    """Record the send on rally.news, retrying a few times. True once stored."""
    for attempt in range(tries):
        try:
            status, body = bs_api("POST", "sent", issue_date=issue_date, version=version,
                                  campaign_id=str(campaign_id), sent_html=html_out)
            if status == 200:
                return True
            print(f"[warn] recording the send failed: HTTP {status} {body}", file=sys.stderr)
        except Exception as e:
            print(f"[warn] recording the send failed: {e}", file=sys.stderr)
        if attempt < tries - 1:
            time.sleep(wait * (attempt + 1))
    return False


def send_campaign(subject, html_content, issue_date=None):
    headers = {"api-key": BREVO_API_KEY, "Content-Type": "application/json", "accept": "application/json"}
    create = requests.post(
        "https://api.brevo.com/v3/emailCampaigns",
        headers=headers,
        json={
            "name": f"Bright Spots {issue_date or datetime.date.today().isoformat()}",
            "subject": safe_subject(subject),
            "sender": SENDER,
            "htmlContent": html_content,
            "recipients": {"listIds": [LIST_ID]},
        },
        timeout=60,
    )
    create.raise_for_status()
    campaign_id = create.json()["id"]
    send = requests.post(
        f"https://api.brevo.com/v3/emailCampaigns/{campaign_id}/sendNow",
        headers=headers, timeout=60,
    )
    send.raise_for_status()
    return campaign_id


# ─────────────────────────────────────────────────────────────────────────────
# rally.news: where the draft, the edits and the send record live
# ─────────────────────────────────────────────────────────────────────────────
def bs_api(method, action, **data):
    """Call api/brightspots.php with the job's key. Returns (status, json)."""
    headers = {"X-Brightspots-Key": BRIGHTSPOTS_API_KEY, "Content-Type": "application/json"}
    if method == "GET":
        r = requests.get(BRIGHTSPOTS_URL, params={"action": action, **data}, headers=headers, timeout=60)
    else:
        r = requests.post(BRIGHTSPOTS_URL, json={"action": action, **data}, headers=headers, timeout=60)
    try:
        body = r.json()
    except ValueError:
        body = {"error": r.text[:300]}
    return r.status_code, body


def require_api_key():
    if not BRIGHTSPOTS_API_KEY:
        print("BRIGHTSPOTS_API_KEY is not set — the draft, check and send modes need it.", file=sys.stderr)
        sys.exit(1)


def compose_issue(issue_date):
    """Pick the week's stories, write the AI copy, return the AI version."""
    news = week_of_news(get_json(NEWS_URL, limit=NEWS_FETCH_LIMIT))
    print(f"{len(news)} stories from the past {WEEK_DAYS} days.")
    featured, more = pick_articles(news)
    if not featured:
        print("No articles available — aborting.", file=sys.stderr)
        sys.exit(1)

    url_to_article = {a.get("url"): a for a in news if a.get("url")}

    try:
        cry = parse_api_entry((get_json(RALLYING_URL, limit=1) or [None])[0])
    except Exception as e:
        print(f"[warn] rallying cry fetch failed: {e}", file=sys.stderr); cry = None
    try:
        friends = pick_friends((get_json(FRIENDS_URL, action="list") or {}).get("friends") or [])
    except Exception as e:
        print(f"[warn] friends fetch failed: {e}", file=sys.stderr); friends = []

    intro = make_intro([featured] + more)
    labels = make_labels(more)
    closing = make_closing([featured] + more)

    # Only exclude the featured article from the Rallying Cry bullet list —
    # it has the most prominent placement (headline + summary + link), so
    # repeating it below would be redundant. "More" articles are brief enough
    # that a Rallying Cry cross-reference adds context rather than repetition.
    used_urls = {featured.get("url")} if featured.get("url") else set()

    # Themed sections and Around The World never repeat a story shown above them.
    shown = {a.get("url") for a in [featured] + more if a.get("url")}
    themed = pick_themed(news, shown)
    shown |= {a.get("url") for _, a in themed}
    world = pick_world(news, shown)
    print("Themes: " + ", ".join(t for t, _ in themed))
    print("Regions: " + ", ".join(r for r, _ in world))

    return issue_from_parts(featured, more, labels, intro, cry, friends, url_to_article, used_urls,
                            themed=themed, world=world, closing=closing, issue_date=issue_date)


def run_preview():
    issue = compose_issue(issue_date_for("draft"))
    html_out = render_html(issue)
    with open("newsletter_preview.html", "w", encoding="utf-8") as f:
        f.write(html_out)
    print(f"PREVIEW — wrote newsletter_preview.html ({len(html_out)} bytes)")
    print(f"Subject: {issue['subject']}")


def run_draft():
    """Friday morning: store Saturday's AI version for Studio to edit."""
    require_api_key()
    issue_date = issue_date_for("draft").isoformat()
    status, existing = bs_api("GET", "issue", issue_date=issue_date)
    if status == 200 and existing.get("issue") and not existing["issue"].get("replaceable"):
        print(f"The {issue_date} issue already has edits or has gone out — leaving it alone.")
        return
    issue = compose_issue(datetime.date.fromisoformat(issue_date))
    status, body = bs_api("POST", "draft", issue_date=issue_date, draft=issue, draft_html=render_html(issue))
    if status != 200:
        print(f"Storing the draft failed: HTTP {status} {body}", file=sys.stderr)
        sys.exit(1)
    print(f"Draft for {issue_date} is ready in Studio ▸ Promotion ▸ Bright Spots.")
    print(f"Subject: {issue['subject']}")


def edited_version(row):
    """(issue, model) for a submitted row: the stored checked version if it's
    for the latest submission, else the edits applied and checked now."""
    if row.get("checked") and row.get("checked_revision") == row.get("edit_revision"):
        return row["checked"], row.get("check_model")
    edited = apply_edits(row["draft"], row.get("edits") or {})
    return check_issue(edited, row["draft"])


def run_check():
    """After a submit in Studio: check the edited version and store it."""
    require_api_key()
    status, body = bs_api("GET", "pending_check")
    row = body.get("issue") if status == 200 else None
    if not row:
        print(f"Nothing waiting for a check ({status}).")
        return
    edited = apply_edits(row["draft"], row.get("edits") or {})
    checked, model = check_issue(edited, row["draft"])
    status, body = bs_api("POST", "checked", issue_date=row["issue_date"],
                          revision=row["edit_revision"], checked=checked,
                          checked_html=render_html(checked), model=model or "")
    if status == 409:
        print("The edits changed while checking; the newer submission has its own check.")
        return
    if status != 200:
        print(f"Storing the checked version failed: HTTP {status} {body}", file=sys.stderr)
        sys.exit(1)
    print(f"Checked version of {row['issue_date']} stored.")


def run_send():
    """Saturday 11:00: send the edited version if one was submitted, else the AI one."""
    require_api_key()
    issue_date = issue_date_for("send").isoformat()
    status, body = bs_api("GET", "issue", issue_date=issue_date)
    if status != 200:
        print(f"Reading the {issue_date} issue failed: HTTP {status} {body}", file=sys.stderr)
        sys.exit(1)
    row = body.get("issue")
    if not row:
        # No draft (the Friday job didn't run): build the AI version now and
        # store it, so the send is recorded like any other.
        print(f"No draft for {issue_date}; building one now.")
        issue = compose_issue(datetime.date.fromisoformat(issue_date))
        status, body = bs_api("POST", "draft", issue_date=issue_date, draft=issue, draft_html=render_html(issue))
        if status != 200:
            print(f"Storing the draft failed: HTTP {status} {body}", file=sys.stderr)
            sys.exit(1)
        row = body["issue"]

    # Claim the send, so a second trigger (a double-fired cron, a manual re-run)
    # can never send the same issue twice.
    status, body = bs_api("POST", "claim_send", issue_date=issue_date)
    if status != 200:
        print(f"Not sending {issue_date}: {body.get('error', status)}")
        return
    row = body["issue"]

    if row.get("status") == "submitted":
        issue, model = edited_version(row)
        version = "edited"
        print(f"Sending the edited version (spelling check: {model or 'not run'}).")
    else:
        issue, version = row["draft"], "ai"
        print("No edits were submitted; sending the AI version.")
    html_out = render_html(issue)
    earlier = already_sent_campaign(issue_date)
    if earlier:
        print(f"Brevo already sent campaign {earlier} for {issue_date}; not sending again.")
        if not report_sent(issue_date, version, earlier, html_out):
            print(f"Brevo campaign {earlier} went out, but rally.news couldn't record it.", file=sys.stderr)
            sys.exit(1)
        return
    try:
        campaign_id = send_campaign(issue["subject"], html_out, issue_date)
    except Exception as e:
        bs_api("POST", "send_failed", issue_date=issue_date, error=str(e)[:500])
        raise
    print(f"Sent Bright Spots campaign {campaign_id} ({version} version) to list {LIST_ID}.")
    if not report_sent(issue_date, version, campaign_id, html_out):
        print(f"The email WAS sent (Brevo campaign {campaign_id}), but rally.news couldn't record it. "
              "A re-run finds it in Brevo and won't send it again.", file=sys.stderr)
        sys.exit(1)


def main():
    modes = {"preview": run_preview, "draft": run_draft, "check": run_check, "send": run_send}
    if MODE not in modes:
        print(f"Unknown MODE {MODE!r}; use one of {', '.join(modes)}.", file=sys.stderr)
        sys.exit(2)
    modes[MODE]()


if __name__ == "__main__":
    main()
