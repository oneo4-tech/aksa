"""run-interior-layout's command line, interior.py, the test seam for every step (#66)."""

import base64
import hashlib
import io
import itertools
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

import ezdxf
import matplotlib.image
import numpy as np
import pymupdf
import pytest
from interior_plans import (
    DIMENSIONS,
    DOORS,
    INCH,
    OUTER,
    ROOMS,
    SHEET_GAP,
    SOFA_BLOCK,
    pdf_x,
    two_bedroom_dwg,
    two_bedroom_dxf,
    two_bedroom_pdf,
)

# A script serving one skill stays in the skill (components.md), outside the pytest pythonpath.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentic/skills/civil/run-interior-layout/scripts"))
import ai
import interior
import layout
import portfolio as portfolio_pages
import render3d

RUN_BLENDER = render3d.run_blender  # the real one, for the test that hides Blender


class Blender:
    """A stand-in for render3d.run_blender: records each scene and writes a small PNG in place of its render."""

    def __init__(self):
        self.scenes = []

    def __call__(self, description: Path, png: Path) -> None:
        self.scenes.append(json.loads(description.read_text()))
        matplotlib.image.imsave(png, np.full((30, 40, 3), 0.8))


@pytest.fixture(autouse=True)
def blender(request, monkeypatch) -> Blender | None:
    """Outside the media tests Blender is stood in for, so the portfolio tests stay fast; they render the
    real scene descriptions, and the media tests render them in Blender."""
    if request.node.get_closest_marker("media"):
        return None
    fake = Blender()
    monkeypatch.setattr(render3d, "run_blender", fake)
    return fake


@pytest.mark.parametrize("argv", [["read"], ["furnish", "flat", "--variants", "5"]])
def test_bad_input_exits_2_apart_from_needing_the_owner(argv, capsys):
    assert interior.main(argv) == 2
    assert "error:" in capsys.readouterr().err


def test_the_two_bedroom_fixture_is_a_clean_millimetre_dxf_with_each_rooms_written_size(tmp_path):
    doc = ezdxf.readfile(two_bedroom_dxf(tmp_path / "plan.dxf"))
    assert not doc.audit().has_errors
    assert doc.header["$INSUNITS"] == 4
    labels = {text.dxf.text for text in doc.modelspace().query("TEXT[layer=='TEXT']")}
    assert labels == {f"{name} {room.written}" for name, room in ROOMS.items()}
    layers = {entity.dxf.layer for entity in doc.modelspace()}
    assert {"WALL", "DOOR", "WINDOW", "FIXTURE", "DIM"} <= layers


def project(root: Path) -> Path:
    """The workspace of project flat under root, with an empty input/."""
    path = root / ".projects/civil/flat"
    (path / "input").mkdir(parents=True)
    return path


def read(root: Path, *flags: str) -> int:
    return interior.main(["read", "flat", *flags], root=root)


def rooms(root: Path) -> dict:
    plan = json.loads((root / ".projects/civil/flat/work/plan.json").read_text())
    return {room["name"]: room for floor in plan["floors"] for room in floor["rooms"]}


@pytest.mark.parametrize(
    "make",
    [
        pytest.param(lambda folder: two_bedroom_dxf(folder / "plan.dxf"), id="dxf"),
        pytest.param(lambda folder: two_bedroom_dxf(folder / "plan.dxf", units="in", split_labels=True), id="dxf-in"),
        pytest.param(lambda folder: two_bedroom_dwg(folder / "plan.dwg"), id="dwg", marks=pytest.mark.media),
    ],
)
def test_read_derives_rooms_within_1_percent_of_written_sizes(make, tmp_path):
    make(project(tmp_path) / "input")
    assert read(tmp_path) == 0
    plan = json.loads((tmp_path / ".projects/civil/flat/work/plan.json").read_text())
    [floor] = plan["floors"]
    assert plan["units"] == "mm"
    assert floor["walls"] and floor["windows"] and len(floor["fixtures"]) == 3
    assert len(floor["doors"]) == len(DOORS)
    assert [round(d["measured"], 1) for d in floor["dimensions"]] == pytest.approx(DIMENSIONS)
    derived = {room["name"]: room for room in floor["rooms"]}
    assert derived.keys() == ROOMS.keys()
    for name, room in derived.items():
        x0, y0, x1, y1 = room["outline"]
        w, d = room["written_mm"]
        assert abs((x1 - x0) * (y1 - y0) - w * d) / (w * d) <= 0.01, name
        assert room["outline"] == pytest.approx(ROOMS[name].outline, abs=26), name  # in mm, whatever the units
        assert room["status"] == "checked"


@pytest.mark.parametrize("open_room", ["BEDROOM 2", "KITCHEN"], ids=["furnishable-stops", "unfurnished-note"])
def test_read_stops_only_for_furnishable_rooms_it_cannot_close(open_room, tmp_path, capsys):
    """AC6 as amended: a furnishable room it cannot close stops read; any other is a note and read goes on."""
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf", open_room=open_room)
    code = read(tmp_path)
    out, err = capsys.readouterr()
    if open_room == "BEDROOM 2":
        assert code == 3
        assert "BEDROOM 2" in err and "--room" in err
        assert not any(name in err for name in ROOMS if name != "BEDROOM 2")
        assert not (tmp_path / ".projects/civil/flat/work/plan.json").exists()
    else:
        assert code == 0
        plan = json.loads((tmp_path / ".projects/civil/flat/work/plan.json").read_text())
        [floor] = plan["floors"]
        assert [note["name"] for note in floor["notes"]] == ["KITCHEN"]
        assert floor["notes"][0]["written"] == ROOMS["KITCHEN"].written
        assert {room["name"] for room in floor["rooms"]} == ROOMS.keys() - {"KITCHEN"}
        assert re.search(r"KITCHEN: .*not closed.*note", out)


def test_read_takes_the_outline_the_owner_marks(tmp_path):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf", open_room="BEDROOM 2")
    outline = ",".join(f"{v:.0f}" for v in ROOMS["BEDROOM 2"].outline)
    assert read(tmp_path, "--room", f"BEDROOM 2={outline}") == 0
    marked = rooms(tmp_path)["BEDROOM 2"]
    assert marked["status"] == "marked"
    assert marked["outline"] == pytest.approx(ROOMS["BEDROOM 2"].outline, abs=1)


def test_read_takes_each_mark_for_the_room_of_that_name_nearest_it(tmp_path):
    """Floors drawn side by side share room names: each --room marks only the room whose label is nearest it."""
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf", open_room="BEDROOM 2", sheets=2)
    shift = (OUTER[2] + SHEET_GAP) * INCH
    first = ROOMS["BEDROOM 2"].outline
    second = (first[0] + shift, first[1], first[2] + shift, first[3])
    flags = [f"BEDROOM 2={','.join(f'{v:.0f}' for v in box)}" for box in (first, second)]
    assert read(tmp_path, "--sheet", "1", "--sheet", "2", "--room", flags[0], "--room", flags[1]) == 0
    plan = json.loads((tmp_path / ".projects/civil/flat/work/plan.json").read_text())
    marked = [room["outline"] for floor in plan["floors"] for room in floor["rooms"] if room["name"] == "BEDROOM 2"]
    assert marked == [pytest.approx(first, abs=1), pytest.approx(second, abs=1)]


