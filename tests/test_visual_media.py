"""Media test for the make-track-video skill's visual.py: the real ffmpeg fills 1920x1080 from a 16:9 Gemini image.
Marked media; it runs locally and is skipped in CI (#28)."""

import base64
import json
import os
import shutil
import subprocess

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
