"""Render fixed shadow/highlight swatches with the shipped executable and compare RGBA."""
import copy
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import zlib

def pixels(path):
    raw = path.read_bytes()
    assert raw.startswith(b'\x89PNG\r\n\x1a\n')
    offset = 8
    compressed = bytearray()
    while offset < len(raw):
        length, tag = struct.unpack_from('>I4s', raw, offset)
        data = raw[offset+8:offset+8+length]
        offset += 12 + length
        if tag == b'IHDR':
            width, height, depth, color, _, _, interlaced = struct.unpack('>IIBBBBB', data)
            assert (width,height,depth,color,interlaced) == (128,96,8,6,0)
        if tag == b'IDAT':
            compressed.extend(data)
    plain = zlib.decompress(compressed)
    stride = width*4
    prev = bytes(stride)
    image = []
    for y in range(height):
        at = y*(stride+1)
        mode = plain[at]
        row = bytearray(plain[at+1:at+1+stride])
        for x in range(stride):
            a = row[x-4] if x >= 4 else 0
            b = prev[x]
            c = prev[x-4] if x >= 4 else 0
            if mode == 4:
                p = a+b-c
                predictor = min((a,b,c), key=lambda k: abs(p-k))
            else:
                predictor = (0,a,b,(a+b)//2)[mode]
            row[x] = (row[x]+predictor)&255
        prev = row
        image.extend(tuple(row[x:x+4]) for x in range(0,stride,4))
    return image

def main():
    root = Path(sys.argv[1]).resolve()
    project = json.loads((root/'examples/procedural-modifiers.3dart').read_bytes())
    material = json.loads((root/'examples/orbit-atelier.3dart').read_bytes())['materials'][0]
    node = project['nodes'][0]
    mesh = project['meshes'][0]
    project.update(nodes=[],meshes=[],materials=[],lights=[],active_camera=None)
    project['camera'].update(eye=[0,0,6],target=[0,0,0],up=[0,1,0],orthographic=True,ortho_size=2.)
    project['render_settings']['ambient_intensity'] = 0.
    for i,level in enumerate((0.045,1.3)):
        n,m,mat = map(copy.deepcopy,(node,mesh,material))
        mat.update(id=100+i,name='Grey swatch',base_color=[0.1,0.1,0.1,1.],emissive=[level]*3)
        m.update(id=10+i,material=mat['id'])
        n.update(id=i+1,name='Swatch',mesh=m['id'],modifiers=[])
        n['transform'].update(translation=[-0.8 if i==0 else 0.8,0,0],scale=[0.52]*3)
        project['nodes'].append(n); project['meshes'].append(m); project['materials'].append(mat)
    out = root/'checks'/'split-tone'
    out.mkdir(parents=True,exist_ok=True)
    env = dict(os.environ, ARTFORGE_RASTER_PREVIEW='1')
    env.pop('WGPU_DX12_COMPILER', None)
    images = {}
    for name,hues,enabled in [('original',None,False),('red',[0.,0.],True),('blue',[240.,240.],True),
                               ('split',[240.,0.],True),('muted',[240.,0.],False)]:
        fx = {'enabled':False} if hues is None else {
            'enabled':True, 'list':{'present':65536,'enabled':65536 if enabled else 0,'order':[52]},
            'split_tone':1., 'details':{'split_tone':hues}}
        project['camera']['effects']=fx
        scene=out/(name+'.3dart'); scene.write_text(json.dumps(project),encoding='utf-8')
        dest=out/(name+'.png')
        process=subprocess.run([str(root/'3DArtWork.exe'),'--render',str(scene),str(dest),'128','96','0','--transparent'],
                               cwd=root,env=env,capture_output=True,timeout=240)
        log=(process.stdout+process.stderr).decode('utf-8',errors='replace')
        (out/(name+'.txt')).write_text(log,encoding='utf-8')
        if process.returncode: raise RuntimeError(f'{name} returned {process.returncode}: {log[-1400:]}')
        images[name]=pixels(dest)
    base=images['original']; red=images['red']; blue=images['blue']; split=images['split']
    assert images['muted']==base, 'Disabling the row must restore the original image'
    assert any(p[3]==0 for p in base) and any(p[3]==255 for p in base), 'Transparent and opaque swatches required'
    alpha=max(abs(a[3]-b[3]) for k in ('red','blue','split') for a,b in zip(base,images[k]))
    different=sum(r[3]>200 and r[0]>b[0]+5 and b[2]>r[2]+5 for r,b in zip(red,blue))
    cold=sum(p[3]>200 and p[2]>p[0]+5 for p in split)
    warm=sum(p[3]>200 and p[0]>p[2]+5 for p in split)
    assert alpha<=1 and min(different,cold,warm)>25,(alpha,different,cold,warm)
    result={'colors_changed':different,'cool_shadow_pixels':cold,'warm_highlight_pixels':warm,
            'maximum_alpha_difference':alpha,'muted_exact_match':True,'frames':len(images)}
    print(json.dumps(result)); (out/'results.json').write_text(json.dumps(result),encoding='utf-8')
if __name__=='__main__': main()
