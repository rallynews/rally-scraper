#!/usr/bin/env python3
"""
Rally News Scraper - Completely Rebuilt
Only scrapes positive news from whitelisted sources within last 48 hours
"""

import html
import re
import requests
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit
from bs4 import BeautifulSoup
import time
import os
import sys

import image_library
import source_directory
import editorial_filter
import joyscroll_games
import score_cache
import dedupe

# ═══════════════════════════════════════════════════════════════
# CONFIGURATION
# ═══════════════════════════════════════════════════════════════

OPENROUTER_API_KEY = os.environ.get('OPENROUTER_API_KEY')
# OpenRouter app attribution: https://openrouter.ai/docs/app-attribution
OPENROUTER_ATTRIBUTION = {
    'HTTP-Referer': 'https://rally.news',
    'X-OpenRouter-Title': 'Rally',
}
NEWS_API_URL = os.environ.get('NEWS_API_URL')
NEWS_API_KEY = os.environ.get('NEWS_API_KEY')

# Derive sibling endpoints from NEWS_API_URL
_api_base = NEWS_API_URL.rsplit('/', 1)[0] if NEWS_API_URL else None
BALANCE_API_URL     = f"{_api_base}/balance.php"     if _api_base else None
RALLYING_API_URL    = f"{_api_base}/rallying-cry.php" if _api_base else None
SCRAPE_REPORT_URL   = f"{_api_base}/scrape-report.php" if _api_base else None

# Strict whitelist - ONLY these sources allowed
WHITELISTED_SOURCES = {
    'BBC News', 'The Guardian', 'Reuters', 'NPR', 'Al Jazeera',
    'The New York Times', 'The Washington Post', 'The Atlantic',
    'Scientific American', 'Nature News', 'Science News', 'Wired',
    'TechCrunch', 'Ars Technica', 'MIT Technology Review',
    'The Wall Street Journal', 'Bloomberg', 'CNBC',
    'Los Angeles Times', 'The Japan Times', 'The Straits Times',
    'The Sydney Morning Herald', 'The Globe and Mail',
    'Le Monde', 'DW (Deutsche Welle)', 'The Telegraph',
    'Grist', 'Science', 'New Scientist',
    # Added 2026-07: broader global coverage
    'Smithsonian Magazine', 'The Narwhal', 'Euronews',
    'Kyiv Independent', 'The Moscow Times', 'El País (English)',
    'Dawn', 'Rappler', 'Daily Maverick', 'Africanews',
    'ScienceAlert', 'Aeon', 'Financial Times'
}

# RSS feeds for whitelisted sources
RSS_FEEDS = {
    'BBC News': 'http://feeds.bbci.co.uk/news/rss.xml',
    'The Guardian': 'https://www.theguardian.com/world/rss',
    'Reuters': 'https://www.reuters.com/rssFeed/worldNews',
    'NPR': 'https://feeds.npr.org/1001/rss.xml',
    'Al Jazeera': 'https://www.aljazeera.com/xml/rss/all.xml',
    'The New York Times': 'https://rss.nytimes.com/services/xml/rss/nyt/World.xml',
    'The Washington Post': 'https://feeds.washingtonpost.com/rss/world',
    'The Atlantic': 'https://www.theatlantic.com/feed/all/',
    'The Wall Street Journal': 'https://feeds.a.dj.com/rss/RSSWorldNews.xml',
    'CNBC': 'https://www.cnbc.com/id/100003114/device/rss/rss.html',
    'Scientific American': 'http://rss.sciam.com/ScientificAmerican-Global',
    'Nature News': 'http://feeds.nature.com/nature/rss/current',
    'Science News': 'https://www.sciencenews.org/feed',
    'Science': 'https://www.science.org/action/showFeed?type=etoc&feed=rss&jc=science',
    'Wired': 'https://www.wired.com/feed/rss',
    'TechCrunch': 'https://techcrunch.com/feed/',
    'Ars Technica': 'http://feeds.arstechnica.com/arstechnica/index',
    'MIT Technology Review': 'https://www.technologyreview.com/feed/',
    'Los Angeles Times': 'https://www.latimes.com/world-nation/rss2.0.xml',
    'The Japan Times': 'https://www.japantimes.co.jp/feed/topstories/',
    'The Straits Times': 'https://www.straitstimes.com/news/singapore/rss.xml',
    'The Sydney Morning Herald': 'https://www.smh.com.au/rss/feed.xml',
    'The Globe and Mail': 'https://www.theglobeandmail.com/arc/outboundfeeds/rss/category/world/',
    'Le Monde': 'https://www.lemonde.fr/en/rss/une.xml',
    'DW (Deutsche Welle)': 'https://rss.dw.com/rdf/rss-en-all',
    'The Telegraph': 'https://www.telegraph.co.uk/rss.xml',
    'Grist': 'https://grist.org/feed/',
    'New Scientist': 'https://www.newscientist.com/subject/technology/feed/',
    # Added 2026-07: broader global coverage
    'Smithsonian Magazine': 'https://www.smithsonianmag.com/rss/latest_articles/',
    'The Narwhal': 'https://thenarwhal.ca/feed/',
    'Euronews': 'https://www.euronews.com/rss',
    'Kyiv Independent': 'https://kyivindependent.com/feed/rss',
    'The Moscow Times': 'https://www.themoscowtimes.com/rss/news',
    'El País (English)': 'https://feeds.elpais.com/mrss-s/pages/ep/site/english.elpais.com/portada',
    'Dawn': 'https://www.dawn.com/feeds/home',
    'Rappler': 'https://www.rappler.com/feed/',
    'Daily Maverick': 'https://www.dailymaverick.co.za/rss/',
    'Africanews': 'https://www.africanews.com/feed/rss',
    'ScienceAlert': 'https://www.sciencealert.com/feed',
    'Aeon': 'https://aeon.co/feed.rss',
    'Financial Times': 'https://www.ft.com/?format=rss'
}

# Valid categories (AI will categorize into these)
VALID_CATEGORIES = [
    'climate',        # Environment, sustainability, renewable energy
    'transportation', # Transit, infrastructure, mobility
    'ai',            # Technology, science, research, innovation
    'business',      # Economy, finance, companies, startups
    'politics',      # Government, policy, legislation, elections
    'entertainment', # Film, music, celebrity, sports, TV
    'world',         # International news, diplomacy, global affairs
    'religion',      # Faith, spirituality, religious leaders
    'arts'           # Culture, literature, books, museums, theater
]

# Continent of each whitelisted source's newsroom/origin.
# Used to guarantee every run surfaces at least one story per continent.
SOURCE_CONTINENTS = {
    # North America
    'NPR': 'North America', 'The New York Times': 'North America',
    'The Washington Post': 'North America', 'The Atlantic': 'North America',
    'Scientific American': 'North America', 'Science News': 'North America',
    'Wired': 'North America', 'TechCrunch': 'North America',
    'Ars Technica': 'North America', 'MIT Technology Review': 'North America',
    'The Wall Street Journal': 'North America', 'Bloomberg': 'North America',
    'CNBC': 'North America', 'Los Angeles Times': 'North America',
    'The Globe and Mail': 'North America', 'Grist': 'North America',
    'Science': 'North America', 'Smithsonian Magazine': 'North America',
    'The Narwhal': 'North America',
    # Europe
    'BBC News': 'Europe', 'The Guardian': 'Europe', 'Reuters': 'Europe',
    'Nature News': 'Europe', 'Le Monde': 'Europe', 'DW (Deutsche Welle)': 'Europe',
    'The Telegraph': 'Europe', 'New Scientist': 'Europe', 'Euronews': 'Europe',
    'Kyiv Independent': 'Europe', 'The Moscow Times': 'Europe',
    'El País (English)': 'Europe', 'Financial Times': 'Europe',
    # Asia
    'Al Jazeera': 'Asia', 'The Japan Times': 'Asia', 'The Straits Times': 'Asia',
    'Dawn': 'Asia', 'Rappler': 'Asia',
    # Africa
    'Daily Maverick': 'Africa', 'Africanews': 'Africa',
    # Oceania
    'The Sydney Morning Herald': 'Oceania', 'ScienceAlert': 'Oceania',
    'Aeon': 'Oceania',
}

# Selection limits applied to each scraper run
MIN_NEW_ARTICLES = 15      # target new positive stories per run
MAX_PER_CATEGORY = 2       # no more than this many stories in any one category

# Editorial metadata options (AI will assign these to every new article).
# Decided by Mistral (mistral-small-3.2-24b-instruct is first in AI_MODELS);
# other models only step in as a fallback if Mistral is unavailable.
VALID_WRITING_STYLES = ['Formal', 'Casual', 'Scientific', 'Investigative', 'Funny', 'Thoughtful']
VALID_COMPLEXITY = ['Simple', 'Moderate', 'Complex']

# Free Gemini first, then paid o1-mini, then stable fallbacks
AI_MODELS = [
    'mistralai/mistral-small-3.2-24b-instruct',  # cheap, Europe-based, hits first
    'google/gemini-2.0-flash-001',          # Gemini 2.0 Flash (stable release)
    'openai/o1-mini',                        # o1-mini (stable ID, no dated suffix)
    'openai/gpt-4o-mini',                    # fallback: reliable and cheap
    'meta-llama/llama-3.3-70b-instruct',    # fallback: strong open model
]

