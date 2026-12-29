"""Furnish a plan's rooms in checked layout variants, all in millimetres (#66).

furnish(plan, count) furnishes each room whose name matches a kind in references/furniture.yaml:
its anchor piece against each wall in turn (or turned either way, for a centre piece), then its
with pieces and each subset of its optional pieces, each put in the first place that keeps the
layout check passing. A piece's catalogue place sets its places: the bed centred on its wall
with a side table each side of its head, the tv unit on the wall opposite the sofa and centred
on it, a coffee table centred in front of the sofa, an armchair at an end of the coffee table.
The valid arrangements are ordered so each next one stands most apart from those before it (a
new anchor wall first, then the fullest piece set, then the most pieces not shared), and variant
k takes each room's k-th; variants come out
pairwise different in some room, each paired with a style from references/styles.yaml.

check(room, items) is the layout check: a pure function holding the fit and clearance rules.
A room is a plan room's name and outline [x0, y0, x1, y1] with its floor's walls and windows
(segments), doors (swing arcs), and fixtures (boxes); an item is a piece's name, kind, box, and
the wall side it stands against (N, E, S, W, or None for a free-standing piece), its front facing
away from that wall. The rules, each violation naming the item and the rule:

- inside room: the piece lies inside the room's outline;
- overlaps a wall: no wall segment crosses it;
- overlaps furniture: no two pieces overlap;
- door swing: it stays out of every door's swing (the box around the swing's quarter circle);
- window sill zone: a piece taller than SILL_HEIGHT stays out of the zone SILL_ZONE mm either side of a
  window's line; a lower one, such as a sofa or bed, may stand under the window;
- 600 mm beside bed: a bed keeps BESIDE_BED mm free on both long sides, inside the room, but for
  its side tables;
- 900 mm walkway: a WALKWAY mm wide path, measured on a CELL mm grid (so within CELL mm), leads from the room's
  doors (or, with none drawn or none open to the room, the largest free area) to the front of every piece, or to any side
  of a free-standing one; low tables used from a seat or bed (LOW_TABLES: coffee and side
  tables) need none of their own, and block it for every piece but seating past a coffee table
  and a bed past its side tables (USED_FROM);
- 400-450 mm from seating: a coffee table keeps COFFEE_GAP mm from the nearest seating piece;
- kitchen work triangle: no piece stands in a kitchen, by the name patterns in
  references/furniture.yaml, so the zone between sink, stove, and fridge stays clear;
- fixed fixture: it overlaps no fixture (WC, basin, kitchen counter), which stays as drawn.
"""

import itertools
import re
from pathlib import Path
from typing import NamedTuple

import numpy as np
import yaml
from plan import NeedsOwner, PlanError
from scipy import ndimage

REFERENCES = Path(__file__).resolve().parents[1] / "references"
CATALOGUE = yaml.safe_load((REFERENCES / "furniture.yaml").read_text())
STYLES = yaml.safe_load((REFERENCES / "styles.yaml").read_text())["styles"]
KINDS = {
    kind: re.compile("|".join(f"(?:{p})" for p in spec["names"]), re.IGNORECASE)
    for kind, spec in CATALOGUE["rooms"].items()
}
KITCHEN = re.compile("|".join(f"(?:{p})" for p in CATALOGUE["kitchen"]), re.IGNORECASE)
BESIDE_BED = 600
WALKWAY = 900
SILL_ZONE = 600
SILL_HEIGHT = 900  # mm, 3 ft: a typical window sill; a piece no higher may stand under a window
COFFEE_GAP = (400, 450)
USED_FROM = {"seating": "coffee table", "bed": "side table"}  # a kind reached past the low tables used from it
LOW_TABLES = set(USED_FROM.values())  # kinds that need no walkway of their own
CELL = 25  # mm; the walkway grid
EPS = 1  # mm; pieces touching a wall, each other, or a zone's edge do not overlap it
SIDES = "NESW"
OPPOSITE = dict(zip(SIDES, "SWNE"))
FLOOR_KEYS = ("walls", "windows", "doors", "fixtures")

