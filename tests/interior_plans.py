"""Synthetic floor plans for run-interior-layout's tests, built here so nothing licensed is committed (#66).

two_bedroom_dxf writes a two-bedroom unit laid out in inches like an Indian residential
drawing, in millimetres by default: 9-inch walls drawn as their two faces on layer WALL,
broken at each door and window opening; doors (leaf and swing) on DOOR; windows on WINDOW;
a WC block, basin, and kitchen counter on FIXTURE; two linear dimensions on DIM; and each
room's label with its written clear size, such as BEDROOM 1 12'0"X11'0", on TEXT.
Options draw it in inches, add a line of existing furniture, put each room's name above its size as two texts, leave one
room's wall out, or repeat the plan as several sheets side by side.
two_bedroom_dwg converts it with LibreDWG's dxf2dwg (media tests only).
two_bedroom_pdf draws the same plan as a vector PDF at 1:50 with PyMuPDF: wall faces in a
heavy pen, windows and dimension lines in a fine one, room labels as text, and optionally a
scale note, labelled dimensions, several pages, or the page as one scanned image.
"""

import subprocess
from dataclasses import dataclass
from pathlib import Path

import ezdxf
import pymupdf

INCH = 25.4  # mm
OUTER = (0, 0, 372, 303)  # inches; walls are 9 inches thick
SHEET_GAP = 1200  # inches between repeated sheets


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
SOFA_BLOCK = (1500, 2500, 3500, 3200)  # mm: an existing sofa symbol in the living room
DIMENSIONS = [(ROOMS[name].box[2] - ROOMS[name].box[0]) * INCH for name in ("BEDROOM 1", "LIVING")]  # mm, as drawn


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


def two_bedroom_dxf(
    path: Path,
    *,
    units: str = "mm",
    split_labels: bool = False,
    open_room: str | None = None,
    sheets: int = 1,
    unsized: tuple[str, ...] = (),
    rename: dict[str, str] | None = None,
    title: str | None = None,
    furniture: bool = False,
    notes: tuple[str, ...] = (),
    sofa_block: bool = False,
    hob: bool = False,
    compound: bool = False,
) -> Path:
    """Write the plan; units 'mm' or 'in'; open_room leaves that room's right wall face out; unsized
    rooms are labelled by name only; rename moves the entities of a layer to another layer name; title is a name-only label below the plan;
    furniture adds a 1234.5 mm line in the living room on layer FURNITURE, as drawings keep existing furniture;
    notes writes each text, such as a stair arrow's Up, in the living room in the room labels' layer and height;
    sofa_block inserts a sofa symbol, a block named 3 seat drawn on layer 0, on layer WALL at SOFA_BLOCK, as
    drawings keep existing furniture on the wall layer; hob draws a cross at SOFA_BLOCK on layer WINDOW, as a
    drafter may draw a symbol on the window layer; compound draws a 15 m compound wall running east from the outer
    wall's corner, so the plan is drawn at 1:100."""
    doc = ezdxf.new(units=ezdxf.units.MM if units == "mm" else ezdxf.units.IN, setup=True)
    msp = doc.modelspace()
    for layer in ("WALL", "DOOR", "WINDOW", "FIXTURE", "DIM", "TEXT"):
        doc.layers.add(layer)
    scale = INCH if units == "mm" else 1
    wc = doc.blocks.new("WC")  # drawn on layer 0, so it takes the FIXTURE layer of its insert
    wc.add_lwpolyline([(0, 0), (20 * scale, 0), (20 * scale, 30 * scale), (0, 30 * scale)], close=True)
    for sheet in range(sheets):
        draw(msp, scale, sheet * (OUTER[2] + SHEET_GAP), split_labels, open_room, unsized)
    if furniture:
        doc.layers.add("FURNITURE")
        mm = scale / INCH
        msp.add_line((1000 * mm, 1000 * mm), (2234.5 * mm, 1000 * mm), dxfattribs={"layer": "FURNITURE"})
    for number, note in enumerate(notes):
        msp.add_text(
            note,
            height=150 * scale / INCH,
            dxfattribs={"layer": "TEXT", "insert": (150 * scale, (40 + 30 * number) * scale)},
        )
    if sofa_block:
        sofa = doc.blocks.new("3 seat")
        x0, y0, x1, y1 = (v / INCH * scale for v in SOFA_BLOCK)
        sofa.add_lwpolyline([(0, 0), (x1 - x0, 0), (x1 - x0, y1 - y0), (0, y1 - y0)], close=True)
        msp.add_blockref("3 seat", (x0, y0), dxfattribs={"layer": "WALL"})
    if compound:
        msp.add_line((OUTER[2] * scale, 0), ((OUTER[2] + 600) * scale, 0), dxfattribs={"layer": "WALL"})
    if hob:
        x0, y0, x1, y1 = (v / INCH * scale for v in SOFA_BLOCK)
        msp.add_line((x0, y0), (x1, y1), dxfattribs={"layer": "WINDOW"})
        msp.add_line((x0, y1), (x1, y0), dxfattribs={"layer": "WINDOW"})
    if title:
        msp.add_text(title, height=150 * scale / INCH, dxfattribs={"layer": "TEXT", "insert": (0, -60 * scale)})
    for entity in msp:
        entity.dxf.layer = (rename or {}).get(entity.dxf.layer, entity.dxf.layer)
    doc.saveas(path)
    return path


