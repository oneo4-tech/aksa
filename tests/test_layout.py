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


def test_check_lets_a_piece_lower_than_the_sill_stand_under_a_window():
    """The window sill zone keeps tall pieces away from a window; a dresser below the sill may stand under it."""
    assert layout.check(ROOM, [WARDROBE, item("dresser", "storage", [500, 3050, 1500, 3500], "N")]) == []


def test_check_starts_the_walkway_at_a_door_that_swings_out_of_the_room():
    """A door in the room's 230 mm east wall swings into the next room; the walkway starts just inside it."""
    room = {"name": "FAMILY ROOM", "outline": [0, 0, 4572, 3962], "walls": [], "windows": [], "fixtures": []}
    room["doors"] = [{"centre": [4852, 1000], "radius": 811, "angles": [0, 90]}]
    assert layout.check(room, [item("three-seat sofa", "seating", [0, 981, 850, 2981], "W")]) == []


def test_check_starts_no_walkway_at_a_door_behind_the_rooms_wall():
    """A door beyond the room's unbroken east wall, swinging into the next room, is no entry to this room:
    the dresser, cut off from the room's own door by the wardrobe, has no walkway."""
    walls = [[0, 0, 4000, 0], [4000, 0, 4000, 3000], [4000, 3000, 0, 3000], [0, 3000, 0, 2300], [0, 1500, 0, 0]]
    room = {"name": "BEDROOM", "outline": [0, 0, 4000, 3000], "walls": walls, "windows": [], "fixtures": []}
    own = {"centre": [-230, 1500], "radius": 800, "angles": [90, 180]}
    neighbour = {"centre": [4230, 1500], "radius": 800, "angles": [0, 90]}
    items = [
        item("wardrobe", "storage", [1800, 0, 2400, 3000], None),
        item("dresser", "storage", [3500, 1000, 4000, 1500], "E"),
    ]
    assert ("dresser", "900 mm walkway") in [
        (v.item, v.rule) for v in layout.check(room | {"doors": [own, neighbour]}, items)
    ]


def test_check_starts_the_walkway_from_the_largest_free_area_when_the_only_door_is_behind_a_wall():
    """The room is entered through an opening with no door drawn; the only door near it stands beyond its
    unbroken east wall, so the walkway starts from the largest free area, as with no door at all."""
    walls = [[0, 0, 4572, 0], [4572, 0, 4572, 3962], [0, 3962, 0, 0]]
    room = {"name": "FAMILY ROOM", "outline": [0, 0, 4572, 3962], "walls": walls, "windows": [], "fixtures": []}
    room["doors"] = [{"centre": [4852, 2134], "radius": 811, "angles": [0, 90]}]
    assert layout.check(room, [item("three-seat sofa", "seating", [0, 981, 850, 2981], "W")]) == []


def test_check_keeps_a_door_its_furniture_blocks_as_the_rooms_entry():
    """A piece across the room just inside its door leaves no walkway from it: the wardrobe beyond has none,
    and the walkway does not fall back to the largest free area."""
    bar = item("sideboard", "storage", [0, 600, 5000, 1000], None)
    assert ("wardrobe", "900 mm walkway") in [(v.item, v.rule) for v in layout.check(ROOM, [WARDROBE, bar])]


def test_check_starts_the_walkway_from_the_largest_free_area_when_no_door_reaches_the_room():
    # The floor's only door is in another room, 15 m away: this room's own door is not drawn.
    room = {"name": "BEDROOM", "outline": OUTLINE, "walls": [], "windows": [], "fixtures": []}
    room["doors"] = [{"centre": [20000, 0], "radius": 900, "angles": [0, 90]}]
    assert layout.check(room, [item("double bed", "bed", [1750, 1500, 3250, 3500], "N")]) == []


