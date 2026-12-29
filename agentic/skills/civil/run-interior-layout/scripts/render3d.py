"""The portfolio's 3D views, rendered in Blender from work/plan.json and work/layouts.json (#66).

scene(floor, items, view, shown, colours) is pure: the scene description of one view, all in the
plan's millimetres: the room floors, the walls and windows of plan.json cut at FULL, or at LOW where
a shown room lies behind them as seen from the camera, its fixtures, and each layouts.json piece as
the typed parts of its kind (a bed's base, mattress, duvet, headboard, and pillows; a sofa's seat,
back, and arms; tables on legs; storage with doors or drawers and handles), back to the wall it
stands against, inside its plan box; then the fixed camera, lights, and render settings.
scripts/blender_scene.py, run by `blender -b -P`, builds and renders that description and holds no
layout logic. views() renders a view per furnished room and a cutaway per floor of each variant,
cached in a folder by a hash of the scene and of blender_scene.py, so an unchanged view is never
rendered twice.
"""

import hashlib
import itertools
import json
import math
import shutil
import subprocess
import time
from pathlib import Path

import layout
from plan import PlanError

BLENDER_SCENE = Path(__file__).resolve().parent / "blender_scene.py"
INSTALL = "brew install --cask blender"
FULL = 2400  # mm: walls with no shown room behind them stand this high
LOW = 450  # mm: a wall with a shown room behind it, seen from the camera, is cut this low so its furniture shows
BEHIND = (300, 600, 900)  # mm behind a wall face, seen from the camera, past its thickness, where a room hides
STEP = 300  # mm: walls are cut in pieces at most this long
SILL, HEAD = 900, 2100  # mm: a window's glass runs from its sill to its head
FIXTURE_HEIGHT = 850  # mm: plan.json gives fixtures no height; drawn at counter height
ROOM_MARGIN = 300  # mm of plan shown round a room in its view
AZIMUTH, ELEVATION, LENS = -58, 42, 32  # degrees, degrees, mm: the camera, above the south east
DISTANCE = 1.55  # the camera's distance from the view's centre, in view sizes
CAMERA = (math.cos(math.radians(AZIMUTH)), math.sin(math.radians(AZIMUTH)))  # towards it, in plan
RESOLUTION, SAMPLES = (1400, 1050), 96
COLOURS = {
    "fabric": "#cfc3b0",
    "linen": "#f6f2ea",
    "dark": "#3a2c22",
    "brass": "#b08d57",
    "black": "#141618",
    "wall": "#f2f0ec",
    "floor": "#a87b52",
    "tile": "#b9b3a9",  # a grey stone floor, so a kitchen counter reads against it
    "ground": "#d9dee3",
    "glass": "#a9c4d6",
    "fixture": "#f1f1ef",
}


def bounds(floor: dict) -> tuple[float, float, float, float]:
    """The box round a floor's walls, windows, and room outlines."""
    xs, ys = [], []
    for x0, y0, x1, y1 in floor["walls"] + floor["windows"] + [room["outline"] for room in floor["rooms"]]:
        xs += [x0, x1]
        ys += [y0, y1]
    return min(xs), min(ys), max(xs), max(ys)


def grow(box, by: float) -> tuple[float, float, float, float]:
    return box[0] - by, box[1] - by, box[2] + by, box[3] + by


def facing(item: dict, items: list[dict]) -> str:
    """The side of its box a piece's back is on: the wall it stands against; for free seating, the side
    away from the nearest table; for any other free piece, the side that runs along its longer edge."""
    if item["against"]:
        return item["against"]
    x0, y0, x1, y1 = item["box"]
    tables = [i for i in items if i is not item and i["kind"] in ("coffee table", "table")]
    if item["kind"] == "seating" and tables:
        middle = ((x0 + x1) / 2, (y0 + y1) / 2)
        tx0, ty0, tx1, ty1 = min(
            (t["box"] for t in tables), key=lambda b: math.dist(middle, ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2))
        )
        dx, dy = (tx0 + tx1) / 2 - middle[0], (ty0 + ty1) / 2 - middle[1]
        if abs(dx) > abs(dy):
            return "W" if dx > 0 else "E"
        return "S" if dy > 0 else "N"
    return "N" if x1 - x0 >= y1 - y0 else "E"


