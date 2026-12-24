"""Logos and founder portraits for the funding slides, each one verified.

A wrong logo or a wrong face is worse than none, so nothing here is matched
on a name alone:

- a company's logo comes from its own website, linked by the article;
- an investor's logo is used only if the site identifies itself as that firm;
- a founder's portrait is used only if Wikidata has the company under the
  SAME website, lists that person as founder or CEO, the article names them
  too, and the photograph is public domain, CC0 or CC BY.

Most young startups have no such portrait. The slide then shows the product
instead: a face is never generated and never guessed.
"""

import base64
import html
import io
import re
import time
from urllib.parse import urljoin

import requests
from PIL import Image, ImageStat

from . import venture

UA = {"User-Agent": "Mozilla/5.0 (compatible; 404-pipeline/1.0)"}
WIKIDATA = "https://www.wikidata.org/w/api.php"
COMMONS = "https://commons.wikimedia.org/w/api.php"
FREE_RE = re.compile(r"^(cc0|public domain|pd|cc by \d)", re.I)
DOMAIN_RE = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")


def _uri(im: Image.Image) -> str:
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _legible(im: Image.Image) -> Image.Image:
    """A dark mark on transparency vanishes on a dark slide: give it white."""
    alpha = im.getchannel("A")
    if alpha.getextrema()[0] > 200:
        return im
    seen = alpha.point(lambda v: 255 if v > 128 else 0)
    if not seen.getbbox() or ImageStat.Stat(im.convert("L"), seen).mean[0] > 95:
        return im
    pad = max(im.size) // 6
    plate = Image.new("RGBA", (im.width + 2 * pad, im.height + 2 * pad), "white")
    plate.alpha_composite(im, (pad, pad))
    return plate


def icon(domain: str) -> str | None:
    """The site's icon as a data URI, or None if there is no decent one."""
    if not DOMAIN_RE.match(domain or ""):
        return None
    im = None
    for _ in range(3):                     # the service drops the odd request
        try:
            resp = requests.get("https://www.google.com/s2/favicons",
                                params={"domain": domain, "sz": 256},
                                headers=UA, timeout=15)
            if resp.status_code == 404:    # carries the generic globe
                return None
            resp.raise_for_status()
            im = Image.open(io.BytesIO(resp.content)).convert("RGBA")
            break
        except Exception:
            time.sleep(1)
    if im is None:
        return None
    if min(im.size) < 48:                  # would be a smear at ring size
        return None
    return _uri(_legible(im))


def _is_firm(name: str, domain: str, markup: str) -> bool:
    """Does this homepage belong to the investor called `name`?"""
    found = re.search(r"(?is)<title[^>]*>(.*?)</title>", markup)
    title = venture.slug(html.unescape(found.group(1))) if found else ""
    wanted = venture.slug(name)
    if wanted.split("-")[0] in title.split("-"):
        return True
    if wanted == "".join(w[0] for w in title.split("-") if w):     # USV
        return True
    # A slogan for a title: the address has to be the name, on an investor's site.
    return (wanted.replace("-", "") == domain.split(".")[0].replace("-", "")
            and bool(re.search(r"(?i)\b(venture|portfolio|invest)", markup)))


def investor_icon(name: str, domain: str) -> str | None:
    if not DOMAIN_RE.match(domain or ""):
        return None
    try:
        page = requests.get(f"https://{domain}", headers=UA, timeout=12)
    except requests.RequestException:
        return None
    if page.status_code != 200 or not _is_firm(name, domain, page.text):
        return None
    return icon(domain) or _touch_icon(page.text, page.url)


def _touch_icon(markup: str, base: str) -> str | None:
    """The home-screen icon a page declares: bigger than most favicons."""
    for tag in re.findall(r"(?i)<link\b[^>]*>", markup):
        if not re.search(r"""(?i)rel=["']?[^"'>]*icon""", tag):
            continue
        href = re.search(r"""(?i)href=["']?([^"'\s>]+)""", tag)
        if not href or ".svg" in href.group(1).lower():
            continue
        try:
            raw = requests.get(urljoin(base, html.unescape(href.group(1))),
                               headers=UA, timeout=12)
            raw.raise_for_status()
            im = Image.open(io.BytesIO(raw.content)).convert("RGBA")
        except Exception:
            continue
        if min(im.size) >= 48:
            return _uri(_legible(im))
    return None


def _claims(entity: dict, prop: str) -> list:
    out = []
    for claim in entity.get("claims", {}).get(prop, []):
        value = claim.get("mainsnak", {}).get("datavalue", {}).get("value")
        if value is not None:
            out.append(value)
    return out


def _entities(ids: list[str]) -> dict:
    return requests.get(WIKIDATA, params={
        "action": "wbgetentities", "ids": "|".join(ids), "format": "json",
        "props": "claims|labels", "languages": "en"}, headers=UA,
        timeout=20).json().get("entities", {})


def _portrait(filename: str) -> tuple[Image.Image, str] | None:
    data = requests.get(COMMONS, params={
        "action": "query", "titles": f"File:{filename}", "prop": "imageinfo",
        "iiprop": "url|extmetadata", "iiurlwidth": 960, "format": "json"},
        headers=UA, timeout=20).json()
    info = next(iter(data["query"]["pages"].values()))["imageinfo"][0]
    meta = info.get("extmetadata", {})
    licence = meta.get("LicenseShortName", {}).get("value", "")
    if not FREE_RE.match(licence):
        return None
    artist = re.sub(r"\s+", " ", html.unescape(re.sub(
        r"<[^>]+>", "", meta.get("Artist", {}).get("value", "")))).strip()[:60]
    raw = requests.get(info["thumburl"], headers=UA, timeout=30)
    raw.raise_for_status()
    im = Image.open(io.BytesIO(raw.content)).convert("RGB")
    return im, f"{artist or 'Wikimedia Commons'} ({licence})"


def founder_portraits(company: str, domain: str, founders: list[str]) -> list[dict]:
    """[{name, uri, credit}] for founders with a verified, free portrait."""
    if not domain or not founders:
        return []
    out = []
    try:
        hits = requests.get(WIKIDATA, params={
            "action": "wbsearchentities", "search": company, "language": "en",
            "type": "item", "limit": 5, "format": "json"}, headers=UA,
            timeout=20).json().get("search", [])
        if not hits:
            return []
        firm = next((e for e in _entities([h["id"] for h in hits]).values()
                     if domain in [venture._domain(u) for u in _claims(e, "P856")]), None)
        if not firm:
            return []
        ids = [v["id"] for p in ("P112", "P169") for v in _claims(firm, p)]
        wanted = {venture.slug(n) for n in founders}
        for person in (_entities(list(dict.fromkeys(ids))) if ids else {}).values():
            name = person.get("labels", {}).get("en", {}).get("value", "")
            files = _claims(person, "P18")
            if venture.slug(name) not in wanted or not files:
                continue
            got = _portrait(files[0])
            if got:
                out.append({"name": name, "uri": _uri(got[0]), "credit": got[1]})
    except Exception as e:
        print(f"  founder portrait lookup failed ({type(e).__name__})")
    return out[:3]
