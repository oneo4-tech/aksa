"""Tests for the make-track-video skill's scripts/visual.py, through main(argv, root) with a tmp music workspace,
a fake Gemini image call, and a fake ffmpeg."""

import base64
import json
import sys
from pathlib import Path

import pytest
import yaml
from test_branding import png_of
from test_track import TRACK, brief, folder
from test_youtube_channel import MUSIC, edited

# A script serving one skill stays in the skill (components.md), outside the pytest pythonpath.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentic/skills/content/make-track-video/scripts"))
import visual

KEY = "test-key-never-printed"


class Gemini:
    """Records each request and answers with one PNG image, or with the given response, or raises an API error."""

    def __init__(self, error=None, response=None):
        self.bodies, self.error, self.response = [], error, response

    def __call__(self, body, key):
        self.bodies.append((body, key))
        if self.error:
            raise visual.thumbnail.ApiError(self.error)
        if self.response is not None:
            return self.response
        data = base64.b64encode(png_of(1376, 768)).decode()
        return {"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "image/png", "data": data}}]}}]}


class Png:
    """Stands in for ffmpeg: records each image and answers with a PNG of the given size."""

    def __init__(self, size=visual.SIZE):
        self.size, self.inputs = size, []

    def __call__(self, image):
        self.inputs.append(image)
        return png_of(*self.size)


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv(visual.KEY_VARIABLE, KEY)


@pytest.fixture
def track(tmp_path):
    """A music workspace with track TRACK's brief written; its folder."""
    path = folder(tmp_path)
    assert brief(tmp_path) == 0
    return path


def art(root, capsys, *flags, gemini=None, png=None):
    code = visual.main(["art", "example", str(TRACK), *flags], root=root, post=gemini or Gemini(), to_png=png or Png())
    out, err = capsys.readouterr()
    return code, out, err


def test_art_without_approve_names_its_cost_and_is_refused_before_any_request(tmp_path, track, capsys, key):
    gemini = Gemini()
    code, _, err = art(tmp_path, capsys, gemini=gemini)
    assert code == 3
    assert "0.07" in err and "--approve" in err
    assert gemini.bodies == [] and not (track / "art").exists()


def test_art_with_approve_writes_a_1920x1080_background_and_its_cost(tmp_path, track, capsys, key):
    gemini, png = Gemini(), Png()
    code, out, err = art(tmp_path, capsys, "--approve", gemini=gemini, png=png)
    assert code == 0, err
    [(body, sent_key)] = gemini.bodies
    assert sent_key == KEY and KEY not in out + err
    assert body["generationConfig"]["imageConfig"]["aspectRatio"] == "16:9"
    assert png.inputs == [png_of(1376, 768)]
    written = (track / "art" / "background.png").read_bytes()
    assert written == png_of(1920, 1080)
    record = json.loads((track / "art.json").read_text())
    assert record["prompt"] == body["contents"][0]["parts"][0]["text"]
    assert record["model"] == visual.thumbnail.MODEL and record["cost_usd"] == 0.07
    assert record["file"] == "art/background.png" and record["time"]
    report = json.loads(out)
    assert report["image"] == "generated" and report["cost_usd"] == 0.07
    assert report["file"] == f"videos/{TRACK}/art/background.png"
    assert (report["width"], report["height"]) == (1920, 1080)


def test_the_prompt_holds_the_brief_mood_and_palette_in_words_and_asks_for_abstract_art_without_text(
    tmp_path, track, capsys, key
):
    gemini = Gemini()
    art(tmp_path, capsys, "--approve", gemini=gemini)
    text = gemini.bodies[0][0]["contents"][0]["parts"][0]["text"]
    assert "euphoric" in text and "A minor" in text and MUSIC["style"]["traits"][0] in text
    assert "#" not in text  # a hex code in a prompt risks being drawn as text
    assert visual.thumbnail.field_words((MUSIC["palette"]["syntax"], MUSIC["palette"]["suffix"])) in text
    assert all(word in text for word in ("Abstract", "no text", "no people", "no logos"))


def test_a_second_run_reuses_the_cached_background_without_a_request(tmp_path, track, capsys, key):
    art(tmp_path, capsys, "--approve")
    record = (track / "art.json").read_text()
    for flags in ([], ["--approve"]):
        gemini = Gemini()
        code, out, _ = art(tmp_path, capsys, *flags, gemini=gemini)
        assert code == 0 and gemini.bodies == []
        report = json.loads(out)
        assert report["image"] == "cached" and report["cost_usd"] == 0
    assert (track / "art.json").read_text() == record


def test_a_changed_brief_needs_a_new_approve(tmp_path, track, capsys, key):
    art(tmp_path, capsys, "--approve")
    assert brief(tmp_path, mood="melancholic") == 0
    gemini = Gemini()
    assert art(tmp_path, capsys, gemini=gemini)[0] == 3 and gemini.bodies == []
    assert art(tmp_path, capsys, "--approve", gemini=gemini)[0] == 0 and len(gemini.bodies) == 1
    assert "melancholic" in json.loads((track / "art.json").read_text())["prompt"]


def test_a_blocked_name_in_the_prompt_is_refused_before_any_request(tmp_path, track, capsys, key):
    written = yaml.safe_load((track / "brief.yaml").read_text())
    written["traits"].append("pads like EXAMPLE ARTIST")
    (track / "brief.yaml").write_text(yaml.safe_dump(written))
    gemini = Gemini()
    code, _, err = art(tmp_path, capsys, "--approve", gemini=gemini)
    assert code == 3 and "Example Artist" in err and gemini.bodies == []


def test_art_without_the_key_stops_before_any_request(tmp_path, track, capsys, monkeypatch):
    monkeypatch.delenv(visual.KEY_VARIABLE, raising=False)
    gemini = Gemini()
    code, _, err = art(tmp_path, capsys, "--approve", gemini=gemini)
    assert code == 1 and visual.KEY_VARIABLE in err and gemini.bodies == []


@pytest.mark.parametrize(
    "gemini",
    [
        Gemini(error="HTTP 429: quota exceeded"),
        Gemini(response={"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}}),
        Gemini(response={"candidates": [{"finishReason": "IMAGE_SAFETY", "content": {"parts": []}}]}),
    ],
)
def test_a_quota_or_blocked_answer_exits_blocked_naming_the_rerun_and_writes_nothing(
    tmp_path, track, capsys, key, gemini
):
    code, _, err = art(tmp_path, capsys, "--approve", gemini=gemini)
    assert code == 4
    assert f"art example {TRACK} --approve" in err
    assert not (track / "art").exists() and not (track / "art.json").exists()


def test_a_conversion_of_the_wrong_size_writes_nothing(tmp_path, track, capsys, key):
    code, _, err = art(tmp_path, capsys, "--approve", png=Png(size=(1920, 1088)))
    assert code == 1 and "1920x1080" in err
    assert not (track / "art.json").exists()


def test_art_without_a_brief_is_bad_input(tmp_path, capsys, key):
    folder(tmp_path)
    code, _, err = art(tmp_path, capsys, "--approve")
    assert code == 2 and "brief.yaml" in err


def test_art_on_a_video_channel_is_bad_input(tmp_path, capsys, key):
    folder(tmp_path, config=edited(MUSIC, "kind", "video"))
    assert art(tmp_path, capsys, "--approve")[0] == 2
