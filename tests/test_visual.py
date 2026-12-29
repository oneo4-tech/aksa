"""Tests for the make-track-video skill's scripts/visual.py, through main(argv, root) with a tmp music workspace,
a fake Gemini image call, and a fake ffmpeg."""

import base64
import json
import math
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


def kick_track(bpm=122, beats=8, rate=22050):
    """A kick-only signal: a decaying 120 to 45 Hz sine sweep on each beat; its samples and beat times."""
    step, length = 60 / bpm, 0.25
    times = [k * step for k in range(beats)]
    samples = [0.0] * round((times[-1] + step) * rate)
    for at in times:
        phase, start = 0.0, round(at * rate)
        for i in range(round(length * rate)):
            t = i / rate
            phase += 2 * math.pi * (45 + 75 * math.exp(-t / 0.03)) / rate
            samples[start + i] = 0.9 * math.sin(phase) * math.exp(-t / 0.06)
    return samples, rate, times


def test_a_122_bpm_kick_peaks_in_the_low_band_on_each_beat_frame():
    samples, rate, times = kick_track()
    fps = 30
    frames = visual.bands(samples, rate, fps)
    assert len(frames) == math.ceil(len(samples) * fps / rate)
    assert all(0 <= value <= 1 for frame in frames for value in frame)
    low = [frame[0] for frame in frames]
    for at, after in zip(times, times[1:] + [len(samples) / rate], strict=True):
        beat, nxt = math.floor(at * fps), math.floor(after * fps)
        between = low[beat:nxt]
        peak = beat + between.index(max(between))
        # The kick starts inside its beat frame; the frame holding most of its attack is that one or the next.
        assert peak - beat <= 1, (at, peak, beat)
        assert low[peak] >= 0.8
        assert low[nxt - 1] < 0.2  # quiet again before the next beat


def test_silence_gives_zero_bands():
    assert visual.bands([0.0] * 2205, 22050, 30) == [[0.0, 0.0, 0.0]] * 3


def video(root, capsys, *flags, title="Night Drive", version="v1"):
    """visual.py video with ffmpeg and Chrome faked: one second of silence, and a film call that writes a file."""
    filmed = []

    def film(html, frames, wav, out):
        filmed.append((html, frames, wav))
        out.write_bytes(b"mp4")

    argv = ["video", "example", str(TRACK), "--version", version, "--title", title, *flags]
    code = visual.main(argv, root=root, decode=lambda wav: [0.0] * visual.RATE, film=film)
    out, err = capsys.readouterr()
    return code, out, err, filmed


@pytest.fixture
def rendered(track, monkeypatch):
    """The track with a version and a background to show, and the font faked (CI has none)."""
    monkeypatch.setattr(visual.render, "read_fonts", lambda: {visual.FONT: b"font"})
    (track / "versions").mkdir()
    (track / "versions" / "v1.wav").write_bytes(b"wav")
    (track / "art").mkdir()
    (track / "art" / "background.png").write_bytes(png_of(1920, 1080))
    return track


def test_video_fills_the_visualizer_with_the_title_channel_palette_and_bands(tmp_path, rendered, capsys):
    code, out, err, [(html, frames, wav)] = video(tmp_path, capsys)
    assert code == 0, err
    assert frames == visual.FPS and wav == rendered / "versions" / "v1.wav"
    assert "Night Drive" in html and MUSIC["name"] in html and MUSIC["palette"]["suffix"] in html
    assert "/*{{" not in html
    assert json.loads((rendered / "bands.json").read_text()) == {"version": "v1", "fps": 30, "frames": [[0, 0, 0]] * 30}
    assert (rendered / "render" / "final.mp4").read_bytes() == b"mp4"
    report = json.loads(out)
    assert report["file"] == f"videos/{TRACK}/render/final.mp4" and report["seconds"] == 1.0
    assert json.loads((rendered / "render" / "video.json").read_text())["title"] == "Night Drive"


def test_a_title_closing_the_script_element_stays_text(tmp_path, rendered, capsys):
    _, _, _, [(html, _, _)] = video(tmp_path, capsys, title="</script> & <b>")
    assert "</script> &" not in html