Box = tuple[float, float, float, float]


class Violation(NamedTuple):
    item: str
    rule: str

    def __str__(self) -> str:
        return f"{self.item}: {self.rule}"


def overlaps(a, b) -> bool:
    """Whether two boxes share more than an edge."""
    return a[0] < b[2] - EPS and b[0] < a[2] - EPS and a[1] < b[3] - EPS and b[1] < a[3] - EPS


def gap(a, b) -> float:
    """The clear distance between two boxes."""
    return float(np.hypot(max(a[0] - b[2], b[0] - a[2], 0), max(a[1] - b[3], b[1] - a[3], 0)))


def inside(a, outline) -> bool:
    return (
        a[0] >= outline[0] - EPS and a[1] >= outline[1] - EPS and a[2] <= outline[2] + EPS and a[3] <= outline[3] + EPS
    )


def crosses(segment, box) -> bool:
    """Whether a segment passes through a box's inside (Liang-Barsky clipping)."""
    x0, y0, x1, y1 = segment
    bx0, by0, bx1, by1 = box[0] + EPS, box[1] + EPS, box[2] - EPS, box[3] - EPS
    dx, dy, t0, t1 = x1 - x0, y1 - y0, 0.0, 1.0
    for p, q in ((-dx, x0 - bx0), (dx, bx1 - x0), (-dy, y0 - by0), (dy, by1 - y0)):
        if p == 0:
            if q < 0:
                return False
        elif p < 0:
            t0 = max(t0, q / p)
        else:
            t1 = min(t1, q / p)
    return t0 < t1


def swing(door: dict) -> Box:
    """The box around a door's swing: its hinge and its quarter circle."""
    cx, cy = door["centre"]
    r = door["radius"]
    start, end = door["angles"]
    sweep = (end - start) % 360 or 360
    angles = [start, end] + [a for a in (0, 90, 180, 270, 360) if (a - start) % 360 < sweep]
    xs = [cx] + [cx + r * np.cos(np.radians(a)) for a in angles]
    ys = [cy] + [cy + r * np.sin(np.radians(a)) for a in angles]
    return min(xs), min(ys), max(xs), max(ys)


def grow(box, by: float) -> Box:
    return box[0] - by, box[1] - by, box[2] + by, box[3] + by


def entrance(door: dict) -> Box:
    """Where a door lets people in: its swing and WALKWAY / 2 mm around it."""
    return grow(swing(door), WALKWAY / 2)


def entry(door: dict, room: dict) -> list[Box]:
    """Where a door lets people into the room: its entrance and, for a door hinged outside the room whose
    opening no wall closes off from it, a strip WALKWAY mm into the room across its wall at the opening, as
    a path's middle runs WALKWAY / 2 clear of the wall; a door behind the room's unbroken wall gets none."""
    (cx, cy), (x0, y0, x1, y1) = door["centre"], room["outline"]
    sx0, sy0, sx1, sy1 = swing(door)
    beyond = {"W": x0 - cx, "E": cx - x1, "S": y0 - cy, "N": cy - y1}
    side = max(beyond, key=beyond.get)
    if beyond[side] <= 0:
        return [entrance(door)]
    across = {  # from just inside the wall face to the hinge, along the swing's span
        "W": (cx, sy0, x0 + CELL, sy1),
        "E": (x1 - CELL, sy0, cx, sy1),
        "S": (sx0, cy, sx1, y0 + CELL),
        "N": (sx0, y1 - CELL, sx1, cy),
    }[side]
    if any(crosses(wall, across) for wall in room["walls"]):
        return [entrance(door)]
    strip = {
        "W": (cx, sy0, x0 + WALKWAY, sy1),
        "E": (x1 - WALKWAY, sy0, cx, sy1),
        "S": (sx0, cy, sx1, y0 + WALKWAY),
        "N": (sx0, y1 - WALKWAY, sx1, cy),
    }[side]
    return [entrance(door), strip]


