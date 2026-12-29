"""Tests for the compose-track skill's scripts/track.py, through main(argv, root) with a tmp music workspace."""

import sys
from pathlib import Path

import pytest
import yaml
from test_youtube_channel import MUSIC, edited, music_workspace, workspace

# A script serving one skill stays in the skill (components.md), outside the pytest pythonpath.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentic/skills/content/compose-track/scripts"))
import track

TRACK = 7
CHOICES = {"bpm": "122", "key": "A minor", "mood": "euphoric", "arc": "slow burn", "lead": "arpeggio"}


def folder(root, config=MUSIC):
    path = music_workspace(root, config=config) / "videos" / str(TRACK)
    path.mkdir(parents=True)
    return path


def brief(root, *extra, **choices):
    flags = [arg for name, value in (CHOICES | choices).items() for arg in (f"--{name}", value)]
    return track.main(["brief", "example", str(TRACK), *flags, *extra], root=root)


def test_brief_writes_the_choices_traits_and_an_arrangement_within_the_minutes_range(tmp_path):
    path = folder(tmp_path)
    assert brief(tmp_path) == 0
    written = yaml.safe_load((path / "brief.yaml").read_text())
    assert written["choices"] == {
        "bpm": 122,
        "key": "A minor",
        "mood": "euphoric",
        "arc": "slow burn",
        "lead": "arpeggio",
        "vocal": False,
    }
    assert written["traits"] == MUSIC["style"]["traits"]
    sections = written["arrangement"]
    assert {s["bars"] for s in sections} <= {16, 32}
    assert {"intro", "breakdown", "drop", "outro"} <= {s["section"] for s in sections}
    bars = sum(s["bars"] for s in sections)
    assert written["bars"] == bars
    assert written["seconds"] == pytest.approx(bars * 4 * 60 / 122, abs=0.1)
    assert 3 * 60 <= written["seconds"] <= 5 * 60
    # Sections play end to end from 0.
    starts = [s["start"] for s in sections]
    assert starts[0] == 0
    assert starts == sorted(starts) and sections[-1]["start"] < written["seconds"]


def test_brief_records_a_vocal_choice(tmp_path):
    path = folder(tmp_path)
    assert brief(tmp_path, "--vocal") == 0
    assert yaml.safe_load((path / "brief.yaml").read_text())["choices"]["vocal"] is True


@pytest.mark.parametrize("bpm", ["119", "125"])
def test_brief_refuses_a_bpm_outside_the_style_range(tmp_path, capsys, bpm):
    path = folder(tmp_path)
    assert brief(tmp_path, bpm=bpm) == 2
    assert "bpm" in capsys.readouterr().err and not (path / "brief.yaml").exists()


@pytest.mark.parametrize("choice", ["key", "mood", "arc", "lead"])
def test_brief_refuses_a_choice_outside_the_style(tmp_path, capsys, choice):
    path = folder(tmp_path)
    assert brief(tmp_path, **{choice: "not in the profile"}) == 2
    assert choice in capsys.readouterr().err and not (path / "brief.yaml").exists()


def test_brief_refuses_an_arrangement_shorter_than_the_minutes_range(tmp_path, capsys):
    path = folder(tmp_path, config=edited(MUSIC, "style.minutes", [5, 6]))
    assert brief(tmp_path) == 2
    assert "minutes" in capsys.readouterr().err and not (path / "brief.yaml").exists()


def test_brief_refuses_a_video_channel_or_a_track_not_filed(tmp_path, capsys):
    music_workspace(tmp_path)
    assert brief(tmp_path) == 2
    assert "content_issue.py new" in capsys.readouterr().err
    (workspace(tmp_path / "video") / "videos" / str(TRACK)).mkdir(parents=True)
    assert brief(tmp_path / "video") == 2
    assert "music" in capsys.readouterr().err
