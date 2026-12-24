"""Draw a funding carousel: 3 slides, 1080x1350 JPEG each.

The layout follows the funding-announcement carousels this account was asked
to match, with the 404 mark where theirs goes:

1. Cover: a colour-graded scene with the product cut out and scattered over
   it, a green ring behind the main subject, "<Company> raises $X at a $Y
   valuation", one line on what it does, the investors in green-ringed
   circles, and "powered by" with the brand's logo.
2. What it does: a tracked-out eyebrow, two short paragraphs with the key
   phrases in green, and the same collage underneath.
3. The money: company bar, the scene with the round set over it, and the
   amount in full on a white band with a vertical RAISE box.

The subject in the ring is the founder when a verified, freely licensed
portrait exists (see logos.py) and the product otherwise. Two images are
generated per carousel, a scene and an object; neither ever has a person.
"""

import base64
import io
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import cards, logos

automate = cards.automate

W, H = automate.CANVAS_W, automate.CANVAS_H
M = 84                                    # side margin
GREEN = "#A6E36E"
INK = "#050607"
BOLD = automate.HEADLINE_FONT_STACK
TEXT = automate.BODY_FONT_STACK
SBOLD = f"'Card404SlideBold', {BOLD}"
STEXT = f"'Card404Slide', {TEXT}"
FOOTER_Y = 1290

BRAND_DIR = Path(__file__).resolve().parent.parent / "brands"
# brand key -> (logo file or None for the drawn 404 tile, name as printed)
BRANDS = {
    "404": (None, "404"),
    "aethvra": ("aethvra.png", "aethvra"),
    "editsz": ("editsz.png", "editsz"),
}

SCENE_RULES = (" Vertical 4:5 photograph, cinematic, rich saturated colour, "
               "strong light. No people, no faces, no text, no letters, no "
               "numbers, no logos, no screens.")
OBJECT_RULES = (" A single object, photographed as a studio product shot, "
                "three-quarter view, whole object in frame with a clear margin "
                "on every side, sharp edges. No people, no hands, no text, no letters, no "
                "logos, no screens.")


# --- text helpers ----------------------------------------------------------
def _w(text: str, key: str, size: float) -> float:
    return automate._run_width(text, key, size)


def _wrap_runs(words, key: str, size: float, max_width: float):
    """Wrap words (each a list of (text, colour) segments) to `max_width`."""
    space = _w(" ", key, size)
    lines, line, used = [], [], 0.0
    for word in words:
        width = sum(_w(t, key, size) for t, _ in word)
        advance = width + (space if line else 0.0)
        if line and used + advance > max_width:
            lines.append(line)
            line, used = [word], width
        else:
            line.append(word)
            used += advance
    if line:
        lines.append(line)
    return lines


def _runs_to_words(runs: list[tuple[str, str]]):
    """Split coloured runs on spaces only, keeping colour changes mid-word."""
    words, current = [], []
    for text, colour in runs:
        for i, chunk in enumerate(text.split(" ")):
            if i > 0 and current:
                words.append(current)
                current = []
            if chunk:
                current.append((chunk, colour))
    if current:
        words.append(current)
    return words


def _words(text: str, colour: str):
    return _runs_to_words([(text, colour)])


def _fit(runs, key, base, minimum, max_width, max_lines):
    """Largest size from `base` down whose wrap fits in `max_lines`."""
    size = base
    while size > minimum:
        lines = _wrap_runs(runs, key, size, max_width)
        if len(lines) <= max_lines:
            return size, lines
        size -= 2
    return minimum, _wrap_runs(runs, key, minimum, max_width)


def _line_svg(line, x, y, size, family, colours) -> str:
    spans = []
    for i, word in enumerate(line):
        for j, (text, colour) in enumerate(word):
            lead = " " if i and not j else ""
            spans.append(f'<tspan fill="{colours[colour]}">'
                         f'{escape(lead + text)}</tspan>')
    return (f'<text x="{x}" y="{y:.1f}" xml:space="preserve" '
            f'font-family="{family}" font-size="{size:.1f}">{"".join(spans)}</text>')


# --- images ----------------------------------------------------------------
def _open(image) -> Image.Image | None:
    """RGBA if the picture has see-through parts, RGB otherwise."""
    if not image:
        return None
    im = Image.open(io.BytesIO(base64.b64decode(image[0]))).convert("RGBA")
    # An opaque PNG can still carry an alpha channel, all of it 255.
    return im if im.getchannel("A").getextrema()[0] < 16 else im.convert("RGB")