def frame(box, side: str):
    """to_plan(u, v), from mm along the piece's back (u) and out from it (v) to plan x, y; with the
    piece's length along its back and its depth."""
    x0, y0, x1, y1 = box
    to_plan = {
        "N": lambda u, v: (x0 + u, y1 - v),
        "S": lambda u, v: (x1 - u, y0 + v),
        "E": lambda u, v: (x1 - v, y1 - u),
        "W": lambda u, v: (x0 + v, y0 + u),
    }[side]
    length, depth = (x1 - x0, y1 - y0) if side in "NS" else (y1 - y0, x1 - x0)
    return to_plan, length, depth


def legs(put, u0, v0, u1, v1, height, size, material="dark", name="leg"):
    """Four legs size mm square, from the floor to height, in the corners of u0..u1 by v0..v1."""
    for u, v in itertools.product((u0, u1 - size), (v0, v1 - size)):
        put(name, u, v, u + size, v + size, 0, height, material, 2)


def bed(put, length, depth, height):
    legs(put, 30, 100, length - 30, depth - 30, 80, 60)
    put("headboard", 0, 0, length, 70, 0, 1100, "fabric", 25)
    put("base", 0, 70, length, depth, 80, 300, "wood", 12)
    put("mattress", 20, 90, length - 20, depth - 15, 300, height - 40, "linen", 50)
    put("duvet", 0, 0.36 * depth, length, depth, 260, height, "accent", 30)
    for u in (0.07, 0.53):
        put("pillow", u * length, 110, (u + 0.4) * length, 420, height - 40, height + 100, "linen", 60)


def seating(put, length, depth, height, seats):
    arm, back = (170, 220) if seats > 1 else (150, 200)
    legs(put, 30, 30, length - 30, depth - 30, 60, 40, name="foot")
    put("base", arm, back, length - arm, depth, 60, 260, "fabric", 30)
    put("back", arm, 0, length - arm, back, 60, height - 30, "fabric", 40)
    for u in (0, length - arm):
        put("arm", u, 0, u + arm, depth, 60, 600, "fabric", 50)
    span = (length - 2 * arm) / seats
    for k in range(seats):
        u0, u1 = arm + k * span + 5, arm + (k + 1) * span - 5
        put("seat", u0, back, u1, depth - 10, 260, 430, "fabric", 50)
        put("back cushion", u0, back, u1, back + 150, 430, height - 60, "fabric", 60)


def table(put, length, depth, height):
    put("top", 0, 0, length, depth, height - 35, height, "wood", 8)
    legs(put, 40, 40, length - 40, depth - 40, height - 35, 45, "wood")


def coffee_table(put, length, depth, height):
    table(put, length, depth, height)
    put("book", 0.6 * length, 0.3 * depth, 0.78 * length, 0.6 * depth, height, height + 50, "linen", 5)


def side_table(put, length, depth, height):
    table(put, length, depth, height)
    u, v = length / 2, depth / 2
    put("lamp", u - 40, v - 40, u + 40, v + 40, height, height + 300, "brass", 10)
    put("shade", u - 110, v - 110, u + 110, v + 110, height + 300, height + 480, "linen", 30)


def dining_set(put, length, depth, height):
    """A table across the middle of the box, along its longer side, with two chairs pulled in at each long side."""
    put("top", 0, 250, length, depth - 250, height - 35, height, "wood", 8)
    legs(put, 50, 300, length - 50, depth - 300, height - 35, 60, "wood")
    for u, ((v0, v1), (b0, b1)) in itertools.product(
        (length / 4, 3 * length / 4), (((0, 430), (0, 45)), ((depth - 430, depth), (depth - 45, depth)))
    ):
        put("chair seat", u - 220, v0, u + 220, v1, 420, 460, "wood", 6)
        put("chair back", u - 220, b0, u + 220, b1, 460, 900, "wood", 6)
        legs(put, u - 210, v0 + 10, u + 210, v1 - 10, 420, 35, "wood", "chair leg")


