"""Tests for agentic/scripts/content_issue.py, against an in-memory GitHub and a tmp channel workspace."""

import copy
import itertools
import json

import content_issue as ci
import pytest
from github_issues import GitHubError
from test_factory_issue import FakeGitHub as FactoryFakeGitHub
from test_youtube_channel import music_workspace, workspace

LABEL = "channel:example-lab"


class FakeGitHub(FactoryFakeGitHub):
    """The factory fake plus GitHub sub-issues."""

    def __init__(self):
        super().__init__()
        self.sub_issues = {}  # parent number -> child numbers
        self.edits = []  # (added labels, removed labels) of each edit, in call order
        self.outage = False  # True: every edit that removes a label fails, as in a GitHub outage
        self.body_failures = 0  # how many of the next body edits fail, as in a GitHub outage

    def edit(self, number, body=None, title=None, add=None, remove=None):
        if remove and self.outage:
            raise GitHubError("gh issue edit: HTTP 503")
        if body is not None and self.body_failures:
            self.body_failures -= 1
            raise GitHubError("gh issue edit: HTTP 503")
        self.edits.append((add or [], remove or []))
        super().edit(number, body=body, title=title, add=add, remove=remove)

    def add_sub_issue(self, parent, child):
        self.sub_issues.setdefault(parent, []).append(child)

    def all_issues(self, labels):
        return [copy.deepcopy(i) for i in self.issues.values() if set(labels) <= set(i["labels"])]


@pytest.fixture
def gh():
    return FakeGitHub()


@pytest.fixture
def channel(tmp_path):
    return workspace(tmp_path)


def run(gh, root, *argv):
    return ci.main(list(argv), gh=gh, root=root)


# new


def test_new_files_a_long_form_video_at_idea_with_its_folder(gh, tmp_path, channel):
    brief = tmp_path / "brief.md"
    brief.write_text("Testers ask what the AI skipped.\n")
    code = run(
        gh, tmp_path, "new", "example", "--type", "long-form", "--title", "What AI skips", "--brief-file", str(brief)
    )
    assert code == 0
    issue = gh.issues[1]
    assert issue["title"] == "What AI skips"
    assert sorted(issue["labels"]) == sorted(["kind:youtube", LABEL, "content-type:long-form", "youtube-stage:idea"])
    assert issue["body"] == "## Brief\n\n> Testers ask what the AI skipped.\n"
    assert issue["comments"] == ["YouTube: filed for channel `example`; stage `idea`."]
    assert (channel / "videos" / "1").is_dir()


def test_new_creates_the_content_labels_and_the_channel_label_on_demand(gh, tmp_path, channel):
    gh.repo_labels["needs:owner"] = ("b60205", "The factory is waiting for the owner")
    assert run(gh, tmp_path, "new", "example", "--type", "short", "--title", "A Short") == 0
    assert gh.repo_labels[LABEL] == ("006b75", "YouTube channel: Example Lab")
    assert gh.repo_labels["kind:youtube"][0] == "ff0000"
    assert {f"youtube-stage:{s}" for s in ci.load_config(ci.CONFIG, ci.FACTORY_CONFIG).stages} <= set(gh.repo_labels)
    assert gh.repo_labels["needs:owner"] == ("b60205", "The factory is waiting for the owner")
    assert gh.issues[1]["body"] == "## Brief\n\n> (empty)\n"


def test_new_refuses_an_invalid_channel_and_files_nothing(gh, tmp_path):
    workspace(tmp_path, guide=False)
    assert run(gh, tmp_path, "new", "example", "--type", "long-form", "--title", "No guide") == 2
    assert gh.issues == {}
    assert gh.repo_labels == {}


# stage and gate


def video(gh, number, stage="idea", kind="long-form", label=LABEL, body="## Brief\n\n> An idea.\n", comments=()):
    labels = ["kind:youtube", label, f"content-type:{kind}", f"youtube-stage:{stage}"]
    gh.add(number, title=f"Video {number}", body=body, labels=labels, comments=comments)


def stage_of(gh, number):
    return [label for label in gh.issues[number]["labels"] if label.startswith("youtube-stage:")]


def test_stage_moves_one_stage_forward_with_a_comment(gh, tmp_path):
    video(gh, 5, stage="research")
    assert run(gh, tmp_path, "stage", "5", "script") == 0
    assert stage_of(gh, 5) == ["youtube-stage:script"]
    assert gh.issues[5]["comments"] == ["YouTube: stage `research` -> `script`."]


def test_stage_adds_the_new_stage_label_before_removing_the_old_one(gh, tmp_path):
    video(gh, 5, stage="idea", comments=["YouTube: gate 1 approved."])
    gh.issues[5]["labels"].append("needs:owner")
    assert run(gh, tmp_path, "stage", "5", "research") == 0
    assert gh.edits == [(["youtube-stage:research"], []), ([], ["youtube-stage:idea", "needs:owner"])]


