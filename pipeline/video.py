"""Turn a square card into a vertical Reel video.

Instagram Reels are video-only: a JPEG cannot be posted as a Reel no matter
what you set media_type to. To reach the Reels tab a clip must be H.264 MP4,
between 5 and 90 seconds, and 9:16 — anything else silently publishes as an
ordinary video post instead.

The card stays 1080x1080 and untouched. It's centered on a blurred, zoomed
copy of itself to fill 1080x1920, then held as a still for the duration.
ffmpeg comes from the imageio-ffmpeg wheel rather than a system install, so
this behaves identically on Windows and on the Actions runner.
"""

import io
import json
import random
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageEnhance, ImageFilter

from . import config

REEL_W, REEL_H = 1080, 1920
DURATION = 7          # inside the 5-90s window Reels requires
FPS = 30
BLUR_RADIUS = 45
BACKDROP_DIM = 0.55   # darken the backdrop so the card stays dominant

# The music is a small library of excerpts, each filed under a mood in
# audio/library.json. Every quote in the bank names the mood it wants, so a
# line about courage gets something epic and a joke gets something light.
# The excerpts were cut to start on a strong beat and levelled beforehand
# (tools/make_music.py), so nothing here has to guess at a good moment.
#
# Use only music you are licensed for. Instagram's own catalogue is NOT
# reachable through the publishing API, and a commercial track baked into
# the file gets the Reel auto-muted or pulled by Content ID. These are all
# CC BY 4.0, which requires the credit that `credit()` returns.
AUDIO_DIR = config.ROOT / "audio"
LIBRARY = AUDIO_DIR / "library.json"
DEFAULT_MOOD = "driving"
FADE_IN = 0.03       # the excerpt opens on a hit; only take the click off it
FADE_OUT = 1.1
CEILING = "alimiter=limit=0.84:level=disabled"   # headroom for the AAC encode

# Carousel slides. Meta offers no way to put music on a picture, so each slide
# goes up as a still video and Instagram plays it as the reader lands on it.
SLIDE_SECONDS = 8
SEGMENTS = 3         # an excerpt is 24s: each slide carries on from the last


def build_frame(card_jpeg: bytes) -> Image.Image:
    """Compose the 9:16 frame: blurred backdrop + the card centered."""
    card = Image.open(io.BytesIO(card_jpeg)).convert("RGB")

    # Scale the card up until it covers the taller frame, crop to fill.
    scale = max(REEL_W / card.width, REEL_H / card.height)
    backdrop = card.resize(
        (round(card.width * scale), round(card.height * scale)), Image.LANCZOS
    )
    left = (backdrop.width - REEL_W) // 2
    top = (backdrop.height - REEL_H) // 2
    backdrop = backdrop.crop((left, top, left + REEL_W, top + REEL_H))
    backdrop = backdrop.filter(ImageFilter.GaussianBlur(BLUR_RADIUS))
    backdrop = ImageEnhance.Brightness(backdrop).enhance(BACKDROP_DIM)

    backdrop.paste(card, (0, (REEL_H - card.height) // 2))
    return backdrop


def pick_track(mood: str | None = None, history: list[dict] = ()) -> dict | None:
    """The track for this mood that has been quiet the longest.

    `history` is the manifest's list; a Reel's entry carries the `track` it
    used. None means there is no library, and the Reel gets silence.
    """
    try:
        tracks = json.loads(LIBRARY.read_text(encoding="utf-8"))["tracks"]
    except (OSError, ValueError, KeyError):
        return None
    tracks = [t for t in tracks if (AUDIO_DIR / t["file"]).is_file()]
    fits = ([t for t in tracks if t["mood"] == (mood or DEFAULT_MOOD)]
            or [t for t in tracks if t["mood"] == DEFAULT_MOOD] or tracks)
    if not fits:
        return None
    used: dict[str, str] = {}
    for h in history:
        if h.get("track"):
            used[h["track"]] = max(used.get(h["track"], ""), h["seen_at"])
    random.shuffle(fits)
    return min(fits, key=lambda t: used.get(t["file"], ""))


def credit(track: dict, site: bool = True) -> str:
    """The attribution line the licence asks for.

    `site` adds where the track is from. Leave it off on X, which reads a
    bare domain as a link and bills the post thirteen times over.
    """
    where = " (incompetech.com)" if site else ""
    return f"Music: \u201c{track['title']}\u201d by {track['artist']}{where}, {track['license']}, excerpt"


def render_slides(jpegs: list[bytes], track: dict) -> list[bytes]:
    """Each slide as an MP4 at its own size, the music running on across them.

    Text has to stay as sharp as the picture version, hence the low CRF.
    """
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        still, clip = Path(tmp) / "slide.jpg", Path(tmp) / "slide.mp4"
        for i, jpeg in enumerate(jpegs):
            still.write_bytes(jpeg)
            _ffmpeg(["-loop", "1", "-framerate", str(FPS), "-i", str(still),
                     "-ss", str((i % SEGMENTS) * SLIDE_SECONDS),
                     "-i", str(AUDIO_DIR / track["file"]),
                     "-af", (f"afade=t=in:st=0:d={FADE_IN if i == 0 else 0.25},"
                             f"afade=t=out:st={SLIDE_SECONDS - 0.7}:d=0.7,{CEILING},apad"),
                     "-t", str(SLIDE_SECONDS),
                     "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                     "-vf", "scale=out_color_matrix=bt709", "-colorspace", "bt709",
                     "-c:v", "libx264", "-preset", "medium", "-crf", "15",
                     "-tune", "stillimage", "-pix_fmt", "yuv420p",
                     "-movflags", "+faststart", str(clip)])
            out.append(clip.read_bytes())
    return out


def _ffmpeg(args: list[str]) -> None:
    proc = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", *args],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed:\n{proc.stderr[-1500:]}")


def render_reel(card_jpeg: bytes, track: dict | None = None) -> bytes:
    """Return an H.264 MP4 of the card, ready for Instagram Reels."""
    frame = build_frame(card_jpeg)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        still, out = tmp / "frame.png", tmp / "reel.mp4"
        frame.save(still)

        cmd = ["-loop", "1", "-framerate", str(FPS), "-i", str(still)]

        if track is not None:
            print(f"  music: {track['title']} ({track['mood']})")
            cmd += ["-i", str(AUDIO_DIR / track["file"]),
                    "-af", (f"afade=t=in:st=0:d={FADE_IN},"
                            f"afade=t=out:st={DURATION - FADE_OUT}:d={FADE_OUT},"
                            f"{CEILING},apad"),
                    "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
        else:
            # Instagram has historically rejected videos with no audio stream
            # at all, so there is always one; it just may be silence.
            cmd += ["-f", "lavfi",
                    "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
                    "-c:a", "aac", "-b:a", "64k", "-ar", "48000", "-ac", "2"]

        cmd += ["-t", str(DURATION),
                "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                "-pix_fmt", "yuv420p",          # required for broad playback
                "-movflags", "+faststart",      # metadata first, so IG can stream it
                "-shortest", str(out)]

        _ffmpeg(cmd)
        return out.read_bytes()
