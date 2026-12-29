"""Pick a funding round and write a 3-slide carousel about it.

The venture slots (see feeds.ROTATION) post a carousel in the funding-
announcement format: a collage cover ("Auterion raises $150M at a $1.75B
valuation"), a slide on what the company does, and the amount set huge.
carousel.py draws it; this module finds the story and writes the copy.

It reads outlets that publish the FULL article in their feed. A headline is
not enough here: founders, investors, round, valuation and HQ are only in the
body, and a model asked for them without the body makes them up. Every name
and figure that comes back is checked against the article: an unsourced
figure rejects the story, an unsourced name is left off the slide.
"""

import html
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import requests
from anthropic import Anthropic

from . import config, feeds, trends

# Full-text feeds only. Each carries the company's own website as a link,
# which is where its logo comes from.
FUNDING_FEEDS = {
    "alleywatch": "https://www.alleywatch.com/feed/",
    "thesaasnews": "https://thesaasnews.com/feed",
    "eu-startups": "https://www.eu-startups.com/feed/",
    "tech.eu": "https://tech.eu/feed/",
    "pulse2": "https://pulse2.com/feed/",
    "arcticstartup": "https://arcticstartup.com/feed/",
}
MAX_AGE_DAYS = 7
MAX_ARTICLES = 14
ARTICLE_CHARS = 2600
RAISE_RE = re.compile(r"\b(raises?|raised|secures?|lands?|closes?|bags?|nabs?|"
                      r"funding|series [a-h]|seed)\b", re.I)
MONEY_RE = re.compile(r"[$€£]\s?\d")
# A roundup has twenty companies in it and is about none of them.
ROUNDUP_RE = re.compile(r"\b(weekly|week|month|roundup|report|top \d+|biggest|"
                        r"largest|\d+ startups|deals|sponsored|acquires?|acquisition)\b", re.I)
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"

SYSTEM = """You write a short Instagram carousel for "404 Media" about ONE \
startup funding round, chosen from the articles you are given.

PICKING. Choose the round a curious reader would care about most: a company \
doing something easy to picture, a big amount, a valuation, a name people \
know. The raise itself must be the news: skip an article about something else \
(an acquisition, a launch, a profile) that mentions an earlier round. Skip \
grants, loans, fund launches and roundups. `article` is the number \
of the article you chose; every fact must come from THAT article.

Use ONLY facts, names and figures written in that article. If it does not \
say who founded the company, who invested, the valuation or the city, return \
an empty string or empty list for that field. Never guess. Never give \
investment advice.

Fields:
- company: the name as the article writes it.
- amount: the money raised in this round, as written: "$150 million", "€4.5M".
- valuation: as written, or "".
- round: "Series C", "Seed", "Growth round", or "".
- founders: full names of the founders. Empty if not stated.
- investors: firm names, lead investor first, at most 8. Use the short name \
the firm is known by, as it appears in the article: "Goldman Sachs", not \
"Growth Equity at Goldman Sachs Alternatives".
- investor_domains: for each investor, in the same order, its website domain \
("sequoiacap.com"). Give your best guess; each one is checked against the \
site itself before use. "" only if you have no idea.
- hq: "City, State" or "City, Country", or "".
- tagline: what the company does, one plain sentence of 60-105 characters, \
starting with a verb: "Develops software and flight computers that \
coordinate autonomous military drones and drone swarms."
- eyebrow: the company's idea in 5-8 words: "One software platform for \
autonomous drone swarms".
- para1: what the company makes, 90-150 characters, as runs of text. color \
"green" marks the key phrase (roughly the second half), "white" the rest. \
Include spaces at the edges of runs where a space belongs.
- para2: the problem it solves or why it matters, same rules, 90-160 \
characters. Must not repeat para1.
- background_prompt: a dramatic, colourful, real-looking photograph of the \
company's WORLD with a lot of sky or open space: a desert at sunset, a city \
skyline, a wheat field, a data hall. One strong colour mood (orange, teal, \
violet, gold). ABSOLUTELY no people, text, letters, numbers, logos or screens.
- object_prompt: ONE physical object that stands for what the company makes: \
a drone, a robot arm, a server rack, a delivery van, a credit card, a \
microscope. Name the object and its look only, never a surface, room or \
background. For software, choose the \
real-world thing the software is about. No people, no hands, no text, no logos.
- caption: 2-3 plain sentences: who the company is and where it is based, \
what it raised, who led, what the money is for. No hashtags, links or emoji."""

