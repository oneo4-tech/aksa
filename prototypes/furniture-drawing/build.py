"""PROTOTYPE, wipe me. How should furniture be drawn in the 2D plans and 3D views? (#66)

Builds three options on the owner's Dhanraj Variant A LIVING and MASTER BEDROOM into out/, then
index.html with a switcher. Run from the repo root of this worktree:
    uv run --env-file <main repo>/.env prototypes/furniture-drawing/build.py <project dir>
Gemini images (options 2 and 3, 10 images, about USD 0.70, owner approved) are cached in out/ai/.
"""

import base64
import io
import json
import math
import os
import sys
import urllib.request
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Circle, FancyBboxPatch, Polygon
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "agentic/skills/civil/run-interior-layout/scripts"))
import portfolio

PROJECT = Path(sys.argv[1])
OUT = HERE / "out"
AI = OUT / "ai"
ROOMS = ["LIVING", "MASTER BEDROOM"]
MODEL = "gemini-3.1-flash-image"
URL = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
LINEN, INK = "#f4efe6", "#26313a"

plan = json.loads((PROJECT / "work/plan.json").read_text())
variant = json.loads((PROJECT / "work/layouts.json").read_text())["variants"][0]
style = variant["style"]
C = style["colours"]
floor = plan["floors"][0]
rooms = {r["name"]: r for r in variant["floors"][0]["rooms"] if r["name"] in ROOMS}
outlines = {r["name"]: r["outline"] for r in floor["rooms"]}


def shade(colour, f):
    return portfolio.shade(colour, f)


# ------------------------------------------------------------ local frame of a piece
def facing(item, items):
    """The wall side the piece's back is against; free-standing seating backs away from the nearest table."""
    if item["against"]:
        return item["against"]
    x0, y0, x1, y1 = item["box"]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    tables = [i for i in items if i is not item and i["kind"] in ("coffee table", "table")]
    if not tables:
        return "N"
    t = min(
        tables, key=lambda i: math.dist((cx, cy), ((i["box"][0] + i["box"][2]) / 2, (i["box"][1] + i["box"][3]) / 2))
    )
    tx, ty = (t["box"][0] + t["box"][2]) / 2, (t["box"][1] + t["box"][3]) / 2
    if abs(tx - cx) > abs(ty - cy):
        return "W" if tx > cx else "E"
    return "S" if ty > cy else "N"


def frame(box, side):
    """f(u, v): u along the back wall 0..1, v from the back 0..1, to plan x, y."""
    x0, y0, x1, y1 = box
    w, d = x1 - x0, y1 - y0
    return {
        "N": lambda u, v: (x0 + u * w, y1 - v * d),
        "S": lambda u, v: (x1 - u * w, y0 + v * d),
        "E": lambda u, v: (x1 - v * w, y1 - u * d),
        "W": lambda u, v: (x0 + v * w, y0 + u * d),
    }[side]


def length(box, side):
    """(along the back, depth) in mm."""
    w, d = box[2] - box[0], box[3] - box[1]
    return (w, d) if side in "NS" else (d, w)


# ------------------------------------------------------------ option 1: plan symbols
def quad(f, u0, v0, u1, v1):
    return [f(u0, v0), f(u1, v0), f(u1, v1), f(u0, v1)]


def poly(ax, pts, fc, ec=INK, lw=0.6, z=5):
    ax.add_patch(Polygon(pts, closed=True, fc=fc, ec=ec, lw=lw, zorder=z, joinstyle="round"))


def line(ax, f, a, b, lw=0.5, colour=INK, z=6):
    p, q = f(*a), f(*b)
    ax.plot([p[0], q[0]], [p[1], q[1]], color=colour, lw=lw, zorder=z, solid_capstyle="round")


