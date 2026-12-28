"""Tests for build-video-demo's record.py, through main(argv, root, vhs, transcribe) with a fake vhs and whisper."""

import json
import re
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import pytest
from test_youtube_channel import workspace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentic/skills/content/build-video-demo/scripts"))
import record

NUMBER = 38
FOLDER = "38-ai-test-mutation"
SETUP = """Output demo.mp4
Set Shell zsh
Set Width 1920

Hide
Type "export PS1='$ ' && clear" Enter
Show
Sleep 500ms
"""
SECTIONS = [
    'Type "./demo/mutate.sh" Enter\nSleep 8s\n',
    'Type "./demo/mutate.sh boundary" Enter\nSleep 8s\n',
    'Type "ai-kit/scripts/mutation_smoke.py" Enter\nSleep 9s\n',
]
TAPE = SETUP + "".join(f"# scene\n{section}" for section in SECTIONS)
TERMINAL = {"kind": "terminal", "heading": "Run it", "visual": "$ ./demo/mutate.sh", "say": "S"}
POINTS = {"kind": "points", "heading": "Why", "visual": "a\nb", "say": "S"}


def demo(root, tape=TAPE, terminals=3, sections=None, steps=None):
    """The video's script (the first terminal scene keeping only steps, when given) and demo record (naming the tape
    sections a cut Short uses, when given), and the demo folder holding its tape; returns (video, folder)."""
    video = workspace(root) / "videos" / str(NUMBER)
    video.mkdir(parents=True)
    scenes = [POINTS] + [TERMINAL] * terminals
    if steps is not None:
        scenes[1] = TERMINAL | {"steps": steps}
    (video / "script.json").write_text(json.dumps({"type": "long-form", "scenes": scenes}))
    entry = {"folder": FOLDER, "link": "https://x", "pushed": False}
    (video / "demo.json").write_text(json.dumps(entry if sections is None else {**entry, "sections": sections}))
    folder = root / ".projects" / "content" / "example-demos" / FOLDER
    folder.mkdir(parents=True)
    (folder / "demo.tape").write_text(tape)
    return video, folder


class FakeVhs:
    """Records each tape it is given, with its working folder, and writes the tape's Output there."""

    def __init__(self):
        self.tapes = []

    def __call__(self, tape, cwd):
        text = Path(tape).read_text()
        self.tapes.append({"text": text, "cwd": Path(cwd)})
        (Path(cwd) / re.search(r"^Output (\S+)$", text, re.MULTILINE).group(1)).write_bytes(text.encode())


def unheard(wav):
    raise AssertionError(f"transcribed {wav.name} without narration")


def run(root, vhs, capsys, transcribe=unheard):
    code = record.main(["example", str(NUMBER)], root=root, vhs=vhs, transcribe=transcribe)
    out = capsys.readouterr()
    return code, out.out, out.err


def test_each_scene_section_is_recorded_alone_after_the_shared_setup(tmp_path, capsys):
    video, folder = demo(tmp_path)
    vhs = FakeVhs()
    assert run(tmp_path, vhs, capsys)[0] == 0
    assert [t["cwd"] for t in vhs.tapes] == [folder] * 3
    for k, (tape, section) in enumerate(zip(vhs.tapes, SECTIONS), 1):
        assert tape["text"] == SETUP.replace("Output demo.mp4", f"Output demo-{k}.mp4") + section
    # Each recording is moved into the video folder, none left in the public demo folder.
    for k in (1, 2, 3):
        assert (video / f"demo-{k}.mp4").read_text().endswith(SECTIONS[k - 1])
        assert not (folder / f"demo-{k}.mp4").exists()


def test_a_scene_marker_may_carry_a_label(tmp_path, capsys):
    labelled = TAPE.replace("# scene\n", "# scene: a mutant\n", 1)
    demo(tmp_path, tape=labelled)
    assert run(tmp_path, vhs := FakeVhs(), capsys)[0] == 0
    assert len(vhs.tapes) == 3 and "# scene" not in vhs.tapes[0]["text"]


@pytest.mark.parametrize("terminals", [2, 4])
def test_sections_not_matching_the_terminal_scenes_are_refused_naming_both_counts(tmp_path, capsys, terminals):
    video, _ = demo(tmp_path, terminals=terminals)
    code, _, err = run(tmp_path, vhs := FakeVhs(), capsys)
    assert code == 3 and vhs.tapes == []
    assert "3 '# scene' sections" in err and f"{terminals} terminal scenes" in err
    assert not list(video.glob("demo-*.mp4"))


