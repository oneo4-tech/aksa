"""The portfolio's AI images, all behind one owner yes per run (#66).

Per variant: a photoreal mood image of each furnished room (text to image); an AI top view of each
furnished room and of each floor, redrawn from the to-scale plan render of portfolio.plan_renders;
and an AI repaint of each Blender room view of render3d.views (both image to image). jobs() plans
them all, and generate() asks one question for all of them: without yes it raises NeedsOwner with
the count by kind and the cost, about PRICE_USD each, and the ceiling with up to RETRIES verifier
retries each, and requests nothing.

Each image is made by make(job), the one place an image is made: it requests the image, checks it with
check_image against its exact source, requests it again naming the differences at most RETRIES times, and
when it still differs keeps the exact image (the plan render or Blender render it was made from) flagged
with the differences (AC13). A mood image has no exact source: it is checked against its room, size, and
piece list only, and its fallback is its room's to-scale plan render. request_image(prompt, image) is a
Gemini generateContent request (MODEL, responseModalities IMAGE); check_image(source, candidate, expected)
is a vision call to CHECK_MODEL, a Claude model and so another family than the generator, which does not
share its blind spots. Tests stub both. The keys are the GEMINI_API_KEY and ANTHROPIC_API_KEY environment
variables (uv run --env-file .env), both checked before any paid call, sent only in request headers and
never printed.

Images are kept under work/, mood images in mood/, top views in ai-top/, repaints in ai-3d/, each
in a folder per variant and named by its floor, room, and a hash of its prompt and source file (whose
name is itself a hash of what it shows), saved as soon as each is paid for, with its check result beside it in <stem>.check.json (the model, the
differences left, and the requests and checks it took). An image whose prompt and source are unchanged and
whose check is recorded is never requested or checked again, so a rerun pays only for the missing ones; an
image made before checks existed is checked once, from the image kept. The portfolio shows the current
checked images, each captioned illustrative, a flagged one with its differences.
"""

import base64
import binascii
import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import anthropic
from plan import NeedsOwner, PlanError

