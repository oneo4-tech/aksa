"""Make a music channel track's video: its background art.

Usage: uv run --env-file .env agentic/skills/content/make-track-video/scripts/visual.py art CHANNEL N [--approve]

art: one Gemini image (design-thumbnail's MODEL, Gemini 3.1 Flash Image, aspect ratio 16:9,
about USD 0.07, design-thumbnail's PRICE_USD) from a prompt built from videos/<N>/brief.yaml
(choices.mood, key, arc, and traits) and the channel palette in words (hue names, never hex
codes, which risk being drawn as text), asking for abstract art with no text, people, or
logos and a calm centre for the visualizer. Refused before any request: a channel
blocked_names entry in the prompt (compose-track's check). The background is cached by
prompt: when art.json holds this prompt and art/background.png exists, it is reused at no
cost. Otherwise stderr names the cost and only --approve, the owner's yes for this track,
pays; without it the run is refused. The key is GEMINI_API_KEY, read from .env by uv run
--env-file .env, never printed; a missing key stops before any request. ffmpeg scales and
crops the image to fill SIZE, 1920x1080, as videos/<N>/art/background.png, and art.json
records {prompt, model, cost_usd, time, file}. Prints {file, prompt, image (generated or
cached), cost_usd, width, height} as JSON.

Exit codes: 0 written or reused, 1 a Gemini, ffmpeg, or file error, a PNG not 1920x1080, or
the key missing, 2 bad input (an invalid or non-music channel, a track folder not filed by
content_issue.py new, a missing brief), 3 refused (a blocked name, a new image without
--approve), 4 blocked (HTTP 429 quota or a Gemini content block; rerun later or after
changing the brief).
"""

import argparse
import datetime
import json
import os
import struct
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[5]
SKILLS = REPO_ROOT / "agentic" / "skills" / "content"
sys.path.insert(0, str(REPO_ROOT / "agentic" / "scripts"))
import youtube_channel

# The track folder, brief, blocked-names check, and exit classes are compose-track's; the Gemini image call and
# its price are design-thumbnail's, read through their scripts.
sys.path.insert(0, str(SKILLS / "compose-track" / "scripts"))
sys.path.insert(0, str(SKILLS / "design-thumbnail" / "scripts"))
import thumbnail
import track

KEY_VARIABLE = thumbnail.KEY_VARIABLE
SIZE = (1920, 1080)
RATIO = "16:9"
# Gemini's reasons for an image it will not make: a prompt block or a candidate stopped for its content.
BLOCK_REASONS = {"SAFETY", "IMAGE_SAFETY", "PROHIBITED_CONTENT", "IMAGE_PROHIBITED_CONTENT", "BLOCKLIST"}

Post = Callable[[dict, str], dict]
ToPng = Callable[[bytes], bytes]


def art_prompt(brief: dict, palette: dict) -> str:
    """The background prompt from the brief's choices and traits and the palette in words."""
    choices = brief["choices"]
    accents = thumbnail.field_words((palette["syntax"], palette["suffix"]))
    ground = thumbnail.field_words((palette["background"], palette["background"]))
    return (
        f"Abstract background art for a melodic electronic music video: a {choices['mood']} mood in "
        f"{choices['key']}, energy arc: {choices['arc']}. Evoke this sound as abstract light, colour, and motion: "
        + "; ".join(brief["traits"])
        + f". Colours: {accents} light glowing over a {ground} background. Soft gradients, haze, and depth; a calm, "
        "darker centre left clear for a visualizer and a track name overlaid later. "
        "Abstract only: no text, no letters or numbers, no people, no faces, no logos, no instruments. "
        f"Aspect ratio {RATIO}."
    )


def png_size(data: bytes) -> tuple[int, int] | None:
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


def block_reason(response: dict) -> str | None:
    """Why Gemini made no image, when it blocked the request for its content."""
    if not isinstance(response, dict):
        return None
    reason = (response.get("promptFeedback") or {}).get("blockReason")
    reasons = [reason] + [c.get("finishReason") for c in response.get("candidates") or [] if isinstance(c, dict)]
    return next((r for r in reasons if r in BLOCK_REASONS), None)


def image(response: dict) -> bytes:
    """The response's image; Blocked for a content block."""
    try:
        return thumbnail.image_from(response)[0]
    except thumbnail.ApiError as error:
        if reason := block_reason(response):
            raise track.Blocked(f"Gemini blocked the image ({reason})") from None
        raise track.ApiError(f"Gemini: {error}") from None


