"""Furnish a plan's rooms in checked layout variants, all in millimetres (#66).

furnish(plan, count) furnishes each room whose name matches a kind in references/furniture.yaml:
its anchor piece against each wall in turn (or turned either way, for a centre piece), then each
subset of its optional pieces, each put in the first place that keeps the layout check passing.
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
- window sill zone: it stays out of the zone SILL_ZONE mm either side of a window's line;
- 600 mm beside bed: a bed keeps BESIDE_BED mm free on both long sides, inside the room;
- 900 mm walkway: a WALKWAY mm wide path, measured on a CELL mm grid (so within CELL mm), leads from the room's
  doors (or, with none drawn, the largest free area) to the front of every piece, or to any side
  of a free-standing one;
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
CELL = 25  # mm; the walkway grid
EPS = 1  # mm; pieces touching a wall, each other, or a zone's edge do not overlap it
SIDES = "NESW"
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


def entrance(door: dict) -> Box:
    """Where a door lets people in: its swing and WALKWAY / 2 mm around it."""
    x0, y0, x1, y1 = swing(door)
    reach = WALKWAY / 2
    return x0 - reach, y0 - reach, x1 + reach, y1 + reach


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

    blocked = np.zeros(gx.shape, bool)
    for box in [item["box"] for item in items] + room["fixtures"]:
        blocked |= cells(box)
    free = np.pad(~blocked, 1)  # the outline's edge is a wall
    walkable = (ndimage.distance_transform_edt(free) * CELL >= WALKWAY / 2)[1:-1, 1:-1]
    parts, count = ndimage.label(walkable)
    if not count:
        return [Violation(item["name"], f"{WALKWAY} mm walkway") for item in items]
    entries = [cells(entrance(door)) for door in room["doors"]]
    entries = [entry for entry in entries if entry.any()]  # a door elsewhere on the floor is no entry here
    if entries:
        entered = set(np.unique(parts[np.logical_or.reduce(entries) & walkable]))
    else:
        entered = {np.bincount(parts[walkable]).argmax()}
    reached = np.isin(parts, list(entered)) & walkable
    return [
        Violation(item["name"], f"{WALKWAY} mm walkway")
        for item in items
        if not any(reached[cells(band)].any() for band in fronts(item["box"], item["against"]))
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
        if any(overlaps(box, sill_zone(window)) for window in room["windows"]):
            found.append(Violation(name, "window sill zone"))
        if item["kind"] == "bed" and any(
            not inside(band, room["outline"])
            or any(overlaps(band, other) for other in [o["box"] for o in items if o is not item] + room["fixtures"])
            or any(crosses(wall, band) for wall in room["walls"])
            for band in bed_sides(box, item["against"])
        ):
            found.append(Violation(name, f"{BESIDE_BED} mm beside bed"))
        if KITCHEN.fullmatch(room["name"]):
            found.append(Violation(name, "kitchen work triangle"))
        if any(overlaps(box, fixture) for fixture in room["fixtures"]):
            found.append(Violation(name, "fixed fixture"))
    return found + walkway(room, items)


# Arrangements and variants.


def placements(name: str, outline) -> list[tuple[str, dict]]:
    """Each place for a piece in a room, with its anchor: the wall side it stands against, or the
    axis a centre piece's width runs along."""
    spec = CATALOGUE["pieces"][name]
    width, depth = spec["size"]
    x0, y0, x1, y1 = outline

    def piece(box, against):
        return {"name": name, "kind": spec["kind"], "size": [width, depth], "box": box, "against": against}

    if spec.get("place") == "centre":
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        return [
            (axis, piece([cx - w / 2, cy - d / 2, cx + w / 2, cy + d / 2], None))
            for axis, (w, d) in (("x", (width, depth)), ("y", (depth, width)))
        ]
    found = []
    for side in SIDES:
        lo, hi = (x0, x1) if side in "NS" else (y0, y1)
        starts = [(lo + hi - width) / 2, lo + BESIDE_BED, hi - width - BESIDE_BED, lo, hi - width]
        for start in dict.fromkeys(round(s, 1) for s in starts if lo <= s <= hi - width):
            end = start + width
            box = {
                "N": [start, y1 - depth, end, y1],
                "S": [start, y0, end, y0 + depth],
                "E": [x1 - depth, start, x1, end],
                "W": [x0, start, x0 + depth, end],
            }[side]
            found.append((side, piece(box, side)))
    return found


def arrangements(room: dict, kind: str) -> tuple[list[dict], list[Violation]]:
    """The room's valid arrangements, one per anchor and piece set; with none, the rules broken by
    the anchor placement closest to passing."""
    spec = CATALOGUE["rooms"][kind]
    optional = spec["optional"]
    subsets = [s for n in range(len(optional), -1, -1) for s in itertools.combinations(optional, n)]
    anchors = [(anchor, first, check(room, [first])) for anchor, first in placements(spec["anchor"], room["outline"])]
    found = []
    for anchor in dict.fromkeys(a for a, _, broken in anchors if not broken):
        starts = [first for a, first, broken in anchors if a == anchor and not broken]
        for subset in subsets:
            items = next((items for first in starts if (items := add(room, [first], subset))), None)
            if items:
                found.append({"anchor": anchor, "items": items})
    closest = min((broken for _, _, broken in anchors), key=len, default=[])
    return found, [] if found else closest


def add(room: dict, items: list[dict], pieces) -> list[dict] | None:
    """The items with each piece added in its first place that passes the check, or None."""
    for name in pieces:
        for _, candidate in placements(name, room["outline"]):
            if not check(room, items + [candidate]):
                items = items + [candidate]
                break
        else:
            return None
    return items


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
