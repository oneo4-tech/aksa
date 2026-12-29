"""Read and write content issues: the only door to their labels and body.

Usage: uv run agentic/scripts/content_issue.py COMMAND [ARGS]

  new CHANNEL --type long-form|short|track --title TITLE [--brief-file FILE]
      [--parent N | --related N]
                      file a video at stage idea and create its videos/<issue-number>/ folder;
                      a Short cut from long-form N is its sub-issue (--parent), and an
                      independent Short is standalone, linking long-form N (--related)
  stage N STAGE       move a video to its next stage, with a YouTube: comment; adds the new
                      stage label before removing the old, so an outage leaves two, never none
  repair N STAGE      set the one stage label of a video left with none or several: STAGE is
                      added, every other youtube-stage label removed, with a "YouTube: stage
                      repaired to" comment; STAGE must be the stage the comments last recorded
                      or one 'stage' would allow from it; refused for a video with one label
  status [N] [--channel CHANNEL]
                      JSON for one video (stage, next stage, open gate, links, folder), or
                      the queue of open videos, those waiting for the owner first
  gate N GATE --request | --approve
                      mark the video waiting for the owner at a gate, or record the
                      owner's yes as a "YouTube: gate N approved." comment; for a type
                      that keeps the research stage, gate 2 is refused while
                      videos/<n>/citations.json in the workspace of the channel the video
                      was filed for is missing or invalid, or has any claim not checked,
                      changed since checked, or not found on its page (research-video's
                      evidence.py writes and checks it)
  hours N --stage STAGE --hours H [--date YYYY-MM-DD]
                      log the owner's hours on a stage (a dated "YouTube: hours" comment)
                      and rebuild the body's Hours table, one running total per stage;
                      refused for a stage outside the video's own type path (a track has
                      no research, script, or demo); a failed table edit is retried once
  tracker N --issue M | --declined
                      record the video's feedback tracker, factory issue M collecting the
                      owner's review feedback, or the owner's no, in the body's Feedback
                      tracker section; status reports it as M, "declined", or null
  summary --channel CHANNEL --week YYYY-Www
                      JSON for an ISO week: each video of the channel (open or closed) with
                      hours logged that week, the long-form and Shorts counts, the total, and
                      the pilot verdict, pass when the week has at least channel.yaml cadence
                      long_form_per_week and shorts_per_week within owner_hours_per_week,
                      else fail with reasons (short cadence, hours over budget); a music
                      channel has no cadence, so its summary is each track's hours and the
                      total, with no verdict

A content issue is one video (D-047): labels kind:youtube, channel:<name>,
content-type:*, and one youtube-stage:*, a body with a Brief section, and
YouTube: comments for each state change. Labels, stages, and gates are in
config/content.yaml. A video moves only to the next stage of its content type's
path, and leaves a gate's stage only after that gate's approval: gate 1 the idea
and angle, gate 2 the researched script and demo plan, gate 3 the final video.
A track skips research, script, and demo; its gates are 1 the brief (idea),
2 the rendered track (recording), and 3 the final video (review). The Hours
section is written only by this script, like the Feedback tracker section.

Exit codes: 0 done, 1 GitHub, config, or file error, 2 bad input or an invalid
channel, 3 refused (a move the stages or gates do not allow, hours on a stage
outside the video's type path, a repair of a video with one stage label, gate 2
with a claim not found, a Short's link to anything but a long-form video of its
channel, or a tracker that is not a factory issue).
"""

import argparse
import datetime
import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml
import youtube_channel
from github_issues import GitHub, GitHubError

REPO_ROOT = Path(__file__).resolve().parents[2]
# Gate 2 reads the citations format from the script that writes it, research-video's evidence.py.
sys.path.insert(0, str(REPO_ROOT / "agentic" / "skills" / "content" / "research-video" / "scripts"))
import evidence

