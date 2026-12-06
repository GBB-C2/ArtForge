"""Observe a real authoring rig, export using the shipped bridge and standard Blender exporters."""
import addon_utils, bpy, collections, json, math, os, sys, traceback
import numpy as np
from pathlib import Path
from mathutils import Quaternion

root=Path(os.environ["ARP_WORK"])
reports=root/"reports"
pkg=Path(os.environ["ARP_PACKAGE"])
args=sys.argv[sys.argv.index("--")+1:]
scene=bpy.context.scene
def save(tag, data):
    (reports/(tag+".json")).write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
def by_name(items):
    return [x.name for x in items]
def transforms(o):
    return [[round(x,7) for x in row] for row in o.matrix_world]
def choose():
    arms=[o for o in scene.objects if o.type=="ARMATURE"]
    meshes=[o for o in scene.objects if o.type=="MESH"]
    if not arms: return None, meshes
    attached=lambda a:[o for o in meshes if o.find_armature()==a or o.parent==a]
    rig=max(arms,key=lambda a: (sum(len(o.data.vertices) for o in attached(a)),len(a.data.bones)))
    return rig,attached(rig)

def describe_mesh(o, deform):
    h=collections.Counter()
    groups={g.index:g.name for g in o.vertex_groups}
    used=set()
    for v in o.data.vertices:
        ii=[groups.get(g.group,"") for g in v.groups if g.weight>1e-8 and groups.get(g.group) in deform]
        used.update(ii);h[len(ii)]+=1
    shape=o.data.shape_keys
    return {"name":o.name,"vertices":len(o.data.vertices),"polygons":len(o.data.polygons),"groups":len(groups),
            "weighted_deform_bones":sorted(used),"influences":dict(h),
            "modifiers":[[m.name,m.type] for m in o.modifiers],
            "uv":by_name(o.data.uv_layers),"materials":[m.name if m else None for m in o.data.materials],
            "shape_keys":by_name(shape.key_blocks)[1:] if shape else []}

def inventory(rig,meshes):
    deform={b.name for b in rig.data.bones if b.use_deform}
    materials={m for o in meshes for m in o.data.materials if m}
    images={}
    for m in sorted(materials,key=lambda x:x.name):
        if not m.use_nodes:continue
        for n in m.node_tree.nodes:
            if n.type=="TEX_IMAGE" and n.image:
                i=n.image
                images[i.name]={"size":list(i.size),"packed":i.packed_file is not None,"path":i.filepath,
                                "exists":i.packed_file is not None or Path(bpy.path.abspath(i.filepath)).is_file()}
    driver_owners=[]
    for owner in [rig,rig.data,*[o.data.shape_keys for o in meshes if o.data.shape_keys]]:
        ad=owner.animation_data
        if ad and len(ad.drivers):
            driver_owners.append({"owner":owner.name,"count":len(ad.drivers),
                                 "invalid":sum(not fc.driver.is_valid for fc in ad.drivers)})
    return {"version":bpy.app.version_string,"stored_blender_version":list(bpy.data.version),
           "autoexec_fail":bpy.app.autoexec_fail,"scene":scene.name,"fps":scene.render.fps/scene.render.fps_base,
           "range":[scene.frame_start,scene.frame_end],"scene_objects":len(scene.objects),
           "scene_meshes":sum(o.type=="MESH" for o in scene.objects),"armatures":by_name([o for o in scene.objects if o.type=="ARMATURE"]),
           "rig":rig.name,"rig_matrix":transforms(rig),"bones":len(rig.data.bones),"bone_names":by_name(rig.data.bones),
           "deform":len(deform),"deform_names":sorted(deform),"controls_prefix_c":sum(b.name.startswith("c_") for b in rig.data.bones),
           "constraints":dict(collections.Counter(c.type for b in rig.pose.bones for c in b.constraints)),
           "rig_properties":[k for k in set(rig.keys())|set(rig.data.keys()) if any(v in k.lower() for v in ["arp","rig","version"])],
           "actions":[{"name":a.name,"curves":len(a.fcurves),"range":list(a.frame_range),
                       "asset":bool(a.asset_data)} for a in bpy.data.actions],
           "active_action":rig.animation_data.action.name if rig.animation_data and rig.animation_data.action else None,
           "nla":[t.name for t in rig.animation_data.nla_tracks] if rig.animation_data else [],
           "driver_owners":driver_owners,"images":images,"materials":sorted(m.name for m in materials),
           "meshes":[describe_mesh(o,deform) for o in meshes]}