def test_read_refuses_a_mark_for_a_room_on_no_picked_sheet(tmp_path, capsys):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf", sheets=2, notes=("STORE",))  # STORE on sheet 1 only
    assert read(tmp_path, "--sheet", "2", "--room", "STORE=1000,1000,2000,2000") == 2
    err = capsys.readouterr().err
    assert "STORE" in err and "no picked sheet" in err


def test_read_stops_on_several_sheets_and_reads_each_one_picked_as_a_floor(tmp_path, capsys):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf", sheets=2)
    assert read(tmp_path) == 3
    err = capsys.readouterr().err
    assert "sheet 1" in err and "sheet 2" in err and "--sheet" in err
    assert read(tmp_path, "--sheet", "2") == 0
    assert rooms(tmp_path)["LIVING"]["outline"][0] > ROOMS["LIVING"].outline[2]
    assert read(tmp_path, "--sheet", "1", "--sheet", "2") == 0
    plan = json.loads((tmp_path / ".projects/civil/flat/work/plan.json").read_text())
    assert [len(floor["rooms"]) for floor in plan["floors"]] == [len(ROOMS)] * 2


@pytest.mark.parametrize(
    "argv",
    [["--sheet", "3"], ["--room", "BEDROOM 2"], ["--room", "STORE=1,2,3,4"]],
    ids=["sheet", "room", "unknown-room"],
)
def test_read_refuses_a_bad_answer_as_bad_input(argv, tmp_path, capsys):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf", sheets=2)
    assert read(tmp_path, *argv) == 2
    assert capsys.readouterr().err


@pytest.mark.parametrize("files", [[], ["a.dxf", "b.dxf"]], ids=["none", "two"])
def test_read_fails_clearly_without_exactly_one_drawing(files, tmp_path, capsys):
    folder = project(tmp_path) / "input"
    for name in files:
        two_bedroom_dxf(folder / name)
    assert read(tmp_path) == 1
    assert "input/" in capsys.readouterr().err


@pytest.mark.media
@pytest.mark.parametrize("case", ["no-converter", "corrupt"])
def test_read_fails_clearly_without_libredwg_or_on_unreadable_dwg(case, tmp_path, monkeypatch, capsys):
    folder = project(tmp_path) / "input"
    if case == "no-converter":
        two_bedroom_dwg(folder / "plan.dwg")
        monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    else:
        (folder / "plan.dwg").write_bytes(b"AC1032" + bytes(range(256)) * 8)
    assert read(tmp_path) == 1
    err = capsys.readouterr().err
    if case == "no-converter":
        assert "dwg2dxf" in err and "brew install libredwg" in err
    else:
        assert "plan.dwg" in err and "save it as DXF" in err


@pytest.mark.parametrize(
    "rename", [{"WALL": "A-WALL"}, {"WALL": "A-WALL", "WINDOW": "A-GLAZ"}], ids=["walls", "walls-and-windows"]
)
def test_read_fails_clearly_when_no_layer_matches_the_walls(rename, tmp_path, capsys):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf", rename=rename)
    assert read(tmp_path) == 1
    err = capsys.readouterr().err
    assert "A-WALL" in err and "references/layers.yaml" in err


def test_read_marks_a_room_without_a_written_size_unverified(tmp_path):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf", unsized=("BEDROOM 1",), title="GROUND FLOOR PLAN")
    assert read(tmp_path) == 0
    assert "GROUND FLOOR PLAN" not in rooms(tmp_path)
    room = rooms(tmp_path)["BEDROOM 1"]
    assert room["status"] == "unverified" and room["written"] is None
    assert room["outline"] == pytest.approx(ROOMS["BEDROOM 1"].outline, abs=1)


def test_read_takes_no_stair_arrow_for_a_room(tmp_path):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf", notes=("Up", "Dn", "DOWN"))
    assert read(tmp_path) == 0
    assert rooms(tmp_path).keys() == ROOMS.keys()


def test_read_takes_no_furniture_symbol_on_a_wall_layer_for_a_wall(tmp_path):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf", sofa_block=True)
    assert read(tmp_path) == 0
    plan = json.loads((tmp_path / ".projects/civil/flat/work/plan.json").read_text())
    x0, y0, x1, y1 = SOFA_BLOCK
    inside = [
        s
        for s in plan["floors"][0]["walls"]
        if all(x0 - 1 <= x <= x1 + 1 for x in s[::2]) and all(y0 - 1 <= y <= y1 + 1 for y in s[1::2])
    ]
    assert inside == []


def test_read_takes_no_line_inside_a_room_for_a_window(tmp_path):
    """A window stands in a wall, outside every room's clear outline; a symbol on the window layer inside a room is none."""
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf", hob=True)
    assert read(tmp_path) == 0
    plan = json.loads((tmp_path / ".projects/civil/flat/work/plan.json").read_text())
    x0, y0, x1, y1 = ROOMS["LIVING"].outline
    windows = plan["floors"][0]["windows"]
    assert windows and not [
        w for w in windows if all(x0 < x < x1 for x in w[::2]) and all(y0 < y < y1 for y in w[1::2])
    ]


def assert_checked(floor: dict) -> None:
    """Every room of the floor is checked within 1% of its written size."""
    derived = {room["name"]: room for room in floor["rooms"]}
    assert derived.keys() == ROOMS.keys()
    for name, room in derived.items():
        x0, y0, x1, y1 = room["outline"]
        w, d = room["written_mm"]
        assert room["status"] == "checked", name
        assert abs((x1 - x0) * (y1 - y0) - w * d) / (w * d) <= 0.01, name


@pytest.mark.parametrize(
    ("options", "scaled_by"),
    [({}, "1:50"), ({"note": False}, "dimension"), ({"note": False, "off": 0.05}, None)],
    ids=["scale-note", "calibration", "mismatch"],
)
def test_read_scales_vector_pdf_and_stops_on_mismatch(options, scaled_by, tmp_path, capsys):
    two_bedroom_pdf(project(tmp_path) / "input/plan.pdf", **options)
    code = read(tmp_path)
    if scaled_by is None:
        assert code == 3
        err = capsys.readouterr().err
        assert "3658" in err and "4801" in err and "--calibrate" in err
        assert not (tmp_path / ".projects/civil/flat/work/plan.json").exists()
        return
    assert code == 0
    plan = json.loads((tmp_path / ".projects/civil/flat/work/plan.json").read_text())
    [floor] = plan["floors"]
    assert plan["units"] == "mm" and scaled_by in floor["scale"]["from"]
    assert floor["walls"]
    assert_checked(floor)


def test_read_calibrates_a_pdf_from_the_span_the_owner_gives(tmp_path, capsys):
    two_bedroom_pdf(project(tmp_path) / "input/plan.pdf", note=False, dimensions=False)
    assert read(tmp_path) == 3
    assert "--calibrate" in capsys.readouterr().err
    x0, _, x1, _ = ROOMS["BEDROOM 1"].box
    assert read(tmp_path, "--calibrate", f"{pdf_x(x0)},{pdf_x(x1)}={(x1 - x0) * INCH}") == 0
    plan = json.loads((tmp_path / ".projects/civil/flat/work/plan.json").read_text())
    assert_checked(plan["floors"][0])


