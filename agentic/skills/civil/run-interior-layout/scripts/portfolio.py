"""Write the furnished interior layout portfolio: an A3 landscape PDF drawn from work/plan.json and
work/layouts.json, all geometry in millimetres (#66).

Pages: a cover naming each variant with its style and palette; then per variant, the furnished
plan of each floor, its cutaway, a room sheet per furnished room, and the furniture schedule. Plans are vector
drawings of the plan's walls, windows, doors, fixtures, and room outlines only, so existing
furniture in the source drawing never shows. Each plan sits in axes sized so one drawing mm is
exactly 1/N mm of paper at a standard scale 1:N, the largest that fits, stated on the page with a
scale bar. A room sheet shows its room in 3D at the upper right, and a cutaway page the whole floor:
the Blender renders of scripts/render3d.py, made from the same plan.json and layouts.json as the plans.
The AI images made by scripts/ai.py, each on a page of its own captioned illustrative, never the
measured layout: a floor's AI top view follows its plan, a room's AI top view and AI repaint of its 3D
view follow its room sheet, and the mood images follow the variant's schedule. An image that failed its
independent check shows its exact image instead, flagged with the differences below it (AC13).
plan_renders() draws the to-scale plans the AI top views are redrawn from.
"""

import hashlib
import itertools
import json
import math
import textwrap
from collections import Counter
from datetime import date
from pathlib import Path

import layout
import matplotlib
import matplotlib.image
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.collections import LineCollection
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Arc, Rectangle
from plan import PlanError
from render3d import FULL, LOW, bounds, grow

PAPER = (420, 297)  # A3 landscape, mm
SCALES = (20, 25, 50, 100, 200, 500)  # standard drawing scales, largest first
PLAN_AREA = (12, 20, 300, 242)  # left, bottom, width, height in paper mm: the floor plan
SHEET_AREA = (12, 20, 250, 242)  # the enlarged room plan; the column right of it holds the legend
COLUMN = 280  # paper mm from the left: the legend column
MARGIN = 16  # paper mm kept round a drawing for its dimensions
INK, MUTED, RULE, WALL_FILL = "#1e2a33", "#5b6873", "#c9d0d6", "#f6f6f4"
WINDOW, FIXTURE = "#3f7cac", "#d9dde0"
VIEW_AREA = (COLUMN - 4, 76, 136, 130)  # the room sheet's 3D view: left, bottom, width, height in paper mm
THREE_D = "Rendered in Blender from the plan's walls and the variant's furniture, each piece modelled by its type"
CUTS = f"walls {FULL} mm high, cut to {LOW} mm in front of a room"
FOOTER = "{project}: furnished interior layout for design discussion, not a construction drawing; check every dimension on site."


def ft_in(mm: float) -> str:
    inches = round(mm / 25.4)
    return f"{inches // 12}'{inches % 12}\""


def size(box) -> tuple[float, float]:
    return box[2] - box[0], box[3] - box[1]


def standard_scale(width: float, depth: float, area: tuple[float, float]) -> int:
    """The largest standard scale 1:N at which width x depth mm, with MARGIN round it, fits area in paper mm."""
    for scale in SCALES:
        if width / scale + 2 * MARGIN <= area[0] and depth / scale + 2 * MARGIN <= area[1]:
            return scale
    raise PlanError(f"a drawing {width / 1000:.0f} x {depth / 1000:.0f} m does not fit A3 at 1:{SCALES[-1]}")


def page(title: str, subtitle: str, project: str, number: int) -> Figure:
    fig = Figure(figsize=(PAPER[0] / 25.4, PAPER[1] / 25.4))
    text(fig, 12, 281, title, size=17, weight="bold")
    text(fig, 12, 273, subtitle, size=9.5, color=MUTED)
    fig.add_artist(Line2D([12 / PAPER[0], 408 / PAPER[0]], [268 / PAPER[1]] * 2, color=RULE, lw=0.8))
    text(fig, 12, 8, FOOTER.format(project=project), size=7, color=MUTED)
    text(fig, 408, 8, f"page {number}", size=7, color=MUTED, ha="right")
    return fig


