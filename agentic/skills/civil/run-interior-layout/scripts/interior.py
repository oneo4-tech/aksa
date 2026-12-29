"""Turn a floor plan into a furnished interior layout portfolio, one step per subcommand.

Usage: uv run agentic/skills/civil/run-interior-layout/scripts/interior.py read PROJECT
         [--sheet N] [--room NAME=x0,y0,x1,y1] [--calibrate a,b=MM]
       uv run agentic/skills/civil/run-interior-layout/scripts/interior.py furnish PROJECT [--variants 2|3]
       uv run --env-file .env agentic/skills/civil/run-interior-layout/scripts/interior.py mood PROJECT [--yes]
       uv run agentic/skills/civil/run-interior-layout/scripts/interior.py portfolio PROJECT

PROJECT is a workspace .projects/civil/PROJECT/ with input/ (one DWG or DXF, or vector
PDFs), work/, and portfolio.pdf. All geometry is in millimetres.

read: the drawing into work/plan.json. --sheet picks one sheet of several, --room marks a
room outline the drawing does not close, --calibrate gives a PDF span its length.
furnish: two or three checked layout variants into work/layouts.json.
mood: prints the AI image count and cost; only --yes, the owner's yes for this run,
requests them.
portfolio: the portfolio PDF.

No step is built yet: each exits 1 saying so (#66).

Exit codes: 0 done, 1 an error with its cause and fix, 2 bad input (a usage error), 3 needs
the owner (what, and the flag that answers it).
"""

import argparse
import sys


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(description="Furnished interior layout portfolio from a floor plan.")
    steps = top.add_subparsers(dest="step", required=True)
    read = steps.add_parser("read", help="read the drawing into work/plan.json")
    read.add_argument("--sheet", type=int, help="the sheet to read when the drawing holds several")
    read.add_argument("--room", action="append", default=[], metavar="NAME=x0,y0,x1,y1", help="mark a room outline")
    read.add_argument("--calibrate", metavar="a,b=MM", help="the length of a PDF span")
    furnish = steps.add_parser("furnish", help="furnish checked layout variants into work/layouts.json")
    furnish.add_argument("--variants", type=int, choices=(2, 3), default=2)
    mood = steps.add_parser("mood", help="AI mood images, only with --yes")
    mood.add_argument("--yes", action="store_true", help="the owner's yes for this run")
    portfolio = steps.add_parser("portfolio", help="write portfolio.pdf")
    for step in (read, furnish, mood, portfolio):
        step.add_argument("project", help="the workspace .projects/civil/PROJECT/")
    return top


def main(argv: list[str] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as error:  # argparse reports bad input on stderr and exits 2; --help exits 0
        return int(error.code or 0)
    print(f"{args.step}: not built yet (#66)", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
