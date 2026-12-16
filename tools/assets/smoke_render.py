import bpy, sys
out = sys.argv[sys.argv.index("--") + 1]
eng = sys.argv[sys.argv.index("--") + 2]
bpy.ops.wm.read_factory_settings(use_empty=False)
sc = bpy.context.scene
sc.render.engine = eng
sc.render.resolution_x, sc.render.resolution_y = 320, 240
sc.render.filepath = out
bpy.ops.render.render(write_still=True)
print("RENDER_OK", eng)
