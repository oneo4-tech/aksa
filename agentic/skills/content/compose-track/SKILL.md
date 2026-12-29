---
name: compose-track
description: Use at a track's idea or recording stage, from music-producer, or when the owner asks to write a track's brief, approve its lyrics, render it, or refine a version. Writes videos/<n>/brief.yaml from the owner's guided choices within the channel style, records approved original lyrics for a vocal track, renders the track with Lyria 4 into videos/<n>/versions/v<k>.wav, and refines a version with edit turns, reporting each request's cost.
---

# Compose track

## Inputs and prerequisites

- The channel and `#<n>`, a content issue of content type `track` filed by `content_issue.py new`, so `videos/<n>/` exists (from `music-producer`). No channel or issue: ask the owner which.
- Written below: `T` for `uv run agentic/skills/content/compose-track/scripts/track.py`, `TK` for `uv run --env-file .env agentic/skills/content/compose-track/scripts/track.py` (the paid commands), and `W` for the workspace `.projects/content/yt-<channel>/`. Commands, arguments, and file formats are in `scripts/track.py`'s docstring and `docs/scripts.md`.
- The channel, checked with `uv run agentic/scripts/youtube_channel.py check <channel>`; exit 2: show its message and stop. It must be of kind `music`; `T` refuses another kind (exit 2). Read the style guide sections `Sound`, `Arrangement`, `Prompt rules`, and `Lyrics`, and `channel.yaml` `style` (bpm, minutes, traits, keys, moods, arcs, leads) and `blocked_names`.
- The owner's choices for a brief: BPM, key, mood, energy arc, lead focus, and instrumental or vocal, each from the channel `style`. Missing: ask the owner, listing the allowed values.
- `GEMINI_API_KEY` in `.env` for `render` and `edit` only; never print or copy it. Missing (exit 1 before any request): ask the owner to add it and report blocked.

## Procedure

1. **Brief:** `T brief <channel> <n> --bpm <bpm> --key "<key>" --mood <mood> --arc "<arc>" --lead <lead>`, adding `--vocal` for a vocal track. It writes `W/videos/<n>/brief.yaml` (choices, traits, an arrangement of 16 and 32 bar sections with start times, its bars and seconds) and prints its path, bars, and seconds. Exit 2 names each choice outside the style or an arrangement outside `style.minutes`: show it and ask the owner for another choice. Writing again replaces the brief.
2. **Lyrics, vocal track only:** draft original lyrics into `W/videos/<n>/lyrics.md` under the style guide's `Lyrics` section: no lines from existing songs, no artist names, no imitation of a real voice. Show them to the owner. Only on the owner's explicit yes to the lyrics as they stand: `T lyrics <channel> <n> --approve`. Any later change to the file clears the approval; run `T lyrics <channel> <n>` to see whether the current file is approved, and ask again after a change.
3. **Render:** name the cost first, USD 0.10 for the request, then `TK render <channel> <n>`. The prompt holds the brief's traits, choices, and arrangement timestamps only, never an artist name; an instrumental brief sends no lyrics. It writes the next `W/videos/<n>/versions/v<k>.wav` byte for byte, so its C2PA metadata stays, and appends the request to `W/videos/<n>/render.json`. Report the version, its length, and the cost.
4. **Refine on the owner's notes:** name the cost, USD 0.10 per edit turn, then `TK edit <channel> <n> --from v<k> --kind section|stem|extend --note "<note>"`. Write the note in plain text naming its target: a `M:SS` window or named section for `section`, one stem for `stem`, the added part for `extend`; describe traits, never artists. It writes the next version and never overwrites one. An edit needs the version's interaction, which Lyria keeps 55 days on the paid tier; past that, render again from the brief.
5. **Handle the exit code** of each command:
   - 0: written; report it.
   - 1: a Gemini or file error, or the key missing: show the message and report blocked.
   - 2: bad input (a choice outside the style, a missing brief or lyrics file, a `--from` version with no file or logged interaction): fix the input and rerun.
   - 3: refused (a blocked name, unapproved lyrics, audio outside `style.minutes`): change the brief, lyrics, or note with the owner; never work around the check. A refused length is logged as billed.
   - 4: blocked (HTTP 429 quota or a Lyria content block): earlier versions are untouched; report the step to rerun, later or after changing the brief or note, and stop.

## Output

The brief's path, bars, and seconds; whether the lyrics are approved; each version written with its length; and the cost of every request in this session with the track's total from `render.json`. Report a blocked or refused command with its message and the step to rerun.

## Constraints

- Prompts, notes, and lyrics describe style traits, never artist, label, or track names (D-050); a `blocked_names` refusal is final until the text changes.
- A vocal track renders only with original lyrics the owner approved as they stand; never approve lyrics on the owner's behalf.
- Keep every version and `render.json`; never delete, overwrite, or re-encode `versions/v<k>.wav`, the master holding the C2PA metadata.
- Every render and edit is a paid request, USD 0.10 each: name the cost before it and report it after.
- Never passes a gate, moves a stage, or edits labels or the body; `C` and `music-producer` own those (D-047).

## Done when

- `W/videos/<n>/brief.yaml` exists and `T brief` exited 0 for it.
- For a vocal track, `T lyrics <channel> <n>` reports the lyrics approved before any render.
- Each render or edit asked for left a new `versions/v<k>.wav` with its `render.json` entry, or was reported refused or blocked with its rerun step; no earlier version changed.
- The cost of every request was reported.
