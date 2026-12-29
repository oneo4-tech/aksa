"""Read a DWG or DXF floor plan, or vector PDF plans, into checked rooms, all in millimetres (#66).

The drawing's walls, windows, doors, and fixtures are found by the layer-name patterns
in references/layers.yaml, leaving out blocks named as furniture there. Each room comes from a label with its written clear size, such
as BEDROOM 1 12'0"X11'0" or the name above the size: parallel rays from the label collect
the wall candidates on each side, and the written size picks the opposite-wall pair, so a
bay window or an opening does not leak the outline. A room is checked when its sides and
area are within 1% of the written size. A room it cannot close stops the read for the owner when
its name matches a furnishable kind in references/furniture.yaml; any other is kept as a note on
its floor, with its closest outline, and the read goes on.

A DWG is converted to work/drawing.dxf with LibreDWG's dwg2dxf first.

A PDF has no layers: each page is a floor, its walls are the lines in the page's heaviest
pen, and its scale comes from a 1:N note or from the longest labelled dimension, cross-checked
against every other labelled dimension within 3%; or from the owner's --calibrate span. A
page that is mostly an image with few lines is a scan and is refused before any work. Doors,
windows, and fixtures are not recognised in a PDF.
"""

import itertools
import math
import re
import shutil
import statistics
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import ezdxf
import pymupdf
import yaml
from ezdxf import bbox, recover

LAYERS = Path(__file__).resolve().parents[1] / "references" / "layers.yaml"
FURNITURE = Path(__file__).resolve().parents[1] / "references" / "furniture.yaml"
UNITS = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}  # $INSUNITS code: mm per drawing unit
TOLERANCE = 0.01  # a derived room's sides and area against its written size
RAYS = 9  # parallel rays per side, spread over the middle 70% of the room's shorter side
SHEET_GAP = 1000  # mm; plans further apart than this are separate sheets
REACH = 20000  # mm; the nearest wall of a room without a written size lies within this
NAME_REACH = 1000  # mm from a size-only label up to the room name above it
POINT = 25.4 / 72  # mm of paper per PDF point
MISMATCH = 0.03  # a labelled dimension against the PDF scale
WALL_PEN = 0.8  # a PDF line is a wall face when its pen is at least this share of the heaviest
RASTER_SHARE = 0.3  # a PDF page whose images cover this share of it, with few lines, is a scan
RASTER_LINES = 200
NOTE = re.compile(r"\b1\s*:\s*(\d+)\b")
DIMENSION = re.compile(r"(\d{3,5})|(\d+)\s*'\s*-?\s*(\d+(?:\.\d+)?)?\s*\"?")  # mm, or feet-inches
ARROW = re.compile(r"up|dn|down", re.IGNORECASE)  # a stair arrow's note, written like a room name but no room
SIZE = re.compile(r"(\d+)\s*'\s*-?\s*(\d+(?:\.\d+)?)?\s*\"?\s*[xX×]\s*(\d+)\s*'\s*-?\s*(\d+(?:\.\d+)?)?\s*\"?")

Box = tuple[float, float, float, float]  # x0, y0, x1, y1
Segment = tuple[float, float, float, float]  # x0, y0, x1, y1


class PlanError(Exception):
    """The drawing cannot be read; the message names the cause and the fix (exit 1)."""


class BadInput(Exception):
    """An answer the drawing cannot take, such as a mark for a room it lacks (exit 2)."""


class NeedsOwner(Exception):
    """The read stops for the owner; the message lists what and the flag that answers it (exit 3)."""


@dataclass
class Drawing:
    """A drawing's elements in mm."""

    boundaries: list[Segment] = field(default_factory=list)  # wall faces and window frames
    walls: list[Segment] = field(default_factory=list)
    windows: list[Segment] = field(default_factory=list)
    doors: list[dict] = field(default_factory=list)  # swing arcs
    fixtures: list[Box] = field(default_factory=list)
    dimensions: list[dict] = field(default_factory=list)
    labels: list[tuple[str, float, float, str, float]] = field(default_factory=list)  # text, centre, layer, height
    layers: list[str] = field(default_factory=list)  # every layer name the drawing uses


# Pure core: rooms from labels and boundaries.