def cloud(tag, objects, frames):
    keys=[];data={}; movement={}
    for i,f in enumerate(frames):
        frame=math.floor(f);scene.frame_set(frame,subframe=f-frame)
        deps=bpy.context.evaluated_depsgraph_get()
        parts=[]
        for o in sorted(objects,key=lambda ob:ob.name):
            ev=o.evaluated_get(deps)
            mesh=ev.to_mesh()
            try:
                pts=np.empty(len(mesh.vertices)*3,dtype=np.float32)
                mesh.vertices.foreach_get("co",pts)
                coords=pts.reshape((-1,3))
                mat=np.array(ev.matrix_world,dtype=np.float64)
                pts=(coords@mat[:3,:3].T+mat[:3,3]).astype("float32")
                if len(pts):parts.append(pts)
                if i==0:keys.append([o.name,len(pts)])
            finally:ev.to_mesh_clear()
        if not parts:break
        data[f'p{i}']=np.concatenate(parts)
    if 'p0' in data and 'p1' in data and data['p0'].shape==data['p1'].shape:
        distances=np.linalg.norm(data['p1']-data['p0'],axis=1)
        movement={'vertices':len(distances),'moved_1e-4':int(np.sum(distances>1e-4)),'max':float(distances.max()),'rms':float(np.sqrt(np.mean(distances**2)))}
    np.savez_compressed(root/(tag+".npz"),**data)
    return {"frames":list(frames),"objects":keys,"movement":movement, "bounds":[[p.min(axis=0).tolist(),p.max(axis=0).tolist()] for p in data.values()]}

def readback(path,tag):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    global scene
    scene=bpy.context.scene
    meta=json.loads((reports/"source-blender.json").read_text(encoding="utf8"))
    scene.render.fps=int(round(meta["fps"]));scene.render.fps_base=scene.render.fps/meta["fps"]
    if path.suffix==".glb":bpy.ops.import_scene.gltf(filepath=str(path),import_pack_images=True)
    else:bpy.ops.import_scene.fbx(filepath=str(path),anim_offset=0.)
    # Use all meshes bound to armatures; the Blender glTF importer may construct several armature objects.
    objs=[o for o in scene.objects if o.type=="MESH" and (o.find_armature() or o.parent and o.parent.type=="ARMATURE")]
    if not objs:objs=[o for o in scene.objects if o.type=="MESH"]
    actions=list(bpy.data.actions)
    action_ranges=[tuple(a.frame_range) for a in actions if len(a.fcurves)]
    start=min((a[0] for a in action_ranges),default=0.)
    stop=max((a[1] for a in action_ranges),default=start)
    samples=[start,.5*(start+stop),stop]
    result=cloud(tag,objs,samples)
    if path.suffix=='.fbx':
        from io_scene_fbx import parse_fbx
        raw,_=parse_fbx.parse(str(path))
        children=lambda o,k:[x for x in o.elems if x.id==k]
        named=lambda x:x.decode('utf-8','replace').split(chr(0))[0] if isinstance(x,bytes) else x
        objects=children(raw,b'Objects')[0]
        names={e.props[0]:[named(e.id),named(e.props[1])] for e in objects.elems if len(e.props)>1}
        vids=[{'name':names[e.props[0]],'references':{named(x.id):named(x.props[0]) for x in e.elems if x.props and x.id in (b'Filename',b'FileName',b'RelativeFilename')},
               'embedded_bytes':sum(len(x.props[0]) for x in children(e,b'Content') if x.props and isinstance(x.props[0],bytes))} for e in children(objects,b'Video')]
        con=[]
        for e in children(raw,b'Connections')[0].elems:
            if e.id!=b'C' or len(e.props)<3:continue
            a,b=names.get(e.props[1]),names.get(e.props[2])
            if a and b and a[0] in ('Video','Texture','LayeredTexture'):
                con.append([a,b,[named(x) for x in e.props[3:]]])
        result['fbx_resources']={'media':vids,'connections':con,'blender_images':[{'name':i.name,'size':list(i.size),'packed':bool(i.packed_file)} for i in bpy.data.images],
            'blender_materials':{m.name:[[n.image.name,[link.to_socket.name for sock in n.outputs for link in sock.links]] for n in m.node_tree.nodes if n.type=='TEX_IMAGE' and n.image] for m in bpy.data.materials if m.use_nodes}}
    result["action_ranges"]=[[a.name,*list(a.frame_range)] for a in actions]
    result["armatures"]=[{"name":o.name,"bones":len(o.data.bones),"active":o.animation_data.action.name if o.animation_data and o.animation_data.action else None} for o in scene.objects if o.type=="ARMATURE"]
    save("read-"+tag,result)

def select(objs,rig):
    if bpy.context.object and bpy.context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action="DESELECT")
    visible=[]
    for o in [rig,*objs]:
        if bpy.context.view_layer.objects.get(o.name) is not None:
            o.hide_select=False;o.hide_set(False);o.select_set(True)
            if o.select_get():visible.append(o.name)
    bpy.context.view_layer.objects.active=rig
    return visible