def tv_unit(put, length, depth, height):
    legs(put, 40, 40, length - 40, depth - 40, 80, 50)
    put("body", 0, 0, length, depth - 20, 80, height, "wood", 12)
    for k in range(3):
        put("door", k * length / 3 + 3, depth - 20, (k + 1) * length / 3 - 3, depth, 100, height - 20, "wood", 6)
    put("stand", length / 2 - 120, 120, length / 2 + 120, 260, height, height + 40, "black", 5)
    width = 0.76 * length
    put(
        "screen",
        (length - width) / 2,
        170,
        (length + width) / 2,
        210,
        height + 40,
        height + 40 + width * 9 / 16,
        "black",
        5,
    )


def wardrobe(put, length, depth, height):
    put("body", 0, 0, length, depth - 40, 0, height, "wood", 10)
    doors = max(2, round(length / 600))
    for k in range(doors):
        u0, u1 = k * length / doors, (k + 1) * length / doors
        put("door", u0 + 2, depth - 40, u1 - 2, depth - 15, 40, height - 40, "wood", 6)
        u = u1 - 60 if k % 2 == 0 else u0 + 60  # by the meeting edge of each pair
        put("handle", u - 10, depth - 15, u + 10, depth, 900, 1300, "brass", 4)


def chest(put, length, depth, height, drawers: bool):
    """A dresser of three drawers one above another, or a sideboard of three doors side by side."""
    legs(put, 30, 30, length - 30, depth - 30, 100, 40)
    put("body", 0, 0, length, depth - 20, 100, height, "wood", 10)
    for k in range(3):
        if drawers:
            z0, z1 = 130 + k * (height - 160) / 3, 130 + (k + 1) * (height - 160) / 3
            put("drawer", 20, depth - 20, length - 20, depth - 8, z0 + 5, z1 - 5, "wood", 5)
            put(
                "handle",
                length / 2 - 80,
                depth - 8,
                length / 2 + 80,
                depth,
                (z0 + z1) / 2 - 10,
                (z0 + z1) / 2 + 10,
                "brass",
                3,
            )
        else:
            u0, u1 = k * length / 3 + 5, (k + 1) * length / 3 - 5
            put("door", u0, depth - 20, u1, depth - 8, 130, height - 30, "wood", 5)
            u = (u0 + u1) / 2
            put("handle", u - 10, depth - 8, u + 10, depth, height - 250, height - 90, "brass", 3)


def bookshelf(put, length, depth, height):
    for u in (0, length - 20):
        put("side", u, 0, u + 20, depth, 0, height, "wood", 4)
    put("back panel", 20, 0, length - 20, 15, 0, height, "wood", 2)
    levels = [k * (height - 25) / 4 for k in range(5)]
    for z in levels:
        put("shelf", 20, 15, length - 20, depth, z, z + 25, "wood", 4)
    for k, (z, top) in enumerate(itertools.pairwise(levels)):
        for j, (a, b) in enumerate(((0.05, 0.4), (0.5, 0.8))):
            tall = (top - z - 25) * (0.75 if (j + k) % 2 else 0.6)
            material = ("linen", "accent", "dark")[(j + k) % 3]
            put(
                "book",
                20 + a * (length - 40),
                40,
                20 + b * (length - 40),
                depth - 30,
                z + 25,
                z + 25 + tall,
                material,
                3,
            )


MODELS = {
    "double bed": bed,
    "three-seat sofa": lambda put, length, depth, height: seating(put, length, depth, height, 3),
    "armchair": lambda put, length, depth, height: seating(put, length, depth, height, 1),
    "coffee table": coffee_table,
    "side table": side_table,
    "desk": table,
    "dining set": dining_set,
    "tv unit": tv_unit,
    "wardrobe": wardrobe,
    "dresser": lambda put, length, depth, height: chest(put, length, depth, height, drawers=True),
    "sideboard": lambda put, length, depth, height: chest(put, length, depth, height, drawers=False),
    "bookshelf": bookshelf,
}


def parts(item: dict, items: list[dict], height: float) -> list[dict]:
    """The piece's parts by its type, each a named box in plan mm with its heights and material."""
    to_plan, length, depth = frame(item["box"], facing(item, items))
    found = []

    def put(name, u0, v0, u1, v1, z0, z1, material, bevel):
        (ax, ay), (bx, by) = to_plan(u0, v0), to_plan(u1, v1)
        box = [round(min(ax, bx), 1), round(min(ay, by), 1), round(max(ax, bx), 1), round(max(ay, by), 1)]
        found.append(
            {"part": name, "box": box, "z": [round(z0, 1), round(z1, 1)], "material": material, "bevel": bevel}
        )

    MODELS[item["name"]](put, length, depth, height)
    return found


