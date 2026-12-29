"""Compose a music channel's track: write its brief from the owner's guided choices.

Usage: uv run agentic/skills/content/compose-track/scripts/track.py brief CHANNEL N
         --bpm BPM --key KEY --mood MOOD --arc ARC --lead LEAD [--vocal]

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

Exit codes: 0 written, 1 file error, 2 bad input (an invalid or non-music channel, a
track folder not filed by content_issue.py new, a choice outside the style, or an
arrangement outside style.minutes at the chosen bpm).
"""

import argparse
import json
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(REPO_ROOT / "agentic" / "scripts"))
import youtube_channel

BEATS_PER_BAR = 4
# Intro, a build into the breakdown, the breakdown, a build into the drop, the drop, and the outro: 128 bars,
# about 4 minutes at 120 to 124 BPM.
ARRANGEMENT = [("intro", 16), ("build", 16), ("breakdown", 32), ("build", 16), ("drop", 32), ("outro", 16)]
CHOICES = {"key": "keys", "mood": "moods", "arc": "arcs", "lead": "leads"}  # choice -> its style list


class BadInput(Exception):
    """A choice or arrangement the channel's style refuses: exit 2."""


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


def main(argv: list[str] | None = None, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    brief = commands.add_parser("brief", help="write the track brief from the owner's choices")
    brief.add_argument("channel")
    brief.add_argument("number", type=int, help="the track's content issue number")
    brief.add_argument("--bpm", type=int, required=True)
    for choice in CHOICES:
        brief.add_argument(f"--{choice}", required=True)
    brief.add_argument("--vocal", action="store_true", help="a vocal track; instrumental without it")
    args = parser.parse_args(argv)
    try:
        channel = youtube_channel.load(args.channel, root)
        picks = {choice: getattr(args, choice) for choice in CHOICES}
        path = write_brief(channel, args.number, args.bpm, picks, args.vocal)
        written = yaml.safe_load(path.read_text())
        print(
            json.dumps({"brief": str(path.relative_to(root)), "bars": written["bars"], "seconds": written["seconds"]})
        )
    except (youtube_channel.ChannelError, BadInput) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
