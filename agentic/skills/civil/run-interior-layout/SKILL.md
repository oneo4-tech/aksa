---
name: run-interior-layout
description: Use when the owner asks to furnish a floor plan, make an interior layout, or make an interior layout portfolio from a DWG or DXF drawing or one or more vector PDF floor plans. Reads the plan with its measurements, furnishes two or three checked layout variants, and writes one portfolio PDF with the furnished plans to scale, room sheets, furniture schedules, 3D views rendered in Blender with each piece modelled by its type, and, only on one owner yes per run, AI images (mood images, AI top views, AI repaints of the 3D views) labelled illustrative.
---

# Run interior layout

## Inputs and prerequisites

- A project name and its workspace `.projects/civil/<project>/`, with the drawing in `input/`: one DWG or DXF file, or one or more vector PDFs, each PDF page a floor. No project: ask the owner for a name and the drawing, and copy the drawing into `input/`. The workspace is never committed (D-012).
- Written below: `I` for `uv run agentic/skills/civil/run-interior-layout/scripts/interior.py` and `IK` for `uv run --env-file .env agentic/skills/civil/run-interior-layout/scripts/interior.py` (the paid command). Subcommands and flags are in `scripts/interior.py`'s docstring.
- A DWG needs LibreDWG's `dwg2dxf` (README, Setup); a missing converter or a DWG version it cannot read stops `read` with the cause and the fix.
- `portfolio` and `ai` need Blender for the 3D views (README, Setup); without it they exit 1 naming `brew install --cask blender`.
- `GEMINI_API_KEY` in `.env` for `ai --yes` only; never print or copy it. Missing: ask the owner to add it, or skip the AI images.
- The owner's verdict on the portfolio; ask for it at the end.

## Procedure

1. **Read:** `I read <project>`. It writes `work/plan.json`: units, floors, walls, doors, windows, fixed fixtures, dimensions, and rooms with their written sizes and outlines, all in millimetres. A room is checked when the drawing's walls match its written size within 1%; a room labelled by name only, in the layer and text height of the sized labels, gets its nearest-wall outline, marked unverified. A sized room whose outline cannot be closed stops `read` only when its name matches a furnishable kind in `references/furniture.yaml` (step 2); any other, such as a kitchen or toilet, goes to its floor's `notes` in `plan.json` with its closest outline, is named in the summary as a note, and is labelled only on the plans: relay those notes to the owner. Walls, windows, doors, and fixtures are found by the layer-name patterns in `references/layers.yaml`, leaving out blocks its furniture patterns name, such as a sofa symbol on the wall layer; when `read` finds no rooms or misses a kind, report blocked with the drawing's layer names: a new pattern is a change to this skill, made as a factory run. A PDF has no layers: each page is a floor, its walls are the lines in its heaviest pen, its scale comes from a `1:N` note or its labelled dimensions (printed in the summary), and it lists no doors, windows, or fixtures; a raster or scanned PDF exits 1.
2. **Relay each stop:** exit 3 lists what needs the owner and the flag that answers it. Show it to the owner, then rerun `read` with the answer:
   - a drawing with several sheets: `--sheet N`, repeated to read several sheets as floors;
   - furnishable rooms whose outline could not be closed, each with its closest outline: `--room NAME=x0,y0,x1,y1`, from the owner's marking or the closest outline the owner confirms, one per room, which also takes a room left as a note; it marks the room of that name whose label is nearest it, so floors sharing a room name are marked one by one;
   - a PDF whose dimension labels cannot be read, or whose labelled dimensions disagree by more than 3%: `--calibrate a,b=MM`, a horizontal span from x=a to x=b on the page in PDF points and its length in mm from the owner; it scales every page.
   Never guess an outline or a scale for the owner.
