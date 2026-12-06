"""Exercise the actual distributed editor, and compare scenes in the same Blender installation."""
from pathlib import Path
import collections, hashlib, json, os, shutil, struct, subprocess, sys, time
import numpy as np
from scipy.spatial import cKDTree
from PIL import Image, ImageChops

root=Path(os.environ["ARP_WORK"])
pkg=Path(os.environ["ARP_PACKAGE"])
out=root/"reports";out.mkdir(exist_ok=True)
here=Path(__file__).parent.resolve()
cfg=json.loads((root/"locations.json").read_text())
blender=Path(cfg["blender"]);src=Path(cfg["blend"]);exe=pkg/"3DArtWork.exe"
assert hashlib.sha256(exe.read_bytes()).hexdigest()=="18cd1d68714347dd3fcb3e918647e7292b3303cd43feea97dc88d214683aef4c"
def put(name,value):
    (out/(name+".json")).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
def asjson(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))
def run(tag,args,limit=180,json_output=False):
    a=out/(tag+".stdout.txt");b=out/(tag+".stderr.txt")
    t=time.monotonic();timed=False
    with a.open("wb") as s,b.open("wb") as e:
        try:
            p=subprocess.run([str(x) for x in args],cwd=root,stdout=s,stderr=e,timeout=limit)
            rc=p.returncode
        except subprocess.TimeoutExpired:
            rc=None;timed=True
    r={"exit":rc,"timeout":timed,"seconds":round(time.monotonic()-t,3)}
    if json_output and rc==0:
        msg=a.read_bytes().decode("utf-8-sig",errors="replace")
        try:put(tag,json.loads(msg[msg.index("{"):msg.rindex("}")+1]))
        except (ValueError,TypeError) as err:r["parse_error"]=str(err)
    if rc!=0:
        r["error"]=(b.read_bytes()+a.read_bytes()).decode("utf-8-sig",errors="replace")[-1250:]
    print(tag, r,flush=True)
    return r
def launch_blender(tag,mode):
    args=[blender,"--background","--factory-startup","--disable-autoexec","--threads","2"]
    if mode[0]=="build":args.append(src)
    return run(tag,[*args,"--python-exit-code","1","--python",here/"blender_probe.py","--",*mode],700)

