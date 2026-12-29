"""render3d.scene, the Blender scene description of run-interior-layout's 3D views: the test seam
for how each piece is modelled, pure and run without Blender (#66)."""

import sys
from collections import Counter
from pathlib import Path

import pytest

# A script serving one skill stays in the skill (components.md), outside the pytest pythonpath.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentic/skills/civil/run-interior-layout/scripts"))
import layout
import render3d

# The parts each catalogue piece must hold, by part name and count: its type, not a plain box.
PARTS = {
    "double bed": {"base": 1, "mattress": 1, "duvet": 1, "headboard": 1, "pillow": 2},
    "side table": {"top": 1, "leg": 4},
    "wardrobe": {"body": 1, "door": 2, "handle": 2},
    "dresser": {"body": 1, "drawer": 3, "handle": 3},
    "three-seat sofa": {"seat": 3, "back": 1, "arm": 2},
    "coffee table": {"top": 1, "leg": 4},
    "armchair": {"seat": 1, "back": 1, "arm": 2},
    "tv unit": {"body": 1, "screen": 1},
    "dining set": {"top": 1, "leg": 4, "chair seat": 4, "chair back": 4},
    "sideboard": {"body": 1, "door": 3, "handle": 3},
    "desk": {"top": 1, "leg": 4},
    "bookshelf": {"side": 2, "shelf": 5},
}
BACKS = {"double bed": "headboard", "three-seat sofa": "back", "armchair": "back"}  # the part against the wall
ROOM = [0, 0, 20000, 20000]


def floor() -> dict:
    x0, y0, x1, y1 = ROOM
    walls = [[x0, y0, x1, y0], [x1, y0, x1, y1], [x1, y1, x0, y1], [x0, y1, x0, y0]]
    return {"rooms": [{"name": "HALL", "outline": ROOM}], "walls": walls, "windows": [], "doors": [], "fixtures": []}


def pieces(against: str | None) -> list[dict]:
    """Each catalogue piece in its own 3 m square of the room, standing against the side against."""
    items = []
    for k, (name, spec) in enumerate(layout.CATALOGUE["pieces"].items()):
        width, depth = spec["size"]
        w, d = (width, depth) if against in ("N", "S", None) else (depth, width)
        x, y = 1000 + 3000 * (k % 6), 1000 + 3000 * (k // 6)
        items.append(
            {
                "name": name,
                "kind": spec["kind"],
                "size": [width, depth],
                "box": [x, y, x + w, y + d],
                "against": against,
            }
        )
    return items


@pytest.mark.parametrize("against", ["N", "E", "S", "W"])
def test_scene_models_each_piece_by_its_type(against):
    """Every catalogue piece becomes its typed parts, all inside its plan box in the plan's own
    coordinates, standing on the floor, with its back part against the wall it stands against."""
    assert set(PARTS) == set(layout.CATALOGUE["pieces"])
    items = pieces(against)
    scene = render3d.scene(floor(), items, ROOM, ["HALL"], {"furniture": "#c9a77c", "accent": "#b08d57"})
    assert [piece["name"] for piece in scene["pieces"]] == [item["name"] for item in items]
    for piece, item in zip(scene["pieces"], items):
        names = Counter(part["part"] for part in piece["parts"])
        assert {name: names[name] for name in PARTS[item["name"]]} == PARTS[item["name"]], item["name"]
        x0, y0, x1, y1 = item["box"]
        for part in piece["parts"]:
            px0, py0, px1, py1 = part["box"]
            z0, z1 = part["z"]
            assert x0 <= px0 < px1 <= x1 and y0 <= py0 < py1 <= y1 and 0 <= z0 < z1, (item["name"], part)
        assert min(part["z"][0] for part in piece["parts"]) == 0, item["name"]  # it stands on the floor
        if back := BACKS.get(item["name"]):
            [part] = [p for p in piece["parts"] if p["part"] == back]
            edge = {"N": (3, y1), "S": (1, y0), "E": (2, x1), "W": (0, x0)}[against]
            assert part["box"][edge[0]] == edge[1], (item["name"], part)


def test_scene_turns_a_free_armchair_to_face_its_coffee_table():
    table = {
        "name": "coffee table",
        "kind": "coffee table",
        "size": [1100, 550],
        "box": [5000, 5000, 6100, 5550],
        "against": None,
    }
    chair = {
        "name": "armchair",
        "kind": "seating",
        "size": [800, 800],
        "box": [6550, 4875, 7350, 5675],
        "against": None,
    }
    scene = render3d.scene(floor(), [table, chair], ROOM, ["HALL"], {"furniture": "#c9a77c", "accent": "#b08d57"})
    [back] = [p for p in scene["pieces"][1]["parts"] if p["part"] == "back"]
    assert back["box"][2] == 7350  # its back on the side away from the table
