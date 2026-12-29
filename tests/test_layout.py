"""run-interior-layout's layout check, layout.check, the seam for AC7 (#66)."""

import sys
from pathlib import Path

import pytest

# A script serving one skill stays in the skill (components.md), outside the pytest pythonpath.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentic/skills/civil/run-interior-layout/scripts"))
import layout

# A 5000 x 3500 mm bedroom: a door at the bottom swinging in, a window in the top wall at the
# left, a basin in the top right corner.
OUTLINE = [0, 0, 5000, 3500]
ROOM = {
    "name": "BEDROOM 1",
    "outline": OUTLINE,
    "walls": [[0, 0, 5000, 0], [5000, 0, 5000, 3500], [5000, 3500, 0, 3500], [0, 3500, 0, 0]],
    "windows": [[500, 3600, 1300, 3600]],
    "doors": [{"centre": [2500, 0], "radius": 900, "angles": [0, 90]}],
    "fixtures": [[4500, 3000, 5000, 3500]],
}


def item(name: str, kind: str, box: list[float], against: str | None) -> dict:
    return {"name": name, "kind": kind, "box": box, "against": against}


BED = item("double bed", "bed", [1500, 1500, 3000, 3500], "N")
WARDROBE = item("wardrobe", "storage", [4400, 1000, 5000, 2200], "E")


def test_check_passes_a_layout_that_keeps_every_rule():
    assert layout.check(ROOM, [BED, WARDROBE]) == []


@pytest.mark.parametrize(
    ("room", "extra", "broken"),
    [
        ({}, item("armchair", "seating", [-300, 1000, 500, 1800], "W"), ("armchair", "inside room")),
        (
            {"walls": ROOM["walls"] + [[800, 0, 800, 600]]},
            item("dresser", "storage", [300, 0, 1300, 450], "S"),
            ("dresser", "overlaps a wall"),
        ),
        ({}, item("armchair", "seating", [3800, 1500, 4600, 2300], None), ("armchair", "overlaps furniture")),
        ({}, item("dresser", "storage", [2600, 0, 3600, 450], "S"), ("dresser", "door swing")),
        ({}, item("bookshelf", "storage", [600, 3150, 1500, 3500], "N"), ("bookshelf", "window sill zone")),
        ({}, item("armchair", "seating", [700, 2000, 1500, 2800], None), ("double bed", "600 mm beside bed")),
        ({}, item("bookshelf", "storage", [3250, 950, 3600, 2650], None), ("wardrobe", "900 mm walkway")),
        (
            {"name": "KITCHEN"},
            item("armchair", "seating", [500, 500, 1300, 1300], None),
            ("armchair", "kitchen work triangle"),
        ),
        ({}, item("armchair", "seating", [4200, 2700, 5000, 3500], None), ("armchair", "fixed fixture")),
    ],
    ids=["inside", "wall", "furniture", "door", "window", "bed-side", "walkway", "kitchen", "fixture"],
)
def test_check_reports_each_rule(room, extra, broken):
    violations = layout.check(ROOM | room, [BED, WARDROBE, extra])
    assert broken in [(v.item, v.rule) for v in violations]
    assert all(v.item and v.rule for v in violations)


def test_check_starts_the_walkway_from_the_largest_free_area_when_no_door_reaches_the_room():
    # The floor's only door is in another room, 15 m away: this room's own door is not drawn.
    room = {"name": "BEDROOM", "outline": OUTLINE, "walls": [], "windows": [], "fixtures": []}
    room["doors"] = [{"centre": [20000, 0], "radius": 900, "angles": [0, 90]}]
    assert layout.check(room, [item("double bed", "bed", [1750, 1500, 3250, 3500], "N")]) == []