def now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


# Thin shell: Gemini, ffmpeg, and the track files.


def ffmpeg_png(data: bytes) -> bytes:
    """The image as a SIZE PNG, scaled and cropped to fill, by ffmpeg."""
    width, height = SIZE
    fill = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}"
    with tempfile.TemporaryDirectory() as scratch:
        out = Path(scratch) / "background.png"
        command = ["ffmpeg", "-v", "error", "-i", "pipe:0", "-vf", fill, "-frames:v", "1", str(out)]
        try:
            done = subprocess.run(command, input=data, capture_output=True, timeout=120, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise track.ApiError(f"ffmpeg did not run; install it (README, Setup) ({error})") from None
        if done.returncode != 0 or not out.is_file():
            raise track.ApiError(f"ffmpeg failed on the background: {done.stderr.decode(errors='replace').strip()}")
        return out.read_bytes()


def post_image(post: Post, text: str, key: str) -> dict:
    """One Gemini image request; Blocked for the quota (HTTP 429)."""
    try:
        return post(thumbnail.request_body(text, RATIO), key)
    except thumbnail.ApiError as error:
        raise (track.Blocked if str(error).startswith("HTTP 429") else track.ApiError)(f"Gemini: {error}") from None


def make_art(channel: youtube_channel.Channel, number: int, approve: bool, post: Post, to_png: ToPng) -> dict:
    """videos/<n>/art/background.png for the brief's prompt: reused when art.json holds that prompt, else paid for
    once with approve."""
    folder = track.track_folder(channel, number)
    wanted = art_prompt(track.read_brief(folder), channel.config["palette"])
    if found := track.blocked_in(wanted, channel.config["blocked_names"]):
        raise track.Refused("blocked names in the art prompt, describe the sound instead:\n  " + "\n  ".join(found))
    png, record_path = folder / "art" / "background.png", folder / "art.json"
    try:
        cached = json.loads(record_path.read_text()).get("prompt") == wanted and png.is_file()
    except (FileNotFoundError, json.JSONDecodeError, AttributeError):
        cached = False
    report = {"file": f"videos/{number}/art/background.png", "prompt": wanted, "image": "cached", "cost_usd": 0}
    if not cached:
        print(f"art: one Gemini image ({thumbnail.MODEL}), about USD {thumbnail.PRICE_USD}", file=sys.stderr)
        if not approve:
            raise track.Refused(
                f"a new background costs about USD {thumbnail.PRICE_USD}; ask the owner, then run again with --approve"
            )
        key = os.environ.get(KEY_VARIABLE)
        track.need_key(key)
        data = to_png(image(post_image(post, wanted, key)))
        if png_size(data) != SIZE:
            raise track.ApiError(f"the background is not a {SIZE[0]}x{SIZE[1]} PNG after ffmpeg")
        png.parent.mkdir(exist_ok=True)
        png.write_bytes(data)
        record = {
            "prompt": wanted,
            "model": thumbnail.MODEL,
            "cost_usd": thumbnail.PRICE_USD,
            "time": now(),
            "file": "art/background.png",
        }
        record_path.write_text(json.dumps(record, indent=1) + "\n")
        report |= {"image": "generated", "cost_usd": thumbnail.PRICE_USD}
    width, height = png_size(png.read_bytes()) or (None, None)
    return report | {"width": width, "height": height}


def main(
    argv: list[str] | None = None, root: Path = REPO_ROOT, post: Post = thumbnail.gemini, to_png: ToPng = ffmpeg_png
) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    art = commands.add_parser("art", help="generate the track's 1920x1080 background with Gemini (paid)")
    art.add_argument("channel")
    art.add_argument("number", type=int, help="the track's content issue number")
    art.add_argument("--approve", action="store_true", help="the owner's yes to pay for a new background")
    args = parser.parse_args(argv)
    try:
        channel = youtube_channel.load(args.channel, root)
        result = make_art(channel, args.number, args.approve, post, to_png)
    except (youtube_channel.ChannelError, track.BadInput) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except track.Refused as error:
        print(f"refused: {error}", file=sys.stderr)
        return 3
    except track.Blocked as error:
        print(
            f"blocked: {error}; nothing written. Rerun when the quota resets, or after changing the brief: "
            f"uv run --env-file .env {Path(__file__).relative_to(REPO_ROOT)} art {args.channel} {args.number} "
            "--approve",
            file=sys.stderr,
        )
        return 4
    except (track.ApiError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
