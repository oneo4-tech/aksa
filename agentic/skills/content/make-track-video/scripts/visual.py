"""Make a music channel track's video: its background art, its audio-reactive video, and its hand-over.

Usage: uv run --env-file .env agentic/skills/content/make-track-video/scripts/visual.py art CHANNEL N [--approve]
       uv run agentic/skills/content/make-track-video/scripts/visual.py video CHANNEL N --version V<K> --title TITLE
       uv run agentic/skills/content/make-track-video/scripts/visual.py handover CHANNEL N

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

video: local, no request. ffmpeg decodes videos/<N>/versions/V<K>.wav to mono at RATE;
bands() gives each frame at FPS its low (below LOW_HZ), mid, and high (above HIGH_HZ) band
energies, 0 to 1, written to videos/<N>/bands.json {version, fps, frames}. The system Chrome
(render-video's settings) steps references/visualizer.html frame by frame: art/background.png
full-bleed, a ring of bars and a glow driven by the bands, the --title, and the channel name
in the palette, Space Grotesk embedded (render-video's fonts). Each frame is piped as a JPEG
into ffmpeg, which encodes H.264 (render-video's CRF) and muxes the WAV as AAC 384 kb/s 48
kHz into videos/<N>/render/final.mp4, 1920x1080, for the track's full length; a failed run
leaves no final.mp4. render/video.json records the report and the time, so the hand-over
uses the same title. Prints {file, version, title, width, height, fps, frames, seconds}.
Refused: a title over title_max or naming a blocked name or banned phrase.

handover: local, no request, uploads nothing. Reads render/video.json (the title and version
video drew, never asked again) and brief.yaml, and writes videos/<N>/handover.md for the
owner: the video path, the master WAV versions/<version>.wav to keep (it carries the C2PA
metadata; the MP4 does not), the title, a description (the title, the brief's BPM, key, and
mood, the style traits, and AI_NOTE), and the YouTube Studio steps (upload the MP4, set
Altered or synthetic content to Yes, do not monetize). Prints {file, video, master, version,
title}. Refused: a title now over title_max, or a blocked name or banned phrase anywhere in
the hand-over.

Exit codes: 0 written or reused, 1 a Gemini, ffmpeg, Chrome, font, or file error, a PNG not
1920x1080, or the key missing, 2 bad input (an invalid or non-music channel, a track folder
not filed by content_issue.py new, a missing brief, version, or background, an empty
title, no rendered video or its master WAV for handover), 3 refused (a blocked name, a new
image without --approve, a title too long or naming a banned phrase, a blocked name or
banned phrase in the hand-over), 4 blocked (HTTP 429 quota or a Gemini content block; rerun later
or after changing the brief).
"""

import argparse
import array
import base64
import datetime
import json
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[5]
SKILLS = REPO_ROOT / "agentic" / "skills" / "content"
sys.path.insert(0, str(REPO_ROOT / "agentic" / "scripts"))
import youtube_channel

# The track folder, brief, blocked-names check, and exit classes are compose-track's; the Gemini image call and
# its price are design-thumbnail's, read through their scripts.
sys.path.insert(0, str(SKILLS / "compose-track" / "scripts"))
sys.path.insert(0, str(SKILLS / "design-thumbnail" / "scripts"))
# Chrome, its fonts, and the frame encoding settings are render-video's.
sys.path.insert(0, str(SKILLS / "render-video" / "scripts"))
import render
import thumbnail
import track

KEY_VARIABLE = thumbnail.KEY_VARIABLE
SIZE = (1920, 1080)
RATIO = "16:9"
REFERENCES = Path(__file__).resolve().parents[1] / "references"
FPS = 30
RATE = 22050  # samples a second the bands are computed from: hats and air reach about 11 kHz
FONT = "Space Grotesk"
FONT_FILE = render.FONTS[FONT]
AUDIO_KBPS = 384  # YouTube's recommended stereo AAC bitrate
VERSION = re.compile(r"v\d+")
LOW_HZ, HIGH_HZ = 150, 2000  # band edges: kick and sub bass below LOW_HZ, hats and air above HIGH_HZ
# Gemini's reasons for an image it will not make: a prompt block or a candidate stopped for its content.
AI_NOTE = "This music was generated with AI (Google Lyria 4)."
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