def test_stage_in_an_outage_leaves_two_stage_labels_never_none(gh, tmp_path):
    video(gh, 5, stage="research")
    gh.outage = True
    assert run(gh, tmp_path, "stage", "5", "script") == 1
    assert sorted(stage_of(gh, 5)) == ["youtube-stage:research", "youtube-stage:script"]
    assert gh.issues[5]["comments"] == []


@pytest.mark.parametrize(
    ("current", "target"),
    [("research", "demo"), ("script", "research"), ("script", "script"), ("research", "ready")],
)
def test_stage_refuses_skips_and_backward_moves(gh, tmp_path, current, target):
    video(gh, 5, stage=current)
    assert run(gh, tmp_path, "stage", "5", target) == 3
    assert stage_of(gh, 5) == [f"youtube-stage:{current}"]
    assert gh.issues[5]["comments"] == []


@pytest.mark.parametrize(
    ("gate", "current", "target"), [(1, "idea", "research"), (2, "demo", "recording"), (3, "review", "ready")]
)
def test_stage_refuses_to_pass_a_gate_without_the_owners_recorded_yes(gh, tmp_path, gate, current, target):
    video(gh, 5, stage=current, comments=[f"YouTube: gate {gate % 3 + 1} approved."])
    assert run(gh, tmp_path, "stage", "5", target) == 3
    assert stage_of(gh, 5) == [f"youtube-stage:{current}"]


def test_gate_approval_records_the_owners_yes_and_lets_the_video_pass(gh, tmp_path):
    video(gh, 5, stage="idea")
    gh.issues[5]["labels"].append("needs:owner")
    assert run(gh, tmp_path, "gate", "5", "1", "--approve") == 0
    assert gh.issues[5]["comments"] == ["YouTube: gate 1 approved."]
    assert "needs:owner" not in gh.issues[5]["labels"]
    assert run(gh, tmp_path, "stage", "5", "research") == 0
    assert stage_of(gh, 5) == ["youtube-stage:research"]


# repair (AC15)

MOVED = ["YouTube: gate 1 approved.", "YouTube: stage `idea` -> `research`."]


def labelled(gh, number, stages, comments=MOVED):
    video(gh, number, stage="idea", comments=comments)
    gh.issues[number]["labels"] = [x for x in gh.issues[number]["labels"] if not x.startswith("youtube-stage:")]
    gh.issues[number]["labels"] += [f"youtube-stage:{s}" for s in stages]


def test_repair_sets_the_stage_label_on_a_video_left_with_none(gh, tmp_path):
    labelled(gh, 5, [])
    assert run(gh, tmp_path, "repair", "5", "research") == 0
    assert stage_of(gh, 5) == ["youtube-stage:research"]
    assert gh.issues[5]["comments"] == [*MOVED, "YouTube: stage repaired to `research`."]


def test_repair_keeps_only_the_named_stage_adding_it_before_removing_the_others(gh, tmp_path):
    labelled(gh, 5, ["research", "script"])
    gh.issues[5]["labels"].append("needs:owner")
    assert run(gh, tmp_path, "repair", "5", "script") == 0
    assert stage_of(gh, 5) == ["youtube-stage:script"]
    assert "needs:owner" not in gh.issues[5]["labels"]
    assert gh.edits == [(["youtube-stage:script"], []), ([], ["youtube-stage:research", "needs:owner"])]
    assert gh.issues[5]["comments"][-1] == "YouTube: stage repaired to `script`."


def test_repair_back_to_the_recorded_stage_keeps_the_owners_wait(gh, tmp_path):
    labelled(gh, 5, ["research", "script"])
    gh.issues[5]["labels"].append("needs:owner")
    assert run(gh, tmp_path, "repair", "5", "research") == 0
    assert stage_of(gh, 5) == ["youtube-stage:research"]
    assert "needs:owner" in gh.issues[5]["labels"]


def test_repair_reads_the_stage_recorded_by_an_earlier_repair(gh, tmp_path):
    labelled(gh, 5, [], comments=[*MOVED, "YouTube: stage repaired to `script`."])
    assert run(gh, tmp_path, "repair", "5", "demo") == 0
    assert stage_of(gh, 5) == ["youtube-stage:demo"]


@pytest.mark.parametrize(
    ("comments", "target"),
    [
        (MOVED, "demo"),  # skips script
        (MOVED, "idea"),  # moves back
        (["YouTube: filed for channel `example`; stage `idea`."], "research"),  # gate 1 not approved
        ([], "research"),  # nothing recorded: the first stage, gate 1 not approved
    ],
)
def test_repair_refuses_a_stage_that_stage_would_not_allow(gh, tmp_path, comments, target):
    labelled(gh, 5, [], comments=comments)
    assert run(gh, tmp_path, "repair", "5", target) == 3
    assert stage_of(gh, 5) == []
    assert gh.issues[5]["comments"] == comments