3. **Furnish:** `I furnish <project> [--variants 2|3]`. It writes `work/layouts.json`: two or three variants, each passing the layout check (furniture inside its room, clear of walls, other furniture, door swings, and, for pieces taller than a 900 mm sill, window sill zones, 600 mm beside beds, 900 mm walkways, a coffee table 400-450 mm from its seating, no furniture in the kitchen so its work triangle stays clear, fixed fixtures as drawn), differing in anchor walls or piece sets, each in a style. Pieces stand in groups: the sofa faces the tv unit on the opposite wall, centred on it, with the coffee table between and any armchair at the table's end; the bed is centred on its wall with a side table each side of its head. Coffee and side tables, used from a seat or bed, need no walkway of their own; seating is reached past its coffee table and a bed past its side tables, but every other piece, such as the tv unit, keeps its 900 mm walkway past them. The furnishable rooms (by name), their pieces and sizes are in `references/furniture.yaml`, the styles in `references/styles.yaml`; a room left unfurnished because its name matches no pattern is reported like a missed layer in step 1. Relay the summary's notes: rules with nothing to check (a PDF floor shows no doors or windows) and unverified outlines furnished. Exit 3 names each room no arrangement fits, with the item and rule its closest arrangement breaks, or says fewer different layouts fit than asked (rerun with the `--variants` it names): show it to the owner, and rerun `read` with `--room` if the outline is wrong.
4. **AI images, optional:** `I ai <project>` (alias `mood`) requests nothing: it renders the exact sources (a to-scale plan of each furnished room and floor into `work/2d/`, the Blender room views into `work/3d/`), then exits 3 with one question for every AI image not made yet: per variant a mood image per furnished room, an AI top view per furnished room and per floor redrawn from its plan, and an AI repaint of each 3D room view, with the count by kind and the cost, about USD 0.07 each, and the ceiling with up to two verifier retries each; or it exits 0 when all are made. Ask the owner that one question with the count and cost; only on the owner's yes for this run: `IK ai <project> --yes`, which writes them to `work/mood/`, `work/ai-top/`, and `work/ai-3d/` and reports the cost. Each prompt is built from the room or floor, its pieces and sizes, and the variant's style; an image whose prompt and source are unchanged is kept and never paid for again, and a rerun of `furnish` that changes a room needs a new yes. On no, go on without them.
5. **Portfolio:** `I portfolio <project>`. It writes `portfolio.pdf`: a cover, then per variant the furnished plan to scale with dimensions and room names and sizes, one sheet per room with furniture sizes and its 3D view, a cutaway of each floor, a furniture schedule, and a page per current AI image, captioned illustrative: a floor's AI top view after its plan, a room's AI top view and AI 3D view after its room sheet, the mood images after the schedule. The vector plan pages stay the measured truth. The 3D views are Blender renders (`scripts/render3d.py`, `scripts/blender_scene.py`) of the same plan and furniture as the 2D pages, each piece modelled by its type (a bed with headboard and pillows, a sofa with seat, back, and arms, tables on legs), from a fixed camera above the south east, walls cut low in front of the room shown; each takes about 30 s and is kept in `work/3d/`, so a rerun renders only the views whose scene changed. Its first summary line gives the views rendered and reused and the render time.
6. **Look before showing:** open the rendered pages and check that furniture sits inside its rooms, labels are legible, the plan matches the drawing, and every piece shows in the 3D views as its type, inside its room, in its style's colours. A fault: fix the input or rerun the step that made it; never show a page you have not looked at.
7. **Verdict:** show `portfolio.pdf` to the owner and record the verdict, with the variant chosen and any changes asked, in the project's `work/verdict.md`.
8. **Handle the exit code** of each command:
   - 0: written; report it and go on.
   - 1: an error (missing LibreDWG or Blender, a failed Blender render, an unreadable DWG, a raster or scanned PDF, a missing step's output, a file error, a missing `GEMINI_API_KEY`, or a Gemini error): show the message with its fix and report blocked.
   - 2: bad input (a usage error): fix the command from its message and rerun.
   - 3: needs the owner: relay it as in step 2 (or step 4 for `ai`) and rerun with the answer.

## Output

`.projects/civil/<project>/portfolio.pdf` with its variant count and page count, the cost of any AI images, and the owner's verdict. Report a blocked step with its message, its fix, and the command to rerun.

## Constraints

- Supported inputs are DWG, DXF, and vector PDF only; a raster or scanned PDF is rejected, never traced.
- Measurements come from the drawing; never invent a room size, outline, or scale.
- No building-code compliance check or claim; no cost estimate or product link for furniture; the layout is never written back to DWG or DXF.
- AI images only after one owner yes for this run covering all of them, with the count and cost shown first; they are illustrative, never the measured truth.

## Done when

- `I portfolio <project>` exited 0 and `.projects/civil/<project>/portfolio.pdf` exists.
- Every rendered page was looked at before the portfolio was shown.
- AI images, if any, were requested only after the owner's yes for this run, and their cost was reported.
- The owner's verdict is recorded in `work/verdict.md`, or the run is reported blocked with its rerun command.
