"""Tests for the compose-track skill's scripts/track.py, through main(argv, root) with a tmp music workspace."""

import base64
import io
import json
import sys
import wave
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


# render and lyrics: a faked Gemini client answering with a WAV of the asked length.

KEY = "test-key-never-printed"
LYRICS = "[Verse]\nCity lights fade into blue\n[Chorus]\nHold the night\n"


def wav(seconds_long=240.0, extra=b"C2PA-manifest-bytes"):
    """A silent 48 kHz stereo 16-bit WAV of seconds_long, with a trailing chunk standing in for C2PA."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(48000)
        out.writeframes(b"\0" * int(seconds_long * 48000) * 4)
    data = buffer.getvalue() + b"C2PA" + len(extra).to_bytes(4, "little") + extra
    return data[:4] + (len(data) - 8).to_bytes(4, "little") + data[8:]


def answer(data):
    content = [{"type": "text", "text": "song plan"}]
    content.append({"type": "audio", "mime_type": "audio/wav", "data": base64.b64encode(data).decode()})
    return {"id": "interaction-1", "steps": [{"type": "model_output", "content": content}]}


class Fake:
    """Gemini answering each request with the next of replies (an answer or an exception to raise)."""

    def __init__(self, *replies):
        self.replies = list(replies) or [answer(wav())]
        self.bodies, self.keys = [], []

    def post(self, body, key):
        self.bodies.append(body)
        self.keys.append(key)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def rendered(root, *extra, vocal=False, lyrics=None, approve=False):
    path = folder(root)
    assert brief(root, *(["--vocal"] if vocal else []), *extra) == 0
    if lyrics is not None:
        (path / "lyrics.md").write_text(lyrics)
    if approve:
        assert track.main(["lyrics", "example", str(TRACK), "--approve"], root=root) == 0
    return path


def render(root, capsys, monkeypatch, fake, key=KEY):
    if key is None:
        monkeypatch.delenv(track.KEY_VARIABLE, raising=False)
    else:
        monkeypatch.setenv(track.KEY_VARIABLE, key)
    code = track.main(["render", "example", str(TRACK)], post=fake.post, root=root)
    out = capsys.readouterr()
    assert KEY not in out.out + out.err
    return code, out.out, out.err


def test_render_requests_lyria_4_for_wav_and_writes_the_version_byte_for_byte(tmp_path, capsys, monkeypatch):
    path = rendered(tmp_path)
    data = wav()
    fake = Fake(answer(data))
    code, out, _ = render(tmp_path, capsys, monkeypatch, fake)
    assert code == 0
    body = fake.bodies[0]
    assert body["model"] == "lyria-4" and fake.keys == [KEY]
    assert body["response_format"] == {"type": "audio", "mime_type": "audio/wav"}
    assert (path / "versions" / "v1.wav").read_bytes() == data  # C2PA chunk and all
    log = json.loads((path / "render.json").read_text())
    assert [(e["version"], e["kind"], e["model"], e["cost_usd"]) for e in log] == [("v1", "render", "lyria-4", 0.10)]
    assert log[0]["time"]
    assert json.loads(out.splitlines()[-1])["version"] == "v1"


def test_render_prompt_carries_the_traits_choices_and_arrangement_timestamps(tmp_path, capsys, monkeypatch):
    rendered(tmp_path)
    fake = Fake()
    assert render(tmp_path, capsys, monkeypatch, fake)[0] == 0
    prompt = fake.bodies[0]["input"]
    for trait in MUSIC["style"]["traits"]:
        assert trait in prompt
    assert "122 BPM" in prompt and "A minor" in prompt and "euphoric" in prompt
    assert "[0:00 - 0:32] intro (16 bars)" in prompt


def test_a_second_render_writes_the_next_version_and_keeps_the_first(tmp_path, capsys, monkeypatch):
    path = rendered(tmp_path)
    first, second = wav(200), wav(210)
    assert render(tmp_path, capsys, monkeypatch, Fake(answer(first)))[0] == 0
    assert render(tmp_path, capsys, monkeypatch, Fake(answer(second)))[0] == 0
    assert (path / "versions" / "v1.wav").read_bytes() == first
    assert (path / "versions" / "v2.wav").read_bytes() == second
    assert [e["version"] for e in json.loads((path / "render.json").read_text())] == ["v1", "v2"]


@pytest.mark.parametrize("minutes", [2, 5.5])
def test_render_refuses_audio_outside_the_minutes_range_and_keeps_no_version(tmp_path, capsys, monkeypatch, minutes):
    path = rendered(tmp_path)
    code, _, err = render(tmp_path, capsys, monkeypatch, Fake(answer(wav(minutes * 60))))
    assert code == 3 and "minutes" in err
    assert not list(path.glob("versions/v*.wav"))
    log = json.loads((path / "render.json").read_text())
    assert log[0]["version"] is None and log[0]["cost_usd"] == 0.10 and "minutes" in log[0]["refused"]


@pytest.mark.parametrize("name", ["EXAMPLE ARTIST", "example artist", "Exämple Ärtist"])
def test_render_refuses_a_brief_naming_a_blocked_artist_before_any_request(tmp_path, capsys, monkeypatch, name):
    path = rendered(tmp_path)
    written = yaml.safe_load((path / "brief.yaml").read_text())
    written["traits"].append(f"pads like {name}")
    (path / "brief.yaml").write_text(yaml.safe_dump(written, allow_unicode=True))
    fake = Fake()
    code, _, err = render(tmp_path, capsys, monkeypatch, fake)
    assert code == 3 and "Example Artist" in err
    assert fake.bodies == []


def test_render_refuses_a_blocked_name_in_a_long_trait_before_any_request(tmp_path, capsys, monkeypatch):
    path = rendered(tmp_path)
    written = yaml.safe_load((path / "brief.yaml").read_text())
    written["traits"].append("x" * 61 + " pads like Example Artist with warm tails")
    (path / "brief.yaml").write_text(yaml.safe_dump(written, allow_unicode=True))
    fake = Fake()
    code, _, err = render(tmp_path, capsys, monkeypatch, fake)
    assert code == 3 and "Example Artist" in err
    assert fake.bodies == []


def test_render_matches_a_blocked_name_without_its_diacritics(tmp_path, capsys, monkeypatch):
    config = edited(MUSIC, "blocked_names", ["Ben Böhmer"])
    path = folder(tmp_path, config=config)
    assert brief(tmp_path, "--vocal") == 0
    (path / "lyrics.md").write_text("[Verse]\nDancing to ben bohmer all night\n")
    assert track.main(["lyrics", "example", str(TRACK), "--approve"], root=tmp_path) == 0
    fake = Fake()
    code, _, err = render(tmp_path, capsys, monkeypatch, fake)
    assert code == 3 and "Ben Böhmer" in err and "lyrics" in err
    assert fake.bodies == []


def test_a_blocked_name_inside_a_longer_word_is_not_refused(tmp_path, capsys, monkeypatch):
    path = folder(tmp_path, config=edited(MUSIC, "blocked_names", ["Marsh"]))
    assert brief(tmp_path) == 0
    written = yaml.safe_load((path / "brief.yaml").read_text())
    written["traits"].append("marshmallow-soft pads")
    (path / "brief.yaml").write_text(yaml.safe_dump(written))
    assert render(tmp_path, capsys, monkeypatch, Fake())[0] == 0


def test_render_stops_before_any_request_without_the_key(tmp_path, capsys, monkeypatch):
    path = rendered(tmp_path)
    fake = Fake()
    code, _, err = render(tmp_path, capsys, monkeypatch, fake, key=None)
    assert code == 1 and track.KEY_VARIABLE in err
    assert fake.bodies == [] and not (path / "render.json").exists()


@pytest.mark.parametrize(
    "error",
    [track.Blocked("HTTP 429: quota exceeded"), track.Blocked("HTTP 400: safety: prompt blocked")],
)
def test_a_quota_or_refused_answer_exits_blocked_naming_the_step_and_keeps_earlier_versions(
    tmp_path, capsys, monkeypatch, error
):
    path = rendered(tmp_path)
    first = wav()
    assert render(tmp_path, capsys, monkeypatch, Fake(answer(first)))[0] == 0
    code, _, err = render(tmp_path, capsys, monkeypatch, Fake(error))
    assert code == 4
    assert "blocked" in err and "track.py render example 7" in err
    assert (path / "versions" / "v1.wav").read_bytes() == first
    assert sorted(p.name for p in (path / "versions").iterdir()) == ["v1.wav"]
    assert [e["version"] for e in json.loads((path / "render.json").read_text())] == ["v1"]


@pytest.mark.parametrize(
    ("status", "body", "blocked"),
    [
        (429, {"error": {"code": 429, "message": "Resource exhausted"}}, True),
        (400, {"error": {"code": "safety", "message": "blocked"}}, True),
        (400, {"error": {"code": 400, "message": "content_blocked: prompt names an artist"}}, True),
        (400, {"error": {"code": 400, "message": "Invalid JSON payload"}}, False),
        (500, {"error": {"code": 500, "message": "internal"}}, False),
    ],
)
def test_http_errors_from_quota_or_a_block_are_blocked_and_others_are_api_errors(status, body, blocked):
    error = track.http_error(status, json.dumps(body).encode())
    assert isinstance(error, track.Blocked) is blocked
    assert isinstance(error, track.ApiError)
    assert f"HTTP {status}" in str(error)


def test_a_failed_interaction_is_blocked():
    failed = {"status": "failed", "errors": [{"code": "recitation", "message": "too close"}]}
    with pytest.raises(track.Blocked, match="recitation"):
        track.audio_from(failed)


def test_render_refuses_a_vocal_brief_without_approved_lyrics(tmp_path, capsys, monkeypatch):
    rendered(tmp_path, vocal=True, lyrics=LYRICS)
    fake = Fake()
    code, _, err = render(tmp_path, capsys, monkeypatch, fake)
    assert code == 3 and "lyrics" in err and "--approve" in err
    assert fake.bodies == []


def test_render_sends_approved_lyrics_for_a_vocal_brief(tmp_path, capsys, monkeypatch):
    rendered(tmp_path, vocal=True, lyrics=LYRICS, approve=True)
    fake = Fake()
    assert render(tmp_path, capsys, monkeypatch, fake)[0] == 0
    prompt = fake.bodies[0]["input"]
    assert LYRICS.strip() in prompt and "Instrumental" not in prompt


def test_changed_lyrics_clear_the_approval(tmp_path, capsys, monkeypatch):
    path = rendered(tmp_path, vocal=True, lyrics=LYRICS, approve=True)
    (path / "lyrics.md").write_text(LYRICS + "Hold the night again\n")
    capsys.readouterr()
    assert track.main(["lyrics", "example", str(TRACK)], root=tmp_path) == 0
    assert json.loads(capsys.readouterr().out)["approved"] is False
    fake = Fake()
    assert render(tmp_path, capsys, monkeypatch, fake)[0] == 3
    assert fake.bodies == []


def test_lyrics_approve_refuses_missing_lyrics(tmp_path, capsys):
    rendered(tmp_path, vocal=True)
    assert track.main(["lyrics", "example", str(TRACK), "--approve"], root=tmp_path) == 2
    assert "lyrics.md" in capsys.readouterr().err


def test_an_instrumental_request_carries_no_lyrics(tmp_path, capsys, monkeypatch):
    rendered(tmp_path, lyrics=LYRICS, approve=True)
    fake = Fake()
    assert render(tmp_path, capsys, monkeypatch, fake)[0] == 0
    prompt = fake.bodies[0]["input"]
    assert "City lights" not in prompt and "[Verse]" not in prompt
    assert "Instrumental only, no vocals." in prompt


def test_render_refuses_a_track_without_a_brief(tmp_path, capsys, monkeypatch):
    folder(tmp_path)
    fake = Fake()
    code, _, err = render(tmp_path, capsys, monkeypatch, fake)
    assert code == 2 and "brief.yaml" in err
    assert fake.bodies == []


# edit: a multi-turn Lyria 4 edit of a kept version, chained by its interaction id.


def edit(root, capsys, monkeypatch, fake, *flags, key=KEY):
    if key is None:
        monkeypatch.delenv(track.KEY_VARIABLE, raising=False)
    else:
        monkeypatch.setenv(track.KEY_VARIABLE, key)
    args = flags or ("--from", "v1", "--kind", "section", "--note", "make the breakdown sparser")
    code = track.main(["edit", "example", str(TRACK), *args], post=fake.post, root=root)
    out = capsys.readouterr()
    assert KEY not in out.out + out.err
    return code, out.out, out.err


def answered(data, interaction):
    return answer(data) | {"id": interaction}


def test_render_records_the_interaction_id_of_each_version(tmp_path, capsys, monkeypatch):
    path = rendered(tmp_path)
    assert render(tmp_path, capsys, monkeypatch, Fake(answered(wav(), "turn-1")))[0] == 0
    assert json.loads((path / "render.json").read_text())[0]["interaction"] == "turn-1"


def test_an_edit_writes_v2_keeps_v1_and_logs_both_costs(tmp_path, capsys, monkeypatch):
    path = rendered(tmp_path)
    first, second = wav(240), wav(245)
    assert render(tmp_path, capsys, monkeypatch, Fake(answered(first, "turn-1")))[0] == 0
    fake = Fake(answered(second, "turn-2"))
    code, out, _ = edit(
        tmp_path, capsys, monkeypatch, fake, "--from", "v1", "--kind", "section", "--note", "sparser breakdown"
    )
    assert code == 0
    body = fake.bodies[0]
    assert body["model"] == "lyria-4" and body["previous_interaction_id"] == "turn-1"
    assert body["response_format"] == {"type": "audio", "mime_type": "audio/wav"}
    assert "sparser breakdown" in body["input"] and fake.keys == [KEY]
    assert (path / "versions" / "v1.wav").read_bytes() == first
    assert (path / "versions" / "v2.wav").read_bytes() == second
    log = json.loads((path / "render.json").read_text())
    assert [(e["version"], e["kind"], e["cost_usd"]) for e in log] == [("v1", "render", 0.10), ("v2", "section", 0.10)]
    assert log[1]["from"] == "v1" and log[1]["note"] == "sparser breakdown" and log[1]["interaction"] == "turn-2"
    assert json.loads(out.splitlines()[-1])["version"] == "v2"


@pytest.mark.parametrize("kind", ["section", "stem", "extend"])
def test_each_edit_kind_frames_the_note_for_lyria(tmp_path, capsys, monkeypatch, kind):
    rendered(tmp_path)
    assert render(tmp_path, capsys, monkeypatch, Fake(answered(wav(), "turn-1")))[0] == 0
    fake = Fake(answered(wav(250), "turn-2"))
    assert edit(tmp_path, capsys, monkeypatch, fake, "--from", "v1", "--kind", kind, "--note", "a cello line")[0] == 0
    assert fake.bodies[0]["input"] == track.EDITS[kind].format(note="a cello line")


def test_an_edit_never_overwrites_a_version(tmp_path, capsys, monkeypatch):
    path = rendered(tmp_path)
    first, second, third = wav(240), wav(241), wav(242)
    assert render(tmp_path, capsys, monkeypatch, Fake(answered(first, "turn-1")))[0] == 0
    assert render(tmp_path, capsys, monkeypatch, Fake(answered(second, "turn-2")))[0] == 0
    fake = Fake(answered(third, "turn-3"))
    assert edit(tmp_path, capsys, monkeypatch, fake)[0] == 0
    assert fake.bodies[0]["previous_interaction_id"] == "turn-1"
    versions = [(path / "versions" / f"v{k}.wav").read_bytes() for k in (1, 2, 3)]
    assert versions == [first, second, third]


def test_an_edit_refuses_a_blocked_name_in_the_note_before_any_request(tmp_path, capsys, monkeypatch):
    path = rendered(tmp_path)
    assert render(tmp_path, capsys, monkeypatch, Fake(answered(wav(), "turn-1")))[0] == 0
    fake = Fake()
    code, _, err = edit(
        tmp_path, capsys, monkeypatch, fake, "--from", "v1", "--kind", "stem", "--note", "pads like EXÄMPLE artist"
    )
    assert code == 3 and "Example Artist" in err
    assert fake.bodies == [] and sorted(p.name for p in (path / "versions").iterdir()) == ["v1.wav"]


def test_an_edit_stops_before_any_request_without_the_key(tmp_path, capsys, monkeypatch):
    rendered(tmp_path)
    assert render(tmp_path, capsys, monkeypatch, Fake(answered(wav(), "turn-1")))[0] == 0
    fake = Fake()
    code, _, err = edit(tmp_path, capsys, monkeypatch, fake, key=None)
    assert code == 1 and track.KEY_VARIABLE in err and fake.bodies == []


@pytest.mark.parametrize("log", [None, [{"version": "v1", "kind": "render"}], [{"version": "v2", "interaction": "x"}]])
def test_an_edit_refuses_a_version_without_a_kept_interaction(tmp_path, capsys, monkeypatch, log):
    path = rendered(tmp_path)
    (path / "versions").mkdir()
    (path / "versions" / "v1.wav").write_bytes(wav())
    if log is not None:
        (path / "render.json").write_text(json.dumps(log))
    fake = Fake()
    code, _, err = edit(tmp_path, capsys, monkeypatch, fake)
    assert code == 2 and "v1" in err and fake.bodies == []


def test_an_edit_refuses_a_version_whose_file_is_gone(tmp_path, capsys, monkeypatch):
    path = rendered(tmp_path)
    (path / "render.json").write_text(json.dumps([{"version": "v1", "interaction": "turn-1"}]))
    fake = Fake()
    code, _, err = edit(tmp_path, capsys, monkeypatch, fake)
    assert code == 2 and "v1.wav" in err and fake.bodies == []


def test_a_blocked_edit_names_the_edit_step_and_keeps_earlier_versions(tmp_path, capsys, monkeypatch):
    path = rendered(tmp_path)
    first = wav()
    assert render(tmp_path, capsys, monkeypatch, Fake(answered(first, "turn-1")))[0] == 0
    code, _, err = edit(tmp_path, capsys, monkeypatch, Fake(track.Blocked("HTTP 429: quota exceeded")))
    assert code == 4 and "blocked" in err and "track.py edit example 7 --from v1" in err
    assert sorted(p.name for p in (path / "versions").iterdir()) == ["v1.wav"]
    assert (path / "versions" / "v1.wav").read_bytes() == first
    assert [e["version"] for e in json.loads((path / "render.json").read_text())] == ["v1"]


def test_an_edit_outside_the_minutes_range_keeps_no_version_and_logs_its_cost(tmp_path, capsys, monkeypatch):
    path = rendered(tmp_path)
    assert render(tmp_path, capsys, monkeypatch, Fake(answered(wav(), "turn-1")))[0] == 0
    code, _, err = edit(tmp_path, capsys, monkeypatch, Fake(answered(wav(5.5 * 60), "turn-2")))
    assert code == 3 and "minutes" in err
    assert sorted(p.name for p in (path / "versions").iterdir()) == ["v1.wav"]
    log = json.loads((path / "render.json").read_text())
    assert log[1]["version"] is None and log[1]["cost_usd"] == 0.10 and log[1]["kind"] == "section"