def glb(path):
    raw=path.read_bytes()
    magic,rev,length,n,kind=struct.unpack_from("<4sIII4s",raw)
    assert (magic,rev,length,kind)==(b"glTF",2,len(raw),b"JSON")
    doc=json.loads(raw[20:20+n])
    buf=raw[28+n:]
    def acc(i):
        desc=doc["accessors"][i]; v=doc["bufferViews"][desc["bufferView"]]
        typ={5120:"i1",5121:"u1",5122:"<i2",5123:"<u2",5125:"<u4",5126:"<f4"}[desc["componentType"]]
        dim={"SCALAR":1,"VEC2":2,"VEC3":3,"VEC4":4,"MAT4":16}[desc["type"]]
        size=np.dtype(typ).itemsize
        a=np.ndarray((desc["count"],dim),dtype=typ,buffer=buf,offset=v.get("byteOffset",0)+desc.get("byteOffset",0),
                     strides=(v.get("byteStride",size*dim),size))
        if desc.get("normalized") and a.dtype.kind!="f":a=a.astype(np.float32)/np.iinfo(a.dtype).max
        return a
    nodes=doc.get("nodes",[]);names=[n.get("name",str(i)) for i,n in enumerate(nodes)]
    skins=[{"name":s.get("name"),"joints":[names[i] for i in s['joints']]} for s in doc.get("skins",[])]
    mrows=[]; h=collections.Counter(); worst=0.;indices_used=0;uv_sets=collections.Counter()
    for m in doc.get("meshes",[]):
        count=tri=0;shapes=[];targets=m.get("extras",{}).get("targetNames",[])
        for p in m["primitives"]:
            at=p["attributes"];count+=doc["accessors"][at["POSITION"]]["count"]
            tri+=(doc["accessors"][p["indices"]]["count"] if "indices" in p else doc["accessors"][at["POSITION"]]["count"])//3 if p.get("mode",4)==4 else 0
            shapes.append(len(p.get("targets",[])))
            for key in at:
                if key.startswith("TEXCOORD_"):uv_sets[key]+=1
            sets=sorted(int(k.split("_")[1]) for k in at if k.startswith("WEIGHTS_"))
            if not sets:continue
            w=np.concatenate([acc(at[f"WEIGHTS_{s}"]).astype('float64') for s in sets],axis=1)
            j=np.concatenate([acc(at[f"JOINTS_{s}"]).astype(np.int32) for s in sets],axis=1)
            # Blender and the editor write unique influences; count strictly positive joint weights.
            if w.shape[1]>4:
                j=np.where(w>0,j,-1);order=np.argsort(j,axis=1)
                js=np.take_along_axis(j,order,axis=1);ws=np.take_along_axis(w,order,axis=1)
                for k in range(w.shape[1]-1,0,-1):
                    dup=(js[:,k]==js[:,k-1])&(js[:,k]>=0)
                    ws[dup,k-1]+=ws[dup,k];ws[dup,k]=0.
                w=ws
                cut=np.sort(w,axis=1)[:,:-4].sum(axis=1)/np.maximum(w.sum(axis=1),1e-20)
                worst=max(worst,float(cut.max(initial=0.)))
            h.update(map(int,np.sum(w>0.,axis=1)));indices_used+=len(w)
        mrows.append({"name":m.get("name"),"vertices":count,"triangles":tri,"shape_counts":shapes,"target_names":targets})
    anim=[]
    for a in doc.get("animations",[]):
        ch=a["channels"];times=[doc['accessors'][s['input']] for s in a["samplers"]]
        anim.append({"name":a.get("name"),"channels":dict(collections.Counter(c["target"]["path"] for c in ch)),
                     "duration":max([t.get("max",[0])[0] for t in times],default=0)-min([t.get("min",[0])[0] for t in times],default=0),
                     "animated_nodes":len(set(c['target'].get('node') for c in ch))})
    maps=[]
    for m in doc.get("materials",[]):
        pbr=m.get("pbrMetallicRoughness",{})
        maps.append({"name":m.get("name"),"base":pbr.get("baseColorTexture"),"mr":pbr.get("metallicRoughnessTexture"),
                     "normal":m.get("normalTexture"),"emissive":m.get("emissiveTexture"),"occlusion":m.get("occlusionTexture")})
    return {"bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest(),"nodes":len(nodes),"meshes":mrows,
            "skins":skins,"skins_on_nodes":sum('skin'in n for n in nodes),"animations":anim,
            "images":[{"name":i.get("name"),"embedded":"bufferView"in i,"mime":i.get("mimeType")} for i in doc.get("images",[])],
            "uv_sets":dict(uv_sets),"materials":maps,"influence_histogram":dict(h),"skin_vertex_records":indices_used,
            "over_4":sum(v for k,v in h.items() if k>4),"maximum_discardable_weight":worst}