def _opaque(im: Image.Image | None) -> Image.Image | None:
    if im is None or im.mode == "RGB":
        return im
    flat = Image.new("RGB", im.size, "white")
    flat.paste(im, mask=im.getchannel("A"))
    return flat


def _jpg_uri(im: Image.Image, quality: int = 90) -> str:
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _drop_shadow(im: Image.Image, mask: Image.Image) -> Image.Image:
    """Clear the pale floor shadow a studio shot leaves under its object.

    On a dark scene that shadow turns into a white slab. Only pale, colourless
    pixels joined to the background go, and only in the object's lowest third,
    so a white product keeps its body.
    """
    box = mask.getbbox()
    if not box:
        return mask
    w, h = im.size
    floor = box[3] - (box[3] - box[1]) // 3
    low = Image.new("L", (w, h), 0)
    low.paste(255, (0, floor, w, h))
    r, g, b = im.split()
    top = ImageChops.lighter(ImageChops.lighter(r, g), b)
    bottom = ImageChops.darker(ImageChops.darker(r, g), b)
    pale = ImageChops.multiply(
        bottom.point(lambda v: 255 if v > 150 else 0),
        ImageChops.difference(top, bottom).point(lambda v: 255 if v < 20 else 0))
    pale = ImageChops.multiply(pale, low)
    grown = ImageChops.invert(mask)
    open_to = ImageChops.lighter(grown, pale)
    for _ in range(max(w, h)):
        wider = ImageChops.darker(grown.filter(ImageFilter.MaxFilter(3)), open_to)
        if wider.tobytes() == grown.tobytes():
            break
        grown = wider
    return ImageChops.invert(grown)


def cut_out(im: Image.Image | None) -> Image.Image | None:
    """The object lifted off its plain background, or None if it won't lift.

    Fills inward from the edges, so white parts INSIDE the object survive. If
    nearly all or nearly nothing is left the background was not plain, and
    the caller frames the picture instead of pasting a ragged cut-out.
    """
    if im is None:
        return None
    if im.mode == "RGBA":              # the model already cut it out
        solid = im.getchannel("A").point(lambda v: 255 if v >= 16 else 0)
        share = solid.histogram()[255] / (im.width * im.height)
        return im.crop(solid.getbbox()) if 0.03 < share < 0.9 else None
    small = im.copy()
    small.thumbnail((560, 700))
    w, h = small.size
    key = (255, 0, 255)
    filled = small.copy()
    edge = ([(x, y) for x in range(0, w, 14) for y in (0, h - 1)]
            + [(x, y) for y in range(0, h, 14) for x in (0, w - 1)])
    for point in edge:
        if filled.getpixel(point) != key and min(small.getpixel(point)) > 150:
            ImageDraw.floodfill(filled, point, key, thresh=34)
    gone = ImageChops.difference(filled, Image.new("RGB", (w, h), key))
    r, g, b = gone.split()
    mask = ImageChops.lighter(ImageChops.lighter(r, g), b).point(
        lambda v: 255 if v else 0)
    mask = _drop_shadow(small, mask)
    share = mask.histogram()[255] / (w * h)
    if not 0.05 < share < 0.72:
        return None
    # Pull the edge in a touch, then soften it, so no white fringe shows.
    mask = mask.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.GaussianBlur(1.1))
    out = im.convert("RGBA")
    out.putalpha(mask.resize(im.size, Image.LANCZOS))
    box = out.getchannel("A").point(lambda v: 255 if v > 40 else 0).getbbox()
    return out.crop(box) if box else None


def _place(uri: str, size, cx: float, cy: float, width: float,
           turn: float = 0, opacity: float = 1.0) -> str:
    h = width * size[1] / size[0]
    return (f'<image href="{uri}" x="{cx - width / 2:.0f}" y="{cy - h / 2:.0f}" '
            f'width="{width:.0f}" height="{h:.0f}" opacity="{opacity}" '
            f'transform="rotate({turn} {cx:.0f} {cy:.0f})"/>')