def test_a_tape_without_one_output_line_before_the_first_scene_is_refused(tmp_path, capsys):
    demo(tmp_path, tape=TAPE.replace("Output demo.mp4\n", ""))
    code, _, err = run(tmp_path, vhs := FakeVhs(), capsys)
    assert code == 2 and "Output" in err and vhs.tapes == []


def test_a_missing_tape_is_refused_naming_build_video_demo(tmp_path, capsys):
    _, folder = demo(tmp_path)
    (folder / "demo.tape").unlink()
    code, _, err = run(tmp_path, FakeVhs(), capsys)
    assert code == 2 and "demo.tape" in err and "build-video-demo" in err


def test_a_failing_vhs_is_a_tool_error(tmp_path, capsys):
    demo(tmp_path)

    def broken(tape, cwd):
        raise record.ToolError("vhs failed: no ttyd")

    code, _, err = run(tmp_path, broken, capsys)
    assert code == 1 and "vhs failed" in err


# A narrated terminal scene: TypingSpeed 50ms, each key and typed character one tick.
NARRATED = (
    'Type "# the claim, in one line" Enter\n'  # 25 ticks, 1.25 s
    "Sleep 800ms\n"
    'Type "pytest -q tests" Sleep 300ms Enter\n'  # 16 ticks and 300 ms, 1.1 s: the step takes 3.15 s
    "Sleep 4s\n"
    'Type "# break the boundary" Enter\n'  # 21 ticks, 1.05 s
    "Sleep 500ms\n"
    'Type "./demo/mutate.sh boundary" Enter\n'  # 26 ticks, 1.3 s: the step takes 2.85 s
    "Sleep 6s\n"
)
NARRATED_TAPE = SETUP.replace("Set Width 1920", "Set Width 1920\nSet TypingSpeed 50ms") + "# scene\n" + NARRATED
NARRATED_TAPE += "".join(f"# scene\n{section}" for section in SECTIONS[1:])
# "First, the claim. We run the tests. Now we break the boundary." The second step's word, break, is mid-sentence.
SAID = [("First,", 0.5), ("the", 0.8), ("claim.", 1.0), ("We", 2.0), ("run", 2.2), ("the", 2.4), ("tests.", 2.6),
        ("Now", 5.0), ("we", 5.2), ("break", 5.4), ("the", 5.6), ("boundary.", 5.8)]  # fmt: skip


def whisper(said):
    """A transcriber hearing said, as whisper-cli -ml 1 -sow -ojf: one segment per word, offsets in milliseconds."""
    segments = [{"offsets": {"from": int(at * 1000), "to": int(at * 1000) + 150}, "text": f" {w}"} for w, at in said]
    return lambda wav: {"transcription": segments}