def draw(msp, scale: float, dx: float, split_labels: bool, open_room: str | None, unsized: tuple[str, ...]) -> None:
    """One copy of the plan, dx inches to the right."""

    def at(*values):
        return [(v + dx if i % 2 == 0 else v) * scale for i, v in enumerate(values)]

    walls = faces(OUTER)
    for name, room in ROOMS.items():
        walls += [face for side, face in enumerate(faces(room.box)) if not (name == open_room and side == 1)]
    for opening in DOORS + WINDOWS:
        walls = [part for line in walls for part in cut(line, opening)]
    for x0, y0, x1, y1 in walls:
        msp.add_line(at(x0, y0), at(x1, y1), dxfattribs={"layer": "WALL"})
    for x0, y0, x1, y1 in DOORS:
        # The leaf stands open into the room above, or to the right, of its wall; the swing joins its ends.
        if y1 - y0 == 9:
            hinge, leaf, tip = (x0, y1), x1 - x0, (x0, y1 + x1 - x0)
        else:
            hinge, leaf, tip = (x1, y0), y1 - y0, (x1 + y1 - y0, y0)
        msp.add_line(at(*hinge), at(*tip), dxfattribs={"layer": "DOOR"})
        msp.add_arc(at(*hinge), leaf * scale, 0, 90, dxfattribs={"layer": "DOOR"})
    for x0, y0, x1, y1 in WINDOWS:
        for share in (1 / 3, 2 / 3):
            if y1 - y0 == 9:
                msp.add_line(at(x0, y0 + 9 * share), at(x1, y0 + 9 * share), dxfattribs={"layer": "WINDOW"})
            else:
                msp.add_line(at(x0 + 9 * share, y0), at(x0 + 9 * share, y1), dxfattribs={"layer": "WINDOW"})
    msp.add_blockref("WC", at(*FIXTURES[0][:2]), dxfattribs={"layer": "FIXTURE"})
    for box in FIXTURES[1:]:
        msp.add_lwpolyline(
            [at(x, y) for x, y in ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3]))],
            close=True,
            dxfattribs={"layer": "FIXTURE"},
        )
    height = 150 / INCH * scale
    for name, room in ROOMS.items():
        x0, y0, x1, y1 = room.box
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if name in unsized:
            lines = [(name, cy)]
        elif split_labels:
            lines = [(name, cy + 5), (room.written, cy - 5)]
        else:
            lines = [(f"{name} {room.written}", cy)]
        for text, y in lines:
            # Left aligned about the room's middle, as CAD offices write labels; LibreDWG's dxf2dwg
            # loses a centred text's alignment point.
            msp.add_text(text, height=height, dxfattribs={"layer": "TEXT", "insert": at(cx - len(text) * 1.75, y - 3)})
    # Horizontal, outside the building, so no dimension line crosses a room; LibreDWG's dxf2dwg
    # drops a dimension's rotation, so the DWG fixture keeps none.
    bedroom, living = ROOMS["BEDROOM 1"].box, ROOMS["LIVING"].box
    size = {
        key: value / INCH * scale for key, value in {"dimtxt": 150, "dimasz": 100, "dimexe": 50, "dimexo": 50}.items()
    }
    for y, x0, x1 in ((OUTER[3] + 30, bedroom[0], bedroom[2]), (-30, living[0], living[2])):
        msp.add_linear_dim(
            at(x0, y), at(x0, y + 1), at(x1, y + 1), override=size | {"dimdec": 0}, dxfattribs={"layer": "DIM"}
        ).render()