MODEL = "gemini-3.1-flash-image"
GENERATE = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
KEY_VARIABLE = "GEMINI_API_KEY"
PRICE_USD = 0.07  # one Gemini 3.1 Flash Image image; the model has no free tier
RETRIES = 2  # the independent check requests an image again at most this often (AC13)
TIMEOUT_SECONDS = 180
CHECK_MODEL = "claude-opus-5-5"  # the independent verifier: Anthropic's default model, the most reliable eye
CHECK_KEY = "ANTHROPIC_API_KEY"
CHECK_USD = 0.06  # one check, estimated: two images of about 2,300 tokens each at USD 4 per million in, and
# about 2,000 tokens of thinking and answer at USD 20 per million out; measured on the owner's run (AC12)
CHECK_EFFORT = "high"  # a careful comparison is the check's whole job
CHECK_MAX_TOKENS = 16000
FALLBACK_BETA = "server-side-fallback-2026-07-01"  # a declined check reruns on a fallback model, not fails
MEDIA = {b"\x89PNG": "image/png", b"\xff\xd8\xff": "image/jpeg"}
TYPES = {b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg"}  # the image formats kept, by their first bytes
ASPECTS = {"1:1": 1, "4:3": 4 / 3, "3:4": 3 / 4, "3:2": 3 / 2, "2:3": 2 / 3, "16:9": 16 / 9, "9:16": 9 / 16}
WALLS = {"N": "north", "E": "east", "S": "south", "W": "west"}
KINDS = {"mood": "mood", "room": "room top view", "floor": "floor top view", "repaint": "3D repaint"}
FOLDERS = {"mood": "mood", "room": "ai-top", "floor": "ai-top", "repaint": "ai-3d"}
KEEP = (
    "Keep every wall, door, window, and opening, and every piece of furniture exactly where it is, at exactly"
    " the same size, shape, and orientation; add no furniture, move nothing, and keep the framing."
)


@dataclass(frozen=True)
class Job:
    """One AI image: its kind, where it goes (variant name, floor number from 1, room name or None for the
    floor), its prompt, its exact source image (None for a mood image), its file stem, what the check expects
    it to show, and the exact image kept when it fails its check (the source, or a mood image's room plan)."""

    kind: str
    variant: str
    floor: int
    room: str | None
    prompt: str
    source: Path | None
    stem: Path
    expected: str
    exact: Path


@dataclass(frozen=True)
class Made:
    """A checked image: its bytes, the differences its check still found (empty when it passed, else the image
    is the exact one), and the image requests and checks it took."""

    image: bytes
    differences: list[str]
    requests: int
    checks: int


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def pieces(items: list[dict]) -> str:
    return "; ".join(
        f"{item['name']} {item['size'][0]} x {item['size'][1]} mm"
        + (f" against the {WALLS[item['against']]} wall" if item["against"] else " free standing")
        for item in items
    )


def palette(style: dict) -> str:
    return ", ".join(f"{part} {colour}" for part, colour in style["colours"].items())


def mood_prompt(room: dict, outline, style: dict) -> str:
    """The request for one furnished room's mood image, from its outline, pieces, and style."""
    x0, y0, x1, y1 = outline
    return (
        f"An illustrative photoreal interior mood image of the room {room['name']}, {x1 - x0:.0f} x {y1 - y0:.0f} mm"
        f" clear, in the {style['name']} style: {style['look']}; palette {palette(style)}."
        f" Furniture, width x depth: {pieces(room['items'])}."
        " Eye-level view from the room's entrance, natural daylight, no people, no text or labels."
        " It shows the mood only; the measured layout is in the portfolio's plans."
    )


def top_view_prompt(what: str, items: list[dict], style: dict) -> str:
    """The request redrawing the to-scale plan render of what (a room or a floor) as a rendered top view."""
    return (
        f"Redraw this furnished architectural floor plan of {what} as an illustrative photoreal top-down rendered"
        f" plan, like a premium interior design brochure. {KEEP} Furniture, width x depth: {pieces(items)}."
        f" Style: {style['name']}, {style['look']}; palette {palette(style)}; soft daylight from above, subtle"
        " contact shadows. No text, no labels, no people."
    )


def repaint_prompt(room: dict, style: dict) -> str:
    """The request repainting the Blender view of a room as a photoreal visualisation from the same camera."""
    return (
        f"Repaint this 3D view of the furnished room {room['name']} as an illustrative photoreal interior"
        f" visualisation from the same camera. {KEEP} Keep the wall heights and the cut-away walls."
        f" Furniture, width x depth: {pieces(room['items'])}. Style: {style['name']}, {style['look']}; palette"
        f" {palette(style)}; real textures, soft daylight, gentle shadows. No text, no people."
    )


def expected_view(what: str, items: list[dict]) -> str:
    """What the check expects an image redrawn from its source to show."""
    return (
        f"{what}, redrawn from the exact source image: every wall, door, window, and opening of the source, and"
        f" exactly these pieces where the source has them, width x depth: {pieces(items)}"
    )


def expected_mood(room: dict, outline) -> str:
    """What the check expects a mood image, which has no exact source, to show."""
    x0, y0, x1, y1 = outline
    return (
        f"an eye-level view of the room {room['name']}, {x1 - x0:.0f} x {y1 - y0:.0f} mm, holding exactly these"
        f" pieces and no other furniture, width x depth: {pieces(room['items'])}"
    )


def job(
    work: Path,
    kind: str,
    where: tuple[str, int, str | None],
    prompt: str,
    source: Path | None,
    expected: str,
    exact: Path,
) -> Job:
    variant, floor, room = where
    key = prompt if source is None else f"{prompt}\n{source.name}"
    digest = hashlib.sha256(key.encode()).hexdigest()[:12]
    name = "-".join([f"floor-{floor}", *([slug(room)] if room else []), digest])
    stem = work / FOLDERS[kind] / slug(variant) / name
    return Job(kind, variant, floor, room, prompt, source, stem, expected, exact)


def jobs(plan: dict, layouts: dict, renders: dict, plans: dict, work: Path) -> list[Job]:
    """Every AI image of the run. renders: the Blender views of render3d.views, plans:
    the plan renders of portfolio.plan_renders, both by (variant name, floor number from 1, room name or
    None for the floor)."""
    found = []
    for variant in layouts["variants"]:
        name, style = variant["name"], variant["style"]
        for number, (floor, furnished) in enumerate(zip(plan["floors"], variant["floors"]), 1):
            outlines = {room["name"]: room["outline"] for room in floor["rooms"]}
            items = [item for room in furnished["rooms"] for item in room["items"]]
            key = (name, number, None)
            prompt = top_view_prompt(f"floor {number}", items, style)
            expected = expected_view(f"a top view of floor {number}", items)
            found.append(job(work, "floor", key, prompt, plans[key], expected, plans[key]))
            for room in furnished["rooms"]:
                key = (name, number, room["name"])
                outline = outlines[room["name"]]
                prompt = mood_prompt(room, outline, style)
                found.append(job(work, "mood", key, prompt, None, expected_mood(room, outline), plans[key]))
                prompt = top_view_prompt(f"the room {room['name']}", room["items"], style)
                expected = expected_view(f"a top view of the room {room['name']}", room["items"])
                found.append(job(work, "room", key, prompt, plans[key], expected, plans[key]))
                expected = expected_view(
                    f"a 3D view of the room {room['name']} from the source's camera", room["items"]
                )
                found.append(
                    job(work, "repaint", key, repaint_prompt(room, style), renders[key], expected, renders[key])
                )
    return found


def made(stem: Path) -> Path | None:
    """The image kept for a file stem, if it was made."""
    return next((path for path in (stem.with_suffix(s) for s in TYPES.values()) if path.exists()), None)


def record(stem: Path) -> Path:
    """The check result kept beside a file stem's image."""
    return stem.parent / f"{stem.name}.check.json"


def checked(j: Job) -> dict | None:
    """The recorded check of a job's image, when the image and its check are both kept."""
    if made(j.stem) and record(j.stem).exists():
        return json.loads(record(j.stem).read_text())
    return None


def current(every: list[Job]) -> dict[tuple[str, str, int, str | None], Path]:
    """The checked images made from the current prompts and sources, by kind, variant name, floor number, and
    room."""
    return {(j.kind, j.variant, j.floor, j.room): made(j.stem) for j in every if checked(j)}


def flags(every: list[Job]) -> dict[tuple[str, str, int, str | None], list[str]]:
    """The differences of each current image that failed its check and so is its exact image, keyed as current."""
    return {
        (j.kind, j.variant, j.floor, j.room): found["differences"]
        for j in every
        if (found := checked(j)) and found["differences"]
    }


def usd(count: int, each: float = PRICE_USD) -> str:
    return f"USD {count * each:.2f}"


def counted(todo: list[Job]) -> str:
    """The count of images, and of each kind, as '20 AI images to make: 6 mood, 6 room top view'."""
    kinds = [f"{n} {label}" for kind, label in KINDS.items() if (n := sum(j.kind == kind for j in todo))]
    return f"{len(todo)} AI image{'s' if len(todo) != 1 else ''} to make: {', '.join(kinds)}"


def aspect(png: bytes | None) -> str:
    """The supported aspect ratio nearest a PNG's width to height; 4:3 for no image or another format."""
    if png is None or not png.startswith(b"\x89PNG") or len(png) < 24:
        return "4:3"
    width, height = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    ratio = width / height if height else 4 / 3
    return min(ASPECTS, key=lambda name: abs(ASPECTS[name] - ratio) / ASPECTS[name])


def request_image(prompt: str, image: bytes | None = None) -> bytes:
    """One generateContent call for one image, from prompt alone or from prompt and a PNG to redraw; its
    bytes. The key goes only in the request header."""
    parts = [{"text": prompt}]
    if image is not None:
        parts.insert(0, {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(image).decode()}})
    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": aspect(image)}},
    }
    headers = {"Content-Type": "application/json", "x-goog-api-key": os.environ[KEY_VARIABLE]}
    request = urllib.request.Request(GENERATE, json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            answer = json.load(response)
    except urllib.error.HTTPError as error:
        try:
            message = json.loads(error.read())["error"]["message"]
        except (ValueError, KeyError, TypeError):
            message = error.reason
        raise PlanError(f"Gemini: HTTP {error.code}: {message}") from None
    except (urllib.error.URLError, TimeoutError) as error:
        raise PlanError(f"Gemini: {getattr(error, 'reason', error)}") from None
    except json.JSONDecodeError:
        raise PlanError("Gemini: the answer is not JSON") from None
    try:
        found = [p for c in answer.get("candidates", []) for p in c["content"]["parts"] if "inlineData" in p]
        return base64.b64decode(found[0]["inlineData"]["data"], validate=True)
    except (IndexError, KeyError, TypeError, AttributeError, binascii.Error):
        raise PlanError("Gemini answered with no image") from None


def claude() -> anthropic.Anthropic:
    """The Claude client; it reads ANTHROPIC_API_KEY from the environment."""
    return anthropic.Anthropic()


def image_block(data: bytes) -> dict:
    media = next((m for head, m in MEDIA.items() if data.startswith(head)), "image/png")
    return {"type": "image", "source": {"type": "base64", "media_type": media, "data": base64.b64encode(data).decode()}}


def check_text(expected: str, sourced: bool) -> str:
    against = (
        "Compare the AI image with the exact source image above it, which is the measured truth."
        if sourced
        else "The AI image has no exact source; compare it with this description only."
    )
    return (
        f"You check an AI-generated interior image for an architect's portfolio. {against} It should show"
        f" {expected}. List every difference in furniture pieces (missing, added, or of another kind),"
        " their positions and orientation, and walls, doors, and windows (missing, added, or moved); one short"
        " sentence each, naming the piece or opening and where. Ignore style, colour, texture, lighting, and"
        " rendering quality. Answer an empty list when there is no such difference."
    )


DIFFERENCES_SCHEMA = {
    "type": "object",
    "properties": {"differences": {"type": "array", "items": {"type": "string"}}},
    "required": ["differences"],
    "additionalProperties": False,
}


def check_image(source_png: bytes | None, candidate_png: bytes, expected: str) -> list[str]:
    """The independent check of an AI image: one CHECK_MODEL vision call comparing candidate_png with its exact
    source (None for a mood image) and what it should show; the differences in pieces, positions, walls,
    doors, and windows, empty when it matches. Raises PlanError on an API error or a declined answer."""
    content = [{"type": "text", "text": "The exact source image:"}, image_block(source_png)] if source_png else []
    content += [
        {"type": "text", "text": "The AI image to check:"},
        image_block(candidate_png),
        {"type": "text", "text": check_text(expected, source_png is not None)},
    ]
    try:
        response = claude().beta.messages.create(
            model=CHECK_MODEL,
            max_tokens=CHECK_MAX_TOKENS,
            betas=[FALLBACK_BETA],
            fallbacks="default",
            output_config={"effort": CHECK_EFFORT, "format": {"type": "json_schema", "schema": DIFFERENCES_SCHEMA}},
            messages=[{"role": "user", "content": content}],
        )
    except anthropic.APIStatusError as error:
        raise PlanError(f"Claude check: HTTP {error.status_code}: {error.message}") from None
    except anthropic.APIConnectionError as error:
        raise PlanError(f"Claude check: {error}") from None
    if response.stop_reason != "end_turn":
        raise PlanError(f"Claude check stopped without an answer: {response.stop_reason}")
    try:
        text = next(block.text for block in response.content if block.type == "text")
        return [str(difference) for difference in json.loads(text)["differences"]]
    except (StopIteration, ValueError, KeyError, TypeError):
        raise PlanError("Claude check answered without a list of differences") from None


def retry_prompt(prompt: str, differences: list[str]) -> str:
    """The request again, naming the differences its last image had."""
    return f"{prompt} The previous image differed from its source; correct each difference: {'; '.join(differences)}."


def make(j: Job) -> Made:
    """One checked AI image (AC13): the image kept from before checks existed, or a new request; checked
    against its exact source and requested again naming the differences, at most RETRIES times; when it still
    differs, the exact image with the differences."""
    source = j.source.read_bytes() if j.source else None
    kept = made(j.stem)
    image = kept.read_bytes() if kept else request_image(j.prompt, source)
    requests, checks = (0 if kept else 1), 0
    while True:
        differences = check_image(source, image, j.expected)
        checks += 1
        if not differences:
            return Made(image, [], requests, checks)
        if checks > RETRIES:
            return Made(j.exact.read_bytes(), differences, requests, checks)
        image = request_image(retry_prompt(j.prompt, differences), source)
        requests += 1


def keep(j: Job, result: Made) -> None:
    """Save a checked image in place of any earlier one, then its check result beside it."""
    suffix = next((s for head, s in TYPES.items() if result.image.startswith(head)), None)
    if suffix is None:
        raise PlanError("Gemini answered with an image neither PNG nor JPEG")
    j.stem.parent.mkdir(parents=True, exist_ok=True)
    for old in (j.stem.with_suffix(s) for s in TYPES.values()):
        old.unlink(missing_ok=True)
    j.stem.with_suffix(suffix).write_bytes(result.image)
    found = {"model": CHECK_MODEL, "differences": result.differences}
    record(j.stem).write_text(json.dumps(found | {"requests": result.requests, "checks": result.checks}, indent=1))


def question(todo: list[Job], fresh: list[Job], every: list[Job]) -> str:
    """The one owner question: the images to request and the checks to run, with their cost and ceiling."""
    already = len(every) - len(fresh)
    unchecked = len(todo) - len(fresh)
    kept = f"; {already} already made" if already else ""
    kept += f", {unchecked} of them not checked yet" if unchecked else ""
    ceiling = len(fresh) + RETRIES * len(todo)
    checks, most = len(todo), len(todo) * (1 + RETRIES)
    first = len(fresh) * PRICE_USD + checks * CHECK_USD
    worst = ceiling * PRICE_USD + most * CHECK_USD
    return (
        f"{counted(fresh)}{kept}. About USD {PRICE_USD:.2f} each: {usd(len(fresh))} if each passes its check"
        f" first time, at most {usd(ceiling)} with up to {RETRIES} verifier retries each. Each image is checked by"
        f" {CHECK_MODEL} against its exact source, about USD {CHECK_USD:.2f} per check: {checks} checks,"
        f" {usd(checks, CHECK_USD)}, at most {most} checks, {usd(most, CHECK_USD)}. In all about USD {first:.2f},"
        f" at most USD {worst:.2f}. Ask the owner once for all of them; on the owner's yes for this run, rerun"
        " with --yes."
    )


def generate(every: list[Job], yes: bool) -> str:
    """Make and check the missing images when yes, and return what was made, what was flagged, and its cost.
    Raises NeedsOwner with the count and cost without yes, and PlanError without a key or on an API error."""
    todo = [j for j in every if not checked(j)]
    if not todo:
        return f"all {len(every)} AI images already made and checked; nothing requested"
    fresh = [j for j in todo if not made(j.stem)]
    if not yes:
        raise NeedsOwner(question(todo, fresh, every))
    for key in (KEY_VARIABLE, CHECK_KEY):
        if not os.environ.get(key):
            raise PlanError(f"{key} is not set: put it in .env and run with uv run --env-file .env")
    requests = checks = 0
    flagged = []
    for j in todo:
        result = make(j)
        keep(j, result)
        requests, checks = requests + result.requests, checks + result.checks
        if result.differences:
            where = f"{j.variant} floor {j.floor}" + (f" {j.room}" if j.room else "")
            flagged.append(f"{KINDS[j.kind]}, {where}: " + "; ".join(result.differences))
    summary = (
        f"wrote {len(todo)} AI image{'s' if len(todo) != 1 else ''} to work/: {requests} requested, about"
        f" {usd(requests)}; {checks} checks by {CHECK_MODEL}, about {usd(checks, CHECK_USD)}"
    )
    lines = [summary]
    if flagged:
        lines.append(f"{len(flagged)} flagged, each shown as its exact image with its differences:")
        lines += [f"  {line}" for line in flagged]
    return "\n".join(lines)
