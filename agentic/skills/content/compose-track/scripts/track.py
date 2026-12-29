"""Compose a music channel's track: write its brief, approve its lyrics, and render it with Lyria 4.

Usage: uv run agentic/skills/content/compose-track/scripts/track.py brief CHANNEL N
         --bpm BPM --key KEY --mood MOOD --arc ARC --lead LEAD [--vocal]
       uv run agentic/skills/content/compose-track/scripts/track.py lyrics CHANNEL N [--approve]
       uv run --env-file .env agentic/skills/content/compose-track/scripts/track.py render CHANNEL N
       uv run --env-file .env agentic/skills/content/compose-track/scripts/track.py edit CHANNEL N
         --from V<K> --kind section|stem|extend --note TEXT

brief: loads the channel (youtube_channel.py, kind music) and holds each choice to its
channel.yaml style: bpm inside style.bpm (low and high included), key in style.keys, mood
in style.moods, arc in style.arcs, lead in style.leads; --vocal marks a vocal track
(instrumental without it). Writes videos/<N>/brief.yaml in the channel workspace:

  choices:     {bpm, key, mood, arc, lead, vocal}
  traits:      style.traits, the sound every prompt describes
  arrangement: ARRANGEMENT as a list of {section, bars, start}, start in seconds from 0
  bars:        the arrangement's bars
  seconds:     its length at the chosen bpm, bars * 4 beats * 60 / bpm, to 0.1 s

and prints its path, bars, and seconds as JSON. The arrangement is the channel-independent
progressive house form below, in 16 and 32 bar phrases; its length must fall inside
style.minutes, else the brief is refused. A brief written again replaces the earlier one.

lyrics: a vocal track's original lyrics live in videos/<N>/lyrics.md, apart from the brief,
so a brief written again keeps them. --approve records the owner's approval as the sha256
of the file in videos/<N>/lyrics.json; any later change to the file clears it. Prints the
lyrics path and whether the file as it stands is approved.

render: one Lyria 4 request (Gemini Interactions API, POST INTERACTIONS, model MODEL, WAV
output) whose prompt holds only the brief's choices, traits, and arrangement timestamps
([m:ss - m:ss] section), then "Instrumental only, no vocals." or, for a vocal brief, the
approved lyrics. Refused before any request: a channel blocked_names entry in the brief or
lyrics (whole words, any case, with or without diacritics), or a vocal brief whose lyrics
are not approved as they stand. The key is GEMINI_API_KEY, read from .env by uv run
--env-file .env and never printed; a missing key stops before any request. The returned
WAV is written byte for byte, C2PA metadata kept, to videos/<N>/versions/v<K>.wav, K the
next number, unless its length (from the WAV header) falls outside style.minutes: then no
version is kept. Each billed request appends {kind, model, cost_usd, time, version,
interaction} (interaction the response id; refused, for a refused length) to
videos/<N>/render.json; prints the entry, file, and seconds as JSON. Earlier versions are
never touched.

edit: one Lyria 4 edit turn on version V<K>: the render request plus previous_interaction_id,
the interaction render.json logs for V<K> (the server keeps it, 55 days on the paid tier).
The note names its target in plain text (a M:SS window or named section, one stem, or an
extension), framed by --kind as EDITS gives. Refused before any request: a blocked name in
the note; bad input: V<K> with no file or no logged interaction id. The answer is kept and
logged as render's, with kind the edit kind, from, and note, and never overwrites a version.

Exit codes: 0 written, 1 a Gemini or file error or the key missing, 2 bad input (an
invalid or non-music channel, a track folder not filed by content_issue.py new, a choice
outside the style, an arrangement outside style.minutes, a missing brief or lyrics file,
an edit's version with no file or interaction id),
3 refused (a blocked name, unapproved lyrics, audio outside style.minutes), 4 blocked
(HTTP 429 quota or a Lyria content block; rerun the named step later or after changing
the brief or note).
"""

import argparse
import base64
import binascii
import datetime
import hashlib
import io
import json
import os
import re
import shlex
import sys
import unicodedata
import urllib.error
import urllib.request
import wave
from collections.abc import Callable
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(REPO_ROOT / "agentic" / "scripts"))
import youtube_channel

