"""Media test for the make-track-video skill's visual.py: the real ffmpeg fills 1920x1080 from a 16:9 Gemini image.
Marked media; it runs locally and is skipped in CI (#28)."""

import base64
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from test_visual import TRACK, key, track, visual  # noqa: F401 (key and track are fixtures)

ISSUE = "https://github.com/oneo4-tech/aksa/issues/28"
pytestmark = [
    pytest.mark.media,
    pytest.mark.skipif(os.environ.get("CI") == "true", reason=f"CI has no ffmpeg; run locally ({ISSUE})"),
]


def gemini_png(width, height):
    """A fake Gemini call answering with a real PNG of the given size, drawn by ffmpeg."""
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c=violet:s={width}x{height}", "-frames:v", "1"]
    data = subprocess.run([*command, "-f", "image2pipe", "-c:v", "png", "pipe:1"], capture_output=True, check=True)
    part = {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(data.stdout).decode()}}
    return lambda body, _: {"candidates": [{"content": {"parts": [part]}}]}


def test_ffmpeg_fills_exactly_1920x1080_from_a_16_9_image_of_another_size(tmp_path, track, capsys, key):  # noqa: F811
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed (README, Setup)")
    # Gemini's 16:9 image is 1376x768, a little wider than 1920x1080.
    code = visual.main(["art", "example", str(TRACK), "--approve"], root=tmp_path, post=gemini_png(1376, 768))
    report = json.loads(capsys.readouterr().out)
    assert code == 0 and (report["width"], report["height"]) == (1920, 1080)
    assert visual.png_size((track / "art" / "background.png").read_bytes()) == (1920, 1080)


def fixture_track(folder):
    """A 3-second 48 kHz stereo WAV, silent for 1.5 s, then a loud 122 BPM kick over noise, as versions/v1.wav, and a
    1920x1080 background."""
    (folder / "versions").mkdir()
    (folder / "art").mkdir()
    loud = "aevalsrc='0.8*sin(2*PI*55*t)*exp(-8*mod(t,0.4918))+0.2*(random(0)-0.5)':s=48000:d=1.5"
    ffmpeg(
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=1.5", "-f", "lavfi", "-i", loud,
        "-filter_complex", "[1]aformat=channel_layouts=stereo[b];[0][b]concat=n=2:v=0:a=1", "-c:a", "pcm_s16le",
        str(folder / "versions" / "v1.wav"),
    )  # fmt: skip
    ffmpeg("-f", "lavfi", "-i", "gradients=s=1920x1080:c0=0x0B0B14:c1=0x2A1B5C", "-frames:v", "1",
           str(folder / "art" / "background.png"))  # fmt: skip


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True, capture_output=True)


def probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height:format=duration", "-of", "json",
         str(path)],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    return json.loads(out)


def frame_at(path, seconds):
    command = ["ffmpeg", "-v", "error", "-ss", str(seconds), "-i", str(path), "-frames:v", "1", "-f", "rawvideo"]
    return subprocess.run([*command, "-pix_fmt", "rgb24", "pipe:1"], check=True, capture_output=True).stdout


def difference(a, b):
    """The mean absolute difference of two raw frames' bytes."""
    return sum(abs(x - y) for x, y in zip(a, b, strict=True)) / len(a)


@pytest.fixture
def chrome():
    """Skip, naming what is missing, unless ffmpeg, ffprobe, the fonts, and Chrome are here."""
    missing = [name for name in ["ffmpeg", "ffprobe"] if not shutil.which(name)]
    fonts = Path(os.environ.get(visual.render.FONTS_VARIABLE) or visual.render.FONTS_DIR)
    missing += [f"font {visual.FONT_FILE}"] if not (fonts / visual.FONT_FILE).is_file() else []
    if missing:
        pytest.skip(f"missing {', '.join(missing)} (README, Setup)")
    from playwright.sync_api import Error, sync_playwright

    with sync_playwright() as playwright:
        try:
            playwright.chromium.launch(channel="chrome").close()
        except Error:
            pytest.skip("Google Chrome is not installed (README, Setup)")


def test_video_is_a_1920x1080_mp4_of_the_track_length_with_audio_whose_loud_frames_differ_from_silent_ones(
    tmp_path,
    track,  # noqa: F811
    capsys,
    chrome,
):
    fixture_track(track)
    code = visual.main(["video", "example", str(TRACK), "--version", "v1", "--title", "Night Drive"], root=tmp_path)
    out, err = capsys.readouterr()
    assert code == 0, err
    final = track / "render" / "final.mp4"
    info = probe(final)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (1920, 1080)
    assert any(s["codec_type"] == "audio" for s in info["streams"])
    assert float(info["format"]["duration"]) == pytest.approx(3.0, abs=0.1)
    silent, loud = frame_at(final, 0.5), frame_at(final, 2.5)
    # Beyond encoding noise: the loud frame differs from a silent one far more than two silent frames do.
    assert difference(silent, loud) > 10 * max(difference(silent, frame_at(final, 1.0)), 0.01)
    assert len(json.loads((track / "bands.json").read_text())["frames"]) == 90
    report = json.loads(out)
    assert report["file"] == f"videos/{TRACK}/render/final.mp4" and report["title"] == "Night Drive"