CONFIG = REPO_ROOT / "config" / "content.yaml"
FACTORY_CONFIG = REPO_ROOT / "config" / "factory.yaml"

KIND = "kind:youtube"
OWNER = "needs:owner"
TYPES = ["long-form", "short", "track"]
CITATION_GATE = 2  # the researched script: every claim's quote found on its live page (AC17)
CITATION_STAGE = "research"  # the citation gate applies only to a type that keeps this stage

APPROVED = re.compile(r"YouTube: gate (\d+) approved\.")
FILED = re.compile(r"YouTube: filed for channel `([a-z0-9-]+)`")
PARENT = re.compile(r"^Cut from long-form #(\d+)\.$", re.MULTILINE)
RELATED = re.compile(r"^Related long-form: #(\d+)\.$", re.MULTILINE)
# The stage each state comment leaves the video at: a filed video, a move, or a repair.
RECORDED = re.compile(
    r"YouTube: (?:filed for channel `[a-z0-9-]+`; stage `([a-z]+)`|stage `[a-z]+` -> `([a-z]+)`|stage repaired to `([a-z]+)`)\."
)
HOURS = re.compile(r"YouTube: hours `([a-z-]+)` \+(\d+(?:\.\d+)?) on (\d{4}-\d{2}-\d{2})\.")
TRACKER = "Feedback tracker"
TRACKED = re.compile(r"Owner feedback tracked in #(\d+)\.")
DECLINED = "Declined by the owner."
WEEK = re.compile(r"(\d{4})-W(\d{2})")


class Error(Exception):
    """Config failure: exit 1, like a GitHubError."""


class BadInput(Exception):
    """Input this script cannot accept: exit 2."""


class Refused(Exception):
    """A move the stages or gates do not allow, or a Short's link to anything but a long-form: exit 3."""


@dataclass
class StagePath:
    """The stages one content type moves through, in order, and its gates."""

    stages: list[str]
    gates: dict[int, str]  # gate -> the stage it closes


@dataclass
class Config:
    labels: dict[str, tuple[str, str]]
    stages: list[str]  # every stage, in production order
    gates: dict[int, str]  # gate -> the stage it closes, for a type with every stage
    channel_label: tuple[str, str]
    types: dict[str, StagePath]  # content types whose path skips stages

    def path(self, kind: str) -> StagePath:
        """The stage path of a content type: its own when configured, else every stage and the default gates."""
        return self.types.get(kind) or StagePath(self.stages, self.gates)


def _pair(value, what: str, path: Path) -> tuple[str, str]:
    if not (isinstance(value, list) and len(value) == 2 and all(isinstance(v, str) for v in value)):
        raise Error(f"{path.name}: {what} needs [color, description]")
    return value[0].lower(), value[1]


def load_config(path: Path, factory: Path) -> Config:
    """Parse config/content.yaml, plus needs:owner from config/factory.yaml. Raises Error when invalid."""
    data = yaml.safe_load(path.read_text()) or {}
    labels, gates = data.get("labels"), data.get("gates")
    if not isinstance(labels, dict) or not isinstance(gates, dict):
        raise Error(f"{path.name}: needs 'labels' and 'gates' mappings")
    parsed = {str(name): _pair(value, f"label {name!r}", path) for name, value in labels.items()}
    stages = [name.split(":", 1)[1] for name in parsed if name.startswith("youtube-stage:")]
    for name in (KIND, *(f"content-type:{t}" for t in TYPES)):
        if name not in parsed:
            raise Error(f"{path.name}: missing label {name!r}")
    if not stages or any(stage not in stages[:-1] for stage in gates.values()):
        raise Error(f"{path.name}: each gate must close a youtube-stage that is not the last")
    types = {}
    for kind, spec in (data.get("types") or {}).items():
        skips, own = (spec or {}).get("skips"), (spec or {}).get("gates")
        if kind not in TYPES or not isinstance(skips, list) or not isinstance(own, dict):
            raise Error(f"{path.name}: types.{kind} needs a known type with 'skips' and 'gates'")
        if not own:
            raise Error(f"{path.name}: types.{kind} needs at least one gate")
        kept = [stage for stage in stages if stage not in skips]
        if any(stage not in stages for stage in skips) or any(stage not in kept[:-1] for stage in own.values()):
            raise Error(f"{path.name}: types.{kind} must skip known stages and gate kept stages that are not the last")
        types[kind] = StagePath(kept, {int(k): v for k, v in own.items()})
    owner = (yaml.safe_load(factory.read_text()) or {}).get("labels", {}).get(OWNER)
    parsed[OWNER] = _pair(owner, f"label {OWNER!r}", factory)
    return Config(
        parsed,
        stages,
        {int(k): v for k, v in gates.items()},
        _pair(data.get("channel_label"), "channel_label", path),
        types,
    )


