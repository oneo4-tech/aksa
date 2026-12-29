---
name: make-track-video
description: Use at a track's editing or packaging stage, from music-producer, or when the owner asks to make or redo a track's background, video, or upload hand-over. Generates the 1920x1080 background art only on the owner's yes with its cost named, renders videos/<n>/render/final.mp4 with an audio-reactive visualizer and the track name for the track's full length, and writes videos/<n>/handover.md for the owner's upload; uploads nothing.
---

# Make track video

## Inputs and prerequisites

- The channel and `#<n>`, a content issue of content type `track` (from `music-producer`). No channel or issue: ask the owner which.
- Written below: `V` for `uv run agentic/skills/content/make-track-video/scripts/visual.py`, `VK` for `uv run --env-file .env agentic/skills/content/make-track-video/scripts/visual.py` (the paid `art`), and `W` for the workspace `.projects/content/yt-<channel>/`. Commands, arguments, and file formats are in `scripts/visual.py`'s docstring and `docs/scripts.md`.
- The channel, checked with `uv run agentic/scripts/youtube_channel.py check <channel>`; exit 2: show its message and stop. Read the style guide sections `Visual style` and `Metadata`, and `channel.yaml` `palette`, `title_max`, `banned_phrases`, and `blocked_names`.
- From `compose-track`: `W/videos/<n>/brief.yaml` and the approved version `W/videos/<n>/versions/v<k>.wav`. Missing (exit 2): route the track back to `compose-track`.
- The version to use and the track's title, from the owner; missing: ask. Propose a title that follows the style guide's `Metadata` section.
- Google Chrome, `ffmpeg`, `ffprobe`, and the Space Grotesk font file, as the README's Setup lists; missing: ask the owner to install them and report blocked.
- `GEMINI_API_KEY` in `.env` only for a new background image; never print or copy it.

## Procedure

1. **Background:** `V art <channel> <n>`. Exit 0: the cached `W/videos/<n>/art/background.png` is reused at no cost. Exit 3 for a new image: stderr names its cost, about USD 0.07; ask the owner's yes for this track with that cost named, and only on that yes run `VK art <channel> <n> --approve`. It writes `art/background.png` at 1920x1080 and `art.json` with the prompt and cost; report the cost.
2. **Video:** `V video <channel> <n> --version v<k> --title "<title>"`. Local, no request. It computes per-frame band energies into `bands.json`, steps the visualizer frame by frame in Chrome, and muxes the WAV into `W/videos/<n>/render/final.mp4`, 1920x1080, for the track's full length. It takes about 9 minutes for a 4-minute track: run it with a long timeout or in the background and wait for its exit. The script fills `references/visualizer.html` itself; read that file only when the owner asks to change how the visualizer looks or a frame looks wrong.
3. **Hand-over:** `V handover <channel> <n>`. Local, no request, uploads nothing. It writes `W/videos/<n>/handover.md` with the video path, the master WAV to keep, the title from the video's run, a description with the AI-generated note, and the YouTube Studio steps (set Altered or synthetic content to Yes, do not monetize). Show it to the owner.
4. **Handle the exit code** of each command:
   - 0: written or reused; report it.
   - 1: a Gemini, ffmpeg, Chrome, font, or file error, or the key missing: show the message and report blocked.
   - 2: bad input (a missing brief, version, background, or rendered video, an empty title): run the missing step first, or route back to `compose-track` for a missing version.
   - 3: refused (a blocked name, a new image without the owner's yes, a title too long or with a banned phrase, a blocked name or banned phrase in the hand-over): change the title or brief with the owner; never work around the check.
   - 4: blocked (HTTP 429 quota or a Gemini content block): nothing written; report the command to rerun, later or after changing the brief, and stop.

## Output

The background (generated with its cost, or reused), `render/final.mp4` with its size, frames, and seconds, and `handover.md` with its title; or the refused or blocked command with its message and the step to rerun.

## Constraints

- A new background is paid only on the owner's yes for this track, with its cost named first; never pass `--approve` without it.
- Uploads, publishes, and schedules nothing on YouTube; the owner uploads from the hand-over and sets the AI-use disclosure (D-050).
- Keep the master WAV untouched; the MP4 does not carry its C2PA metadata.
- Titles and descriptions name no artist and no banned phrase.
- Never passes a gate, moves a stage, or edits labels or the body; `C` and `music-producer` own those (D-047).

## Done when

- `W/videos/<n>/art/background.png` exists, generated on the owner's yes with its cost reported, or reused.
- `W/videos/<n>/render/final.mp4` exists from a `V video` run that exited 0 for the approved version.
- `W/videos/<n>/handover.md` exists from a `V handover` run that exited 0, and nothing was uploaded.
