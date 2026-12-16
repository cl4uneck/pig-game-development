# Probe: can an agent build a Geometry Nodes tree from Python headless and export the result?
import bpy, sys, time, os
t=time.time()
out=sys.argv[sys.argv.index("--")+1]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_plane_add(size=2)
plane=bpy.context.active_object
ng=bpy.data.node_groups.new("StrawScatter","GeometryNodeTree")
ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
N=ng.nodes; L=ng.links
gi=N.new("NodeGroupInput"); go=N.new("NodeGroupOutput")
dist=N.new("GeometryNodeDistributePointsOnFaces"); dist.inputs["Density"].default_value=40; dist.inputs["Seed"].default_value=3
cone=N.new("GeometryNodeMeshCone"); cone.inputs["Vertices"].default_value=4; cone.inputs["Depth"].default_value=0.08; cone.inputs["Radius Bottom"].default_value=0.015
inst=N.new("GeometryNodeInstanceOnPoints"); real=N.new("GeometryNodeRealizeInstances"); join=N.new("GeometryNodeJoinGeometry")
L.new(gi.outputs[0],dist.inputs["Mesh"]); L.new(dist.outputs["Points"],inst.inputs["Points"]); L.new(cone.outputs["Mesh"],inst.inputs["Instance"])
L.new(inst.outputs[0],real.inputs[0]); L.new(gi.outputs[0],join.inputs[0]); L.new(real.outputs[0],join.inputs[0]); L.new(join.outputs[0],go.inputs[0])
mod=plane.modifiers.new("GN","NODES"); mod.node_group=ng
dg=bpy.context.evaluated_depsgraph_get(); ev=plane.evaluated_get(dg); me=ev.to_mesh()
tris=sum(len(p.vertices)-2 for p in me.polygons); ev.to_mesh_clear()
bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", export_apply=True)
print(f"GN_PROBE_OK tris={tris} bytes={os.path.getsize(out)} seconds={time.time()-t:.2f}")
