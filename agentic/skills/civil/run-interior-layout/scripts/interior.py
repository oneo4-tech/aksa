"""Turn a floor plan into a furnished interior layout portfolio, one step per subcommand.

Usage: uv run agentic/skills/civil/run-interior-layout/scripts/interior.py read PROJECT
         [--sheet N] [--room NAME=x0,y0,x1,y1] [--calibrate a,b=MM]
       uv run agentic/skills/civil/run-interior-layout/scripts/interior.py furnish PROJECT [--variants 2|3]
       uv run --env-file .env agentic/skills/civil/run-interior-layout/scripts/interior.py ai PROJECT [--yes]
       uv run agentic/skills/civil/run-interior-layout/scripts/interior.py portfolio PROJECT

PROJECT is a workspace .projects/civil/PROJECT/ with input/ (one DWG or DXF, or vector
PDFs), work/, and portfolio.pdf. All geometry is in millimetres.

read: the drawing into work/plan.json (scripts/plan.py); a room it cannot close stops for the owner when
references/furniture.yaml furnishes it, else is kept as a note on its floor. --sheet N picks a sheet of several,
repeated to read several sheets as floors; --room marks a room outline the drawing does not
close, in mm plan coordinates, for the room of that name whose label is nearest it, repeated per room; --calibrate a,b=MM scales PDF plans: a horizontal span from x=a to
x=b on the page, in PDF points from its left edge, is MM long. Each PDF page is a floor, its
scale from a 1:N note or the longest labelled dimension, cross-checked against the others within
3%; a raster or scanned PDF is refused.
furnish: two or three checked layout variants of work/plan.json into work/layouts.json
(scripts/layout.py); a furnishable room no arrangement fits stops for the owner, named with the
rules its closest arrangement breaks.
ai (alias mood): every AI image of the run (scripts/ai.py): per variant a mood image per furnished room
(its fallback, the room's to-scale plan, rendered into work/2d/) and an AI repaint of each Blender room view
(rendered into work/3d/); no AI top views (dropped by the owner, 2026-12-30). Each image is checked by an independent Gemini
vision call (a separate text model) against its exact source (a mood image against its room's piece list),
requested again naming the differences at most twice, and when it still differs replaced by its exact image and flagged. Without
--yes it stops for the owner with one question: the count of images not made yet by kind and their cost,
about USD 0.07 each, up to three times that with the verifier's retries, and the checks with their cost,
and requests nothing; only --yes, the owner's yes for this run, requests them, with GEMINI_API_KEY from
.env. Images already made and checked from the same prompt and source are kept.
portfolio: portfolio.pdf from work/plan.json and work/layouts.json (scripts/portfolio.py): a
cover, then per variant the furnished plan of each floor to a stated scale and its 3D cutaway, a sheet per
furnished room with its 3D view, followed by its AI 3D view, the
furniture schedule, and the mood images; each AI image made by ai, on a page of its own captioned
illustrative, a flagged one with its differences. The 3D views are rendered in Blender
(scripts/render3d.py), each piece modelled by its type, about 30 s each, into work/3d/, where an
unchanged view is reused; without Blender it exits 1 naming `brew install --cask blender`.

Exit codes: 0 done, 1 an error with its cause and fix, 2 bad input (a usage error), 3 needs
the owner (what, and the flag that answers it).
"""

import argparse
import json
import re
import sys
from pathlib import Path

import ai
import layout
import plan
import portfolio
import render3d