def written_size(text: str) -> tuple[float, float] | None:
    """A written feet-inches size, such as 12'0"X11'6", as (width, depth) in mm."""
    match = SIZE.search(text)
    if not match:
        return None
    feet_w, inch_w, feet_d, inch_d = (float(group or 0) for group in match.groups())
    return (feet_w * 12 + inch_w) * 25.4, (feet_d * 12 + inch_d) * 25.4


def room_labels(labels: list[tuple[str, float, float, str, float]]) -> list[dict]:
    """The room labels: each with a written size, named by its own text or by the nearest other label
    above it; and, with no written size, each other name in the layer and text height of a sized label
    (furniture notes on the same layer are written smaller), apart from stair arrows' Up and Dn."""
    sized = [(text, x, y) for text, x, y, _, _ in labels if written_size(text)]
    styles = {(layer, height) for text, _, _, layer, height in labels if written_size(text)}
    names = [
        (text.strip(), x, y, layer, height)
        for text, x, y, layer, height in labels
        if not written_size(text) and text.strip() and not ARROW.fullmatch(text.strip())
    ]
    rooms, used = [], set()
    for text, x, y in sized:
        name = SIZE.sub("", text).strip()
        if not name:
            above = [(math.dist((x, y), (nx, ny)), n, (nx, ny)) for n, nx, ny, _, _ in names if ny > y]
            near = [found for found in above if found[0] <= NAME_REACH]
            if near:
                _, name, at = min(near)
                used.add(at)
            else:
                name = f"ROOM AT {x:.0f},{y:.0f}"
        rooms.append({"name": name, "written": SIZE.search(text)[0].strip(), "at": (x, y)})
    for name, x, y, layer, height in names:
        same = any(layer == other and abs(height - size) <= 0.05 * size for other, size in styles)
        if same and (x, y) not in used:
            rooms.append({"name": name, "written": None, "at": (x, y)})
    return rooms


def hit(origin: tuple[float, float], direction: tuple[int, int], segments: list[Segment], reach: float) -> float | None:
    """The distance along an axis-parallel ray to the first segment it crosses, within reach."""
    ox, oy = origin
    dx, dy = direction
    best = math.inf
    for x0, y0, x1, y1 in segments:
        if dx:
            if y0 == y1 or not min(y0, y1) <= oy <= max(y0, y1):
                continue
            distance = (x0 + (oy - y0) * (x1 - x0) / (y1 - y0) - ox) * dx
        else:
            if x0 == x1 or not min(x0, x1) <= ox <= max(x0, x1):
                continue
            distance = (y0 + (ox - x0) * (y1 - y0) / (x1 - x0) - oy) * dy
        if 1 < distance < best:
            best = distance
    return best if best <= reach else None


def fit(at: tuple[float, float], written: tuple[float, float], segments: list[Segment]) -> tuple[Box, float] | None:
    """The outline whose opposite-wall pairs best match the written size, and its error; None when a side is open."""
    cx, cy = at
    short, reach = min(written), 2 * max(written)
    offsets = [(-0.35 + 0.7 * i / (RAYS - 1)) * short for i in range(RAYS)]
    candidates = []
    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        found = {hit((cx + o * dy * dy, cy + o * dx * dx), (dx, dy), segments, reach) for o in offsets}
        candidates.append(sorted(d for d in found if d is not None))
    if not all(candidates):
        return None
    left, right, down, up = candidates
    best = None
    for width, depth in (written, written[::-1]):
        across = min((abs(a + b - width) / width, a, b) for a in left for b in right)
        along = min((abs(a + b - depth) / depth, a, b) for a in down for b in up)
        error = max(across[0], along[0], abs((across[1] + across[2]) * (along[1] + along[2]) / (width * depth) - 1))
        if best is None or error < best[1]:
            best = ((cx - across[1], cy - along[1], cx + across[2], cy + along[2]), error)
    return best


def nearest_walls(at: tuple[float, float], segments: list[Segment]) -> Box | None:
    """The outline from the nearest walls on each side, the median of parallel rays so an opening on
    the label's line does not leak it; None when a side is open."""
    cx, cy = at
    sides = ((-1, 0), (1, 0), (0, -1), (0, 1))
    central = [hit(at, direction, segments, REACH) for direction in sides]
    if None in central:
        return None
    short = min(central[0] + central[1], central[2] + central[3])
    offsets = [(-0.35 + 0.7 * i / (RAYS - 1)) * short for i in range(RAYS)]
    left, right, down, up = (
        statistics.median(
            d for o in offsets if (d := hit((cx + o * dy * dy, cy + o * dx * dx), (dx, dy), segments, REACH))
        )
        for dx, dy in sides
    )
    return cx - left, cy - down, cx + right, cy + up


