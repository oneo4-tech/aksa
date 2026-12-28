"""Tests for the scan-video-ideas skill's scripts/competition.py, with a fake YouTube API."""

import datetime
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest
import yaml
import youtube_channel as yc

# A script serving one skill stays in the skill (components.md), outside the pytest pythonpath.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentic/skills/content/scan-video-ideas/scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agentic/skills/content/design-thumbnail/scripts"))
import competition
import thumbnail

TODAY = datetime.date(2026, 10, 23)
KEY = "fake-key-not-real"

CHANNEL = {
    "name": "Example Lab",
    "url": "https://example.com/channel/example-lab",
    "voice": {"id": "Puck", "style": "warm", "pace": 0.92},
    "palette": {"background": "#000000", "syntax": "#FF3B3B", "name": "#FFFFFF", "suffix": "#00E5FF"},
    "loudness": {"lufs": -14, "true_peak": -1.0},
    "music_db": -24,
    "cadence": {"long_form_per_week": 1, "shorts_per_week": 2, "owner_hours_per_week": 5},
    "labels": {"channel": "channel:example-lab"},
    "pronunciation": {},
    "banned_phrases": [],
    "title_max": 60,
    "demos": {"repo": "example-org/example-demos", "path": "example-demos"},
    "thumbnail": {"art_style": "3D clay render"},
    "branding": {"wordmarks": ["testlab"], "tagline": "How testers think", "subline": "weekly"},
}

SCORES = {"lens": 5, "proof": 5, "freshness": 5, "audience_pull": 5, "distinctness": 5, "effort": 5}

CARD = {
    "title": "Your AI Wrote Checks, Not Tests",
    "pillar": "Testing AI",
    "concept": "A passing check can miss what matters",
    "example": "Coupon discount in a checkout service",
    "claim": "AI writes great unit tests",
    "tester_question": "Can any of these tests fail for a reason that matters?",
    "proof": "Mutation run on AI-written tests",
    "format": "long-form",
    "hook": "evergreen",
    "sources": ["https://example.com/testing-vs-checking"],
    "risks": ["accuracy of mutation numbers"],
    "scores": SCORES,
    "query": "AI generated unit tests mutation testing",
    "anchors": [["unit test"], ["ai", "llm"]],
    "title_options": ["Your AI Wrote Checks, Not Tests", "Would a Tester Trust These AI Tests?"],
    "thumbnail": {"layout": "face-off", "texts": ["Checks or tests?", "Trust these tests?"], "art": "a clay robot"},
}

TOPICAL = {
    "id": "topical1",
    "snippet": {
        "title": "Are AI unit tests any good?",
        "description": "We run mutation testing on LLM output.",
        "channelTitle": "Some Channel",
        "publishedAt": "2026-10-13T10:00:00Z",
    },
    "statistics": {"viewCount": "1000"},
    "contentDetails": {"duration": "PT8M30S"},
}
OFF_TOPIC = {
    "id": "offtopic1",
    "snippet": {
        "title": "Unit test maintainability in Java",
        "description": "x" * 400 + " written with AI",  # the anchor is past the description start
        "channelTitle": "Other Channel",
        "publishedAt": "2026-01-01T00:00:00Z",
    },
    "statistics": {"viewCount": "50000"},
    "contentDetails": {"duration": "PT1H2M"},
}


class FakeYouTube:
    """Answers search and videos calls and records each one."""

    def __init__(self, items=(TOPICAL, OFF_TOPIC)):
        self.items = list(items)
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, endpoint, params):
        self.calls.append((endpoint, params))
        if endpoint == "search":
            return {"items": [{"id": {"videoId": item["id"]}} for item in self.items]}
        return {"items": self.items}

    def count(self, endpoint):
        return sum(1 for name, _ in self.calls if name == endpoint)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv(competition.KEY_VARIABLE, KEY)
    path = tmp_path / ".projects" / "content" / "yt-example"
    path.mkdir(parents=True)
    (path / "channel.yaml").write_text(yaml.safe_dump(CHANNEL))
    (path / "style-guide.md").write_text("".join(f"## {s}\n\nRules.\n\n" for s in yc.SECTIONS))
    return tmp_path


def write_card(root, card=CARD, name="card.json"):
    path = root / name
    path.write_text(json.dumps(card))
    return path