# A 4500 x 3600 mm living room: a door at the bottom left swinging in, the sofa against the top
# wall facing the tv unit on the bottom wall, centred on each other, a coffee table between them
# 425 mm from the sofa.
LIVING = {
    "name": "LIVING",
    "outline": [0, 0, 4500, 3600],
    "walls": [[0, 0, 4500, 0], [4500, 0, 4500, 3600], [4500, 3600, 0, 3600], [0, 3600, 0, 0]],
    "windows": [],
    "doors": [{"centre": [300, 0], "radius": 900, "angles": [0, 90]}],
    "fixtures": [],
}
SOFA = item("three-seat sofa", "seating", [1250, 2750, 3250, 3600], "N")
TV = item("tv unit", "storage", [1450, 0, 3050, 400], "S")


@pytest.mark.parametrize(
    ("kind", "broken"),
    [("coffee table", []), ("table", [("three-seat sofa", "900 mm walkway")])],
    ids=["coffee-table-exempt", "other-table-still-checked"],
)
def test_check_exempts_only_a_coffee_table_from_the_walkway(kind, broken):
    table = item("coffee table", kind, [1450, 1775, 3050, 2325], None)  # as wide as the tv unit
    assert [(v.item, v.rule) for v in layout.check(LIVING, [SOFA, TV, table])] == broken


@pytest.mark.parametrize("y1", [2550, 2050], ids=["too-close", "too-far"])
def test_check_keeps_a_coffee_table_400_to_450_mm_from_its_seating(y1):
    table = item("coffee table", "coffee table", [1700, y1 - 550, 2800, y1], None)
    assert [(v.item, v.rule) for v in layout.check(LIVING, [SOFA, TV, table])] == [
        ("coffee table", "400-450 mm from seating")
    ]


def test_check_lets_side_tables_stand_beside_a_bed_at_its_head():
    tables = [
        item("side table", "side table", box, "N") for box in ([1050, 3100, 1500, 3500], [3000, 3100, 3450, 3500])
    ]
    assert layout.check(ROOM | {"windows": []}, [BED, WARDROBE, *tables]) == []


def shallow(depth: float) -> dict:
    """The living room, cut to depth mm."""
    walls = [[0, 0, 4500, 0], [4500, 0, 4500, depth], [4500, depth, 0, depth], [0, depth, 0, 0]]
    return LIVING | {"outline": [0, 0, 4500, depth], "walls": walls}


def test_check_keeps_a_walkway_past_a_coffee_table_to_the_tv_unit():
    # 2300 mm deep: the table, 425 mm from the sofa, leaves 75 mm before the tv unit.
    sofa = item("three-seat sofa", "seating", [1250, 1450, 3250, 2300], "N")
    table = item("coffee table", "coffee table", [1700, 475, 2800, 1025], None)
    assert ("tv unit", "900 mm walkway") in [(v.item, v.rule) for v in layout.check(shallow(2300), [sofa, TV, table])]


@pytest.mark.parametrize(("depth", "grouped"), [(2300, False), (3600, True)], ids=["too-shallow", "deep-enough"])
def test_arrangements_face_the_sofa_to_the_tv_unit_only_with_a_walkway_to_it(depth, grouped):
    found, _ = layout.arrangements(shallow(depth), "living")
    assert bool(found) == grouped
    for arrangement in found:
        pieces = {i["name"]: i for i in arrangement["items"]}
        assert layout.OPPOSITE[pieces["three-seat sofa"]["against"]] == pieces["tv unit"]["against"]
        assert layout.gap(pieces["coffee table"]["box"], pieces["tv unit"]["box"]) >= layout.WALKWAY


def test_arrangements_name_the_piece_and_rule_when_the_anchor_fits_but_its_group_does_not():
    # 2300 mm deep: the sofa fits on its own, but no tv unit keeps its walkway past the coffee table.
    found, closest = layout.arrangements(shallow(2300), "living")
    assert found == []
    assert closest and all(v.item in ("tv unit", "coffee table") and v.rule for v in closest)