def sill_zone(window) -> Box:
    """The zone SILL_ZONE mm either side of a window's line."""
    x0, y0, x1, y1 = window
    across_x = SILL_ZONE if abs(x1 - x0) <= abs(y1 - y0) else 0
    across_y = SILL_ZONE if abs(y1 - y0) <= abs(x1 - x0) else 0
    return min(x0, x1) - across_x, min(y0, y1) - across_y, max(x0, x1) + across_x, max(y0, y1) + across_y


def bed_sides(box, against: str | None) -> list[Box]:
    """The BESIDE_BED mm bands along a bed's long sides."""
    x0, y0, x1, y1 = box
    if against in ("E", "W") or (against is None and x1 - x0 > y1 - y0):
        return [(x0, y0 - BESIDE_BED, x1, y0), (x0, y1, x1, y1 + BESIDE_BED)]
    return [(x0 - BESIDE_BED, y0, x0, y1), (x1, y0, x1 + BESIDE_BED, y1)]


def fronts(box, against: str | None) -> list[Box]:
    """The bands where a person stands to use a piece: its front, or every side when free-standing."""
    x0, y0, x1, y1 = box
    reach = WALKWAY / 2 + 2 * CELL
    sides = {
        "N": (x0, y0 - reach, x1, y0),
        "S": (x0, y1, x1, y1 + reach),
        "E": (x0 - reach, y0, x0, y1),
        "W": (x1, y0, x1 + reach, y1),
    }
    return [sides[against]] if against else list(sides.values())


def walkway(room: dict, items: list[dict]) -> list[Violation]:
    """The pieces no WALKWAY mm path reaches from the room's doors."""
    ox0, oy0, ox1, oy1 = room["outline"]
    xs = ox0 + (np.arange(int(np.ceil((ox1 - ox0) / CELL))) + 0.5) * CELL
    ys = oy0 + (np.arange(int(np.ceil((oy1 - oy0) / CELL))) + 0.5) * CELL
    gx, gy = np.meshgrid(xs, ys)

    def cells(box) -> np.ndarray:
        return (gx >= box[0]) & (gx <= box[2]) & (gy >= box[1]) & (gy <= box[3])

    def walkable(boxes) -> np.ndarray:
        """The cells a path's middle may take: WALKWAY / 2 clear of the boxes and the outline's edge, a wall."""
        blocked = np.zeros(gx.shape, bool)
        for box in boxes:
            blocked |= cells(box)
        free = np.pad(~blocked, 1)
        return (ndimage.distance_transform_edt(free) * CELL >= WALKWAY / 2)[1:-1, 1:-1]

    # The doors that let people in: a door elsewhere on the floor, or behind the room's wall, reaches no cell
    # a path could take even in the bare room, and is no entry here.
    bare = walkable(room["fixtures"])
    entries = [np.logical_or.reduce([cells(box) for box in entry(door, room)]) for door in room["doors"]]
    entries = [entry_cells for entry_cells in entries if (entry_cells & bare).any()]

    def reached(past: str | None) -> np.ndarray:
        """The cells a WALKWAY mm path reaches from the doors, every piece in the way but low tables of kind past."""
        open_cells = walkable([item["box"] for item in items if item["kind"] != past] + room["fixtures"])
        parts, count = ndimage.label(open_cells)
        if not count:
            return open_cells
        if entries:
            entered = set(np.unique(parts[np.logical_or.reduce(entries) & open_cells]))
        else:
            entered = {np.bincount(parts[open_cells]).argmax()}
        return np.isin(parts, list(entered)) & open_cells

    pieces = [item for item in items if item["kind"] not in LOW_TABLES]
    reach = {past: reached(past) for past in {USED_FROM.get(item["kind"]) for item in pieces}}
    return [
        Violation(item["name"], f"{WALKWAY} mm walkway")
        for item in pieces
        if not any(
            reach[USED_FROM.get(item["kind"])][cells(band)].any() for band in fronts(item["box"], item["against"])
        )
    ]