def run(root, card_path, http, today=TODAY, extra=()):
    return competition.main(["example", str(card_path), *extra], http=http, root=root, today=today)


def output(capsys):
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("field", competition.REQUIRED)
def test_card_missing_a_required_field_is_refused_naming_it(root, capsys, field):
    card = {k: v for k, v in CARD.items() if k != field}
    fake = FakeYouTube()
    assert run(root, write_card(root, card), fake) == 2
    assert field in capsys.readouterr().err
    assert fake.calls == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("pillar", "  "),
        ("format", "series"),
        ("sources", []),
        ("sources", ["not a link"]),
        ("risks", []),
        ("anchors", [[]]),
        ("scores", {**SCORES, "lens": 6}),
        ("scores", {k: v for k, v in SCORES.items() if k != "effort"}),
        ("title_options", ["Your AI Wrote Checks, Not Tests"]),
        ("title_options", ["Your AI Wrote Checks, Not Tests", "B?", "C?", "D?"]),
        ("title_options", ["Another Title Entirely", "Would a Tester Trust These AI Tests?"]),
        ("title_options", ["Your AI Wrote Checks, Not Tests", "x" * 61]),
        ("title_options", ["Your AI Wrote Checks, Not Tests", "  "]),
        ("thumbnail", "face-off"),
        ("thumbnail", {"texts": ["Checks or tests?"]}),
        ("thumbnail", {"layout": "collage", "texts": ["Checks or tests?"]}),
        ("thumbnail", {"layout": "split", "texts": []}),
        ("thumbnail", {"layout": "split", "texts": ["One?"]}),
        ("thumbnail", {"layout": "split", "texts": ["Far too many words here?"]}),
        ("thumbnail", {"layout": "split", "texts": ["Two words?", "Two words?", "Two words?", "Two words?"]}),
        ("thumbnail", {"layout": "split", "texts": ["Two words?"], "art": " "}),
    ],
)
def test_card_with_an_invalid_field_is_refused_naming_it(root, capsys, field, value):
    assert run(root, write_card(root, {**CARD, field: value}), FakeYouTube()) == 2
    assert field in capsys.readouterr().err


@pytest.mark.parametrize(
    ("scores", "total", "parked"),
    [
        (SCORES, 65, False),
        ({k: 1 for k in SCORES}, 13, True),
        ({"lens": 5, "proof": 4, "freshness": 3, "audience_pull": 2, "distinctness": 1, "effort": 5}, 44, False),
        ({k: 3 for k in SCORES}, 39, True),
        ({**{k: 3 for k in SCORES}, "effort": 4}, 40, False),
    ],
)
def test_score_weights_each_factor_out_of_65_and_parks_under_40(root, capsys, scores, total, parked):
    assert run(root, write_card(root, {**CARD, "scores": scores}), FakeYouTube()) == 0
    score = output(capsys)["score"]
    assert (score["total"], score["max"], score["parked"]) == (total, 65, parked)


def test_relevance_filter_keeps_topical_videos_and_drops_off_topic_ones(root, capsys):
    assert run(root, write_card(root), FakeYouTube()) == 0
    videos = output(capsys)["videos"]
    assert [v["url"] for v in videos] == ["https://www.youtube.com/watch?v=topical1"]
    assert videos[0] == {
        "title": "Are AI unit tests any good?",
        "channel": "Some Channel",
        "url": "https://www.youtube.com/watch?v=topical1",
        "published": "2026-10-13",
        "views": 1000,
        "views_per_day": 100.0,
        "minutes": 8.5,
    }


def test_search_asks_for_videos_and_passes_the_key(root, capsys):
    fake = FakeYouTube()
    run(root, write_card(root), fake)
    endpoint, params = fake.calls[0]
    assert (endpoint, params["type"], params["q"], params["key"]) == ("search", "video", CARD["query"], KEY)
    assert fake.calls[1][0] == "videos"
    assert fake.calls[1][1]["id"] == "topical1,offtopic1"


def test_cached_query_is_not_searched_again_the_same_day(root, capsys):
    fake = FakeYouTube()
    card = write_card(root)
    assert run(root, card, fake) == 0
    first = output(capsys)
    assert run(root, card, fake) == 0
    assert (fake.count("search"), fake.count("videos")) == (1, 1)
    assert output(capsys)["videos"] == first["videos"]
    assert list((root / ".projects/content/yt-example/research/competition-cache").iterdir())