def test_repair_refuses_a_video_with_exactly_one_stage_label_and_points_to_stage(gh, tmp_path, capsys):
    video(gh, 5, stage="research")
    assert run(gh, tmp_path, "repair", "5", "research") == 3
    assert "'stage'" in capsys.readouterr().err
    assert gh.edits == []
    assert gh.issues[5]["comments"] == []


def test_repair_rejects_an_unknown_stage_and_refuses_an_issue_that_is_not_a_video(gh, tmp_path):
    labelled(gh, 5, [])
    assert run(gh, tmp_path, "repair", "5", "publish") == 2
    gh.add(6, labels=["kind:factory", "stage:build"])
    assert run(gh, tmp_path, "repair", "6", "research") == 3
    assert gh.edits == []


# Gate 2 citations (AC17)

FILED = "YouTube: filed for channel `example`; stage `idea`."
URL = "https://www.satisfice.com/blog/archives/856"
QUOTE = "Checking is the mechanistic process of verifying propositions about the product"


def cited(claim_id="C1", **fields):
    """A claim as evidence.py leaves it once its quote was found on the live page."""
    claim = {"id": claim_id, "claim": "A check verifies propositions.", "url": URL, "quote": QUOTE}
    return (
        claim
        | {"link": ci.evidence.fragment_link(URL, QUOTE), "found": True, "checked": "2026-10-23T09:30:00+00:00"}
        | fields
    )


def citations(channel, claims, number=5):
    folder = channel / "videos" / str(number)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "citations.json").write_text(json.dumps(claims))


def test_gate_2_approves_a_video_whose_every_claim_was_found(gh, tmp_path, channel):
    video(gh, 5, stage="demo", comments=[FILED])
    citations(channel, [cited("C1"), cited("C2")])
    assert run(gh, tmp_path, "gate", "5", "2", "--approve") == 0
    assert gh.issues[5]["comments"] == [FILED, "YouTube: gate 2 approved."]
    assert run(gh, tmp_path, "stage", "5", "recording") == 0


@pytest.mark.parametrize(
    ("claims", "named"),
    [
        ([cited("C1"), cited("C2", found=False)], ["C2: quote not found on " + URL]),
        ([cited("C1", found=False, error="HTTP 404")], ["C1: quote not found on " + URL + " (HTTP 404)"]),
        (
            [{k: v for k, v in cited("C1").items() if k not in ("found", "checked", "link")}, cited("C2")],
            ["C1: never checked"],
        ),
        ([cited("C1", quote=QUOTE + " and more")], ["C1: url or quote changed since checked"]),
        ([cited("C1"), cited("C1")], ["C1: id: used by more than one claim"]),
        ([], ["citations.json: must be a non-empty list of claims"]),
    ],
)
def test_gate_2_refuses_a_claim_not_found_and_names_it(gh, tmp_path, channel, capsys, claims, named):
    video(gh, 5, stage="demo", comments=[FILED])
    citations(channel, claims)
    assert run(gh, tmp_path, "gate", "5", "2", "--approve") == 3
    err = capsys.readouterr().err
    assert all(problem in err for problem in named)
    assert gh.issues[5]["comments"] == [FILED]


@pytest.mark.parametrize("text", [None, "{not json"])
def test_gate_2_refuses_missing_or_unreadable_citations(gh, tmp_path, channel, capsys, text):
    video(gh, 5, stage="demo", comments=[FILED])
    if text is not None:
        (channel / "videos" / "5").mkdir(parents=True)
        (channel / "videos" / "5" / "citations.json").write_text(text)
    assert run(gh, tmp_path, "gate", "5", "2", "--approve") == 3
    assert "videos/5/citations.json" in capsys.readouterr().err
    assert gh.issues[5]["comments"] == [FILED]


def test_gate_2_refuses_a_video_whose_channel_is_unknown(gh, tmp_path, channel, capsys):
    video(gh, 5, stage="demo")
    citations(channel, [cited()])
    assert run(gh, tmp_path, "gate", "5", "2", "--approve") == 3
    assert "filed for channel" in capsys.readouterr().err
    video(gh, 6, stage="demo", label="channel:other-lab", comments=[FILED])
    citations(channel, [cited()], number=6)
    assert run(gh, tmp_path, "gate", "6", "2", "--approve") == 3
    assert "channel:other-lab" in capsys.readouterr().err