def check(room: dict, items: list[dict]) -> list[Violation]:
    """Every rule each piece breaks in the room; empty when the layout passes."""
    found = []
    for item in items:
        box, name = item["box"], item["name"]
        if not inside(box, room["outline"]):
            found.append(Violation(name, "inside room"))
        if any(crosses(wall, box) for wall in room["walls"]):
            found.append(Violation(name, "overlaps a wall"))
        if any(overlaps(box, other["box"]) for other in items if other is not item):
            found.append(Violation(name, "overlaps furniture"))
        if any(overlaps(box, swing(door)) for door in room["doors"]):
            found.append(Violation(name, "door swing"))
        tall = CATALOGUE["pieces"][name]["height"] > SILL_HEIGHT
        if tall and any(overlaps(box, sill_zone(window)) for window in room["windows"]):
            found.append(Violation(name, "window sill zone"))
        others = [o["box"] for o in items if o is not item and o["kind"] != "side table"]
        if item["kind"] == "bed" and any(
            not inside(band, room["outline"])
            or any(overlaps(band, other) for other in others + room["fixtures"])
            or any(crosses(wall, band) for wall in room["walls"])
            for band in bed_sides(box, item["against"])
        ):
            found.append(Violation(name, f"{BESIDE_BED} mm beside bed"))
        seats = [o["box"] for o in items if o["kind"] == "seating"]
        if item["kind"] == "coffee table" and not (
            seats and COFFEE_GAP[0] - EPS <= min(gap(box, seat) for seat in seats) <= COFFEE_GAP[1] + EPS
        ):
            found.append(Violation(name, f"{COFFEE_GAP[0]}-{COFFEE_GAP[1]} mm from seating"))
        if KITCHEN.fullmatch(room["name"]):
            found.append(Violation(name, "kitchen work triangle"))
        if any(overlaps(box, fixture) for fixture in room["fixtures"]):
            found.append(Violation(name, "fixed fixture"))
    return found + walkway(room, items)


# Arrangements and variants.


def local(side: str, outline, u0: float, u1: float, v0: float, v1: float) -> list[float]:
    """The box spanning u0 to u1 along the wall on side and v0 to v1 out from it."""
    x0, y0, x1, y1 = outline
    return {
        "N": [u0, y1 - v1, u1, y1 - v0],
        "S": [u0, y0 + v0, u1, y0 + v1],
        "E": [x1 - v1, u0, x1 - v0, u1],
        "W": [x0 + v0, u0, x0 + v1, u1],
    }[side]


def span(side: str, outline, box) -> tuple[float, float, float, float]:
    """A box as local takes it: its span u0, u1 along the wall on side, then v0, v1 out from it."""
    x0, y0, x1, y1 = outline
    return {
        "N": (box[0], box[2], y1 - box[3], y1 - box[1]),
        "S": (box[0], box[2], box[1] - y0, box[3] - y0),
        "E": (box[1], box[3], x1 - box[2], x1 - box[0]),
        "W": (box[1], box[3], box[0] - x0, box[2] - x0),
    }[side]