def symbol(ax, item, items):
    side = facing(item, items)
    f = frame(item["box"], side)
    L, D = length(item["box"], side)
    wood, soft, accent = C["furniture"], shade(C["furniture"], 1.12), C["accent"]
    n = item["name"]
    if n == "double bed":
        poly(ax, quad(f, 0, 0, 1, 1), soft)
        poly(ax, quad(f, 0, 0, 1, 60 / D), wood)  # headboard
        for u0 in (0.06, 0.53):  # pillows
            poly(ax, quad(f, u0, 110 / D, u0 + 0.41, 420 / D), LINEN, lw=0.5)
        poly(ax, quad(f, 0.02, 0.36, 0.98, 1), shade(accent, 1.25), lw=0.5)  # duvet
        poly(ax, quad(f, 0.02, 0.36, 0.98, 0.43), LINEN, lw=0.5)  # turned sheet
        poly(ax, [f(0.98, 0.75), f(0.98, 1), f(0.72, 1)], LINEN, lw=0.5)  # folded corner
    elif n == "side table":
        poly(ax, quad(f, 0, 0, 1, 1), wood)
        c = f(0.5, 0.5)
        ax.add_patch(Circle(c, min(L, D) * 0.28, fc=LINEN, ec=INK, lw=0.5, zorder=6))
        ax.add_patch(Circle(c, min(L, D) * 0.08, fc=accent, ec="none", zorder=7))
    elif n == "wardrobe":
        poly(ax, quad(f, 0, 0, 1, 1), wood)
        doors = max(2, round(L / 600))
        for k in range(1, doors):
            line(ax, f, (k / doors, 0), (k / doors, 1))
        for k in range(doors):
            u = (k + 0.5) / doors + (0.08 if k % 2 == 0 else -0.08) / doors
            line(ax, f, (u, 0.8), (u, 0.92), lw=1.2, colour=accent)
        line(ax, f, (0.02, 0.15), (0.98, 0.15), lw=0.3)  # rail behind doors
    elif n in ("dresser", "sideboard"):
        poly(ax, quad(f, 0, 0, 1, 1), wood)
        for k in (1, 2):
            line(ax, f, (k / 3, 0), (k / 3, 1), lw=0.4)
        for k in range(3):
            line(ax, f, ((k + 0.35) / 3, 0.85), ((k + 0.65) / 3, 0.85), lw=1.1, colour=accent)
    elif n == "tv unit":
        poly(ax, quad(f, 0, 0, 1, 1), wood)
        poly(ax, quad(f, 0.12, 0.05, 0.88, 0.25), INK, lw=0.4)  # screen seen from above
        for k in (1, 2):
            line(ax, f, (k / 3, 0.35), (k / 3, 1), lw=0.4)
    elif n in ("three-seat sofa", "armchair"):
        arm = 170 / L
        back = 220 / D
        poly(ax, quad(f, 0, 0, 1, 1), soft)
        poly(ax, quad(f, 0, 0, 1, back), wood)
        poly(ax, quad(f, 0, 0, arm, 1), wood)
        poly(ax, quad(f, 1 - arm, 0, 1, 1), wood)
        seats = 3 if n == "three-seat sofa" else 1
        span = (1 - 2 * arm) / seats
        for k in range(seats):
            u0 = arm + k * span
            poly(ax, quad(f, u0 + 0.01, back + 0.03, u0 + span - 0.01, 0.97), LINEN, lw=0.5)
            poly(ax, quad(f, u0 + 0.03, back - 0.02, u0 + span - 0.03, back + 0.12), shade(accent, 1.3), lw=0.4)
    elif n == "coffee table":
        x0, y0, x1, y1 = item["box"]
        ax.add_patch(
            FancyBboxPatch(
                (x0, y0), x1 - x0, y1 - y0, boxstyle="round,pad=0,rounding_size=80", fc=wood, ec=INK, lw=0.6, zorder=5
            )
        )
        ax.add_patch(
            FancyBboxPatch(
                (x0 + 90, y0 + 90),
                x1 - x0 - 180,
                y1 - y0 - 180,
                boxstyle="round,pad=0,rounding_size=50",
                fc=shade(wood, 1.15),
                ec=INK,
                lw=0.4,
                zorder=6,
            )
        )
        c = ((x0 + x1) / 2, (y0 + y1) / 2)
        ax.add_patch(Circle(c, 70, fc=LINEN, ec=INK, lw=0.4, zorder=7))
    else:
        poly(ax, quad(f, 0, 0, 1, 1), wood)


def draw_symbols(ax, items):
    for item in items:
        symbol(ax, item, items)


# ------------------------------------------------------------ 3D furniture models
def box3(x0, y0, x1, y1, z0, z1, colour):
    v = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    sides = [((0, 1, 5, 4), 0.78), ((1, 2, 6, 5), 0.68), ((2, 3, 7, 6), 0.84), ((3, 0, 4, 7), 0.74)]
    faces = [([v[i] for i in (4, 5, 6, 7)], colour)]
    faces += [([v[i] for i in idx], shade(colour, s)) for idx, s in sides]
    return faces