def narrate(video, scene, seconds):
    """narration/NN.wav for the scene, silent, seconds long."""
    (video / "narration").mkdir(exist_ok=True)
    with wave.open(str(video / "narration" / f"{scene:02d}.wav"), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\0\0" * int(16000 * seconds))


def test_a_narrated_section_starts_each_comment_step_as_its_sentence_starts(tmp_path, capsys):
    video, _ = demo(tmp_path, tape=NARRATED_TAPE)
    narrate(video, 2, 9.0)  # the first terminal scene: 0.4 + 9 + 0.6 = 10 s, 300 frames
    vhs = FakeVhs()
    assert run(tmp_path, vhs, capsys, whisper(SAID))[0] == 0
    assert vhs.tapes[0]["text"] == timed_narrated(1)
    # Scenes without narration record as written.
    assert vhs.tapes[1]["text"].endswith(SECTIONS[1])


def timed_narrated(k):
    """The K-th tape recorded for the NARRATED section narrated as SAID in a 10 s scene."""
    # Clip time is narration time + LEAD 0.4: steps start at 0.9 (First) and 5.4 (Now, not break at 5.8), in tape
    # time 0.9 / VHS_RATE and 5.4 / VHS_RATE, as VHS's clip runs VHS_RATE clip seconds a tape second. The tape is at
    # 0.5 s after Show; each step's last Sleep holds to the next step's tape start, the last one to the scene's 10 s
    # unscaled (the clip ends a little short, never over). The first step's hold ends waiting for the prompt (#93
    # item 14).
    first, now = 0.9 / record.VHS_RATE, 5.4 / record.VHS_RATE
    sleeps = [round((first - 0.5) * 1000), round((now - first - 3.15) * 1000), round((10 - now - 2.85) * 1000)]
    assert sleeps == [424, 1470, 1606]  # at VHS_RATE 0.974; was 400, 1350, 1750 without the rate
    narrated = NARRATED.replace("Sleep 4s", f"Sleep {sleeps[1]}ms\nWait@15s /\\$$/")
    narrated = narrated.replace("Sleep 6s", f"Sleep {sleeps[2]}ms")
    head = NARRATED_TAPE.split("# scene\n")[0].replace("Output demo.mp4", f"Output demo-{k}.mp4")
    return head + f"Sleep {sleeps[0]}ms\n" + narrated


def test_each_narrated_step_but_the_last_waits_for_the_prompt_before_the_next_types(tmp_path, capsys):
    # #93 item 14: the next comment never types over a command's running output (#92 scene 9).
    video, _ = demo(tmp_path, tape=NARRATED_TAPE)
    narrate(video, 2, 9.0)
    code, _, err = run(tmp_path, vhs := FakeVhs(), capsys, whisper(SAID))
    assert code == 0, err
    lines = vhs.tapes[0]["text"].splitlines()
    wait = f"Wait@{record.WAIT_MAX}s /{record.PROMPT}/"
    assert wait == r"Wait@15s /\$$/" and lines.count(wait) == 1
    at = lines.index(wait)
    assert lines[at - 1] == "Sleep 1470ms" and lines[at + 1] == 'Type "# break the boundary" Enter'
    assert lines[-1] == "Sleep 1606ms"  # none after the last step's hold
    # Unnarrated sections record as written.
    assert all("Wait" not in tape["text"] for tape in vhs.tapes[1:])


# A hidden block (Hide ... Show), such as a restore after a mutation: VHS records nothing while hidden.
HIDDEN = 'Hide\nType "git checkout -- demo" Enter\nSleep 300ms\nShow\n'


@pytest.mark.parametrize(
    ("after", "timed", "block", "shown"),
    [
        ("Sleep 800ms\n", "Sleep 800ms\n", HIDDEN, HIDDEN),  # inside a step: no clip time
        # A step's trailing Sleep before a hidden tail, a comment, and a blank line: replaced by the timed Sleep.
        ("Sleep 4s\n", "Sleep 1470ms\n", HIDDEN + "# restored\n\n", HIDDEN + "# restored\n"),
        ("Sleep 6s\n", "Sleep 1606ms\n", HIDDEN, HIDDEN),  # the last step's tail follows the scene's end
    ],
    ids=["inside-a-step", "after-a-step", "after-the-last-step"],
)
def test_hidden_tape_time_is_not_clip_time(tmp_path, capsys, after, timed, block, shown):
    # #89: a section with a hidden block times as if the block were absent; the block follows the timed Sleep.
    video, _ = demo(tmp_path, tape=NARRATED_TAPE.replace(after, after + block, 1))
    narrate(video, 2, 9.0)
    code, _, err = run(tmp_path, vhs := FakeVhs(), capsys, whisper(SAID))
    assert code == 0, err
    assert vhs.tapes[0]["text"] == timed_narrated(1).replace(timed, timed + shown, 1)


@pytest.mark.parametrize("heard", ["edges.", "edge's."])
def test_a_step_cues_at_a_heard_plural_or_possessive_of_its_comment_word(tmp_path, capsys, heard):
    # #93 item 13: a step is heard when the narration says its word as a plural or possessive.
    comment = "# flip the edge case"  # as long as "# break the boundary", so the timing is unchanged
    video, _ = demo(tmp_path, tape=NARRATED_TAPE.replace("# break the boundary", comment))
    narrate(video, 2, 9.0)
    said = SAID[:-3] + [("test", 5.4), ("the", 5.6), (heard, 5.8)]  # "Now we test the edges."
    assert run(tmp_path, vhs := FakeVhs(), capsys, whisper(said))[0] == 0
    assert vhs.tapes[0]["text"] == timed_narrated(1).replace("# break the boundary", comment)


def test_a_step_whose_comment_is_never_heard_is_refused_naming_scene_and_comment(tmp_path, capsys):
    video, _ = demo(tmp_path, tape=NARRATED_TAPE.replace("# break the boundary", "# the mutant survives"))
    narrate(video, 2, 9.0)
    code, _, err = run(tmp_path, vhs := FakeVhs(), capsys, whisper(SAID))
    assert code == 3 and vhs.tapes == []
    assert "scene 2" in err and "# the mutant survives" in err


def test_a_step_that_cannot_be_typed_before_the_next_sentence_is_refused(tmp_path, capsys):
    video, _ = demo(tmp_path, tape=NARRATED_TAPE)
    narrate(video, 2, 9.0)
    # "Now" at 3.4 in the clip: the first step needs until 3.97 (4.07 s of tape).
    early = [(w, at - 2.0 if at >= 5.0 else at) for w, at in SAID]
    code, _, err = run(tmp_path, vhs := FakeVhs(), capsys, whisper(early))
    assert code == 3 and vhs.tapes == []
    assert "scene 2" in err and "# break the boundary" in err


def test_a_step_is_reachable_on_the_vhs_rate_timing(tmp_path, capsys):
    video, _ = demo(tmp_path, tape=NARRATED_TAPE)
    narrate(video, 2, 9.0)
    # "Now" at 4.0 in the clip: tape time 4.11 s, after the first step ends at 0.92 + 3.15 = 4.07 s of tape, though
    # 4.0 is before 4.05 in unscaled time.
    later = [(w, at - 1.4 if at >= 5.0 else at) for w, at in SAID]
    code, _, err = run(tmp_path, vhs := FakeVhs(), capsys, whisper(later))
    assert code == 0, err
    assert "Sleep 33ms" in vhs.tapes[0]["text"]  # (4.0 - 0.9) / 0.974 - 3.15 s, the first step's last Sleep


# NARRATED's second step, as written.
BREAK = 'Type "# break the boundary" Enter\nSleep 500ms\nType "./demo/mutate.sh boundary" Enter\nSleep 6s\n'


def test_a_narrated_scene_records_only_its_chosen_steps_timed_from_its_narration(tmp_path, capsys):
    # #90: a cut Short narrates the boundary step alone: "Now we break the boundary."
    video, _ = demo(tmp_path, tape=NARRATED_TAPE, steps=[2])
    narrate(video, 2, 9.0)  # 10 s scene
    said = [(w, at - 4.0) for w, at in SAID[-5:]]  # "Now" at 1.0, 1.4 s into the clip
    assert run(tmp_path, vhs := FakeVhs(), capsys, whisper(said))[0] == 0
    now = 1.4 / record.VHS_RATE
    sleeps = [round((now - 0.5) * 1000), round((10 - now - 2.85) * 1000)]
    assert sleeps == [937, 5713]
    timed = f"Sleep {sleeps[0]}ms\n" + BREAK.replace("Sleep 6s", f"Sleep {sleeps[1]}ms")
    assert vhs.tapes[0]["text"] == NARRATED_TAPE.split("# scene\n")[0].replace("demo.mp4", "demo-1.mp4") + timed


def test_a_scene_without_narration_records_only_its_chosen_steps_as_written(tmp_path, capsys):
    demo(tmp_path, tape=NARRATED_TAPE, steps=[2])
    assert run(tmp_path, vhs := FakeVhs(), capsys)[0] == 0
    assert vhs.tapes[0]["text"] == NARRATED_TAPE.split("# scene\n")[0].replace("demo.mp4", "demo-1.mp4") + BREAK


@pytest.mark.parametrize(("steps", "named"), [([2, 3], "3"), ([0], "0"), ([], "[]"), ("2", "'2'")])
@pytest.mark.parametrize("narrated", [True, False])
def test_a_step_past_its_sections_steps_is_bad_input_naming_it(tmp_path, capsys, narrated, steps, named):
    video, _ = demo(tmp_path, tape=NARRATED_TAPE, steps=steps)
    if narrated:
        narrate(video, 2, 9.0)
    code, _, err = run(tmp_path, vhs := FakeVhs(), capsys, whisper(SAID))
    assert code == 2 and vhs.tapes == []
    assert f"scene 2: steps: {named} is not one of" in err and "2 '# comment' steps" in err


def test_a_cut_short_records_only_its_named_sections_into_its_own_folder(tmp_path, capsys):
    video, folder = demo(tmp_path, terminals=2, sections=[3, 1])
    vhs = FakeVhs()
    code, _, err = run(tmp_path, vhs, capsys)
    assert code == 0, err
    assert [t["cwd"] for t in vhs.tapes] == [folder] * 2
    assert [t["text"] for t in vhs.tapes] == [
        SETUP.replace("Output demo.mp4", f"Output demo-{k}.mp4") + SECTIONS[n - 1] for k, n in [(1, 3), (2, 1)]
    ]
    assert (video / "demo-1.mp4").read_text().endswith(SECTIONS[2])
    assert (video / "demo-2.mp4").read_text().endswith(SECTIONS[0])
    assert not (video / "demo-3.mp4").exists() and not list(folder.glob("*.mp4"))


def test_a_cut_short_times_its_section_from_its_own_narration_as_a_long_form(tmp_path, capsys):
    # The Short's second terminal scene (its scene 3) plays the long-form's first section, the narrated one.
    video, _ = demo(tmp_path, tape=NARRATED_TAPE, terminals=2, sections=[2, 1])
    narrate(video, 3, 9.0)
    vhs = FakeVhs()
    assert run(tmp_path, vhs, capsys, whisper(SAID))[0] == 0
    assert vhs.tapes[0]["text"].endswith(SECTIONS[1])
    assert vhs.tapes[1]["text"] == timed_narrated(2)


def test_a_cut_shorts_narrated_step_that_cannot_start_in_time_is_refused(tmp_path, capsys):
    video, _ = demo(tmp_path, tape=NARRATED_TAPE, terminals=1, sections=[1])
    narrate(video, 2, 9.0)
    early = [(w, at - 2.0 if at >= 5.0 else at) for w, at in SAID]
    code, _, err = run(tmp_path, vhs := FakeVhs(), capsys, whisper(early))
    assert code == 3 and vhs.tapes == []
    assert "scene 2" in err and "# break the boundary" in err


@pytest.mark.parametrize("terminals", [1, 3])
def test_a_cut_short_whose_terminal_scenes_differ_from_its_sections_is_refused_naming_both(tmp_path, capsys, terminals):
    video, _ = demo(tmp_path, terminals=terminals, sections=[3, 1])
    code, _, err = run(tmp_path, vhs := FakeVhs(), capsys)
    assert code == 3 and vhs.tapes == []
    assert "names 2 sections" in err and f"{terminals} terminal scenes" in err
    assert not list(video.glob("demo-*.mp4"))


@pytest.mark.parametrize(
    "sections, named",
    [([0, 1], "0"), ([1, 4], "4"), ([1, "2"], "'2'"), ([1, True], "True"), ([], "[]"), ("1,3", "'1,3'")],
)
def test_a_cut_short_naming_a_section_not_in_the_tape_is_bad_input_naming_it(tmp_path, capsys, sections, named):
    video, _ = demo(tmp_path, terminals=2, sections=sections)
    code, _, err = run(tmp_path, vhs := FakeVhs(), capsys)
    assert code == 2 and vhs.tapes == []
    assert f"sections: {named}" in err
    assert not list(video.glob("demo-*.mp4"))


@pytest.mark.media
@pytest.mark.skipif(not shutil.which("vhs"), reason="vhs is missing; brew install vhs (#28)")
def test_real_vhs_records_one_clip_per_section(tmp_path, capsys):
    tape = 'Output demo.mp4\nSet Width 640\nSet Height 360\nHide\nType "clear" Enter\nShow\n'
    tape += '# scene\nType "echo one" Enter\nSleep 300ms\n# scene: two\nType "echo two" Enter\nSleep 300ms\n'
    video, folder = demo(tmp_path, tape=tape, terminals=2)
    assert run(tmp_path, record.vhs, capsys)[0] == 0
    for k in (1, 2):
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video / f"demo-{k}.mp4")],
            check=True, capture_output=True, text=True,
        ).stdout  # fmt: skip
        assert float(out) > 0
    assert not list(folder.glob("*.mp4"))


