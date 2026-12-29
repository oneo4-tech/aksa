"""Tests for plan-shorts' fit.py, through main(argv, root) against a workspace and demo clone in a tmp root."""

import json
import sys
from pathlib import Path

import pytest
from test_youtube_channel import CONFIG, workspace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentic/skills/content/plan-shorts/scripts"))
import fit

FOLDER = "42-mocked-tests"


@pytest.fixture
def demo(tmp_path):
    """The long-form #42's demo record and its demo folder in the clone, as build-video-demo leaves them."""
    video = workspace(tmp_path) / "videos" / "42"
    video.mkdir(parents=True)
    (video / "demo.json").write_text(json.dumps({"folder": FOLDER, "link": "https://github.com/o/r/tree/main/x"}))
    folder = tmp_path / ".projects" / "content" / CONFIG["demos"]["path"] / FOLDER
    (folder / "demo").mkdir(parents=True)
    return folder


def write(folder, name, width):
    (folder / name).parent.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text("def f():\n" + "x" * width + "\n")


def run(root, capsys, *names):
    code = fit.main(["example", "42", *names], root=root)
    out = capsys.readouterr()
    return code, out.out, out.err


def test_files_at_most_fit_chars_wide_fit(demo, tmp_path, capsys):
    write(demo, "demo/a.py", fit.FIT_CHARS)
    write(demo, "tests/test_a.py", 10)
    code, out, err = run(tmp_path, capsys, "demo/a.py", "tests/test_a.py")
    assert (code, err) == (0, "")
    assert f"fits: demo/a.py ({fit.FIT_CHARS} wide)" in out


def test_a_missing_or_wide_file_is_refused_naming_each_with_the_fix(demo, tmp_path, capsys):
    write(demo, "demo/a.py", fit.FIT_CHARS + 1)
    write(demo, "demo/b.py", 5)
    code, _, err = run(tmp_path, capsys, "demo/a.py", "demo/b.py", "demo/gone.py")
    assert code == 3
    assert f"refused: demo/a.py: {fit.FIT_CHARS + 1} wide, over {fit.FIT_CHARS}" in err
    assert f"refused: demo/gone.py: not in the demo folder {FOLDER}" in err
    assert "demo/b.py" not in err
    assert "compact demo folder" in err and "line range" in err


def test_a_tab_counts_as_four_columns(demo, tmp_path, capsys):
    (demo / "demo/a.py").write_text("\t" + "x" * (fit.FIT_CHARS - 3) + "\n")
    code, _, err = run(tmp_path, capsys, "demo/a.py")
    assert code == 3
    assert f"demo/a.py: {fit.FIT_CHARS + 1} wide" in err


def test_a_long_form_without_its_demo_record_is_refused(tmp_path, capsys):
    (workspace(tmp_path) / "videos" / "42").mkdir(parents=True)
    code, _, err = run(tmp_path, capsys, "demo/a.py")
    assert code == 3
    assert "demo.json: missing; build-video-demo writes it" in err


def test_an_unknown_channel_is_bad_input(tmp_path, capsys):
    assert fit.main(["nochannel", "42", "demo/a.py"], root=tmp_path) == 2


def test_fit_chars_is_the_widest_line_that_rendered_on_9_16():
    # #112 AC3: a 60-wide demo line rendered with a mark on 9:16 (#103 tests/test_ai.py).
    assert fit.FIT_CHARS == 60


def test_a_file_that_is_not_utf8_text_is_refused_naming_it(demo, tmp_path, capsys):
    (demo / "demo/logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe")
    write(demo, "demo/a.py", 5)
    code, out, err = run(tmp_path, capsys, "demo/logo.png", "demo/a.py")
    assert code == 3
    assert "refused: demo/logo.png: not UTF-8 text" in err
    assert "fits: demo/a.py" in out
