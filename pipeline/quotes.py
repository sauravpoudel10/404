"""Quote cards: a real portrait, a real quote, the 404 look.

Nothing on these cards is generated. A model asked for famous quotes will
happily invent one, and it would go out under the account's name with a real
person's face on it, so both halves come from quotes/bank.json instead:

- every quote was copied word for word from the source named beside it
  (Wikiquote, or the speaker's own blog, essay or shareholder letter);
- every portrait is a real photograph under a free licence from Wikimedia
  Commons, cropped but not altered, and credited in the caption.

So a quote card costs nothing to make: no text call, no image call.

To add quotes, append to bank.json. `text` must be verbatim, `highlight` is
the phrase inside it that gets set in green, and `source` is where it is
from. `mood` picks the music when the quote goes out as a Reel; it is one of
the moods in audio/library.json. Ids must stay unique, because the id is what stops a repeat.
"""

import base64
import io
import json
import random
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image

from . import carousel, cards

automate = cards.automate

ROOT = Path(__file__).resolve().parent.parent / "quotes"
BANK = ROOT / "bank.json"
PHOTOS = ROOT / "photos"

W, H = automate.CANVAS_W, automate.CANVAS_H
M = 60
GREEN = carousel.GREEN
QUOTE_FONT = automate.CLASSIC_HEADLINE_FONT_STACK     # Anton
MAX_SIZE, MIN_SIZE = 142, 66
MAX_LINES = 5
MAX_BLOCK = 500              # tallest the quote may stand, in px
CAP = 0.86                   # Anton's capital height, as a share of its size
STEP = 1.05                  # line spacing, as a share of the size
LAST_BASELINE = 1168
MARK_H = 104

# Manifest ids for quote cards carry this prefix. The news slots compare
# headlines against past story ids, and a quote is not a story: run_meta
# strips these out before the feeds see them.
PREFIX = "quote-"


def is_quote_id(story_id: str) -> bool:
    return story_id.startswith(PREFIX)


def load_bank() -> dict:
    return json.loads(BANK.read_text(encoding="utf-8"))


# --- choosing ----------------------------------------------------------------
def pick(history: list[dict], bank: dict | None = None) -> dict:
    """The next quote: unused, from whoever has been quiet the longest.

    `history` is the manifest's list of {story_id, seen_at}, which remembers
    quotes for 120 days. If everything in the bank has run inside that window, the quote
    that ran longest ago goes again rather than the slot being lost.
    """
    bank = bank or load_bank()
    by_id = {q["id"]: q for q in bank["quotes"]}
    seen: dict[str, str] = {}
    for h in history:
        sid = h["story_id"]
        if is_quote_id(sid) and sid[len(PREFIX):] in by_id:
            sid = sid[len(PREFIX):]
            seen[sid] = max(seen.get(sid, ""), h["seen_at"])

    person_seen: dict[str, str] = {}
    for qid, when in seen.items():
        person = by_id[qid]["person"]
        person_seen[person] = max(person_seen.get(person, ""), when)

    unused = [q for q in bank["quotes"] if q["id"] not in seen]
    if not unused:
        return min(bank["quotes"], key=lambda q: seen[q["id"]])

    # People with the most left to run go first among equals, so the bank
    # drains evenly instead of ending on ten Drucker cards in a row.
    left: dict[str, int] = {}
    for q in unused:
        left[q["person"]] = left.get(q["person"], 0) + 1
    random.shuffle(unused)
    return min(unused, key=lambda q: (person_seen.get(q["person"], ""),
                                      -left[q["person"]]))


def content_for(quote: dict, bank: dict | None = None) -> dict:
    """Card content in the shape run_meta and assets.publish_card expect."""
    bank = bank or load_bank()
    person = bank["people"][quote["person"]]
    photo = person["photos"][quote.get("photo", 0)]
    text = quote["text"]
    caption = (f"\u201c{text}\u201d\n\n{person['name']}, {person['title']}\n\n"
               f"Source: {quote['source']}\n"
               f"Photo: {photo['credit']}, cropped")
    return {
        "story_id": PREFIX + quote["id"],
        "headline": text,
        "headline_source": quote["source"],
        "caption": caption,
        "quote": quote,
        "person": person,
        "photo": photo["file"],
        "mood": quote.get("mood"),
    }


# --- drawing -----------------------------------------------------------------
def _runs(text: str, highlight: str) -> list[tuple[str, str]]:
    """Upper-cased text split into (segment, colour) around the highlight."""
    at = text.lower().find(highlight.lower()) if highlight else -1
    if at < 0:
        return [(text.upper(), "white")]
    end = at + len(highlight)
    parts = [(text[:at], "white"), (text[at:end], "green"), (text[end:], "white")]
    return [(t.upper(), c) for t, c in parts if t]


def _layout(words):
    """(size, lines): the largest type that fits, then evened out."""
    width = W - 2 * M
    for size in range(MAX_SIZE, MIN_SIZE - 1, -2):
        lines = carousel._wrap_runs(words, "anton", size, width)
        block = CAP * size + STEP * size * (len(lines) - 1)
        widest = max(sum(carousel._w(t, "anton", size) for t, _ in w) for w in words)
        if len(lines) <= MAX_LINES and block <= MAX_BLOCK and widest <= width:
            break
    # Narrow the measure while the line count holds, so the last line is
    # never one stranded word.
    best = lines
    for narrower in range(width, int(width * 0.6), -10):
        trial = carousel._wrap_runs(words, "anton", size, narrower)
        if len(trial) != len(lines):
            break
        best = trial
    return size, best