REPO_ROOT = Path(__file__).resolve().parents[5]
PROJECT = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(description="Furnished interior layout portfolio from a floor plan.")
    steps = top.add_subparsers(dest="step", required=True)
    read = steps.add_parser("read", help="read the drawing into work/plan.json")
    read.add_argument(
        "--sheet",
        type=int,
        action="append",
        default=[],
        help="a sheet to read as a floor when the drawing holds several",
    )
    read.add_argument("--room", action="append", default=[], metavar="NAME=x0,y0,x1,y1", help="mark a room outline")
    read.add_argument("--calibrate", metavar="a,b=MM", help="the length of a PDF span")
    furnish = steps.add_parser("furnish", help="furnish checked layout variants into work/layouts.json")
    furnish.add_argument("--variants", type=int, choices=(2, 3), default=2)
    images = steps.add_parser("mood", aliases=["ai"], help="every AI image of the run, only with --yes")
    images.add_argument("--yes", action="store_true", help="the owner's yes for this run")
    portfolio = steps.add_parser("portfolio", help="write portfolio.pdf")
    for step in (read, furnish, images, portfolio):
        step.add_argument("project", help="the workspace .projects/civil/PROJECT/")
    return top


def marks(values: list[str]) -> list[plan.Mark]:
    """--room NAME=x0,y0,x1,y1 values as (name, outline). Raises plan.BadInput."""
    found = []
    for value in values:
        name, _, numbers = value.partition("=")
        try:
            box = tuple(float(v) for v in numbers.split(","))
        except ValueError:
            box = ()
        if not name.strip() or len(box) != 4 or not (box[0] < box[2] and box[1] < box[3]):
            raise plan.BadInput(f"--room {value!r} must be NAME=x0,y0,x1,y1 in mm, with x0 < x1 and y0 < y1")
        found.append((name.strip(), box))
    return found


def calibration(value: str | None) -> tuple[float, float, float] | None:
    """--calibrate a,b=MM as (a, b, MM). Raises plan.BadInput."""
    if value is None:
        return None
    span, _, length = value.partition("=")
    try:
        a, b, mm = (*(float(v) for v in span.split(",")), float(length))
    except ValueError:
        a = b = mm = 0
    if not (a < b and mm > 0):
        raise plan.BadInput(f"--calibrate {value!r} must be a,b=MM: x positions a < b in PDF points, MM > 0")
    return a, b, mm


def read(workspace: Path, args: argparse.Namespace) -> str:
    """Write work/plan.json and return a summary of it."""
    result = plan.read(workspace, args.sheet, marks(args.room), calibration(args.calibrate))
    work = workspace / "work"
    work.mkdir(exist_ok=True)
    (work / "plan.json").write_text(json.dumps(result, indent=1) + "\n")
    rooms = [room for floor in result["floors"] for room in floor["rooms"]]
    lines = [f"{room['name']}: {room['written'] or 'no written size'}, {room['status']}" for room in rooms]
    lines += [
        f"{note['name']}: {note['written']}, outline not closed ("
        + plan.closest((note["closest"], note["error_percent"] / 100) if note["closest"] else None)
        + "); a note, not furnished"
        for floor in result["floors"]
        for note in floor["notes"]
    ]
    scales = [
        f"{floor['source']} page {floor['page']}: scaled from {floor['scale']['from']}"
        for floor in result["floors"]
        if "scale" in floor
    ]
    if scales:
        scales.append("doors, windows, and fixtures are not recognised in a PDF; the floors list none")
    return "\n".join([f"wrote work/plan.json: {len(result['floors'])} floor(s), {len(rooms)} rooms", *scales, *lines])


def placed(item: dict) -> str:
    """A piece as the summary names it: its name, and the wall it stands against."""
    return f"{item['name']} against the {item['against']} wall" if item["against"] else f"{item['name']} free standing"