@pytest.mark.parametrize("files", [{"plan.pdf": 2}, {"a.pdf": 1, "b.pdf": 1}], ids=["two-pages", "two-pdfs"])
def test_read_takes_each_pdf_page_as_a_floor(files, tmp_path):
    folder = project(tmp_path) / "input"
    for name, pages in files.items():
        two_bedroom_pdf(folder / name, pages=pages)
    assert read(tmp_path) == 0
    plan = json.loads((tmp_path / ".projects/civil/flat/work/plan.json").read_text())
    assert len(plan["floors"]) == 2
    for floor in plan["floors"]:
        assert_checked(floor)
    pages = [(floor["source"], floor["page"]) for floor in plan["floors"]]
    assert pages == (
        [("input/plan.pdf", 1), ("input/plan.pdf", 2)] if len(files) == 1 else [("input/a.pdf", 1), ("input/b.pdf", 1)]
    )


def test_read_rejects_a_raster_pdf(tmp_path, capsys):
    two_bedroom_pdf(project(tmp_path) / "input/plan.pdf", raster=True)
    assert read(tmp_path) == 1
    err = capsys.readouterr().err
    assert "raster" in err and "only DWG, DXF, or vector PDF are supported" in err
    assert not (tmp_path / ".projects/civil/flat/work").exists()


@pytest.mark.parametrize(
    ("drawing", "argv"),
    [("plan.pdf", ["--sheet", "1"]), ("plan.pdf", ["--calibrate", "5,2=300"]), ("plan.dxf", ["--calibrate", "1,2=3"])],
    ids=["sheet-on-pdf", "bad-calibrate", "calibrate-on-dxf"],
)
def test_read_refuses_a_flag_that_does_not_fit_the_input(drawing, argv, tmp_path, capsys):
    make = two_bedroom_pdf if drawing.endswith(".pdf") else two_bedroom_dxf
    make(project(tmp_path) / "input" / drawing)
    assert read(tmp_path, *argv) == 2
    assert argv[0] in capsys.readouterr().err


def furnish(root: Path, *flags: str) -> int:
    return interior.main(["furnish", "flat", *flags], root=root)


def layouts(root: Path) -> dict:
    return json.loads((root / ".projects/civil/flat/work/layouts.json").read_text())


def plan_rooms(root: Path) -> dict:
    """Each room of the plan as layout.check takes it: name and outline with its floor's elements, by name."""
    plan = json.loads((root / ".projects/civil/flat/work/plan.json").read_text())
    keys = ("walls", "windows", "doors", "fixtures")
    return {
        room["name"]: {"name": room["name"], "outline": room["outline"]} | {key: floor[key] for key in keys}
        for floor in plan["floors"]
        for room in floor["rooms"]
    }


@pytest.mark.parametrize("count", [2, 3])
def test_furnish_writes_checked_variants_that_differ_in_arrangement(count, tmp_path, capsys):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf")
    assert read(tmp_path) == 0
    assert furnish(tmp_path, "--variants", str(count)) == 0
    variants = layouts(tmp_path)["variants"]
    assert len(variants) == count
    assert len({variant["style"]["name"] for variant in variants}) == count
    checked = plan_rooms(tmp_path)
    arrangements = []
    for variant in variants:
        furnished = {room["name"]: room for floor in variant["floors"] for room in floor["rooms"]}
        assert furnished.keys() == {"LIVING", "BEDROOM 1", "BEDROOM 2"}
        for name, room in furnished.items():
            assert room["items"] and layout.check(checked[name], room["items"]) == [], name
        arrangements.append(
            {name: (room["anchor"], frozenset(i["name"] for i in room["items"])) for name, room in furnished.items()}
        )
    assert all(a != b for a, b in itertools.combinations(arrangements, 2))
    assert f"{count} variants" in capsys.readouterr().out


def furnished_rooms(root: Path, name: str) -> list[tuple[list[float], dict]]:
    """Each variant's furnished room called name, with its plan outline and its pieces by name."""
    two_bedroom_dxf(project(root) / "input/plan.dxf")
    assert read(root) == 0
    assert furnish(root, "--variants", "3") == 0
    outline = plan_rooms(root)[name]["outline"]
    found = []
    for variant in layouts(root)["variants"]:
        [room] = [room for floor in variant["floors"] for room in floor["rooms"] if room["name"] == name]
        pieces = defaultdict(list)
        for item in room["items"]:
            pieces[item["name"]].append(item)
        found.append((outline, pieces))
    return found


def along(box, side: str) -> tuple[float, float]:
    """A box's span along a wall on side."""
    return (box[0], box[2]) if side in "NS" else (box[1], box[3])


def centre(span) -> float:
    return (span[0] + span[1]) / 2


OPPOSITE = dict(zip("NESW", "SWNE"))


def test_furnish_faces_the_sofa_to_the_tv_unit_around_a_coffee_table(tmp_path):
    living = furnished_rooms(tmp_path, "LIVING")
    for _, pieces in living:
        [sofa], [tv], [table] = pieces["three-seat sofa"], pieces["tv unit"], pieces["coffee table"]
        side = sofa["against"]
        assert tv["against"] == OPPOSITE[side]
        assert abs(centre(along(sofa["box"], side)) - centre(along(tv["box"], side))) <= 50
        assert abs(centre(along(table["box"], side)) - centre(along(sofa["box"], side))) <= 50
        across = "EW" if side in "NS" else "NS"  # the axis from the sofa to the tv unit
        lo, hi = sorted([along(sofa["box"], across[0]), along(tv["box"], across[0])])
        assert lo[1] <= along(table["box"], across[0])[0] and along(table["box"], across[0])[1] <= hi[0]
        seats = [item for item in itertools.chain.from_iterable(pieces.values()) if item["kind"] == "seating"]
        assert all(layout.gap(seat["box"], table["box"]) <= layout.COFFEE_GAP[1] + 1 for seat in seats)
    assert any(len(pieces["armchair"]) for _, pieces in living)


@pytest.mark.parametrize("name", ["BEDROOM 1", "BEDROOM 2"])
def test_furnish_centres_each_bed_on_its_wall_between_two_side_tables(name, tmp_path):
    for outline, pieces in furnished_rooms(tmp_path, name):
        [bed] = pieces["double bed"]
        side = bed["against"]
        assert abs(centre(along(bed["box"], side)) - centre(along(outline, side))) <= 50
        tables = pieces["side table"]
        assert len(tables) == 2 and all(table["against"] == side for table in tables)
        assert all(layout.gap(table["box"], bed["box"]) <= 1 for table in tables)
        head = {"N": 3, "S": 1, "E": 2, "W": 0}[side]  # the box edge on the wall
        assert all(abs(table["box"][head] - bed["box"][head]) <= 1 for table in tables)
        lo, hi = along(bed["box"], side)
        assert sorted(along(table["box"], side)[1] <= lo + 1 for table in tables) == [False, True]
        assert all(along(table["box"], side)[0] >= hi - 1 or along(table["box"], side)[1] <= lo + 1 for table in tables)