Mark = tuple[str, Box]  # an owner's --room: a room name and its outline


def rooms(drawing: Drawing, marks: dict[tuple, Box]) -> tuple[list[dict], list]:
    """The checked, unverified, and marked rooms, and the rooms it cannot close; marks by (name, label point)."""
    found, open_rooms = [], []
    for label in room_labels(drawing.labels):
        written = written_size(label["written"]) if label["written"] else None
        room = {
            "name": label["name"],
            "written": label["written"],
            "written_mm": [round(v, 1) for v in written] if written else None,
        }
        if (label["name"], label["at"]) in marks:
            outline = marks[label["name"], label["at"]]
            found.append(room | {"outline": list(outline), "status": "marked", "error_percent": None})
            continue
        if not written:
            outline = nearest_walls(label["at"], drawing.boundaries)
            if outline is not None:  # a name outside the walls, such as a sheet title, is no room
                found.append(
                    room | {"outline": [round(v, 1) for v in outline], "status": "unverified", "error_percent": None}
                )
            continue
        result = fit(label["at"], written, drawing.boundaries)
        if result is None or result[1] > TOLERANCE:
            open_rooms.append((room, label["at"], result))
            continue
        outline, error = result
        found.append(
            room
            | {"outline": [round(v, 1) for v in outline], "status": "checked", "error_percent": round(error * 100, 2)}
        )
    return found, open_rooms


def furnishable(name: str) -> bool:
    """Whether the room name fullmatches, ignoring case, a furnishable kind's pattern in references/furniture.yaml."""
    kinds = yaml.safe_load(FURNITURE.read_text())["rooms"].values()
    return any(re.fullmatch(pattern, name, re.IGNORECASE) for kind in kinds for pattern in kind["names"])


def closest(result) -> str:
    """What fit found for a room it cannot close."""
    if result is None:
        return "no wall found on at least one side"
    (x0, y0, x1, y1), error = result
    return f"closest walls {x1 - x0:.0f} x {y1 - y0:.0f} mm at {x0:.0f},{y0:.0f},{x1:.0f},{y1:.0f}, {error:.1%} off"


def note(room: dict, at: tuple[float, float], result) -> dict:
    """An unfurnished room it cannot close, as its floor's note: its label point and closest outline, if any."""
    outline, error = result if result else (None, None)
    return room | {
        "label_at": [round(v, 1) for v in at],
        "closest": [round(v, 1) for v in outline] if outline else None,
        "error_percent": round(error * 100, 2) if result else None,
    }


def not_closed(open_rooms) -> str:
    lines = ["could not close these furnishable rooms from the drawing's walls within 1% of their written sizes:"]
    for room, (x, y), result in open_rooms:
        w, d = room["written_mm"]
        lines.append(
            f"  {room['name']} (written {room['written']}, {w:.0f} x {d:.0f} mm, label at {x:.0f},{y:.0f}): "
            + closest(result)
        )
    lines.append(
        "Ask the owner to confirm or mark each one, then rerun with --room 'NAME=x0,y0,x1,y1' (mm, plan coordinates)."
    )
    return "\n".join(lines)


def distance(box: Box, x: float, y: float) -> float:
    """From the point to the box, 0 inside it."""
    x0, y0, x1, y1 = box
    return math.hypot(max(x0 - x, 0, x - x1), max(y0 - y, 0, y - y1))


def nearest(boxes: list[Box], x: float, y: float) -> int:
    """The index of the box nearest the point, the smallest of those holding it."""

    def key(i):
        x0, y0, x1, y1 = boxes[i]
        return distance(boxes[i], x, y), (x1 - x0) * (y1 - y0)

    return min(range(len(boxes)), key=key)


