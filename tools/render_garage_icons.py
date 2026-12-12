"""Render one small transparent portrait per machine with Blender in background mode.

    blender -b --factory-startup -P tools/render_garage_icons.py
"""
import json
from pathlib import Path

import bpy
from mathutils import Vector

ASSETS = Path(__file__).resolve().parents[1] / "assets"
OUT = ASSETS / "ui" / "garage"


def aim(obj, position, center):
    obj.location = center + Vector(position)
    obj.rotation_euler = (center - obj.location).to_track_quat("-Z", "Y").to_euler()


def render(ride):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 56
    scene.cycles.max_bounces = 2
    scene.cycles.use_denoising = True
    for option in dir(scene.render):
        if option.startswith('use_stamp_'):
            setattr(scene.render, option, False)
    scene.view_settings.view_transform = "Standard"
    scene.render.film_transparent = True
    scene.render.resolution_x = 168
    scene.render.resolution_y = 112
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.compression = 100
    scene.world = bpy.data.worlds.new("Fill")
    scene.world.color = (0.46, 0.55, 0.68)
    bpy.ops.import_scene.gltf(filepath=str(ASSETS / ride["model"]))
    bpy.context.view_layer.update()
    points = [ob.matrix_world @ vertex.co for ob in scene.objects if ob.type == "MESH"
              for vertex in ob.data.vertices]

    bpy.ops.object.camera_add()
    camera = scene.camera = bpy.context.object
    camera.data.type = "ORTHO"
    # The front points toward the lower left in every bay.
    direction = Vector((-5.0, 5.8, 4.1))
    aim(camera, direction, Vector())
    inverse = camera.rotation_euler.to_matrix().transposed()
    view = [inverse @ point for point in points]
    lo = Vector(map(min, zip(*view)))
    hi = Vector(map(max, zip(*view)))
    center = inverse.transposed() @ ((lo + hi) * 0.5)
    aim(camera, direction, center)
    camera.data.ortho_scale = max(hi.x - lo.x, (hi.y - lo.y) * 1.5) * 1.09
    for position, power, color in [
        ((-3, 2, 6), 320, (1, 0.94, 0.82)),
        ((3, -3, 3), 360, (0.55, 0.81, 1.0)),
        ((1, 4, 0), 70, (1, 0.85, 0.8)),
    ]:
        bpy.ops.object.light_add(type="AREA")
        lamp = bpy.context.object
        aim(lamp, position, center)
        lamp.data.size = 3
        lamp.data.energy = power
        lamp.data.color = color
    scene.render.filepath = str(OUT / (ride["id"] + ".png"))
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for machine in json.loads((ASSETS / "data" / "machines.json").read_text())["machines"]:
        render(machine)