def test_gate_2_request_needs_no_citations(gh, tmp_path, channel):
    video(gh, 5, stage="demo", comments=[FILED])
    assert run(gh, tmp_path, "gate", "5", "2", "--request") == 0
    assert "needs:owner" in gh.issues[5]["labels"]


def test_gate_refuses_an_approval_away_from_its_stage(gh, tmp_path):
    video(gh, 5, stage="script")
    assert run(gh, tmp_path, "gate", "5", "2", "--approve") == 3
    assert gh.issues[5]["comments"] == []


def test_gate_request_marks_the_video_waiting_for_the_owner(gh, tmp_path):
    video(gh, 5, stage="idea")
    assert run(gh, tmp_path, "gate", "5", "1", "--request") == 0
    assert "needs:owner" in gh.issues[5]["labels"]
    assert gh.issues[5]["comments"] == ["YouTube: gate 1 needs the owner."]


def test_stage_and_gate_refuse_an_issue_that_is_not_a_video(gh, tmp_path):
    gh.add(5, labels=["kind:factory", "stage:build"])
    assert run(gh, tmp_path, "stage", "5", "research") == 3
    assert run(gh, tmp_path, "gate", "5", "1", "--approve") == 3
    assert gh.issues[5]["comments"] == []


@pytest.mark.parametrize("argv", [["stage", "5", "publish"], ["gate", "5", "4", "--approve"]])
def test_stage_and_gate_reject_an_unknown_stage_or_gate(gh, tmp_path, argv):
    video(gh, 5, stage="idea")
    assert run(gh, tmp_path, *argv) == 2


# Shorts


def test_new_short_cut_from_a_long_form_is_its_sub_issue_and_links_it(gh, tmp_path, channel):
    video(gh, 3, stage="editing")
    assert run(gh, tmp_path, "new", "example", "--type", "short", "--title", "Cut", "--parent", "3") == 0
    assert gh.sub_issues == {3: [4]}
    assert "content-type:short" in gh.issues[4]["labels"]
    assert gh.issues[4]["body"] == "## Brief\n\nCut from long-form #3.\n\n> (empty)\n"
    assert (channel / "videos" / "4").is_dir()


def test_new_independent_short_is_standalone_and_links_its_related_long_form(gh, tmp_path, channel):
    video(gh, 3, stage="ready")
    assert run(gh, tmp_path, "new", "example", "--type", "short", "--title", "Own", "--related", "3") == 0
    assert gh.sub_issues == {}
    assert gh.issues[4]["body"] == "## Brief\n\nRelated long-form: #3.\n\n> (empty)\n"


@pytest.mark.parametrize(
    "parent",
    [
        {"kind": "short"},
        {"label": "channel:other-lab"},
    ],
)
@pytest.mark.parametrize("flag", ["--parent", "--related"])
def test_new_short_refuses_a_link_to_anything_but_a_long_form_of_its_channel(gh, tmp_path, channel, parent, flag):
    video(gh, 3, **parent)
    assert run(gh, tmp_path, "new", "example", "--type", "short", "--title", "Cut", flag, "3") == 3
    assert list(gh.issues) == [3]
    assert gh.sub_issues == {}


def test_new_short_refuses_a_factory_issue_as_its_long_form(gh, tmp_path, channel):
    gh.add(3, labels=["kind:factory", "stage:build"])
    assert run(gh, tmp_path, "new", "example", "--type", "short", "--title", "Cut", "--parent", "3") == 3
    assert list(gh.issues) == [3]


def test_new_long_form_rejects_a_long_form_link(gh, tmp_path, channel):
    video(gh, 3)
    assert run(gh, tmp_path, "new", "example", "--type", "long-form", "--title", "Two", "--parent", "3") == 2
    assert list(gh.issues) == [3]


# status


def status(gh, root, capsys, *argv):
    assert run(gh, root, "status", *argv) == 0
    return json.loads(capsys.readouterr().out)


def test_status_resumes_a_video_at_its_stage(gh, tmp_path, capsys, channel):
    video(gh, 3)
    video(gh, 4, stage="idea", kind="short", body="## Brief\n\nCut from long-form #3.\n\n> A cut.\n")
    gh.issues[4]["labels"].append("needs:owner")
    assert status(gh, tmp_path, capsys, "4", "--channel", "example") == {
        "number": 4,
        "title": "Video 4",
        "state": "OPEN",
        "channel": "example-lab",
        "type": "short",
        "stage": "idea",
        "next": "research",
        "gate": 1,
        "approved": [],
        "waiting": True,
        "long_form": 3,
        "parent": 3,
        "tracker": None,
        "folder": "videos/4",
    }


