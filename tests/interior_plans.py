"""Synthetic floor plans for run-interior-layout's tests, built here so nothing licensed is committed (#66).

two_bedroom_dxf writes a two-bedroom unit in millimetres, laid out in inches like an Indian
residential drawing: 9-inch walls drawn as their two faces on layer WALL, broken at each
door and window opening; doors (leaf and swing) on DOOR; windows on WINDOW; a WC, basin,
and kitchen counter on FIXTURE; two linear dimensions on DIM; and each room's label with
its written clear size, such as BEDROOM 1 12'0"X11'0", on TEXT.
"""

from dataclasses import dataclass
from pathlib import Path

import ezdxf

INCH = 25.4  # mm
OUTER = (0, 0, 372, 303)  # inches; walls are 9 inches thick


@dataclass(frozen=True)
class Room:
    written: str  # clear width X depth, as labelled
    box: tuple[float, float, float, float]  # clear outline x0, y0, x1, y1 in inches

    @property
    def outline(self) -> tuple[float, ...]:
        """The clear outline in mm."""
        return tuple(v * INCH for v in self.box)


ROOMS = {
    "LIVING": Room("15'0\"X12'0\"", (9, 9, 189, 153)),
    "KITCHEN": Room("13'9\"X12'0\"", (198, 9, 363, 153)),
    "BEDROOM 1": Room("12'0\"X11'0\"", (9, 162, 153, 294)),
    "BEDROOM 2": Room("11'0\"X11'0\"", (162, 162, 294, 294)),
    "TOILET": Room("5'0\"X11'0\"", (303, 162, 363, 294)),
}
# Openings, each across one wall: (x0, y0, x1, y1) in inches.
DOORS = [(100, 153, 136, 162), (210, 153, 246, 162), (315, 153, 345, 162), (189, 60, 198, 96), (40, 0, 76, 9)]
WINDOWS = [(0, 200, 9, 248), (200, 294, 248, 303), (0, 50, 9, 98), (363, 60, 372, 108), (320, 294, 344, 303)]
FIXTURES = [(306, 260, 326, 290), (340, 270, 360, 290), (210, 9, 363, 33)]  # WC, basin, kitchen counter


def faces(box) -> list[tuple[float, float, float, float]]:
    x0, y0, x1, y1 = box
    return [(x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)]


def cut(line, opening) -> list[tuple[float, float, float, float]]:
    """The parts of an axis-aligned wall face outside an opening that crosses it."""
    x0, y0, x1, y1 = line
    ox0, oy0, ox1, oy1 = opening
    horizontal = y0 == y1
    across, lo, hi = (y0, min(x0, x1), max(x0, x1)) if horizontal else (x0, min(y0, y1), max(y0, y1))
    a_lo, a_hi, o_lo, o_hi = (oy0, oy1, ox0, ox1) if horizontal else (ox0, ox1, oy0, oy1)
    if not a_lo <= across <= a_hi or o_hi <= lo or o_lo >= hi:
        return [line]
    parts = [(lo, o_lo), (o_hi, hi)]
    return [(s, across, e, across) if horizontal else (across, s, across, e) for s, e in parts if e > s]


def two_bedroom_dxf(path: Path) -> Path:
    doc = ezdxf.new(units=ezdxf.units.MM, setup=True)
    msp = doc.modelspace()
    for layer in ("WALL", "DOOR", "WINDOW", "FIXTURE", "DIM", "TEXT"):
        doc.layers.add(layer)

    def mm(*values):
        return [v * INCH for v in values]

    walls = [face for box in [OUTER, *(room.box for room in ROOMS.values())] for face in faces(box)]
    for opening in DOORS + WINDOWS:
        walls = [part for line in walls for part in cut(line, opening)]
    for x0, y0, x1, y1 in walls:
        msp.add_line(mm(x0, y0), mm(x1, y1), dxfattribs={"layer": "WALL"})
    for x0, y0, x1, y1 in DOORS:
        # The leaf stands open into the room above, or to the right, of its wall; the swing joins its ends.
        if y1 - y0 == 9:
            hinge, leaf, tip = (x0, y1), x1 - x0, (x0, y1 + x1 - x0)
        else:
            hinge, leaf, tip = (x1, y0), y1 - y0, (x1 + y1 - y0, y0)
        msp.add_line(mm(*hinge), mm(*tip), dxfattribs={"layer": "DOOR"})
        msp.add_arc(mm(*hinge), leaf * INCH, 0, 90, dxfattribs={"layer": "DOOR"})
    for x0, y0, x1, y1 in WINDOWS:
        for share in (1 / 3, 2 / 3):
            if y1 - y0 == 9:
                msp.add_line(mm(x0, y0 + 9 * share), mm(x1, y0 + 9 * share), dxfattribs={"layer": "WINDOW"})
            else:
                msp.add_line(mm(x0 + 9 * share, y0), mm(x0 + 9 * share, y1), dxfattribs={"layer": "WINDOW"})
    for box in FIXTURES:
        msp.add_lwpolyline(
            [mm(x, y) for x, y in ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3]))],
            close=True,
            dxfattribs={"layer": "FIXTURE"},
        )
    for name, room in ROOMS.items():
        x0, y0, x1, y1 = room.box
        msp.add_text(f"{name} {room.written}", height=150, dxfattribs={"layer": "TEXT"}).set_placement(
            mm((x0 + x1) / 2, (y0 + y1) / 2), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER
        )
    # Outside the building, so no dimension line crosses a room.
    bedroom, living = ROOMS["BEDROOM 1"].box, ROOMS["LIVING"].box
    size = {"dimtxt": 150, "dimasz": 100, "dimexe": 50, "dimexo": 50, "dimlfac": 1, "dimdec": 0}
    across = msp.add_linear_dim(
        mm(0, OUTER[3] + 30),
        mm(bedroom[0], bedroom[3]),
        mm(bedroom[2], bedroom[3]),
        override=size,
        dxfattribs={"layer": "DIM"},
    )
    up = msp.add_linear_dim(
        mm(-30, 0),
        mm(living[0], living[1]),
        mm(living[0], living[3]),
        angle=90,
        override=size,
        dxfattribs={"layer": "DIM"},
    )
    for dimension in (across, up):
        dimension.render()
    doc.saveas(path)
    return path
