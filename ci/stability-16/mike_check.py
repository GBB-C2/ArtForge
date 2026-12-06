"""Verify the shipped binary against the original Mike/ARP character on Windows."""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import time
from PIL import Image, ImageChops

ci = Path(__file__).resolve().parents[1]
work = Path(os.environ["ARP_WORK"])
package = Path(os.environ["ARP_PACKAGE"])
out = work / "reports"
exe = package / "3DArtWork.exe"
cfg = json.loads((work / "locations.json").read_text())
source = json.loads((out / "source.json").read_text(encoding="utf-8"))
assert source.get("blend_sha256") == "e7f7c95b6416c33d058a5d20d146565cad17d93b219c75843d4e1d41dae69aff"
assert source.get("fbx_sha256") == "9486d3f33d68cf73b7a3c7d3e012e6c0098f2986d7eae1bfe489db73b8252e2c"
binary_hash = hashlib.sha256(exe.read_bytes()).hexdigest()
assert binary_hash == (package / "SHA256SUMS.txt").read_text(encoding="utf-8-sig").split()[0].lower()
assert binary_hash != "18cd1d68714347dd3fcb3e918647e7292b3303cd43feea97dc88d214683aef4c"
os.environ["ARP_FOCUS"] = "1"  # also write an unchanged, selected-only export
def command(tag, args, timeout=180, json_output=False):
    start = time.monotonic()
    p = subprocess.run([str(x) for x in args], cwd=work, capture_output=True, timeout=timeout)
    (out / (tag+".stderr.txt")).write_bytes(p.stderr)
    (out / (tag+".stdout.txt")).write_bytes(p.stdout)
    print(tag, p.returncode, round(time.monotonic()-start,3), flush=True)
    if p.returncode:
        raise RuntimeError(tag + ": " + (p.stderr+p.stdout).decode("utf8", errors="replace")[-1200:])
    if json_output:
        return json.loads(p.stdout.decode("utf-8-sig"))
def write(name,data):
    (out/(name+".json")).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")

command("prepare-exports", [
    cfg["blender"], "--background", "--factory-startup", "--disable-autoexec", "--threads", "2",
    cfg["blend"], "--python-exit-code", "1", "--python", ci/"arp-import"/"blender_probe.py", "--", "build",
], 720)
summary = {"exe_sha256": binary_hash, "variants": {}, "render": {}, "windows": {}}
problems = []
expected = {"author-default":("glb",950,4), "selected-original":("glb",950,4),
            "author-fbx":("fbx",186,1), "bridge":("glb",950,4),
            "deform":("glb",171,4),"deform4":("glb",171,4),"motion":("fbx",325,1)}
for tag,(ext,joints,textures) in expected.items():
    path=work/(tag+"."+ext)
    imported=command("import-"+tag, [exe,"--import-report",path], json_output=True)
    report=imported["report"]
    command("validate-"+tag,[exe,"--validate",path])
    skeleton=command("skeleton-"+tag,[exe,"--detect-skeleton",path],json_output=True)
    roles={r["role"]: next((c["name"] for c in r["candidates"] if c["node_id"]==r["resolved_node_id"]),None)
           for r in skeleton["roles"]}
    reductions=report.get("skin_reductions",[])
    summary["variants"][tag]={"joints":report["joints"],"textures":report["textures"],"meshes":report["meshes"],
        "roles":roles,"skin_reductions":reductions,"warnings":report["warnings"],"ik":skeleton["warnings"],
        "maps":[[m["material"],m["tex_coords"]["base_color"]] for m in imported["material_maps"] if m["base_color"] is not None]}
    if (report["joints"],report["textures"])!=(joints,textures):problems.append(tag+" changed skin or textures")
    if len(skeleton["resolved"])!=17:problems.append(tag+" assigned "+str(len(skeleton["resolved"]))+" of 17 roles")
    if tag=="author-default" and not any("label_fk_a" in x and "label_fk_l.001" in x for x in report["warnings"]):
        problems.append("missing collapsed helpers diagnostic")
    if tag in ("deform","deform4") and not (roles["Pelvis"]=="c_root_bend.x" and roles["Chest"]=="c_spine_02_bend.x" and roles["LeftUpperArm"]=="c_arm_stretch.l"):
        problems.append(tag+" assigned unexpected pelvis/chest/upper arm")
    if tag=="bridge" and (sum(x["affected_vertices"] for x in reductions)!=816 or abs(max([x["max_dropped_fraction"] for x in reductions],default=0)-.251394)>.00001):
        problems.append("incorrect per-primitive loss measurement")
    if tag=="deform4" and reductions:problems.append("unnecessary reduction with four weights")
    write("stability16",summary)