def placements(name: str, outline, items=()) -> list[tuple[str, list[dict]]]:
    """Each place for a piece in a room holding items, by its catalogue place, with its anchor: the
    wall side it stands against, or the axis a centre piece's width runs along. A place is a list
    of items: a pair for side tables."""
    spec = CATALOGUE["pieces"][name]
    width, depth = spec["size"]
    place, gap = spec.get("place"), spec.get("gap", 0)
    of = next((item for item in items if item["name"] == spec.get("of")), None)

    def piece(box, against):
        return {"name": name, "kind": spec["kind"], "size": [width, depth], "box": box, "against": against}

    if place == "centre":
        cx, cy = (outline[0] + outline[2]) / 2, (outline[1] + outline[3]) / 2
        return [
            (axis, [piece([cx - w / 2, cy - d / 2, cx + w / 2, cy + d / 2], None)])
            for axis, (w, d) in (("x", (width, depth)), ("y", (depth, width)))
        ]
    if of and place == "ends":  # turned to face the piece, its width across the line to it
        x0, y0, x1, y1 = of["box"]
        if x1 - x0 >= y1 - y0:
            cy = (y0 + y1) / 2
            ends = [
                [x0 - gap - depth, cy - width / 2, x0 - gap, cy + width / 2],
                [x1 + gap, cy - width / 2, x1 + gap + depth, cy + width / 2],
            ]
        else:
            cx = (x0 + x1) / 2
            ends = [
                [cx - width / 2, y0 - gap - depth, cx + width / 2, y0 - gap],
                [cx - width / 2, y1 + gap, cx + width / 2, y1 + gap + depth],
            ]
        return [(None, [piece(box, None)]) for box in ends]
    if of and place in ("facing", "front", "head"):
        side = of["against"]
        u0, u1, v0, v1 = span(side, outline, of["box"])
        mid = (u0 + u1) / 2
        if place == "facing":
            wall = OPPOSITE[side]
            return [(wall, [piece(local(wall, outline, mid - width / 2, mid + width / 2, 0, depth), wall)])]
        if place == "front":
            box = local(side, outline, mid - width / 2, mid + width / 2, v1 + gap, v1 + gap + depth)
            return [(None, [piece(box, None)])]
        return [
            (
                side,
                [
                    piece(local(side, outline, u0 - width, u0, v0, v0 + depth), side),
                    piece(local(side, outline, u1, u1 + width, v0, v0 + depth), side),
                ],
            )
        ]
    found = []
    for side in SIDES:
        lo, hi = (outline[0], outline[2]) if side in "NS" else (outline[1], outline[3])
        starts = [(lo + hi - width) / 2]
        if place != "wall centre":
            starts += [lo + BESIDE_BED, hi - width - BESIDE_BED, lo, hi - width]
        for start in dict.fromkeys(round(s, 1) for s in starts if lo <= s <= hi - width):
            found.append((side, [piece(local(side, outline, start, start + width, 0, depth), side)]))
    return found


def arrangements(room: dict, kind: str) -> tuple[list[dict], list[Violation]]:
    """The room's valid arrangements, one per anchor and optional piece set, each holding the
    room's with pieces; with none, the rules broken by the placement closest to passing: the anchor's, or,
    when the anchor fits alone, that of the first piece that then finds no place."""
    spec = CATALOGUE["rooms"][kind]
    optional = spec["optional"]
    subsets = [s for n in range(len(optional), -1, -1) for s in itertools.combinations(optional, n)]
    anchors = [(anchor, first, check(room, first)) for anchor, first in placements(spec["anchor"], room["outline"])]
    found, misses = [], []
    for anchor in dict.fromkeys(a for a, _, broken in anchors if not broken):
        starts = [first for a, first, broken in anchors if a == anchor and not broken]
        for subset in subsets:
            pieces = spec.get("with", []) + list(subset)
            for first in starts:
                items, broken = add(room, first, pieces)
                if items:
                    found.append({"anchor": anchor, "items": items})
                    break
                misses.append(broken)
    closest = min(misses or [broken for _, _, broken in anchors], key=len, default=[])
    return found, [] if found else closest