def furnish(workspace: Path, args: argparse.Namespace) -> str:
    """Write work/layouts.json and return a summary of it, with what the check could not check."""
    source = workspace / "work" / "plan.json"
    if not source.exists():
        raise plan.PlanError("work/plan.json is missing: run read first")
    drawing = json.loads(source.read_text())
    result = layout.furnish(drawing, args.variants)
    (workspace / "work" / "layouts.json").write_text(json.dumps(result, indent=1) + "\n")
    lines = [f"wrote work/layouts.json: {len(result['variants'])} variants"]
    for variant in result["variants"]:
        rooms = [room for floor in variant["floors"] for room in floor["rooms"]]
        lines.append(f"{variant['name']}, {variant['style']['name']}:")
        lines += [f"  {room['name']}: " + ", ".join(placed(item) for item in room["items"]) for room in rooms]
    for number, floor in enumerate(drawing["floors"], 1):
        missing = [rule for rule, key in (("door swing", "doors"), ("window sill", "windows")) if not floor[key]]
        if missing:
            lines.append(
                f"floor {number}: the drawing shows no {' or '.join(k for k in ('doors', 'windows') if not floor[k])};"
                f" the {' and '.join(missing)} rule{'s' if len(missing) > 1 else ''} had nothing to check"
            )
    furnished = {room["name"] for floor in result["variants"][0]["floors"] for room in floor["rooms"]}
    lines += [
        f"{room['name']}: unverified outline, no written size; check it on the rendered plan"
        for floor in drawing["floors"]
        for room in floor["rooms"]
        if room["name"] in furnished and room["status"] == "unverified"
    ]
    return "\n".join(lines)


def furnished(workspace: Path) -> tuple[dict, dict]:
    """work/plan.json and work/layouts.json. Raises plan.PlanError naming the step to run when one is missing."""
    work = workspace / "work"
    for name, step in (("plan.json", "read"), ("layouts.json", "furnish")):
        if not (work / name).exists():
            raise plan.PlanError(f"work/{name} is missing: run {step} first")
    return json.loads((work / "plan.json").read_text()), json.loads((work / "layouts.json").read_text())


def ai_images(workspace: Path, drawing: dict, layouts: dict) -> tuple[list[ai.Job], dict, str]:
    """Every AI image of the run, with its exact sources rendered: the 3D views of render3d.views, which the
    repaints are made from, and the room plans a failed mood image falls back to; returned with its summary."""
    work = workspace / "work"
    views, rendered = render3d.views(drawing, layouts, work / "3d")
    plans = portfolio.plan_renders(drawing, layouts, work / "2d")
    return ai.jobs(drawing, layouts, views, plans, work), views, rendered


def make_ai(workspace: Path, args: argparse.Namespace) -> str:
    """Make the run's missing AI images on the owner's yes, and return what was made and its cost."""
    drawing, layouts = furnished(workspace)
    jobs, _, _ = ai_images(workspace, drawing, layouts)
    return ai.generate(jobs, args.yes)


def make_portfolio(workspace: Path, args: argparse.Namespace) -> str:
    """Write portfolio.pdf and return a summary of it."""
    drawing, layouts = furnished(workspace)
    jobs, views, rendered = ai_images(workspace, drawing, layouts)
    images, flags = ai.current(jobs), ai.flags(jobs)
    pages = portfolio.write(drawing, layouts, workspace / "portfolio.pdf", args.project, views, images, flags)
    summary = f"wrote portfolio.pdf: {len(layouts['variants'])} variants, {pages} pages"
    summary += f", {len(images)} AI images" if images else ""
    summary += f", {len(flags)} flagged with their differences" if flags else ""
    return rendered + "\n" + summary


def main(argv: list[str] | None = None, root: Path = REPO_ROOT) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as error:  # argparse reports bad input on stderr and exits 2; --help exits 0
        return int(error.code or 0)
    if not PROJECT.fullmatch(args.project):
        print(
            f"interior.py: error: project {args.project!r} must be lowercase words joined by hyphens", file=sys.stderr
        )
        return 2
    workspace = root / ".projects" / "civil" / args.project
    try:
        if args.step == "read":
            print(read(workspace, args))
            return 0
        if args.step == "furnish":
            print(furnish(workspace, args))
            return 0
        if args.step in ("mood", "ai"):
            print(make_ai(workspace, args))
            return 0
        print(make_portfolio(workspace, args))
        return 0
    except plan.PlanError as error:
        print(f"{args.step}: {error}", file=sys.stderr)
        return 1
    except plan.BadInput as error:
        print(f"interior.py {args.step}: error: {error}", file=sys.stderr)
        return 2
    except plan.NeedsOwner as error:
        print(f"{args.step}: needs the owner: {error}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