# Body


def quote(text: str) -> str:
    """The brief as a block quote, so its headings stay inert."""
    lines = text.strip().replace("\r\n", "\n").split("\n")
    return "\n".join(f"> {line}" if line.strip() else ">" for line in lines) if text.strip() else "> (empty)"


def render_body(sections: dict[str, str]) -> str:
    return "\n".join(f"## {name}\n\n{text}\n" for name, text in sections.items())


# Hours: each entry is a `YouTube: hours` comment carrying its date, the source for weekly
# summaries; the body's Hours table is the per-stage running total, rebuilt from them.


def hour_entries(comments: list[str]) -> list[tuple[str, float, datetime.date]]:
    """(stage, hours, date) of each `YouTube: hours` comment the script wrote."""
    entries = []
    for comment in comments:
        if m := HOURS.fullmatch(comment.strip()):
            entries.append((m[1], float(m[2]), datetime.date.fromisoformat(m[3])))
    return entries


def number(value: float) -> str:
    """Hours to two decimals without trailing zeros, such as 1.5 or 2."""
    return f"{value:.2f}".rstrip("0").rstrip(".")


def hours_table(entries: list[tuple[str, float, datetime.date]], config: Config) -> str:
    """One row per stage with hours, in stage order: the total and the date of the last entry."""
    rows = ["| Stage | Hours | Last logged |", "|---|---|---|"]
    for stage in config.stages:
        mine = [(hours, day) for s, hours, day in entries if s == stage]
        if mine:
            rows.append(f"| {stage} | {number(sum(h for h, _ in mine))} | {max(d for _, d in mine)} |")
    return "\n".join(rows)


# Labels, stages, and gates


def family(labels: list[str], prefix: str) -> list[str]:
    return [label.split(":", 1)[1] for label in labels if label.startswith(f"{prefix}:")]


def require_video(issue: dict) -> tuple[str, str, str]:
    """(stage, type, channel label value) of a content issue with clean labels. Raises Refused otherwise."""
    if KIND not in issue["labels"]:
        raise Refused(f"#{issue['number']} is not a content issue; file it with 'new'")
    found = {name: family(issue["labels"], name) for name in ("youtube-stage", "content-type", "channel")}
    for name, values in found.items():
        if len(values) != 1:
            raise Refused(f"#{issue['number']} needs exactly one {name} label, not {len(values)}")
    return found["youtube-stage"][0], found["content-type"][0], found["channel"][0]


def approved_gates(comments: list[str]) -> list[int]:
    """Gates the owner approved, from the script's `YouTube: gate N approved.` comments."""
    return sorted({int(m[1]) for c in comments if (m := APPROVED.match(c.strip()))})