def test_status_shows_an_approved_gate_and_a_related_long_form(gh, tmp_path, capsys):
    body = "## Brief\n\nRelated long-form: #3.\n\n> Own.\n"
    video(gh, 4, stage="idea", kind="short", body=body, comments=["YouTube: gate 1 approved."])
    row = status(gh, tmp_path, capsys, "4")
    assert (row["gate"], row["approved"], row["waiting"]) == (None, [1], False)
    assert (row["long_form"], row["parent"]) == (3, None)


def test_status_refuses_a_video_of_another_channel(gh, tmp_path, channel):
    video(gh, 4, label="channel:other-lab")
    assert run(gh, tmp_path, "status", "4", "--channel", "example") == 3


def test_status_lists_the_channels_open_videos_waiting_for_the_owner_first(gh, tmp_path, capsys, channel):
    video(gh, 1, stage="script")
    video(gh, 2, stage="idea")
    video(gh, 3, stage="review")
    video(gh, 4, stage="demo", label="channel:other-lab")
    gh.add(5, labels=["kind:factory", "stage:build", "needs:owner"])
    gh.issues[2]["labels"].append("needs:owner")
    rows = status(gh, tmp_path, capsys, "--channel", "example")
    assert [row["number"] for row in rows] == [2, 3, 1]
    assert rows[0] == {"number": 2, "title": "Video 2", "type": "long-form", "stage": "idea", "waiting": True}


def test_gate_request_after_the_approval_changes_nothing(gh, tmp_path):
    video(gh, 5, stage="idea", comments=["YouTube: gate 1 approved."])
    assert run(gh, tmp_path, "gate", "5", "1", "--request") == 0
    assert "needs:owner" not in gh.issues[5]["labels"]
    assert gh.issues[5]["comments"] == ["YouTube: gate 1 approved."]


def test_config_holds_the_agreed_stages_and_gates():
    config = ci.load_config(ci.CONFIG, ci.FACTORY_CONFIG)
    assert config.stages == [
        "idea", "research", "script", "demo", "recording", "editing", "packaging", "review", "ready"
    ]  # fmt: skip
    assert config.gates == {1: "idea", 2: "demo", 3: "review"}
    for kind in ("long-form", "short"):
        assert config.path(kind) == ci.StagePath(config.stages, config.gates)


# track (AC12)


TRACK_STAGES = ["idea", "recording", "editing", "packaging", "review", "ready"]


def test_config_holds_the_track_path_and_its_gates():
    path = ci.load_config(ci.CONFIG, ci.FACTORY_CONFIG).path("track")
    assert path.stages == TRACK_STAGES
    assert path.gates == {1: "idea", 2: "recording", 3: "review"}


def test_new_files_a_track_at_idea_with_its_folder(gh, tmp_path, channel):
    assert run(gh, tmp_path, "new", "example", "--type", "track", "--title", "Night drive") == 0
    assert sorted(gh.issues[1]["labels"]) == sorted(["kind:youtube", LABEL, "content-type:track", "youtube-stage:idea"])
    assert gh.repo_labels["content-type:track"][0] == "f9e79f"
    assert (channel / "videos" / "1").is_dir()


def test_track_moves_through_its_stages_past_each_approved_gate(gh, tmp_path, channel):
    video(gh, 5, kind="track", comments=[FILED])
    for current, target in itertools.pairwise(TRACK_STAGES):
        gate = {"idea": 1, "recording": 2, "review": 3}.get(current)
        if gate:
            assert run(gh, tmp_path, "stage", "5", target) == 3  # refused past the unapproved gate
            assert stage_of(gh, 5) == [f"youtube-stage:{current}"]
            assert run(gh, tmp_path, "gate", "5", str(gate), "--approve") == 0  # no citations needed
        assert run(gh, tmp_path, "stage", "5", target) == 0
        assert stage_of(gh, 5) == [f"youtube-stage:{target}"]
    moves = [c for c in gh.issues[5]["comments"] if "->" in c]
    assert moves == [f"YouTube: stage `{a}` -> `{b}`." for a, b in itertools.pairwise(TRACK_STAGES)]


@pytest.mark.parametrize("target", ["research", "script", "demo"])
def test_track_never_goes_through_research_script_or_demo(gh, tmp_path, target):
    video(gh, 5, kind="track", comments=["YouTube: gate 1 approved."])
    assert run(gh, tmp_path, "stage", "5", target) == 3
    labelled(gh, 6, [], comments=["YouTube: gate 1 approved."])
    gh.issues[6]["labels"] = [x.replace("long-form", "track") for x in gh.issues[6]["labels"]]
    assert run(gh, tmp_path, "repair", "6", target) == 3
    assert stage_of(gh, 5) == ["youtube-stage:idea"]
    assert stage_of(gh, 6) == []


def test_track_gate_2_is_decided_at_recording_not_demo(gh, tmp_path):
    video(gh, 5, kind="track", stage="demo")
    assert run(gh, tmp_path, "gate", "5", "2", "--approve") == 3
    video(gh, 6, kind="track", stage="recording")
    assert run(gh, tmp_path, "gate", "6", "2", "--request") == 0
    assert "needs:owner" in gh.issues[6]["labels"]


