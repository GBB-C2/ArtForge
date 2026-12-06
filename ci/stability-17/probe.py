import bpy, json, os
from pathlib import Path
rig = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE")
out = {}
for b in rig.pose.bones:
    out[b.name] = {"p": b.parent.name if b.parent else "", "def": b.bone.use_deform,
        "w": b.custom_shape.name if b.custom_shape else "", "anchor": b.custom_shape_transform.name if b.custom_shape_transform else "",
        "visible": not b.bone.hide and any(c.is_visible for c in b.bone.collections),
        "locks": [list(b.lock_location),list(b.lock_rotation)],
        "constraints": [(c.type,getattr(c,"subtarget",""),c.influence) for c in b.constraints],
        "pos": list(b.bone.head_local)}
weights = {}
for obj in bpy.context.scene.objects:
    if obj.type != "MESH" or obj.find_armature()!=rig: continue
    for v in obj.data.vertices:
        for g in v.groups:
            n=obj.vertex_groups[g.group].name
            weights[n]=weights.get(n,0.)+g.weight
p=Path(os.environ["ARP_WORK"])/"reports"/"bones.json"
p.write_text(json.dumps({"bones":out,"weights":weights},separators=(",",":")),encoding="utf8")
print("BONES",len(out),sum(bool(b["w"]) for b in out.values()))
