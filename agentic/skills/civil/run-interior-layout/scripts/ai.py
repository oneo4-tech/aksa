"""The portfolio's AI images, all behind one owner yes per run (#66).

Per variant: a photoreal mood image of each furnished room (text to image); an AI top view of each
furnished room and of each floor, redrawn from the to-scale plan render of portfolio.plan_renders;
and an AI repaint of each Blender room view of render3d.views (both image to image). jobs() plans
them all, and generate() asks one question for all of them: without yes it raises NeedsOwner with
the count by kind and the cost, about PRICE_USD each, and the ceiling with up to RETRIES verifier
retries each, and requests nothing.

Each request goes through make(kind, prompt, source), the one place an image is made, and so where
the independent check against its exact source (AC13) belongs; request_image(prompt, image) is the
one network call, a Gemini generateContent request (MODEL, responseModalities IMAGE), which tests
stub. The key is the GEMINI_API_KEY environment variable (uv run --env-file .env), sent only in the
request header and never printed.

Images are kept under work/, mood images in mood/, top views in ai-top/, repaints in ai-3d/, each
in a folder per variant and named by its floor, room, and a hash of its prompt and source file (whose
name is itself a hash of what it shows), saved as soon as each is paid for. An image whose prompt and
source are unchanged is never requested again, so a rerun pays only for the missing ones. The
portfolio shows the current images, each captioned illustrative.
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

from plan import NeedsOwner, PlanError

MODEL = "gemini-3.1-flash-image"
GENERATE = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
KEY_VARIABLE = "GEMINI_API_KEY"
PRICE_USD = 0.07  # one Gemini 3.1 Flash Image image; the model has no free tier
RETRIES = 2  # the independent check requests an image again at most this often (AC13)
TIMEOUT_SECONDS = 180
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
    floor), its prompt, its exact source image (None for a mood image), and its file stem."""

    kind: str
    variant: str
    floor: int
    room: str | None
    prompt: str
    source: Path | None
    stem: Path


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


def job(work: Path, kind: str, variant: str, floor: int, room: str | None, prompt: str, source: Path | None) -> Job:
    key = prompt if source is None else f"{prompt}\n{source.name}"
    digest = hashlib.sha256(key.encode()).hexdigest()[:12]
    name = "-".join([f"floor-{floor}", *([slug(room)] if room else []), digest])
    return Job(kind, variant, floor, room, prompt, source, work / FOLDERS[kind] / slug(variant) / name)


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
            prompt = top_view_prompt(f"floor {number}", items, style)
            found.append(job(work, "floor", name, number, None, prompt, plans[(name, number, None)]))
            for room in furnished["rooms"]:
                key = (name, number, room["name"])
                prompt = mood_prompt(room, outlines[room["name"]], style)
                found.append(job(work, "mood", name, number, room["name"], prompt, None))
                prompt = top_view_prompt(f"the room {room['name']}", room["items"], style)
                found.append(job(work, "room", name, number, room["name"], prompt, plans[key]))
                found.append(
                    job(work, "repaint", name, number, room["name"], repaint_prompt(room, style), renders[key])
                )
    return found


def made(stem: Path) -> Path | None:
    """The image kept for a file stem, if it was made."""
    return next((path for path in (stem.with_suffix(s) for s in TYPES.values()) if path.exists()), None)


def current(every: list[Job]) -> dict[tuple[str, str, int, str | None], Path]:
    """The images made from the current prompts and sources, by kind, variant name, floor number, and room."""
    return {(j.kind, j.variant, j.floor, j.room): path for j in every if (path := made(j.stem))}


def usd(count: int) -> str:
    return f"USD {count * PRICE_USD:.2f}"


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


def make(kind: str, prompt: str, source: Path | None) -> bytes:
    """One AI image of kind from prompt and its exact source image (None for a mood image). The one place
    an image is made: the independent check against source, with its retries and fallback, goes here (AC13)."""
    return request_image(prompt, source.read_bytes() if source else None)


def generate(every: list[Job], yes: bool) -> str:
    """Make the missing images when yes, and return what was made and its cost. Raises NeedsOwner with the
    count and cost without yes, and PlanError without the key or on a Gemini error."""
    todo = [j for j in every if not made(j.stem)]
    done = len(every) - len(todo)
    if not todo:
        return f"all {len(every)} AI images already made; nothing requested"
    kept = f"; {done} already made" if done else ""
    if not yes:
        raise NeedsOwner(
            f"{counted(todo)}{kept}. About USD {PRICE_USD:.2f} each: {usd(len(todo))} if each passes its check"
            f" first time, at most {usd(len(todo) * (1 + RETRIES))} with up to {RETRIES} verifier retries each."
            " Ask the owner once for all of them; on the owner's yes for this run, rerun with --yes."
        )
    if not os.environ.get(KEY_VARIABLE):
        raise PlanError(f"{KEY_VARIABLE} is not set: put it in .env and run with uv run --env-file .env")
    for j in todo:
        data = make(j.kind, j.prompt, j.source)
        suffix = next((s for head, s in TYPES.items() if data.startswith(head)), None)
        if suffix is None:
            raise PlanError("Gemini answered with an image neither PNG nor JPEG")
        j.stem.parent.mkdir(parents=True, exist_ok=True)
        j.stem.with_suffix(suffix).write_bytes(data)
    return f"wrote {len(todo)} AI image{'s' if len(todo) != 1 else ''} to work/, about {usd(len(todo))}{kept}"