INTERACTIONS = "https://generativelanguage.googleapis.com/v1beta/interactions"
API_REVISION = "2026-05-20"
MODEL = "lyria-4"
COST_USD = 0.10  # per Lyria 4 request, each edit turn included; blocked requests are not billed
KEY_VARIABLE = "GEMINI_API_KEY"
TIMEOUT_SECONDS = 300
# Lyria's block codes: a request refused for its content, not billed (music-generation docs, Safety).
BLOCK_CODES = ["prohibited_content", "recitation", "safety", "blocklist", "content_blocked"]
BEATS_PER_BAR = 4
# Intro, a build into the breakdown, the breakdown, a build into the drop, the drop, and the outro: 128 bars,
# about 4 minutes at 120 to 124 BPM.
ARRANGEMENT = [("intro", 16), ("build", 16), ("breakdown", 32), ("build", 16), ("drop", 32), ("outro", 16)]
CHOICES = {"key": "keys", "mood": "moods", "arc": "arcs", "lead": "leads"}  # choice -> its style list
# Each edit kind's turn text: Lyria 4 takes the target (a M:SS window, a named section, one stem) in the prompt
# text, one stem change per turn, and keeps the rest when asked (music-generation docs, multi-turn editing).
EDITS = {
    "section": "{note} Keep everything outside that section identical.",
    "stem": "Change one stem only: {note} Keep every other stem unchanged.",
    "extend": "{note} Keep the existing song intact.",
}


class BadInput(Exception):
    """A choice or arrangement the channel's style refuses, or a missing brief or lyrics file: exit 2."""


class Refused(Exception):
    """A render the rules refuse: a blocked name, unapproved lyrics, or audio outside the minutes range: exit 3."""


class ApiError(Exception):
    """Gemini failed or answered without audio, or the key is missing: exit 1. The message never holds the key."""


class Blocked(ApiError):
    """Gemini's quota (HTTP 429) or a content block: exit 4, rerun the step later or after changing the brief."""


def seconds(bars: int, bpm: int) -> float:
    return bars * BEATS_PER_BAR * 60 / bpm


def choice_problems(style: dict, bpm: int, picks: dict[str, str]) -> list[str]:
    """Every choice outside the style, as 'choice: problem'."""
    low, high = style["bpm"]
    problems = [] if low <= bpm <= high else [f"bpm: {bpm} is outside {low} to {high}"]
    for choice, field in CHOICES.items():
        if picks[choice] not in style[field]:
            problems.append(f"{choice}: {picks[choice]!r} is not one of {', '.join(style[field])}")
    return problems


def arrangement(bpm: int, minutes: list) -> list[dict]:
    """ARRANGEMENT timed at bpm, or BadInput when its length falls outside minutes."""
    total = seconds(sum(bars for _, bars in ARRANGEMENT), bpm)
    low, high = minutes
    if not low * 60 <= total <= high * 60:
        raise BadInput(f"arrangement: {total:.1f} s at {bpm} BPM is outside style.minutes {low} to {high} minutes")
    sections, bar = [], 0
    for section, bars in ARRANGEMENT:
        sections.append({"section": section, "bars": bars, "start": round(seconds(bar, bpm), 1)})
        bar += bars
    return sections


def write_brief(channel: youtube_channel.Channel, number: int, bpm: int, picks: dict[str, str], vocal: bool) -> Path:
    if channel.kind != "music":
        raise BadInput(f"channel {channel.name} is a {channel.kind} channel; a track brief needs a music channel")
    folder = channel.workspace / "videos" / str(number)
    if not folder.is_dir():
        raise BadInput(f"videos/{number}/: no track folder; file the track with content_issue.py new first")
    style = channel.config["style"]
    if problems := choice_problems(style, bpm, picks):
        raise BadInput("\n  ".join(["choices outside the channel style:", *problems]))
    sections = arrangement(bpm, style["minutes"])
    bars = sum(s["bars"] for s in sections)
    brief = {
        "choices": {"bpm": bpm, **picks, "vocal": vocal},
        "traits": style["traits"],
        "arrangement": sections,
        "bars": bars,
        "seconds": round(seconds(bars, bpm), 1),
    }
    path = folder / "brief.yaml"
    path.write_text(yaml.safe_dump(brief, sort_keys=False, allow_unicode=True))
    return path