def probe(clip):
    """The clip's seconds (ffprobe) and its still stretches of at least 0.1 s (ffmpeg freezedetect), as (start, end)
    pairs, end None for a stretch running to the clip's end."""
    duration = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(clip)],
        check=True, capture_output=True, text=True,
    ).stdout  # fmt: skip
    log = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(clip), "-vf", "freezedetect=n=-80dB:d=0.1", "-f", "null", "-"],
        check=True, capture_output=True, text=True,
    ).stderr  # fmt: skip
    starts = [float(t) for t in re.findall(r"freeze_start: ([\d.]+)", log)]
    ends = [float(t) for t in re.findall(r"freeze_end: ([\d.]+)", log)]
    stills = []
    for start, end in zip(starts, ends + [None] * (len(starts) - len(ends))):
        if stills and stills[-1][1] == start:  # freezedetect splits a long still; join it
            stills[-1] = (stills[-1][0], end)
        else:
            stills.append((start, end))
    return float(duration), stills


# The channel's demo tape settings (1920x1080), with the cursor still so the screen changes only when a step types.
CHANNEL_SETUP = """Output demo.mp4
Set Shell zsh
Set FontFamily "Menlo"
Set FontSize 30
Set Width 1920
Set Height 1080
Set Padding 48
Set Theme "Dracula"
Set TypingSpeed 45ms
Set WindowBar Colorful
Set CursorBlink false
Hide
Type "setopt interactivecomments && export PS1='$ ' && clear" Enter
Show
Sleep 500ms
"""
SPREAD = ["alpha", "bravo", "charlie", "delta"]
# One sentence a step, spread over 14 s of narration: "Alpha starts here." at 0.5, "Bravo ..." at 4.0, and so on.
SPREAD_SAID = [
    (word, at) for name, start in zip(SPREAD, [0.5, 4.0, 8.0, 11.5])
    for word, at in [(name.title(), start), ("starts", start + 0.3), ("here.", start + 0.6)]
]  # fmt: skip


