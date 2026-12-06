"""Reuse a previously built editor only when every input outside the Blender add-on is identical."""
import hashlib
import os
from pathlib import Path
import shutil
import sys

BASE_REVISION = "5875d04ba3d0f9a3d57b3e351f4c4eb20ba4235a"
GENERATED = {"3D-Artwork-Blender.zip", "3DArtWork.exe", "SHA256SUMS.txt"}

def sources(root):
    return {p.relative_to(root).as_posix():p for p in root.rglob("*")
            if p.is_file() and p.relative_to(root).parts[0] != "checks"
            and p.relative_to(root).as_posix() not in GENERATED
            and not p.relative_to(root).as_posix().startswith("addons/blender/")}

def sha(path):
    with path.open("rb") as f:
        digest=hashlib.sha256()
        for chunk in iter(lambda: f.read(1024*1024), b""):
            digest.update(chunk)
        return digest.hexdigest()

def verified_copy(current, previous):
    record=previous/"checks/build.txt"
    if not record.is_file() or BASE_REVISION not in record.read_text(encoding="utf-8-sig"):
        return False
    old=sources(previous)
    new=sources(current)
    if new.keys()!=old.keys() or any(sha(p)!=sha(old[name]) for name,p in new.items()):
        return False
    exe=previous/"3DArtWork.exe"
    if sha(exe)!=(previous/"SHA256SUMS.txt").read_text(encoding="utf-8-sig").split()[0]:
        return False
    shutil.copyfile(exe,current/exe.name)
    print("Identical native build inputs:",len(new), "Editor SHA-256:",sha(exe),flush=True)
    return True

result=verified_copy(Path(sys.argv[1]),Path(sys.argv[2]))
with open(os.environ["GITHUB_OUTPUT"],"a",encoding="utf-8") as f:
    print("reused="+str(result).lower(),file=f)