def check_move(current: str, target: str, approved: list[int], config: Config, kind: str) -> None:
    """Allow only the next stage of the type's path, and never out of a gate's stage without its approval."""
    if target not in config.stages:
        raise BadInput(f"unknown stage {target!r}; the stages are {', '.join(config.stages)}")
    path = config.path(kind)
    if current not in path.stages:
        raise Refused(f"unknown current stage {current!r} for a {kind}; fix the youtube-stage label")
    index = path.stages.index(current)
    following = path.stages[index + 1] if index + 1 < len(path.stages) else None
    if target != following:
        allowed = f"only to {following}" if following else "no further"
        raise Refused(f"a {kind} moves one stage forward; from {current} it moves {allowed}, not to {target}")
    for gate, stage in path.gates.items():
        if stage == current and gate not in approved:
            raise Refused(
                f"leaving {current} passes gate {gate}; record the owner's yes with 'gate <n> {gate} --approve'"
            )


def recorded_stage(comments: list[str], config: Config) -> str:
    """The stage the script's last state comment left the video at; the first stage when none."""
    found = [next(filter(None, m.groups())) for c in comments if (m := RECORDED.fullmatch(c.strip()))]
    return found[-1] if found else config.stages[0]


# Commands


def read_file(path: str) -> str:
    try:
        return Path(path).read_text()
    except OSError as error:
        raise BadInput(f"cannot read {path}: {error.strerror}") from error


def ensure_labels(gh: GitHub, wanted: dict[str, tuple[str, str]]) -> None:
    """Create or update each wanted label that GitHub lacks or holds differently."""
    existing = gh.labels()
    for name, value in wanted.items():
        if existing.get(name) != value:
            gh.save_label(name, *value, exists=name in existing)


def check_long_form(gh: GitHub, number: int, label: str) -> None:
    """Refuse a link to anything but a long-form video of the same channel."""
    _, kind, channel = require_video(gh.issue(number))
    if kind != "long-form" or f"channel:{channel}" != label:
        raise Refused(f"#{number} is not a long-form video of {label}; a Short links only to one")


def cmd_new(gh: GitHub, config: Config, args: argparse.Namespace, root: Path) -> int:
    channel = youtube_channel.load(args.channel, root)
    if not args.title.strip():
        raise BadInput("the title is empty")
    long_form = args.parent or args.related
    if long_form and args.type != "short":
        raise BadInput("only a Short links to a long-form video")
    brief = read_file(args.brief_file) if args.brief_file else ""
    label = channel.config["labels"]["channel"]
    if long_form:
        check_long_form(gh, long_form, label)
    link = f"Cut from long-form #{args.parent}." if args.parent else f"Related long-form: #{args.related}."
    text = f"{link}\n\n{quote(brief)}" if long_form else quote(brief)
    color, description = config.channel_label
    ensure_labels(gh, {**config.labels, label: (color, description.format(name=channel.config["name"]))})
    labels = [KIND, label, f"content-type:{args.type}", f"youtube-stage:{config.stages[0]}"]
    number = gh.create(args.title.strip(), render_body({"Brief": text}), labels)
    try:
        (channel.workspace / "videos" / str(number)).mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise Error(f"#{number} filed, but its folder videos/{number}/ failed: {error.strerror}") from error
    if args.parent:
        try:
            gh.add_sub_issue(args.parent, number)
        except GitHubError as error:
            raise GitHubError(f"#{number} filed, but linking it under #{args.parent} failed: {error}") from error
    gh.comment(number, f"YouTube: filed for channel `{args.channel}`; stage `{config.stages[0]}`.")
    print(f"#{number}: {args.type} video at stage {config.stages[0]}")
    return 0