def test_cached_query_needs_no_key(root, capsys, monkeypatch):
    card = write_card(root)
    run(root, card, FakeYouTube())
    monkeypatch.delenv(competition.KEY_VARIABLE)
    fake = FakeYouTube()
    assert run(root, card, fake) == 0
    assert fake.calls == []


def test_cached_query_is_searched_again_the_next_day(root, capsys):
    fake = FakeYouTube()
    card = write_card(root)
    run(root, card, fake)
    run(root, card, fake, today=TODAY + datetime.timedelta(days=1))
    assert fake.count("search") == 2


def test_another_query_is_searched_on_its_own(root, capsys):
    fake = FakeYouTube()
    run(root, write_card(root), fake)
    run(root, write_card(root, {**CARD, "query": "test oracle"}, "other.json"), fake)
    assert fake.count("search") == 2


def test_queries_sharing_a_slug_keep_their_own_cache(root, capsys):
    fake = FakeYouTube()
    first = write_card(root, {**CARD, "query": "AI unit tests: mutation"}, "a.json")
    second = write_card(root, {**CARD, "query": "ai unit tests mutation"}, "b.json")
    for card in (first, second, first):
        assert run(root, card, fake) == 0
    assert fake.count("search") == 2
    assert len(list((root / ".projects/content/yt-example/research/competition-cache").iterdir())) == 2


def test_missing_key_is_refused_without_calling_youtube(root, capsys, monkeypatch):
    monkeypatch.delenv(competition.KEY_VARIABLE)
    fake = FakeYouTube()
    assert run(root, write_card(root), fake) == 2
    assert competition.KEY_VARIABLE in capsys.readouterr().err
    assert fake.calls == []


def test_api_error_exits_1_without_printing_the_key(root, capsys, monkeypatch):
    def refuse(request, timeout):
        body = io.BytesIO(b'{"error": {"message": "quota exceeded"}}')
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, body)

    monkeypatch.setattr(competition.urllib.request, "urlopen", refuse)
    assert run(root, write_card(root), competition.fetch) == 1
    captured = capsys.readouterr()
    assert "403" in captured.err and "quota exceeded" in captured.err
    assert KEY not in captured.out + captured.err


def test_markdown_card_is_written_next_to_the_card(root, capsys):
    card = write_card(root)
    assert run(root, card, FakeYouTube()) == 0
    text = card.with_suffix(".md").read_text()
    assert CARD["tester_question"] in text
    assert "65 / 65" in text
    assert "https://www.youtube.com/watch?v=topical1" in text
    assert "offtopic1" not in text


def test_markdown_card_shows_the_concept_and_the_example(root, capsys):
    card = write_card(root)
    assert run(root, card, FakeYouTube()) == 0
    text = card.with_suffix(".md").read_text()
    assert f"| Concept | {CARD['concept']} |" in text
    assert f"| Example | {CARD['example']} |" in text


def test_card_with_the_old_rst_concept_field_is_refused_naming_its_replacement(root, capsys):
    # #93 item 3: the channel no longer credits Rapid Software Testing.
    fake = FakeYouTube()
    assert run(root, write_card(root, {**CARD, "rst_concept": "Testing vs checking"}), fake) == 2
    err = capsys.readouterr().err
    assert "rst_concept" in err and "concept" in err and "example" in err
    assert fake.calls == []


def past_card(root, number, **fields):
    folder = root / ".projects/content/yt-example/videos" / str(number)
    folder.mkdir(parents=True)
    path = folder / "idea-card.json"
    path.write_text(json.dumps({**CARD, **fields}))
    return path


def test_markdown_lists_past_videos_sharing_a_concept_or_example_key_word(root, capsys):
    # #93 item 1: #92 was refused at gate 1 for repeating the concept and example of #38, #39, #40.
    past_card(root, 38, concept="Mutation shows which checks matter", example="Pricing rules")
    past_card(root, 40, concept="Tests that fake their collaborator", example="Discount codes for a shop")
    past_card(root, 41, concept="An agent misreads the requirement", example="Dental clinic reminders")
    card = past_card(root, 50)
    assert run(root, card, FakeYouTube()) == 0
    text = card.with_suffix(".md").read_text()
    section = text.split("## Past videos close in concept or example")[1].split("\n## ")[0]
    assert "- #38: Mutation shows which checks matter / Pricing rules" in section
    assert "- #40: Tests that fake their collaborator / Discount codes for a shop" in section
    assert "#41" not in section and "#50" not in section