def plain(text: str) -> str:
    """text casefolded without diacritics, so Böhmer and BOHMER compare equal."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()


def blocked_in(text: str, names: list[str]) -> list[str]:
    """Each blocked name text holds as whole words, in any case, with or without diacritics."""
    text = plain(text)
    return [name for name in names if re.search(rf"(?<!\w){re.escape(plain(name))}(?!\w)", text)]


def timestamp(at: float) -> str:
    whole = round(at)
    return f"{whole // 60}:{whole % 60:02d}"


def prompt(brief: dict, lyrics: str | None) -> str:
    """The Lyria prompt from the brief's choices, traits, and arrangement timestamps; lyrics only for a vocal brief."""
    choices = brief["choices"]
    sections = brief["arrangement"]
    ends = [s["start"] for s in sections[1:]] + [brief["seconds"]]
    lines = [
        (
            f"A {timestamp(brief['seconds'])} long track at {choices['bpm']} BPM in {choices['key']}, "
            f"{choices['mood']} mood, energy arc: {choices['arc']}, lead focus: {choices['lead']}."
        ),
        "Sound: " + "; ".join(brief["traits"]) + ".",
        "Structure:",
        *(
            f"[{timestamp(s['start'])} - {timestamp(end)}] {s['section']} ({s['bars']} bars)"
            for s, end in zip(sections, ends, strict=True)
        ),
    ]
    if lyrics is None:
        lines.append("Instrumental only, no vocals.")
    else:
        lines += [
            "Vocals: an original voice singing these original lyrics, not imitating any real singer.",
            "",
            lyrics.strip(),
        ]
    return "\n".join(lines)


def request_body(text: str, previous: str | None = None) -> dict:
    """A Lyria 4 request for WAV; previous, the interaction id an edit turn continues (stored server-side)."""
    body = {"model": MODEL, "input": text, "response_format": {"type": "audio", "mime_type": "audio/wav"}}
    return body | {"previous_interaction_id": previous} if previous else body


def http_error(status: int, body: bytes) -> ApiError:
    """The error for an HTTP failure: Blocked for the quota (429) or a content block, else ApiError."""
    try:
        error = json.loads(body)["error"]
        detail = f"{error.get('code')}: {error.get('message')}"
    except (ValueError, KeyError, TypeError, AttributeError):
        detail = body.decode(errors="replace")[:400]
    blocked = status == 429 or any(code in detail.casefold() for code in BLOCK_CODES)
    return (Blocked if blocked else ApiError)(f"HTTP {status}: {detail}")


def audio_from(response: dict) -> bytes:
    """The WAV bytes of a response's last audio output; Blocked for a failed (blocked) interaction."""
    if isinstance(response, dict) and response.get("status") == "failed":
        errors = response.get("errors") or [{}]
        raise Blocked("; ".join(f"{e.get('code')}: {e.get('message')}" for e in errors))
    try:
        parts = [
            part
            for step in response["steps"]
            if step.get("type") == "model_output"
            for part in step.get("content", [])
            if part.get("type") == "audio"
        ]
        return base64.b64decode(parts[-1]["data"], validate=True)
    except (KeyError, IndexError, TypeError, AttributeError, binascii.Error):
        raise ApiError("Gemini answered without audio") from None


def duration(data: bytes) -> float:
    """The WAV's length in seconds from its header."""
    try:
        with wave.open(io.BytesIO(data)) as audio:
            return audio.getnframes() / audio.getframerate()
    except (wave.Error, EOFError, ZeroDivisionError):
        raise ApiError("Gemini answered with audio that is not a PCM WAV") from None


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


# Thin shell: Gemini and the track files.

Post = Callable[[dict, str], dict]


