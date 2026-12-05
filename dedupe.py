"""The duplicate-topic check, as one model call instead of up to twenty.

The scraper used to compare a new story with each of the 20 most recent
articles in turn, one call per pair, stopping at the first match. A story that
was not a duplicate (most of them) cost 20 calls. Now the model sees all of
them at once, numbered, and names the one that covers the same story, or NONE.

The rules and examples are the ones the pairwise prompt used.
"""

import re

RECENT = 20   # how many of the newest articles a story is checked against


def build_prompt(new_title, new_summary, recent_articles):
    lines = []
    for i, article in enumerate(recent_articles[:RECENT], 1):
        summary = (article.get('summary') or article.get('content') or '')[:300]
        lines.append(f"{i}. {article.get('title', '')}\n   {summary}")
    listing = '\n'.join(lines)
    return f"""Is the NEW article about the SAME topic/event/story as any of the RECENT articles?

NEW article:
Title: {new_title}
Summary: {new_summary}

RECENT articles:
{listing}

Rules:
- SAME if they're about the same specific event, announcement, or story
- SAME if one is a follow-up to the other
- NOT the same if they're just in the same general category
- NOT the same if they're about different aspects of a broader topic

Examples of SAME topic:
- "Nvidia invests $40B in AI" vs "Nvidia embraces AI investor role" → SAME (same investment)
- "Hungary elects new PM" vs "Peter Magyar sworn in as PM" → SAME (same event)

Examples of DIFFERENT topics:
- "NASA Mars rover" vs "SpaceX launches satellite" → different space stories
- "NYC rent freeze" vs "LA housing policy" → different cities

Answer ONLY with the number of the matching RECENT article, or NONE."""


def parse_reply(reply, count):
    """The 1-based index of the matching article, or None for no match.

    Anything that isn't clearly a number in range counts as no match, which is
    what a failed call meant under the pairwise check too.
    """
    if not reply:
        return None
    text = str(reply).strip()
    if re.match(r'^\W*none\b', text, re.I):
        return None
    m = re.search(r'\d+', text)
    if not m:
        return None
    n = int(m.group())
    return n if 1 <= n <= count else None