def test_status_resumes_a_track_on_its_own_path(gh, tmp_path, capsys):
    video(gh, 5, kind="track", comments=["YouTube: gate 1 approved."])
    row = status(gh, tmp_path, capsys, "5")
    assert (row["type"], row["stage"], row["next"], row["gate"]) == ("track", "idea", "recording", None)
    video(gh, 6, kind="track", stage="recording")
    row = status(gh, tmp_path, capsys, "6")
    assert (row["next"], row["gate"]) == ("editing", 2)


def test_status_lists_tracks_with_the_channels_videos(gh, tmp_path, capsys, channel):
    video(gh, 1, stage="script")
    video(gh, 2, kind="track", stage="recording")
    rows = status(gh, tmp_path, capsys, "--channel", "example")
    assert [(row["number"], row["type"]) for row in rows] == [(2, "track"), (1, "long-form")]


def test_config_refuses_a_type_gate_on_a_stage_the_type_skips(tmp_path):
    text = ci.CONFIG.read_text().replace("2: recording", "2: demo", 1)
    config = tmp_path / "content.yaml"
    config.write_text(text)
    with pytest.raises(ci.Error, match="track"):
        ci.load_config(config, ci.FACTORY_CONFIG)


def test_config_refuses_a_type_with_an_empty_gates_map(tmp_path):
    text = ci.CONFIG.read_text()
    start = text.index("    gates:\n      1: idea")
    text = text[:start] + "    gates: {}\n" + text[text.index("\n\n", start) + 1 :]
    config = tmp_path / "content.yaml"
    config.write_text(text)
    with pytest.raises(ci.Error, match="types.track needs at least one gate"):
        ci.load_config(config, ci.FACTORY_CONFIG)


# hours


def test_hours_accumulates_the_owners_hours_per_stage_in_the_hours_table(gh, tmp_path):
    video(gh, 5, stage="script")
    assert run(gh, tmp_path, "hours", "5", "--stage", "research", "--hours", "0.5", "--date", "2026-10-26") == 0
    assert run(gh, tmp_path, "hours", "5", "--stage", "idea", "--hours", "1.5", "--date", "2026-10-26") == 0
    assert run(gh, tmp_path, "hours", "5", "--stage", "idea", "--hours", "1", "--date", "2026-10-27") == 0
    assert gh.issues[5]["body"] == (
        "## Brief\n\n> An idea.\n\n"
        "## Hours\n\n"
        "| Stage | Hours | Last logged |\n|---|---|---|\n"
        "| idea | 2.5 | 2026-10-27 |\n"
        "| research | 0.5 | 2026-10-26 |\n"
    )
    assert gh.issues[5]["comments"] == [
        "YouTube: hours `research` +0.5 on 2026-10-26.",
        "YouTube: hours `idea` +1.5 on 2026-10-26.",
        "YouTube: hours `idea` +1 on 2026-10-27.",
    ]


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        (["--stage", "publish", "--hours", "1"], 2),
        (["--stage", "idea", "--hours", "0"], 2),
        (["--stage", "idea", "--hours", "-1"], 2),
        (["--stage", "idea", "--hours", "two"], 2),
        (["--stage", "idea", "--hours", "nan"], 2),
        (["--stage", "idea", "--hours", "0.001"], 2),
        (["--stage", "idea", "--hours", "1", "--date", "2026-13-01"], 2),
    ],
)
def test_hours_rejects_an_unknown_stage_bad_hours_or_a_bad_date(gh, tmp_path, argv, code):
    video(gh, 5)
    assert run(gh, tmp_path, "hours", "5", *argv) == code
    assert gh.issues[5]["body"] == "## Brief\n\n> An idea.\n"
    assert gh.issues[5]["comments"] == []


@pytest.mark.parametrize("stage", ["research", "script", "demo"])
def test_hours_refuses_a_stage_outside_the_issues_own_type_path(gh, tmp_path, capsys, stage):
    video(gh, 5, kind="track")
    assert run(gh, tmp_path, "hours", "5", "--stage", stage, "--hours", "1", "--date", "2026-10-26") == 3
    assert f"a track has no {stage} stage" in capsys.readouterr().err
    assert gh.issues[5]["body"] == "## Brief\n\n> An idea.\n"
    assert gh.issues[5]["comments"] == []


