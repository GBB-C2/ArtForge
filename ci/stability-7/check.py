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
settings = Path(os.environ.get("RUNNER_TEMP", root.parent)) / "artwork-ru-prefs.json"
settings.write_text(json.dumps({"language":"ru"}), encoding="utf-8")
env = dict(os.environ, ARTWORK_IMPORT_TRACE=str(trace), POSEFORGE_SETTINGS=str(settings))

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

# Generate large single images without allocating a large Python bitmap.
import zlib, tempfile, shutil
stress = Path(os.environ.get('RUNNER_TEMP',tempfile.gettempdir()))/'artwork-texture-stress'
stress.mkdir(exist_ok=True)
def chunk(tag, data):
    return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data))
def png(width,height,rows):
    enc=zlib.compressobj(1)
    data=b''.join(enc.compress(b'\0'+row) for row in rows)+enc.flush()
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,6,0,0,0))+chunk(b'IDAT',data)+chunk(b'IEND',b'')
shutil.copyfile(assets/'skinned_triangle.bin',stress/'skinned_triangle.bin')
fixture=json.loads((assets/'skinned_triangle.gltf').read_bytes())
timings=[]
for dim in [4096,8192]:
    name=f'проверка-{dim}.png'
    row=bytes([40,90,160,255])*dim
    (stress/name).write_bytes(png(dim,dim,(row for _ in range(dim))))
    fixture['images'][0]={'name':name,'uri':name}
    scene=stress/f'stress-{dim}.gltf'
    scene.write_text(json.dumps(fixture,ensure_ascii=False),encoding='utf-8')
    start=time.monotonic()
    report=json.loads(execute('--import-report',scene))
    assert [(i['width'],i['height']) for i in report['images']]==[(dim,dim)], report
    read_ms=round((time.monotonic()-start)*1000,2)
    start=time.monotonic()
    execute('--render',scene,checks/f'stress-{dim}.png',128,128)
    timings.append({'size':dim,'import_process_ms':read_ms,'render_process_ms':round((time.monotonic()-start)*1000,2)})
    print('Windows texture workload',timings[-1],flush=True)

broken=stress/'повреждён.glb'
broken.write_bytes(b'glTF'+struct.pack('<II',2,800)+b'\0'*3)
message=execute('--import-report',broken,fail=True)
assert 'повреждён.glb' in message and 'экспортируйте' in message, message
fixture['images'][0]={'name':'Неподдерживаемая карта','uri':'карта.gif'}
(stress/'карта.gif').write_bytes(b'GIF89a'+b'\0'*40)
scene=stress/'неизвестный-формат.gltf';scene.write_text(json.dumps(fixture,ensure_ascii=False),encoding='utf-8')
warning=json.loads(execute('--import-report',scene))['report']['warnings']
assert any('PNG' in text and 'преобразуйте' in text and 'карта.gif' in text for text in warning),warning
events=[json.loads(line) for line in trace.read_text(encoding='utf-8').splitlines()]
stages={e['stage'] for e in events if e['event']=='end'}
assert {'read_model','read_buffers','decode_image','png_scanlines','gpu_upload','first_offscreen_frame'}<=stages,stages
(checks/'diagnostics.json').write_text(json.dumps({'workloads':timings,'damaged_model':message.strip(),'unsupported_image':warning,'stages':sorted(stages)},ensure_ascii=False,indent=2),encoding='utf-8')

# Distinguish the sampled normal UV visually. Two reference files share a white
# base image and the same lighting. Only the normal coordinates change.
def write_glb(path, doc, binary):
    text=json.dumps(doc,ensure_ascii=False,separators=(',',':')).encode('utf-8')
    text+=b' '*(-len(text)%4); binary+=bytes(-len(binary)%4)
    path.write_bytes(struct.pack('<4sIIII',b'glTF',2,28+len(text)+len(binary),len(text),0x4E4F534A)+text+struct.pack('<II',len(binary),0x004E4942)+binary)