def _marks(x: float, y: float, h: float) -> str:
    """A pair of opening and a pair of closing marks, built from the 404 tile.

    Each is the logo's rounded square with a tail; the closing ones are the
    same shape turned through 180 degrees.
    """
    s = h * 0.60                       # side of the square
    r = s * 0.27                       # the 404 tile's own corner ratio
    gap = s * 0.20

    def mark(cx: float, turned: bool) -> str:
        # Drawn as an opening mark: tail rising from the square's left edge.
        d = (f"M0 {h - r:.1f} Q0 {h:.1f} {r:.1f} {h:.1f} L{s - r:.1f} {h:.1f} "
             f"Q{s:.1f} {h:.1f} {s:.1f} {h - r:.1f} L{s:.1f} {h - s + r:.1f} "
             f"Q{s:.1f} {h - s:.1f} {s - r:.1f} {h - s:.1f} "
             f"L{s * 0.60:.1f} {h - s:.1f} L{s * 0.92:.1f} 0 L{s * 0.42:.1f} 0 "
             f"L0 {h - s * 0.92:.1f} Z")
        turn = f" rotate(180 {s / 2:.1f} {h / 2:.1f})" if turned else ""
        return (f'<path transform="translate({cx:.1f} {y:.1f}){turn}" d="{d}" '
                f'fill="{GREEN}"/>')

    out, cx = "", x
    for i, turned in enumerate((False, False, True, True)):
        out += mark(cx, turned)
        cx += s + (gap * 1.8 if i == 1 else gap)
    return out


def build_svg(content: dict) -> str:
    quote, person = content["quote"], content["person"]
    photo = base64.b64encode((PHOTOS / content["photo"]).read_bytes()).decode()

    text = quote["text"].replace("'", "\u2019")
    highlight = quote.get("highlight", "").replace("'", "\u2019")
    size, lines = _layout(carousel._runs_to_words(_runs(text, highlight)))
    step = STEP * size
    first = LAST_BASELINE - step * (len(lines) - 1)
    text_top = first - CAP * size
    marks_y = text_top - 34 - MARK_H

    # The photo is a 1080 square at the top of the card, so the fade has to
    # reach solid black before its bottom edge whatever the quote's length.
    fade_top = max(0.0, marks_y - 270)
    solid = min(1060.0, text_top + 70)
    span = solid - fade_top

    def at(y: float) -> str:
        return f"{max(0.0, min(1.0, (y - fade_top) / span)) * 100:.1f}%"

    body = (f'<image href="data:image/jpeg;base64,{photo}" x="0" y="0" '
            f'width="{W}" height="{W}" preserveAspectRatio="xMidYMin slice"/>'
            f'<rect x="0" y="{fade_top:.0f}" width="{W}" height="{span + 1:.0f}" '
            f'fill="url(#fade)"/>'
            f'<rect x="0" y="{solid:.0f}" width="{W}" height="{H - solid:.0f}" '
            f'fill="#000000"/>')
    body += carousel._tile_404(M, 56, 88)
    body += _marks(M, marks_y, MARK_H)
    for i, line in enumerate(lines):
        body += carousel._line_svg(line, M, first + i * step, size, QUOTE_FONT,
                                   {"white": "#FFFFFF", "green": GREEN})
    body += (f'<rect x="{M}" y="1218" width="6" height="74" rx="3" fill="{GREEN}"/>'
             f'<text x="{M + 24}" y="1246" font-family="{carousel.BOLD}" '
             f'font-size="32" letter-spacing="0.6" fill="#FFFFFF">'
             f'{escape(person["name"].upper())}</text>'
             f'<text x="{M + 24}" y="1286" font-family="{carousel.TEXT}" '
             f'font-size="25" fill="#C9C9C9">{escape(person["title"])}</text>'
             f'<text x="{W - M}" y="1286" text-anchor="end" '
             f'font-family="{carousel.TEXT}" font-size="22" fill="#8E8E8E">'
             f'@404notfoundmedi</text>')
    defs = ('<linearGradient id="fade" x1="0" y1="0" x2="0" y2="1">'
            '<stop offset="0%" stop-color="#000" stop-opacity="0"/>'
            f'<stop offset="{at(marks_y - 110)}" stop-color="#000" stop-opacity="0.28"/>'
            f'<stop offset="{at(marks_y + 20)}" stop-color="#000" stop-opacity="0.66"/>'
            f'<stop offset="{at(text_top)}" stop-color="#000" stop-opacity="0.93"/>'
            '<stop offset="100%" stop-color="#000" stop-opacity="1"/>'
            '</linearGradient>')
    return carousel._svg(body, defs)


def render_jpeg(content: dict) -> bytes:
    automate.ensure_fonts()
    return carousel._jpeg(build_svg(content))


def _preview() -> None:
    """python -m pipeline.quotes [quote id]: write quote_preview.jpg."""
    import sys
    bank = load_bank()
    wanted = sys.argv[1] if len(sys.argv) > 1 else None
    quote = (next(q for q in bank["quotes"] if q["id"] == wanted) if wanted
             else pick([], bank))
    out = Path("quote_preview.jpg")
    out.write_bytes(render_jpeg(content_for(quote, bank)))
    with Image.open(io.BytesIO(out.read_bytes())) as im:
        print(f"{datetime.now(timezone.utc):%H:%M} {quote['id']} -> {out} {im.size}")


if __name__ == "__main__":
    _preview()