# ═══════════════════════════════════════════════════════════════
# RSS PARSER (stdlib only — no feedparser dependency)
# ═══════════════════════════════════════════════════════════════

def parse_feed(url, timeout=15, validate=True):
    """Fetch and parse an RSS or Atom feed; return list of entry dicts.

    `validate` says whether this URL needs re-checking before it is fetched.
    It is True for anything the dashboard supplied — that is user input, and
    the dashboard cannot see where a URL redirects to, while this is the
    process that actually makes the request. It is False only for the built-in
    fallback maps, which are reviewed code and still hold http:// addresses.
    """
    try:
        if validate:
            resp = source_directory.fetch_feed(url, timeout=timeout)
        else:
            resp = requests.get(url, timeout=timeout, headers={
                'User-Agent': 'Mozilla/5.0 (compatible; RallyNewsBot/1.0)'
            })
        resp.raise_for_status()
    except source_directory.SourceDirectoryError as e:
        print(f"  Feed refused: {e}")
        return []
    except Exception as e:
        print(f"  Feed fetch error: {e}")
        return []

    try:
        root = ET.fromstring(resp.content)
    except ET.ParseError as e:
        print(f"  Feed parse error: {e}")
        return []

    MEDIA_NS = 'http://search.yahoo.com/mrss/'

    def local(el):
        return el.tag.split('}', 1)[-1] if '}' in el.tag else el.tag

    def find_local(parent, name):
        return next((c for c in parent if local(c) == name), None)

    def findall_local(parent, name):
        return [c for c in parent if local(c) == name]

    def elem_text(parent, *path):
        node = parent
        for step in path:
            node = find_local(node, step)
            if node is None:
                return ''
        return (node.text or '').strip()

    def parse_entry(item, is_atom):
        entry = {}
        if is_atom:
            entry['title'] = elem_text(item, 'title')
            for link_el in findall_local(item, 'link'):
                href = link_el.get('href', '')
                if href:
                    entry.setdefault('link', href)
                    if link_el.get('rel', 'alternate') == 'alternate':
                        entry['link'] = href
                        break
            summary_el = find_local(item, 'summary')
            if summary_el is None:
                summary_el = find_local(item, 'content')
            entry['summary'] = (summary_el.text or '').strip() if summary_el is not None else ''
            pub_el = find_local(item, 'published')
            if pub_el is None:
                pub_el = find_local(item, 'updated')
            entry['published_parsed'] = (pub_el.text or '').strip() if pub_el is not None else None
        else:
            entry['title'] = elem_text(item, 'title')
            link_el = find_local(item, 'link')
            entry['link'] = (link_el.text or '').strip() if link_el is not None else ''
            if not entry['link']:
                guid_el = find_local(item, 'guid')
                if guid_el is not None:
                    val = (guid_el.text or '').strip()
                    if val.startswith('http'):
                        entry['link'] = val
            desc_el = find_local(item, 'description')
            entry['summary'] = (desc_el.text or '').strip() if desc_el is not None else ''
            pub_el = find_local(item, 'pubDate')
            if pub_el is None:
                pub_el = find_local(item, 'date')
            entry['published_parsed'] = (pub_el.text or '').strip() if pub_el is not None else None

        entry.setdefault('link', '')

        media_content = [
            {'url': el.get('url'), 'width': int(el.get('width', 0) or 0)}
            for el in item
            if el.tag == f'{{{MEDIA_NS}}}content' and el.get('url')
        ]
        media_content.sort(key=lambda x: x['width'], reverse=True)
        if media_content:
            entry['media_content'] = media_content

        media_thumbnail = [{'url': el.get('url')} for el in item
                           if el.tag == f'{{{MEDIA_NS}}}thumbnail' and el.get('url')]
        if media_thumbnail:
            entry['media_thumbnail'] = media_thumbnail

        enclosures = [{'href': el.get('url', ''), 'type': el.get('type', '')}
                      for el in item if local(el) == 'enclosure' and el.get('url')]
        if enclosures:
            entry['enclosures'] = enclosures

        return entry

    root_local = local(root)
    if root_local == 'feed':
        return [parse_entry(e, is_atom=True) for e in findall_local(root, 'entry')]
    else:
        channel = find_local(root, 'channel')
        parent = channel if channel is not None else root
        return [parse_entry(item, is_atom=False) for item in findall_local(parent, 'item')]


# ═══════════════════════════════════════════════════════════════
# HELPER FUNCTIONS
# ═══════════════════════════════════════════════════════════════

def is_recent(article_date):
    """Check if article is within last 48 hours"""
    if not article_date:
        return False

    try:
        pub_date = None
        if isinstance(article_date, str):
            # Try RFC 2822 (handles GMT, +0000, etc.)
            try:
                pub_date = parsedate_to_datetime(article_date)
            except Exception:
                pass
            # Try ISO 8601 variants
            if pub_date is None:
                for fmt in ['%Y-%m-%dT%H:%M:%S%z', '%Y-%m-%dT%H:%M:%SZ', '%Y-%m-%d']:
                    try:
                        pub_date = datetime.strptime(article_date, fmt)
                        break
                    except Exception:
                        continue
            if pub_date is None:
                return False
        else:
            pub_date = datetime(*article_date[:6])

        if pub_date.tzinfo is None:
            pub_date = pub_date.replace(tzinfo=datetime.now().astimezone().tzinfo)

        cutoff = datetime.now(pub_date.tzinfo) - timedelta(hours=48)
        return pub_date > cutoff
    except Exception:
        return False

def call_ai(prompt, timeout=15):
    """Call OpenRouter API with multi-model fallback"""
    if not OPENROUTER_API_KEY:
        print("ERROR: OPENROUTER_API_KEY not set")
        return None
    
    for model in AI_MODELS:
        try:
            response = requests.post(
                'https://openrouter.ai/api/v1/chat/completions',
                headers={
                    'Authorization': f'Bearer {OPENROUTER_API_KEY}',
                    'Content-Type': 'application/json',
                    **OPENROUTER_ATTRIBUTION,
                },
                json={
                    'model': model,
                    'messages': [{'role': 'user', 'content': prompt}],
                    'max_tokens': 100
                },
                timeout=timeout
            )
            
            if response.status_code == 200:
                result = response.json()['choices'][0]['message']['content'].strip()
                print(f"✓ Model {model} succeeded")
                return result
            else:
                print(f"✗ Model {model} failed: {response.status_code} — {response.text[:200]}")
                continue
                
        except Exception as e:
            print(f"✗ Model {model} error: {str(e)}")
            continue
    
    print("ERROR: All AI models failed")
    return None

def call_ai_long(prompt, max_tokens=500, timeout=30):
    """Call OpenRouter API with multi-model fallback, for longer prose responses"""
    if not OPENROUTER_API_KEY:
        print("ERROR: OPENROUTER_API_KEY not set")
        return None

    for model in AI_MODELS:
        try:
            response = requests.post(
                'https://openrouter.ai/api/v1/chat/completions',
                headers={
                    'Authorization': f'Bearer {OPENROUTER_API_KEY}',
                    'Content-Type': 'application/json',
                    **OPENROUTER_ATTRIBUTION,
                },
                json={
                    'model': model,
                    'messages': [{'role': 'user', 'content': prompt}],
                    'max_tokens': max_tokens
                },
                timeout=timeout
            )

            if response.status_code == 200:
                result = response.json()['choices'][0]['message']['content'].strip()
                print(f"✓ Model {model} succeeded")
                return result
            else:
                print(f"✗ Model {model} failed: {response.status_code} — {response.text[:200]}")
                continue

        except Exception as e:
            print(f"✗ Model {model} error: {str(e)}")
            continue

    print("ERROR: All AI models failed")
    return None

def generate_balance(rejected_articles):
    """Summarise rejected (negative/neutral) articles into one plain paragraph."""
    if not rejected_articles:
        return None

    articles_text = '\n'.join(
        f"- {a['title']}: {a['summary'][:200]}"
        for a in rejected_articles[:50]
    )

    prompt = f"""You have read the following news articles that were deemed negative or neutral today. Write a single, concise paragraph summarising your findings. Use simple, plain language and be straightforward. Everything must be truthful and based only on what these articles actually say — do not invent or extrapolate.

Articles:
{articles_text}

Write ONE paragraph only. No headers, no bullet points. Be factual and direct."""

    return call_ai_long(prompt, max_tokens=400, timeout=30)

def _rallying_cry_story(story, approved_articles):
    """The model only hands back a title and a URL for each story it mentioned.
    The website's source cards also show the story's photo, its publisher and a
    line of summary, so those are copied in from the article itself here, while
    it is still to hand. Matched by URL, then by title; a story that matches no
    approved article is dropped (returns None), and a matched story always takes
    the article's own URL."""
    match = next((a for a in approved_articles if a.get('url') == story.get('url')), None) \
        or next((a for a in approved_articles if a.get('title') == story.get('title')), None)
    if not match:
        return None
    return {
        **story,
        'url': match.get('url', ''),
        'source': match.get('source', ''),
        'summary': match.get('rally_summary') or match.get('summary', ''),
        'thumbnail': match.get('image_url', ''),
        'category': match.get('category', ''),
    }

