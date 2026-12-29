"""A real GPU render from a freely editable script inside the sandbox."""
import json
from pathlib import Path
import bpy

out = Path('/home/dev/workspace/io/outbox/sandbox-blender-acceptance')
out.mkdir(parents=True, exist_ok=True)
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type = 'OPTIX'
prefs.get_devices()
backend = 'OPTIX' if any(d.type == 'OPTIX' for d in prefs.devices) else 'CUDA'
prefs.compute_device_type = backend
prefs.get_devices()
for device in prefs.devices:
    device.use = device.type == backend
gpu = [device.name for device in prefs.devices if device.use]
if not gpu:
    raise RuntimeError('No native GPU found')
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete(use_global=False)
bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, location=(0,0,0))
sphere = bpy.context.object
material = bpy.data.materials.new('Sandbox blue')
material.diffuse_color = (0.08,0.3,0.7,1)
sphere.data.materials.append(material)
bpy.ops.object.light_add(type='AREA', location=(2,-3,4))
bpy.context.object.data.energy = 500
bpy.ops.object.camera_add(location=(3,-4,2.5))
camera = bpy.context.object
from mathutils import Vector
camera.rotation_euler = (Vector((0,0,0))-camera.location).to_track_quat('-Z','Y').to_euler()
scene=bpy.context.scene
scene.camera=camera
scene.render.engine='CYCLES'
scene.cycles.device='GPU'
scene.cycles.samples=8
scene.render.resolution_x=256
scene.render.resolution_y=256
scene.render.resolution_percentage=100
scene.render.filepath=str(out/'render.png')
bpy.ops.wm.save_as_mainfile(filepath=str(out/'scene.blend'))
bpy.ops.render.render(write_still=True)
bpy.ops.export_scene.gltf(filepath=str(out/'scene.glb'),export_format='GLB')
(out/'result.json').write_text(json.dumps({'backend':backend,'devices':gpu,'rendered':True,'outputs':['render.png','scene.blend','scene.glb']}))
print('SANDBOX_GPU_RENDER_PASSED', backend)
