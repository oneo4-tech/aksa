"""PROTOTYPE, wipe me. Runs inside Blender: blender -b -P blender_scene.py -- scene.json out.png"""

import json
import math
import sys

import bpy

scene_file, out = sys.argv[sys.argv.index("--") + 1 :]
with open(scene_file) as handle:
    S = json.load(handle)

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.render.engine = "CYCLES"
sc.cycles.samples = 96
sc.cycles.use_denoising = True
sc.render.resolution_x, sc.render.resolution_y = 1400, 1050
sc.render.film_transparent = False
sc.view_settings.view_transform = "AgX"
sc.view_settings.look = "AgX - Medium High Contrast"
sc.view_settings.exposure = -0.6

world = bpy.data.worlds.new("w")
sc.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.92, 0.93, 0.95, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.5


def hex_rgba(h):
    h = h.lstrip("#")
    srgb = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb]
    return (*lin, 1)


MATS = {}


def material(name, colour, rough=0.6, sheen=0.0, wood=False):
    if name in MATS:
        return MATS[name]
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = rough
    if "Sheen Weight" in bsdf.inputs:
        bsdf.inputs["Sheen Weight"].default_value = sheen
    if wood:
        tex = nt.nodes.new("ShaderNodeTexWave")
        tex.inputs["Scale"].default_value = 9.0
        tex.inputs["Distortion"].default_value = 2.0
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        base = hex_rgba(colour)
        ramp.color_ramp.elements[0].color = tuple(c * 0.55 for c in base[:3]) + (1,)
        ramp.color_ramp.elements[1].color = base
        nt.links.new(tex.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    else:
        bsdf.inputs["Base Color"].default_value = hex_rgba(colour)
    MATS[name] = m
    return m


def cuboid(x0, y0, x1, y1, z0, z1, mat, bevel=0.012):
    sx, sy, sz = (x1 - x0) / 1000, (y1 - y0) / 1000, (z1 - z0) / 1000
    if min(sx, sy, sz) <= 0:
        return
    bpy.ops.mesh.primitive_cube_add(size=1, location=((x0 + x1) / 2000, (y0 + y1) / 2000, (z0 + z1) / 2000))
    o = bpy.context.object
    o.scale = (sx, sy, sz)
    bpy.ops.object.transform_apply(scale=True)
    if bevel:
        mod = o.modifiers.new("b", "BEVEL")
        mod.width = min(bevel, min(sx, sy, sz) / 3)
        mod.segments = 3
    bpy.ops.object.shade_smooth() if bevel else None
    o.data.materials.append(mat)


C = S["colours"]
M = {
    "wood": material("wood", C["furniture"], 0.45, wood=True),
    "dark": material("dark", "#3a2c22", 0.4, wood=True),
    "fabric": material("fabric", "#cfc3b0", 0.9, sheen=0.6),
    "linen": material("linen", "#f6f2ea", 0.85, sheen=0.4),
    "accent": material("accent", C["accent"], 0.8, sheen=0.4),
    "brass": material("brass", "#b08d57", 0.25),
    "black": material("black", "#141618", 0.2),
    "wall": material("wall", "#f2f0ec", 0.9),
    "floor": material("floor", "#a87b52", 0.5, wood=True),
    "glass": material("glass", "#a9c4d6", 0.1),
}
M["brass"].node_tree.nodes["Principled BSDF"].inputs["Metallic"].default_value = 1.0

x0, y0, x1, y1 = S["view"]
cuboid(x0, y0, x1, y1, -20, 0, M["floor"], bevel=0)
for a, b, h in S["walls"]:
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L < 10:
        continue
    bpy.ops.mesh.primitive_cube_add(size=1, location=((a[0] + b[0]) / 2000, (a[1] + b[1]) / 2000, h / 2000))
    o = bpy.context.object
    o.scale = (L / 1000, 0.04, h / 1000)
    o.rotation_euler[2] = math.atan2(dy, dx)
    o.data.materials.append(M["wall"])
for a, b in S["windows"]:
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L < 10:
        continue
    bpy.ops.mesh.primitive_cube_add(size=1, location=((a[0] + b[0]) / 2000, (a[1] + b[1]) / 2000, 0.45))
    o = bpy.context.object
    o.scale = (L / 1000, 0.02, 0.9)
    o.rotation_euler[2] = math.atan2(dy, dx)
    o.data.materials.append(M["wall"])
for part in S["parts"]:
    cuboid(*part["box"], part["z"][0], part["z"][1], M[part["mat"]], bevel=part.get("bevel", 0.012))

# light: a warm sun through the windows and a soft sky
bpy.ops.object.light_add(type="SUN", rotation=(math.radians(50), math.radians(10), math.radians(150)))
bpy.context.object.data.energy = 3.0
bpy.context.object.data.angle = math.radians(8)
bpy.context.object.data.color = (1.0, 0.95, 0.88)
cx, cy = (x0 + x1) / 2000, (y0 + y1) / 2000
size = max(x1 - x0, y1 - y0) / 1000
bpy.ops.object.light_add(type="AREA", location=(cx, cy, 3.2))
bpy.context.object.data.energy = 70 * size
bpy.context.object.data.size = size

# camera: high three-quarter view from the south-east, like the portfolio's 3D, in perspective
az, el = math.radians(S["azimuth"]), math.radians(S["elevation"])
dist = size * 1.55
bpy.ops.object.camera_add(
    location=(cx + dist * math.cos(el) * math.cos(az), cy + dist * math.cos(el) * math.sin(az), dist * math.sin(el))
)
cam = bpy.context.object
cam.data.lens = 32
target = bpy.data.objects.new("t", None)
target.location = (cx, cy, 0.3)
sc.collection.objects.link(target)
con = cam.constraints.new("TRACK_TO")
con.target = target
con.track_axis, con.up_axis = "TRACK_NEGATIVE_Z", "UP_Y"
sc.camera = cam
sc.render.filepath = out
bpy.ops.render.render(write_still=True)