def generate_rallying_cry(approved_articles):
    """Create a one-sentence upbeat summary of today's positive articles."""
    if not approved_articles:
        return None

    articles_text = '\n'.join(
        f"- {a['title']} | {a['url']}"
        for a in approved_articles[:20]
    )

    prompt = f"""You have the following positive news headlines. Write a single, upbeat, conversational one-sentence summary of today's good news, mentioning 2–4 specific stories naturally.

Style examples (do not copy these, they are just to show the tone and structure):
- "A new hydropower startup got funded for 2.5 million, Warsaw government recognizes gay marriage, and six new delicious recipes to try this year."
- "A new, reform-minded Prime Minister promises change in India, and global child hunger drops to its lowest ever."
- "Remembering the life and works of Alan Rickman, and a new airport opens its doors in Rio."

Headlines (title | url):
{articles_text}

Respond with valid JSON only, in this exact format:
{{
  "content": "Your single sentence here.",
  "stories": [
    {{"title": "Exact title of a story you mentioned", "url": "its url from the list above"}},
    {{"title": "Another title", "url": "its url"}}
  ]
}}

The "stories" array must contain only the 2–4 articles you actually referenced in your sentence, with titles and URLs copied exactly from the list above. Be specific, conversational, and uplifting. Do not use quotation marks around the sentence."""

    result = call_ai_long(prompt, max_tokens=400, timeout=30)
    if not result:
        return None
    # Some models wrap JSON in markdown code fences — strip them before parsing
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", result.strip())
    try:
        data = json.loads(cleaned)
        stories = [s for s in data.get('stories', []) if isinstance(s, dict) and 'title' in s]
        matched = [_rallying_cry_story(s, approved_articles) for s in stories]
        return {'content': data.get('content', ''), 'stories': [s for s in matched if s is not None]}
    except (json.JSONDecodeError, AttributeError):
        # AI returned plain text instead of JSON — use it as content directly
        if cleaned.startswith('{') or cleaned.startswith('['):
            return None  # Still malformed JSON, skip rather than surface garbage
        return {'content': cleaned, 'stories': []}

def generate_rallying_cry_rss(entry):
    """Write rallyingcries.rss containing only the single most recent rallying cry."""
    site_url = ''
    if RALLYING_API_URL:
        parts = RALLYING_API_URL.split('/api/')
        site_url = parts[0] if len(parts) > 1 else RALLYING_API_URL

    def to_rfc2822(ts_str):
        try:
            dt = datetime.strptime(ts_str.rstrip('Z'), '%Y-%m-%dT%H:%M:%S')
            return dt.strftime('%a, %d %b %Y %H:%M:%S +0000')
        except Exception:
            return datetime.utcnow().strftime('%a, %d %b %Y %H:%M:%S +0000')

    def format_title_date(date_str):
        try:
            dt = datetime.strptime(date_str, '%Y-%m-%d')
            return dt.strftime('%B %-d, %Y')
        except Exception:
            return date_str

    def xml_escape(text):
        return (str(text)
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;'))

    now_rfc = datetime.utcnow().strftime('%a, %d %b %Y %H:%M:%S +0000')
    title = f"Rallying Cry – {format_title_date(entry.get('date', ''))}"

    rss = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0">\n'
        '  <channel>\n'
        '    <title>Rallying Cries – Rally News</title>\n'
        f'    <link>{xml_escape(site_url)}</link>\n'
        '    <description>The most recent uplifting one-sentence summary of the day\'s positive news.</description>\n'
        '    <language>en-us</language>\n'
        f'    <lastBuildDate>{now_rfc}</lastBuildDate>\n'
        '    <item>\n'
        f'      <title>{xml_escape(title)}</title>\n'
        f'      <description>{xml_escape(entry.get("content", ""))}</description>\n'
        f'      <pubDate>{to_rfc2822(entry.get("timestamp", ""))}</pubDate>\n'
        f'      <guid isPermaLink="false">rallying-cry-{xml_escape(entry.get("timestamp", entry.get("date", "")))}</guid>\n'
        '    </item>\n'
        '  </channel>\n'
        '</rss>\n'
    )

    with open('rallyingcries.rss', 'w', encoding='utf-8') as f:
        f.write(rss)
    print("✓ rallyingcries.rss updated")

def score_article(title, summary, filter_config, cache=None):
    """Score a story against the filter version deployed in Rally Studio.

    Still one AI call per candidate: the model answers every scoring question in
    a single reply, and the average of those answers is the story's score.

    With a cache (score_cache.py), a story judged by an earlier run under the
    same filter wording is not sent to the model again: its stored answers are
    evaluated afresh instead, which gives the same result.

    Returns (average, published, why_not). The average is None when the model
    gave no usable answer — the caller treats that as a rejection, because
    publishing on an unparseable reply would mean publishing unjudged.
    """
    prompt = editorial_filter.build_prompt(filter_config, title, summary)
    expected = len(filter_config['questions'])
    scores = score_cache.get(cache, prompt) if cache is not None else None
    if scores is not None and len(scores) == expected:
        print(f"    (score remembered from an earlier run)")
    else:
        scores = editorial_filter.parse_scores(call_ai(prompt), expected)
        if scores is None:
            return None, False, 'no usable answer'
        if cache is not None:
            score_cache.put(cache, prompt, scores)
    return editorial_filter.evaluate(filter_config, scores)

def is_duplicate_topic(new_title, new_summary, recent_articles):
    """Check if this article is about the same topic as recent articles.

    One call that shows the model the 20 newest articles at once (dedupe.py),
    rather than one call per article. A failed call counts as not a duplicate,
    as it did before.
    """
    recent = recent_articles[:dedupe.RECENT]
    if not recent:
        return False
    prompt = dedupe.build_prompt(new_title, new_summary, recent)
    match = dedupe.parse_reply(call_ai(prompt, timeout=20), len(recent))
    if match:
        print(f"    ✗ Duplicate topic of: {recent[match - 1]['title'][:60]}...")
        return True
    return False

def categorize_article(title, summary):
    """Determine article category using AI"""
    prompt = f"""Categorize this article into ONE category:

Title: {title}
Summary: {summary}

Categories:
- climate (environment, sustainability, renewable energy, conservation, emissions)
- transportation (transit, infrastructure, mobility, trains, subways, roads)
- ai (technology, science, research, innovation, space, computing)
- business (economy, finance, companies, startups, trade, investments)
- politics (government, policy, legislation, elections, democracy, parliament)
- entertainment (film, music, celebrity, sports, games, TV, events)
- world (international news, diplomacy, global affairs, conflicts, peace)
- religion (faith, spirituality, churches, religious leaders)
- arts (culture, literature, books, museums, theater, visual arts)

Answer with ONLY the category name (one word)."""
    
    result = call_ai(prompt, timeout=10)
    
    if result:
        category = result.strip().lower()
        # Validate it's a real category
        if category in VALID_CATEGORIES:
            return category
    
    # Fallback to world if AI fails or returns invalid category
    return 'world'

def enrich_article_metadata(title, summary, content):
    """Use Mistral (acting as an expert content editor) to add editorial metadata
    to a new article, based only on its headline, summary, and first paragraph."""
    prompt = f"""You are an expert content editor for a positive news outlet. Read the headline, summary, and first paragraph below and decide six pieces of metadata about it. Base every judgment strictly on the text given — do not guess, assume, or invent anything that isn't actually stated or clearly implied.

Headline: {title}
Summary: {summary}
First paragraph: {content}

Decide:
1. writing_style — the tone/register of THIS reporting (not the underlying event). Pick 1, or at most 2 if the piece genuinely blends two. Choose only from: Formal, Casual, Scientific, Investigative, Funny, Thoughtful.
2. complexity — how demanding the writing is to read. Choose exactly one: Simple, Moderate, Complex.
3. topics — the general subject area(s) this story is about, as short lowercase phrases (e.g. "sports", "space", "movies", "tv", "books", "politics", "health", "wildlife"). List only topics that are clearly central to the story, at most 4.
4. countries — real-world countries that are directly affected by or are the setting of this story. Use full country names. Leave empty if no specific country is identifiable.
5. people — real, specific named individuals (full names as given) who are actually mentioned in this text. Do not include organizations, generic titles, or fictional characters. Leave empty if none are named.
6. region — the one region of the world this story is covering: where it takes place, or who it mainly affects. This is about the story, not about where the publisher is based. Choose exactly one of: {', '.join(source_directory.RALLY_REGIONS)}. Use "None" if the story is global, spans several regions equally, or its region cannot be determined from the text.

Respond with valid JSON only, in this exact format and nothing else:
{{
  "writing_style": ["Thoughtful"],
  "complexity": "Moderate",
  "topics": ["example topic"],
  "countries": ["Example Country"],
  "people": ["Example Name"],
  "region": "Europe"
}}"""

    result = call_ai_long(prompt, max_tokens=300, timeout=20)
    defaults = {'writing_style': [], 'complexity': 'Moderate', 'topics': [], 'countries': [],
                'people': [], 'region': None}
    if not result:
        return defaults

    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", result.strip())
    try:
        data = json.loads(cleaned)
    except (json.JSONDecodeError, AttributeError):
        return defaults

    styles = data.get('writing_style', [])
    if isinstance(styles, str):
        styles = [styles]
    styles = [s for s in styles if s in VALID_WRITING_STYLES][:2]

    complexity = data.get('complexity', '')
    if complexity not in VALID_COMPLEXITY:
        complexity = 'Moderate'

    def clean_list(key):
        values = data.get(key, [])
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, list):
            return []
        return [str(v).strip() for v in values if isinstance(v, (str, int, float)) and str(v).strip()]

    return {
        'writing_style': styles,
        'complexity': complexity,
        'topics': clean_list('topics'),
        'countries': clean_list('countries'),
        'people': clean_list('people'),
        'region': clean_region(data.get('region')),
    }