def gemini(body: dict, key: str) -> dict:
    """One Interactions API call. The key goes only in the request header."""
    headers = {"Content-Type": "application/json", "Api-Revision": API_REVISION, "x-goog-api-key": key}
    request = urllib.request.Request(INTERACTIONS, json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise http_error(error.code, error.read()) from None
    except (urllib.error.URLError, TimeoutError) as error:
        raise ApiError(str(getattr(error, "reason", error))) from None
    except json.JSONDecodeError:
        raise ApiError("answer is not JSON") from None


def track_folder(channel: youtube_channel.Channel, number: int) -> Path:
    if channel.kind != "music":
        raise BadInput(f"channel {channel.name} is a {channel.kind} channel; a track needs a music channel")
    folder = channel.workspace / "videos" / str(number)
    if not folder.is_dir():
        raise BadInput(f"videos/{number}/: no track folder; file the track with content_issue.py new first")
    return folder


def read_lyrics(folder: Path) -> str:
    try:
        lyrics = (folder / "lyrics.md").read_text()
    except FileNotFoundError:
        raise BadInput(f"videos/{folder.name}/lyrics.md: no lyrics; write the original lyrics there") from None
    if not lyrics.strip():
        raise BadInput(f"videos/{folder.name}/lyrics.md: empty")
    return lyrics


def approved(folder: Path, lyrics: str) -> bool:
    """Whether lyrics are the ones the owner approved: any change since clears the approval."""
    try:
        return json.loads((folder / "lyrics.json").read_text()).get("sha256") == digest(lyrics)
    except (FileNotFoundError, json.JSONDecodeError, AttributeError):
        return False


def approve_lyrics(folder: Path) -> dict:
    lyrics = read_lyrics(folder)
    record = {"sha256": digest(lyrics), "approved": now()}
    (folder / "lyrics.json").write_text(json.dumps(record, indent=1) + "\n")
    return record


def read_brief(folder: Path) -> dict:
    try:
        return yaml.safe_load((folder / "brief.yaml").read_text())
    except FileNotFoundError:
        raise BadInput(f"videos/{folder.name}/brief.yaml: no brief; write it with track.py brief first") from None
    except yaml.YAMLError as error:
        raise BadInput(f"videos/{folder.name}/brief.yaml: not valid YAML ({error})") from None


def read_log(folder: Path) -> list[dict]:
    path = folder / "render.json"
    return json.loads(path.read_text()) if path.exists() else []


def log(folder: Path, entry: dict) -> None:
    (folder / "render.json").write_text(json.dumps([*read_log(folder), entry], indent=1) + "\n")


def keep(channel: youtube_channel.Channel, folder: Path, response: dict, entry: dict) -> dict:
    """Writes response's WAV as the next version, byte for byte, unless its length falls outside style.minutes;
    logs entry, the billed request, with the version and the interaction id either way."""
    data = audio_from(response)
    length = duration(data)
    entry |= {"version": None, "interaction": response.get("id")}
    low, high = channel.config["style"]["minutes"]
    if not low * 60 <= length <= high * 60:
        entry["refused"] = f"{length:.1f} s is outside style.minutes {low} to {high} minutes"
        log(folder, entry)
        raise Refused(f"{entry['kind']}: {entry['refused']}; no version kept, try again")
    versions = folder / "versions"
    versions.mkdir(exist_ok=True)
    taken = [int(m[1]) for p in versions.glob("v*.wav") if (m := re.fullmatch(r"v(\d+)\.wav", p.name))]
    entry["version"] = f"v{max(taken, default=0) + 1}"
    (versions / f"{entry['version']}.wav").write_bytes(data)
    log(folder, entry)
    return entry | {"file": f"videos/{folder.name}/versions/{entry['version']}.wav", "seconds": round(length, 1)}


def need_key(key: str | None) -> None:
    if not key:
        raise ApiError(f"{KEY_VARIABLE} is not set: put it in .env and run with uv run --env-file .env")


def render(channel: youtube_channel.Channel, number: int, key: str | None, post: Post) -> dict:
    """Checks the brief and lyrics, requests one Lyria 4 render, and writes the next version; its log entry."""
    folder = track_folder(channel, number)
    brief = read_brief(folder)
    vocal = brief["choices"]["vocal"]
    lyrics = read_lyrics(folder) if vocal else None
    names = channel.config["blocked_names"]
    text = prompt(brief, lyrics)
    in_lyrics = blocked_in(lyrics or "", names)
    found = [f"brief.yaml names {name}" for name in blocked_in(text, names) if name not in in_lyrics]
    found += [f"lyrics.md names {name}" for name in in_lyrics]
    if found:
        raise Refused("blocked names, describe the sound instead:\n  " + "\n  ".join(found))
    if vocal and not approved(folder, lyrics):
        raise Refused(
            f"videos/{number}/lyrics.md is not approved as it stands; the owner approves it with "
            f"track.py lyrics {channel.name} {number} --approve"
        )
    need_key(key)
    response = post(request_body(text), key)
    return keep(channel, folder, response, {"kind": "render", "model": MODEL, "cost_usd": COST_USD, "time": now()})


def edit(
    channel: youtube_channel.Channel, number: int, source: str, kind: str, note: str, key: str | None, post: Post
) -> dict:
    """One Lyria 4 edit turn on version source, chained by its logged interaction id; writes the next version."""
    folder = track_folder(channel, number)
    if not (folder / "versions" / f"{source}.wav").is_file():
        raise BadInput(f"videos/{number}/versions/{source}.wav: no such version")
    interaction = next((e.get("interaction") for e in read_log(folder) if e.get("version") == source), None)
    if not interaction:
        raise BadInput(f"{source}: render.json keeps no interaction id for it, so it cannot be edited; render again")
    if found := blocked_in(note, channel.config["blocked_names"]):
        raise Refused("blocked names in the note, describe the sound instead:\n  " + "\n  ".join(found))
    need_key(key)
    response = post(request_body(EDITS[kind].format(note=note), interaction), key)
    entry = {"kind": kind, "from": source, "note": note, "model": MODEL, "cost_usd": COST_USD, "time": now()}
    return keep(channel, folder, response, entry)


def main(argv: list[str] | None = None, post: Post = gemini, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    brief = commands.add_parser("brief", help="write the track brief from the owner's choices")
    lyrics = commands.add_parser("lyrics", help="show or record the owner's approval of videos/<n>/lyrics.md")
    render_ = commands.add_parser("render", help="render the next version with Lyria 4 from the brief")
    edit_ = commands.add_parser("edit", help="refine a version with one Lyria 4 edit turn into the next version")
    for command in (brief, lyrics, render_, edit_):
        command.add_argument("channel")
        command.add_argument("number", type=int, help="the track's content issue number")
    brief.add_argument("--bpm", type=int, required=True)
    for choice in CHOICES:
        brief.add_argument(f"--{choice}", required=True)
    brief.add_argument("--vocal", action="store_true", help="a vocal track; instrumental without it")
    lyrics.add_argument("--approve", action="store_true", help="record the lyrics as they stand as approved")
    edit_.add_argument("--from", dest="source", required=True, metavar="V<K>", help="the version to edit, as v1")
    edit_.add_argument("--kind", required=True, choices=EDITS)
    edit_.add_argument("--note", required=True, help="the change, naming its section, stem, or extension")
    args = parser.parse_args(argv)
    try:
        channel = youtube_channel.load(args.channel, root)
        if args.command == "brief":
            picks = {choice: getattr(args, choice) for choice in CHOICES}
            path = write_brief(channel, args.number, args.bpm, picks, args.vocal)
            written = yaml.safe_load(path.read_text())
            result = {"brief": str(path.relative_to(root)), "bars": written["bars"], "seconds": written["seconds"]}
        elif args.command == "lyrics":
            folder = track_folder(channel, args.number)
            if args.approve:
                approve_lyrics(folder)
            result = {"lyrics": f"videos/{args.number}/lyrics.md", "approved": approved(folder, read_lyrics(folder))}
        elif args.command == "render":
            result = render(channel, args.number, os.environ.get(KEY_VARIABLE), post)
        else:
            key = os.environ.get(KEY_VARIABLE)
            result = edit(channel, args.number, args.source, args.kind, args.note, key, post)
    except (youtube_channel.ChannelError, BadInput) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except Refused as error:
        print(f"refused: {error}", file=sys.stderr)
        return 3
    except Blocked as error:
        step = f"{args.command} {args.channel} {args.number}"
        if args.command == "edit":
            step += f" --from {args.source} --kind {args.kind} --note {shlex.quote(args.note)}"
        print(
            f"blocked: Gemini: {error}; earlier versions are untouched. Rerun when the quota resets, or after "
            f"changing the {'note' if args.command == 'edit' else 'brief'}: uv run --env-file .env "
            f"{Path(__file__).relative_to(REPO_ROOT)} {step}",
            file=sys.stderr,
        )
        return 4
    except (ApiError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
