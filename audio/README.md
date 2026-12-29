# Reel audio

Seven-second excerpts, each filed under a mood: `epic`, `uplifting`,
`driving`, `calm`, `reflective`, `wonder`, `playful`. Every quote in
`quotes/bank.json` names the mood it wants, and `pipeline/video.py` plays the
track of that mood that has been quiet the longest. A trending Reel uses
`driving`.

The music is by Kevin MacLeod (https://incompetech.com), licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Changes made: cut
to 7.6 seconds and levelled, then faded in the Reel. The licence requires a
credit, so the Reel's caption carries one automatically. Don't remove it.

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