def clean_region(value):
    """The model's region if it is one of Rally's regions, else None."""
    if not isinstance(value, str):
        return None
    wanted = value.strip().lower()
    for region in source_directory.RALLY_REGIONS:
        if region.lower() == wanted:
            return region
    return None


def article_region(metadata_region, source_name, continents):
    """The region an article counts toward in the per-run coverage check.

    The region the story is covering, as the metadata pass decided it. When the
    model could not name one — or named somewhere that is not one of Rally's
    regions — the story falls back to its source's continent, which is what
    the check used for every story before. Source verification is unaffected:
    a source's country and continent are still what the directory says.
    """
    return metadata_region or continents.get(source_name)


# Two headline words in five is ordinary overlap — the story is about what the
# headline says it is about. Four in five means the model has handed the
# headline back in different clothes, which is worth paying for exactly once.
HEADLINE_ECHO_RATIO = 0.8
RALLY_SUMMARY_MIN_CHARS = 40
RALLY_SUMMARY_MAX_CHARS = 700


def _significant_words(text):
    """Lowercase words worth comparing — short ones carry no signal."""
    return {w for w in re.findall(r"[a-z0-9]+", (text or '').lower()) if len(w) > 3}


def restates_headline(text, title):
    """True when the opening sentence is mostly just the headline again."""
    title_words = _significant_words(title)
    if len(title_words) < 4:
        return False
    first_sentence = re.split(r'(?<=[.!?])\s', (text or '').strip())[0]
    shared = title_words & _significant_words(first_sentence)
    return len(shared) >= max(4, round(len(title_words) * HEADLINE_ECHO_RATIO))


def generate_rally_summary(title, summary, content, source):
    """Rally's own two or three sentences about a story, in Rally's own words.

    Every other text field on a scraped row belongs to the publisher: `summary`
    is their feed's description and `content` is the opening of their piece. So
    an article page built only from those is a near-copy of the source, which
    loses to the source every time and is not what a publisher-friendly
    aggregator should be publishing. This is the one field on a scraped row that
    is Rally's, and the one an assistant can quote without quoting the publisher.

    Returns '' if the model is unavailable or gives back something unusable —
    the article page falls back to the publisher's summary in that case, which
    is what it shows today.
    """
    prompt = f"""You are a news editor at Rally, a positive-news outlet that sends readers on to the publishers who did the reporting. Write Rally's own short note about the story below: two or three sentences, 40 to 70 words.

Headline: {title}
Publisher: {source}
Their summary: {summary}
Their opening paragraph: {content}

Rules:
- Base every statement strictly on the text above. Do not add facts, figures, names, dates or context that are not in it.
- Do not repeat the headline back — the reader has just read it.
- Say what actually changed, who it helps, and why it counts as good news.
- Plain, warm and specific. No hype, no exclamation marks, no rhetorical questions.
- Do not mention Rally, the publisher, or that this is a summary.

Return only the sentences — no preamble, no quotation marks, no markdown."""

    result = call_ai_long(prompt, max_tokens=200, timeout=20)
    if not result:
        return ''

    text = re.sub(r"^```(?:\w+)?\s*|\s*```$", "", result.strip()).strip()
    text = text.strip('"“”').strip()
    text = re.sub(r'\s+', ' ', text)

    if not (RALLY_SUMMARY_MIN_CHARS <= len(text) <= RALLY_SUMMARY_MAX_CHARS):
        print(f"    ✗ Rally summary rejected: {len(text)} chars")
        return ''
    if restates_headline(text, title):
        print(f"    ✗ Rally summary rejected: restates the headline")
        return ''
    return text


def contains_html(text):
    """Detect raw HTML markup in feed text (e.g. ScienceAlert's <p> summaries)."""
    return bool(re.search(r'<[a-zA-Z][^>]*>', text or ''))


def strip_html(text):
    """Plain text from feed markup: tags out, entities decoded, spaces collapsed.

    RSS descriptions are not plain text and are not consistent about it. Some
    feeds send a clean sentence, some send `<p>` around it, and the WordPress
    ones (BusinessDay, Premium Times) lead with the whole `<img srcset=...>`
    tag. Whatever arrives, what gets stored is the words.

    Entities are decoded before the tags come out, so a feed that escaped its
    markup twice (`&lt;p&gt;`) is cleaned as markup rather than left as
    literal angle brackets in the headline.
    """
    if not text:
        return ''

    plain = html.unescape(str(text))
    if '<' in plain:
        plain = BeautifulSoup(plain, 'html.parser').get_text(' ')
    return re.sub(r'\s+', ' ', plain).strip()


def extract_first_paragraph(url):
    """Extract first paragraph from article"""
    try:
        response = requests.get(url, timeout=10, headers={
            'User-Agent': 'Mozilla/5.0 (compatible; RallyNewsBot/1.0)'
        })
        soup = BeautifulSoup(response.text, 'html.parser')
        
        # Try common paragraph selectors
        for selector in ['article p', '.article-body p', '.story-body p', 'p']:
            paragraphs = soup.select(selector)
            for p in paragraphs:
                text = p.get_text().strip()
                if len(text) > 100:  # Substantial paragraph
                    return text[:500]
        
        return None
    except:
        return None

def upscale_image_url(url):
    """Try to swap known low-res CDN parameters for higher-res equivalents.
    Falls back to the original URL if anything goes wrong."""
    if not url:
        return url
    try:
        # BBC: ichef.bbci.co.uk/ace/standard/{n}/ — replace any width with 1024
        url = re.sub(
            r'(ichef\.bbci\.co\.uk/ace/standard/)\d+/',
            r'\g<1>1024/',
            url
        )
        # SMH/FFX: $width_NNN and $height_NNN URL params
        url = re.sub(r'\$width_\d+', '$width_1200', url)
        url = re.sub(r'\$height_\d+', '$height_675', url)
        return url
    except Exception:
        return url


def usable_image_url(img, used_images):
    """Return the best working form of a candidate image URL, or None.

    An upscaled URL is preferred, but only if the CDN actually serves it — some
    sources 404 on the higher-resolution path — so the original is kept as a
    fallback. A candidate that is already used, dead, or too small and plain to
    be a story photo is rejected.
    """
    if not img:
        return None

    upscaled = upscale_image_url(img)
    for candidate in ([upscaled, img] if upscaled != img else [img]):
        if candidate in used_images:
            continue
        if image_library.is_usable_image(candidate):
            return candidate
    return None


def page_image_candidates(soup, article_url):
    """Image URLs worth trying from an article page, best first.

    The social-card tags come first: they are the publisher's own answer to
    "which photo is this story?". Only if the page has none of them does this
    look at the body, and then at the biggest image on it rather than the first
    one in the markup — the first `<img>` on a news page is almost always the
    masthead.
    """
    candidates = []

    def add(value):
        if value:
            candidates.append(urljoin(article_url, value.strip()))

    for attrs in ({'property': 'og:image'}, {'property': 'og:image:secure_url'},
                  {'name': 'twitter:image'}, {'name': 'twitter:image:src'}):
        for tag in soup.find_all('meta', attrs=attrs):
            add(tag.get('content'))

    link = soup.find('link', rel='image_src')
    if link:
        add(link.get('href'))

    # Body images, largest declared size first. Anything that does not say how
    # big it is sorts last but is still tried — plenty of CMSes omit the
    # attributes, and is_usable_image measures the file itself anyway.
    def declared_area(tag):
        try:
            return int(tag.get('width') or 0) * int(tag.get('height') or 0)
        except (TypeError, ValueError):
            return 0

    body_images = [t for t in soup.find_all('img', src=True)
                   if not image_library.looks_like_junk_image(
                       urljoin(article_url, t['src'].strip()))]
    for tag in sorted(body_images, key=declared_area, reverse=True)[:6]:
        add(tag['src'])

    return candidates


def get_article_image(entry, used_images):
    """Extract a unique, working image URL from an article. None if there isn't one."""
    # Try media content, widest variant first (parse_feed sorts them)
    for media in entry.get('media_content') or []:
        img = usable_image_url(media.get('url'), used_images)
        if img:
            return img

    # Try enclosures
    if entry.get('enclosures'):
        for enc in entry['enclosures']:
            if 'image' in enc.get('type', ''):
                img = usable_image_url(enc.get('href'), used_images)
                if img:
                    return img

    # Fetch the page. Its social-card image beats a feed thumbnail, which is
    # sized for a list and usually fails the quality check anyway, so the
    # thumbnail is kept back as the last thing tried.
    try:
        article_url = entry.get('link', '')
        if article_url:
            response = requests.get(article_url, timeout=10, headers={
                'User-Agent': 'Mozilla/5.0 (compatible; RallyNewsBot/1.0)'
            })
            soup = BeautifulSoup(response.text, 'html.parser')
            for candidate in page_image_candidates(soup, article_url):
                img = usable_image_url(candidate, used_images)
                if img:
                    return img
    except Exception:
        pass

    if entry.get('media_thumbnail'):
        img = usable_image_url(entry['media_thumbnail'][0].get('url'), used_images)
        if img:
            return img

    return None


