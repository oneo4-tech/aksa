"""Build and render one scene description of scripts/render3d.py inside Blender (#66).

Run by render3d.run_blender: blender -b --factory-startup -P blender_scene.py -- SCENE.json OUT.png

It holds no layout logic: every box, wall line, height, material colour, light, and camera position
comes from the description, in plan millimetres; this script only turns them into Blender objects,
materials, and a Cycles render. It writes OUT.objects.json, each piece part it built as
"<piece index> <piece name>: <part>", before it renders OUT.png.
"""

import json
import math
import sys
from pathlib import Path

import bpy

WALL_THICKNESS = 40  # mm: a plan wall line is drawn as a slab this thick
MM = 1 / 1000  # Blender works in metres


def linear(colour: str) -> tuple[float, float, float, float]:
    """'#rrggbb' in sRGB as linear RGBA."""
    srgb = [int(colour[k : k + 2], 16) / 255 for k in (1, 3, 5)]
    return (*(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb), 1.0)


def scaled(rgba, factor: float):
    return (*(min(1.0, c * factor) for c in rgba[:3]), 1.0)


def grain(nodes, links, colour: str, stretch: float, contrast: float):
    """A fine wood grain in colour: noise streaked along x in object space, shown as low-contrast colour
    and as a slight bump. Returns the colour and height outputs."""
    coordinates = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (1.0, stretch, stretch)  # streaks along x on every face
    noise = nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 6.0
    noise.inputs["Detail"].default_value = 3.0
    noise.inputs["Distortion"].default_value = 1.2
    ramp = nodes.new("ShaderNodeValToRGB")
    base = linear(colour)
    ramp.color_ramp.elements[0].position, ramp.color_ramp.elements[0].color = 0.35, scaled(base, 1 - contrast)
    ramp.color_ramp.elements[1].position, ramp.color_ramp.elements[1].color = 0.7, scaled(base, 1 + contrast / 3)
    links.new(coordinates.outputs["Object"], mapping.inputs["Vector"])
    links.new(mapping.outputs["Vector"], noise.inputs["Vector"])
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    return ramp.outputs["Color"], noise.outputs["Fac"]


def material(name: str, colour: str):
    """The material for a description material name, in its colour: grained wood, soft fabric, metal, glass, or plain."""
    made = bpy.data.materials.new(name)
    made.use_nodes = True
    nodes, links = made.node_tree.nodes, made.node_tree.links
    shader = nodes["Principled BSDF"]
    inputs = shader.inputs
    inputs["Base Color"].default_value = linear(colour)
    inputs["Roughness"].default_value = 0.6
    bump = nodes.new("ShaderNodeBump")
    bumped = False
    if name in ("wood", "dark", "floor"):
        tone, height = grain(nodes, links, colour, 40.0, 0.12)
        if name == "floor":  # planks 1200 x 180 mm with thin dark joints
            bricks = nodes.new("ShaderNodeTexBrick")
            bricks.inputs["Scale"].default_value = 1.0
            bricks.inputs["Brick Width"].default_value = 1.2
            bricks.inputs["Row Height"].default_value = 0.18
            bricks.inputs["Mortar Size"].default_value = 0.002
            bricks.inputs["Color1"].default_value = (1, 1, 1, 1)
            bricks.inputs["Color2"].default_value = (0.92, 0.92, 0.92, 1)
            bricks.inputs["Mortar"].default_value = (0.45, 0.45, 0.45, 1)
            links.new(nodes["Texture Coordinate"].outputs["Object"], bricks.inputs["Vector"])
            mix = nodes.new("ShaderNodeMix")
            mix.data_type, mix.blend_type = "RGBA", "MULTIPLY"
            mix.inputs["Factor"].default_value = 1.0
            links.new(tone, mix.inputs["A"])
            links.new(bricks.outputs["Color"], mix.inputs["B"])
            tone = mix.outputs["Result"]
        links.new(tone, inputs["Base Color"])
        links.new(height, bump.inputs["Height"])
        bump.inputs["Strength"].default_value = 0.04
        inputs["Roughness"].default_value = 0.45 if name != "dark" else 0.4
        bumped = True
    elif name in ("fabric", "linen", "accent"):  # soft woven cloth: velvety sheen and a fine weave bump
        weave = nodes.new("ShaderNodeTexNoise")
        weave.inputs["Scale"].default_value = 900.0
        weave.inputs["Detail"].default_value = 2.0
        links.new(weave.outputs["Fac"], bump.inputs["Height"])
        bump.inputs["Strength"].default_value = 0.12
        inputs["Roughness"].default_value = 0.95
        inputs["Sheen Weight"].default_value = 0.8
        inputs["Sheen Roughness"].default_value = 0.6
        bumped = True
    elif name == "brass":
        inputs["Metallic"].default_value = 1.0
        inputs["Roughness"].default_value = 0.3
    elif name == "black":
        inputs["Roughness"].default_value = 0.2
    elif name == "glass":
        inputs["Roughness"].default_value = 0.08  # opaque and glossy: transmission would slow the render for little
    elif name in ("tile", "fixture"):
        inputs["Roughness"].default_value = 0.35
    else:  # wall, ground
        inputs["Roughness"].default_value = 0.9
    if bumped:
        links.new(bump.outputs["Normal"], inputs["Normal"])
    return made