def png_pixels(path):
    raw=path.read_bytes();p=8;data=[]
    while p<len(raw):
        n,tag=struct.unpack_from('>I4s',raw,p);part=raw[p+8:p+8+n];p+=12+n
        if tag==b'IHDR': width,height,depth,color,*_=struct.unpack('>IIBBBBB',part)
        if tag==b'IDAT': data.append(part)
    assert depth==8 and color in (2,6)
    channels=3 if color==2 else 4;stride=width*channels;stream=zlib.decompress(b''.join(data));rows=[];prior=bytes(stride)
    for y in range(height):
        offset=y*(stride+1);kind=stream[offset];row=bytearray(stream[offset+1:offset+stride+1])
        for x in range(stride):
            a=row[x-channels] if x>=channels else 0;b=prior[x];c=prior[x-channels] if x>=channels else 0
            if kind==0: predicted=0
            elif kind==1: predicted=a
            elif kind==2: predicted=b
            elif kind==3: predicted=(a+b)//2
            else:
                assert kind==4
                v=a+b-c;d=[abs(v-a),abs(v-b),abs(v-c)];predicted=(a,b,c)[d.index(min(d))]
            row[x]=(row[x]+predicted)&255
        prior=row;rows.append(bytes(row))
    return rows,channels
doc, raw_bin = parse(neutral/'blender-two-uv.glb')
bin_data=bytearray(raw_bin)
attrs=doc['meshes'][0]['primitives'][0]['attributes']
acc=doc['accessors'][attrs['TEXCOORD_0']];view=doc['bufferViews'][acc['bufferView']]
for idx,(u,v) in enumerate(coords(doc,bin_data,1)):
    struct.pack_into('<ff',bin_data,view.get('byteOffset',0)+acc.get('byteOffset',0)+idx*view.get('byteStride',8),1-u,v)
m=doc['materials'][0];normaltex=m['normalTexture'];basetex=m['pbrMetallicRoughness']['baseColorTexture']
for tex,row in [(normaltex,bytes((128,128,255,255))*2+bytes((255,128,128,255))*2),(basetex,bytes((210,210,210,255))*4)]:
    image_ref=doc['textures'][tex['index']]['source'];payload=png(4,4,[row]*4)
    while len(bin_data)%4: bin_data.append(0)
    doc['bufferViews'][doc['images'][image_ref]['bufferView']]={'buffer':0,'byteOffset':len(bin_data),'byteLength':len(payload)}
    bin_data.extend(payload)
doc['buffers'][0]['byteLength']=len(bin_data)
frames={}
for label,bc,norm in [('mixed',1,0),('reference',0,0),('wrong-layer',1,1)]:
    basetex['texCoord']=bc;normaltex['texCoord']=norm
    scene=stress/f'normal-{label}.glb';write_glb(scene,doc,bin_data[:])
    output=checks/f'normal-{label}.png';execute('--render',scene,output,128,128)
    frames[label]=png_pixels(output)[0]
assert frames['mixed']==frames['reference'],'Normal map disagrees with the separately rendered reference'
changed=sum(a!=b for row1,row2 in zip(frames['mixed'],frames['wrong-layer']) for a,b in zip(row1,row2))
assert changed>150,'Wrong normal set had too little visible effect: '+str(changed)
print('Independent normal map verified against both reference renders;',changed,'different channel values',flush=True)
for layer in range(2,8): attrs[f'TEXCOORD_{layer}']=attrs['TEXCOORD_1']
basetex['texCoord']=7;normaltex['texCoord']=0
scene=stress/'eight-uvs.glb';write_glb(scene,doc,bin_data[:])
out=stress/'eight-uvs-roundtrip.glb';execute('--export-glb',scene,out)
d,b=parse(out);assert (d['materials'][0]['pbrMetallicRoughness']['baseColorTexture']['texCoord']==7 and all('TEXCOORD_'+str(i) in d['meshes'][0]['primitives'][0]['attributes'] for i in range(8)))