def article_day(timestamp):
    """Calendar day an article belongs to. Today if the timestamp is unreadable.

    Handles both what the scraper writes (ISO with a trailing Z) and what MySQL
    hands back ('YYYY-MM-DD HH:MM:SS').
    """
    if timestamp:
        text = str(timestamp).strip().rstrip('Z').replace(' ', 'T')
        try:
            return datetime.fromisoformat(text).date()
        except ValueError:
            pass
    return datetime.now().date()


def fallback_images_by_day(articles):
    """Default photos already in use, grouped by the day of the article using them.

    A library photo may be repeated across the archive but not twice on the same
    day, so each day keeps its own set of taken photos.
    """
    by_day = {}
    for article in articles:
        url = article.get('image_url')
        if url and image_library.is_fallback_url(url):
            by_day.setdefault(article_day(article.get('timestamp')), set()).add(url)
    return by_day


def get_fallback_image(title, summary, category, metadata, used_today):
    """Closest-matching photo from the royalty-free library, by file name.

    Used when a story has no image of its own, or the one it has is broken.
    `used_today` is the set of library photos already taken on that article's
    day; photos used on other days are free to come round again.

    The photo is fetched before it is handed back: the manifest lists file names
    that were in the bucket when it was last built, and a name that has since
    been renamed or removed would otherwise reach the site as a broken image —
    exactly what the library exists to prevent.
    """
    return image_library.pick_image(
        title=title,
        summary=summary,
        topics=metadata.get('topics', []),
        category=category,
        countries=metadata.get('countries', []),
        used_images=used_today,
        verify=image_library.is_reachable,
    )

# ═══════════════════════════════════════════════════════════════
# DATABASE API
# ═══════════════════════════════════════════════════════════════

def api_get(params=None):
    """GET articles from the PHP API. Returns list or None on failure."""
    try:
        resp = requests.get(NEWS_API_URL, params=params, timeout=30)
        if resp.ok:
            return resp.json()
    except Exception as e:
        print(f"Warning: API GET failed ({type(e).__name__}): {e}")
    return None

def api_post(articles):
    """POST articles to the PHP API. Returns number inserted or 0 on failure."""
    try:
        resp = requests.post(
            NEWS_API_URL,
            json=articles,
            headers={'X-API-Key': NEWS_API_KEY, 'Content-Type': 'application/json'},
            timeout=60,
        )
        if resp.ok:
            return resp.json().get('inserted', 0)
        print(f"Warning: API POST returned {resp.status_code}: {resp.text[:200]}")
    except Exception as e:
        print(f"Warning: API POST failed ({type(e).__name__}): {e}")
    return 0

def api_patch(updates):
    """PATCH existing articles (matched on url). Returns number updated."""
    try:
        resp = requests.patch(
            NEWS_API_URL,
            json=updates,
            headers={'X-API-Key': NEWS_API_KEY, 'Content-Type': 'application/json'},
            timeout=60,
        )
        if resp.ok:
            return resp.json().get('updated', 0)
        print(f"Warning: API PATCH returned {resp.status_code}: {resp.text[:200]}")
    except Exception as e:
        print(f"Warning: API PATCH failed ({type(e).__name__}): {e}")
    return 0

def api_post_entry(url, entry):
    """POST a single {date, timestamp, content} entry to a sidecar endpoint."""
    if not url or not NEWS_API_KEY:
        return False
    try:
        resp = requests.post(
            url,
            json=entry,
            headers={'X-API-Key': NEWS_API_KEY, 'Content-Type': 'application/json'},
            timeout=15,
        )
        return resp.ok
    except Exception as e:
        print(f"Warning: POST to {url} failed ({type(e).__name__}): {e}")
        return False

def report_run_to_api(run):
    """Tell Studio what this run did, so a blank scrape is visible there.

    Sent for every run, not just the empty ones: "was the LAST run blank" only
    has an answer if the good ones are recorded too, and a warning about a blank
    from three days ago would be worse than no warning at all.

    Best-effort and deliberately quiet about failure. The run has already
    happened and its stories are already saved by this point; losing the report
    costs a line on a dashboard, and it must never cost more than that.
    """
    if not SCRAPE_REPORT_URL or not NEWS_API_KEY:
        return False
    ok = api_post_entry(SCRAPE_REPORT_URL, run)
    if ok:
        print(f"  Reported the run to Studio ({run['published']} published)")
    return ok


def api_get_entries(url, limit=50):
    """GET entries from a sidecar endpoint. Returns list or None on failure."""
    if not url:
        return None
    try:
        resp = requests.get(url, params={'limit': limit}, timeout=15)
        if resp.ok:
            return resp.json()
    except Exception as e:
        print(f"Warning: GET {url} failed ({type(e).__name__}): {e}")
    return None

def migrate_json_entries_via_api(json_path, endpoint_url):
    """One-time migration: POST all entries from a JSON file if the table is empty."""
    if not endpoint_url or not NEWS_API_KEY:
        return
    try:
        resp = requests.get(endpoint_url, params={'limit': 1}, timeout=15)
        if not resp.ok or len(resp.json()) > 0:
            return
    except Exception:
        return
    try:
        with open(json_path, 'r') as f:
            entries = json.load(f)
    except FileNotFoundError:
        return
    if not entries:
        return
    print(f"First run: migrating {len(entries)} entries from {json_path}...")
    try:
        resp = requests.post(
            endpoint_url,
            json=entries,
            headers={'X-API-Key': NEWS_API_KEY, 'Content-Type': 'application/json'},
            timeout=30,
        )
        if resp.ok:
            print(f"✓ Migrated {json_path}")
        else:
            print(f"✗ Migration of {json_path} failed: {resp.status_code}")
    except Exception as e:
        print(f"✗ Migration of {json_path} error: {e}")

def migrate_from_json_via_api():
    """One-time migration: POST all news.json articles to API if the DB is empty."""
    existing = api_get({'limit': 1})
    if existing is None or len(existing) > 0:
        return

    try:
        with open('news.json', 'r') as f:
            articles = json.load(f)
    except FileNotFoundError:
        return

    if not articles:
        return

    print(f"First run: migrating {len(articles)} articles to database...")
    inserted = api_post(articles)
    print(f"✓ Migration complete: {inserted} articles inserted")

# ═══════════════════════════════════════════════════════════════
# MAIN SCRAPER
# ═══════════════════════════════════════════════════════════════

def load_source_directory():
    """Decide which sources this run scrapes.

    The dashboard's list is authoritative. The maps at the top of this file are
    now only a last-resort fallback, for the case where the API is unreachable
    AND there is no lockfile — a scraper with no sources at all is worse than
    one running a slightly stale list.

    Where the list came from decides one more thing: whether feed URLs are
    re-validated before they are fetched. A URL from the dashboard is user
    input and gets the full check, including at every redirect. The built-in
    maps are code, reviewed in git, and still hold four http:// addresses that
    an https-only check would reject — so those are fetched as they always were.

    Returns (feeds, allowed_sources, continents, validate_feeds, paywalled) —
    the last being the sources marked paywalled in Studio, which may make up at
    most half of a run (see editorial_filter.limit_paywalled).
    """
    print(f"\n{'-' * 60}")
    print("Source directory")
    print(f"{'-' * 60}")

    sources, origin = source_directory.load_sources()

    if origin == 'none':
        code_feeds = {n: u for n, u in RSS_FEEDS.items() if n in WHITELISTED_SOURCES}
        print(f"  !! No dashboard list and no lockfile — falling back to the "
              f"{len(code_feeds)} sources built into scraper.py")
        # The built-in maps carry no paywall flags, so on this last-resort
        # path nothing is treated as paywalled.
        return code_feeds, set(code_feeds), dict(SOURCE_CONTINENTS), False, set()

    feeds      = {s['source']: s['feed_url'] for s in sources}
    continents = {s['source']: s['continent'] for s in sources if s['continent']}
    no_continent = [s['source'] for s in sources if not s['continent']]
    if no_continent:
        # A source with no continent still gets scraped; it just cannot satisfy
        # the per-run coverage check, so it is worth saying out loud.
        print(f"  No continent set for: {', '.join(sorted(no_continent))}")

    paywalled = {s['source'] for s in sources if s.get('paywalled')}
    print(f"  Scraping {len(feeds)} sources from {origin} ({len(paywalled)} paywalled)")
    return feeds, set(feeds), continents, True, paywalled