def add(room: dict, items: list[dict], pieces) -> tuple[list[dict] | None, list[Violation]]:
    """The items with each piece added in its first place that passes the check; or None, with the
    rules the first piece without a place breaks in its closest place."""
    for name in pieces:
        tries = []
        for _, place in placements(name, room["outline"], items):
            broken = check(room, items + place)
            if not broken:
                items = items + place
                break
            tries.append([v for v in broken if v.item == name] or broken)
        else:
            return None, min(tries, key=len, default=[Violation(name, "no place to stand")])
    return items, []


def difference(a: dict, order: list[dict]) -> tuple[bool, int, int]:
    """How an arrangement stands apart from those chosen: a new anchor first, then the most pieces,
    then the most pieces not shared with the closest chosen one."""
    pieces = {i["name"] for i in a["items"]}
    shared = min(len(pieces ^ {i["name"] for i in o["items"]}) for o in order)
    return all(a["anchor"] != o["anchor"] for o in order), len(pieces), shared


def diverse(options: list[dict], count: int) -> list[dict]:
    """Up to count arrangements: the fullest first, then each the one standing most apart from those before."""
    order = [max(options, key=lambda a: len(a["items"]))]
    rest = [option for option in options if option is not order[0]]
    while rest and len(order) < count:
        best = max(rest, key=lambda a: difference(a, order))
        order.append(best)
        rest.remove(best)
    return order


def picks(orders: list[list[dict]], count: int) -> list[list[int]]:
    """count choices of one arrangement per room, pairwise different in some room.
    Raises NeedsOwner when the rooms allow fewer."""
    chosen = []
    for variant in range(count):
        pick = [variant % len(order) for order in orders]
        for room, order in enumerate(orders):
            if pick not in chosen:
                break
            pick = next(
                (p for k in range(len(order)) if (p := pick[:room] + [k] + pick[room + 1 :]) not in chosen), pick
            )
        if pick in chosen:
            raise NeedsOwner(
                f"only {len(chosen)} different layout(s) fit these rooms, fewer than {count} variants: "
                + (f"rerun with --variants {len(chosen)}" if len(chosen) >= 2 else "check the room outlines")
            )
        chosen.append(pick)
    return chosen


def furnish(plan: dict, count: int) -> dict:
    """count checked variants of the plan's furnishable rooms. Raises NeedsOwner naming each room
    no arrangement fits, with the rules its closest arrangement breaks; PlanError with none to furnish."""
    rooms, stuck = [], []
    for number, floor in enumerate(plan["floors"]):
        for room in floor["rooms"]:
            kind = next((kind for kind, names in KINDS.items() if names.fullmatch(room["name"])), None)
            if kind is None:
                continue
            context = {"name": room["name"], "outline": room["outline"]} | {key: floor[key] for key in FLOOR_KEYS}
            context["doors"] = [door for door in floor["doors"] if overlaps(entrance(door), room["outline"])]
            options, closest = arrangements(context, kind)
            if options:
                rooms.append((number, room, diverse(options, count)))
            else:
                stuck.append(f"{room['name']}: " + "; ".join(str(v) for v in closest))
    if stuck:
        raise NeedsOwner(
            "no arrangement passes the layout check in these rooms; the closest breaks:\n  "
            + "\n  ".join(stuck)
            + "\nIf an outline is wrong, rerun read with --room NAME=x0,y0,x1,y1; else the room is too small"
            " for its catalogue pieces in references/furniture.yaml."
        )
    if not rooms:
        raise PlanError(
            "no room name matches a furnishable kind in references/furniture.yaml: "
            + ", ".join(room["name"] for floor in plan["floors"] for room in floor["rooms"])
        )
    variants = []
    for number, pick in enumerate(picks([order for _, _, order in rooms], count)):
        floors = [{"rooms": []} for _ in plan["floors"]]
        for (floor, room, order), k in zip(rooms, pick):
            floors[floor]["rooms"].append({"name": room["name"], "status": room["status"]} | order[k])
        variants.append({"name": f"Variant {'ABC'[number]}", "style": STYLES[number], "floors": floors})
    return {"variants": variants}