@pytest.mark.parametrize(
    ("version", "missing", "message"),
    [("1", None, "v<K>"), ("v2", None, "v2.wav"), ("v1", "art/background.png", "visual.py art")],
)
def test_video_without_its_version_or_background_is_bad_input(tmp_path, rendered, capsys, version, missing, message):
    if missing:
        (rendered / missing).unlink()
    code, _, err, filmed = video(tmp_path, capsys, version=version)
    assert code == 2 and message in err and filmed == []


@pytest.mark.parametrize("title", ["x" * 71, "Night Drive (Example Artist edit)", "A banger"])
def test_a_title_too_long_or_naming_a_blocked_name_or_banned_phrase_is_refused(tmp_path, rendered, capsys, title):
    code, _, err, filmed = video(tmp_path, capsys, title=title)
    assert code == 3 and "title" in err and filmed == []
    assert not (rendered / "render").exists()


def handover(root, capsys):
    code = visual.main(["handover", "example", str(TRACK)], root=root)
    out, err = capsys.readouterr()
    return code, out, err


@pytest.fixture
def filmed(tmp_path, rendered, capsys):
    """The track with its video rendered as "Night Drive" from v1."""
    assert video(tmp_path, capsys)[0] == 0
    return rendered


def test_handover_names_the_video_title_ai_note_master_and_disclosure_and_uploads_nothing(tmp_path, filmed, capsys):
    code, out, err = handover(tmp_path, capsys)
    assert code == 0, err
    text = (filmed / "handover.md").read_text()
    assert f"videos/{TRACK}/render/final.mp4" in text
    assert f"videos/{TRACK}/versions/v1.wav" in text and "C2PA" in text
    assert "\n## Title\n\nNight Drive\n" in text and len("Night Drive") <= MUSIC["title_max"]
    description = text.split("## Description\n", 1)[1].split("\n## ", 1)[0]
    assert "This music was generated with AI (Google Lyria 4)" in description
    assert "122 BPM" in description and "A minor" in description and "euphoric" in description
    assert all(trait in description for trait in MUSIC["style"]["traits"])
    assert "Altered or synthetic content" in text and "Yes" in text
    assert "not monetize" in text and "upload" in text.lower()
    report = json.loads(out)
    assert report["file"] == f"videos/{TRACK}/handover.md" and report["title"] == "Night Drive"
    assert report["video"] == f"videos/{TRACK}/render/final.mp4"
    assert report["master"] == f"videos/{TRACK}/versions/v1.wav"


def test_handover_without_a_rendered_video_names_visual_video(tmp_path, rendered, capsys):
    code, _, err = handover(tmp_path, capsys)
    assert code == 2 and "visual.py video" in err
    assert not (rendered / "handover.md").exists()


def test_handover_without_the_master_wav_is_bad_input(tmp_path, filmed, capsys):
    (filmed / "versions" / "v1.wav").unlink()
    code, _, err = handover(tmp_path, capsys)
    assert code == 2 and "v1.wav" in err and not (filmed / "handover.md").exists()


@pytest.mark.parametrize(
    ("trait", "name"), [("pads like Example Artist", "Example Artist"), ("a banger drop", "banger")]
)
def test_handover_refuses_a_blocked_name_or_banned_phrase_in_its_text(tmp_path, filmed, capsys, trait, name):
    written = yaml.safe_load((filmed / "brief.yaml").read_text())
    written["traits"].append(trait)
    (filmed / "brief.yaml").write_text(yaml.safe_dump(written))
    code, _, err = handover(tmp_path, capsys)
    assert code == 3 and name in err and not (filmed / "handover.md").exists()


def test_handover_refuses_a_title_now_over_title_max(tmp_path, filmed, capsys):
    record = json.loads((filmed / "render" / "video.json").read_text())
    (filmed / "render" / "video.json").write_text(json.dumps(record | {"title": "x" * 71}))
    code, _, err = handover(tmp_path, capsys)
    assert code == 3 and "title_max" in err and not (filmed / "handover.md").exists()