def test_furnish_stops_naming_a_room_with_no_valid_arrangement(tmp_path, capsys):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf")
    assert read(tmp_path) == 0
    path = tmp_path / ".projects/civil/flat/work/plan.json"
    plan = json.loads(path.read_text())
    room = next(room for room in plan["floors"][0]["rooms"] if room["name"] == "BEDROOM 2")
    x0, y0, _, _ = room["outline"]
    room["outline"] = [x0, y0, x0 + 2000, y0 + 2000]
    path.write_text(json.dumps(plan))
    assert furnish(tmp_path) == 3
    err = capsys.readouterr().err
    assert "BEDROOM 2" in err and "double bed: " in err
    assert "BEDROOM 1" not in err
    assert not (tmp_path / ".projects/civil/flat/work/layouts.json").exists()


def test_furnish_refuses_without_a_plan(tmp_path, capsys):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf")
    assert furnish(tmp_path) == 1
    err = capsys.readouterr().err
    assert "work/plan.json" in err and "run read first" in err


@pytest.mark.parametrize(
    ("make", "note"),
    [
        (lambda folder: two_bedroom_pdf(folder / "plan.pdf"), "door swing and window sill rules had nothing to check"),
        (lambda folder: two_bedroom_dxf(folder / "plan.dxf", unsized=("BEDROOM 1",)), "BEDROOM 1: unverified"),
    ],
    ids=["pdf-floor", "unverified-room"],
)
def test_furnish_says_what_it_could_not_check(make, note, tmp_path, capsys):
    make(project(tmp_path) / "input")
    assert read(tmp_path) == 0
    capsys.readouterr()
    assert furnish(tmp_path) == 0
    assert note in capsys.readouterr().out


def test_furnish_stops_when_fewer_different_layouts_fit_than_variants_asked(tmp_path, capsys):
    # A bedroom just big enough for its bed against the top or the bottom wall: two layouts, no more.
    room = {"name": "BEDROOM", "written": None, "outline": [0, 0, 2700, 2950], "status": "unverified"}
    floor = {"rooms": [room], "walls": [], "windows": [], "doors": [], "fixtures": []}
    (project(tmp_path) / "work").mkdir()
    (tmp_path / ".projects/civil/flat/work/plan.json").write_text(json.dumps({"units": "mm", "floors": [floor]}))
    assert furnish(tmp_path, "--variants", "3") == 3
    assert "--variants 2" in capsys.readouterr().err
    assert furnish(tmp_path, "--variants", "2") == 0


def portfolio(root: Path) -> int:
    return interior.main(["portfolio", "flat"], root=root)


def furnished(root: Path, variants: int = 2, **options) -> Path:
    """Read and furnish the two-bedroom plan; the path its portfolio is written to."""
    two_bedroom_dxf(project(root) / "input/plan.dxf", **options)
    assert read(root) == 0
    assert furnish(root, "--variants", str(variants)) == 0
    return root / ".projects/civil/flat/portfolio.pdf"


def text_rows(page) -> list[str]:
    """A page's text as rows: the words sharing a baseline, left to right."""
    rows = defaultdict(list)
    for x0, _, _, y1, word, *_ in page.get_text("words"):
        rows[round(y1)].append((x0, word))
    return [" ".join(word for _, word in sorted(words)) for _, words in sorted(rows.items())]


def sheets(pages: list[str], variant: str, kind: str) -> list[str]:
    return [text for text in pages if f"{variant}:" in text and kind in text]


@pytest.mark.parametrize("count", [2, 3])
def test_portfolio_has_cover_and_per_variant_plan_rooms_and_schedule(count, tmp_path, capsys):
    path = furnished(tmp_path, count)
    capsys.readouterr()
    assert portfolio(tmp_path) == 0
    assert "wrote portfolio.pdf" in capsys.readouterr().out
    doc = pymupdf.open(path)
    pages = [" ".join(text_rows(page)) for page in doc]
    variants = layouts(tmp_path)["variants"]
    assert "Furnished interior layout" in pages[0]
    assert all(v["name"] in pages[0] and v["style"]["name"] in pages[0] for v in variants)
    assert all("not a construction drawing" in text for text in pages)
    plan = rooms(tmp_path)
    for variant in variants:
        [drawing] = sheets(pages, variant["name"], "furnished plan")
        assert re.search(r"Scale 1:\d+", drawing) and variant["style"]["name"] in drawing
        for name, room in plan.items():
            x0, y0, x1, y1 = room["outline"]
            assert f"{name} {room['written']}" in drawing and f"{x1 - x0:.0f} x {y1 - y0:.0f} mm" in drawing, name
        assert "9449 mm" in drawing  # the building's overall width, 372 inches
        furnished_rooms = [room for floor in variant["floors"] for room in floor["rooms"]]
        for room in furnished_rooms:
            [sheet] = sheets(pages, variant["name"], f"room sheet, {room['name']}")
            x0, y0, x1, y1 = plan[room["name"]]["outline"]
            assert f"{x1 - x0:.0f} mm" in sheet and f"{y1 - y0:.0f} mm" in sheet
            for item in room["items"]:
                assert f"{item['name']} {item['size'][0]} x {item['size'][1]}" in sheet, item["name"]
        schedule = [
            row
            for text, page in zip(pages, doc)
            if sheets([text], variant["name"], "furniture schedule")
            for row in text_rows(page)
        ]
        for room in furnished_rooms:
            for item in room["items"]:
                height = layout.CATALOGUE["pieces"][item["name"]]["height"]
                w, d = item["size"]
                quantity = sum(other["name"] == item["name"] for other in room["items"])  # side tables come in pairs
                assert f"Floor 1 {room['name']} {item['name']} {w} x {d} x {height} {quantity}" in schedule, item[
                    "name"
                ]
    assert len(doc) == 1 + count * (1 + 1 + 3 + 1)  # cover; per variant: plan, cutaway, 3 room sheets, schedule


def line_lengths(page) -> list[float]:
    """The length of every straight line drawn on a page, in PDF points."""
    return [math.dist(item[1], item[2]) for path in page.get_drawings() for item in path["items"] if item[0] == "l"]


def test_portfolio_draws_plans_and_room_sheets_at_their_stated_scale(tmp_path):
    path = furnished(tmp_path)
    assert portfolio(tmp_path) == 0
    plan = json.loads((tmp_path / ".projects/civil/flat/work/plan.json").read_text())
    wall = max(math.dist(w[:2], w[2:]) for w in plan["floors"][0]["walls"])
    checked = 0
    for page in pymupdf.open(path):
        text = page.get_text()
        if not (scale := re.search(r"Scale 1:(\d+)", text)):
            continue
        point = 72 / 25.4 / int(scale[1])  # PDF points per mm of building
        if "furnished plan" in text:
            spans = [wall]
        else:
            [name] = [name for name in rooms(tmp_path) if f"room sheet, {name}\n" in text]
            x0, y0, x1, y1 = rooms(tmp_path)[name]["outline"]
            spans = [x1 - x0, y1 - y0]
        drawn = line_lengths(page)
        for span in spans:
            assert any(abs(length - span * point) <= 0.002 * span * point for length in drawn), (text[:60], span)
        checked += 1
    assert checked == 2 * (1 + 3)


