"""Check that the demo files an independent Short's brief names exist and fit the Short's vertical layout.

Usage: uv run agentic/skills/content/plan-shorts/scripts/fit.py CHANNEL N FILE...

Reads, in the channel workspace, the long-form's videos/<N>/demo.json (from build-video-demo: folder, the demo's
folder in the demo repository clone, channel.yaml demos.path), and each FILE, a path in that folder such as
demo/reminders.py, as render-video shows it (tabs as four columns).

It refuses (exit 3), naming each, a FILE not in the demo folder, a FILE that is not UTF-8 text, and a FILE whose
longest line is wider than FIT_CHARS characters, with the fix: a compact demo folder, or a line range (a code scene's or split side's lines)
showing only a narrow part. It refuses a long-form without demo.json or its folder. Every file fitting, it prints
each with its width.

Exit codes: 0 every file fits, 1 a file error, 2 bad input (an invalid channel), 3 refused.
"""

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(REPO_ROOT / "agentic" / "scripts"))
import youtube_channel

# The widest demo line that rendered with a mark on a 9:16 Short: #103's tests/test_ai.py, 60 wide (#112);
# #92's files, over 100 wide, left marks no room on the 9:16 split.
FIT_CHARS = 60
FIX = "use a compact demo folder, or show a line range of narrow lines (the scene's lines)"


class Refused(Exception):
    """A step the owner or another skill must take first: exit 3."""


def width(text: str) -> int:
    """The longest line's width, tabs as four columns."""
    return max((len(line) for line in text.expandtabs(4).splitlines()), default=0)


def problems(folder: Path, names: list[str]) -> tuple[list[str], list[str]]:
    """Each file's fit as (fits, refused) lines: a missing file, one not UTF-8 text, or one wider than FIT_CHARS
    is refused."""
    fits, refused = [], []
    for name in names:
        path = folder / name
        if not path.is_file():
            refused.append(f"{name}: not in the demo folder {folder.name}; {FIX}")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            refused.append(f"{name}: not UTF-8 text; a Short shows only code or text files")
            continue
        if (wide := width(text)) > FIT_CHARS:
            refused.append(f"{name}: {wide} wide, over {FIT_CHARS} for a Short; {FIX}")
        else:
            fits.append(f"{name} ({wide} wide)")
    return fits, refused


def demo_folder(channel: str, long_form: int, root: Path) -> Path:
    """The long-form's demo folder in the demo clone, from its demo.json."""
    loaded = youtube_channel.load(channel, root)
    record = loaded.workspace / "videos" / str(long_form) / "demo.json"
    try:
        demo = json.loads(record.read_text())
    except FileNotFoundError:
        raise Refused(f"{record}: missing; build-video-demo writes it") from None
    except json.JSONDecodeError as error:
        raise Refused(f"{record}: not valid JSON ({error})") from None
    if not (isinstance(demo, dict) and isinstance(demo.get("folder"), str) and demo["folder"].strip()):
        raise Refused(f"{record}: needs folder; build-video-demo writes it")
    return root / ".projects" / "content" / loaded.config["demos"]["path"] / demo["folder"]


def main(argv: list[str] | None = None, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("channel")
    parser.add_argument("long_form", type=int, help="the long-form's content issue number")
    parser.add_argument("files", nargs="+", help="the demo files the Short shows, such as demo/reminders.py")
    args = parser.parse_args(argv)
    try:
        fits, refused = problems(demo_folder(args.channel, args.long_form, root), args.files)
    except youtube_channel.ChannelError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except Refused as error:
        print(f"refused: {error}", file=sys.stderr)
        return 3
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for line in refused:
        print(f"refused: {line}", file=sys.stderr)
    for line in fits:
        print(f"fits: {line}")
    return 3 if refused else 0


if __name__ == "__main__":
    sys.exit(main())