def bands(samples: Sequence[float], rate: int, fps: int) -> list[list[float]]:
    """Per frame, the low (below LOW_HZ), mid, and high (above HIGH_HZ) band energies of mono samples in -1 to 1: the
    RMS of each band over the frame's samples, split by two one-pole low-pass filters, each band normalised by its
    loudest frame to 0 to 1 (silence stays 0), to 3 decimals."""
    low_step, mid_step = (1 - math.exp(-2 * math.pi * hz / rate) for hz in (LOW_HZ, HIGH_HZ))
    count = math.ceil(len(samples) * fps / rate)
    sums, sizes = [[0.0, 0.0, 0.0] for _ in range(count)], [0] * count
    low = below_high = 0.0
    for index, sample in enumerate(samples):
        low += low_step * (sample - low)
        below_high += mid_step * (sample - below_high)
        frame = index * fps // rate
        total = sums[frame]
        total[0] += low * low
        total[1] += (below_high - low) ** 2
        total[2] += (sample - below_high) ** 2
        sizes[frame] += 1
    energies = [[math.sqrt(s / size) for s in total] for total, size in zip(sums, sizes, strict=True)]
    peaks = [max((frame[band] for frame in energies), default=0) or 1 for band in range(3)]
    return [[round(frame[band] / peaks[band], 3) for band in range(3)] for frame in energies]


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


def title_problems(title: str, config: dict) -> list[str]:
    """Why a track name may not be drawn on the video: too long for title_max, or naming a blocked name or a banned
    phrase."""
    problems = [f"over title_max {config['title_max']} characters"] if len(title) > config["title_max"] else []
    found = track.blocked_in(title, config["blocked_names"]) + track.blocked_in(title, config["banned_phrases"])
    return problems + [f"names {name}" for name in found]


def page(data: dict, fonts_css: str) -> str:
    """The visualizer's HTML: references/visualizer.html with the font and the frame data inlined."""
    html = (REFERENCES / "visualizer.html").read_text()
    # <, >, and & escaped so no text in the data can end the script element, as render-video's page.
    text = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return html.replace("/*{{fonts}}*/", fonts_css).replace("/*{{data}}*/", f"const DATA = {text};\n")


# Thin shell: ffmpeg, Chrome, and the track files.


def decode(wav: Path) -> array.array:
    """The WAV as mono samples in -1 to 1 at RATE, by ffmpeg."""
    command = ["ffmpeg", "-v", "error", "-i", str(wav), "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1"]
    try:
        done = subprocess.run(command, capture_output=True, check=False)
    except OSError as error:
        raise render.ToolError(f"ffmpeg did not run; install it (README, Setup) ({error})") from None
    if done.returncode != 0:
        raise render.ToolError(f"ffmpeg could not read {wav.name}: {done.stderr.decode(errors='replace').strip()}")
    pcm = array.array("h", done.stdout)
    if sys.byteorder == "big":
        pcm.byteswap()
    return array.array("d", (value / 32768 for value in pcm))


def encode_command(wav: Path, out: Path) -> list[str]:
    """ffmpeg reading JPEG frames at FPS on its input and muxing the WAV under them: H.264 as render-video's clips,
    AAC at 48 kHz."""
    return [
        "ffmpeg", "-v", "error", "-y", "-f", "image2pipe", "-c:v", "mjpeg", "-framerate", str(FPS), "-i", "pipe:0",
        "-i", str(wav), "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "medium", "-crf", str(render.CRF),
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", f"{AUDIO_KBPS}k", "-ar", "48000", "-shortest",
        "-movflags", "+faststart", "-f", "mp4", str(out),
    ]  # fmt: skip