_RUNS = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {"text": {"type": "string"},
                       "color": {"type": "string", "enum": ["white", "green"]}},
        "required": ["text", "color"],
        "additionalProperties": False,
    },
}
_STR = {"type": "string"}
_LIST = {"type": "array", "items": {"type": "string"}}
_PROPS = {
    "article": {"type": "integer"}, "company": _STR, "amount": _STR,
    "valuation": _STR, "round": _STR, "founders": _LIST, "investors": _LIST,
    "investor_domains": _LIST, "hq": _STR, "tagline": _STR, "eyebrow": _STR,
    "para1": _RUNS, "para2": _RUNS, "background_prompt": _STR,
    "object_prompt": _STR, "caption": _STR,
}
SCHEMA = {"type": "object", "properties": _PROPS, "required": list(_PROPS),
          "additionalProperties": False}

# --- figures, compared by value ----------------------------------------------
NUM_RE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(trillion|billion|million|thousand|tn|bn|mn|"
    r"[tbmk])?(?![a-z])", re.I)
SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6,
         "b": 1e9, "bn": 1e9, "billion": 1e9, "t": 1e12, "tn": 1e12,
         "trillion": 1e12}


def values(text: str) -> list[float]:
    """Every figure in `text`, scaled: "$15 million" and "$15,000,000" agree."""
    out = []
    for raw, unit in NUM_RE.findall(text):
        try:
            v = float(raw.replace(",", ""))
        except ValueError:
            continue
        out.append(v * SCALE[unit.lower()] if unit else v)
    return out


def unsourced(claims: str, grounding: str) -> list[str]:
    """Figures in `claims` that match no figure in `grounding` (within 1%)."""
    have = values(grounding)
    bad = []
    for v in values(claims):
        if not any(abs(v - h) <= max(0.01 * abs(h), 1e-9) for h in have):
            bad.append(f"{v:g}")
    return bad


def _symbol(money: str) -> str:
    m = re.search(r"[$€£]", money)
    return m.group(0) if m else "$"


def money_short(money: str) -> str:
    """"$150 million" -> "$150M"."""
    v = values(money)[0]
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if v >= size:
            return f"{_symbol(money)}{v / size:.2f}".rstrip("0").rstrip(".") + unit
    return f"{_symbol(money)}{v:,.0f}"


def money_long(money: str) -> str:
    """"$150 million" -> "$150,000,000"."""
    return f"{_symbol(money)}{values(money)[0]:,.0f}"


# --- reading the articles ------------------------------------------------------
def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _plain(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style|figure)\b.*?</\1>", " ", markup)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", markup))).strip()


def fetch_articles() -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    out = []
    for name, url in FUNDING_FEEDS.items():
        try:
            resp = requests.get(url, headers=feeds.UA, timeout=25)
            resp.raise_for_status()
            items = ET.fromstring(resp.content).findall(".//item")
        except Exception as e:
            print(f"  feed {name} unavailable ({type(e).__name__})")
            continue
        for item in items:
            title = feeds._clean(item.findtext("title"))
            body = item.findtext(CONTENT) or item.findtext("description") or ""
            text = _plain(body)
            when = feeds._published(item)
            if (when and when < cutoff) or len(text) < 500:
                continue
            if not (RAISE_RE.search(title) and MONEY_RE.search(title)):
                continue
            if ROUNDUP_RE.search(title):
                continue
            out.append({
                "outlet": name, "title": title, "text": text,
                "links": re.findall(r'href="(https?://[^"]+)"', body),
                "published": when.isoformat() if when else "",
            })
    # Biggest round first: the model only sees the top of this list, and a $1B
    # Series H must not lose its place to ten newer seed rounds.
    out.sort(key=lambda a: max(values(a["title"]), default=0), reverse=True)
    return out


def _covered(article: dict, seen: list[str]) -> bool:
    """True if this company's round already ran, whichever outlet wrote it."""
    title = f"-{slug(article['title'])}-"
    # Not every title names the company ("American-Estonian startup secures
    # $6.7 million"); find_story checks the name itself once it is known.
    # One outlet's "Petrichor AI" is another's "Petrichor".
    names = [re.sub(r"-(ai|labs?|inc|io)$", "", sid[:-len("-funding")])
             for sid in seen if sid.endswith("-funding")]
    return any(f"-{name}-" in title for name in names)


def _same_company(company: str, seen: list[str]) -> bool:
    def key(name: str) -> str:
        return re.sub(r"-(ai|labs?|inc|io)$", "", name).replace("-", "")
    return key(slug(company)) in {key(sid[:-len("-funding")]) for sid in seen
                                  if sid.endswith("-funding")}


def _domain(url: str) -> str:
    host = urlparse(url).netloc.lower().split(":")[0]
    return host[4:] if host.startswith("www.") else host


def company_domain(company: str, article: dict) -> str:
    """The company's own site, from the article's links; "" if not there."""
    key = slug(company).replace("-", "")
    for link in article["links"]:
        host = _domain(link)
        name = host.split(".")[0].replace("-", "")
        if article["outlet"].replace("-", "").split(".")[0] in host.replace("-", ""):
            continue
        if len(key) >= 3 and len(name) >= 3 and (name.startswith(key) or key.startswith(name)):
            return host
    return ""


