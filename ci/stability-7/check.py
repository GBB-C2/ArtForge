"""Verify the shipped native Windows editor with Blender-produced UVs and a real DirectX render."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import time

root = Path(sys.argv[1]).resolve()
checks = root / 'checks'
exe = root / '3DArtWork.exe'
assets = root / 'crates/io/tests/fixtures'
neutral = Path(__file__).resolve().parents[1] / 'stability-6/blender/neutral'
trace = checks / 'import-timing.jsonl'
env = dict(os.environ, ARTWORK_IMPORT_TRACE=str(trace), ARTFORGE_LANG='ru')

def execute(*args, fail=False):
    started = time.monotonic()
    out = subprocess.run([exe, *map(str, args)], capture_output=True, timeout=100, env=env)
    data = (out.stdout + out.stderr).decode('utf-8-sig', 'replace')
    if (out.returncode != 0) != fail: raise RuntimeError(f'{args}: {out.returncode}: {data[-1800:]}')
    return out.stdout.decode('utf-8-sig', 'replace') if not fail else data

def parse(path):
    data = path.read_bytes()
    size = int.from_bytes(data[12:16], 'little')
    return json.loads(data[20:20+size]), data[28+size:]

for name in ['same','two']:
    scene=assets/f'blender-{name}-uv.glb'
    project=json.loads(execute('--import-report',scene))
    maps=project['material_maps'][0]
    assert maps['base_color'] is not None and maps['normal'] is not None, maps
    sets=maps['tex_coords']
    source,source_bin=parse(scene)
    mat=source['materials'][0]; base=mat['pbrMetallicRoughness']['baseColorTexture'].get('texCoord',0); normal=mat['normalTexture'].get('texCoord',0)
    assert (sets['base_color'],sets['normal'])==(base,normal),sets
    out=checks/f'roundtrip-{name}.glb'
    execute('--export-glb',scene,out)
    result,blob=parse(out); m=result['materials'][0]
    assert base==m['pbrMetallicRoughness']['baseColorTexture'].get('texCoord',0) and normal==m['normalTexture'].get('texCoord',0)
    def coords(doc, binary, layer):
        attr=doc['meshes'][0]['primitives'][0]['attributes'][f'TEXCOORD_{layer}']
        acc=doc['accessors'][attr]; view=doc['bufferViews'][acc['bufferView']]
        start=view.get('byteOffset',0)+acc.get('byteOffset',0); stride=view.get('byteStride',8)
        return [struct.unpack_from('<ff',binary,start+i*stride) for i in range(acc['count'])]
    for layer in {base,normal}: assert coords(source,source_bin,layer)==coords(result,blob,layer)
    assert not project['report']['missing_textures'] and not any('пропущена' in x for x in project['report']['warnings'])
    png=checks/f'blender-{name}.png'
    execute('--render',neutral / scene.name,png,256,256)
    assert png.read_bytes()[:8]==b'\x89PNG\r\n\x1a\n'
    print('Blender UV roundtrip / DirectX render',name,sets,flush=True)
