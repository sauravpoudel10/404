"""Science carousels: one discovery or invention, explained in five slides.

Slide 1 is the only picture: a generated photograph with the title set large
over it. Slides 2-5 are plain paper pages, one idea each in very large type
with the key phrase marked in green, so they read at phone size and cost
nothing to draw. No powered-by credit appears on these.

The story comes from full-text science feeds. A first call ranks headlines, a
second writes from the whole article, and every figure on the slides has to
be in that article or the story is dropped for the next one.
"""

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from itertools import zip_longest
from xml.sax.saxutils import escape

import requests
from anthropic import Anthropic

from . import cards, carousel, config, feeds, trends, venture

PREFIX = "science-"

# Outlets whose feeds carry the article itself, not a one-line teaser.
SOURCES = {
    "MIT News": "https://news.mit.edu/rss/research",
    "IEEE Spectrum": "https://spectrum.ieee.org/feeds/feed.rss",
    "MIT Technology Review": "https://www.technologyreview.com/feed/",
    "Singularity Hub": "https://singularityhub.com/feed/",
    "Live Science": "https://www.livescience.com/feeds/all",
    "Space.com": "https://www.space.com/feeds/all",
    "NASA": "https://www.nasa.gov/news-release/feed/",
    "Ars Technica": "https://feeds.arstechnica.com/arstechnica/science",
    "Interesting Engineering": "https://interestingengineering.com/feed",
}
MAX_AGE_DAYS = 7
MIN_CHARS = 1500
MAX_PER_SOURCE = 8
ARTICLE_CHARS = 12000
SHORTLIST = 5
# Not discoveries: shopping, sky-watching guides, quizzes, columns.
SKIP_RE = re.compile(
    r"\b(deals?|sale|best|review|gift|buy|discount|quiz|crossword|podcast|"
    r"opinion|photo of the day|tonight|how to (watch|see|buy)|horoscope|"
    r"newsletter|the download|live updates?|video friday)\b", re.I)

PICK_SYSTEM = f"""You choose stories for "404 Media", an Instagram page. Beat: \
science, technology and innovation that push human knowledge and ability \
forward. A discovery, an invention, an experiment that worked, a machine that \
does something new: in AI, the brain, medicine, physics, maths, space, \
energy, computing, robotics, materials or biology.

From the numbered headlines, return the {SHORTLIST} best, best first. Prefer a \
specific new result that makes someone say "wait, we can do that now?" and \
that can be explained to a curious teenager. Skip politics, budgets, company \
business news, opinion, predictions, lists, history features, celebrity, war \
and weapons, and anything that repeats a story in the ALREADY COVERED list."""

WRITE_SYSTEM = """You explain ONE piece of science or technology news in five \
Instagram slides, for people with no science background.

Use ONLY facts and figures in the article you are given. Never add numbers, \
names or claims from memory. Keep the article's caution: if the result is in \
mice, in a lab, a simulation, a small trial, not yet peer reviewed or years \
away, say so plainly on slide 5 or earlier. Never say "cure" or \
"breakthrough", and never give medical advice.

Write like a smart friend talking: short sentences, everyday words, active \
verbs. Explain any technical term the first time or leave it out. No hype, no \
rhetorical questions, no em dashes, no emoji, no hashtags.

Fields:
- usable: false if the article is not really about a specific new discovery, \
invention or technical advance, otherwise true.
- topic: the field in 1-2 words: "Neuroscience", "Space", "AI", "Medicine".
- title: the cover line, 35-65 characters, plain and concrete, sentence case, \
no full stop. Say the surprising thing itself.
- title_highlight: the 1-3 words of the title that carry the surprise, copied \
exactly from it. Never the whole title.
- pages: exactly 4, in this order: what is new; how it works; the detail that \
makes it remarkable; why it matters and what comes next.
  Each has `heading`, 2-4 words specific to this story, never a label such as \
"What is new" or "How it works", no full stop; `text`, 80-135 characters in \
one or two short sentences; and `highlight`, the 2-5 words of the text that \
matter most, copied exactly from it. One idea per page. The text is set huge, \
so cut every word that is not needed. Leave out species names, chemical names \
and jargon a teenager would not know; say what the thing does instead. Never \
fall back on filler such as "scientists are excited".
- image_prompt: ONE striking, realistic photograph for the cover showing the \
story's real subject in a single clear scene, with a strong colour and the \
main subject in the upper half. Describe only what is seen. No people, faces, \
hands, text, letters, numbers, logos, screens or charts.
- caption: 3-4 plain sentences: what was found or built, who did it and where, \
how it works, what it could change.
- tags: 3 one- or two-word subjects for hashtags, no # sign."""