@pytest.mark.parametrize(
    ("kind", "stage"),
    [("track", s) for s in ("idea", "recording", "editing", "packaging", "review", "ready")]
    + [("long-form", "demo"), ("short", "research")],
)
def test_hours_accepts_every_stage_of_the_issues_own_type_path(gh, tmp_path, kind, stage):
    video(gh, 5, kind=kind)
    assert run(gh, tmp_path, "hours", "5", "--stage", stage, "--hours", "1", "--date", "2026-10-26") == 0
    assert gh.issues[5]["comments"] == [f"YouTube: hours `{stage}` +1 on 2026-10-26."]


def test_hours_retries_a_failed_hours_table_edit_once(gh, tmp_path):
    video(gh, 5)
    gh.body_failures = 1
    assert run(gh, tmp_path, "hours", "5", "--stage", "idea", "--hours", "1", "--date", "2026-10-26") == 0
    assert gh.issues[5]["body"].endswith("| idea | 1 | 2026-10-26 |\n")
    assert gh.issues[5]["comments"] == ["YouTube: hours `idea` +1 on 2026-10-26."]


def test_hours_reports_a_second_failed_hours_table_edit(gh, tmp_path, capsys):
    video(gh, 5)
    gh.body_failures = 2
    assert run(gh, tmp_path, "hours", "5", "--stage", "idea", "--hours", "1", "--date", "2026-10-26") == 1
    assert "hours logged, but the Hours table failed; the next entry rebuilds it:" in capsys.readouterr().err
    assert gh.issues[5]["body"] == "## Brief\n\n> An idea.\n"
    assert gh.issues[5]["comments"] == ["YouTube: hours `idea` +1 on 2026-10-26."]


def test_hours_refuses_an_issue_that_is_not_a_video(gh, tmp_path):
    gh.add(5, labels=["kind:factory", "stage:build"])
    assert run(gh, tmp_path, "hours", "5", "--stage", "idea", "--hours", "1") == 3
    assert gh.issues[5]["comments"] == []


# summary


def hours(stage, h, day):
    return f"YouTube: hours `{stage}` +{h} on {day}."


def pilot_week(gh, extra):
    """Week 2026-W44 (Oct 26 to Nov 1): one long-form and two Shorts, 4.5 hours plus extra on #1."""
    video(gh, 1, stage="editing", comments=[hours("idea", 1, "2026-10-26"), hours("script", extra, "2026-11-01")])
    video(gh, 2, kind="short", comments=[hours("idea", 0.5, "2026-10-25"), hours("script", 1.5, "2026-10-28")])
    video(gh, 3, kind="short", comments=[hours("editing", 2, "2026-10-30"), "YouTube: gate 1 approved."])
    gh.issues[3]["state"] = "CLOSED"
    video(gh, 4, comments=[hours("idea", 1, "2026-11-02")])  # next week
    video(gh, 5, label="channel:other-lab", comments=[hours("idea", 3, "2026-10-27")])


def summary(gh, root, capsys, week="2026-W44"):
    assert run(gh, root, "summary", "--channel", "example", "--week", week) == 0
    return json.loads(capsys.readouterr().out)


def test_summary_reports_a_channels_videos_with_hours_that_week_against_the_budget(gh, tmp_path, capsys, channel):
    pilot_week(gh, extra=0.5)
    assert summary(gh, tmp_path, capsys) == {
        "channel": "example",
        "week": "2026-W44",
        "from": "2026-10-26",
        "to": "2026-11-01",
        "videos": [
            {"number": 1, "title": "Video 1", "type": "long-form", "state": "OPEN", "hours": 1.5},
            {"number": 2, "title": "Video 2", "type": "short", "state": "OPEN", "hours": 1.5},
            {"number": 3, "title": "Video 3", "type": "short", "state": "CLOSED", "hours": 2},
        ],
        "long_form": 1,
        "shorts": 2,
        "cadence": {"long_form": 1, "shorts": 2},
        "hours": 5,
        "budget": 5,
        "verdict": "pass",
        "reasons": [],
    }


@pytest.mark.parametrize(
    ("extra", "total", "verdict", "reasons"),
    [(0.25, 4.75, "pass", []), (0.5, 5, "pass", []), (0.75, 5.25, "fail", ["hours 5.25 over the budget of 5"])],
)
def test_summary_verdict_is_pass_at_most_the_budget(gh, tmp_path, capsys, channel, extra, total, verdict, reasons):
    pilot_week(gh, extra=extra)
    result = summary(gh, tmp_path, capsys)
    assert (result["hours"], result["budget"], result["verdict"], result["reasons"]) == (total, 5, verdict, reasons)


def test_summary_of_a_week_without_hours_reports_no_videos(gh, tmp_path, capsys, channel):
    pilot_week(gh, extra=1)
    result = summary(gh, tmp_path, capsys, week="2026-W40")
    assert (result["videos"], result["long_form"], result["shorts"], result["hours"]) == ([], 0, 0, 0)
    assert result["verdict"] == "fail"
    assert result["reasons"] == ["long-form 0 of the cadence's 1", "Shorts 0 of the cadence's 2"]