def text(fig: Figure, x: float, y: float, value: str, size: float = 8, color: str = INK, **options) -> None:
    """Text at x, y paper mm from the page's bottom left."""
    fig.text(x / PAPER[0], y / PAPER[1], value, fontsize=size, color=color, **options)


def scaled_axes(fig: Figure, area: tuple[float, ...], view: tuple[float, ...], scale: int):
    """Axes centred in area (paper mm) showing view (drawing mm) so 1 drawing mm is exactly 1/scale paper mm."""
    width, depth = size(view)
    left = area[0] + (area[2] - width / scale) / 2
    bottom = area[1] + (area[3] - depth / scale) / 2
    ax = fig.add_axes(
        (left / PAPER[0], bottom / PAPER[1], width / scale / PAPER[0], depth / scale / PAPER[1]), frame_on=False
    )
    ax.set_xlim(view[0], view[2])
    ax.set_ylim(view[1], view[3])
    ax.set_axis_off()
    return ax


def draw_floor(ax, floor: dict, furnished: set[str], colours: dict) -> None:
    """The floor's room outlines, walls, windows, doors, and fixtures, as drawn in plan.json."""
    for room in floor["rooms"]:
        x0, y0, x1, y1 = room["outline"]
        colour = colours["floor"] if room["name"] in furnished else WALL_FILL
        ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, fc=colour, ec="none", zorder=1))
    walls = [((x0, y0), (x1, y1)) for x0, y0, x1, y1 in floor["walls"]]
    ax.add_collection(LineCollection(walls, colors=INK, linewidths=1.1, capstyle="projecting", zorder=3))
    windows = [((x0, y0), (x1, y1)) for x0, y0, x1, y1 in floor["windows"]]
    ax.add_collection(LineCollection(windows, colors=WINDOW, linewidths=0.6, zorder=3))
    for door in floor["doors"]:
        (cx, cy), radius, (start, end) = door["centre"], door["radius"], door["angles"]
        ax.add_patch(Arc((cx, cy), 2 * radius, 2 * radius, theta1=start, theta2=end, color=MUTED, lw=0.5, zorder=3))
        tip = (cx + radius * math.cos(math.radians(end)), cy + radius * math.sin(math.radians(end)))
        ax.plot([cx, tip[0]], [cy, tip[1]], color=INK, lw=0.8, zorder=3)
    for x0, y0, x1, y1 in floor["fixtures"]:
        ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, fc=FIXTURE, ec=MUTED, lw=0.5, hatch="////", zorder=2))


def ink_on(colour: str) -> str:
    """Dark text on a light colour, white on a dark one."""
    red, green, blue = (int(colour[k : k + 2], 16) for k in (1, 3, 5))
    return INK if 0.299 * red + 0.587 * green + 0.114 * blue > 140 else "white"


def draw_items(ax, items: list[dict], colours: dict, label: str, fontsize: float) -> None:
    """Each piece as its box in the style's furniture colour, labelled with label formatted by the piece."""
    for item in items:
        x0, y0, x1, y1 = item["box"]
        ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, fc=colours["furniture"], ec=INK, lw=0.6, zorder=4))
        rotation = 90 if y1 - y0 > 1.6 * (x1 - x0) else 0
        ax.text(
            (x0 + x1) / 2,
            (y0 + y1) / 2,
            label.format(name=item["name"], w=item["size"][0], d=item["size"][1]),
            ha="center",
            va="center",
            fontsize=fontsize,
            rotation=rotation,
            color=ink_on(colours["furniture"]),
            zorder=5,
            linespacing=1.1,
        )