def video_status(issue: dict, config: Config) -> dict:
    stage, kind, channel = require_video(issue)
    path = config.path(kind)
    if stage not in path.stages:
        raise Refused(f"unknown stage {stage!r} for a {kind} on #{issue['number']}; fix the youtube-stage label")
    approved = approved_gates(issue["comments"])
    index = path.stages.index(stage)
    gate = next((g for g, s in path.gates.items() if s == stage and g not in approved), None)
    parent = PARENT.search(issue["body"])
    link = parent or RELATED.search(issue["body"])
    answer = youtube_channel.style_sections(issue["body"]).get(TRACKER, "")
    tracked = TRACKED.fullmatch(answer)
    return {
        "number": issue["number"],
        "title": issue["title"],
        "state": issue["state"],
        "channel": channel,
        "type": kind,
        "stage": stage,
        "next": path.stages[index + 1] if index + 1 < len(path.stages) else None,
        "gate": gate,
        "approved": approved,
        "waiting": OWNER in issue["labels"],
        "long_form": int(link[1]) if link else None,
        "parent": int(parent[1]) if parent else None,
        "tracker": int(tracked[1]) if tracked else "declined" if answer == DECLINED else None,
        "folder": f"videos/{issue['number']}",
    }


def queue(issues: list[dict], config: Config, label: str | None) -> list[dict]:
    """Open videos, of one channel label when given: those waiting for the owner first, then the furthest along."""
    rows = []
    for issue in issues:
        if KIND not in issue["labels"] or (label and label not in issue["labels"]):
            continue
        stages, kinds = family(issue["labels"], "youtube-stage"), family(issue["labels"], "content-type")
        rows.append(
            {
                "number": issue["number"],
                "title": issue["title"],
                "type": kinds[0] if len(kinds) == 1 else None,
                "stage": stages[0] if len(stages) == 1 else None,
                "waiting": OWNER in issue["labels"],
            }
        )
    rank = {stage: index for index, stage in enumerate(config.stages)}
    return sorted(rows, key=lambda row: (not row["waiting"], -rank.get(row["stage"], -1), row["number"]))


def cmd_status(gh: GitHub, config: Config, args: argparse.Namespace, root: Path) -> int:
    label = youtube_channel.load(args.channel, root).config["labels"]["channel"] if args.channel else None
    if args.number is None:
        print(json.dumps(queue(gh.open_issues(), config, label), indent=2))
        return 0
    row = video_status(gh.issue(args.number), config)
    if label and f"channel:{row['channel']}" != label:
        raise Refused(f"#{args.number} is a video of channel:{row['channel']}, not {label}")
    print(json.dumps(row, indent=2))
    return 0


def cmd_stage(gh: GitHub, config: Config, args: argparse.Namespace, root: Path) -> int:
    issue = gh.issue(args.number)
    current, kind, _ = require_video(issue)
    check_move(current, args.stage, approved_gates(issue["comments"]), config, kind)
    # A video moves only once the owner has answered, so a move also ends any wait for the owner.
    remove = [f"youtube-stage:{current}"] + ([OWNER] if OWNER in issue["labels"] else [])
    # Add before remove, so an outage between the two leaves two stage labels, never none.
    gh.edit(args.number, add=[f"youtube-stage:{args.stage}"])
    try:
        gh.edit(args.number, remove=remove)
    except GitHubError as error:
        raise GitHubError(
            f"youtube-stage:{args.stage} added, but removing youtube-stage:{current} failed; "
            f"run 'repair {args.number} {args.stage}': {error}"
        ) from error
    gh.comment(args.number, f"YouTube: stage `{current}` -> `{args.stage}`.")
    print(f"#{args.number}: {current} -> {args.stage}")
    return 0