def test_summary_verdict_fails_a_week_short_of_the_cadence_within_the_budget(gh, tmp_path, capsys, channel):
    video(gh, 1, comments=[hours("idea", 2, "2026-10-26")])
    video(gh, 2, kind="short", comments=[hours("script", 1, "2026-10-28")])
    result = summary(gh, tmp_path, capsys)
    assert (result["long_form"], result["shorts"], result["hours"], result["budget"]) == (1, 1, 3, 5)
    assert (result["verdict"], result["reasons"]) == ("fail", ["Shorts 1 of the cadence's 2"])


def test_summary_verdict_names_both_a_short_cadence_and_hours_over_the_budget(gh, tmp_path, capsys, channel):
    video(gh, 1, kind="short", comments=[hours("editing", 6, "2026-10-29")])
    result = summary(gh, tmp_path, capsys)
    assert (result["verdict"], result["reasons"]) == (
        "fail",
        ["long-form 0 of the cadence's 1", "Shorts 1 of the cadence's 2", "hours 6 over the budget of 5"],
    )


def test_summary_of_a_music_channel_reports_each_tracks_hours_and_the_total_without_a_verdict(gh, tmp_path, capsys):
    music_workspace(tmp_path)
    label = "channel:example-music"
    video(
        gh, 1, kind="track", label=label, comments=[hours("idea", 1, "2026-10-26"), hours("recording", 2, "2026-10-28")]
    )
    video(gh, 2, kind="track", label=label, comments=[hours("editing", 0.5, "2026-10-30")])
    video(gh, 3, kind="track", label=label, comments=[hours("idea", 1, "2026-11-02")])  # next week
    assert summary(gh, tmp_path, capsys) == {
        "channel": "example",
        "week": "2026-W44",
        "from": "2026-10-26",
        "to": "2026-11-01",
        "videos": [
            {"number": 1, "title": "Video 1", "type": "track", "state": "OPEN", "hours": 3},
            {"number": 2, "title": "Video 2", "type": "track", "state": "OPEN", "hours": 0.5},
        ],
        "hours": 3.5,
    }


@pytest.mark.parametrize("week", ["2026-44", "2026-W54", "W44"])
def test_summary_rejects_a_week_that_is_not_an_iso_week(gh, tmp_path, channel, week):
    assert run(gh, tmp_path, "summary", "--channel", "example", "--week", week) == 2


# feedback tracker


HOURS_BODY = (
    "## Brief\n\n> An idea.\n\n## Hours\n\n| Stage | Hours | Last logged |\n|---|---|---|\n| idea | 1 | 2026-10-26 |\n"
)


def test_tracker_records_the_factory_issue_in_the_body_and_keeps_other_sections(gh, tmp_path, capsys):
    video(gh, 92, stage="review", body=HOURS_BODY)
    gh.add(93, labels=["kind:factory", "stage:triage"])
    assert run(gh, tmp_path, "tracker", "92", "--issue", "93") == 0
    assert gh.issues[92]["body"] == HOURS_BODY + "\n## Feedback tracker\n\nOwner feedback tracked in #93.\n"
    capsys.readouterr()
    assert status(gh, tmp_path, capsys, "92")["tracker"] == 93


def test_tracker_records_the_owners_no_and_replaces_an_earlier_answer(gh, tmp_path, capsys):
    video(gh, 5, body="## Brief\n\n> An idea.\n\n## Feedback tracker\n\nOwner feedback tracked in #93.\n")
    assert run(gh, tmp_path, "tracker", "5", "--declined") == 0
    assert gh.issues[5]["body"] == "## Brief\n\n> An idea.\n\n## Feedback tracker\n\nDeclined by the owner.\n"
    capsys.readouterr()
    assert status(gh, tmp_path, capsys, "5")["tracker"] == "declined"


def test_status_reports_no_tracker_when_the_owner_was_never_asked(gh, tmp_path, capsys):
    video(gh, 5)
    assert status(gh, tmp_path, capsys, "5")["tracker"] is None


@pytest.mark.parametrize("labels", [["kind:youtube", LABEL], []])
def test_tracker_refuses_an_issue_that_is_not_a_factory_issue(gh, tmp_path, labels):
    video(gh, 5)
    gh.add(6, labels=labels)
    assert run(gh, tmp_path, "tracker", "5", "--issue", "6") == 3
    assert gh.issues[5]["body"] == "## Brief\n\n> An idea.\n"


def test_tracker_refuses_an_issue_that_is_not_a_video(gh, tmp_path):
    gh.add(5, labels=["kind:factory", "stage:build"])
    assert run(gh, tmp_path, "tracker", "5", "--declined") == 3