def lbox(f, u0, v0, u1, v1, z0, z1, colour):
    (ax_, ay), (bx, by) = f(u0, v0), f(u1, v1)
    return box3(min(ax_, bx), min(ay, by), max(ax_, bx), max(ay, by), z0, z1, colour)


def model(item, items):
    side = facing(item, items)
    f = frame(item["box"], side)
    L, D = length(item["box"], side)
    wood, soft, accent = C["furniture"], shade(C["furniture"], 1.12), C["accent"]
    n, faces = item["name"], []
    if n == "double bed":
        faces += lbox(f, 0, 60 / D, 1, 1, 0, 280, wood)
        faces += lbox(f, 0.02, 70 / D, 0.98, 0.98, 280, 480, LINEN)
        faces += lbox(f, 0.02, 0.36, 0.98, 0.98, 480, 510, shade(accent, 1.25))
        faces += lbox(f, 0, 0, 1, 60 / D, 0, 1050, wood)
        for u0 in (0.06, 0.53):
            faces += lbox(f, u0, 110 / D, u0 + 0.41, 420 / D, 480, 600, LINEN)
    elif n in ("three-seat sofa", "armchair"):
        arm, back = 170 / L, 220 / D
        faces += lbox(f, arm, back, 1 - arm, 1, 0, 420, soft)
        faces += lbox(f, 0, 0, 1, back, 0, 850, wood)
        faces += lbox(f, 0, back, arm, 1, 0, 620, wood)
        faces += lbox(f, 1 - arm, back, 1, 1, 0, 620, wood)
    elif n in ("coffee table", "side table"):
        h = 420 if n == "coffee table" else 550
        faces += lbox(f, 0, 0, 1, 1, h - 40, h, wood)
        leg_u, leg_v = 50 / L, 50 / D
        for u, v in ((0.03, 0.03), (0.97 - leg_u, 0.03), (0.03, 0.97 - leg_v), (0.97 - leg_u, 0.97 - leg_v)):
            faces += lbox(f, u, v, u + leg_u, v + leg_v, 0, h - 40, shade(wood, 0.8))
        if n == "side table":
            faces += lbox(f, 0.3, 0.3, 0.7, 0.7, h, h + 300, LINEN)
    elif n == "tv unit":
        faces += lbox(f, 0, 0, 1, 1, 0, 500, wood)
        faces += lbox(f, 0.12, 0.05, 0.88, 0.14, 500, 1150, INK)
    elif n == "wardrobe":
        faces += lbox(f, 0, 0, 1, 1, 0, 2100, wood)
    else:
        faces += lbox(f, 0, 0, 1, 1, 0, 800, wood)
    return faces


# ------------------------------------------------------------ option 2: AI top-view textures
def gemini(parts, aspect):
    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": aspect}},
    }
    req = urllib.request.Request(
        URL,
        json.dumps(body).encode(),
        {"Content-Type": "application/json", "x-goog-api-key": os.environ["GEMINI_API_KEY"]},
    )
    with urllib.request.urlopen(req, timeout=180) as r:
        answer = json.load(r)
    data = next(
        p["inlineData"]["data"] for c in answer["candidates"] for p in c["content"]["parts"] if "inlineData" in p
    )
    return base64.b64decode(data)


ASPECTS = {
    "1:1": 1,
    "4:3": 4 / 3,
    "3:4": 3 / 4,
    "16:9": 16 / 9,
    "9:16": 9 / 16,
    "3:2": 1.5,
    "2:3": 2 / 3,
    "21:9": 21 / 9,
}


def aspect_for(ratio):
    return min(ASPECTS, key=lambda k: abs(math.log(ASPECTS[k] / ratio)))


