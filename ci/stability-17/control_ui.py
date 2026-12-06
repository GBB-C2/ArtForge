"""Run in Blender. Exercise the installed exporter and the actual response of the rig."""
from pathlib import Path
import addon_utils
import bpy
import json
import math
import os
import struct
import subprocess
import sys
import time
from types import SimpleNamespace
from mathutils import Matrix, Vector

work = Path(os.environ["ARP_WORK"])
package = Path(os.environ["ARP_PACKAGE"])
out = work / "reports"
out.mkdir(exist_ok=True, parents=True)
sys.path.insert(0, str(package / "addons" / "blender"))
addon = addon_utils.enable("artforge_export", default_set=True)
assert addon
rc = addon.rig_controls
rig = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE")
meshes = [o for o in bpy.context.scene.objects if o.type == "MESH" and o.find_armature() == rig]
if bpy.context.object and bpy.context.object.mode != "OBJECT":
    bpy.ops.object.mode_set(mode="OBJECT")
bpy.ops.object.select_all(action="DESELECT")
rig.select_set(True)
for o in meshes:
    o.select_set(True)
bpy.context.view_layer.objects.active = rig

sessions = []
addon.editor_program = lambda configured: "probe"
addon.subprocess = SimpleNamespace(Popen=lambda *a, **k: None, DEVNULL=subprocess.DEVNULL)
rc.Session.start = lambda self, process: sessions.append(self)
path = work / "controls.glb"
assert bpy.ops.export_scene.artforge(filepath=str(path), pose_controls=True, selected_only=True) == {"FINISHED"}
session, = sessions
with path.open("rb") as f:
    magic, version, _, size, kind = struct.unpack("<4sIII4s", f.read(20))
    document = json.loads(f.read(size))
node_by_slot = {n["extras"]["artworkRig"]["slot"]: n for n in document["nodes"] if "artworkRig" in n.get("extras", {})}
def matrix_of(n):
    return rc.matrix(dict(translation=n.get("translation",[0,0,0]),rotation=n.get("rotation",[0,0,0,1]), scale=n.get("scale",[1,1,1])))
errors = {str(i):max(abs(x-y) for x,y in zip(rc.columns(matrix_of(node_by_slot[i])),rc.columns(rc.matrix(rc.trs(m)))))
          for i,m in session.initial.items() if i in node_by_slot}
result = {"joints":len(session.rig.bones),"widgets":len(session.rig.widgets),"morph_meshes":len(session.rig.meshes),
          "max_bind_matrix_error":max(errors.values()),"worst_bind_joints":[[session.rig.bones[int(i)][1],v,node_by_slot[int(i)].get("translation"),rc.trs(session.initial[int(i)])["translation"]] for i,v in sorted(errors.items(),key=lambda x:-x[1])[:5]],"edits":{}}