def film(html: str, frames: int, wav: Path, out: Path) -> None:
    """Each frame of the page, seeked in the system Chrome, piped as a JPEG into ffmpeg, which writes out."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright, tempfile.TemporaryFile() as errors:
        try:
            browser = playwright.chromium.launch(channel="chrome", args=render.CHROME_ARGS)
        except PlaywrightError as error:
            raise render.ToolError(
                f"Chrome did not start; install Google Chrome ({str(error).splitlines()[0]})"
            ) from None
        try:
            encoder = subprocess.Popen(encode_command(wav, out), stdin=subprocess.PIPE, stderr=errors)
        except OSError as error:
            browser.close()
            raise render.ToolError(f"ffmpeg did not run; install it (README, Setup) ({error})") from None
        try:
            tab = browser.new_page(viewport={"width": SIZE[0], "height": SIZE[1]})
            tab.set_content(html)
            tab.wait_for_function("window.ready !== undefined")
            if tab.evaluate("window.ready") is not True:
                raise render.ToolError(f"the {FONT} font did not load in Chrome; check the font file (README, Setup)")
            for index in range(frames):
                tab.evaluate(f"seek({index})")
                encoder.stdin.write(tab.screenshot(type="jpeg", quality=render.JPEG_QUALITY))
        except PlaywrightError as error:
            encoder.kill()
            raise render.ToolError(f"Chrome failed on the visualizer ({str(error).splitlines()[0]})") from None
        except BrokenPipeError:
            pass  # ffmpeg stopped early; its exit code and message below say why
        except BaseException:
            encoder.kill()
            raise
        finally:
            browser.close()
        try:
            encoder.stdin.close()
        except BrokenPipeError:
            pass
        if encoder.wait() != 0:
            errors.seek(0)
            raise render.ToolError(
                f"ffmpeg failed on the video: {errors.read().decode(errors='replace').strip()[:400]}"
            )


Decode = Callable[[Path], Sequence[float]]
Film = Callable[[str, int, Path, Path], None]


def make_video(
    channel: youtube_channel.Channel, number: int, version: str, title: str, decode: Decode, film: Film
) -> dict:
    """videos/<n>/render/final.mp4: the track version under its visualizer, background, and name."""
    folder = track.track_folder(channel, number)
    title = title.strip()
    if not VERSION.fullmatch(version):
        raise track.BadInput(f"--version {version}: give a version as v<K>, such as v1")
    wav, background = folder / "versions" / f"{version}.wav", folder / "art" / "background.png"
    if not wav.is_file():
        raise track.BadInput(f"videos/{number}/versions/{version}.wav: no such version; render it with track.py")
    if not background.is_file():
        raise track.BadInput(f"videos/{number}/art/background.png: no background; make it with visual.py art first")
    if not title:
        raise track.BadInput("--title: give the track's name")
    if problems := title_problems(title, channel.config):
        raise track.Refused(f'the title "{title}": ' + "; ".join(problems))
    samples = decode(wav)
    frames = bands(samples, RATE, FPS)
    seconds = round(len(samples) / RATE, 2)
    (folder / "bands.json").write_text(json.dumps({"version": version, "fps": FPS, "frames": frames}) + "\n")
    data = {
        "title": title,
        "channel": channel.config["name"],
        "palette": channel.config["palette"],
        "background": "data:image/png;base64," + base64.b64encode(background.read_bytes()).decode(),
        "frames": frames,
    }
    html = page(data, render.font_css({FONT: render.read_fonts()[FONT]}))
    out = folder / "render" / "final.mp4"
    out.parent.mkdir(exist_ok=True)
    partial = out.with_name("final.partial.mp4")  # a failed render never leaves a final.mp4 behind
    film(html, len(frames), wav, partial)
    partial.replace(out)
    report = {
        "file": f"videos/{number}/render/final.mp4",
        "version": version,
        "title": title,
        "width": SIZE[0],
        "height": SIZE[1],
        "fps": FPS,
        "frames": len(frames),
        "seconds": seconds,
    }
    (out.parent / "video.json").write_text(json.dumps(report | {"time": now()}, indent=1) + "\n")
    return report


def handover_text(workspace: str, number: int, report: dict, brief: dict) -> str:
    """handover.md: the files, the title, the description with the AI note, and the YouTube Studio steps."""
    video, master, title = report["file"], f"videos/{number}/versions/{report['version']}.wav", report["title"]
    choices = brief["choices"]
    sound = "\n".join(f"- {trait}" for trait in brief["traits"])
    return f"""# Hand-over: {title}