def clip(segment, view) -> tuple[float, ...] | None:
    """The part of segment x0, y0, x1, y1 inside the box view, or None (Liang-Barsky)."""
    x0, y0, x1, y1 = segment
    dx, dy = x1 - x0, y1 - y0
    low, high = 0.0, 1.0
    for p, q in ((-dx, x0 - view[0]), (dx, view[2] - x0), (-dy, y0 - view[1]), (dy, view[3] - y0)):
        if p == 0:
            if q < 0:
                return None
            continue
        t = q / p
        if p < 0:
            low = max(low, t)
        else:
            high = min(high, t)
    if low >= high:
        return None
    return x0 + low * dx, y0 + low * dy, x0 + high * dx, y0 + high * dy


def inside(point, box) -> bool:
    return box[0] <= point[0] <= box[2] and box[1] <= point[1] <= box[3]


def cut(floor: dict, a, b, shown: list[str]) -> float:
    """The height a wall from a to b is cut at: LOW when a shown room lies at one of the BEHIND distances
    behind its middle, seen from the camera, so the wall would hide that room's furniture; else FULL."""
    x, y = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    behind = [(x - d * CAMERA[0], y - d * CAMERA[1]) for d in BEHIND]
    rooms = [r["outline"] for r in floor["rooms"] if r["name"] in shown]
    return LOW if any(inside(point, outline) for point in behind for outline in rooms) else FULL


def runs(floor: dict, line, shown: list[str]) -> list[tuple[list[float], float]]:
    """line cut in pieces at most STEP long, joined again where neighbours share a cut height: (segment, height)."""
    count = max(1, math.ceil(math.dist(line[:2], line[2:]) / STEP))
    points = [
        (line[0] + (line[2] - line[0]) * k / count, line[1] + (line[3] - line[1]) * k / count) for k in range(count + 1)
    ]
    found = []
    for a, b in itertools.pairwise(points):
        height = cut(floor, a, b, shown)
        if found and found[-1][1] == height:
            found[-1] = ([*found[-1][0][:2], *b], height)
        else:
            found.append(([*a, *b], height))
    return [([round(v, 1) for v in segment], height) for segment, height in found]


def scene(floor: dict, items: list[dict], view, shown: list[str], colours: dict, title: str = "") -> dict:
    """The scene description of the part of floor inside view, with the layouts.json pieces items:
    each in its typed parts at its catalogue height; walls cut low in front of the rooms named in shown."""
    walls = []
    for line in floor["walls"]:
        if part := clip(line, view):
            walls += [
                {"line": segment, "z": [0, height], "material": "wall"} for segment, height in runs(floor, part, shown)
            ]
    for line in floor["windows"]:
        if part := clip(line, view):
            for segment, height in runs(floor, part, shown):
                for z0, z1, material in ((0, SILL, "wall"), (SILL, HEAD, "glass"), (HEAD, FULL, "wall")):
                    if height > z0:
                        walls.append({"line": segment, "z": [z0, min(z1, height)], "material": material})
    floors = []
    for room in floor["rooms"]:
        x0, y0, x1, y1 = room["outline"]
        box = [max(x0, view[0]), max(y0, view[1]), min(x1, view[2]), min(y1, view[3])]
        if box[0] < box[2] and box[1] < box[3]:
            furnished = any(
                inside(((i["box"][0] + i["box"][2]) / 2, (i["box"][1] + i["box"][3]) / 2), room["outline"])
                for i in items
            )
            floors.append({"box": box, "material": "floor" if furnished else "tile"})
    fixtures = [
        {"box": list(f), "z": [0, FIXTURE_HEIGHT], "material": "fixture"}
        for f in floor["fixtures"]
        if inside(f[:2], view) and inside(f[2:], view)
    ]
    pieces = [
        {
            "name": item["name"],
            "box": item["box"],
            "parts": parts(item, items, layout.CATALOGUE["pieces"][item["name"]]["height"]),
        }
        for item in items
    ]
    cx, cy = (view[0] + view[2]) / 2, (view[1] + view[3]) / 2
    size = max(view[2] - view[0], view[3] - view[1])
    distance, elevation = DISTANCE * size, math.radians(ELEVATION)
    location = [
        cx + distance * math.cos(elevation) * CAMERA[0],
        cy + distance * math.cos(elevation) * CAMERA[1],
        distance * math.sin(elevation),
    ]
    return {
        "title": title,
        "view": list(view),
        "ground": list(view),
        "floors": floors,
        "walls": walls,
        "fixtures": fixtures,
        "pieces": pieces,
        "materials": {**COLOURS, "wood": colours["furniture"], "accent": colours["accent"]},
        "camera": {"location": [round(v, 1) for v in location], "target": [cx, cy, 300], "lens": LENS},
        "lights": [
            {"type": "SUN", "rotation": [50, 10, 150], "energy": 3.0, "angle": 8, "colour": [1.0, 0.95, 0.88]},
            {"type": "AREA", "location": [cx, cy, 3200], "size": size, "energy": 70 * size / 1000, "colour": [1, 1, 1]},
        ],
        "render": {"resolution": list(RESOLUTION), "samples": SAMPLES},
    }