def run_export(label,operation):
    try:
        ret=operation()
        if "FINISHED" not in ret:raise RuntimeError(str(ret))
        files=list(root.glob(label+".*"))
        result={"ok":True,"bytes":max(p.stat().st_size for p in files)}
    except Exception as e:
        result={"ok":False,"error":str(e),"trace":traceback.format_exc()[-2500:]}
    save("export-"+label,result)
    return result

def original_export(rig, meshes):
    sys.path.insert(0,str(pkg/"addons"/"blender"))
    if not addon_utils.enable("artforge_export", default_set=True):raise RuntimeError("3DArtWork add-on did not load")
    # Keep authored settings for the ordinary whole-scene test.
    full=run_export("author-default",lambda:bpy.ops.export_scene.artforge(filepath=str(root/"author-default.glb"),open_after=False))
    save("baseline",{"case":"whole original scene, shipped defaults","export":full})
    if os.environ.get('ARP_FOCUS'):
        selected=select(meshes,rig)
        run_export('selected-original',lambda:bpy.ops.export_scene.artforge(filepath=str(root/'selected-original.glb'),selected_only=True,open_after=False))
        save('original-selection',{'selected':selected,'current_frame':scene.frame_current,'frame_range':[scene.frame_start,scene.frame_end]})

def test_clip(rig,meshes):
    selected=select(meshes,rig)
    for o in [rig,*meshes,*[m.data.shape_keys for m in meshes if m.data.shape_keys]]:
        if o.animation_data:
            o.animation_data.action=None
            for t in o.animation_data.nla_tracks:t.mute=True
    arm=rig.pose.bones
    candidate=next((arm[n] for n in ['c_head.x','c_head','c_head_fk.x','c_arm_fk.l','c_root_master.x'] if n in arm),None)
    if candidate is None:raise RuntimeError("No matching Auto-Rig Pro control")
    candidate.rotation_mode='QUATERNION'
    old=candidate.rotation_quaternion.copy()
    shape=None
    for o in meshes:
        sk=o.data.shape_keys
        if sk:
            for k in list(sk.key_blocks)[1:]:
                score=sum(v in k.name.lower() for v in ("blink","smil","mouth","eyelid","lips"))
                if not k.mute and k.slider_max>0 and (shape is None or score>shape[0]):shape=(score,sk,k)
    muted=[]
    if shape:
        _,sk,k=shape
        if sk.animation_data:
            for f in sk.animation_data.drivers:
                if f.data_path==k.path_from_id("value"):
                    f.mute=True;muted.append(f.data_path)
    scene.frame_start=1;scene.frame_end=9
    for f,angle,weight in [(1,0.,0.),(5,math.radians(24),.65),(9,0.,0.)]:
        scene.frame_set(f)
        candidate.rotation_quaternion=old@Quaternion((0,0,1),angle)
        candidate.keyframe_insert(data_path="rotation_quaternion",frame=f,group=candidate.name)
        if shape:
            k.value=weight;k.keyframe_insert(data_path="value",frame=f)
    if rig.animation_data and rig.animation_data.action:rig.animation_data.action.name="ARP diagnostic turn"
    ref=cloud("reference",meshes,[1,5,9])
    ref.update(control=candidate.name,shape=[shape[1].name,shape[2].name] if shape else None,muted_drivers=muted,selected=selected)
    save("probe-motion",ref)
    scene.frame_set(1)
    run_export("bridge",lambda:bpy.ops.export_scene.artforge(filepath=str(root/"bridge.glb"),selected_only=True,animations=True,open_after=False))
    common=dict(use_selection=True,export_format="GLB",export_skins=True,export_def_bones=True,export_morph=True,
                export_animations=True,export_animation_mode="SCENE",export_frame_range=True,export_force_sampling=True,
                export_bake_animation=True,export_anim_slide_to_zero=True,export_anim_scene_split_object=False,
                export_apply=False,export_rest_position_armature=True,export_cameras=False,export_lights=False)
    run_export("deform",lambda:bpy.ops.export_scene.gltf(filepath=str(root/"deform.glb"),export_all_influences=True,**common))
    run_export("deform4",lambda:bpy.ops.export_scene.gltf(filepath=str(root/"deform4.glb"),export_all_influences=False,**common))
    run_export("motion",lambda:bpy.ops.export_scene.fbx(filepath=str(root/"motion.fbx"),use_selection=True,
        object_types={"ARMATURE","MESH","EMPTY"},use_armature_deform_only=True,add_leaf_bones=False,
        use_mesh_modifiers=False,bake_anim=True,bake_anim_use_all_actions=False,bake_anim_use_nla_strips=False,
        bake_anim_simplify_factor=0.,bake_anim_step=1.,path_mode="COPY",embed_textures=True))

if args[0]=="read":
    readback(Path(args[1]),args[2])
else:
    rig,meshes=choose()
    if not rig:raise ValueError("No armature in the model")
    save("source-blender",inventory(rig,meshes))
    original_export(rig,meshes)
    test_clip(rig,meshes)

