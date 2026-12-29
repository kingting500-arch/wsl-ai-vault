"""Trusted host script: small real OptiX render plus editable GLB asset."""
import json
import math
import sys
from pathlib import Path

import bpy

request = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
output = Path(request["output_dir"])
params = request["parameters"]
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete(use_global=False)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
preferences = bpy.context.preferences.addons["cycles"].preferences
preferences.compute_device_type = "OPTIX"
preferences.get_devices()
gpu_count = 0
for device in preferences.devices:
    device.use = device.type == "OPTIX"
    gpu_count += int(device.use)
if not gpu_count:
    raise RuntimeError("No OptiX GPU available; CPU fallback is forbidden for this test")
scene.cycles.device = "GPU"
scene.cycles.samples = params["samples"]
scene.cycles.use_denoising = True
scene.render.resolution_x = params["resolution"]
scene.render.resolution_y = params["resolution"]
scene.render.resolution_percentage = 100
scene.world.color = (0.15, 0.15, 0.15)

def material(name, color, metallic, roughness):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    return mat

bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24, location=(0, 0, 1))
sphere = bpy.context.object
sphere.data.materials.append(material("Copper", (0.65, 0.22, 0.07), 0.8, 0.22))
bpy.ops.object.shade_smooth()
bpy.ops.mesh.primitive_plane_add(size=200)
bpy.context.object.data.materials.append(material("Slate", (0.12, 0.17, 0.23), 0, 0.5))
bpy.ops.object.light_add(type="AREA", location=(1.5, -3, 6))
bpy.context.object.data.energy = 900
bpy.context.object.data.shape = "DISK"
bpy.context.object.data.size = 5
bpy.ops.object.camera_add(location=(4, -6, 3.6))
camera = bpy.context.object
from mathutils import Vector
camera.rotation_euler = (Vector((0, 0, 0.9)) - camera.location).to_track_quat("-Z", "Y").to_euler()
camera.data.lens = 52
scene.camera = camera
scene.render.image_settings.file_format = "PNG"
scene.render.filepath = str(output / "render.png")
bpy.ops.render.render(write_still=True)
bpy.ops.export_scene.gltf(filepath=str(output / "scene.glb"), export_format="GLB")
(output / "device.json").write_text(json.dumps({"backend": "OPTIX", "gpu_enabled": True,
                                                "gpu_count": gpu_count}), encoding="utf-8")