def run_blender(description: Path, png: Path) -> None:
    """Render the scene description file to png with blender_scene.py in Blender, headless; Blender
    also lists the objects it built in png's .objects.json. Raises PlanError naming the fix."""
    blender = shutil.which("blender")
    if blender is None:
        raise PlanError(f"Blender is not installed (no blender on PATH), and it renders the 3D views: run `{INSTALL}`")
    command = [blender, "-b", "--factory-startup", "--python-exit-code", "1", "-P", str(BLENDER_SCENE)]
    result = subprocess.run([*command, "--", str(description), str(png)], check=False, capture_output=True, text=True)
    if result.returncode or not png.exists():
        tail = "\n".join((result.stdout + result.stderr).strip().splitlines()[-5:])
        raise PlanError(f"Blender could not render {description.name} (exit {result.returncode}):\n{tail}")


def render(scene: dict, folder: Path) -> tuple[Path, float | None]:
    """The PNG of scene in folder, named by a hash of the scene and of blender_scene.py, and the seconds
    Blender took; None when an earlier render of the same scene was reused."""
    text = json.dumps(scene, sort_keys=True)
    key = hashlib.sha256(text.encode() + BLENDER_SCENE.read_bytes()).hexdigest()[:16]
    png = folder / f"{key}.png"
    if png.exists():
        return png, None
    folder.mkdir(parents=True, exist_ok=True)
    description = folder / f"{key}.json"
    description.write_text(text)
    start = time.monotonic()
    run_blender(description, png)
    return png, time.monotonic() - start


def views(plan: dict, layouts: dict, folder: Path) -> tuple[dict, str]:
    """Render each variant's view of each furnished room and cutaway of each floor into folder. Returns
    their PNGs by (variant name, floor number from 1, room name, or None for the cutaway), and a summary
    of what was rendered and how long it took."""
    found, seconds = {}, []
    for variant in layouts["variants"]:
        colours = variant["style"]["colours"]
        for number, (floor, furnished) in enumerate(zip(plan["floors"], variant["floors"]), 1):
            title = f"{variant['name']}, Floor {number}"
            items = [item for room in furnished["rooms"] for item in room["items"]]
            shown = [room["name"] for room in floor["rooms"]]
            wanted = [(None, scene(floor, items, bounds(floor), shown, colours, f"{title}, cutaway"))]
            for room in furnished["rooms"]:
                outline = next(r["outline"] for r in floor["rooms"] if r["name"] == room["name"])
                view = grow(outline, ROOM_MARGIN)
                wanted.append(
                    (
                        room["name"],
                        scene(floor, room["items"], view, [room["name"]], colours, f"{title}, {room['name']}"),
                    )
                )
            for name, description in wanted:
                found[(variant["name"], number, name)], took = render(description, folder)
                if took is not None:
                    seconds.append(took)
    summary = f"3D views: {len(seconds)} rendered in Blender"
    if seconds:
        summary += f" ({sum(seconds) / len(seconds):.0f} s each on average, longest {max(seconds):.0f} s)"
    return found, summary + f", {len(found) - len(seconds)} reused from work/3d/"