def save():
    (out / "controls.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
save()
checks = [
    ("c_head.x", "rotate", [0.0,0.38,0.0], "head.x"),
    ("c_hand_ik.l", "move", [0.10,0.05,0.04], "hand.l"),
    ("c_foot_ik.l", "move", [0.04,0.0,0.09], "foot.l"),
]
if os.environ.get("SMALL_RIG"):
    checks = [("Handle","move",[0.18,-0.15,0.10],"End")]
def delta_for(kind, components):
    from mathutils import Euler
    return Matrix.Translation(Vector(components)) if kind=="move" else Euler(components).to_matrix().to_4x4()
def cloud():
    deps=bpy.context.evaluated_depsgraph_get()
    return [o.matrix_world @ o.data.vertices[i].co for src in meshes for o in [src.evaluated_get(deps)]
            for i in range(0,len(o.data.vertices),max(1,len(o.data.vertices)//1800))]
def reference_pose(slot, delta, target):
    b=session.bone(slot)
    orig=rc.channels(b)
    cloud0=cloud()
    bone0=rig.pose.bones[target].matrix.copy()
    try:
        rc.apply_delta(b,delta)
        bpy.context.view_layer.update()
        bone1=rig.pose.bones[target].matrix.copy()
        changed=max((p-q).length for p,q in zip(cloud(),cloud0))
        return changed,max(abs(x-y) for x,y in zip(rc.columns(bone1),rc.columns(bone0)))
    finally:
        rc.restore(b,orig)
        bpy.context.view_layer.update()
for name,kind,vector,target in checks:
    slot=next(i for i,(_,n) in session.rig.bones.items() if n==name)
    delta=delta_for(kind,vector)
    changed,bone_change=reference_pose(slot,delta,target)
    before=rc.channels(session.bone(slot))
    reply=session.solve(dict(group=session.rig.group,slot=slot,inputs={},delta=rc.trs(delta)))
    result["edits"][name]=dict(solved_bones=len(reply["bones"]),shape_meshes=len(reply["weights"]),
        mesh_displacement=changed,target_matrix_change=bone_change,restored=rc.channels(session.bone(slot))==before)
    save()
    assert changed>1e-4 and bone_change>1e-4 and reply["bones"] and result["edits"][name]["restored"],result["edits"][name]

# With the package present, have the shipped editor pose, save, reopen and render the original.
exe = package / "3DArtWork.exe"
if exe.exists() and os.environ.get("NATIVE_CONTROLS_QA"):
    def run(args):
        from tempfile import TemporaryFile
        so, se = TemporaryFile(), TemporaryFile()
        p=subprocess.Popen([str(exe),*map(str,args)], cwd=work, env=session.environment(),
                           stdout=so, stderr=se)
        limit=time.monotonic()+120
        while p.poll() is None:
            session.poll()
            if time.monotonic()>limit:
                p.kill()
                raise RuntimeError("Editor timed out: "+str(args[0]))
            time.sleep(.025)
        so.seek(0); se.seek(0)
        stdout,stderr=so.read(),se.read()
        so.close(); se.close()
        print(args[0],p.returncode,stderr.decode("utf8","replace")[-1400:],flush=True)
        assert p.returncode==0,(args,stderr[-1400:])
        return stdout
    report=json.loads(run(["--import-report",path]))
    result["native_widgets"]=report["report"]["rig_controls"]
    result["native_resources"]={k:report["report"][k] for k in ("joints","meshes","textures","materials","clips","vertices")}
    assert result["native_widgets"]==len(session.rig.widgets)
    run(["--render",path,out/"rest.png","640","640","0","--transparent"])
    def contours(all_widgets=False):
        deps=bpy.context.evaluated_depsgraph_get()
        arm=rig.evaluated_get(deps)
        outlines={}
        names=[b[1] for slot,b in session.rig.bones.items() if slot in session.rig.widgets] if all_widgets else [name for name,_,_,_ in checks]
        for name in names:
            slot=next(i for i,(_,n) in session.rig.bones.items() if n==name)
            b=arm.pose.bones[name]
            w=node_by_slot[slot]["extras"]["artworkRig"]["widget"]
            m=rc.Y_UP @ arm.matrix_world @ b.matrix @ rc.widget_frame(b)
            outlines[name]={"points":[list(m @ Vector(v)) for v in w["vertices"]],"edges":w["edges"]}
        return outlines
    samples={"rest":contours()}
    (out/"all-rest.json").write_text(json.dumps(contours(True),separators=(",",":")),encoding="utf-8")
    previous=path
    for name,kind,vector,target in checks:
        destination=work/(name+".3dart")
        summary=json.loads(run(["--rig-pose",previous,name,kind,*vector,destination]))
        assert summary["bones"]>0
        run(["--validate",destination])
        frame=out/(name+".png")
        run(["--render",destination,frame,"640","640","0","--transparent"])
        result["edits"][name]["native"]=summary
        # Independently compare every edited joint to Blender's current evaluated pose.
        stored=json.loads(destination.read_text(encoding="utf-8-sig"))
        if "project" in stored: stored=stored["project"]
        assert isinstance(stored["nodes"],list)
        inputs={n["blender_rig"]["slot"]:n["blender_rig"]["input"] for n in stored["nodes"]
                if n.get("blender_rig",{}).get("input")}
        original={i:rc.channels(session.bone(i)) for i in inputs}
        try:
            for i in sorted(inputs): session.bone(i).matrix_basis=rc.matrix(inputs[i])
            wanted=session.rig.capture()[0]
            errors=[]
            for n in stored["nodes"]:
                s=n.get("blender_rig") or {}
                if n["is_joint"] and s.get("slot") in wanted:
                    expected=rc.matrix(rc.trs(wanted[s["slot"]]))
                    actual=rc.matrix(n["transform"])
                    err=max(abs(x-y) for x,y in zip(rc.columns(actual),rc.columns(expected)))
                    errors.append((err,n["name"],s["slot"]))
            maxerr=max(x[0] for x in errors)
            result["edits"][name]["worst_pose_bones"]=sorted(errors,reverse=True)[:3]
            samples[name]=contours()
            result["edits"][name]["native_matrix_error"]=maxerr
            save()
            assert maxerr<0.0015,maxerr
        finally:
            for i,v in original.items():rc.restore(session.bone(i),v)
            bpy.context.view_layer.update()
        previous=destination
    (out/"outlines.json").write_text(json.dumps({"camera":stored["camera"],"frames":samples},separators=(",",":")),encoding="utf-8")
    target_glb=work/"posed.glb"
    run(["--export-glb",previous,target_glb])
    again=json.loads(run(["--import-report",target_glb]))
    assert again["report"]["rig_controls"]==result["native_widgets"]
    if os.environ.get("ARTWORK_QA_WINDOW"):
        args=[os.environ["ARTWORK_QA_PYTHON"],os.environ["ARTWORK_QA_WINDOW"],str(package),str(out/"window")]
        solve_original=session.solve
        def log_solve(req):
            answer=solve_original(req)
            with (out/"gui-requests.jsonl").open("a") as log:
                print(json.dumps({"name":session.rig.bones[req["slot"]][1],"changed_bones":len(answer["bones"])}),file=log,flush=True)
            return answer
        session.solve=log_solve
        proc=subprocess.Popen(args,cwd=work,env=session.environment())
        limit=time.monotonic()+150
        while proc.poll() is None:
            session.poll()
            if time.monotonic()>limit:
                proc.kill()
                raise RuntimeError("Window drag timed out")
            time.sleep(.025)
        assert proc.returncode==0
        session.solve=solve_original
        w=json.loads((out/"window"/"window.json").read_text(encoding="utf8"))
        drag=json.loads((out/"window"/"drag.json").read_text(encoding="utf-8"))
        result["window"]={"controller":drag["controller"],"driven_bones":drag["events"][-1]["changed_bones"],"ready_s":w["renderer_ready_s"],"responded":sum(x["ok"] for x in w["messages"]),
                          "total":len(w["messages"]),"max_ms":max(x["ms"] for x in w["messages"])}
    save()
session.close()
print("CONTROL TEST",result,flush=True)
