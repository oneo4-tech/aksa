"""Read a DWG or DXF floor plan into checked rooms, all in millimetres (#66).

The drawing's walls, windows, doors, and fixtures are found by the layer-name patterns
in references/layers.yaml. Each room comes from a label with its written clear size, such
as BEDROOM 1 12'0"X11'0" or the name above the size: parallel rays from the label collect
the wall candidates on each side, and the written size picks the opposite-wall pair, so a
bay window or an opening does not leak the outline. A room is checked when its sides and
area are within 1% of the written size; otherwise the read stops for the owner.

A DWG is converted to work/drawing.dxf with LibreDWG's dwg2dxf first.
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
import yaml
from ezdxf import bbox, recover

LAYERS = Path(__file__).resolve().parents[1] / "references" / "layers.yaml"
UNITS = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}  # $INSUNITS code: mm per drawing unit
TOLERANCE = 0.01  # a derived room's sides and area against its written size
RAYS = 9  # parallel rays per side, spread over the middle 70% of the room's shorter side
SHEET_GAP = 1000  # mm; plans further apart than this are separate sheets
REACH = 20000  # mm; the nearest wall of a room without a written size lies within this
NAME_REACH = 1000  # mm from a size-only label up to the room name above it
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
    (furniture notes on the same layer are written smaller)."""
    sized = [(text, x, y) for text, x, y, _, _ in labels if written_size(text)]
    styles = {(layer, height) for text, _, _, layer, height in labels if written_size(text)}
    names = [
        (text.strip(), x, y, layer, height)
        for text, x, y, layer, height in labels
        if not written_size(text) and text.strip()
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


def rooms(drawing: Drawing, marks: dict[str, Box]) -> tuple[list[dict], list]:
    """The checked, unverified, and marked rooms, and the rooms it cannot close."""
    found, open_rooms = [], []
    for label in room_labels(drawing.labels):
        written = written_size(label["written"]) if label["written"] else None
        room = {
            "name": label["name"],
            "written": label["written"],
            "written_mm": [round(v, 1) for v in written] if written else None,
        }
        if label["name"] in marks:
            found.append(room | {"outline": list(marks[label["name"]]), "status": "marked", "error_percent": None})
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


def not_closed(open_rooms) -> str:
    lines = ["could not close these rooms from the drawing's walls within 1% of their written sizes:"]
    for room, (x, y), result in open_rooms:
        w, d = room["written_mm"]
        if result is None:
            seen = "no wall found on at least one side"
        else:
            (x0, y0, x1, y1), error = result
            seen = f"closest walls {x1 - x0:.0f} x {y1 - y0:.0f} mm at {x0:.0f},{y0:.0f},{x1:.0f},{y1:.0f}, {error:.1%} off"
        lines.append(
            f"  {room['name']} (written {room['written']}, {w:.0f} x {d:.0f} mm, label at {x:.0f},{y:.0f}): {seen}"
        )
    lines.append(
        "Ask the owner to confirm or mark each one, then rerun with --room 'NAME=x0,y0,x1,y1' (mm, plan coordinates)."
    )
    return "\n".join(lines)


def nearest(boxes: list[Box], x: float, y: float) -> int:
    """The index of the box nearest the point, the smallest of those holding it."""

    def key(i):
        x0, y0, x1, y1 = boxes[i]
        return math.hypot(max(x0 - x, 0, x - x1), max(y0 - y, 0, y - y1)), (x1 - x0) * (y1 - y0)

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


def floors(drawing: Drawing, picks: list[int], marks: dict[str, Box]) -> list[dict]:
    """A floor per sheet picked, or the only sheet. Raises PlanError, BadInput, or NeedsOwner."""
    if not drawing.walls:
        raise PlanError(
            "found no wall lines: no layer matches the walls patterns of references/layers.yaml; the drawing's "
            f"layers are {', '.join(drawing.layers)}; add a pattern for its wall layer there (a change to this skill)"
        )
    names = {label["name"] for label in room_labels(drawing.labels)}
    unknown = sorted(set(marks) - names)
    if unknown:
        raise BadInput(
            f"--room names no room of the drawing: {', '.join(unknown)}; its rooms are {', '.join(sorted(names))}"
        )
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
    found, open_rooms = [], []
    for number in picks or [1]:
        sheet = sheets[number - 1]
        checked, failed = rooms(sheet, marks)
        open_rooms += failed
        found.append(
            {
                "sheet": number,
                "rooms": checked,
                "walls": [[round(v, 1) for v in s] for s in sheet.walls],
                "windows": [[round(v, 1) for v in s] for s in sheet.windows],
                "doors": sheet.doors,
                "fixtures": [[round(v, 1) for v in box] for box in sheet.fixtures],
                "dimensions": sheet.dimensions,
            }
        )
    if open_rooms:
        raise NeedsOwner(not_closed(open_rooms))
    return found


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


# Thin shell: the drawing file into a Drawing.


def patterns() -> dict[str, re.Pattern]:
    layers = yaml.safe_load(LAYERS.read_text())
    return {kind: re.compile("|".join(f"(?:{p})" for p in layers[kind]), re.IGNORECASE) for kind in layers}


def drawing_file(workspace: Path) -> Path:
    """The one DWG or DXF in the workspace's input/."""
    folder = workspace / "input"
    found = sorted(p for p in folder.glob("*") if p.suffix.lower() in (".dwg", ".dxf")) if folder.is_dir() else []
    if len(found) != 1:
        names = ", ".join(p.name for p in found) or "none"
        raise PlanError(
            f"input/ of {workspace.name} needs exactly one DWG or DXF drawing, found {names}; put one there"
        )
    return found[0]


def flatten(entities, layer: str | None = None, depth: int = 0):
    """Entities with their effective layer, block references expanded; layer 0 in a block takes its reference's layer."""
    for entity in entities:
        own = entity.dxf.get("layer", "0")
        effective = layer if layer and own == "0" else own
        if entity.dxftype() == "INSERT" and depth < 8:
            yield from flatten(entity.virtual_entities(), effective, depth + 1)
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
    for entity, layer in flatten(msp):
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


def read(workspace: Path, picks: list[int], marks: dict[str, Box]) -> dict:
    """The plan of the workspace's drawing: a floor per sheet picked, with the owner's marked outlines.

    Raises PlanError, BadInput, or NeedsOwner.
    """
    path = drawing_file(workspace)
    doc, scale = load(convert(path, workspace) if path.suffix.lower() == ".dwg" else path)
    return {"source": f"input/{path.name}", "units": "mm", "floors": floors(elements(doc, scale), picks, marks)}