def test_markdown_names_past_videos_whose_card_has_no_concept_or_example(root, capsys):
    old = {k: v for k, v in CARD.items() if k not in ("concept", "example")}
    folder = root / ".projects/content/yt-example/videos/38"
    folder.mkdir(parents=True)
    (folder / "idea-card.json").write_text(json.dumps(old))
    card = write_card(root)
    assert run(root, card, FakeYouTube()) == 0
    assert "Not compared, no concept or example on their card: #38." in card.with_suffix(".md").read_text()


def test_markdown_says_when_no_past_video_is_close(root, capsys):
    past_card(root, 41, concept="An agent misreads the requirement", example="Dental clinic reminders")
    card = write_card(root)
    assert run(root, card, FakeYouTube()) == 0
    assert "No past video shares a key word" in card.with_suffix(".md").read_text()


def test_invalid_channel_is_refused(root, capsys):
    assert competition.main(["nochannel", str(write_card(root))], http=FakeYouTube(), root=root, today=TODAY) == 2


def test_layouts_are_design_thumbnails_layouts():
    assert competition.LAYOUTS == thumbnail.LAYOUTS


def test_title_option_over_the_channels_title_max_is_refused(root, capsys):
    path = root / ".projects/content/yt-example/channel.yaml"
    path.write_text(yaml.safe_dump({**CHANNEL, "title_max": 32}))
    assert run(root, write_card(root), FakeYouTube()) == 2
    assert "title_options" in capsys.readouterr().err


def test_card_without_art_is_accepted(root, capsys):
    thumb = {"layout": "question", "texts": ["Trust these tests?"]}
    card = write_card(root, {**CARD, "thumbnail": thumb})
    assert run(root, card, FakeYouTube()) == 0
    assert "Art" not in card.with_suffix(".md").read_text().split("## Thumbnail recommendation")[1]


def test_markdown_lists_title_options_recommended_first_with_their_length(root, capsys):
    options = ["Would a Tester Trust These AI Tests?", "Your AI Wrote Checks, Not Tests"]
    card = write_card(root, {**CARD, "title_options": options})
    assert run(root, card, FakeYouTube()) == 0
    section = card.with_suffix(".md").read_text().split("## Title options")[1].split("\n## ")[0]
    assert section.strip().splitlines() == [
        "1. Your AI Wrote Checks, Not Tests (31, recommended)",
        "2. Would a Tester Trust These AI Tests? (36)",
    ]


def test_markdown_shows_the_thumbnail_recommendation(root, capsys):
    card = write_card(root)
    assert run(root, card, FakeYouTube()) == 0
    section = card.with_suffix(".md").read_text().split("## Thumbnail recommendation")[1].split("\n## ")[0]
    assert section.strip().splitlines() == [
        "- Layout: face-off",
        '- Text options: "Checks or tests?" (recommended), "Trust these tests?"',
        "- Art: a clay robot",
    ]


def test_past_videos_sharing_a_plural_es_word_are_listed(root, capsys):
    # #112 AC4: "misses" names "miss", as render drops a plural es after s, x, z, ch, or sh.
    past_card(root, 38, concept="A check that misses the bug", example="Pricing rules")
    card = write_card(root, {**CARD, "concept": "Why the miss stays hidden", "example": "Dental clinic reminders"})
    assert run(root, card, FakeYouTube()) == 0
    assert "- #38: A check that misses the bug / Pricing rules" in card.with_suffix(".md").read_text()


def test_past_videos_sharing_only_generic_words_are_not_listed(root, capsys):
    # #112 AC4: never, cannot, human, agent, video, and code name no topic of their own.
    past_card(root, 38, concept="An agent can never know the human need", example="Video code review")
    card = write_card(
        root, {**CARD, "concept": "Humans cannot trust agents that never ask", "example": "Videos about code"}
    )
    assert run(root, card, FakeYouTube()) == 0
    assert "No past video shares a key word" in card.with_suffix(".md").read_text()
