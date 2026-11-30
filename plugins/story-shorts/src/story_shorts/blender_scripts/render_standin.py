"""Render a character stand-in as a black silhouette on white, front and side. `story-shorts check-standin` runs this:

    blender -b <model>.blend -P render_standin.py -- --out DIR [--size 800]

Writes DIR/front.png (camera in front, looking along +Y: Blender's characters face -Y) and DIR/side.png (camera on
the +X side, looking along -X), orthographic, framed on the bounds of everything that renders. The model is not
changed on disk. DIR is made absolute: a relative render path resolves against the drive root in headless Blender.
"""
import argparse
import os
import sys

import bpy
from mathutils import Vector

from story_shorts.blender_lib import scene as clay_scene

VIEWS = {"front": (0.0, -1.0), "side": (1.0, 0.0)}  # direction from the subject to the camera (x, y)
MARGIN = 1.15
SHAPES = ("MESH", "CURVE", "SURFACE", "FONT", "META")


def _bounds(scene):
    pts = []
    for o in scene.objects:
        if o.hide_render or o.type not in SHAPES:
            continue
        pts += [o.matrix_world @ Vector(c) for c in o.bound_box]
    if not pts:
        return None
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return lo, hi


def main(argv):
    ap = argparse.ArgumentParser(prog="render_standin.py")
    ap.add_argument("--out", required=True)
    ap.add_argument("--size", type=int, default=800)
    a = ap.parse_args(argv)
    scene = bpy.context.scene
    b = _bounds(scene)
    if b is None:
        print("error: nothing in the file renders (no meshes)", file=sys.stderr, flush=True)
        return 1
    lo, hi = b
    centre, size = (lo + hi) / 2, hi - lo
    for o in scene.objects:
        if o.type == "LIGHT":
            o.hide_render = True
    r = scene.render
    r.engine = "BLENDER_WORKBENCH"
    r.resolution_x = r.resolution_y = a.size
    r.resolution_percentage = 100
    r.film_transparent = False
    r.use_border = False
    r.use_compositing = r.use_sequencer = False
    im = r.image_settings
    if hasattr(im, "media_type"):  # Blender 5.x
        im.media_type = "IMAGE"
    im.file_format, im.color_mode, im.color_depth = "PNG", "RGB", "8"
    scene.display.render_aa = "16"
    sh = scene.display.shading
    sh.light, sh.color_type, sh.single_color = "FLAT", "SINGLE", (0.0, 0.0, 0.0)
    sh.show_object_outline = sh.show_specular_highlight = sh.show_shadows = sh.show_cavity = False
    clay_scene._world(scene, 1.0)  # the plain white background (world colour and its node, as the clay pass does)
    sh.background_type = "WORLD"
    vs = scene.view_settings
    vs.view_transform, vs.look, vs.exposure, vs.gamma = "Standard", "None", 0.0, 1.0
    cam_data = bpy.data.cameras.new("standin_cam")
    cam_data.type = "ORTHO"
    cam_data.clip_start, cam_data.clip_end = 0.01, 100000.0
    cam = bpy.data.objects.new("standin_cam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam
    reach = max(size.x, size.y, size.z) * 3 + 1.0
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    for view, (dx, dy) in VIEWS.items():
        width = size.x if view == "front" else size.y
        cam_data.ortho_scale = max(size.z, width) * MARGIN
        cam.location = Vector((centre.x + dx * reach, centre.y + dy * reach, centre.z))
        cam.rotation_euler = (centre - cam.location).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = os.path.join(out, f"{view}.png")
        bpy.ops.render.render(write_still=True)
    print(f"standin: front.png and side.png in {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []))