def compare(left,right):
    a=np.load(root/(left+".npz"));b=np.load(root/(right+".npz"))
    rows=[]
    for k in ('p0','p1','p2'):
        v=a[k];w=b[k];height=float(np.ptp(v[:,2]))
        def one(P,Q):
            # Deterministic sampling, with the same bound in both directions.
            selected=P[::max(1,(len(P)+29999)//30000)]
            return cKDTree(Q).query(selected,k=1,workers=2)[0]
        d=np.concatenate((one(v,w),one(w,v)))
        rows.append({"sample_points":int(len(d)),"height":height,"rms":float(np.sqrt(np.mean(d*d))),
                     "p95":float(np.quantile(d,.95)),"max":float(d.max()),"max_pct_height":float(d.max()*100/max(height,1e-12))})
    return rows

def gui(tag,path):
    old=(Path(os.environ['GITHUB_WORKSPACE'])/'ci'/'stability-7'/'window.py').read_text(encoding="utf8")
    token='scene = root / "crates/io/tests/fixtures/blender-two-uv.glb"'
    if token not in old:raise ValueError("unrecognized GUI checker")
    harness=root/"window-probe.py"
    harness.write_text(old.replace(token,"scene = Path(os.environ['ARP_TEST_FILE'])"),encoding="utf8")
    os.environ['ARP_TEST_FILE']=str(path)
    return run("gui-"+tag,[sys.executable,harness,pkg,out/("window-"+tag)],140)

def unpack_glb(path):
    raw=path.read_bytes()
    n=struct.unpack_from("<I",raw,12)[0]
    return json.loads(raw[20:20+n]),raw[20+n:]

def write_doc(path,doc,chunks):
    data=json.dumps(doc,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
    data+=b' '*(-len(data)%4)
    path.write_bytes(struct.pack('<4sIII4s',b'glTF',2,20+len(data)+len(chunks),len(data),b'JSON')+data+chunks)

def by_object(tag_a,tag_b):
    output={}
    for left,right in [(tag_a,tag_b),(tag_b,tag_a)]:
        la=np.load(root/(left+'.npz'))
        rb=np.load(root/(right+'.npz'))
        meta=asjson(out/('probe-motion.json' if left=='reference' else 'read-'+left+'.json'))
        points=la['p1'];target=rb['p1'];tree=cKDTree(target)
        cursor=0;rows=[]
        for name,count in meta['objects']:
            part=points[cursor:cursor+count];cursor+=count
            dist=tree.query(part,k=1)[0]
            rows.append({'mesh':name,'vertices':count,'max':float(dist.max()),'p95':float(np.quantile(dist,.95)),
                         'max_at':part[dist.argmax()].tolist(),'bounds':[part.min(axis=0).tolist(),part.max(axis=0).tolist()]})
        output[left+'_to_'+right]=rows
    return output

def focus():
    res={}
    res['blender']=launch_blender('blender-focus',['build'])
    raw=root/'author-default.glb'
    d,bin=unpack_glb(raw)
    suspects=[]
    for i,n in enumerate(d.get('nodes',[])):
        s=np.array(n.get('scale',[1,1,1]),dtype=float)
        m=n.get('matrix')
        if m is not None:s=np.linalg.norm(np.array(m).reshape((4,4))[:3,:3],axis=1)
        if np.min(np.abs(s))<=1e-7:
            suspects.append({'i':i,'node':dict(n),'scales':s.tolist()})
            if m is None:n['scale']=[float(v) if abs(v)>1e-7 else (-1e-6 if v<0 else 1e-6) for v in s]
            else:
                mm=np.array(m).reshape((4,4)).astype(float)
                for k,v in enumerate(s):
                    if v<=1e-7:
                        if v>1e-20:mm[k,:3]*=1e-6/v
                        else:mm[k,:3]=np.eye(3)[k]*1e-6
                n['matrix']=mm.flatten().tolist()
    put('label-scales',suspects)
    fixed=root/'labels-with-small-scale.glb'
    write_doc(fixed,d,bin)
    for name,p in [('full',raw),('labels-with-small-scale',fixed),('selected-original',root/'selected-original.glb')]:
        res[name]=run('focus-import-'+name,[exe,'--import-report',p],180,True)
    res['full_blender_read']=launch_blender('original-blender-reader',['read',str(raw),'original-whole'])
    fixed_eye=np.array([1.37,1.20,1.65]);target=np.array([-.06,.56,.05])
    axis=fixed_eye-target;axis/=np.linalg.norm(axis);x=np.cross([0,1,0],axis);x/=np.linalg.norm(x);y=np.cross(axis,x)
    matrix=np.eye(4);matrix[:3,:3]=np.array([x,y,axis]).T;matrix[:3,3]=fixed_eye
    cameras={}
    for tag in ('bridge','motion','author-fbx'):
        ext='glb' if tag=='bridge' else 'fbx'
        src_asset=root/(tag+'.'+ext);edited=root/(tag+'-editor.glb')
        res['export-'+tag]=run('focus-export-'+tag,[exe,'--export-glb',src_asset,edited],200)
        for label,p in [(tag,src_asset),(tag+'-editor',edited)]:
            res['read-'+label]=launch_blender('focus-read-'+label,['read',str(p),label])
        if (root/(tag+'.npz')).exists() and (root/(tag+'-editor.npz')).exists():
            put('parts-'+tag,by_object(tag,tag+'-editor'))
        if tag!='author-fbx' and (root/(tag+'.npz')).exists():put('parts-reference-'+tag,by_object('reference',tag))
        if not edited.is_file():continue
        cd,pack=unpack_glb(edited);nodes=cd['nodes'];cameras[tag]={'cameras':cd.get('cameras',[]),'nodes_with_camera':[n.copy() for n in nodes if 'camera' in n]}
        if tag=='motion':
            res['render-default-editor']=run('render-default-editor',[exe,'--render',edited,out/'motion-default-editor.png','512','512','0.0666666667','--transparent'],120)
        for n in nodes:n.pop('camera',None)
        cd['cameras']=[{'type':'perspective','perspective':{'yfov':.62,'znear':.02,'zfar':60.}}]
        cd['scenes'][cd.get('scene',0)]['nodes'].append(len(nodes))
        nodes.append({'name':'QA fixed camera', 'camera':0, 'matrix':matrix.T.flatten().tolist()})
        fixed_path=root/(tag+'-fixed-camera.glb')
        write_doc(fixed_path,cd,pack)
        for frame,t in [('rest','0'),('pose','0.0666666667')]:
            pic=out/(tag+'-fixed-'+frame+'.png')
            res['fixed-'+tag+'-'+frame]=run('render-fixed-'+tag+'-'+frame,[exe,'--render',fixed_path,pic,'512','512',t,'--transparent'],120)
    put('source-cameras',cameras)
    put('focus-outcomes',res)

if os.environ.get('ARP_FOCUS'):
    focus()
    sys.exit(0)



outcomes={}
outcomes["blend_open"]=run("direct-blend",[exe,"--import-report",src],json_output=True)
outcomes["blender"]=launch_blender("blender-source",["build"])
put("outcomes",outcomes)
frames=asjson(out/"source-blender.json") if (out/"source-blender.json").is_file() else {"fps":24}
probe_seconds=4/frames["fps"]
for tag,ext in [('author-fbx','fbx'),('author-default','glb'),('bridge','glb'),('deform','glb'),('deform4','glb'),('motion','fbx')]:
    path=root/(tag+'.'+ext);result={};outcomes[tag]=result
    if not path.is_file():result['missing_export']=True;continue
    if ext=='glb':put('glb-'+tag,glb(path))
    result['import']=run('import-'+tag,[exe,'--import-report',path],240,json_output=True)
    put('outcomes',outcomes)
    if result['import']['exit']!=0:
        if tag=='author-fbx' and (out/'source-blender.json').is_file():
            result['blender_reference_read']=launch_blender('read-input-'+tag,['read',str(path),tag])
            put('outcomes',outcomes)
        continue
    result['validate']=run('validate-'+tag,[exe,'--validate',path],240)
    result['detect']=run('detect-'+tag,[exe,'--detect-skeleton',path],240,True)
    result['export']=run('output-'+tag,[exe,'--export-glb',path,root/(tag+'-editor.glb')],300)
    revised=root/(tag+'-editor.glb')
    if revised.is_file():put('glb-'+tag+'-editor',glb(revised))
    if tag in ('author-fbx','bridge','deform','deform4','motion') and (out/'source-blender.json').is_file():
        result['blender_reference_read']=launch_blender('read-input-'+tag,['read',str(path),tag])
        if revised.is_file():result['blender_editor_read']=launch_blender('read-output-'+tag,['read',str(revised),tag+'-editor'])
        if (root/(tag+'.npz')).is_file() and (root/(tag+'-editor.npz')).is_file():
            diff={'Blender_read_of_interchange_vs_3DArtWork_roundtrip':compare(tag,tag+'-editor')}
            if tag!='author-fbx' and (root/'reference.npz').is_file():diff['authoring_scene_vs_interchange']=compare('reference',tag)
            put('delta-'+tag,diff)
    if tag in ('author-fbx','bridge','deform4','motion'):
        result['window']=gui(tag,path)
        for key,sec in [('start',0.),('pose',probe_seconds)]:
            img=out/(tag+'-'+key+'.png')
            result['render_'+key]=run('render-'+tag+'-'+key,[exe,'--render',path,img,'640','640',str(sec),'--transparent'],180)
            if img.exists():
                with Image.open(img) as im:result['render_'+key]['alpha_bbox']=im.convert('RGBA').getchannel('A').getbbox()
    put('outcomes',outcomes)
assert hashlib.sha256(src.read_bytes()).hexdigest()==asjson(out/'source.json')['blend_sha256']
print("Model file remained byte-identical.",flush=True)

