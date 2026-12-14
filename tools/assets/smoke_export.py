import bpy, sys, os
out = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=1)
obj = bpy.context.active_object
bpy.ops.export_scene.gltf(filepath=out, export_format='GLB')
print("SMOKE_OK", os.path.getsize(out), len(obj.data.polygons))