def cmd_repair(gh: GitHub, config: Config, args: argparse.Namespace, root: Path) -> int:
    issue = gh.issue(args.number)
    if KIND not in issue["labels"]:
        raise Refused(f"#{args.number} is not a content issue; file it with 'new'")
    if args.stage not in config.stages:
        raise BadInput(f"unknown stage {args.stage!r}; the stages are {', '.join(config.stages)}")
    stages = family(issue["labels"], "youtube-stage")
    if len(stages) == 1:
        raise Refused(f"#{args.number} has one stage label, youtube-stage:{stages[0]}; move it with 'stage'")
    # Allow the stage the comments last recorded, or what 'stage' would allow from it: no gate is skipped.
    # A video whose content-type label is not single is held to the full path.
    kinds = family(issue["labels"], "content-type")
    recorded = recorded_stage(issue["comments"], config)
    if args.stage != recorded:
        check_move(recorded, args.stage, approved_gates(issue["comments"]), config, kinds[0] if len(kinds) == 1 else "")
    # Like 'stage': add before remove, and a move ends any wait for the owner.
    moved = args.stage != recorded and OWNER in issue["labels"]
    remove = [f"youtube-stage:{s}" for s in stages if s != args.stage] + ([OWNER] if moved else [])
    gh.edit(args.number, add=[f"youtube-stage:{args.stage}"])
    if remove:
        gh.edit(args.number, remove=remove)
    gh.comment(args.number, f"YouTube: stage repaired to `{args.stage}`.")
    print(f"#{args.number}: stage repaired to {args.stage}")
    return 0