def test_portfolio_writes_each_room_label_inside_its_room(tmp_path):
    path = furnished(tmp_path, 3)
    assert portfolio(tmp_path) == 0
    plan = rooms(tmp_path)
    width, depth = ((OUTER[2] - OUTER[0]) * INCH, (OUTER[3] - OUTER[1]) * INCH)
    checked = 0
    for page in pymupdf.open(path):
        text = page.get_text()
        if "furnished plan" not in text:
            continue
        point = 72 / 25.4 / int(re.search(r"Scale 1:(\d+)", text)[1])
        lines = [item for draw in page.get_drawings() for item in draw["items"] if item[0] == "l"]
        # The outer wall's faces: its left end is plan x 0, its top plan y = depth.
        left = min(min(a.x, b.x) for _, a, b in lines if abs(abs(b.x - a.x) - width * point) < 1)
        top = min(min(a.y, b.y) for _, a, b in lines if abs(abs(b.y - a.y) - depth * point) < 1)
        for name, room in plan.items():
            [found] = page.search_for(f"{name} {room['written']}")
            x0, y0, x1, y1 = room["outline"]
            box = ((found.x0 - left) / point, depth - (found.y1 - top) / point)
            box += ((found.x1 - left) / point, depth - (found.y0 - top) / point)
            assert x0 <= box[0] and box[2] <= x1 and y0 <= box[1] and box[3] <= y1, (text[:40], name)
        checked += 1
    assert checked == 3


def test_portfolio_labels_a_room_left_as_a_note_on_each_plan_without_an_outline(tmp_path):
    """An unfurnished room read could not close (AC6) is furnished nowhere and named on the plans by its label only."""
    path = furnished(tmp_path, open_room="KITCHEN")
    assert portfolio(tmp_path) == 0
    plans = [" ".join(text_rows(page)) for page in pymupdf.open(path) if "furnished plan" in page.get_text()]
    assert len(plans) == 2
    assert all(f"KITCHEN {ROOMS['KITCHEN'].written} outline not closed" in text for text in plans)
    assert not any("room sheet, KITCHEN" in page.get_text() for page in pymupdf.open(path))


def test_portfolio_fits_each_room_label_in_a_narrow_room_at_1_to_100(tmp_path):
    """At 1:100 the 5'0" wide toilet cannot hold its label on one line: name, size, and clear size stay inside it."""
    path = furnished(tmp_path, compound=True)
    assert portfolio(tmp_path) == 0
    plan = rooms(tmp_path)
    # The plan's overall dimension lines: its width runs to the compound wall's end.
    width, depth = ((OUTER[2] + 600 - OUTER[0]) * INCH, (OUTER[3] - OUTER[1]) * INCH)
    page = next(page for page in pymupdf.open(path) if "furnished plan" in page.get_text())
    assert "Scale 1:100" in page.get_text()
    point = 72 / 25.4 / 100
    lines = [item for draw in page.get_drawings() for item in draw["items"] if item[0] == "l"]
    left = min(min(a.x, b.x) for _, a, b in lines if abs(abs(b.x - a.x) - width * point) < 1)
    top = min(min(a.y, b.y) for _, a, b in lines if abs(abs(b.y - a.y) - depth * point) < 1)
    for name, room in plan.items():
        x0, y0, x1, y1 = room["outline"]
        for text in (name, f"{x1 - x0:.0f} x {y1 - y0:.0f} mm"):
            found = page.search_for(text)[0]
            box = ((found.x0 - left) / point, depth - (found.y1 - top) / point)
            box += ((found.x1 - left) / point, depth - (found.y0 - top) / point)
            assert x0 <= box[0] and box[2] <= x1 and y0 <= box[1] and box[3] <= y1, (name, text)


def test_portfolio_leaves_out_the_drawings_existing_furniture(tmp_path):
    path = furnished(tmp_path, furniture=True)
    assert portfolio(tmp_path) == 0
    page = next(page for page in pymupdf.open(path) if "furnished plan" in page.get_text())
    point = 72 / 25.4 / int(re.search(r"Scale 1:(\d+)", page.get_text())[1])
    assert not any(abs(length - 1234.5 * point) < 0.5 for length in line_lengths(page))


def test_portfolio_refuses_without_layouts(tmp_path, capsys):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf")
    assert read(tmp_path) == 0
    assert portfolio(tmp_path) == 1
    assert "work/layouts.json is missing: run furnish first" in capsys.readouterr().err
    assert not (tmp_path / ".projects/civil/flat/portfolio.pdf").exists()


@pytest.mark.parametrize("colours", [3, 6])
def test_portfolio_cover_keeps_each_variants_palette_above_the_next_heading(colours, tmp_path):
    furnished(tmp_path, 3)
    path = tmp_path / ".projects/civil/flat/work/layouts.json"
    data = json.loads(path.read_text())
    for k, variant in enumerate(data["variants"]):
        parts = ["furniture", "floor", "accent"] + [f"extra{i}" for i in range(colours - 3)]
        variant["style"]["colours"] = {part: f"#{k * 80 + 20:02x}{i * 40 + 10:02x}80" for i, part in enumerate(parts)}
    path.write_text(json.dumps(data))
    assert portfolio(tmp_path) == 0
    cover = pymupdf.open(tmp_path / ".projects/civil/flat/portfolio.pdf")[0]
    words = cover.get_text("words")
    fills = [(path["rect"], path["fill"]) for path in cover.get_drawings() if path.get("fill")]
    variants = data["variants"]
    for variant, after in itertools.pairwise(variants):
        heading = next(w for w in words if w[4] == after["name"].split()[-1] + ":")  # "B:" of "Variant B:"
        for colour in variant["style"]["colours"].values():
            rgb = tuple(int(colour[k : k + 2], 16) / 255 for k in (1, 3, 5))
            boxes = [rect for rect, fill in fills if fill == pytest.approx(rgb, abs=0.01)]
            boxes += [pymupdf.Rect(w[:4]) for w in words if w[4] == colour]
            assert len(boxes) == 2, colour
            assert all(box.y1 <= heading[1] for box in boxes), (colour, after["name"])


def scenes(root: Path) -> dict[str, tuple[dict, list[str]]]:
    """Each rendered scene description in work/3d/ by its title, with the objects Blender built from it."""
    found = {}
    for path in (root / ".projects/civil/flat/work/3d").glob("*.json"):
        if not path.name.endswith(".objects.json"):
            scene = json.loads(path.read_text())
            found[scene["title"]] = (scene, json.loads(path.with_suffix(".objects.json").read_text()))
    return found