def report_run_shortfall(new_articles, rejected_scores, cutoff, required_continents,
                         continents, filter_config, unused=()):
    """Say whether the run met its per-run minimum, and what it would have taken.

    The scraper has always aimed for MIN_NEW_ARTICLES stories per run and full
    continent coverage, stopping early only when the feeds run dry or the clock
    runs out. Now that the filter is adjustable, a short run is most often the
    filter biting rather than the feeds being quiet — so when the target is
    missed this reports what would have met it, instead of leaving someone to
    guess which of the two it was.
    """
    found = len(new_articles)
    strong = sum(1 for a in new_articles
                 if editorial_filter.is_preferred(filter_config, a['positivity_score']))
    covered = {a.get('region') for a in new_articles}
    covered.discard(None)
    missing = sorted(required_continents - covered)

    print(f"\n{'═' * 60}")
    if found:
        # How the run was filled matters as much as whether it filled: a run
        # entirely of strong stories and a run propped up by the fallback band
        # are the same number and very different weeks.
        print(f"Filled with {strong} at {filter_config['strong_score']}+"
              + (f" and {found - strong} from the fallback band down to {cutoff}"
                 if found > strong else " and nothing from below"))
    if unused:
        # These qualified; the run just did not need them. Worth naming, because
        # from outside it looks like they were never found.
        print(f"  {len(unused)} more qualified but {'was' if len(unused) == 1 else 'were'} "
              f"not needed (scored "
              f"{', '.join(str(a['positivity_score']) for a in unused[:8])}"
              f"{'…' if len(unused) > 8 else ''})")
    if not found:
        print("BLANK SCRAPE: nothing qualified, so nothing was published. Reported "
              "to Studio, where it shows on the Filters page.")
    if found >= MIN_NEW_ARTICLES and not missing:
        print(f"Run met its target: {found} stories, all "
              f"{len(required_continents)} continents covered")
    elif found >= MIN_NEW_ARTICLES:
        # The count was met; only coverage fell short.
        print(f"Run met its story target ({found}/{MIN_NEW_ARTICLES}) but found "
              f"nothing from: {', '.join(missing)}")
    else:
        print(f"Run finished short: {found}/{MIN_NEW_ARTICLES} stories"
              + (f", and nothing from {', '.join(missing)}" if missing else ""))

        # How many more would have qualified at each lower cutoff. Half a point
        # at a time: the score is an average of ten answers, so the interesting
        # gaps are smaller than a whole point.
        lower = round(cutoff - 0.5, 1)
        while lower >= editorial_filter.CUTOFF_MIN:
            extra = sum(1 for s in rejected_scores if s >= lower)
            if extra:
                print(f"  A cutoff of {lower} would have added up to {extra} more "
                      f"({found + extra} total)")
            lower = round(lower - 0.5, 1)
        if rejected_scores:
            near = sum(1 for s in rejected_scores if cutoff - 0.5 <= s < cutoff)
            print(f"  {len(rejected_scores)} stories were turned away by the filter"
                  + (f", {near} of them within half a point of the cutoff" if near else ""))
        elif not unused:
            print("  Nothing was turned away by the filter — the feeds simply "
                  "had little to offer this run")
    print(f"{'═' * 60}")