def dimension(ax, a: tuple[float, float], b: tuple[float, float], offset: float, value: str, scale: int) -> None:
    """A dimension of the span from a to b, horizontal or vertical, drawn offset drawing mm to its side,
    with extension lines, 45 degree ticks, and its value written beside it."""
    normal = (1, 0) if a[0] == b[0] else (0, 1)
    side = 1 if offset > 0 else -1

    def moved(point, by):
        return point[0] + normal[0] * by, point[1] + normal[1] * by

    style = {"color": INK, "lw": 0.5, "zorder": 6}
    p, q = moved(a, offset), moved(b, offset)
    ax.plot([p[0], q[0]], [p[1], q[1]], **style)
    tick = 1.2 * scale  # paper mm, in drawing mm
    for base, end in ((a, p), (b, q)):
        start, stop = moved(base, side * tick), moved(end, side * tick)
        ax.plot([start[0], stop[0]], [start[1], stop[1]], **style)
        ax.plot([end[0] - tick / 2, end[0] + tick / 2], [end[1] - tick / 2, end[1] + tick / 2], **style)
    x, y = moved(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2), -side * tick / 2)  # on the side towards the span
    vertical = normal == (1, 0)
    ax.text(
        x,
        y,
        value,
        ha="center" if not vertical else ("left" if side < 0 else "right"),
        va="center" if vertical else ("bottom" if side < 0 else "top"),
        rotation=90 if vertical else 0,
        fontsize=7,
        color=INK,
        zorder=6,
        bbox={"fc": "white", "ec": "none", "pad": 0.6},
    )


def scale_bar(fig: Figure, x: float, y: float, scale: int) -> None:
    """A bar of whole metres at the drawing's scale, its left end at paper mm x, y, with the scale written."""
    metres = next(m for m in (10, 5, 2, 1) if m * 1000 / scale <= 60)
    length = metres * 1000 / scale
    ax = fig.add_axes((x / PAPER[0], y / PAPER[1], length / PAPER[0], 3 / PAPER[1]), frame_on=False)
    ax.set_xlim(0, metres)
    ax.set_ylim(0, 1)
    ax.set_axis_off()
    for k in range(metres):
        ax.add_patch(Rectangle((k, 0), 1, 1, fc=INK if k % 2 == 0 else "white", ec=INK, lw=0.6))
    text(fig, x, y + 5, "0", size=7)
    text(fig, x + length, y + 5, f"{metres} m", size=7, ha="center")
    text(fig, x, y - 6, f"Scale 1:{scale} at A3", size=9, weight="bold")