@pytest.mark.media
def test_portfolio_has_blender_3d_per_room_and_cutaway(tmp_path):
    """Per variant, each furnished room's sheet and each floor's cutaway shows one Blender render, of the
    scene holding that room's or floor's layouts.json pieces at their boxes, each built in Blender as its
    typed parts."""
    path = furnished(tmp_path, 2)
    assert portfolio(tmp_path) == 0
    doc = pymupdf.open(path)
    pages = [" ".join(text_rows(page)) for page in doc]
    rendered = scenes(tmp_path)

    def shows(kind: str, title: str, items: list[dict]) -> None:
        [page] = [p for p, text in zip(doc, pages) if sheets([text], variant["name"], kind)]
        [image] = page.get_image_info()
        assert (image["width"], image["height"]) == render3d.RESOLUTION, title
        scene, objects = rendered[title]
        assert [(p["name"], p["box"]) for p in scene["pieces"]] == [(i["name"], i["box"]) for i in items], title
        expected = [f"{k} {p['name']}: {part['part']}" for k, p in enumerate(scene["pieces"]) for part in p["parts"]]
        assert sorted(o for o in objects if o[0].isdigit()) == sorted(expected), title

    for variant in layouts(tmp_path)["variants"]:
        for number, floor in enumerate(variant["floors"], 1):
            items = [item for room in floor["rooms"] for item in room["items"]]
            shows(f"cutaway, Floor {number}", f"{variant['name']}, Floor {number}, cutaway", items)
            for room in floor["rooms"]:
                shows(
                    f"room sheet, {room['name']}", f"{variant['name']}, Floor {number}, {room['name']}", room["items"]
                )
    assert len(rendered) == 2 * (1 + 3)


def test_portfolio_reuses_each_unchanged_3d_view(blender, tmp_path, capsys):
    furnished(tmp_path)
    capsys.readouterr()
    assert portfolio(tmp_path) == 0
    assert "8 rendered in Blender" in capsys.readouterr().out and len(blender.scenes) == 8
    assert portfolio(tmp_path) == 0
    assert "0 rendered in Blender" in (out := capsys.readouterr().out) and "8 reused" in out
    assert len(blender.scenes) == 8


def test_portfolio_fails_clearly_without_blender(tmp_path, monkeypatch, capsys):
    furnished(tmp_path)
    monkeypatch.setattr(render3d, "run_blender", RUN_BLENDER)
    monkeypatch.setenv("PATH", str(tmp_path / "no-blender-here"))
    capsys.readouterr()
    assert portfolio(tmp_path) == 1
    err = capsys.readouterr().err
    assert "Blender" in err and "brew install --cask blender" in err
    assert not (tmp_path / ".projects/civil/flat/portfolio.pdf").exists()


def test_3d_cuts_walls_low_where_they_hide_a_room_from_the_camera(tmp_path):
    """The camera looks from the south east: a wall with a shown room behind it, such as the outer south
    wall, is cut LOW so the furniture behind it shows; the outer north wall, with none behind it, stands FULL."""
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf")
    assert read(tmp_path) == 0
    floor = json.loads((tmp_path / ".projects/civil/flat/work/plan.json").read_text())["floors"][0]
    shown = [room["name"] for room in floor["rooms"]]
    walls = render3d.scene(
        floor, [], portfolio_pages.bounds(floor), shown, {"furniture": "#c9a77c", "accent": "#b08d57"}
    )["walls"]
    x0, _, x1, _ = ROOMS["LIVING"].outline

    def top(y: float) -> float:
        """The highest wall on the line y, within the living room's middle."""
        return max(
            w["z"][1]
            for w in walls
            if abs(w["line"][1] - y) < 1
            and abs(w["line"][3] - y) < 1
            and min(w["line"][0], w["line"][2]) < x1 - 500
            and max(w["line"][0], w["line"][2]) > x0 + 500
        )

    assert top(OUTER[1] * INCH) == render3d.LOW
    assert top(OUTER[3] * INCH) == render3d.FULL


def png(grey: float) -> bytes:
    buffer = io.BytesIO()
    matplotlib.image.imsave(buffer, np.full((30, 40, 3), grey), format="png")
    return buffer.getvalue()


FIRST, RETRIED = png(0.6), png(0.3)  # the stand-in's answer to a first request, and to a retry naming differences


class Images:
    """A stand-in for ai.request_image: records each prompt with the image sent, and answers with a small PNG,
    RETRIED when the prompt names differences to correct, else FIRST."""

    def __init__(self):
        self.requests = []

    @property
    def prompts(self) -> list[str]:
        return [prompt for prompt, _ in self.requests]

    def __call__(self, prompt: str, image: bytes | None = None) -> bytes:
        self.requests.append((prompt, image))
        return RETRIED if "differed from its source" in prompt else FIRST


DIFFERENCES = ["the dresser is drawn as a bench", "a window was added on the north wall"]


class Checks:
    """A stand-in for ai.check_image: records each check, and answers by its policy: pass (no differences),
    retry (differences for a first image only), or fallback (differences always)."""

    def __init__(self):
        self.calls = []
        self.policy = "pass"

    def __call__(self, source: bytes | None, candidate: bytes, expected: str) -> list[str]:
        self.calls.append((source, candidate, expected))
        if self.policy == "fallback" or (self.policy == "retry" and candidate == FIRST):
            return DIFFERENCES
        return []


@pytest.fixture
def checks(monkeypatch) -> Checks:
    fake = Checks()
    monkeypatch.setattr(ai, "check_image", fake)
    return fake


@pytest.fixture
def images(monkeypatch, checks) -> Images:
    fake = Images()
    monkeypatch.setattr(ai, "request_image", fake)
    monkeypatch.setenv(ai.KEY_VARIABLE, "fake-key-not-real")
    return fake


def run_ai(root: Path, *flags: str, step: str = "ai") -> int:
    return interior.main([step, "flat", *flags], root=root)


AI_PAGES = ("mood image", "AI 3D view")


def page_titles(path: Path) -> list[str]:
    """Each page's title: the text of its top 20 mm, above the rule under its title."""
    return [
        page.get_text(clip=pymupdf.Rect(0, 0, page.rect.width, 20 / 25.4 * 72)).strip() for page in pymupdf.open(path)
    ]


