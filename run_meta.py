"""21 posts a day: build a card, quote or carousel, post to IG + Facebook (+ X).

    python run_meta.py [--no-batch] [--dry-run]

Instagram and Facebook are published independently. If one fails the other
still goes out, and the manifest records exactly which landed — a card that
only reached Facebook shouldn't be silently treated as fully published, and
shouldn't be eligible for the TikTok run.
"""

import argparse
import json
import sys

# Headlines and captions routinely contain em-dashes and curly quotes, and the
# default Windows console codepage (cp1252) raises on them mid-run. Actions
# runners are already UTF-8, so this only matters for local runs.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from datetime import datetime, timezone  # noqa: E402

from pipeline import (assets, cards, carousel, feeds, meta, moods,  # noqa: E402
                      quotes, science, text, trends, venture, video, x)

# Minimum spacing between posts. The loop checks far more often; this is what
# actually sets the cadence. 21 a day is one every 68 minutes; 62 because
# pulse only checks every ten minutes, so real gaps land near 68.
MIN_GAP_MINUTES = 62

# One cycle of 21, a day's worth. The beat for each slot (7 quotes, 6 funding,
# 4 science, 4 trending) is in feeds.ROTATION at the same index. Funding and
# science slots are carousels. True would mean a Reel; none are. Meta has no way
# to attach music to a picture and turns any lone video into a Reel, so the other
# quotes and trending cards go up as a two-slide post: the card, then a text slide.
# Every slide is a still video carrying the music (see build_music).
SLOT_PATTERN = [
    ("poster", False),     # 0  trending
    ("quote", False),      # 1
    ("carousel", False),   # 2  powered by aethvra
    ("science", False),    # 3
    ("quote", False),      # 4
    ("carousel", False),   # 5  powered by editsz
    ("classic", False),    # 6  trending
    ("quote", False),      # 7
    ("carousel", False),   # 8  powered by aethvra
    ("science", False),    # 9
    ("quote", False),      # 10
    ("carousel", False),   # 11 powered by editsz
    ("feature", False),    # 12 trending
    ("quote", False),      # 13
    ("carousel", False),   # 14 powered by aethvra
    ("science", False),    # 15
    ("quote", False),      # 16
    ("carousel", False),   # 17 powered by editsz
    ("poster", False),     # 18 trending
    ("quote", False),      # 19
    ("science", False),    # 20
]
assert len(SLOT_PATTERN) == len(feeds.ROTATION)
assert all((st == "carousel") == feeds.is_venture(i)
           and (st == "quote") == feeds.is_quote(i)
           and (st == "science") == feeds.is_science(i)
           for i, (st, _) in enumerate(SLOT_PATTERN))

# Three quotes and two trending cards a day go up as one plain picture, no
# music and no second slide. None of them are quotes that also go to X.
SINGLE_SLOTS = {1, 7, 13, 6, 18}
assert all(SLOT_PATTERN[i][0] not in ("carousel", "science") for i in SINGLE_SLOTS)

# The "powered by" credit on the funding carousels: three each a day.
CAROUSEL_BRANDS = {2: "aethvra", 5: "editsz", 8: "aethvra",
                   11: "editsz", 14: "aethvra", 17: "editsz"}
assert set(CAROUSEL_BRANDS) == {i for i in range(len(SLOT_PATTERN))
                                if feeds.is_venture(i)}

# Instagram and Facebook get everything. X gets 13 a day: every science post,
# every funding carousel, and three of the seven quotes. No trending cards.
X_SLOTS = ({i for i in range(len(SLOT_PATTERN))
            if feeds.is_science(i) or feeds.is_venture(i)}
           | {4, 10, 16})


def next_slot(cards_by_time) -> tuple[int, str, bool]:
    """(slot, style, as_reel) for this run, one on from the last card.

    The slot index is stored on the card rather than re-derived: the pattern
    now repeats (style, format) pairs, so looking one up by value would
    always find the first occurrence and collapse the rotation onto the
    first four slots.

    Reading the previous card rather than the clock is what makes this hold
    at all -- the scheduler fires far more often than it posts, so hour
    arithmetic alternates nothing.
    """
    # An extra, on-demand carousel sits outside the rotation: the next card
    # carries on from the last scheduled one, so the daily mix still holds.
    cards_by_time = [c for c in cards_by_time if not c.get("extra")]
    if not cards_by_time:
        return (0,) + SLOT_PATTERN[0]
    last = cards_by_time[-1]
    previous = last.get("slot")
    if not isinstance(previous, int):
        # An older card predates the index. Fall back to its style so the
        # rotation resumes somewhere sensible instead of restarting.
        style = last.get("style") or "feature"
        previous = next((i for i, (st, _) in enumerate(SLOT_PATTERN)
                         if st == style), -1)
    index = (previous + 1) % len(SLOT_PATTERN)
    return (index,) + SLOT_PATTERN[index]