def texture(item, items):
    """Top view, back edge at the top of the image, cached by piece name."""
    side = facing(item, items)
    L, D = length(item["box"], side)
    path = AI / f"texture-{item['name'].replace(' ', '-')}.png"
    if not path.exists():
        prompt = (
            f"Strict top-down orthographic view, straight from above, of a single {item['name']} for a furnished "
            f"architectural floor plan, {L:.0f} mm wide and {D:.0f} mm deep, its back edge at the top of the image. "
            f"Style: {style['name']}, {style['look']}. Photoreal materials, soft even light, no perspective, no shadow "
            "beyond the piece, plain pure white background filling the rest, no text, no people, no room."
        )
        path.write_bytes(gemini([{"text": prompt}], aspect_for(L / D)))
        print("requested", path.name)
    img = plt.imread(io.BytesIO(path.read_bytes()), format="png" if path.read_bytes()[:4] == b"\x89PNG" else "jpg")
    if img.dtype != np.float32 and img.max() > 1:
        img = img / 255.0
    if img.shape[2] == 3:
        img = np.dstack([img, np.ones(img.shape[:2])])
    white = (img[..., :3] > 0.93).all(axis=2)
    img[..., 3] = np.where(white, 0, 1)
    rows, cols = np.where(~white)
    if rows.size:  # crop the margin the model leaves round the piece, so it fills its exact box
        img = img[rows.min() : rows.max() + 1, cols.min() : cols.max() + 1]
    k = {"N": 0, "S": 2, "W": 1, "E": -1}[side]
    return np.rot90(img, k)


def draw_textures(ax, items):
    for item in items:
        x0, y0, x1, y1 = item["box"]
        ax.imshow(texture(item, items), extent=(x0, x1, y0, y1), zorder=5, interpolation="antialiased")


# ------------------------------------------------------------ figures
def plan_figure(name, draw):
    box = portfolio.grow(outlines[name], 450)
    w, h = box[2] - box[0], box[3] - box[1]
    fig = plt.figure(figsize=(w / 600, h / 600), dpi=150)
    ax = fig.add_axes([0, 0, 1, 1])
    portfolio.draw_floor(ax, floor, {name}, C)
    if draw:
        draw(ax, rooms[name]["items"])
    ax.set_xlim(box[0], box[2])
    ax.set_ylim(box[1], box[3])
    ax.set_aspect("equal")
    ax.axis("off")
    return fig


def blocks(ax, items):
    portfolio.draw_items(ax, items, C, "{name}", 6)


def model_figure(name, models):
    view = portfolio.grow(outlines[name], 300)
    faces = portfolio.scene(floor, [], view, {name}, C)
    for item in rooms[name]["items"]:
        faces += (
            model(item, rooms[name]["items"])
            if models
            else portfolio.box_faces(
                item["box"],
                portfolio.layout.CATALOGUE["pieces"][item["name"]]["height"],
                C["furniture"],
                item["against"],
            )
        )
    fig = plt.figure(figsize=(8, 6), dpi=130)
    ax = fig.add_axes([0, 0, 1, 1], projection="3d")
    polys, cols = zip(*faces)
    ax.add_collection3d(
        Poly3DCollection(polys, facecolors=cols, edgecolors=[shade(c, 0.92) for c in cols], linewidths=0.25)
    )
    top = max(z for p in polys for *_, z in p)
    ax.set_xlim(view[0], view[2])
    ax.set_ylim(view[1], view[3])
    ax.set_zlim(0, top)
    ax.set_box_aspect((view[2] - view[0], view[3] - view[1], top))
    ax.view_init(elev=portfolio.ELEVATION, azim=portfolio.AZIMUTH)
    ax.set_axis_off()
    return fig


def save(fig, path):
    fig.savefig(path, facecolor="white")
    plt.close(fig)
    return path


def ai_plan(name, source):
    path = AI / f"rendered-{name.lower().replace(' ', '-')}.png"
    if not path.exists():
        img = source.read_bytes()
        h, w = plt.imread(source).shape[:2]
        prompt = (
            "Redraw this furnished architectural floor plan as a photoreal top-down rendered plan, like a premium "
            "interior design brochure. Keep every wall, door swing, window and every piece of furniture exactly where "
            "it is, at exactly the same size and orientation; add no furniture, move nothing, keep the room shape and "
            f"the framing. Style: {style['name']}, {style['look']}; warm oak floor, linen fabrics, soft daylight from "
            "above, subtle contact shadows. No text, no labels, no people."
        )
        parts = [{"inlineData": {"mimeType": "image/png", "data": base64.b64encode(img).decode()}}, {"text": prompt}]
        path.write_bytes(gemini(parts, aspect_for(w / h)))
        print("requested", path.name)
    return path