def prism(name: str, corners, z, made, bevel: float = 0):
    """An object of the quad corners (plan mm) raised from z[0] to z[1] mm, its edges bevelled bevel mm."""
    low, high = z[0] * MM, z[1] * MM
    points = [(x * MM, y * MM, h) for h in (low, high) for x, y in corners]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(points, [], faces)
    mesh.materials.append(made)
    shape = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(shape)
    smallest = min(math.dist(corners[0], corners[1]), math.dist(corners[1], corners[2]), z[1] - z[0])
    if bevel and smallest > 0:
        modifier = shape.modifiers.new("bevel", "BEVEL")
        modifier.width = min(bevel, smallest / 3) * MM
        modifier.segments = 3
        modifier.harden_normals = True
        for polygon in mesh.polygons:
            polygon.use_smooth = True
    return shape


def box(name: str, extent, z, made, bevel: float = 0):
    x0, y0, x1, y1 = extent
    return prism(name, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], z, made, bevel)


def wall(line, z, made):
    """A slab WALL_THICKNESS mm thick centred on the plan line."""
    (x0, y0, x1, y1), half = line, WALL_THICKNESS / 2
    length = math.dist((x0, y0), (x1, y1))
    if length < 1:
        return
    nx, ny = -(y1 - y0) / length * half, (x1 - x0) / length * half
    prism("wall", [(x0 - nx, y0 - ny), (x1 - nx, y1 - ny), (x1 + nx, y1 + ny), (x0 + nx, y0 + ny)], z, made)


def build(scene: dict) -> list[str]:
    """The description's objects; returns the piece parts built, as '<piece index> <piece name>: <part>'."""
    made = {name: material(name, colour) for name, colour in scene["materials"].items()}
    box("ground", scene["ground"], (-30, -10), made["ground"])
    for floor in scene["floors"]:
        box("floor", floor["box"], (-10, 0), made[floor["material"]])
    for line in scene["walls"]:
        wall(line["line"], line["z"], made[line["material"]])
    for fixture in scene["fixtures"]:
        box("fixture", fixture["box"], fixture["z"], made[fixture["material"]], 10)
    for k, piece in enumerate(scene["pieces"]):
        for part in piece["parts"]:
            shape = box(
                f"{k} {piece['name']}: {part['part']}", part["box"], part["z"], made[part["material"]], part["bevel"]
            )
            shape["piece"], shape["piece name"], shape["part"] = k, piece["name"], part["part"]
    return [f"{o['piece']} {o['piece name']}: {o['part']}" for o in bpy.data.objects if "part" in o]


def light_and_camera(scene: dict) -> None:
    for spec in scene["lights"]:
        data = bpy.data.lights.new(spec["type"].lower(), spec["type"])
        data.energy, data.color = spec["energy"], spec["colour"]
        light = bpy.data.objects.new(spec["type"].lower(), data)
        if spec["type"] == "SUN":
            data.angle = math.radians(spec["angle"])
            light.rotation_euler = [math.radians(a) for a in spec["rotation"]]
        else:
            data.size = spec["size"] * MM
            light.location = [v * MM for v in spec["location"]]
        bpy.context.scene.collection.objects.link(light)
    target = bpy.data.objects.new("target", None)
    target.location = [v * MM for v in scene["camera"]["target"]]
    camera_data = bpy.data.cameras.new("camera")
    camera_data.lens = scene["camera"]["lens"]
    camera = bpy.data.objects.new("camera", camera_data)
    camera.location = [v * MM for v in scene["camera"]["location"]]
    aim = camera.constraints.new("TRACK_TO")
    aim.target, aim.track_axis, aim.up_axis = target, "TRACK_NEGATIVE_Z", "UP_Y"
    for thing in (target, camera):
        bpy.context.scene.collection.objects.link(thing)
    bpy.context.scene.camera = camera


def settings(scene: dict, out: Path) -> None:
    render = bpy.context.scene.render
    render.engine = "CYCLES"
    bpy.context.scene.cycles.samples = scene["render"]["samples"]
    bpy.context.scene.cycles.use_denoising = True
    bpy.context.scene.cycles.adaptive_threshold = 0.03  # with the denoiser, fewer bounces and an earlier stop
    bpy.context.scene.cycles.max_bounces = 6  # keep a room's render near half a minute
    bpy.context.scene.cycles.diffuse_bounces = 3
    bpy.context.scene.cycles.glossy_bounces = 2
    render.resolution_x, render.resolution_y = scene["render"]["resolution"]
    render.resolution_percentage = 100
    render.filepath = str(out)
    view = bpy.context.scene.view_settings
    view.view_transform, view.look, view.exposure = "AgX", "AgX - Medium High Contrast", -0.6
    world = bpy.data.worlds.new("sky")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.92, 0.93, 0.95, 1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.5
    bpy.context.scene.world = world


def main() -> int:
    description, out = (Path(a) for a in sys.argv[sys.argv.index("--") + 1 :])
    scene = json.loads(description.read_text())
    bpy.ops.wm.read_factory_settings(use_empty=True)
    parts = build(scene)
    light_and_camera(scene)
    settings(scene, out)
    out.with_suffix(".objects.json").write_text(json.dumps(parts))
    bpy.ops.render.render(write_still=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
