"""AI photoreal mood images of each furnished room of each variant, only on the owner's yes (#66).

One Gemini generateContent request (MODEL, responseModalities IMAGE, aspect ratio 4:3) per room
per variant, through request_image(prompt), the one network call, which tests stub. The prompt
names the room and its clear size, the variant's style (look and palette), and each piece with its
size and wall, and says the image is illustrative. Each image costs about PRICE_USD (no free tier).
The key is the GEMINI_API_KEY environment variable (uv run --env-file .env), sent only in the
request header and never printed.

Images are kept as work/mood/<variant>/floor-<n>-<room>-<prompt hash>.png or .jpg, saved as soon as each is
paid for. An image whose prompt is unchanged is never requested again, so a rerun pays only for
the missing ones, and a changed layout or style gets new ones. The portfolio shows the current
images, each captioned illustrative.
"""

import base64
import binascii
import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from plan import NeedsOwner, PlanError

MODEL = "gemini-3.1-flash-image"
GENERATE = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
KEY_VARIABLE = "GEMINI_API_KEY"
PRICE_USD = 0.07  # one Gemini 3.1 Flash Image image; the model has no free tier
TIMEOUT_SECONDS = 120
TYPES = {b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg"}  # the image formats kept, by their first bytes
WALLS = {"N": "north", "E": "east", "S": "south", "W": "west"}


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def prompt(room: dict, outline, style: dict) -> str:
    """The request for one furnished room of a variant, from its outline, pieces, and style."""
    x0, y0, x1, y1 = outline
    palette = ", ".join(f"{part} {colour}" for part, colour in style["colours"].items())
    pieces = "; ".join(
        f"{item['name']} {item['size'][0]} x {item['size'][1]} mm"
        + (f" against the {WALLS[item['against']]} wall" if item["against"] else " free standing")
        for item in room["items"]
    )
    return (
        f"An illustrative photoreal interior mood image of the room {room['name']}, {x1 - x0:.0f} x {y1 - y0:.0f} mm"
        f" clear, in the {style['name']} style: {style['look']}; palette {palette}. Furniture, width x depth: {pieces}."
        " Eye-level view from the room's entrance, natural daylight, no people, no text or labels."
        " It shows the mood only; the measured layout is in the portfolio's plans."
    )


def wanted(plan: dict, layouts: dict, folder: Path) -> list[tuple[dict, int, dict, str, Path]]:
    """(variant, floor number from 1, room, prompt, file stem) for each furnished room of each floor of
    each variant, in portfolio order; rooms are told apart by floor, as floors may repeat room names."""
    found = []
    for variant in layouts["variants"]:
        for number, (floor, furnished) in enumerate(zip(plan["floors"], variant["floors"]), 1):
            outlines = {room["name"]: room["outline"] for room in floor["rooms"]}
            for room in furnished["rooms"]:
                text = prompt(room, outlines[room["name"]], variant["style"])
                digest = hashlib.sha256(text.encode()).hexdigest()[:12]
                stem = folder / slug(variant["name"]) / f"floor-{number}-{slug(room['name'])}-{digest}"
                found.append((variant, number, room, text, stem))
    return found


def made(stem: Path) -> Path | None:
    """The image kept for a file stem, if it was made."""
    return next((path for path in (stem.with_suffix(s) for s in TYPES.values()) if path.exists()), None)


def current(plan: dict, layouts: dict, folder: Path) -> dict[tuple[str, int, str], Path]:
    """The images made from the current prompts, by variant name, floor number from 1, and room name."""
    return {
        (variant["name"], number, room["name"]): path
        for variant, number, room, _, stem in wanted(plan, layouts, folder)
        if (path := made(stem))
    }


def usd(count: int) -> str:
    return f"USD {count * PRICE_USD:.2f}"


def images(count: int) -> str:
    return f"{count} mood image{'s' if count != 1 else ''}"


def request_image(text: str) -> bytes:
    """One generateContent call for one image; its bytes. The key goes only in the request header."""
    body = {
        "contents": [{"parts": [{"text": text}]}],
        "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": "4:3"}},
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
        parts = [p for c in answer.get("candidates", []) for p in c["content"]["parts"] if "inlineData" in p]
        return base64.b64decode(parts[0]["inlineData"]["data"], validate=True)
    except (IndexError, KeyError, TypeError, AttributeError, binascii.Error):
        raise PlanError("Gemini answered with no image") from None


def generate(plan: dict, layouts: dict, folder: Path, yes: bool) -> str:
    """Make the missing mood images when yes, and return what was made and its cost. Raises NeedsOwner
    with the count and cost without yes, and PlanError without the key or on a Gemini error."""
    every = wanted(plan, layouts, folder)
    todo = [(text, stem) for *_, text, stem in every if not made(stem)]
    done = len(every) - len(todo)
    if not todo:
        return f"all {images(done)} already made; nothing requested"
    kept = f"; {done} already made" if done else ""
    cost = f"{images(len(todo))} to make, about USD {PRICE_USD:.2f} each, {usd(len(todo))} in all{kept}"
    if not yes:
        raise NeedsOwner(f"{cost}. Ask the owner; on the owner's yes for this run, rerun with --yes.")
    if not os.environ.get(KEY_VARIABLE):
        raise PlanError(f"{KEY_VARIABLE} is not set: put it in .env and run with uv run --env-file .env")
    for text, stem in todo:
        data = request_image(text)
        suffix = next((s for head, s in TYPES.items() if data.startswith(head)), None)
        if suffix is None:
            raise PlanError("Gemini answered with an image neither PNG nor JPEG")
        stem.parent.mkdir(parents=True, exist_ok=True)
        stem.with_suffix(suffix).write_bytes(data)
    return f"wrote {images(len(todo))} to work/mood/, about {usd(len(todo))}{kept}"