# --- shared pieces ---------------------------------------------------------
def _png_uri(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()


def _tile_404(x: float, y: float, size: float) -> str:
    return (f'<rect x="{x:.0f}" y="{y:.0f}" width="{size:.0f}" height="{size:.0f}" '
            f'rx="{size * 0.27:.0f}" fill="#FFFFFF"/>'
            f'<text x="{x + size / 2:.1f}" y="{y + size * 0.64:.1f}" '
            f'text-anchor="middle" font-family="{BOLD}" '
            f'font-size="{size * 0.38:.1f}" letter-spacing="-0.8" '
            f'fill="#0A0B0D">404</text>')


def _footer(brand: str | None, y: float = FOOTER_Y) -> str:
    """'powered by <logo> <name>' on the left, the 404 wordmark on the right."""
    out = (f'<text x="{W - M + 14}" y="{y}" text-anchor="end" font-family="{SBOLD}" '
           f'font-size="66" letter-spacing="-2" fill="#FFFFFF">404</text>')
    if not brand:
        return out
    logo_file, name = BRANDS[brand]
    label, size, lx = "powered by", 46, M
    out += (f'<text x="{lx}" y="{y}" font-family="{SBOLD}" font-size="{size}" '
            f'fill="{GREEN}">{label}</text>')
    lx += _w(label, "slidebold", size) + 18
    icon = 52
    if logo_file:
        out += (f'<image href="{_png_uri(BRAND_DIR / logo_file)}" x="{lx:.0f}" '
                f'y="{y - icon + 10:.0f}" width="{icon}" height="{icon}"/>')
    else:
        out += _tile_404(lx, y - icon + 10, icon)
    lx += icon + 12
    out += (f'<text x="{lx:.0f}" y="{y}" font-family="{SBOLD}" font-size="{size}" '
            f'fill="#FFFFFF">{escape(name)}</text>')
    return out


def _svg(body: str, defs: str = "") -> str:
    return (f'<svg width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
            f'xmlns="http://www.w3.org/2000/svg" '
            f'xmlns:xlink="http://www.w3.org/1999/xlink">'
            f'<defs>{defs}<style>{automate.embed_font_css()}</style></defs>'
            f'<rect width="{W}" height="{H}" fill="{INK}"/>{body}</svg>')


def _company(c: dict, y: float, size: float = 68, max_w: float = 700) -> str:
    """The company's icon and name, top left."""
    x = M
    out = ""
    if c.get("logo"):
        box = size * 1.02
        out += (f'<clipPath id="lg"><rect x="{x}" y="{y - box * 0.83:.0f}" '
                f'width="{box:.0f}" height="{box:.0f}" rx="{box * 0.22:.0f}"/></clipPath>'
                f'<g clip-path="url(#lg)"><rect x="{x}" y="{y - box * 0.83:.0f}" '
                f'width="{box:.0f}" height="{box:.0f}" fill="#FFFFFF"/>'
                f'<image href="{c["logo"]}" x="{x}" y="{y - box * 0.83:.0f}" '
                f'width="{box:.0f}" height="{box:.0f}"/></g>')
        x += box + 18
    while size > 34 and _w(c["company"], "slidebold", size) > max_w - (x - M):
        size -= 2
    return out + (f'<text x="{x:.0f}" y="{y}" font-family="{SBOLD}" '
                  f'font-size="{size}" letter-spacing="-1" fill="#FFFFFF">'
                  f'{escape(c["company"])}</text>')


def _investor_rings(c: dict, cy: float, r: float = 49) -> str:
    """Investors as black discs with a green ring: logo if verified, else name."""
    out = ""
    for i, inv in enumerate(c.get("rings", [])[:6]):
        cx = M + r + i * (r * 2 + 15)
        out += (f'<circle cx="{cx:.0f}" cy="{cy}" r="{r}" fill="#060A07" '
                f'stroke="{GREEN}" stroke-width="5"/>')
        if inv["icon"]:
            s = r * 1.12
            out += (f'<clipPath id="iv{i}"><rect x="{cx - s / 2:.0f}" y="{cy - s / 2:.0f}" '
                    f'width="{s:.0f}" height="{s:.0f}" rx="10"/></clipPath>'
                    f'<image href="{inv["icon"]}" x="{cx - s / 2:.0f}" '
                    f'y="{cy - s / 2:.0f}" width="{s:.0f}" height="{s:.0f}" '
                    f'clip-path="url(#iv{i})"/>')
            continue
        words = [w for w in inv["name"].split()
                 if w.lower() not in ("the", "and", "&", "of", "at")][:2]
        size = 27.0
        while size > 11 and max(_w(w, "slidebold", size) for w in words) > r * 1.62:
            size -= 1
        size = min(size, r * 1.5 / len(words))
        top = cy - size * 1.02 * (len(words) - 1) / 2 + size * 0.35
        for j, word in enumerate(words):
            out += (f'<text x="{cx:.0f}" y="{top + j * size * 1.02:.1f}" '
                    f'text-anchor="middle" font-family="{SBOLD}" '
                    f'font-size="{size:.1f}" fill="#FFFFFF">{escape(word)}</text>')
    return out


def _scene(art: dict, opacity: float = 1.0) -> str:
    if not art["scene"]:
        return f'<rect width="{W}" height="{H}" fill="url(#plain)"/>'
    return (f'<image href="{art["scene"]}" x="0" y="0" width="{W}" height="{H}" '
            f'preserveAspectRatio="xMidYMid slice" opacity="{opacity}"/>')


PLAIN = ('<linearGradient id="plain" x1="0" y1="0" x2="1" y2="1">'
         '<stop offset="0%" stop-color="#C5531D"/>'
         '<stop offset="100%" stop-color="#2A0F07"/></linearGradient>')


def _ring(cx: float, cy: float, r: float, art: dict, founder: dict | None,
          logo: str | None = None) -> str:
    """The green ring, and whoever or whatever stands in front of it."""
    ring = (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{GREEN}" '
            f'stroke-width="9"/>')
    clip = (f'<clipPath id="ring"><circle cx="{cx}" cy="{cy}" r="{r}"/></clipPath>')
    framed = founder["uri"] if founder else art["object_photo"]
    if founder or not art["cut"]:
        if not framed:
            # No picture came back: the company's own logo, or no ring at all.
            if not logo:
                return ""
            side = r * 0.95
            return (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="#FFFFFF" '
                    f'fill-opacity="1"/>' + ring
                    + f'<image href="{logo}" x="{cx - side / 2:.0f}" '
                    f'y="{cy - side / 2:.0f}" width="{side:.0f}" height="{side:.0f}"/>')
        # A portrait stays a whole photograph inside the ring. It is never
        # cut out and set down somewhere the person was not.
        align = "xMidYMin" if founder else "xMidYMid"
        return (clip + f'<image href="{framed}" x="{cx - r}" y="{cy - r}" '
                f'width="{2 * r}" height="{2 * r}" clip-path="url(#ring)" '
                f'preserveAspectRatio="{align} slice"/>' + ring)
    cut_w, cut_h = art["cut_size"]
    width = min(r * 2.6, r * 1.85 * cut_w / cut_h)
    return (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="#FFFFFF" fill-opacity="0.72"/>'
            + ring
            + _place(art["cut"], art["cut_size"], cx + r * 0.3, cy + r * 0.12, width))


# --- slides ----------------------------------------------------------------
def cover(c: dict, art: dict, brand: str | None) -> str:
    max_w = W - 2 * M + 10
    amount = c["short_amount"]
    if c["short_valuation"]:
        title = _runs_to_words([(c["company"], "green"), (f" raises {amount} at a ", "white"),
                                (f"{c['short_valuation']} valuation", "green")])
    else:
        title = _runs_to_words([(c["company"], "green"), (" raises ", "white"),
                                (amount, "green")]
                               + ([(f" {c['round']}", "white")] if c["round"] else []))
    t_size, t_lines = _fit(title, "slidebold", 88, 56, max_w, 2)
    s_size, s_lines = _fit(_words(c["tagline"], "white"), "slide", 37, 30, max_w, 3)

    # Built up from the footer: rings, tagline, title.
    rings = bool(c.get("rings"))
    ring_cy = 1176
    tag_last = (ring_cy - 49 - 34) if rings else 1212
    tag_first = tag_last - s_size * 1.2 * (len(s_lines) - 1)
    t_step = t_size * 1.1
    title_last = tag_first - s_size - 24
    title_first = title_last - t_step * (len(t_lines) - 1)
    title_top = title_first - t_size * 0.8

    body = _scene(art)
    body += f'<rect width="{W}" height="{H}" fill="url(#warm)"/>'
    founder = c["portraits"][0] if c["portraits"] else None
    if art["cut"]:
        size = art["cut_size"]
        tall = min(1.0, 0.9 * size[0] / size[1])      # keep tall objects in check
        body += _place(art["cut"], size, 96, 345, 330 * tall, -14)
        body += _place(art["cut"], size, W - 40, 150, 330 * tall, 16)
        body += _place(art["cut"], size, 70, 690, 300 * tall, 8)
    body += _ring(610 if founder else 520, 455, 262 if founder else 240, art, founder,
                  c.get("logo"))
    fade_top = title_top - 330
    body += (f'<rect x="0" y="{fade_top:.0f}" width="{W}" height="{H - fade_top:.0f}" '
             f'fill="url(#fade)"/>')
    body += _company(c, 128)
    colours = {"green": GREEN, "white": "#FFFFFF"}
    for i, line in enumerate(t_lines):
        body += _line_svg(line, M, title_first + i * t_step, t_size, SBOLD, colours)
    for i, line in enumerate(s_lines):
        body += _line_svg(line, M, tag_first + i * s_size * 1.2, s_size, STEXT,
                          {"white": "#F4F4F4"})
    body += _investor_rings(c, ring_cy)
    body += _footer(brand)
    at = (title_top - fade_top) / (H - fade_top) * 100
    defs = PLAIN + (
        '<linearGradient id="warm" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#000" stop-opacity="0.38"/>'
        '<stop offset="22%" stop-color="#000" stop-opacity="0.04"/>'
        '<stop offset="100%" stop-color="#000" stop-opacity="0.10"/></linearGradient>'
        '<linearGradient id="fade" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#000" stop-opacity="0"/>'
        f'<stop offset="{at * 0.6:.1f}%" stop-color="#000" stop-opacity="0.34"/>'
        f'<stop offset="{at:.1f}%" stop-color="#000" stop-opacity="0.76"/>'
        f'<stop offset="{at + 18:.1f}%" stop-color="#000" stop-opacity="0.92"/>'
        '<stop offset="100%" stop-color="#000" stop-opacity="0.98"/></linearGradient>')
    return _svg(body, defs)


def about(c: dict, art: dict, brand: str | None) -> str:
    max_w = W - 2 * M + 20
    body = _scene(art)
    body += f'<rect width="{W}" height="{H}" fill="url(#sink)"/>'
    if art["cut"]:
        size = art["cut_size"]
        tall = min(1.0, 0.9 * size[0] / size[1])
        body += _place(art["cut"], size, 250, 975, 430 * tall, -6)
        body += _place(art["cut"], size, 560, 860, 130 * tall, 10, 0.9)
        if not c["portraits"]:
            body += _place(art["cut"], size, 800, 1010, 520 * tall, 5)
    if c["portraits"]:
        body += _ring(820, 1010, 185, art, c["portraits"][0])
    body += f'<rect y="1100" width="{W}" height="250" fill="url(#foot)"/>'
    body += _company(c, 128)

    e_size, e_lines = 33, None
    words = _words(c["eyebrow"].upper(), "white")
    # Tracked out by 2px a letter, which the measure has to allow for.
    e_lines = _wrap_runs(words, "slide", e_size, max_w * 0.88)[:2]
    y = 214
    for line in e_lines:
        text = " ".join("".join(t for t, _ in w) for w in line)
        body += (f'<text x="{M}" y="{y}" font-family="{STEXT}" font-size="{e_size}" '
                 f'letter-spacing="2" fill="#C9C4BF">{escape(text)}</text>')
        y += 42
    colours = {"green": GREEN, "white": "#FFFFFF"}
    y += 34
    for runs, base, limit in ((c["para1"], 47, 5), (c["para2"], 41, 5)):
        words = _runs_to_words([(r["text"], r["color"]) for r in runs])
        size, lines = _fit(words, "slidebold", base, 32, max_w, limit)
        for i, line in enumerate(lines):
            body += _line_svg(line, M, y + i * size * 1.16, size, SBOLD, colours)
        y += size * 1.16 * len(lines) + 30
    body += _footer(brand)
    defs = PLAIN + (
        '<linearGradient id="sink" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#0B0503" stop-opacity="0.90"/>'
        '<stop offset="50%" stop-color="#0B0503" stop-opacity="0.80"/>'
        '<stop offset="66%" stop-color="#0B0503" stop-opacity="0.30"/>'
        '<stop offset="100%" stop-color="#0B0503" stop-opacity="0.35"/></linearGradient>'
        '<linearGradient id="foot" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#000" stop-opacity="0"/>'
        '<stop offset="75%" stop-color="#000" stop-opacity="0.85"/>'
        '<stop offset="100%" stop-color="#000" stop-opacity="0.95"/></linearGradient>')
    return _svg(body, defs)


def _glitch(text: str, x: float, y: float, size: float, i: int) -> str:
    """White type with split colour channels and one displaced slice."""
    def line(dx, fill, opacity, clip=""):
        return (f'<text x="{x + dx:.0f}" y="{y:.0f}" font-family="{SBOLD}" '
                f'font-size="{size}" letter-spacing="2" fill="{fill}" '
                f'fill-opacity="{opacity}"{clip}>{escape(text)}</text>')
    width = _w(text, "slidebold", size) + 60
    cuts = (f'<clipPath id="g{i}"><rect x="{x - 20:.0f}" y="{y - size * 0.30:.0f}" '
            f'width="{width:.0f}" height="{size * 0.12:.0f}"/></clipPath>')
    return (cuts + line(-5, "#46E8FF", 0.65) + line(5, "#FF4D6D", 0.55)
            + line(0, "#FFFFFF", 1) + line(9, "#FFFFFF", 1, f' clip-path="url(#g{i})"'))


def money(c: dict, art: dict) -> str:
    bar, photo_h, band_y = 116, 590, 1212
    body = f'<rect width="{W}" height="{H}" fill="#000000"/>'
    if art["scene"]:
        body += (f'<image href="{art["scene"]}" x="0" y="{bar}" width="{W}" '
                 f'height="{photo_h}" preserveAspectRatio="xMidYMid slice"/>')
    else:
        body += f'<rect y="{bar}" width="{W}" height="{photo_h}" fill="url(#plain)"/>'
    body += (f'<rect y="{bar}" width="{W}" height="{photo_h}" fill="#04101C" '
             f'fill-opacity="0.34"/>')

    # The round over the scene, on a smoked panel, second line stepped in.
    top_line = c["short_amount"]
    second = (c["round"] or "FUNDING").upper()
    size = 92
    while size > 44 and _w(second, "slidebold", size) + 2 * len(second) > 560:
        size -= 2
    wide = max(_w(top_line, "slidebold", size),
               _w(second, "slidebold", size) + 90) + 2 * len(second)
    bx = (W - wide - 90) / 2
    by = bar + photo_h / 2 - size * 1.35
    body += (f'<rect x="{bx:.0f}" y="{by:.0f}" width="{wide + 90:.0f}" '
             f'height="{size * 2.7:.0f}" fill="#000000" fill-opacity="0.48"/>')
    body += _glitch(top_line, bx + 40, by + size * 1.15, size, 0)
    body += _glitch(second, bx + 130, by + size * 2.1, size, 1)

    # Who or what it was for, on black.
    people = c["portraits"]
    floor = bar + photo_h
    if people:
        slot = W / len(people)
        for i, p in enumerate(people):
            body += (f'<clipPath id="p{i}"><rect x="{i * slot:.0f}" y="{floor}" '
                     f'width="{slot:.0f}" height="{band_y - floor}"/></clipPath>'
                     f'<image href="{p["uri"]}" x="{i * slot:.0f}" y="{floor}" '
                     f'width="{slot:.0f}" height="{band_y - floor}" '
                     f'clip-path="url(#p{i})" preserveAspectRatio="xMidYMin slice"/>')
    elif art["cut"]:
        size_ = art["cut_size"]
        room = band_y - floor + 60
        width = min(560, room * 0.95 * size_[0] / size_[1])
        mid = floor + (band_y - floor) / 2
        body += (f'<ellipse cx="{W / 2}" cy="{mid:.0f}" rx="520" ry="300" '
                 f'fill="url(#glow)"/>')
        body += _place(art["cut"], size_, 190, mid + 30, width * 0.62, -8, 0.9)
        body += _place(art["cut"], size_, W - 190, mid + 30, width * 0.62, 8, 0.9)
        body += _place(art["cut"], size_, W / 2, mid, width)
    elif art["object_photo"]:
        body += (f'<image href="{art["object_photo"]}" x="0" y="{floor}" width="{W}" '
                 f'height="{band_y - floor}" preserveAspectRatio="xMidYMid slice"/>')

    # Top bar, with the 404 tag where the reference has its own.
    body += f'<rect width="{W}" height="{bar}" fill="#000000"/>'
    body += _company(c, 84, 66, 690)
    body += (f'<rect x="{W - 250}" y="0" width="250" height="84" fill="#E9E9E9"/>'
             f'<text x="{W - 125}" y="64" text-anchor="middle" font-family="{SBOLD}" '
             f'font-size="68" letter-spacing="-2" fill="{INK}">404</text>')

    # The band: RAISE box, then the figure as large as fits.
    label_w, band_h = 66, H - band_y
    figure = c["long_amount"]
    room = W - label_w - 60
    f_size = 150
    while f_size > 60 and _w(figure, "slidebold", f_size) - 3 * len(figure) > room:
        f_size -= 2
    body += (f'<rect x="0" y="{band_y}" width="{W}" height="{band_h}" fill="#F1F1F1"/>'
             f'<rect x="0" y="{band_y}" width="{label_w}" height="{band_h}" fill="{INK}"/>'
             f'<text transform="translate({label_w / 2 + 12:.0f},{band_y + band_h / 2:.0f}) '
             f'rotate(-90)" text-anchor="middle" font-family="{SBOLD}" font-size="34" '
             f'letter-spacing="1" fill="#FFFFFF">RAISE</text>'
             f'<text x="{label_w + (W - label_w) / 2:.0f}" '
             f'y="{band_y + band_h / 2 + f_size * 0.35:.0f}" text-anchor="middle" '
             f'font-family="{SBOLD}" font-size="{f_size}" letter-spacing="-3" '
             f'fill="{INK}">{escape(figure)}</text>')
    defs = PLAIN + ('<radialGradient id="glow"><stop offset="0%" stop-color="#5B6B62" '
                    'stop-opacity="0.75"/><stop offset="100%" stop-color="#000" '
                    'stop-opacity="0"/></radialGradient>')
    return _svg(body, defs)


# --- render ----------------------------------------------------------------
def _jpeg(svg: str, quality: int = 90) -> bytes:
    png_path = Path(automate.SCRIPT_DIR) / "_carousel_tmp.png"
    if not automate.render_png(svg, png_path, "poster"):
        raise RuntimeError("SVG rasterization failed for a carousel slide.")
    try:
        with Image.open(png_path) as im:
            buf = io.BytesIO()
            im.convert("RGB").save(buf, format="JPEG", quality=quality, optimize=True)
            return buf.getvalue()
    finally:
        png_path.unlink(missing_ok=True)


def _prepare(content: dict) -> dict:
    """Everything the slides need beyond the copy: figures, logos, faces."""
    from . import venture
    c = dict(content)
    c["short_amount"] = venture.money_short(c["amount"])
    c["long_amount"] = venture.money_long(c["amount"])
    c["short_valuation"] = venture.money_short(c["valuation"]) if c["valuation"] else ""
    c["logo"] = logos.icon(c["domain"])
    c["portraits"] = logos.founder_portraits(c["company"], c["domain"], c["founders"])
    c["rings"] = [{"name": n, "icon": logos.investor_icon(n, d)}
                  for n, d in zip(c["investors"][:6], c["investor_domains"])]
    print(f"  logo {'found' if c['logo'] else 'none'}, "
          f"{sum(1 for r in c['rings'] if r['icon'])}/{len(c['rings'])} investor "
          f"logos, {len(c['portraits'])} founder portraits")
    return c


def render(content: dict, brand: str | None, use_batch: bool = True,
           images=None) -> list[bytes]:
    """All slides as JPEG bytes, cover first.

    `images` is (scene, object) and skips generation (tests). Any portrait
    credit is added to content["caption"], since a CC BY photo needs one.
    """
    automate.ensure_fonts()
    c = _prepare(content)
    if images is None:
        images = automate.generate_backgrounds(
            [content["background_prompt"] + SCENE_RULES,
             content["object_prompt"] + OBJECT_RULES],
            use_batch=use_batch, aspect="4:5", transparent={1})
    scene, thing = _opaque(_open(images[0])), _open(images[1])
    cut = cut_out(thing)
    thing = _opaque(thing)
    if cut:
        cut.thumbnail((900, 900))
    art = {
        "scene": _jpg_uri(scene) if scene else None,
        "object_photo": _jpg_uri(thing) if thing else None,
        "cut": logos._uri(cut) if cut else None,
        "cut_size": cut.size if cut else None,
    }
    if c["portraits"]:
        content["caption"] += "\n\nPhoto: " + "; ".join(
            f"{p['name']} by {p['credit']}, cropped" for p in c["portraits"])
    return [_jpeg(s) for s in (cover(c, art, brand), about(c, art, brand),
                               money(c, art))]