def _in(name: str, text: str) -> bool:
    return bool(name.strip()) and slug(name) in slug(text)


# --- the call -----------------------------------------------------------------
def _ask(client, articles: list[dict]) -> dict:
    listing = "\n\n".join(
        f"ARTICLE {i}: {a['title']}\n{a['text'][:ARTICLE_CHARS]}"
        for i, a in enumerate(articles, 1))
    resp = client.messages.create(
        model=config.COPY_MODEL,
        max_tokens=8000,
        system=SYSTEM,
        output_config=({"format": {"type": "json_schema", "schema": SCHEMA}}
                       | ({} if trends._rejects_effort() else {"effort": "low"})),
        messages=[{"role": "user", "content": listing}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("Claude declined to write this carousel.")
    text = "".join(b.text for b in resp.content if b.type == "text")
    return json.loads(text[text.find("{"):text.rfind("}") + 1])


def _caption(c: dict) -> str:
    blocks = [c["caption"].strip()]
    if c["founders"]:
        blocks.append("FOUNDERS: " + " & ".join(c["founders"]))
    if c["investors"]:
        blocks.append("INVESTORS: " + ", ".join(c["investors"]))
    deal = [f"ROUND: {c['round']}"] if c["round"] else []
    deal.append(f"AMOUNT: {money_long(c['amount'])}")
    if c["valuation"]:
        deal.append(f"VALUATION: {money_long(c['valuation'])}")
    blocks.append("\n".join(deal))
    if c["hq"]:
        blocks.append(f"HQ: {c['hq']}")
    return "\n\n".join(blocks)


def _hashtags(c: dict) -> str:
    names = ["VentureCapital", c["company"], *c["founders"][:2], "404Media"]
    tags = ["#" + re.sub(r"[^A-Za-z0-9]", "", unicodedata.normalize("NFKD", n))
            for n in names]
    # An all-digit tag isn't a hashtag, and "#404Media" is fine as it is.
    return " ".join(dict.fromkeys(t for t in tags if re.search(r"[A-Za-z]", t)))


def find_story(exclude_ids: list[str], attempts: int = 3) -> dict:
    """Carousel content, or raise if no fully sourced round comes back."""
    client = Anthropic(api_key=config.ANTHROPIC_API_KEY())
    found = fetch_articles()
    articles = [a for a in found if not _covered(a, exclude_ids)]
    print(f"  {len(found)} funding articles, {len(found) - len(articles)} "
          "already covered")

    for attempt in range(attempts):
        pool = articles[:MAX_ARTICLES]
        if not pool:
            break
        c = _ask(client, pool)
        if not 1 <= c["article"] <= len(pool):
            continue
        article = pool[c["article"] - 1]
        source = f"{article['title']}\n{article['text']}"

        why = ""
        written = "\n".join([c["amount"], c["tagline"], c["eyebrow"], c["caption"]]
                            + [r["text"] for r in c["para1"] + c["para2"]])
        if _same_company(c["company"], exclude_ids):
            why = "already covered"
        elif not _in(c["company"], source):
            why = f"company {c['company']!r} is not in the article"
        elif not values(c["amount"]) or values(c["amount"])[0] < 1e5:
            why = f"no usable amount ({c['amount']!r})"
        elif unsourced(written, source):
            why = f"unsourced figures {unsourced(written, source)}"
        if why:
            print(f"  attempt {attempt + 1}: rejected {c['company']} ({why})")
            articles.remove(article)
            continue

        # Names the article doesn't contain are dropped, not argued with.
        c["founders"] = [n for n in c["founders"] if _in(n, source)][:3]
        domains = c["investor_domains"] + [""] * len(c["investors"])
        pairs = [(n, d) for n, d in zip(c["investors"], domains) if _in(n, source)]
        c["investors"] = [n for n, _ in pairs][:8]
        c["investor_domains"] = [d for _, d in pairs][:8]
        if not values(c["valuation"]) or unsourced(c["valuation"], source):
            c["valuation"] = ""
        if c["round"] and not _in(c["round"], source):
            c["round"] = ""
        if c["hq"] and not _in(c["hq"].split(",")[0], source):
            c["hq"] = ""

        c["domain"] = company_domain(c["company"], article)
        c["story_id"] = f"{slug(c['company'])}-funding"
        c["headline_source"] = f"{article['outlet']}: {article['title']}"
        c["headline"] = f"{c['company']} raises {money_short(c['amount'])}" + (
            f" at a {money_short(c['valuation'])} valuation" if c["valuation"] else "")
        c["caption"] = _caption(c)
        c["hashtags"] = _hashtags(c)
        return c

    raise RuntimeError("No funding round with fully sourced facts.")
