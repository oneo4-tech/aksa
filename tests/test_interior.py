"""run-interior-layout's command line, interior.py, the test seam for every step (#66)."""

import sys
from pathlib import Path

import ezdxf
import pytest
from interior_plans import ROOMS, two_bedroom_dxf

# A script serving one skill stays in the skill (components.md), outside the pytest pythonpath.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentic/skills/civil/run-interior-layout/scripts"))
import interior


@pytest.mark.parametrize("step", ["read", "furnish", "mood", "portfolio"])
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
