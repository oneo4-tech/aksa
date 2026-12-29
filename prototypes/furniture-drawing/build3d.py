"""PROTOTYPE, wipe me. 3D candidates for #66: 3D-A Blender render, 3D-B Gemini repaint of 3D-A.

uv run --env-file <main repo>/.env prototypes/furniture-drawing/build3d.py <project dir>
"""

import base64
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WITH_AI = "--ai" in sys.argv
sys.argv = [sys.argv[0], sys.argv[1]]
spec = importlib.util.spec_from_file_location("proto", HERE / "build.py")
proto = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proto)

CUT_FAR, CUT_NEAR = 2400, 450  # far walls full height, camera-side walls low


def parts(item, items):
    side = proto.facing(item, items)
    f = proto.frame(item["box"], side)
    L, D = proto.length(item["box"], side)
    n, out = item["name"], []

    def p(u0, v0, u1, v1, z0, z1, mat, bevel=0.012):
        (ax, ay), (bx, by) = f(u0, v0), f(u1, v1)
        out.append(
            {"box": [min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)], "z": [z0, z1], "mat": mat, "bevel": bevel}
        )

    if n == "double bed":
        p(0, 60 / D, 1, 1, 80, 300, "wood")
        p(0.02, 80 / D, 0.98, 0.99, 300, 500, "linen", 0.05)
        p(0.0, 0.36, 1.0, 1.0, 470, 530, "accent", 0.03)
        p(0, 0, 1, 60 / D, 0, 1100, "wood", 0.02)
        for u0 in (0.07, 0.53):
            p(u0, 110 / D, u0 + 0.4, 420 / D, 500, 640, "linen", 0.06)
    elif n in ("three-seat sofa", "armchair"):
        arm, back = 170 / L, 230 / D
        p(0.02, 0.02, 0.98, 0.98, 60, 260, "fabric", 0.03)
        seats = 3 if n == "three-seat sofa" else 1
        span = (1 - 2 * arm) / seats
        for k in range(seats):
            u0 = arm + k * span
            p(u0 + 0.005, back, u0 + span - 0.005, 0.98, 260, 430, "fabric", 0.05)
            p(u0 + 0.01, back * 0.35, u0 + span - 0.01, back + 0.08, 400, 820, "fabric", 0.06)
        p(0, 0, 1, back * 0.4, 60, 760, "fabric", 0.04)
        p(0, 0, arm, 1, 60, 600, "fabric", 0.05)
        p(1 - arm, 0, 1, 1, 60, 600, "fabric", 0.05)
        for u, v in ((0.03, 0.05), (0.95, 0.05), (0.03, 0.93), (0.95, 0.93)):
            p(u, v, u + 0.02, v + 0.02, 0, 60, "dark", 0)
    elif n in ("coffee table", "side table"):
        h = 420 if n == "coffee table" else 550
        p(0, 0, 1, 1, h - 35, h, "wood", 0.01)
        lu, lv = 45 / L, 45 / D
        for u, v in ((0.04, 0.04), (0.96 - lu, 0.04), (0.04, 0.96 - lv), (0.96 - lu, 0.96 - lv)):
            p(u, v, u + lu, v + lv, 0, h - 35, "wood", 0.005)
        if n == "side table":
            p(0.4, 0.4, 0.6, 0.6, h, h + 300, "brass", 0.01)
            p(0.25, 0.25, 0.75, 0.75, h + 300, h + 480, "linen", 0.03)
        else:
            p(0.6, 0.3, 0.75, 0.55, h, h + 120, "linen", 0.02)
    elif n == "tv unit":
        p(0, 0, 1, 1, 80, 500, "wood")
        for k in (1, 2):
            p(k / 3 - 0.004, 0.99, k / 3 + 0.004, 1.0, 120, 460, "dark", 0)
        p(0.45, 0.25, 0.55, 0.45, 500, 560, "black", 0.005)
        p(0.12, 0.3, 0.88, 0.36, 560, 1150, "black", 0.005)
    elif n == "wardrobe":
        p(0, 0, 1, 1, 0, 2100, "wood", 0.01)
        doors = max(2, round(L / 600))
        for k in range(1, doors):
            p(k / doors - 0.003, 0.99, k / doors + 0.003, 1.0, 50, 2050, "dark", 0)
        for k in range(doors):
            u = (k + 0.5) / doors + (0.1 if k % 2 == 0 else -0.1) / doors
            p(u, 1.0, u + 0.01, 1.03, 900, 1300, "brass", 0.003)
    else:  # dresser, sideboard
        p(0, 0, 1, 1, 80, 800, "wood")
        for k in range(3):
            p((k + 0.35) / 3, 1.0, (k + 0.65) / 3, 1.03, 600, 620, "brass", 0.003)
    return out


def scene_json(name):
    outline = proto.outlines[name]
    view = proto.portfolio.grow(outline, 250)
    cx, cy = (outline[0] + outline[2]) / 2, (outline[1] + outline[3]) / 2

    def clip(seg):
        return proto.portfolio.clip(seg, view)

    walls, windows = [], []
    for seg in proto.floor["walls"]:
        part = clip(seg)
        if not part:
            continue
        mx, my = (part[0] + part[2]) / 2, (part[1] + part[3]) / 2
        near = mx > cx + 300 or my < cy - 300  # east or south of the room: the camera side
        walls.append([[part[0] - cx, part[1] - cy], [part[2] - cx, part[3] - cy], CUT_NEAR if near else CUT_FAR])
    for seg in proto.floor["windows"]:
        if part := clip(seg):
            windows.append([[part[0] - cx, part[1] - cy], [part[2] - cx, part[3] - cy]])
    items = proto.rooms[name]["items"]
    ps = []
    for item in items:
        for q in parts(item, items):
            b = q["box"]
            q["box"] = [b[0] - cx, b[1] - cy, b[2] - cx, b[3] - cy]
            ps.append(q)
    return {
        "view": [view[0] - cx, view[1] - cy, view[2] - cx, view[3] - cy],
        "walls": walls,
        "windows": windows,
        "parts": ps,
        "colours": proto.C,
        "azimuth": -58,
        "elevation": 42,
    }


def main():
    for name in proto.ROOMS:
        key = name.lower().replace(" ", "-")
        js = proto.OUT / f"a-{key}.json"
        js.write_text(json.dumps(scene_json(name)))
        png = proto.OUT / f"a-{key}-3d.png"
        subprocess.run(
            ["blender", "-b", "--factory-startup", "-P", str(HERE / "blender_scene.py"), "--", str(js), str(png)],
            check=True,
            capture_output=True,
        )
        print("rendered", png.name)
        ai = proto.AI / f"b-{key}-3d.png"
        if WITH_AI and not ai.exists():
            prompt = (
                "Repaint this 3D view of a furnished room as a photoreal interior visualisation from the same camera. "
                "Keep every wall, wall height, opening and every piece of furniture exactly where it is, same size, same "
                "shape and orientation; add no furniture, move nothing, keep the cut-away walls and the framing. "
                f"Style: {proto.style['name']}, {proto.style['look']}; real oak, linen and boucle textures, soft daylight, "
                "gentle shadows. No text, no people."
            )
            parts_ = [
                {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(png.read_bytes()).decode()}},
                {"text": prompt},
            ]
            ai.write_bytes(proto.gemini(parts_, "4:3"))
            print("requested", ai.name)


main()