_STR = {"type": "string"}


def _object(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props),
            "additionalProperties": False}


PICK_SCHEMA = _object({"articles": {"type": "array", "items": {"type": "integer"}}})
WRITE_SCHEMA = _object({
    "usable": {"type": "boolean"}, "topic": _STR, "title": _STR,
    "title_highlight": _STR,
    "pages": {"type": "array", "items": _object(
        {"heading": _STR, "text": _STR, "highlight": _STR})},
    "image_prompt": _STR, "caption": _STR,
    "tags": {"type": "array", "items": _STR},
})


def is_science_id(story_id: str) -> bool:
    return story_id.startswith(PREFIX)


# --- finding the story ---------------------------------------------------------
def story_id(title: str) -> str:
    """Built from the article's own title, so the same article cannot run twice."""
    return PREFIX + venture.slug(title)[:80].strip("-")


def _covered(title: str, seen: list[str]) -> bool:
    if story_id(title) in seen:
        return True
    words = feeds._keywords(title)
    # Three subject words in common: another outlet's write-up of the same news.
    return any(len(words & feeds._keywords(s.replace("-", " "))) >= 3 for s in seen)


def fetch_articles() -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    by_source = []
    for outlet, url in SOURCES.items():
        try:
            resp = requests.get(url, headers=feeds.UA, timeout=25)
            resp.raise_for_status()
            items = ET.fromstring(resp.content).findall(".//item")
        except Exception as e:
            print(f"  feed {outlet} unavailable ({type(e).__name__})")
            continue
        found = []
        for item in items:
            title = feeds._clean(item.findtext("title"))
            text = venture._plain(item.findtext(venture.CONTENT)
                                  or item.findtext("description") or "")
            when = feeds._published(item)
            if not when or when < cutoff or len(text) < MIN_CHARS or SKIP_RE.search(title):
                continue
            found.append({"outlet": outlet, "title": title, "text": text, "when": when})
        found.sort(key=lambda a: a["when"], reverse=True)
        by_source.append(found)
    return [a for row in zip_longest(*by_source) for a in row if a]


