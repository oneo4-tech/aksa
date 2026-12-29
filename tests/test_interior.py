"""run-interior-layout's command line, interior.py, the test seam for every step (#66)."""

import itertools
import json
import sys
from pathlib import Path

import ezdxf
import pytest
from interior_plans import DIMENSIONS, DOORS, INCH, ROOMS, pdf_x, two_bedroom_dwg, two_bedroom_dxf, two_bedroom_pdf

# A script serving one skill stays in the skill (components.md), outside the pytest pythonpath.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentic/skills/civil/run-interior-layout/scripts"))
import interior
import layout


@pytest.mark.parametrize("step", ["mood", "portfolio"])
def test_a_step_not_built_yet_fails_clearly(step, capsys):
    assert interior.main([step, "flat"]) == 1
    assert f"{step}: not built yet" in capsys.readouterr().err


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


def test_read_stops_and_lists_rooms_it_cannot_close(tmp_path, capsys):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf", open_room="BEDROOM 2")
    assert read(tmp_path) == 3
    err = capsys.readouterr().err
    assert "BEDROOM 2" in err and "--room" in err
    assert not any(name in err for name in ROOMS if name != "BEDROOM 2")
    assert not (tmp_path / ".projects/civil/flat/work/plan.json").exists()


def test_read_takes_the_outline_the_owner_marks(tmp_path):
    two_bedroom_dxf(project(tmp_path) / "input/plan.dxf", open_room="BEDROOM 2")
    outline = ",".join(f"{v:.0f}" for v in ROOMS["BEDROOM 2"].outline)
    assert read(tmp_path, "--room", f"BEDROOM 2={outline}") == 0
    marked = rooms(tmp_path)["BEDROOM 2"]
    assert marked["status"] == "marked"
    assert marked["outline"] == pytest.approx(ROOMS["BEDROOM 2"].outline, abs=1)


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