def main():
    AI.mkdir(parents=True, exist_ok=True)
    pages = {}
    for name in ROOMS:
        key = name.lower().replace(" ", "-")
        now2d = save(plan_figure(name, blocks), OUT / f"now-{key}-2d.png")
        now3d = save(model_figure(name, False), OUT / f"now-{key}-3d.png")
        o1 = save(plan_figure(name, draw_symbols), OUT / f"o1-{key}-2d.png")
        m3 = save(model_figure(name, True), OUT / f"o1-{key}-3d.png")
        o2 = save(plan_figure(name, draw_textures), OUT / f"o2-{key}-2d.png")
        o3 = ai_plan(name, o1)
        pages[name] = {"now": (now2d, now3d), "1": (o1, m3), "2": (o2, m3), "3": (o3, m3)}
        a3d, b3d = OUT / f"a-{key}-3d.png", AI / f"b-{key}-3d.png"
        if a3d.exists():
            pages[name]["3A"] = (o3, a3d)
        if b3d.exists():
            pages[name]["3B"] = (o3, b3d)
    write_html(pages)


def uri(path):
    data = Path(path).read_bytes()
    mime = "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def write_html(pages):
    options = {
        "now": "Today: plain blocks (what T5/T6 draw)",
        "1": "Option 1: drawn plan symbols + 3D furniture models (free, exact, repeatable)",
        "2": "Option 2: AI top-view textures per piece, placed at exact size (one-off cost per piece type, then cached) + 3D models",
        "3": "Option 3: AI-rendered top view of each room's plan (per-run cost; not guaranteed to scale) + 3D models",
        "3A": "Option 3 2D + 3D-A: Blender render of the exact room and furniture (free, exact, about 40 s per room)",
        "3B": "Option 3 2D + 3D-B: Gemini repaint of the 3D-A render (photoreal; may change pieces, e.g. dresser became a bench)",
    }
    options = {k: v for k, v in options.items() if all(k in pages[n] for n in ROOMS)}
    blocks_html = []
    for opt, title in options.items():
        cards = "".join(
            f'<section><h3>{name}</h3><div class="pair"><figure><img src="{uri(pages[name][opt][0])}"><figcaption>2D plan</figcaption></figure>'
            f'<figure><img src="{uri(pages[name][opt][1])}"><figcaption>3D view</figcaption></figure></div></section>'
            for name in ROOMS
        )
        blocks_html.append(f'<div class="opt" id="opt-{opt}"><h2>{title}</h2>{cards}</div>')
    buttons = "".join(
        f'<button data-o="{o}">{"Today" if o == "now" else ("3 + 3D-" + o[1] if len(o) == 2 else "Option " + o)}</button>'
        for o in options
    )
    html = f"""<!doctype html><html><head><meta charset="utf-8"><title>PROTOTYPE furniture-drawing</title>
<style>body{{font:14px system-ui;margin:0;background:#fafafa;color:#1e2a33}}.banner{{background:#b5472f;color:#fff;padding:6px 16px;font-weight:700}}
#question{{padding:12px 16px;background:#fff;border-bottom:1px solid #ddd}}nav{{padding:10px 16px}}button{{margin-right:6px;padding:6px 12px;border:1px solid #888;background:#fff;border-radius:4px;cursor:pointer}}
button.on{{background:#1e2a33;color:#fff}}.opt{{display:none;padding:0 16px 24px}}.opt.on{{display:block}}.pair{{display:flex;gap:16px;flex-wrap:wrap}}
figure{{margin:0;background:#fff;border:1px solid #ddd;padding:8px;flex:1 1 420px}}img{{max-width:100%;max-height:70vh;display:block;margin:auto}}figcaption{{color:#667;font-size:12px;text-align:center}}</style></head>
<body><div class="banner">PROTOTYPE, throwaway, not the product (#66)</div>
<div id="question"><b>Question:</b> how should furniture be drawn in the portfolio's 2D plans and 3D views of a furnished interior layout? Three options on the Dhanraj drawing, Variant A ({style["name"]}), LIVING and MASTER BEDROOM, against what T5 and T6 draw today. The 3D views of options 1 to 3 share the same furniture models; option 3 only changes the 2D plan.</div>
<nav>{buttons}</nav>{"".join(blocks_html)}
<script>const b=[...document.querySelectorAll('button')];function show(o){{b.forEach(x=>x.classList.toggle('on',x.dataset.o==o));document.querySelectorAll('.opt').forEach(x=>x.classList.toggle('on',x.id=='opt-'+o));}}b.forEach(x=>x.onclick=()=>show(x.dataset.o));show(new URLSearchParams(location.search).get('variant')||'1');</script>
</body></html>"""
    (HERE / "index.html").write_text(html)
    print("wrote", HERE / "index.html")


if __name__ == "__main__":
    main()