def scrape_news():
    """Main scraping function"""
    print("═" * 60)
    print("RALLY NEWS SCRAPER - Starting")
    print("═" * 60)

    SCRAPE_TIMEOUT = 45 * 60   # 45 minutes max per run
    BATCH_SIZE = 10             # feed entries examined per pass

    # Which sources this run scrapes. The dashboard decides; the maps above are
    # only a last resort. See load_source_directory().
    feeds, allowed_sources, continents, validate_feeds, paywalled_sources = load_source_directory()

    # The editorial judgement, also owned by the dashboard — specifically, by
    # whichever filter version is deployed in Rally Studio. Its built-in defaults
    # reproduce the deployed wording, so the fallback path judges stories the
    # same way when the API is unreachable.
    print(f"\n{'-' * 60}")
    filter_config, filter_origin = editorial_filter.load_filter()
    cutoff = filter_config['min_score']
    print(f"Editorial filter from {filter_origin}: “{filter_config.get('version_name')}”"
          + (f" (version {filter_config['version_id']})" if filter_config.get('version_id') else ""))
    print(f"  Qualify at {cutoff}+ on the average of "
          f"{len(filter_config['questions'])} scoring questions; "
          f"{filter_config['veto_count']} answers of 1 fail a story")
    print(f"  This run takes every story at {filter_config['strong_score']}+, and reaches "
          f"down to {cutoff} only to fill a shortfall")
    print(f"  Nothing under {editorial_filter.HARD_FLOOR} is published, ever")
    print(f"  {len(filter_config.get('examples') or [])} worked examples")
    print(f"{'-' * 60}")

    # Continents we expect to cover — every continent that has a live feed.
    required_continents = {
        continents[s] for s in feeds
        if s in allowed_sources and s in continents
    }

    start_time = time.time()

    # Load existing articles for deduplication
    existing_articles = []
    used_images = set()
    existing_urls = set()
    api_available = bool(NEWS_API_URL and NEWS_API_KEY)
    print(f"NEWS_API_URL set: {bool(NEWS_API_URL)}")
    print(f"NEWS_API_KEY set: {bool(NEWS_API_KEY)}")

    if api_available:
        migrate_from_json_via_api()
        migrate_json_entries_via_api('balance.json', BALANCE_API_URL)
        migrate_json_entries_via_api('rallyingcry.json', RALLYING_API_URL)
        fetched = api_get({'limit': 200})
        print(f"API GET result: {type(fetched).__name__}, length={len(fetched) if fetched is not None else 'N/A'}")
        if fetched is not None:
            existing_articles = fetched
            used_images = {a.get('image_url') for a in existing_articles if a.get('image_url')}
            existing_urls = {a['url'] for a in existing_articles}
            print(f"Loaded {len(existing_articles)} existing articles from database")
        else:
            api_available = False

    if not api_available:
        try:
            with open('news.json', 'r') as f:
                existing_articles = json.load(f)
                for article in existing_articles:
                    article.pop('rallying_cry', None)
                used_images = {a.get('image_url') for a in existing_articles if a.get('image_url')}
                existing_urls = {a['url'] for a in existing_articles}
                print(f"Falling back to news.json: {len(existing_articles)} existing articles loaded")
        except FileNotFoundError:
            print("No news.json found — starting fresh")

    # Royalty-free photo library used when an article has no usable image.
    # If the manifest is empty, try to rebuild it from the bucket once.
    fallback_library = image_library.load_library()
    if not fallback_library:
        fallback_library = image_library.refresh_library()
    if fallback_library:
        print(f"Default image library: {len(fallback_library)} photos")
    else:
        print("Warning: default image library is empty — articles without a "
              "working image will be skipped. Run: python image_library.py --refresh")

    # Default photos may repeat across days, but only once on any given day.
    fallback_by_day = fallback_images_by_day(existing_articles)
    used_fallbacks_today = fallback_by_day.setdefault(datetime.now().date(), set())
    if used_fallbacks_today:
        print(f"Default photos already used today: {len(used_fallbacks_today)}")

    # How many of what we are holding are tier-1 stories, and how many are the
    # fallback band. The run aims to fill its target with the first kind: the
    # second exists only to cover a shortfall, so it must never be what ends the
    # search.
    def strong_held():
        return sum(1 for a in new_articles
                   if editorial_filter.is_preferred(filter_config, a['positivity_score']))

    # At least half of what a run publishes must be free to read (Sam's rule;
    # editorial_filter.limit_paywalled enforces it on the published set). So
    # the search counts only tier-1 stories that rule would let through: every
    # free one, and as many paywalled ones as there are free ones. Otherwise a
    # run holding eight paywalled and seven free 7.5s would stop searching,
    # then publish fourteen.
    def is_paywalled(a):
        return a.get('source') in paywalled_sources

    def usable_strong():
        strong = [a for a in new_articles
                  if editorial_filter.is_preferred(filter_config, a['positivity_score'])]
        free = sum(1 for a in strong if not is_paywalled(a))
        return free + min(len(strong) - free, free)

    new_articles = []
    rejected_articles = []   # negative/neutral articles collected for balance.json
    rejected_scores = []     # scores of stories the cutoff turned away, for the run summary
    scored_count = 0         # candidates judged this run (scored now or remembered), for the run report
    # Scores from earlier runs (score_cache.py). A story the filter has already
    # judged, under the same filter wording, is not sent to the model again.
    scores_seen = score_cache.load()
    print(f"Remembered scores from earlier runs: {len(scores_seen)}")
    best_score = None        # the best score seen this run, qualified or not
    checked_urls = set()     # URLs already evaluated this run (across all passes)
    pass_num = 0

    while True:
        elapsed = time.time() - start_time

        if elapsed >= SCRAPE_TIMEOUT:
            print(f"\nTimeout reached after {pass_num} passes ({elapsed/60:.1f} min)")
            break

        covered_continents = {a.get('region') for a in new_articles}
        covered_continents.discard(None)
        missing_continents = required_continents - covered_continents

        # The target is measured in tier-1 stories, not in qualifying ones.
        # Counting the fallback band here would let a handful of 6.6s end the
        # search while the feeds still had 7.5s in them — exactly backwards.
        if usable_strong() >= MIN_NEW_ARTICLES and not missing_continents:
            print(f"\nTarget reached: {usable_strong()} stories at "
                  f"{filter_config['strong_score']}+ (at least half free to read), "
                  f"all {len(required_continents)} continents covered")
            break

        start_idx = pass_num * BATCH_SIZE
        end_idx = start_idx + BATCH_SIZE

        print(f"\n{'─' * 60}")
        print(f"Pass {pass_num + 1}: checking feed entries {start_idx + 1}–{end_idx}")
        print(f"Articles found so far: {usable_strong()}/{MIN_NEW_ARTICLES} at "
              f"{filter_config['strong_score']}+ counting toward the target"
              f" ({len(new_articles) - strong_held()} more in the fallback band)")
        if missing_continents:
            print(f"Continents still needed: {', '.join(sorted(missing_continents))}")
        print(f"{'─' * 60}")

        new_candidates_this_pass = 0

        for source_name, feed_url in feeds.items():
            if source_name not in allowed_sources:
                continue

            if time.time() - start_time >= SCRAPE_TIMEOUT:
                break

            print(f"\nScraping: {source_name}")

            try:
                entries = parse_feed(feed_url, validate=validate_feeds)

                for entry in entries[start_idx:end_idx]:
                    url = entry.get('link', '').strip()
                    if urlsplit(url).scheme not in ('http', 'https'):
                        continue
                    if not url or url in checked_urls:
                        continue

                    checked_urls.add(url)
                    new_candidates_this_pass += 1

                    pub_date = entry.get('published_parsed')
                    if not is_recent(pub_date):
                        continue

                    # Feed text is markup as often as it is prose. Clean it here,
                    # once, so everything downstream — the filter's scoring, the
                    # duplicate check, the metadata, the photo matching and the
                    # row that reaches the database — works on the words alone.
                    title = strip_html(entry.get('title', ''))
                    raw_summary = entry.get('summary', entry.get('description', '')).strip()
                    summary_was_markup = contains_html(raw_summary)
                    summary = strip_html(raw_summary)

                    if not all([title, url]):
                        continue

                    if url in existing_urls:
                        continue

                    # Cap: no more than 2 new articles per source per run
                    source_count = sum(1 for a in new_articles if a['source'] == source_name)
                    if source_count >= 2:
                        print(f"    ✗ Already have 2 articles from {source_name} this run")
                        continue

                    # Once the target is met on tier 1, only keep scraping to
                    # fill in continents we don't yet have a story from. A
                    # story's region is only known after the metadata pass, so
                    # the source's continent stands in as a cheap first guess
                    # here; it is checked again against the story's own region
                    # once that is known.
                    continent = continents.get(source_name)
                    covered_now = {a.get('region') for a in new_articles}
                    fills_a_gap = continent is not None and continent not in covered_now
                    if usable_strong() >= MIN_NEW_ARTICLES and not fills_a_gap:
                        continue

                    # Paywalled stories can be at most half of the run. While the
                    # run already holds more paywalled stories than free ones,
                    # another paywalled one could not be published anyway, so it
                    # is not worth the scoring and enrichment calls.
                    if source_name in paywalled_sources:
                        paid = sum(1 for a in new_articles if is_paywalled(a))
                        if paid > len(new_articles) - paid:
                            print(f"    ✗ Paywalled, and the run already holds {paid} paywalled "
                                  f"to {len(new_articles) - paid} free")
                            continue

                    print(f"  Checking: {title[:60]}...")
                    score, qualified, why_not = score_article(title, summary, filter_config, scores_seen)
                    scored_count += 1
                    if score is None:
                        # No usable answer from the model. Rejecting is the safe
                        # direction: publishing here would mean publishing a
                        # story nothing actually judged.
                        print(f"    ✗ No score returned — skipping")
                        rejected_articles.append({'title': title, 'summary': summary[:300]})
                        continue
                    best_score = score if best_score is None else max(best_score, score)
                    if not qualified:
                        print(f"    ✗ Scored {score}/10 — {why_not}")
                        rejected_articles.append({'title': title, 'summary': summary[:300]})
                        rejected_scores.append(score)
                        continue

                    if editorial_filter.is_preferred(filter_config, score):
                        print(f"    ✓ Scored {score}/10")
                    else:
                        # A shortfall can never be larger than the target, so
                        # more than that many fallback candidates cannot help.
                        # Holding them anyway would spend the enrichment calls —
                        # dedupe, category, metadata and summary — on stories the run
                        # has no way to use.
                        held = len(new_articles) - strong_held()
                        if held >= MIN_NEW_ARTICLES and not fills_a_gap:
                            print(f"    ✗ Scored {score}/10 — fallback band, and the run "
                                  f"already holds {held} it may not need")
                            continue
                        print(f"    ✓ Scored {score}/10 (fallback band — only used to "
                              f"fill a shortfall)")

                    combined_articles = new_articles + existing_articles
                    if is_duplicate_topic(title, summary, combined_articles):
                        continue

                    print(f"    ✓ Unique topic!")

                    category = categorize_article(title, summary)
                    print(f"    ✓ Categorized as: {category}")

                    # Cap: no more than MAX_PER_CATEGORY stories in any one
                    # category. Counted within the candidate's own tier, not
                    # across everything held. Nine categories at two apiece is a
                    # ceiling of eighteen, and the run is holding candidates from
                    # both tiers — count them together and a handful of 6.6s can
                    # occupy the slots the run needs for the 7.5s it is still
                    # looking for, which is the whole thing the tiers exist to
                    # prevent. select_for_run applies the real cap to what is
                    # actually published.
                    preferred = editorial_filter.is_preferred(filter_config, score)
                    tier_peers = sum(
                        1 for a in new_articles
                        if a['category'] == category
                        and editorial_filter.is_preferred(
                            filter_config, a['positivity_score']) == preferred)
                    if tier_peers >= MAX_PER_CATEGORY:
                        print(f"    ✗ Already have {MAX_PER_CATEGORY} '{category}' stories "
                              f"in this tier")
                        continue

                    image_url = get_article_image(entry, used_images)

                    first_paragraph = extract_first_paragraph(url)
                    content = strip_html(first_paragraph or summary[:500])

                    metadata = enrich_article_metadata(title, summary, content)
                    print(f"    ✓ Metadata: style={metadata['writing_style']}, "
                          f"complexity={metadata['complexity']}, topics={metadata['topics']}")

                    region = article_region(metadata['region'], source_name, continents)
                    print(f"    ✓ Region: {region or 'unknown'}"
                          + ("" if metadata['region'] else " (source's continent)"))

                    # Let in only to fill a coverage gap on the source's continent?
                    # Then the story's own region has to fill one too.
                    only_for_gap = (usable_strong() >= MIN_NEW_ARTICLES or (
                        not preferred
                        and len(new_articles) - strong_held() >= MIN_NEW_ARTICLES))
                    if only_for_gap and (region is None or region in covered_now):
                        print(f"    ✗ Covers {region or 'no known region'}, which the run "
                              f"already has")
                        continue

                    # No image of its own, or the only ones on offer were broken:
                    # fall back to the closest-matching royalty-free photo.
                    if not image_url:
                        image_url = get_fallback_image(
                            title, summary, category, metadata, used_fallbacks_today)
                        if not image_url:
                            # Nothing of its own, and no library photo that could
                            # be fetched. Publishing here would put a story on the
                            # site with a blank or broken picture.
                            print(f"    ✗ No working image found — skipping")
                            continue
                        used_fallbacks_today.add(image_url)
                        print(f"    ✓ Default image: {image_url.rsplit('/', 1)[-1]}")

                    used_images.add(image_url)

                    display_summary = summary[:300] if summary else content[:300]
                    if summary_was_markup and first_paragraph:
                        # Some sources (e.g. ScienceAlert, and the WordPress feeds)
                        # put raw HTML in their RSS summary. Stripped, an <img> tag
                        # leaves nothing worth reading, so the article's own first
                        # paragraph stands in — and the separate content field, now
                        # a copy of it, is dropped.
                        print(f"    ✓ Summary was HTML, using first paragraph instead")
                        display_summary = content[:300]
                        content = ''

                    # Rally's own words about the story. Written last, so it sees
                    # the same text the article page will show.
                    rally_summary = generate_rally_summary(
                        title, display_summary, content, source_name)
                    if rally_summary:
                        print(f"    ✓ Rally summary: {rally_summary[:70]}…")

                    article = {
                        'title': title,
                        'source': source_name,
                        'url': url,
                        'content': content,
                        'summary': display_summary,
                        # The only prose on a scraped row that is Rally's own.
                        # Empty when the model was unavailable; the page falls
                        # back to the publisher's summary.
                        'rally_summary': rally_summary,
                        'image_url': image_url,
                        'timestamp': datetime.now().isoformat() + 'Z',
                        'category': category,
                        'writing_style': metadata['writing_style'],
                        'complexity': metadata['complexity'],
                        'topics': metadata['topics'],
                        'countries': metadata['countries'],
                        'people': metadata['people'],
                        # The region the story covers (or, failing that, its
                        # source's continent). Drives the coverage check.
                        'region': region,
                        # Internal only: the average of the filter's scoring
                        # questions, stored for the dashboard and never served to
                        # readers by any public endpoint.
                        'positivity_score': score,
                    }

                    new_articles.append(article)
                    print(f"    ✓ Added ({usable_strong()}/{MIN_NEW_ARTICLES} at "
                          f"{filter_config['strong_score']}+, "
                          f"{len(new_articles)} held in total)")

                    time.sleep(2)

            except Exception as e:
                print(f"  ✗ Error scraping {source_name}: {str(e)}")
                continue

        pass_num += 1

        # No new URLs found anywhere — all feeds exhausted at this depth
        if new_candidates_this_pass == 0:
            print(f"\nNo new entries found in pass {pass_num}. Feeds exhausted.")
            break

    score_cache.save(scores_seen)

    # The run-level half of the filter. Everything above only decided which
    # stories QUALIFY; this decides which of them the run publishes — all of the
    # strong ones, plus as much of the fallback band as it takes to reach the
    # target, and no more. It waits until the run is over because how far down
    # the run has to reach depends on how many strong ones it found.
    qualified_count = len(new_articles)
    new_articles, unused = editorial_filter.select_for_run(
        filter_config, new_articles, MIN_NEW_ARTICLES,
        category_key='category', per_category=MAX_PER_CATEGORY)
    new_articles, unused = editorial_filter.limit_paywalled(
        new_articles, unused, is_paywalled, MIN_NEW_ARTICLES,
        category_key='category', per_category=MAX_PER_CATEGORY)
    paid_published = sum(1 for a in new_articles if is_paywalled(a))
    print(f"\nPublishing {len(new_articles)}: {len(new_articles) - paid_published} free to read, "
          f"{paid_published} paywalled")

    report_run_shortfall(new_articles, rejected_scores, cutoff, required_continents,
                         continents, filter_config, unused)

    # Tell Studio what this run did — above all when it did nothing. A run that
    # publishes nothing is invisible from outside: the site simply has no new
    # stories, exactly as if the Action had never fired. Best-effort, and after
    # the summary, so a reporting failure can never cost us the run itself.
    report_run_to_api({
        'ran_at': datetime.now().isoformat() + 'Z',
        'published': len(new_articles),
        'scored': scored_count,
        'qualified': qualified_count,
        'best_score': best_score,
        'version_id': filter_config.get('version_id'),
        'version_name': filter_config.get('version_name'),
        'min_score': filter_config['min_score'],
        'strong_score': filter_config['strong_score'],
    })

    # Save new articles to database via API (best-effort)
    if api_available and new_articles:
        saved = api_post(new_articles)
        print(f"\nSaved {saved} new articles to database")

    # Joyscroll's games: a trivia question, a Joyword answer and a crossword for
    # every story, this run's and any recent one still missing a piece (see
    # joyscroll_games.py). After the save, because they are tied to the stored
    # story; and walled off, because nothing about a game may cost the run its
    # articles, its balance entry or its rallying cry.
    if api_available:
        try:
            joyscroll_games.run()
        except Exception as e:
            print(f"\n✗ Joyscroll games failed ({type(e).__name__}): {e}")

    run_timestamp = datetime.now().isoformat() + 'Z'
    run_date = datetime.now().strftime('%Y-%m-%d')

    print("\nGenerating balance entry...")
    balance_result = generate_balance(rejected_articles)
    if balance_result:
        entry = {
            'date': run_date,
            'timestamp': run_timestamp,
            'content': balance_result,
        }
        if api_available:
            ok = api_post_entry(BALANCE_API_URL, entry)
            print("✓ balance saved to database" if ok else "✗ balance database write failed")
    else:
        print("✗ balance skipped (no rejected articles or AI failure)")

    print("\nGenerating rallying cry entry...")
    rallying_result = generate_rallying_cry(new_articles)
    if rallying_result:
        # Same pattern: clean JSON in content so stories survive the PHP backend.
        entry = {
            'date': run_date,
            'timestamp': run_timestamp,
            'content': json.dumps({'content': rallying_result['content'], 'stories': rallying_result['stories']}),
        }
        if api_available:
            ok = api_post_entry(RALLYING_API_URL, entry)
            print("✓ rallying cry saved to database" if ok else "✗ rallying cry database write failed")
        generate_rallying_cry_rss({'date': run_date, 'timestamp': run_timestamp, 'content': rallying_result['content']})
    else:
        print("✗ rallying cry skipped (no approved articles or AI failure)")

    print("\n" + "═" * 60)
    print(f"COMPLETE: {len(new_articles)} new articles added")
    print("═" * 60)