def build_card(slot, style, slot_reel, seen, args, history=()):
    """Write, render and host a single card. Returns what main() posts."""
    as_reel = slot_reel if args.mode == "auto" else args.mode == "reel"
    print(f"→ slot {slot}/{len(SLOT_PATTERN)}: {style} card, "
          f"{'REEL' if as_reel else 'feed post'}")

    print(f"→ searching for a {feeds.beat_for(slot) or 'trending'} story")
    content = trends.find_story(seen, style=style, slot=slot)
    print(f"  {content['story_id']}: {content.get('headline_source', '')}")
    print(f"  headline: {content['headline']}")

    if content["story_id"] in seen:
        sys.exit(f"Model returned an already-covered story ({content['story_id']}); "
                 "skipping this slot rather than reposting.")

    print("→ generating card")
    jpeg = cards.render_jpeg(content, use_batch=not args.no_batch, style=style)
    image_status = dict(cards.automate.IMAGE_STATUS)
    print(f"  {len(jpeg) / 1024:.0f} KB JPEG, photo via {image_status['source'] or '?'}"
          + (f" ({image_status['note']})" if image_status["note"] else ""))

    mp4 = None
    if as_reel:
        print("→ rendering reel (1080x1920 MP4)")
        track = video.pick_track(moods.choose(content, style), history)
        mp4 = video.render_reel(jpeg, track)
        content["track"] = track
        print(f"  {len(mp4) / 1024:.0f} KB MP4")
    slides = ([] if as_reel or slot in SINGLE_SLOTS
              else pair_slides(content, jpeg, style, history))

    print("→ publishing to GitHub Pages")
    card = assets.publish_card(jpeg, content, mp4=mp4, style=style, slot=slot,
                               image=image_status, slides=slides[1:],
                               track=(content.get("track") or {}).get("file"))
    print(f"  {card['url']}")
    if mp4:
        print(f"  {card['video_url']}")
    return card, content, jpeg, mp4, as_reel


def build_quote(slot, as_reel, history):
    """Render and host the next quote from the bank. Generates nothing."""
    print(f"→ slot {slot}/{len(SLOT_PATTERN)}: quote card, "
          f"{'REEL' if as_reel else 'feed post'}")
    content = quotes.content_for(quotes.pick(history))
    print(f"  {content['story_id']}: {content['headline']}")
    jpeg = quotes.render_jpeg(content)

    mp4 = None
    if as_reel:
        print("→ rendering reel (1080x1920 MP4)")
        track = video.pick_track(content["mood"], history)
        mp4 = video.render_reel(jpeg, track)
        content["track"] = track
    slides = ([] if as_reel or slot in SINGLE_SLOTS
              else pair_slides(content, jpeg, "quote", history))

    print("→ publishing to GitHub Pages")
    card = assets.publish_card(jpeg, content, mp4=mp4, style="quote", slot=slot,
                               slides=slides[1:],
                               image={"source": "wikimedia", "note": ""},
                               track=(content.get("track") or {}).get("file"))
    print(f"  {card['url']}")
    return card, content, jpeg, mp4


def build_music(content, slides, style, history):
    """The slides again as videos with music, or [] to post plain pictures."""
    try:
        mood = content.get("mood") or moods.choose(content, style)
        track = video.pick_track(mood, history)
        if not track:
            return []
        print(f"→ adding music: {track['title']} ({track['mood']})")
        clips = video.render_slides(slides, track)
        content["track"] = track
        return clips
    except Exception as e:
        print(f"  no music on these slides ({type(e).__name__}: {e})")
        return []


def pair_slides(content, jpeg, style, history):
    """The card plus its text slide, for a post with music that isn't a Reel."""
    if style == "quote":
        name, source = content["person"]["name"], content["quote"]["source"]
        second = science.second_slide("Where this quote comes from",
                                      f"{name}, {source}", name)
    else:
        second = science.second_slide("The story", text.sanitize(content["caption"]))
    slides = [jpeg, second]
    content["clips"] = build_music(content, slides, style, history)
    return slides if content["clips"] else []