@pytest.mark.media
@pytest.mark.skipif(not (shutil.which("vhs") and shutil.which("ffmpeg")), reason="vhs or ffmpeg missing (#28)")
def test_real_vhs_types_each_narrated_step_as_its_sentence_starts(tmp_path, capsys):
    steps = "".join(f'Type "# {name} step" Enter\nType "echo {name}" Enter\n' for name in SPREAD)
    video, _ = demo(tmp_path, tape=CHANNEL_SETUP + "# scene\n" + steps, terminals=1)
    narrate(video, 2, 14.0)  # 0.4 + 14 + 0.6 = 15 s
    code, _, err = run(tmp_path, record.vhs, capsys, whisper(SPREAD_SAID))
    assert code == 0, err
    duration, stills = probe(video / "demo-1.mp4")
    # Each step's typing ends a still screen of 0.5 s or more; the last still runs to the clip's end.
    typed = [end for start, end in stills if end is not None and end - start >= 0.5]
    expected = [round(record.render.LEAD + start, 3) for _, start in SPREAD_SAID[::3]]
    print(f"typing starts {typed}, expected {expected}; clip {duration} s for a 15.0 s scene")
    assert len(typed) == len(expected)
    # Within the larger of 0.1 s or 2 % of the step's clip time: VHS's rate varies run to run (VHS_RATE).
    assert all(abs(t - e) <= max(0.1, 0.02 * e) for t, e in zip(typed, expected)), (typed, expected)
    assert duration <= 15.0 + 1 / 30


