from pathlib import Path
import hashlib, json, os, subprocess
from PIL import Image, ImageChops
work=Path(os.environ["ARP_WORK"])
package=Path(os.environ["ARP_PACKAGE"])
out=work/"reports"
src=json.loads((out/"source.json").read_text(encoding="utf-8"))
assert src["blend_sha256"]=="e7f7c95b6416c33d058a5d20d146565cad17d93b219c75843d4e1d41dae69aff"
cfg=json.loads((work/"locations.json").read_text())
# Exercise the packaged window with the same live session as the pose tests.
template=(Path(__file__).resolve().parents[1]/"stability-7"/"window.py").read_text(encoding="utf-8")
needle='scene = root / "crates/io/tests/fixtures/blender-two-uv.glb"'
assert needle in template
harness=work/"window-controls.py"
harness.write_text(template.replace(needle,'scene = Path(os.environ["ARP_WORK"]) / "controls.glb"'),encoding="utf-8")
import sys
os.environ["ARTWORK_QA_PYTHON"]=sys.executable
os.environ["ARTWORK_QA_WINDOW"]=str(Path(__file__).with_name("gui_window.py"))
cmd=[cfg["blender"],"--background","--factory-startup","--disable-autoexec","--threads","2",cfg["blend"],"--python-exit-code","1","--python",str(Path(__file__).with_name("control_ui.py"))]
with (out/"pose-test.log").open("wb") as stream:
    code=subprocess.run(cmd,stdout=stream,stderr=subprocess.STDOUT,timeout=900).returncode
print((out/"pose-test.log").read_text(encoding="utf8",errors="replace")[-4300:],flush=True)
assert code==0
result=json.loads((out/"controls.json").read_text())
binary_hash=hashlib.sha256((package/"3DArtWork.exe").read_bytes()).hexdigest()
assert binary_hash==(package/"SHA256SUMS.txt").read_text(encoding="utf-8-sig").split()[0].lower()
result["binary_sha256"]=binary_hash
assert hashlib.sha256(Path(cfg["blend"]).read_bytes()).hexdigest()==src["blend_sha256"]
images=[out/"rest.png"]+[out/(n+".png") for n in result["edits"]]
for a,b in zip(images,images[1:]):
    with Image.open(a) as aa,Image.open(b) as bb:
        box=ImageChops.difference(aa.convert("RGB"),bb.convert("RGB")).getbbox()
        assert box, (a,b)
        result["edits"][b.stem]["render_changed_bounds"]=box
(out/"controls.json").write_text(json.dumps(result,indent=2),encoding="utf8")