Nothing was uploaded: the owner uploads this video. Paths are in the channel workspace, .projects/content/{workspace}/.

- Video: {video}
- Master WAV: {master}. Keep it: it carries the C2PA metadata that marks the music as AI-generated; the MP4 does not.

## Title

{title}

## Description

{title}

{choices["bpm"]} BPM, {choices["key"]}, {choices["mood"]}.

The sound:
{sound}

{AI_NOTE}

## YouTube Studio steps

1. Upload {video} with the title and description above.
2. Under Altered or synthetic content (AI use), choose Yes: the music is AI-generated.
3. Do not monetize this video.
4. Keep the master WAV {master}.
"""


def make_handover(channel: youtube_channel.Channel, number: int) -> dict:
    """videos/<n>/handover.md for the rendered video, from render/video.json and the brief; uploads nothing."""
    folder = track.track_folder(channel, number)
    run_video = f"run {Path(__file__).name} video first"
    if not (folder / "render" / "final.mp4").is_file():
        raise track.BadInput(f"videos/{number}/render/final.mp4: no rendered video; {run_video}")
    try:
        report = json.loads((folder / "render" / "video.json").read_text())
        title, version = report["title"], report["version"]
    except (FileNotFoundError, json.JSONDecodeError, KeyError, TypeError):
        raise track.BadInput(f"videos/{number}/render/video.json: missing or unreadable; {run_video}") from None
    if not (folder / "versions" / f"{version}.wav").is_file():
        raise track.BadInput(f"videos/{number}/versions/{version}.wav: the master WAV is missing; restore it first")
    if problems := title_problems(title, channel.config):
        raise track.Refused(f'the title "{title}": ' + "; ".join(problems))
    text = handover_text(channel.workspace.name, number, report, track.read_brief(folder))
    config = channel.config
    if found := track.blocked_in(text, config["blocked_names"]) + track.blocked_in(text, config["banned_phrases"]):
        raise track.Refused(
            "the hand-over names these; change the brief or the channel style:\n  " + "\n  ".join(found)
        )
    (folder / "handover.md").write_text(text)
    return {
        "file": f"videos/{number}/handover.md",
        "video": report["file"],
        "master": f"videos/{number}/versions/{version}.wav",
        "version": version,
        "title": title,
    }


def main(
    argv: list[str] | None = None,
    root: Path = REPO_ROOT,
    post: Post = thumbnail.gemini,
    to_png: ToPng = ffmpeg_png,
    decode: Decode = decode,
    film: Film = film,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    art = commands.add_parser("art", help="generate the track's 1920x1080 background with Gemini (paid)")
    art.add_argument("channel")
    art.add_argument("number", type=int, help="the track's content issue number")
    art.add_argument("--approve", action="store_true", help="the owner's yes to pay for a new background")
    video = commands.add_parser("video", help="render the track's 1920x1080 audio-reactive video (local)")
    video.add_argument("channel")
    video.add_argument("number", type=int, help="the track's content issue number")
    video.add_argument("--version", required=True, help="the track version to show, v<K> in versions/")
    video.add_argument("--title", required=True, help="the track's name, drawn on the video")
    hand = commands.add_parser("handover", help="write the rendered video's hand-over for the owner's upload")
    hand.add_argument("channel")
    hand.add_argument("number", type=int, help="the track's content issue number")
    args = parser.parse_args(argv)
    try:
        channel = youtube_channel.load(args.channel, root)
        if args.command == "art":
            result = make_art(channel, args.number, args.approve, post, to_png)
        elif args.command == "handover":
            result = make_handover(channel, args.number)
        else:
            result = make_video(channel, args.number, args.version, args.title, decode, film)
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
    except (track.ApiError, render.ToolError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