def positive_hours(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not (math.isfinite(value) and round(value, 2) > 0):
        raise BadInput(f"hours must be a number of at least 0.01, not {text!r}")
    return value


def iso_date(text: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(text)
    except ValueError as error:
        raise BadInput(f"date must be YYYY-MM-DD, not {text!r}") from error


def cmd_hours(gh: GitHub, config: Config, args: argparse.Namespace, root: Path) -> int:
    hours = positive_hours(args.hours)
    day = iso_date(args.date) if args.date else datetime.date.today()
    if args.stage not in config.stages:
        raise BadInput(f"unknown stage {args.stage!r}; the stages are {', '.join(config.stages)}")
    issue = gh.issue(args.number)
    _, kind, _ = require_video(issue)
    path = config.path(kind)
    if args.stage not in path.stages:
        raise Refused(f"a {kind} has no {args.stage} stage; its stages are {', '.join(path.stages)}")
    entry = f"YouTube: hours `{args.stage}` +{number(hours)} on {day}."
    gh.comment(args.number, entry)
    # Same "## " split as the style guide; the Brief is quoted, so its own headings never split it.
    sections = youtube_channel.style_sections(issue["body"])
    sections["Hours"] = hours_table(hour_entries([*issue["comments"], entry]), config)
    try:
        try:
            gh.edit(args.number, body=render_body(sections))
        except GitHubError:  # one retry for a passing GitHub failure
            gh.edit(args.number, body=render_body(sections))
    except GitHubError as error:
        raise GitHubError(f"hours logged, but the Hours table failed; the next entry rebuilds it: {error}") from error
    print(f"#{args.number}: {number(hours)} h at {args.stage} on {day}")
    return 0


def cmd_tracker(gh: GitHub, config: Config, args: argparse.Namespace, root: Path) -> int:
    issue = gh.issue(args.number)
    require_video(issue)
    if args.issue is not None and "kind:factory" not in gh.issue(args.issue)["labels"]:
        raise Refused(f"#{args.issue} is not a factory issue; file the tracker with factory_issue.py intake")
    sections = youtube_channel.style_sections(issue["body"])
    sections[TRACKER] = DECLINED if args.declined else f"Owner feedback tracked in #{args.issue}."
    gh.edit(args.number, body=render_body(sections))
    print(f"#{args.number}: feedback tracker {'declined' if args.declined else f'#{args.issue}'}")
    return 0


def iso_week(text: str) -> tuple[datetime.date, datetime.date]:
    """The Monday and Sunday of an ISO week such as 2026-W44."""
    try:
        m = WEEK.fullmatch(text)
        monday = datetime.date.fromisocalendar(int(m[1]), int(m[2]), 1) if m else None
    except ValueError:
        monday = None
    if monday is None:
        raise BadInput(f"week must be an ISO week such as 2026-W44, not {text!r}")
    return monday, monday + datetime.timedelta(days=6)


def week_summary(issues: list[dict], cadence: dict | None, start: datetime.date, end: datetime.date) -> dict:
    """Each video's owner hours logged from start to end and the total; with a cadence (a video channel),
    also the long-form and Shorts counts and the pilot verdict: pass when the week has at least the
    cadence of long-form and Shorts within its weekly owner-hours budget, else fail with the reasons
    (lower cadence or raise budget). A music channel has no cadence, so no verdict."""
    videos = []
    for issue in sorted(issues, key=lambda i: i["number"]):
        _, kind, _ = require_video(issue)
        spent = sum(hours for _, hours, day in hour_entries(issue["comments"]) if start <= day <= end)
        if spent:
            num, title, state = issue["number"], issue["title"], issue["state"]
            videos.append({"number": num, "title": title, "type": kind, "state": state, "hours": round(spent, 2)})
    total = round(sum(v["hours"] for v in videos), 2)
    if cadence is None:
        return {"videos": videos, "hours": total}
    budget = cadence["owner_hours_per_week"]
    long_form = sum(v["type"] == "long-form" for v in videos)
    shorts = sum(v["type"] == "short" for v in videos)
    reasons = []
    if long_form < cadence["long_form_per_week"]:
        reasons.append(f"long-form {long_form} of the cadence's {cadence['long_form_per_week']}")
    if shorts < cadence["shorts_per_week"]:
        reasons.append(f"Shorts {shorts} of the cadence's {cadence['shorts_per_week']}")
    if total > budget:
        reasons.append(f"hours {number(total)} over the budget of {number(budget)}")
    return {
        "videos": videos,
        "long_form": long_form,
        "shorts": shorts,
        "cadence": {"long_form": cadence["long_form_per_week"], "shorts": cadence["shorts_per_week"]},
        "hours": total,
        "budget": budget,
        "verdict": "fail" if reasons else "pass",
        "reasons": reasons,
    }


def cmd_summary(gh: GitHub, config: Config, args: argparse.Namespace, root: Path) -> int:
    start, end = iso_week(args.week)
    channel = youtube_channel.load(args.channel, root).config
    issues = gh.all_issues([KIND, channel["labels"]["channel"]])
    report = {"channel": args.channel, "week": args.week, "from": str(start), "to": str(end)}
    print(json.dumps(report | week_summary(issues, channel.get("cadence"), start, end), indent=2))
    return 0


def citation_problems(issue: dict, label: str, root: Path) -> list[str]:
    """Why the video's videos/<n>/citations.json, in the workspace of the channel it was filed for,
    cannot pass the citation gate; empty when every claim was found."""
    filed = next((m[1] for c in issue["comments"] if (m := FILED.match(c.strip()))), None)
    if filed is None:
        raise Refused(f"#{issue['number']} has no 'YouTube: filed for channel' comment, so its workspace is unknown")
    channel = youtube_channel.load(filed, root)
    if channel.config["labels"]["channel"] != f"channel:{label}":
        raise Refused(
            f"#{issue['number']} carries channel:{label}, but channel {filed} uses {channel.config['labels']['channel']}"
        )
    relative = f"videos/{issue['number']}/citations.json"
    try:
        claims = json.loads((channel.workspace / relative).read_text())
    except FileNotFoundError:
        return [f"{relative}: missing; research-video writes it"]
    except json.JSONDecodeError as error:
        return [f"{relative}: not valid JSON ({error})"]
    return [f"{relative}: {problem}" for problem in evidence.gate_problems(claims)]


def cmd_gate(gh: GitHub, config: Config, args: argparse.Namespace, root: Path) -> int:
    issue = gh.issue(args.number)
    current, kind, label = require_video(issue)
    path = config.path(kind)
    if args.gate not in path.gates:
        raise BadInput(f"unknown gate {args.gate}; the gates are {', '.join(map(str, path.gates))}")
    stage = path.gates[args.gate]
    if current != stage:
        raise Refused(f"gate {args.gate} is decided at stage {stage}; #{args.number} is at {current}")
    if args.gate in approved_gates(issue["comments"]):
        print(f"#{args.number}: gate {args.gate} already approved")
        return 0
    if args.request:
        if OWNER not in issue["labels"]:
            gh.edit(args.number, add=[OWNER])
        gh.comment(args.number, f"YouTube: gate {args.gate} needs the owner.")
        print(f"#{args.number}: gate {args.gate} waits for the owner")
        return 0
    cited = CITATION_STAGE in path.stages
    if args.gate == CITATION_GATE and cited and (problems := citation_problems(issue, label, root)):
        raise Refused(
            f"gate {args.gate} needs every claim's quote found on its page; rerun research-video:\n  "
            + "\n  ".join(problems)
        )
    gh.comment(args.number, f"YouTube: gate {args.gate} approved.")
    if OWNER in issue["labels"]:
        gh.edit(args.number, remove=[OWNER])
    print(f"#{args.number}: gate {args.gate} approved")
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = root.add_subparsers(dest="command", required=True)

    p = commands.add_parser("new", help="file a video at stage idea")
    p.add_argument("channel")
    p.add_argument("--type", required=True, choices=TYPES)
    p.add_argument("--title", required=True)
    p.add_argument("--brief-file", help="file holding the idea's brief")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--parent", type=int, help="the long-form a Short is cut from; links it as a sub-issue")
    group.add_argument("--related", type=int, help="the long-form an independent Short links to")

    p = commands.add_parser("stage", help="move a video to its next stage")
    p.add_argument("number", type=int)
    p.add_argument("stage")

    p = commands.add_parser("repair", help="set the one stage label of a video left with none or several")
    p.add_argument("number", type=int)
    p.add_argument("stage")

    p = commands.add_parser("gate", help="ask the owner at a gate, or record the owner's yes")
    p.add_argument("number", type=int)
    p.add_argument("gate", type=int)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--request", action="store_true", help="mark the video waiting for the owner at this gate")
    group.add_argument("--approve", action="store_true", help="only after the owner's explicit yes")

    p = commands.add_parser("hours", help="log the owner's hours on a stage of a video")
    p.add_argument("number", type=int)
    p.add_argument("--stage", required=True)
    p.add_argument("--hours", required=True, help="hours spent, a number above 0, such as 1.5")
    p.add_argument("--date", help="the day the hours were spent, YYYY-MM-DD; default today")

    p = commands.add_parser("tracker", help="record the video's feedback tracker issue, or the owner's no")
    p.add_argument("number", type=int)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--issue", type=int, help="the factory issue collecting the video's owner feedback")
    group.add_argument("--declined", action="store_true", help="the owner chose no tracker")

    p = commands.add_parser("summary", help="JSON of a channel's owner hours in an ISO week, against its budget")
    p.add_argument("--channel", required=True)
    p.add_argument("--week", required=True, help="ISO week, such as 2026-W44")

    p = commands.add_parser("status", help="JSON for one video, or the queue of open videos")
    p.add_argument("number", type=int, nargs="?")
    p.add_argument("--channel", help="only this channel's videos; with N, refuse a video of another channel")
    return root


COMMANDS = {
    "new": cmd_new,
    "stage": cmd_stage,
    "repair": cmd_repair,
    "gate": cmd_gate,
    "hours": cmd_hours,
    "tracker": cmd_tracker,
    "summary": cmd_summary,
    "status": cmd_status,
}


def main(
    argv: list[str] | None = None,
    gh: GitHub | None = None,
    root: Path = REPO_ROOT,
    config: Path = CONFIG,
    factory: Path = FACTORY_CONFIG,
) -> int:
    args = parser().parse_args(argv)
    try:
        return COMMANDS[args.command](gh or GitHub(), load_config(config, factory), args, root)
    except (BadInput, youtube_channel.ChannelError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except Refused as error:
        print(f"refused: {error}", file=sys.stderr)
        return 3
    except (Error, GitHubError, OSError, yaml.YAMLError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