def _ask(client, system: str, schema: dict, prompt: str) -> dict:
    resp = client.messages.create(
        model=config.COPY_MODEL, max_tokens=6000, system=system,
        output_config=({"format": {"type": "json_schema", "schema": schema}}
                       | ({} if trends._rejects_effort() else {"effort": "low"})),
        messages=[{"role": "user", "content": prompt}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("Claude declined to write this carousel.")
    text = "".join(b.text for b in resp.content if b.type == "text")
    return json.loads(text[text.find("{"):text.rfind("}") + 1])


def _runs(text: str, highlight: str, most: int) -> list[tuple[str, str]]:
    """`text` as coloured runs. A highlight that is not in the text, or is
    most of it, is dropped: marking everything marks nothing."""
    at = text.lower().find(highlight.lower().strip()) if highlight.strip() else -1
    mark = highlight.strip()
    if at < 0 or len(mark.split()) > most or len(mark) > 0.6 * len(text):
        return [(text, "white")]
    end = at + len(mark)
    return [(t, colour) for t, colour in ((text[:at], "white"), (text[at:end], "green"),
                                          (text[end:], "white")) if t]


def _problem(c: dict, source: str) -> str:
    if not c["usable"]:
        return "not a discovery"
    if len(c["pages"]) != 4:
        return f"{len(c['pages'])} pages"
    title = c["title"]
    bodies = [p["text"] for p in c["pages"]]
    if not 15 <= len(title) <= 80:
        return f"title is {len(title)} characters, 65 at most"
    if any(not 40 <= len(b) <= 160 for b in bodies):
        return f"page texts are {[len(b) for b in bodies]} characters, 135 at most"
    bad = venture.unsourced("\n".join(
        [title, c["caption"]] + bodies + [p["heading"] for p in c["pages"]]), source)
    return f"unsourced figures {bad}" if bad else ""


def find_story(exclude_ids: list[str]) -> dict:
    """Carousel content, or raise if nothing sourced comes back."""
    found = fetch_articles()
    pool = [a for a in found if not _covered(a["title"], exclude_ids)]
    pool = [a for i, a in enumerate(pool)
            if sum(b["outlet"] == a["outlet"] for b in pool[:i]) < MAX_PER_SOURCE]
    print(f"  {len(found)} science articles, {len(pool)} in the running")
    if not pool:
        raise RuntimeError("No new science articles.")

    client = Anthropic(api_key=config.ANTHROPIC_API_KEY())
    covered = "\n".join(s for s in exclude_ids if is_science_id(s)) or "(none)"
    listing = "\n".join(f"{i}. [{a['outlet']}] {a['title']} -- {a['text'][:220]}"
                        for i, a in enumerate(pool, 1))
    picks = _ask(client, PICK_SYSTEM, PICK_SCHEMA,
                 f"{listing}\n\nALREADY COVERED:\n{covered}")["articles"]

    for n in list(dict.fromkeys(picks))[:SHORTLIST]:
        if not 1 <= n <= len(pool):
            continue
        article = pool[n - 1]
        source = f"{article['title']}\n{article['text']}"
        prompt = source[:ARTICLE_CHARS]
        c = _ask(client, WRITE_SYSTEM, WRITE_SCHEMA, prompt)
        why = _problem(c, source)
        if why and c["usable"]:            # a good story badly cut: one more go
            print(f"  rewriting ({why})")
            c = _ask(client, WRITE_SYSTEM, WRITE_SCHEMA,
                     f"{prompt}\n\nYour last draft was rejected: {why}. Fix that.")
            why = _problem(c, source)
        if why:
            print(f"  rejected {article['title'][:60]!r} ({why})")
            continue
        c["story_id"] = story_id(article["title"])
        c["headline"] = c["title"]
        c["headline_source"] = f"{article['outlet']}: {article['title']}"
        c["source"] = article["outlet"]
        c["caption"] = (f"{c['caption'].strip()}\n\nSource: {article['outlet']}\n"
                        "Cover image: AI illustration")
        tags = [re.sub(r"[^A-Za-z0-9]", "", "".join(w[:1].upper() + w[1:] for w in t.split()))
                for t in ["Science", *c["tags"][:3], "404Media"]]
        c["hashtags"] = " ".join(dict.fromkeys(
            f"#{t}" for t in tags if re.search(r"[A-Za-z]", t)))
        return c
    raise RuntimeError("No science story with fully sourced facts.")


# --- drawing it ----------------------------------------------------------------
W, H, M = carousel.W, carousel.H, 76
PAPER, INK, MARK = "#F4F3EE", "#0B0D0C", "#B4EE7C"
SBOLD, STEXT = carousel.SBOLD, carousel.STEXT
SCENE_RULES = (" Vertical 4:5 photograph, realistic, rich colour, strong light, "
               "calm dark area across the lower third. No people, no faces, no "
               "hands, no text, no letters, no numbers, no logos, no screens.")


def _arrow(x: float, y: float, colour: str, size: float = 54) -> str:
    """Points right; `x` is its tip, so it hugs the right margin."""
    h = size * 0.34
    return (f'<path d="M{x - size:.0f} {y:.0f}H{x:.0f}M{x - h:.0f} {y - h:.0f}'
            f'L{x:.0f} {y:.0f}L{x - h:.0f} {y + h:.0f}" fill="none" '
            f'stroke="{colour}" stroke-width="7" stroke-linecap="round" '
            f'stroke-linejoin="round"/>')


def _cover(c: dict, scene: str | None) -> str:
    words = carousel._runs_to_words(_runs(c["title"], c["title_highlight"], 4))
    size, lines = carousel._fit(words, "slidebold", 118, 76, W - 2 * M, 4)
    step = size * 1.04
    last = 1172
    first = last - step * (len(lines) - 1)
    chip_y = first - size * 0.8 - 92
    topic = c["topic"].upper()
    chip_w = carousel._w(topic, "slidebold", 34) + 2 * len(topic) + 52

    body = carousel._scene({"scene": scene})
    fade = max(0, chip_y - 300)
    body += f'<rect y="{fade:.0f}" width="{W}" height="{H - fade:.0f}" fill="url(#fade)"/>'
    body += carousel._tile_404(M, 70, 96)
    body += (f'<rect x="{M}" y="{chip_y:.0f}" width="{chip_w:.0f}" height="62" '
             f'rx="31" fill="{MARK}"/><text x="{M + 26}" y="{chip_y + 43:.0f}" '
             f'font-family="{SBOLD}" font-size="34" letter-spacing="2" '
             f'fill="{INK}">{escape(topic)}</text>')
    for i, line in enumerate(lines):
        body += carousel._line_svg(line, M, first + i * step, size, SBOLD,
                                   {"green": MARK, "white": "#FFFFFF"})
    body += (f'<text x="{M}" y="1272" font-family="{STEXT}" font-size="38" '
             f'fill="#FFFFFF">Swipe to understand it</text>')
    body += _arrow(W - M, 1260, "#FFFFFF", 72)
    return carousel._svg(body, carousel.PLAIN + (
        '<linearGradient id="fade" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#000" stop-opacity="0"/>'
        '<stop offset="38%" stop-color="#000" stop-opacity="0.62"/>'
        '<stop offset="100%" stop-color="#000" stop-opacity="0.94"/></linearGradient>'))


def _marker(line, x: float, y: float, size: float) -> str:
    """The green highlighter stroke behind a line's marked words."""
    out, at, start = "", x, None
    space = carousel._w(" ", "slidebold", size)
    end = x
    for i, word in enumerate(line):
        at += space if i else 0
        for text, colour in word:
            width = carousel._w(text, "slidebold", size)
            if colour == "green":
                start = at if start is None else start
                end = at + width
            elif start is not None:
                out += _stroke(start, end, y, size)
                start = None
            at += width
    return out + (_stroke(start, end, y, size) if start is not None else "")


def _stroke(x1: float, x2: float, y: float, size: float) -> str:
    return (f'<rect x="{x1 - 8:.0f}" y="{y - size * 0.83:.0f}" '
            f'width="{x2 - x1 + 16:.0f}" height="{size * 1.08:.0f}" rx="8" '
            f'fill="{MARK}"/>')


def _page(c: dict, n: int, total: int) -> str:
    page = c["pages"][n - 2]
    body = f'<rect width="{W}" height="{H}" fill="{PAPER}"/>'
    body += (f'<text x="{M}" y="122" font-family="{SBOLD}" font-size="58" '
             f'letter-spacing="-2" fill="{INK}">404</text>'
             f'<text x="{W - M}" y="118" text-anchor="end" font-family="{STEXT}" '
             f'font-size="38" fill="{INK}">{n}/{total}</text>'
             f'<rect x="{M}" y="160" width="{W - 2 * M}" height="4" fill="{INK}"/>')

    h_size, h_lines = carousel._fit(carousel._words(page["heading"], "ink"),
                                    "slidebold", 60, 46, W - 2 * M, 2)
    y = 262
    for i, line in enumerate(h_lines):
        body += carousel._line_svg(line, M, y + i * h_size * 1.1, h_size, SBOLD,
                                   {"ink": "#5B625D"})
    top = y + (len(h_lines) - 1) * h_size * 1.1 + 60

    # As large as the page holds, which is the point of these slides.
    words = carousel._runs_to_words(_runs(page["text"], page["highlight"], 7))
    bottom, size = 1190, 112
    while True:
        lines = carousel._wrap_runs(words, "slidebold", size, W - 2 * M)
        if size <= 50 or len(lines) * size * 1.2 <= bottom - top:
            break
        size -= 2
    for i, line in enumerate(lines):
        base = top + size + i * size * 1.2
        body += _marker(line, M, base, size)
        body += carousel._line_svg(line, M, base, size, SBOLD,
                                   {"green": INK, "white": INK})
    if n < total:
        body += _arrow(W - M, 1262, INK, 72)
    else:
        body += (f'<text x="{M}" y="1272" font-family="{STEXT}" font-size="34" '
                 f'fill="#5B625D">Source: {escape(c["source"])}</text>'
                 f'<text x="{W - M}" y="1272" text-anchor="end" font-family="{STEXT}" '
                 f'font-size="34" fill="#5B625D">@404notfoundmedi</text>')
    return carousel._svg(body)


def render(content: dict, use_batch: bool = True, image=None) -> list[bytes]:
    """Five JPEGs, cover first. Generates exactly one image, for the cover."""
    cards.automate.ensure_fonts()
    if image is None:
        image = cards.automate.generate_backgrounds(
            [content["image_prompt"] + SCENE_RULES],
            use_batch=use_batch, aspect="4:5")[0]
    scene = carousel._opaque(carousel._open(image))
    total = len(content["pages"]) + 1
    svgs = [_cover(content, carousel._jpg_uri(scene) if scene else None)]
    svgs += [_page(content, n, total) for n in range(2, total + 1)]
    return [carousel._jpeg(s) for s in svgs]
