# Reel audio

24-second excerpts, each filed under a mood: `epic`, `uplifting`, `driving`,
`calm`, `reflective`, `wonder`, `playful`, `tech`, `tense`. Quotes name their
mood in `quotes/bank.json`; for everything else `pipeline/moods.py` reads the
finished post and picks one. The track of that mood that has been quiet the
longest is used.

Meta has no way to attach music to a picture, and turns a lone video into a
Reel. So every Instagram post is a swipe post whose slides are 8-second still
videos, the music carrying on from slide to slide. Quotes and trending cards
get a second, text-only slide to make that possible. Facebook posts and X
carousels stay as pictures.

The music is by Kevin MacLeod (https://incompetech.com), licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Changes made: cut
to 24 seconds and levelled, then faded. The licence requires a
credit, so the caption carries one automatically. Don't remove it.

## Changing the music

1. Edit `sources.json` (mood, then track titles from incompetech.com).
2. Put the full mp3s in a folder outside the repo, named like
   `gymnopedie-no-1.mp3`.
3. Run `python tools/make_music.py <folder>`. It picks where each excerpt
   starts, levels it to -14 LUFS and rewrites `library.json`.

To drop a track you don't like, delete its file; the pipeline skips it.
To move one, change its `mood` in `library.json`.

## What not to use

Commercial or chart music. Instagram's own catalogue is not reachable through
the publishing API at all, and a copyrighted track baked into the file gets
the Reel auto-muted or removed by Content ID. The same video also goes to X,
which runs its own detection. The account takes the hit.

Pixabay has no music in its API either, only images and videos.