def render(tag,path,t):
    img=out/(tag+".png")
    command(tag,[exe,"--render",path,img,"640","640",str(t),"--transparent"])
    with Image.open(img) as im:
        a=im.convert("RGBA")
    mask=a.getchannel("A").point(lambda x:255 if x>16 else 0)
    box=mask.getbbox()
    opaque=mask.histogram()[255];colors=len(a.getcolors(640*640) or [])
    summary["render"][tag]={"bounds":box,"coverage":opaque/(640*640),"colors":colors}
    if not box or min(box[:2])<=0 or max(box[2:])>=640 or not (.003*640*640<opaque<.8*640*640) or colors<100:
        problems.append(tag+" character missing or clipped")
    return a
motion=work/"motion.fbx"
again=work/"motion-roundtrip.glb"
command("reexport-motion",[exe,"--export-glb",motion,again])
# Inspect the actual round trip, including target names split across materials.
bridge_copy = work/"bridge-roundtrip.glb"
command("reexport-bridge",[exe,"--export-glb",work/"bridge.glb",bridge_copy])
with bridge_copy.open("rb") as glb:
    magic,version,_,size,kind = struct.unpack("<4sIII4s",glb.read(20))
    assert (magic,version,kind)==(b"glTF",2,b"JSON")
    document=json.loads(glb.read(size))
original=json.loads((out/"source-blender.json").read_text(encoding="utf-8"))
expected_shapes=next(m["shape_keys"] for m in original["meshes"] if m["name"]=="mike_body")
body_meshes=[m for m in document.get("meshes",[]) if m.get("extras",{}).get("targetNames")]
morph_channels=sum(c["target"]["path"]=="weights" for a in document.get("animations",[]) for c in a["channels"])
summary["roundtrip_shapes"]={"unique":len(expected_shapes),"body_primitives":len(body_meshes),"animated_channels":morph_channels}
if len(expected_shapes)!=33 or len(body_meshes)!=3 or morph_channels!=3 or any(m["extras"]["targetNames"]!=expected_shapes for m in body_meshes):
    problems.append("shape names or animation lost when the body was split by material")
for path,tag in [(motion,"fbx"),(again,"roundtrip"),(work/"bridge.glb","glb")]:
    first=render(tag+"-start",path,0)
    pose=render(tag+"-pose",path,4/60)
    if ImageChops.difference(first.convert("RGB"),pose.convert("RGB")).getbbox() is None:problems.append(tag+" static pose")
for tag in ("author-default","deform4","motion"):
    harness=work/"window-probe.py"
    old=(ci/"stability-7"/"window.py").read_text(encoding="utf8")
    token='scene = root / "crates/io/tests/fixtures/blender-two-uv.glb"'
    assert token in old
    harness.write_text(old.replace(token,"scene = Path(os.environ['ARP_TEST_FILE'])"),encoding="utf8")
    os.environ["ARP_TEST_FILE"]=str(work/(tag+"."+expected[tag][0]))
    folder=out/("window-"+tag)
    try:command("window-"+tag,[sys.executable,harness,package,folder],140)
    except RuntimeError as err:problems.append(str(err))
    if (folder/"window.json").is_file():
        record=json.loads((folder/"window.json").read_text(encoding="utf8"))
        msgs=record["messages"]
        summary["windows"][tag]={"ready_s":record["renderer_ready_s"],"ok":sum(m["ok"] for m in msgs),"total":len(msgs),
                               "last12_ok":all(m["ok"] for m in msgs[-12:])}
summary["problems"]=problems
write("stability16",summary)
assert not problems, problems