def two_bedroom_dwg(path: Path) -> Path:
    """The plan as a DWG, through a DXF written beside it and removed."""
    source = two_bedroom_dxf(path.with_suffix(".source.dxf"))
    subprocess.run(["dxf2dwg", "-y", "-o", str(path), str(source)], check=True, capture_output=True)
    source.unlink()
    return path


PAGE = (842, 595)  # A4 landscape, in PDF points
PT = 72 / 50  # PDF points per inch of building at 1:50
MARGIN = 60  # points from the page's left and bottom edges to the plan's outer wall


def pdf_x(inches: float) -> float:
    """A plan x in inches as a page x in PDF points, measured from the page's left edge."""
    return MARGIN + inches * PT


def two_bedroom_pdf(
    path: Path,
    *,
    pages: int = 1,
    note: bool = True,
    dimensions: bool = True,
    off: float = 0.0,
    raster: bool = False,
) -> Path:
    """Write the plan as a PDF, one copy per page; note adds SCALE 1:50; dimensions labels the
    BEDROOM 1 and LIVING spans in mm, the LIVING label off by the share off; raster keeps only
    each page's picture."""
    doc = pymupdf.open()
    for _ in range(pages):
        draw_page(doc.new_page(width=PAGE[0], height=PAGE[1]), note, dimensions, off)
    if raster:
        scan = pymupdf.open()
        for page in doc:
            scan.new_page(width=PAGE[0], height=PAGE[1]).insert_image(scan[-1].rect, pixmap=page.get_pixmap(dpi=50))
        doc = scan
    doc.save(path)
    return path


def draw_page(page, note: bool, dimensions: bool, off: float) -> None:
    def at(x: float, y: float) -> pymupdf.Point:
        return pymupdf.Point(pdf_x(x), PAGE[1] - MARGIN - y * PT)

    def text(value: str, x: float, y: float, size: float) -> None:
        width = pymupdf.get_text_length(value, fontname="helv", fontsize=size)
        page.insert_text(at(x, y) + (-width / 2, size / 3), value, fontsize=size, fontname="helv")

    walls = faces(OUTER)
    for room in ROOMS.values():
        walls += faces(room.box)
    for opening in DOORS + WINDOWS:
        walls = [part for line in walls for part in cut(line, opening)]
    for x0, y0, x1, y1 in walls:
        page.draw_line(at(x0, y0), at(x1, y1), width=0.5)
    for x0, y0, x1, y1 in WINDOWS:
        for share in (1 / 3, 2 / 3):
            if y1 - y0 == 9:
                page.draw_line(at(x0, y0 + 9 * share), at(x1, y0 + 9 * share), width=0.18)
            else:
                page.draw_line(at(x0 + 9 * share, y0), at(x0 + 9 * share, y1), width=0.18)
    for name, room in ROOMS.items():
        x0, y0, x1, y1 = room.box
        text(f"{name} {room.written}", (x0 + x1) / 2, (y0 + y1) / 2, 7)
    if dimensions:
        bedroom, living = ROOMS["BEDROOM 1"].box, ROOMS["LIVING"].box
        for y, (x0, x1), share in ((OUTER[3] + 20, bedroom[::2], 0), (-20, living[::2], off)):
            page.draw_line(at(x0, y), at(x1, y), width=0.18)
            text(f"{(x1 - x0) * INCH * (1 + share):.0f}", (x0 + x1) / 2, y + 5, 5)
    if note:
        text("SCALE 1:50", OUTER[2] - 40, -35, 7)