@pytest.mark.media
@pytest.mark.skipif(not (shutil.which("vhs") and shutil.which("ffmpeg")), reason="vhs or ffmpeg missing (#28)")
def test_real_vhs_types_the_next_step_only_after_the_running_output_ends(tmp_path, capsys):
    # #93 item 14: the alpha step's command runs 3 s, past the bravo step's planned start at 2.9 s (#92 scene 9).
    steps = (
        'Type "# alpha step" Enter\nType "sleep 3; echo done" Enter\nType "# bravo step" Enter\nType "echo b" Enter\n'
    )
    video, _ = demo(tmp_path, tape=CHANNEL_SETUP + "# scene\n" + steps, terminals=1)
    narrate(video, 2, 9.0)
    said = [("Alpha", 0.5), ("starts.", 0.8), ("Bravo", 2.5), ("starts.", 2.8)]
    code, _, err = run(tmp_path, record.vhs, capsys, whisper(said))
    assert code == 0, err
    _, stills = probe(video / "demo-1.mp4")
    # The command's silent run is one still screen of nearly 3 s, which typing would break; "done" ends it.
    running = [(start, end) for start, end in stills if end is not None and end - start >= 2.5]
    print(f"stills {stills}")
    assert len(running) == 1 and running[0][1] > 2.9 + 0.5
    # The bravo step types after it: the screen keeps changing for its typing before the next still.
    assert all(start >= running[0][1] + 0.5 for start, _ in stills if start > running[0][1])
