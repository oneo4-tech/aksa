**Prototype:** `prototype/furniture-drawing` (open prototypes/furniture-drawing/index.html; rebuild with `uv run prototypes/furniture-drawing/build.py <project>` and `build3d.py <project>`, both reusing the cached Gemini images in out/ai)

**Question:** How should furniture be drawn in the portfolio's 2D plans and 3D views of a furnished interior layout, instead of plain blocks? Compared on the owner's Dhanraj drawing, Variant A, LIVING and MASTER BEDROOM: 2D option 1 drawn plan symbols, option 2 AI top-view textures per piece, option 3 an AI-rendered top view per room; 3D as simple models, 3D-A a Blender render, 3D-B a Gemini repaint of the Blender render.

**Answer:** 2D plans use option 3, an AI-rendered top view of each furnished room. 3D uses 3D-A, a Blender render of the exact room and furniture, plus 3D-B, a Gemini repaint of that render. Every AI image also passes an independent verifier that compares it with its exact source (the drawn plan or the Blender render), lists gaps, issues, and changes, and gets them corrected or flagged.

**Why:**
- Option 3 looks like a premium brochure and kept the living room's layout, but in the master bedroom it invented windows, replaced the door with a hatch, and pushed the wardrobe into the wall.
- Option 2's textures were uneven: the wardrobe came back as an open cabinet in perspective and the TV unit at an angle.
- Option 1 is exact and free but reads as a technical drawing.
- 3D-A shows real furniture shapes (cushions, headboard, pillows, lamps, legs), exact and free at about 40 s a room, but its materials look like a model.
- 3D-B is photoreal and kept the layout, but turned the dresser into an upholstered bench.
- The AI options' changes are why the owner asked for an independent verifier with corrections.
- The prototype made 12 Gemini images for about USD 0.84, all owner approved.