def build_carousel(slot, seen, args, extra=False, history=()):
    """Write, render and host a funding carousel.

    `extra` marks an on-demand carousel: no powered-by credit (those are
    allotted three per brand per day) and kept out of the rotation.
    """
    brand = None if extra else CAROUSEL_BRANDS.get(slot)
    print(f"→ slot {slot}/{len(SLOT_PATTERN)}: funding carousel"
          f"{f', powered by {brand}' if brand else ''}")

    content = venture.find_story(seen)
    print(f"  {content['story_id']}: {content['headline_source']}")
    print(f"  headline: {content['headline']}")

    print("→ generating carousel")
    slides = carousel.render(content, brand, use_batch=not args.no_batch)
    image_status = dict(cards.automate.IMAGE_STATUS)
    print(f"  {len(slides)} slides, photo via {image_status['source'] or '?'}")

    content["clips"] = build_music(content, slides, "carousel", history)
    print("→ publishing to GitHub Pages")
    card = assets.publish_card(slides[0], content, style="carousel", slot=slot,
                               image=image_status, slides=slides[1:],
                               extra=extra,
                               track=(content.get("track") or {}).get("file"))
    for url in card["slides"]:
        print(f"  {url}")
    return card, content, slides


def build_science(slot, seen, args, history=()):
    """Write, render and host a science explainer. One generated image."""
    print(f"→ slot {slot}/{len(SLOT_PATTERN)}: science explainer")
    content = science.find_story(seen)
    print(f"  {content['story_id']}: {content['headline_source']}")
    print(f"  headline: {content['headline']}")

    print("→ generating slides")
    slides = science.render(content, use_batch=not args.no_batch)
    image_status = dict(cards.automate.IMAGE_STATUS)
    print(f"  {len(slides)} slides, photo via {image_status['source'] or '?'}")

    content["clips"] = build_music(content, slides, "science", history)
    print("→ publishing to GitHub Pages")
    card = assets.publish_card(slides[0], content, style="science", slot=slot,
                               image=image_status, slides=slides[1:],
                               track=(content.get("track") or {}).get("file"))
    for url in card["slides"]:
        print(f"  {url}")
    return card, content, slides


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-batch", action="store_true",
                        help="realtime image generation instead of the Batch API")
    parser.add_argument("--dry-run", action="store_true",
                        help="generate and host the card but don't post anywhere")
    parser.add_argument("--mode", choices=("auto", "reel", "post"), default="auto",
                        help="Instagram format; 'auto' alternates by slot")
    parser.add_argument("--style",
                        choices=("auto",) + cards.automate.STYLES + ("carousel", "quote", "science"),
                        default="auto",
                        help="card design; 'auto' alternates by slot")
    parser.add_argument("--force", action="store_true",
                        help="post even if the last card is recent")
    parser.add_argument("--extra-carousel", action="store_true",
                        help="post one venture carousel now, outside the "
                             "rotation; the schedule then carries on")
    args = parser.parse_args()

    print("→ reading manifest")
    manifest = assets.read_manifest()
    history = manifest.get("history", [])
    # Quotes are not stories: left in, their ids would suppress headlines.
    seen = [s for s in assets.recent_story_ids(manifest)
            if not quotes.is_quote_id(s)]
    print(f"  {len(seen)} stories covered in the last 14 days")

    # The workflow fires hourly because GitHub drops scheduled events; the
    # spacing is enforced here instead of by cron.
    if (not args.force and not args.dry_run and not args.extra_carousel
            and manifest.get("cards")):
        last = max(c["created_at"] for c in manifest["cards"])
        age = (datetime.now(timezone.utc)
               - datetime.fromisoformat(last)).total_seconds() / 60
        if age < MIN_GAP_MINUTES:
            print(f"  last card was {age:.0f} min ago "
                  f"(< {MIN_GAP_MINUTES}); nothing to do.")
            return
        print(f"  last card was {age:.0f} min ago -- posting")

    cards_by_time = sorted(manifest.get("cards", []),
                           key=lambda c: c["created_at"])
    slot, slot_style, slot_reel = next_slot(cards_by_time)

    style = slot_style if args.style == "auto" else args.style
    if args.extra_carousel:
        # Read the feeds of the next venture slot in the rotation.
        n = len(SLOT_PATTERN)
        slot = next(i % n for i in range(slot, slot + n) if feeds.is_venture(i % n))
        style = "carousel"
        card, content, slides = build_carousel(slot, seen, args, extra=True,
                                               history=history)
        mp4, jpeg, as_reel = None, slides[0], False
    elif style in ("carousel", "science"):
        build = build_carousel if style == "carousel" else build_science
        try:
            card, content, slides = build(slot, seen, args, history=history)
            mp4, jpeg, as_reel = None, slides[0], False
        except Exception as e:
            # The rotation only moves on when something is posted, so a slot
            # that cannot be filled (a holiday week with no news, a dead
            # feed) would stop every post after it. A quote takes its place.
            print(f"  no {style} post ({type(e).__name__}: {e}); posting a quote")
            style, as_reel = "quote", False
            card, content, jpeg, mp4 = build_quote(slot, as_reel, history)
    elif style == "quote":
        as_reel = slot_reel if args.mode == "auto" else args.mode == "reel"
        card, content, jpeg, mp4 = build_quote(slot, as_reel, history)
    else:
        card, content, jpeg, mp4, as_reel = build_card(
            slot, style, slot_reel, seen, args, history)

    # Instagram fetches these URLs itself, so they have to be genuinely
    # reachable before we hand them over -- the push returning is not the
    # same as Pages having deployed.
    print("→ waiting for Pages to deploy")
    urls = card.get("slides") or [card["url"]]
    for url in urls + ([card["video_url"]] if mp4 else []):
        if not assets.wait_until_live(url):
            sys.exit(f"Never became reachable at {url} — not posting. Check that "
                     f"Pages is serving from the '{assets.config.ASSETS_BRANCH}' branch.")

    if args.dry_run:
        print("\n--dry-run: hosted but not posted.")
        print(json.dumps({"card": card, "caption": content["caption"]}, indent=2))
        return

    # One sanitise for every destination: no hashtags, no links. Funding and
    # science carousels alone carry a short tag line, on Instagram and Facebook only.
    caption = text.sanitize(content["caption"])
    tagged = "\n\n".join(p for p in (caption, content.get("hashtags")) if p)
    # The music is CC BY, so whatever carries it has to credit it. Pictures
    # (Facebook albums, carousels on X) have none and don't.
    track = content.get("track")
    reel_caption = x_reel_caption = caption
    music_tagged = tagged
    if track:
        reel_caption += "\n\n" + video.credit(track)
        music_tagged = "\n\n".join(
            p for p in (reel_caption, content.get("hashtags")) if p)
        x_reel_caption += "\n\n" + video.credit(track, site=False)
    posted, failures = {}, []

    # Facebook has no swipe post with sound (a lone video becomes a Reel), so
    # it gets pictures: the album, or just the card for quotes and trending.
    if card.get("slides") and style not in ("carousel", "science"):
        clips = content["clips"]
        targets = [
            ("instagram", lambda: meta.post_instagram_carousel(
                urls, caption, videos=clips, video_caption=reel_caption)),
            ("facebook", lambda: meta.post_facebook(card["url"], caption)),
            ("x", lambda: x.post_card(x_reel_caption, mp4=clips[0])),
        ]
    elif card.get("slides"):
        # X takes four images; on five slides keep the ending, not the detail.
        x_slides = slides if len(slides) <= 4 else slides[:3] + slides[-1:]
        targets = [
            ("instagram", lambda: meta.post_instagram_carousel(
                urls, tagged, videos=content.get("clips"),
                video_caption=music_tagged)),
            ("facebook", lambda: meta.post_facebook_album(urls, tagged)),
            ("x", lambda: x.post_card(caption, jpegs=x_slides)),
        ]
    else:
        targets = [
            ("instagram",
             (lambda: meta.post_instagram_reel(card["video_url"], reel_caption)) if as_reel
             else (lambda: meta.post_instagram(card["url"], caption))),
            ("facebook",
             (lambda: meta.post_facebook_reel(mp4, reel_caption, card["url"], caption))
             if as_reel else (lambda: meta.post_facebook(card["url"], caption))),
            ("x",
             (lambda: x.post_card(x_reel_caption, mp4=mp4)) if as_reel
             else (lambda: x.post_card(caption, jpeg=jpeg))),
        ]

    for name, fn in targets:
        if name == "x" and slot not in X_SLOTS:
            print(f"→ skipping x (slot {slot} is not one of X's 13 a day)")
            continue
        try:
            print(f"→ posting to {name}")
            post_id = fn()
            posted[name] = True
            print(f"  ok: {post_id}")
        except Exception as e:
            posted[name] = False
            failures.append(f"{name}: {e}")
            print(f"  FAILED: {e}")

    assets.update_card(card["id"], posted)

    if failures:
        # Non-zero exit so the Actions run is visibly red; the card is still
        # hosted and whatever succeeded stays published.
        sys.exit("\nFailed:\n" + "\n".join(f"  - {f}" for f in failures))
    print("\nDone.")


if __name__ == "__main__":
    main()