def palette(fig: Figure, x: float, y: float, style: dict, per_row: int = 1) -> float:
    """The style's name, look, and colour swatches, per_row to a row, from paper mm x, y down;
    returns the paper y of the block's bottom."""
    text(fig, x, y, style["name"], size=11, weight="bold")
    text(fig, x, y - 6, style["look"], size=7.5, color=MUTED, wrap=True)
    bottom = y - 8
    for k, (part, colour) in enumerate(style["colours"].items()):
        left, bottom = x + 40 * (k % per_row), y - 17 - 8 * (k // per_row)
        fig.add_artist(
            Rectangle((left / PAPER[0], bottom / PAPER[1]), 8 / PAPER[0], 6 / PAPER[1], fc=colour, ec=RULE, lw=0.5)
        )
        text(fig, left + 11, bottom + 1.5, f"{part} {colour}", size=7, color=MUTED)
    return bottom


def floor_name(number: int) -> str:
    return f"Floor {number}"


def cover(plan: dict, variants: list[dict], project: str) -> Figure:
    fig = Figure(figsize=(PAPER[0] / 25.4, PAPER[1] / 25.4))
    text(fig, 30, 220, "Furnished interior layout", size=34, weight="bold")
    text(fig, 30, 205, f"Project {project}, from {Path(plan['source']).name}", size=14, color=MUTED)
    text(
        fig,
        30,
        195,
        f"{len(variants)} layout variants, {len(plan['floors'])} floor(s), {date.today():%d %B %Y}",
        size=11,
        color=MUTED,
    )
    top = 165
    for variant in variants:
        text(fig, 30, top, f"{variant['name']}:", size=13, weight="bold")
        top = palette(fig, 72, top, variant["style"], per_row=3) - 12  # the next heading clears this block
    text(fig, 30, 8, FOOTER.format(project=project), size=7, color=MUTED)
    return fig


def label_spot(outline, label: str, pieces: list, height: float) -> tuple[float, float]:
    """The point nearest the room's centre where label, its lines height drawing mm tall, stays inside
    the room and covers no piece."""
    x0, y0, x1, y1 = outline
    width = max(len(line) for line in label.splitlines()) * 0.62 * height
    depth = len(label.splitlines()) * 1.3 * height
    middle = ((x0 + x1) / 2, (y0 + y1) / 2)
    spots = [(x0 + (x1 - x0) * i / 8, y0 + (y1 - y0) * j / 8) for i in range(1, 8) for j in range(1, 8)]
    for x, y in sorted(spots, key=lambda spot: math.dist(spot, middle)):
        box = (x - width / 2, y - depth / 2, x + width / 2, y + depth / 2)
        if (
            x0 <= box[0]
            and box[2] <= x1
            and y0 <= box[1]
            and box[3] <= y1
            and not any(box[0] < p[2] and p[0] < box[2] and box[1] < p[3] and p[1] < box[3] for p in pieces)
        ):
            return x, y
    return middle


LABEL_SIZES = (6.5, 5.5, 4.5)  # points: a room label's size on a plan, largest first


def room_label(room: dict, scale: int) -> tuple[str, float]:
    """The room's plan label and its size in points: its name and written size, then its clear size, on
    two lines; a room too narrow for that gets the name and written size on lines of their own, as
    large as fits its width, so the label stays inside it."""
    x0, y0, x1, y1 = room["outline"]
    name, written, clear = room["name"], room["written"] or "size not written", f"{x1 - x0:.0f} x {y1 - y0:.0f} mm"
    labels = [f"{name} {written}\n{clear}", f"{name}\n{written}\n{clear}"]
    for label, size in itertools.product(labels, LABEL_SIZES):
        if max(len(line) for line in label.splitlines()) * 0.62 * size * 25.4 / 72 * scale <= x1 - x0:
            return label, size
    return labels[1], LABEL_SIZES[-1]


def plan_page(floor: dict, number: int, variant: dict, rooms: list[dict], project: str, page_number: int) -> Figure:
    view = bounds(floor)
    scale = standard_scale(*size(view), PLAN_AREA[2:])
    fig = page(
        f"{variant['name']}: {variant['style']['name']}, furnished plan, {floor_name(number)}",
        f"Scale 1:{scale} at A3. Rooms with their written size and their clear size from the walls; dimensions in mm.",
        project,
        page_number,
    )
    ax = scaled_axes(fig, PLAN_AREA, grow(view, MARGIN * scale), scale)
    draw_floor(ax, floor, {room["name"] for room in rooms}, variant["style"]["colours"])
    draw_items(ax, [item for room in rooms for item in room["items"]], variant["style"]["colours"], "{name}", 4.5)
    pieces = [item["box"] for room in rooms for item in room["items"]]
    for room in floor["rooms"]:
        label, fontsize = room_label(room, scale)
        ax.text(
            *label_spot(room["outline"], label, pieces, fontsize * 25.4 / 72 * scale),
            label,
            ha="center",
            va="center",
            fontsize=fontsize,
            weight="bold",
            color=INK,
            zorder=7,
            bbox={"fc": "white", "ec": "none", "alpha": 0.75, "pad": 1},
        )
    for note in floor.get("notes", []):  # a room read could not close: its label only, no outline
        label = f"{note['name']} {note['written']}\noutline not closed"
        ax.text(
            *note["label_at"],
            label,
            ha="center",
            va="center",
            fontsize=LABEL_SIZES[-1],
            color=MUTED,
            zorder=7,
            bbox={"fc": "white", "ec": "none", "alpha": 0.75, "pad": 1},
        )
    x0, y0, x1, y1 = view
    dimension(ax, (x0, y0), (x1, y0), -7 * scale, f"{x1 - x0:.0f} mm ({ft_in(x1 - x0)})", scale)
    dimension(ax, (x0, y0), (x0, y1), -7 * scale, f"{y1 - y0:.0f} mm ({ft_in(y1 - y0)})", scale)
    scale_bar(fig, COLUMN + 30, 236, scale)
    palette(fig, COLUMN + 30, 215, variant["style"])
    return fig


def picture(fig: Figure, area: tuple[float, ...], image: Path) -> None:
    """The image file fitted, true to its proportions, in area (paper mm), centred across and at its top."""
    pixels = matplotlib.image.imread(image)
    height, width = pixels.shape[:2]
    shown = min(area[2] / width, area[3] / height)
    left = area[0] + (area[2] - width * shown) / 2
    bottom = area[1] + area[3] - height * shown
    ax = fig.add_axes((left / PAPER[0], bottom / PAPER[1], width * shown / PAPER[0], height * shown / PAPER[1]))
    ax.imshow(pixels, interpolation="none")
    ax.set_axis_off()


def cutaway(variant: dict, number: int, image: Path, project: str, page_number: int) -> Figure:
    fig = page(
        f"{variant['name']}: {variant['style']['name']}, cutaway, {floor_name(number)}",
        f"{THREE_D}; {CUTS}. Not to scale.",
        project,
        page_number,
    )
    picture(fig, (12, 20, 396, 242), image)
    return fig


def room_sheet(
    floor: dict, number: int, variant: dict, room: dict, image: Path, project: str, page_number: int
) -> Figure:
    outline = next(r for r in floor["rooms"] if r["name"] == room["name"])
    x0, y0, x1, y1 = outline["outline"]
    scale = standard_scale(x1 - x0, y1 - y0, (SHEET_AREA[2] - 2 * MARGIN, SHEET_AREA[3] - 2 * MARGIN))
    written = f"written {outline['written']}" if outline["written"] else "no written size, outline unverified"
    fig = page(
        f"{variant['name']}: {variant['style']['name']}, room sheet, {room['name']}",
        f"{floor_name(number)}, {written}, clear {x1 - x0:.0f} x {y1 - y0:.0f} mm. Scale 1:{scale} at A3.",
        project,
        page_number,
    )
    ax = scaled_axes(fig, SHEET_AREA, grow(outline["outline"], 2 * MARGIN * scale), scale)
    draw_floor(ax, floor, {room["name"]}, variant["style"]["colours"])
    draw_items(ax, room["items"], variant["style"]["colours"], "{name}\n{w} x {d}", 6.5)
    dimension(ax, (x0, y0), (x1, y0), -20 * scale, f"{ft_in(x1 - x0)} ({x1 - x0:.0f} mm)", scale)
    dimension(ax, (x0, y0), (x0, y1), -20 * scale, f"{ft_in(y1 - y0)} ({y1 - y0:.0f} mm)", scale)
    scale_bar(fig, COLUMN, 236, scale)
    text(fig, COLUMN, 222, "3D view", size=10, weight="bold")
    text(fig, COLUMN, 218, f"{THREE_D};\n{CUTS}. Not to scale.", size=6.5, color=MUTED, va="top")
    picture(fig, VIEW_AREA, image)
    text(fig, COLUMN, 66, "Furniture, W x D x H mm", size=10, weight="bold")
    for k, item in enumerate(room["items"]):
        w, d = item["size"]
        height = layout.CATALOGUE["pieces"][item["name"]]["height"]
        against = f"against the {item['against']} wall" if item["against"] else "free standing"
        text(fig, COLUMN, 58 - 7 * k, f"{item['name']} {w} x {d} x {height}", size=8.5)
        text(fig, COLUMN + 80, 58 - 7 * k, against, size=7.5, color=MUTED)
    return fig


ROWS = 32  # schedule rows per page


def schedule_rows(variant: dict) -> list[tuple]:
    """(floor, room, item, size, quantity) for each distinct piece of the variant, in plan order."""
    count = Counter()
    for number, floor in enumerate(variant["floors"], 1):
        for room in floor["rooms"]:
            for item in room["items"]:
                w, d = item["size"]
                height = layout.CATALOGUE["pieces"][item["name"]]["height"]
                count[(floor_name(number), room["name"], item["name"], f"{w} x {d} x {height}")] += 1
    return [(*key, str(quantity)) for key, quantity in count.items()]


def schedule_pages(variant: dict, project: str, first: int) -> list[Figure]:
    rows = schedule_rows(variant)
    columns = (("Floor", 12), ("Room", 52), ("Item", 132), ("W x D x H (mm)", 222), ("Qty", 312))
    pages = []
    for start in range(0, len(rows), ROWS):
        fig = page(
            f"{variant['name']}: {variant['style']['name']}, furniture schedule",
            "Each piece by floor and room, its size as width x depth x height in mm, and how many.",
            project,
            first + len(pages),
        )
        for heading, x in columns:
            text(fig, x, 255, heading, size=9, weight="bold")
        for k, row in enumerate(rows[start : start + ROWS]):
            y = 247 - 7 * k
            fig.add_artist(Line2D([12 / PAPER[0], 330 / PAPER[0]], [(y - 2.2) / PAPER[1]] * 2, color=RULE, lw=0.4))
            for value, (_, x) in zip(row, columns):
                text(fig, x, y, value, size=8.5)
        pages.append(fig)
    return pages


AI_PAGES = {  # kind: what the page is called, and its caption
    "floor": (
        "AI top view",
        "an AI rendering of the furnished plan before it, not to scale; that plan is the measured truth.",
    ),
    "room": (
        "AI top view",
        "an AI rendering of the room sheet's plan, not to scale; the room sheet is the measured truth.",
    ),
    "repaint": (
        "AI 3D view",
        "an AI repaint of the room sheet's Blender 3D view; the room sheet is the measured truth.",
    ),
    "mood": (
        "mood image",
        "an AI impression of the style, not to scale and not the layout; the plans are the measured truth.",
    ),
}


FLAG_WIDTH, FLAG_LINE = 190, 4.2  # characters per flag line, and its height in paper mm


def flag_lines(differences: list[str]) -> list[str]:
    """The flag under a page whose AI image failed its check: why the exact image shows, and each difference."""
    head = (
        "Flagged: the AI image still differed from its exact source after its retries, so the exact image is"
        " shown. Differences found:"
    )
    lines = textwrap.wrap(head, FLAG_WIDTH)
    for difference in differences:
        lines += textwrap.wrap(f"- {difference}", FLAG_WIDTH, subsequent_indent="  ")
    return lines


def ai_page(
    variant: dict,
    number: int,
    room: str | None,
    kind: str,
    image: Path,
    project: str,
    page_number: int,
    differences: list[str] | None = None,
):
    name, caption = AI_PAGES[kind]
    where = f"{room}, {floor_name(number)}" if room else floor_name(number)
    fig = page(
        f"{variant['name']}: {variant['style']['name']}, {name}, {where}",
        f"Illustrative: {caption}",
        project,
        page_number,
    )
    lines = flag_lines(differences) if differences else []
    for k, line in enumerate(lines):
        text(fig, 12, 16 + (len(lines) - 1 - k) * FLAG_LINE, line, size=8, color=INK)
    below = 20 + len(lines) * FLAG_LINE
    picture(fig, (12, below, 396, 262 - below), image)
    return fig


TOP_VIEW_INCHES, TOP_VIEW_DPI, TOP_VIEW_MARGIN = 10, 150, 450  # the plan render's longer side, and mm round it


def plan_render(floor: dict, view, furnished: set[str], items: list[dict], colours: dict, folder: Path) -> Path:
    """The to-scale plan of view, furnished with items and labelled with their names only, as a PNG in folder
    named by a hash of what it shows, drawn only when missing."""
    shown = json.dumps([floor, sorted(furnished), items, colours, list(view)], sort_keys=True)
    png = folder / f"{hashlib.sha256(shown.encode()).hexdigest()[:16]}.png"
    if png.exists():
        return png
    width, depth = size(view)
    long = max(width, depth)
    fig = Figure(figsize=(TOP_VIEW_INCHES * width / long, TOP_VIEW_INCHES * depth / long))
    ax = fig.add_axes((0, 0, 1, 1))
    draw_floor(ax, floor, furnished, colours)
    draw_items(ax, items, colours, "{name}", 7)
    ax.set_xlim(view[0], view[2])
    ax.set_ylim(view[1], view[3])
    ax.set_axis_off()
    folder.mkdir(parents=True, exist_ok=True)
    fig.savefig(png, dpi=TOP_VIEW_DPI, facecolor="white", metadata={"Software": None})
    return png


def plan_renders(plan: dict, layouts: dict, folder: Path) -> dict[tuple[str, int, str | None], Path]:
    """The plan render of each furnished floor and room of each variant, by variant name, floor number from 1,
    and room name, or None for the floor: the exact source each AI top view is redrawn from."""
    found = {}
    for variant in layouts["variants"]:
        colours = variant["style"]["colours"]
        for number, (floor, furnished) in enumerate(zip(plan["floors"], variant["floors"]), 1):
            rooms = {room["name"]: room for room in furnished["rooms"]}
            items = [item for room in furnished["rooms"] for item in room["items"]]
            view = grow(bounds(floor), TOP_VIEW_MARGIN)
            found[(variant["name"], number, None)] = plan_render(floor, view, set(rooms), items, colours, folder)
            for name, room in rooms.items():
                outline = next(r["outline"] for r in floor["rooms"] if r["name"] == name)
                view = grow(outline, TOP_VIEW_MARGIN)
                found[(variant["name"], number, name)] = plan_render(
                    floor, view, {name}, room["items"], colours, folder
                )
    return found


def write(
    plan: dict,
    layouts: dict,
    path: Path,
    project: str,
    views: dict,
    images: dict | None = None,
    flags: dict | None = None,
) -> int:
    """Write the portfolio to path and return its page count. views: the 3D view files of render3d.views, by
    variant name, floor number from 1, and room name, or None for the floor's cutaway; images: the AI image
    files of ai.current, by kind, variant name, floor number from 1, and room name, or None for a floor;
    flags: the differences of each of them that failed its check (ai.flags), keyed the same."""
    images, flags = images or {}, flags or {}
    figures = [cover(plan, layouts["variants"], project)]

    def add_ai(variant: dict, number: int, room: str | None, kind: str) -> None:
        key = (kind, variant["name"], number, room)
        if image := images.get(key):
            page_number = len(figures) + 1
            figures.append(ai_page(variant, number, room, kind, image, project, page_number, flags.get(key)))

    for variant in layouts["variants"]:
        pairs = list(zip(plan["floors"], variant["floors"]))
        for number, (floor, furnished) in enumerate(pairs, 1):
            figures.append(plan_page(floor, number, variant, furnished["rooms"], project, len(figures) + 1))
            add_ai(variant, number, None, "floor")
            image = views[(variant["name"], number, None)]
            figures.append(cutaway(variant, number, image, project, len(figures) + 1))
        for number, (floor, furnished) in enumerate(pairs, 1):
            for room in furnished["rooms"]:
                image = views[(variant["name"], number, room["name"])]
                figures.append(room_sheet(floor, number, variant, room, image, project, len(figures) + 1))
                add_ai(variant, number, room["name"], "room")
                add_ai(variant, number, room["name"], "repaint")
        figures += schedule_pages(variant, project, len(figures) + 1)
        for number, (_, furnished) in enumerate(pairs, 1):
            for room in furnished["rooms"]:
                add_ai(variant, number, room["name"], "mood")
    with matplotlib.rc_context({"pdf.fonttype": 42}), PdfPages(path) as pdf:
        for figure in figures:
            pdf.savefig(figure)
    return len(figures)