def split(drawing: Drawing) -> list[Drawing]:
    """The drawing's sheets: groups of boundaries less than SHEET_GAP apart that hold a room label, top left first."""
    cells, first_cell = set(), []
    for x0, y0, x1, y1 in drawing.boundaries:
        steps = math.ceil(math.hypot(x1 - x0, y1 - y0) / SHEET_GAP * 2) or 1
        along = [(x0 + (x1 - x0) * k / steps, y0 + (y1 - y0) * k / steps) for k in range(steps + 1)]
        mine = [(math.floor(x / SHEET_GAP), math.floor(y / SHEET_GAP)) for x, y in along]
        cells.update(mine)
        first_cell.append(mine[0])
    group: dict[tuple[int, int], int] = {}
    count = 0
    for start in cells:
        if start in group:
            continue
        group[start], stack = count, [start]
        while stack:
            cx, cy = stack.pop()
            for cell in ((cx + dx, cy + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                if cell in cells and cell not in group:
                    group[cell] = count
                    stack.append(cell)
        count += 1
    parts = [Drawing() for _ in range(count)]
    walls = len(drawing.walls)
    for index, segment in enumerate(drawing.boundaries):
        part = parts[group[first_cell[index]]]
        (part.walls if index < walls else part.windows).append(segment)
    boxes = []
    for part in parts:
        part.boundaries = part.walls + part.windows
        xs = [v for s in part.boundaries for v in (s[0], s[2])]
        ys = [v for s in part.boundaries for v in (s[1], s[3])]
        boxes.append((min(xs), min(ys), max(xs), max(ys)))
    for door in drawing.doors:
        parts[nearest(boxes, *door["centre"])].doors.append(door)
    for box in drawing.fixtures:
        parts[nearest(boxes, (box[0] + box[2]) / 2, (box[1] + box[3]) / 2)].fixtures.append(box)
    for dimension in drawing.dimensions:
        parts[nearest(boxes, *dimension["at"])].dimensions.append(dimension)
    for label in drawing.labels:
        parts[nearest(boxes, label[1], label[2])].labels.append(label)
    labelled = [(box, part) for box, part in zip(boxes, parts, strict=True) if room_labels(part.labels)]
    return [part for _, part in sorted(labelled, key=lambda pair: (-pair[0][3], pair[0][0]))]


def floors(drawing: Drawing, picks: list[int], marks: list[Mark]) -> list[dict]:
    """A floor per sheet picked, or the only sheet. Raises PlanError, BadInput, or NeedsOwner."""
    if not drawing.walls:
        raise PlanError(
            "found no wall lines: no layer matches the walls patterns of references/layers.yaml; the drawing's "
            f"layers are {', '.join(drawing.layers)}; add a pattern for its wall layer there (a change to this skill)"
        )
    unknown_marks(marks, drawing.labels)
    sheets = split(drawing)
    if not sheets:
        raise PlanError(
            "found no room label with a written size, such as BEDROOM 12'0\"X11'0\", near the walls; "
            "check the wall layers in references/layers.yaml"
        )
    if not picks and len(sheets) > 1:
        raise NeedsOwner(several_sheets(sheets))
    wrong = [n for n in picks if not 1 <= n <= len(sheets)]
    if wrong:
        raise BadInput(f"--sheet {wrong[0]} is not a sheet of the drawing; it holds sheets 1 to {len(sheets)}")
    picked = [sheets[number - 1] for number in picks or [1]]
    on_picked = {label["name"] for sheet in picked for label in room_labels(sheet.labels)}
    elsewhere = sorted({name for name, _ in marks} - on_picked)
    if elsewhere:
        raise BadInput(
            f"--room {', '.join(elsewhere)}: the room is on no picked sheet; pick its sheet with --sheet, or drop the mark"
        )
    return checked_floors([({"sheet": number}, sheets[number - 1]) for number in picks or [1]], marks)


def marked(sheets: list[Drawing], marks: list[Mark]) -> dict[tuple, Box]:
    """Each mark by the label it marks: of the rooms named so, the one whose label is nearest the marked outline,
    so floors that share room names are marked one by one."""
    labels = [(label["name"], label["at"]) for sheet in sheets for label in room_labels(sheet.labels)]
    found = {}
    for name, box in marks:
        named = [label for label in labels if label[0] == name]
        found[min(named, key=lambda label: distance(box, *label[1]))] = box
    return found


def checked_floors(sheets: list[tuple[dict, Drawing]], marks: list[Mark]) -> list[dict]:
    """A floor per sheet, each starting from its given keys, with the unfurnished rooms not closed as its notes.
    Raises NeedsOwner listing every furnishable room not closed."""
    found, open_rooms = [], []
    by_label = marked([sheet for _, sheet in sheets], marks)
    for keys, sheet in sheets:
        checked, failed = rooms(sheet, by_label)
        open_rooms += [room for room in failed if furnishable(room[0]["name"])]
        found.append(
            keys
            | {
                "rooms": checked,
                "walls": [[round(v, 1) for v in s] for s in sheet.walls],
                "windows": [[round(v, 1) for v in s] for s in in_walls(sheet.windows, checked)],
                "doors": sheet.doors,
                "fixtures": [[round(v, 1) for v in box] for box in sheet.fixtures],
                "dimensions": sheet.dimensions,
                "notes": [note(*room) for room in failed if not furnishable(room[0]["name"])],
            }
        )
    if open_rooms:
        raise NeedsOwner(not_closed(open_rooms))
    return found


def in_walls(windows: list[Segment], found: list[dict]) -> list[Segment]:
    """The windows that stand in a wall: a line wholly inside a room's outline is a symbol a drafter drew on
    the window layer, such as a hob or a cushion, and no window."""

    def within(segment, box) -> bool:
        return all(box[0] < x < box[2] for x in segment[::2]) and all(box[1] < y < box[3] for y in segment[1::2])

    return [s for s in windows if not any(within(s, room["outline"]) for room in found)]


def unknown_marks(marks: list[Mark], labels: list) -> None:
    """Raises BadInput when a --room names no room of the drawing."""
    names = {label["name"] for label in room_labels(labels)}
    unknown = sorted({name for name, _ in marks} - names)
    if unknown:
        raise BadInput(
            f"--room names no room of the drawing: {', '.join(unknown)}; its rooms are {', '.join(sorted(names))}"
        )


def several_sheets(sheets: list[Drawing]) -> str:
    lines = [f"the drawing holds {len(sheets)} sheets, separate plans side by side:"]
    for number, sheet in enumerate(sheets, 1):
        xs = [v for s in sheet.boundaries for v in (s[0], s[2])]
        ys = [v for s in sheet.boundaries for v in (s[1], s[3])]
        names = ", ".join(label["name"] for label in room_labels(sheet.labels))
        lines.append(
            f"  sheet {number}: {(max(xs) - min(xs)) / 1000:.1f} x {(max(ys) - min(ys)) / 1000:.1f} m "
            f"at {min(xs):.0f},{min(ys):.0f}, rooms {names}"
        )
    lines.append("Ask the owner which to read, then rerun with --sheet N; repeat --sheet to read several as floors.")
    return "\n".join(lines)


# Pure core: a PDF page into a Drawing.


@dataclass
class Page:
    """A PDF page's content in PDF points, y down from the page's top edge."""

    name: str  # input/<file> page <n>, for messages
    height: float
    lines: list[tuple[Segment, float]] = field(default_factory=list)  # each with its pen width
    texts: list[tuple[str, float, float, str, float]] = field(default_factory=list)  # text, centre, font, size
    image_share: float = 0.0  # of the page's area


def raster(page: Page) -> bool:
    return page.image_share >= RASTER_SHARE and len(page.lines) < RASTER_LINES


def dimension_mm(text: str) -> float | None:
    """A dimension label, such as 3658 (mm) or 12'0", in mm."""
    match = DIMENSION.fullmatch(text.strip())
    if not match:
        return None
    millimetres, feet, inches = match.groups()
    return float(millimetres) if millimetres else (float(feet) * 12 + float(inches or 0)) * 25.4


def labelled_dimensions(page: Page) -> list[dict]:
    """Each dimension label with its span: the longest fine axis-parallel line whose middle lies
    within 2.5 text heights of the label."""
    heaviest = max((pen for _, pen in page.lines), default=0)
    fine = [s for s, pen in page.lines if pen < WALL_PEN * heaviest and (s[0] == s[2] or s[1] == s[3])]
    found = []
    for text, x, y, _, size in page.texts:
        value = dimension_mm(text)
        near = [s for s in fine if math.dist((x, y), ((s[0] + s[2]) / 2, (s[1] + s[3]) / 2)) <= 2.5 * size]
        if value and near:
            span = max(math.dist(s[:2], s[2:]) for s in near)
            found.append({"label": text.strip(), "mm": value, "span": span, "at": (x, y)})
    return found


def page_scale(page: Page, calibrate: tuple[float, float, float] | None) -> tuple[float, str, list[dict]]:
    """The page's mm per PDF point, where it came from, and its labelled dimensions.

    From the owner's --calibrate span, else a 1:N note, else the longest labelled dimension;
    every other labelled dimension must agree within 3%. Raises NeedsOwner.
    """
    dimensions = labelled_dimensions(page)
    if calibrate:
        a, b, length = calibrate
        return length / (b - a), f"--calibrate {a:g},{b:g}={length:g}", dimensions
    notes = [int(m[1]) for text, *_ in page.texts if (m := NOTE.search(text))]
    if notes:
        scale, source, others = notes[0] * POINT, f"the scale note 1:{notes[0]}", dimensions
    elif len(dimensions) >= 2:
        reference = max(dimensions, key=lambda d: d["span"])
        scale, others = reference["mm"] / reference["span"], [d for d in dimensions if d is not reference]
        source = f"the dimension labelled {reference['label']} ({reference['span']:.1f} pt long)"
    else:
        seen = ", ".join(d["label"] for d in dimensions) or "none"
        raise NeedsOwner(
            f"{page.name} has no 1:N scale note and fewer than two dimension labels to read (found: {seen}); "
            "they may be drawn as outlines. Ask the owner for a horizontal span of a known length, then rerun with "
            "--calibrate a,b=MM: a and b its left and right x on the page in PDF points, MM its length in mm."
        )
    for other in others:
        measured = other["span"] * scale
        if abs(measured - other["mm"]) / other["mm"] > MISMATCH:
            raise NeedsOwner(
                f"{page.name}: {source} and the dimension labelled {other['label']} disagree: at that scale "
                f"it measures {measured:.0f} mm, {abs(measured - other['mm']) / other['mm']:.1%} off, over 3%. "
                "Ask the owner which is right, then rerun with --calibrate a,b=MM: a and b the left and right x "
                "of a horizontal span of known length on the page in PDF points, MM its length in mm."
            )
    return scale, source, dimensions


def page_drawing(page: Page, scale: float, dimensions: list[dict]) -> Drawing:
    """The page in mm, y up: its heaviest-pen lines as walls, its texts as labels."""
    heaviest = max((pen for _, pen in page.lines), default=0)

    def mm(x: float, y: float) -> tuple[float, float]:
        return x * scale, (page.height - y) * scale

    drawing = Drawing()
    drawing.walls = [(*mm(*s[:2]), *mm(*s[2:])) for s, pen in page.lines if pen >= WALL_PEN * heaviest]
    drawing.boundaries = drawing.walls
    drawing.dimensions = [
        {"measured": round(d["span"] * scale, 1), "label": d["label"], "at": [round(v, 1) for v in mm(*d["at"])]}
        for d in dimensions
    ]
    used = {d["at"] for d in dimensions}
    drawing.labels = [
        (text, *mm(x, y), font, size * scale)
        for text, x, y, font, size in page.texts
        if (x, y) not in used and not NOTE.search(text)
    ]
    return drawing


# Thin shell: the drawing file into a Drawing.


def patterns() -> dict[str, re.Pattern]:
    layers = yaml.safe_load(LAYERS.read_text())
    return {kind: re.compile("|".join(f"(?:{p})" for p in layers[kind]), re.IGNORECASE) for kind in layers}


def input_files(workspace: Path) -> list[Path]:
    """The one DWG or DXF, or the PDFs, in the workspace's input/, in name order."""
    folder = workspace / "input"
    kinds = (".dwg", ".dxf", ".pdf")
    found = sorted(p for p in folder.glob("*") if p.suffix.lower() in kinds) if folder.is_dir() else []
    pdfs = [p for p in found if p.suffix.lower() == ".pdf"]
    if not found or (len(found) > 1 and len(pdfs) != len(found)):
        names = ", ".join(p.name for p in found) or "none"
        raise PlanError(
            f"input/ of {workspace.name} needs exactly one DWG or DXF drawing, or one or more vector PDFs, "
            f"found {names}; leave one kind there"
        )
    return found


def flatten(entities, furniture: re.Pattern, layer: str | None = None, depth: int = 0):
    """Entities with their effective layer, block references expanded but furniture symbols left out (a sofa
    block is often inserted on the wall layer); layer 0 in a block takes its reference's layer."""
    for entity in entities:
        own = entity.dxf.get("layer", "0")
        effective = layer if layer and own == "0" else own
        if entity.dxftype() == "INSERT" and furniture.fullmatch(entity.dxf.name):
            continue
        if entity.dxftype() == "INSERT" and depth < 8:
            yield from flatten(entity.virtual_entities(), furniture, effective, depth + 1)
        else:
            yield entity, effective


def segments(entity, scale: float) -> list[Segment]:
    kind = entity.dxftype()
    if kind == "LINE":
        start, end = entity.dxf.start, entity.dxf.end
        points = [(start.x, start.y), (end.x, end.y)]
    elif kind == "LWPOLYLINE":
        points = [(x, y) for x, y, *_ in entity.get_points()]
        points += points[:1] if entity.closed else []
    else:
        return []
    return [(a[0] * scale, a[1] * scale, b[0] * scale, b[1] * scale) for a, b in itertools.pairwise(points)]


def elements(doc, scale: float) -> Drawing:
    kinds = patterns()
    drawing = Drawing()
    msp = doc.modelspace()
    drawing.layers = sorted({entity.dxf.get("layer", "0") for entity in msp})
    for entity, layer in flatten(msp, kinds["furniture"]):
        if kinds["walls"].fullmatch(layer):
            drawing.walls += segments(entity, scale)
        elif kinds["windows"].fullmatch(layer):
            drawing.windows += segments(entity, scale)
        elif kinds["doors"].fullmatch(layer) and entity.dxftype() == "ARC":
            centre = entity.dxf.center
            drawing.doors.append(
                {
                    "centre": [round(centre.x * scale, 1), round(centre.y * scale, 1)],
                    "radius": round(entity.dxf.radius * scale, 1),
                    "angles": [entity.dxf.start_angle, entity.dxf.end_angle],
                }
            )
    drawing.boundaries = drawing.walls + drawing.windows
    for entity in msp:
        if kinds["fixtures"].fullmatch(entity.dxf.get("layer", "0")):
            box = bbox.extents([entity])
            if box.has_data:
                drawing.fixtures.append(
                    (box.extmin.x * scale, box.extmin.y * scale, box.extmax.x * scale, box.extmax.y * scale)
                )
        elif entity.dxftype() == "DIMENSION" and entity.dimtype in (0, 1):
            point = entity.dxf.defpoint
            drawing.dimensions.append(
                {
                    "measured": round(entity.get_measurement() * scale, 1),
                    "at": [round(point.x * scale, 1), round(point.y * scale, 1)],
                }
            )
        elif entity.dxftype() in ("TEXT", "MTEXT"):
            text = entity.dxf.text if entity.dxftype() == "TEXT" else entity.plain_text()
            centre = bbox.extents([entity], fast=True).center
            height = entity.dxf.height if entity.dxftype() == "TEXT" else entity.dxf.get("char_height", 0)
            drawing.labels.append(
                (text, centre.x * scale, centre.y * scale, entity.dxf.get("layer", "0"), height * scale)
            )
    return drawing


def convert(path: Path, workspace: Path) -> Path:
    """A DWG as work/drawing.dxf, through LibreDWG's dwg2dxf."""
    converter = shutil.which("dwg2dxf")
    if not converter:
        raise PlanError(
            f"reading {path.name} needs LibreDWG's dwg2dxf, which is not on PATH; "
            "install it with brew install libredwg (README, Setup), or save the drawing as DXF"
        )
    target = workspace / "work" / "drawing.dxf"
    target.parent.mkdir(exist_ok=True)
    target.unlink(missing_ok=True)
    result = subprocess.run(
        [converter, "-y", "-o", str(target), str(path)], check=False, capture_output=True, text=True
    )
    if result.returncode or not target.exists():
        errors = [line.strip() for line in result.stderr.splitlines() if "ERROR" in line]
        raise PlanError(
            f"LibreDWG cannot read {path.name} ({errors[0] if errors else f'exit {result.returncode}'}); "
            "its DWG version may be unsupported (tested: AutoCAD 2018, AC1032): "
            "save it as DXF, or as AutoCAD 2018 DWG, from the CAD program and rerun"
        )
    return target


def load(path: Path):
    try:
        doc, _ = recover.readfile(path)
    except (OSError, ezdxf.DXFStructureError) as error:
        raise PlanError(
            f"cannot read {path.name} ({error}); export it again as DXF or DWG from the CAD program"
        ) from error
    code = doc.header.get("$INSUNITS", 0)
    if code not in UNITS:
        raise PlanError(
            f"{path.name} has no supported drawing units ($INSUNITS {code}); set them to millimetres or inches in the CAD program"
        )
    return doc, UNITS[code]


def pdf_pages(path: Path) -> list[Page]:
    try:
        doc = pymupdf.open(path)
    except (pymupdf.FileDataError, RuntimeError) as error:
        raise PlanError(f"cannot read {path.name} ({error}); export it again as PDF from the CAD program") from error
    pages = []
    for number, pdf_page in enumerate(doc, 1):
        page = Page(f"input/{path.name} page {number}", pdf_page.rect.height)
        for path_ in pdf_page.get_drawings():
            pen = path_.get("width") or 0
            for item in path_["items"]:
                if item[0] == "l":
                    page.lines.append(((item[1].x, item[1].y, item[2].x, item[2].y), pen))
                elif item[0] == "re":
                    r = item[1]
                    for s in faces((r.x0, r.y0, r.x1, r.y1)):
                        page.lines.append((s, pen))
        for block in pdf_page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                spans = line["spans"]
                x0, y0, x1, y1 = line["bbox"]
                text = "".join(span["text"] for span in spans)
                page.texts.append((text, (x0 + x1) / 2, (y0 + y1) / 2, spans[0]["font"], max(s["size"] for s in spans)))
        area = pdf_page.rect.width * pdf_page.rect.height
        covered = sum(abs(pymupdf.Rect(info["bbox"]) & pdf_page.rect) for info in pdf_page.get_image_info())
        page.image_share = min(covered / area, 1.0)
        pages.append(page)
    return pages


def faces(box: Box) -> list[Segment]:
    x0, y0, x1, y1 = box
    return [(x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)]


def read_pdfs(paths: list[Path], picks: list[int], marks: list[Mark], calibrate) -> list[dict]:
    """A floor per page of the PDFs, in name and page order."""
    if picks:
        raise BadInput("--sheet picks a sheet of a DWG or DXF drawing; each PDF page is read as a floor")
    pages = [(path, number, page) for path in paths for number, page in enumerate(pdf_pages(path), 1)]
    scans = [page.name for _, _, page in pages if raster(page)]
    if scans:
        raise PlanError(
            f"{', '.join(scans)}: a raster or scanned image, with no measurable lines; only DWG, DXF, or vector PDF "
            "are supported: ask for the drawing as DWG or DXF, or as a PDF exported from the CAD program"
        )
    sheets = []
    for path, number, page in pages:
        scale, source, dimensions = page_scale(page, calibrate)
        keys = {
            "source": f"input/{path.name}",
            "page": number,
            "scale": {"mm_per_point": round(scale, 4), "from": source},
        }
        sheets.append((keys, page_drawing(page, scale, dimensions)))
    unknown_marks(marks, [label for _, drawing in sheets for label in drawing.labels])
    if not any(room_labels(drawing.labels) for _, drawing in sheets):
        raise PlanError(
            "found no room label with a written size, such as BEDROOM 12'0\"X11'0\", in the PDF text; "
            "its labels may be drawn as outlines: ask for a PDF exported with text, or the DWG or DXF"
        )
    return checked_floors(sheets, marks)


def read(
    workspace: Path, picks: list[int], marks: list[Mark], calibrate: tuple[float, float, float] | None = None
) -> dict:
    """The plan of the workspace's drawing: a floor per sheet picked, or per PDF page, with the owner's
    marked outlines and, for PDFs, the owner's --calibrate span.

    Raises PlanError, BadInput, or NeedsOwner.
    """
    paths = input_files(workspace)
    if paths[0].suffix.lower() == ".pdf":
        names = ", ".join(f"input/{path.name}" for path in paths)
        return {"source": names, "units": "mm", "floors": read_pdfs(paths, picks, marks, calibrate)}
    if calibrate:
        raise BadInput("--calibrate scales a PDF plan; a DWG or DXF drawing carries its own units")
    path = paths[0]
    doc, scale = load(convert(path, workspace) if path.suffix.lower() == ".dwg" else path)
    return {"source": f"input/{path.name}", "units": "mm", "floors": floors(elements(doc, scale), picks, marks)}