@pytest.mark.parametrize("step", ["ai", "mood"])
def test_ai_requests_every_image_only_with_one_yes(step, images, tmp_path, capsys):
    """Per variant of the two-bedroom plan (3 furnished rooms, 1 floor): 3 mood images and 3 AI repaints of the
    Blender room views, 12 in all, asked for in one question with the count and the cost, verifier retries
    included. No AI top views (dropped by the owner, 2026-12-30)."""
    path = furnished(tmp_path)
    capsys.readouterr()
    assert run_ai(tmp_path, step=step) == 3
    err = capsys.readouterr().err
    assert "12 AI images to make: 6 mood, 6 3D repaint." in err
    assert "USD 0.07 each" in err and "USD 0.84" in err and "USD 2.52" in err and "2 verifier retries" in err
    assert f"checked by {ai.CHECK_MODEL}" in err and f"USD {ai.CHECK_USD:.2f} per check" in err
    assert f"12 checks, USD {12 * ai.CHECK_USD:.2f}" in err and f"36 checks, USD {36 * ai.CHECK_USD:.2f}" in err
    assert "--yes" in err and err.count("needs the owner") == 1
    assert images.requests == []
    work = tmp_path / ".projects/civil/flat/work"
    assert not any((work / folder).exists() for folder in ("mood", "ai-top", "ai-3d"))

    assert run_ai(tmp_path, "--yes", step=step) == 0
    assert "wrote 12 AI images" in (out := capsys.readouterr().out) and "USD 0.84" in out
    assert len(images.requests) == 12 and not (work / "ai-top").exists()
    renders = {png.read_bytes() for png in (work / "3d").glob("*.png")}
    sent = [image for _, image in images.requests if image is not None]
    assert len(sent) == 6 and all(image in renders for image in sent)
    for variant in layouts(tmp_path)["variants"]:
        for room in (room for floor in variant["floors"] for room in floor["rooms"]):
            [prompt] = [
                p
                for p, image in images.requests
                if image is None and f" {room['name']}," in p and variant["style"]["name"] in p
            ]
            assert "illustrative" in prompt and variant["style"]["look"] in prompt
            for item in room["items"]:
                assert f"{item['name']} {item['size'][0]} x {item['size'][1]}" in prompt

    old = work / "ai-top/variant-a/floor-1-0123456789ab.png"  # a top view made before they were dropped
    old.parent.mkdir(parents=True)
    old.write_bytes(FIRST)
    record_of_old = old.with_name(f"{old.stem}.check.json")
    record_of_old.write_text(json.dumps({"model": ai.CHECK_MODEL, "differences": []}))
    assert portfolio(tmp_path) == 0
    assert "12 AI images" in capsys.readouterr().out and old.exists() and record_of_old.exists()
    doc = pymupdf.open(path)
    assert len(doc) == 1 + 2 * (1 + 1 + 3 + 1) + 12
    titles = page_titles(path)
    shown = [page for page, title in zip(doc, titles) if any(kind in title for kind in AI_PAGES)]
    assert len(shown) == 12
    for page in shown:
        assert "Illustrative" in page.get_text() and len(page.get_image_info()) == 1
    for variant in layouts(tmp_path)["variants"]:
        mine = [
            title.removeprefix(f"{variant['name']}: {variant['style']['name']}, ")
            for title in titles
            if title.startswith(f"{variant['name']}:")
        ]
        assert mine[:2] == ["furnished plan, Floor 1", "cutaway, Floor 1"]
        assert not any("top view" in title for title in mine)
        for room in variant["floors"][0]["rooms"]:
            k = mine.index(f"room sheet, {room['name']}")
            assert mine[k + 1] == f"AI 3D view, {room['name']}, Floor 1"
        assert sum(title.startswith("mood image") for title in mine) == 3


def test_ai_requests_only_the_images_not_made_yet(images, tmp_path, capsys):
    furnished(tmp_path)
    assert run_ai(tmp_path, "--yes") == 0
    next((tmp_path / ".projects/civil/flat/work/mood").glob("*/*.png")).unlink()
    capsys.readouterr()
    assert run_ai(tmp_path) == 3
    err = capsys.readouterr().err
    assert "1 AI image to make: 1 mood" in err and "USD 0.07 each" in err and "11 already made" in err
    assert run_ai(tmp_path, "--yes") == 0
    assert len(images.requests) == 13
    assert run_ai(tmp_path) == 0
    assert "all 12 AI images already made" in capsys.readouterr().out


def test_ai_requests_again_only_the_images_of_a_changed_room(images, tmp_path, capsys):
    """A room whose pieces change gets new images of it; every other image is kept."""
    furnished(tmp_path)
    assert run_ai(tmp_path, "--yes") == 0
    path = tmp_path / ".projects/civil/flat/work/layouts.json"
    changed = json.loads(path.read_text())
    room = changed["variants"][0]["floors"][0]["rooms"][0]
    room["items"] = room["items"][:-1]
    path.write_text(json.dumps(changed))
    capsys.readouterr()
    assert run_ai(tmp_path) == 3
    assert "2 AI images to make: 1 mood, 1 3D repaint; 10 already made" in capsys.readouterr().err


def test_ai_fails_clearly_without_the_gemini_key_before_any_paid_call(images, checks, tmp_path, monkeypatch, capsys):
    furnished(tmp_path)
    monkeypatch.delenv(ai.KEY_VARIABLE)
    assert run_ai(tmp_path, "--yes") == 1
    assert "GEMINI_API_KEY" in capsys.readouterr().err
    assert images.requests == [] and checks.calls == []


def test_ai_refuses_without_layouts(images, tmp_path, capsys):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf")
    assert read(tmp_path) == 0
    assert run_ai(tmp_path, "--yes") == 1
    assert "work/layouts.json is missing: run furnish first" in capsys.readouterr().err
    assert images.requests == []


def test_ai_keeps_one_image_per_floors_room_when_floors_share_room_names(images, tmp_path, capsys):
    two_bedroom_pdf(project(tmp_path) / "input/plan.pdf", pages=2)
    assert read(tmp_path) == 0
    assert furnish(tmp_path, "--variants", "2") == 0
    capsys.readouterr()
    assert run_ai(tmp_path, "--yes") == 0
    assert "wrote 24 AI images" in capsys.readouterr().out
    assert len(images.requests) == 24
    assert len(list((tmp_path / ".projects/civil/flat/work/mood").glob("*/*.png"))) == 12
    assert run_ai(tmp_path) == 0 and len(images.requests) == 24
    assert portfolio(tmp_path) == 0
    assert "24 AI images" in capsys.readouterr().out
    titles = [t for t in page_titles(tmp_path / ".projects/civil/flat/portfolio.pdf") if any(k in t for k in AI_PAGES)]
    assert len(titles) == len(set(titles)) == 24


def test_ai_keeps_the_mood_images_made_before_the_other_kinds(images, checks, tmp_path, capsys):
    """Mood images paid for before the AI repaints existed keep their files and are not paid again; they are
    checked once, like every other image."""
    furnished(tmp_path)
    plan_json = json.loads((tmp_path / ".projects/civil/flat/work/plan.json").read_text())
    for variant in layouts(tmp_path)["variants"]:
        for number, (floor, furnished_floor) in enumerate(zip(plan_json["floors"], variant["floors"]), 1):
            outlines = {room["name"]: room["outline"] for room in floor["rooms"]}
            for room in furnished_floor["rooms"]:
                text = ai.mood_prompt(room, outlines[room["name"]], variant["style"])
                digest = hashlib.sha256(text.encode()).hexdigest()[:12]
                stem = f"floor-{number}-{ai.slug(room['name'])}-{digest}.png"
                kept = tmp_path / ".projects/civil/flat/work/mood" / ai.slug(variant["name"]) / stem
                kept.parent.mkdir(parents=True, exist_ok=True)
                kept.write_bytes(png(0.9))
    capsys.readouterr()
    assert run_ai(tmp_path) == 3
    err = capsys.readouterr().err
    assert "6 AI images to make: 6 3D repaint; 6 already made" in err
    assert "6 of them not checked yet" in err and "12 checks" in err
    assert run_ai(tmp_path, "--yes") == 0
    assert len(images.requests) == 6 and len(checks.calls) == 12
    assert sum(candidate == png(0.9) for _, candidate, _ in checks.calls) == 6


