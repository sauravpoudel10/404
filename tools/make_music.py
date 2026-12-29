"""Build the Reel music library: python tools/make_music.py <folder of mp3s>

Reads audio/sources.json (mood -> track titles from incompetech.com), finds
the best seven seconds of each full track in the folder, and writes them to
audio/ as levelled excerpts along with library.json, which is what
pipeline/video.py reads.

"Best" is measured, not heard. An excerpt has to start on a clear hit, get
going straight away, and hold up for its whole length. The energetic moods
want the loudest stretch, ideally one that has just kicked in; the quiet ones
want a full passage but not the climax.

Full tracks: https://incompetech.com/music/royalty-free/mp3-royaltyfree/<Title>.mp3
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg
import numpy as np

AUDIO = Path(__file__).resolve().parent.parent / "audio"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
RATE = 22050
HOP = 512
LENGTH = 7.6          # what is scored and levelled: a little over the Reel's 7s
KEEP = 24.4           # what is saved: three carousel slides' worth
TARGET_LUFS = -14.0   # what the platforms normalise to
PEAK_DB = -1.0
QUIET = {"calm", "reflective", "wonder"}


def slug(title: str) -> str:
    return re.sub(r"\W+", "-", title.lower()).strip("-")


def load(path: Path) -> np.ndarray:
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-ac", "1",
                          "-ar", str(RATE), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32)


def best_start(y: np.ndarray, quiet: bool) -> float:
    """Seconds into the track where the strongest excerpt begins."""
    n = (len(y) - 2048) // HOP
    window = np.hanning(2048)
    mags, rms = [], np.empty(n)
    for i in range(n):
        frame = y[i * HOP:i * HOP + 2048]
        mags.append(np.log1p(100 * np.abs(np.fft.rfft(frame * window))[:512]))
        rms[i] = np.sqrt(np.mean(frame ** 2))
    mags = np.asarray(mags)
    flux = np.concatenate([[0], np.maximum(np.diff(mags, axis=0), 0).sum(1)])
    flux /= flux.std() + 1e-9
    db = 20 * np.log10(rms + 1e-5)
    fps = RATE / HOP
    s = lambda sec: int(sec * fps)

    span, lead = s(LENGTH), s(1.5)
    whole = np.array([db[i:i + span].mean() for i in range(0, n - span)])
    if len(whole) < s(12):
        return 0.0
    # Middle of the road for quiet moods, near the top for the others.
    want = np.percentile(whole, 70 if quiet else 97)
    best, at = -1e9, 0
    for i in range(s(3), min(len(whole) - s(4), n - s(KEEP + 0.5))):
        if flux[i] < 1.0 or flux[i] < flux[max(0, i - 4):i + 5].max():
            continue
        part = db[i:i + span]
        opening = db[i + 2:i + s(0.7)].mean() - whole[i]      # no slow start
        lift = np.clip(db[i:i + lead].mean() - db[i - lead:i].mean(), 0, 8)
        dip = whole[i] - np.percentile(part, 8)               # no dead air
        score = (-abs(whole[i] - want) * 1.2 + min(opening, 0) * 0.8
                 + lift * (0.15 if quiet else 0.6)
                 - max(dip - 9, 0) * 0.5 + min(flux[i], 5) * 0.5)
        if score > best:
            best, at = score, i
    # The frame's energy arrives in its second half; step back just enough
    # to keep the whole attack.
    peak = at * HOP + 1024
    return max(0.0, peak / RATE - 0.045)


def loudness(path: Path, start: float) -> float:
    err = subprocess.run([FFMPEG, "-ss", f"{start:.3f}", "-t", str(LENGTH), "-i",
                          str(path), "-af", "ebur128", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", err)[-1])


def main():
    folder = Path(sys.argv[1])
    sources = json.loads((AUDIO / "sources.json").read_text(encoding="utf-8"))
    tracks = []
    for mood, titles in sources.items():
        for title in titles:
            src = folder / f"{slug(title)}.mp3"
            if not src.is_file():
                print(f"  missing {src.name}")
                continue
            start = best_start(load(src), mood in QUIET)
            gain = TARGET_LUFS - loudness(src, start)
            out = f"{mood}-{slug(title)}.m4a"
            subprocess.run(
                [FFMPEG, "-v", "error", "-y", "-ss", f"{start:.3f}", "-t",
                 str(KEEP), "-i", str(src), "-map_metadata", "-1", "-vn", "-af",
                 f"volume={gain:.2f}dB,alimiter=limit={10 ** (PEAK_DB / 20):.3f}"
                 ":level=disabled:attack=3:release=80",
                 "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                 str(AUDIO / out)], check=True)
            tracks.append({"file": out, "title": title, "artist": "Kevin MacLeod",
                           "mood": mood, "license": "CC BY 4.0",
                           "start": round(start, 2)})
            print(f"  {mood:11} {title:28} from {start:6.1f}s {gain:+.1f}dB")
    (AUDIO / "library.json").write_text(
        json.dumps({"tracks": tracks}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8", newline="\n")
    print(f"{len(tracks)} excerpts")


if __name__ == "__main__":
    main()