def repair_broken_images(dry_run=False):
    """Re-check the featured image of every stored article and fix the dead ones.

    Existing stories were approved before image URLs were verified, so some of
    them (Rappler in particular) point at photos that no longer resolve. Each
    broken one is swapped for the closest-matching default photo.
    """
    print("═" * 60)
    print("REPAIRING BROKEN FEATURED IMAGES")
    print("═" * 60)

    library = image_library.load_library() or image_library.refresh_library()
    if not library:
        print("Default image library is empty — nothing to repair with.")
        print("Run: python image_library.py --refresh")
        return 0

    api_available = bool(NEWS_API_URL and NEWS_API_KEY)
    articles = api_get({'limit': 500}) if api_available else None

    if articles is None:
        api_available = False
        try:
            with open('news.json', 'r') as f:
                articles = json.load(f)
            print(f"Checking {len(articles)} articles from news.json")
        except (OSError, ValueError):
            print("No articles available to check.")
            return 0
    else:
        print(f"Checking {len(articles)} articles from the database")

    # A default photo may repeat across days but not twice on the same day, so
    # each article is matched against the photos already taken on its own day.
    fallback_by_day = fallback_images_by_day(articles)

    updates = []
    for article in articles:
        current = article.get('image_url')
        if current and image_library.is_reachable(current):
            continue

        day = article_day(article.get('timestamp'))
        used_that_day = fallback_by_day.setdefault(day, set())
        used_that_day.discard(current)   # the broken one frees its slot

        replacement = image_library.pick_image(
            title=article.get('title', ''),
            summary=article.get('summary', '') or article.get('content', ''),
            topics=article.get('topics') or [],
            category=article.get('category', ''),
            countries=article.get('countries') or [],
            used_images=used_that_day,
            library=library,
            verify=image_library.is_reachable,
        )
        if not replacement:
            continue

        used_that_day.add(replacement)
        article['image_url'] = replacement
        updates.append({'url': article.get('url', ''), 'image_url': replacement})
        print(f"  ✗ {article.get('title', '')[:55]}")
        print(f"    → {replacement.rsplit('/', 1)[-1]}")

    if not updates:
        print("\nAll featured images resolve. Nothing to repair.")
        return 0

    if dry_run:
        print(f"\nDry run: {len(updates)} images would be replaced.")
        return len(updates)

    if api_available:
        updated = api_patch(updates)
        print(f"\nRepaired {updated} of {len(updates)} images in the database")
        return updated

    with open('news.json', 'w') as f:
        json.dump(articles, f, indent=2, ensure_ascii=False)
    print(f"\nRepaired {len(updates)} images in news.json")
    return len(updates)


def repair_article_text(dry_run=False):
    """Strip leftover HTML out of the title, summary and content of stored rows.

    Rows written before the scraper cleaned feed text still carry it — WordPress
    feeds in particular stored the whole `<img srcset=...>` tag as the summary.
    The site strips markup as it renders a card, so it hides there, but the RSS
    feed, the crawlable category pages and the social/meta tags all print what
    the database actually holds.

    Rally Originals are left alone: their HTML is written in Studio, sanitised
    there, and rendered as markup on purpose.
    """
    print("═" * 60)
    print("REPAIRING HTML IN STORED ARTICLE TEXT")
    print("═" * 60)

    api_available = bool(NEWS_API_URL and NEWS_API_KEY)
    articles = api_get({'limit': 500}) if api_available else None

    if articles is None:
        api_available = False
        try:
            with open('news.json', 'r') as f:
                articles = json.load(f)
            print(f"Checking {len(articles)} articles from news.json")
        except (OSError, ValueError):
            print("No articles available to check.")
            return 0
    else:
        print(f"Checking {len(articles)} articles from the database")

    updates = []
    for article in articles:
        if str(article.get('rally_originals') or '0') in ('1', 'true', 'True'):
            continue

        fields = {}
        for field in ('title', 'summary', 'content'):
            current = article.get(field) or ''
            if not contains_html(current):
                continue
            cleaned = strip_html(current)
            if cleaned != current:
                fields[field] = cleaned

        if not fields:
            continue

        article.update(fields)
        updates.append({'url': article.get('url', ''), **fields})
        print(f"  ✗ {article.get('title', '')[:55]}")
        print(f"    → {', '.join(sorted(fields))}")

    if not updates:
        print("\nNo stored article text contains HTML. Nothing to repair.")
        return 0

    if dry_run:
        print(f"\nDry run: {len(updates)} articles would be cleaned.")
        return len(updates)

    if api_available:
        updated = api_patch(updates)
        print(f"\nCleaned {updated} of {len(updates)} articles in the database")
        return updated

    with open('news.json', 'w') as f:
        json.dump(articles, f, indent=2, ensure_ascii=False)
    print(f"\nCleaned {len(updates)} articles in news.json")
    return len(updates)


if __name__ == '__main__':
    args = sys.argv[1:]
    if '--repair-images' in args:
        repair_broken_images(dry_run='--dry-run' in args)
    elif '--repair-text' in args:
        repair_article_text(dry_run='--dry-run' in args)
    else:
        scrape_news()