@pytest.mark.parametrize(
    "policy, requests, flagged",
    [("pass", 12, False), ("retry", 24, False), ("fallback", 36, True)],
)
def test_ai_verifies_each_image_and_falls_back(policy, requests, flagged, images, checks, tmp_path, capsys):
    """Every AI image is checked against its exact source: one that passes is kept; one that differs is requested
    again naming the differences, at most twice; one still differing is replaced by its exact image (a mood
    image, which has none, by its room's plan render) and its page flagged with the differences."""
    path = furnished(tmp_path)
    checks.policy = policy
    capsys.readouterr()
    assert run_ai(tmp_path, "--yes") == 0
    out = capsys.readouterr().out
    assert len(images.requests) == requests and len(checks.calls) == requests
    retries = [prompt for prompt, _ in images.requests if "differed from its source" in prompt]
    assert len(retries) == requests - 12 and all(all(d in p for d in DIFFERENCES) for p in retries)
    work = tmp_path / ".projects/civil/flat/work"
    sources = {png.read_bytes() for png in [*(work / "2d").glob("*.png"), *(work / "3d").glob("*.png")]}
    for source, candidate, expected in checks.calls:
        assert source is None or source in sources
        assert "width x depth" in expected
    assert sum(source is None for source, _, _ in checks.calls) == requests // 2
    kept = [image.read_bytes() for folder in ("mood", "ai-3d") for image in (work / folder).glob("*/*.png")]
    assert len(kept) == 12
    if flagged:
        assert all(image in sources for image in kept) and "12 flagged" in out
    else:
        assert all(image == (RETRIED if policy == "retry" else FIRST) for image in kept) and "flagged" not in out
    records = list(work.glob("*/*/*.check.json"))
    assert len(records) == 12
    assert all(json.loads(r.read_text())["differences"] == (DIFFERENCES if flagged else []) for r in records)

    assert run_ai(tmp_path, "--yes") == 0
    assert len(images.requests) == requests and len(checks.calls) == requests

    assert portfolio(tmp_path) == 0
    shown = [
        page for page, title in zip(pymupdf.open(path), page_titles(path)) if any(kind in title for kind in AI_PAGES)
    ]
    assert len(shown) == 12
    for page in shown:
        words = " ".join(page.get_text().split())
        assert ("Flagged" in words and all(d in words for d in DIFFERENCES)) == flagged


class Answer(io.BytesIO):
    """A stand-in for the HTTP response urlopen returns: a JSON body, usable as a context manager."""

    def __init__(self, body: dict):
        super().__init__(json.dumps(body).encode())


def test_check_image_asks_gemini_for_the_differences_and_returns_them(monkeypatch):
    """The one Gemini check call, answered by a stand-in for urlopen, no network: both images and the expected
    pieces go to CHECK_MODEL in JSON mode with the key in the header only, and the differences come back."""
    sent = []

    def urlopen(request, timeout):
        sent.append(request)
        text = json.dumps({"differences": DIFFERENCES})
        return Answer({"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}]})

    monkeypatch.setattr(ai.urllib.request, "urlopen", urlopen)
    monkeypatch.setenv(ai.KEY_VARIABLE, "fake-key-not-real")
    assert ai.check_image(FIRST, RETRIED, "a dresser 1200 x 450 mm") == DIFFERENCES
    [request] = sent
    assert request.full_url == f"{ai.API}/{ai.CHECK_MODEL}:generateContent"
    assert request.get_header("X-goog-api-key") == "fake-key-not-real"
    body = json.loads(request.data)
    assert "fake-key-not-real" not in json.dumps(body)
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["generationConfig"]["responseJsonSchema"] == ai.DIFFERENCES_SCHEMA
    parts = body["contents"][0]["parts"]
    images_sent = [p["inlineData"]["data"] for p in parts if "inlineData" in p]
    assert images_sent == [base64.b64encode(FIRST).decode(), base64.b64encode(RETRIED).decode()]
    assert any("a dresser 1200 x 450 mm" in p.get("text", "") for p in parts)


@pytest.mark.parametrize(
    "answer",
    [
        {"candidates": [{"content": {"parts": [{"text": "{}"}]}, "finishReason": "MAX_TOKENS"}]},
        {"candidates": [{"content": {"parts": [{"text": "not json"}]}, "finishReason": "STOP"}]},
        {"promptFeedback": {"blockReason": "OTHER"}},
    ],
)
def test_check_image_refuses_an_answer_without_differences(answer, monkeypatch):
    monkeypatch.setattr(ai.urllib.request, "urlopen", lambda request, timeout: Answer(answer))
    monkeypatch.setenv(ai.KEY_VARIABLE, "fake-key-not-real")
    with pytest.raises(ai.PlanError, match="Gemini check"):
        ai.check_image(None, FIRST, "a dresser")


def timed_out() -> TimeoutError:
    return TimeoutError("The read operation timed out")


def reset() -> ai.urllib.error.URLError:
    return ai.urllib.error.URLError(ConnectionResetError("connection reset by peer"))


@pytest.mark.parametrize("failure", [timed_out, reset])
def test_check_image_tries_again_once_after_a_timeout_or_connection_error(failure, monkeypatch):
    """A slow or dropped check (R2, 2026-12-30: one timed out and failed the owner's run) gets its own longer
    timeout and is sent again once; a second failure stops naming it."""
    timeouts = []
    answer = {"candidates": [{"content": {"parts": [{"text": '{"differences": []}'}]}, "finishReason": "STOP"}]}

    def urlopen(request, timeout):
        timeouts.append(timeout)
        if len(timeouts) == 1:
            raise failure()
        return Answer(answer)

    monkeypatch.setattr(ai.urllib.request, "urlopen", urlopen)
    monkeypatch.setenv(ai.KEY_VARIABLE, "fake-key-not-real")
    assert ai.check_image(None, FIRST, "a dresser") == []
    assert timeouts == [ai.CHECK_TIMEOUT_SECONDS] * 2 and ai.CHECK_TIMEOUT_SECONDS > ai.TIMEOUT_SECONDS

    def never(request, timeout):
        timeouts.append(timeout)
        raise failure()

    timeouts.clear()
    monkeypatch.setattr(ai.urllib.request, "urlopen", never)
    with pytest.raises(ai.PlanError, match="Gemini check: .*after 2 tries"):
        ai.check_image(None, FIRST, "a dresser")
    assert len(timeouts) == 2


def test_request_image_tries_again_once_after_a_timeout(monkeypatch):
    calls = []
    answer = {"candidates": [{"content": {"parts": [{"inlineData": {"data": base64.b64encode(FIRST).decode()}}]}}]}

    def urlopen(request, timeout):
        calls.append(timeout)
        if len(calls) == 1:
            raise timed_out()
        return Answer(answer)

    monkeypatch.setattr(ai.urllib.request, "urlopen", urlopen)
    monkeypatch.setenv(ai.KEY_VARIABLE, "fake-key-not-real")
    assert ai.request_image("a room") == FIRST
    assert calls == [ai.TIMEOUT_SECONDS] * 2
