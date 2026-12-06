"""Obtain the original rig and a versioned Blender for an isolated Windows import check."""
from pathlib import Path
import concurrent.futures, hashlib, json, os, shutil, sys, time, urllib.request, zipfile

root = Path(os.environ["ARP_WORK"])
report = root / "reports"
report.mkdir(parents=True, exist_ok=True)
blender_dir = Path(os.environ["RUNNER_TEMP"]) / "arp-blender-4.3.2"
blender_dir.mkdir(exist_ok=True)

def download(url, path, limit):
    agent = urllib.request.Request(url, headers={"User-Agent":"3DArtWork-Import-Compatibility/1.0"})
    last = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(agent, timeout=100) as response, path.open("wb") as target:
                total = 0
                while data := response.read(1024 * 1024):
                    total += len(data)
                    if total > limit:
                        raise ValueError(f"{path.name} exceeds {limit} bytes")
                    target.write(data)
            return
        except Exception as exc:
            last = exc
            print(f"{path.name}: {type(exc).__name__} {exc}", flush=True)
            time.sleep(1)
    raise RuntimeError(f"Could not download {url}: {last}")

def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def blender():
    exe = blender_dir/"blender-4.3.2-windows-x64"/"blender.exe"
    if exe.is_file():
        return exe
    base = "https://download.blender.org/release/Blender4.3/"
    name = "blender-4.3.2-windows-x64.zip"
    checksum = root/"blender-sha256.txt"
    download(base+"blender-4.3.2.sha256", checksum, 1024*1024)
    line = next(s for s in checksum.read_text().splitlines() if s.endswith(name))
    archive = root/name
    download(base+name, archive, 650*1024*1024)
    assert sha(archive) == line.split()[0].lower()
    with zipfile.ZipFile(archive) as z:
        z.extractall(blender_dir)
    assert exe.is_file()
    return exe

def model():
    data = root/"source"
    data.mkdir(exist_ok=True)
    archive = root/"mike.zip"
    for host in ("https://lucky3d.fr", "https://www.lucky3d.fr"):
        url = host+"/auto-rig-pro/mike.zip"
        try:
            download(url, archive, 150*1024*1024)
            with zipfile.ZipFile(archive) as z:
                if sum(i.file_size for i in z.infolist()) > 600*1024*1024:
                    raise ValueError("Unexpected archive size")
                files = []
                for item in z.infolist():
                    name = item.filename
                    if item.is_dir() or "__MACOSX" in name:
                        continue
                    dest = (data/name).resolve()
                    if not dest.is_relative_to(data.resolve()):
                        raise ValueError("Invalid archive member")
                    files.append([name,item.file_size])
                    if dest.suffix.lower() not in {".blend",".fbx",".png",".jpg",".jpeg",".tga",".tif",".exr",".hdr",".bmp",".txt"}:
                        continue
                    dest.parent.mkdir(parents=True,exist_ok=True)
                    with z.open(item) as src, dest.open("wb") as out:
                        shutil.copyfileobj(src,out)
            src = data/"Mike_Blender 4.2"/"mike.blend"
            supplied = src.with_name("mike_fbx.fbx")
            if not src.is_file() or not supplied.is_file():
                raise RuntimeError("The Blender 4.2 authoring scene or publisher's accompanying FBX is missing")
            shutil.copyfile(supplied,root/"author-fbx.fbx")
            info = {"model":"Mike","creator":"artell","url":url,"archive_sha256":sha(archive),"members":files,
                    "blend_member":src.relative_to(data).as_posix(),"fbx_member":supplied.relative_to(data).as_posix(),
                    "fbx_sha256":sha(supplied),"fbx_bytes":supplied.stat().st_size}
            break
        except Exception as ex:
            print("Official Mike sample:",repr(ex),flush=True)
    else:
        url="https://opengameart.org/sites/default/files/bchan_edited_0.blend"
        src=data/"bchan_edited.blend"
        download(url,src,110*1024*1024)
        info={"model":"B-chan (edited)","creator":"AmarilloArts / edited by hardboileduser","url":url}
    info.update(file=src.name,bytes=src.stat().st_size,blend_sha256=sha(src))
    (report/"source.json").write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding="utf-8")
    print("SOURCE",json.dumps(info,ensure_ascii=True)[:3500],flush=True)
    return src

with concurrent.futures.ThreadPoolExecutor(2) as pool:
    model_job=pool.submit(model)
    blender_job=pool.submit(blender)
    src,exe=model_job.result(),blender_job.result()
(root/"locations.json").write_text(json.dumps({"blend":str(src),"blender":str(exe)}),encoding="utf-8")

