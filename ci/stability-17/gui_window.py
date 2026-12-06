import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def drag_control(win, hwnd, output):
    import math
    from PIL import ImageGrab
    win.GetClientRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
    win.GetDpiForWindow.argtypes=[wintypes.HWND]
    win.ClientToScreen.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.POINT)]
    win.ShowWindow(hwnd,3)
    win.SetForegroundWindow(hwnd)
    time.sleep(0.8)
    rect=wintypes.RECT()
    win.GetClientRect(hwnd,ctypes.byref(rect))
    scale=win.GetDpiForWindow(hwnd)/96.
    width,height=rect.right,rect.bottom
    view_height=height-96*scale
    data=json.loads((output.parent/"outlines.json").read_text())
    c=data["camera"]
    axis=[math.sin(.48)*math.cos(.21),math.sin(.21),math.cos(.48)*math.cos(.21)]
    distance=c["ortho_size"]*2.88
    eye=[x+v*distance for x,v in zip(c["target"],axis)]
    right=[math.cos(.48),0.,-math.sin(.48)]
    up=[-math.sin(.48)*math.sin(.21),math.cos(.21),-math.cos(.48)*math.sin(.21)]
    def dot(a,b):return sum(i*j for i,j in zip(a,b))
    def xy(p):
        d=[x-y for x,y in zip(p,eye)]
        f=view_height*.5/(-dot(d,axis)*math.tan(c["fov_y_radians"]*.5))
        return (width*.5+dot(d,right)*f,60*scale+view_height*.5-dot(d,up)*f)
    def param(x,y):return ((y&65535)<<16)|(x&65535)
    method="posted"
    def mouse(x,y,kind,buttons):
        point=wintypes.POINT(x,y)
        win.ClientToScreen(hwnd,ctypes.byref(point))
        if method=="physical":
            win.SetCursorPos(point.x,point.y)
            if kind!=0x0200:win.mouse_event(2 if kind==0x0201 else 4,0,0,0,0)
        elif method=="sync":
            result=ctypes.c_size_t()
            win.SendMessageTimeoutW(hwnd,kind,buttons,param(x,y),2,2000,ctypes.byref(result))
        else:
            win.PostMessageW(hwnd,kind,buttons,param(x,y))
        time.sleep(.21)
    def shot(name):
        try:
            # DX12 updates appear in the composed desktop. PrintWindow may return
            # the last surface image that existed before user input.
            origin=wintypes.POINT(0,0)
            win.ClientToScreen(hwnd,ctypes.byref(origin))
            image=ImageGrab.grab(bbox=(origin.x,origin.y,origin.x+width,origin.y+height))
            if image.getbbox():
                image.save(output/name)
                return image
        except Exception as e: print("Window image",e)
    target="c_hand_ik.l"
    shape=data["frames"]["rest"][target]
    pts=[xy(p) for p in shape["points"]]
    others=[]
    all_widgets=json.loads((output.parent/"all-rest.json").read_text())
    for name,w in all_widgets.items():
        if name==target:continue
        screen=[xy(p) for p in w["points"]]
        for a,b in w["edges"]:
            p,q=screen[a],screen[b]
            if max(p[0],q[0])<min(k[0] for k in pts)-10 or min(p[0],q[0])>max(k[0] for k in pts)+10:continue
            if max(p[1],q[1])<min(k[1] for k in pts)-10 or min(p[1],q[1])>max(k[1] for k in pts)+10:continue
            others.append((p,q))
    def dist(x,y,seg):
        (a,b),(c,d)=seg
        t=max(0.,min(1.,((x-a)*(c-a)+(y-b)*(d-b))/max(.000001,(c-a)**2+(d-b)**2)))
        return math.hypot(x-a-t*(c-a),y-b-t*(d-b))
    points=[]
    for a,b in shape["edges"]:
        for t in (.15,.3,.45,.6,.75,.9):
            x=round(pts[a][0]+(pts[b][0]-pts[a][0])*t);y=round(pts[a][1]+(pts[b][1]-pts[a][1])*t)
            margin=min((dist(x,y,s) for s in others),default=100.)-dist(x,y,(pts[a],pts[b]))
            points.append((margin,x,y))
    choices=[]
    for margin,x,y in sorted(points,reverse=True):
        if not any((x-i)**2+(y-j)**2<13 for i,j in choices):choices.append((x,y))
        if len(choices)==6:break
    win.SetCursorPos.argtypes=[ctypes.c_int,ctypes.c_int]
    corner=wintypes.POINT(choices[0][0],choices[0][1]);win.ClientToScreen(hwnd,ctypes.byref(corner))
    physical_ok=win.SetCursorPos(corner.x,corner.y)
    sample_cursor=wintypes.POINT();win.GetCursorPos(ctypes.byref(sample_cursor))
    print("Physical desktop",physical_ok,tuple((sample_cursor.x,sample_cursor.y)),"request",tuple((corner.x,corner.y)), "choices",choices,flush=True)
    tries=[]
    log=output.parent/"gui-requests.jsonl"
    seen=0
    shot("before.png")
    attempts=[(method,x,y) for method in (["physical","sync","posted"] if physical_ok else ["sync","posted"]) for x,y in choices[:3]]
    for method,x,y in attempts:
        tries.append([x,y])
        mouse(x,y,0x0200,0)
        mouse(x,y,0x0201,1)
        for t in (0.25,.5,.75,1.0):mouse(x+round(28*scale*t),y-round(16*scale*t),0x0200,1)
        mouse(x+round(28*scale),y-round(16*scale),0x0202,0)
        shot("attempt-"+str(len(tries))+".png")
        limit=time.monotonic()+1.3
        while time.monotonic()<limit:
            events=[json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
            if len(events)>seen:
                seen=len(events)
                if events[-1]["name"]==target and events[-1]["changed_bones"]>0:
                    # The event is logged in Blender just before its response is
                    # written. Wait for the editor to consume and present it.
                    deadline=time.monotonic()+7
                    while time.monotonic()<deadline:
                        time.sleep(.25)
                        directory=Path(os.environ["ARTWORK_RIG_DIR"])
                        if not any(directory.glob("request-*.json")) and not any(directory.glob("reply-*.json")):
                            break
                    # The solved-status message is much wider than the waiting
                    # message in the Russian demo workspace.
                    deadline=time.monotonic()+26
                    while time.monotonic()<deadline:
                        time.sleep(.65)
                        displayed=shot("after.png")
                        if displayed is None:continue
                        status=displayed.crop((10,height-25,min(width-100,600),height-4)).convert("L")
                        ink=status.point(lambda n:255 if n>115 else 0).getbbox()
                        if ink and ink[2]>300 and time.monotonic()>deadline-23:
                            break
                    else:print("Waiting for solved status exceeded 26 seconds",flush=True)
                    info={"controller":target,"client":[width,height],"scale":scale,"attempts":tries,"events":events,"method":method}
                    (output/"drag.json").write_text(json.dumps(info,indent=2))
                    return
                break
            time.sleep(.04)
    (output/"drag.json").write_text(json.dumps({"client":[width,height],"scale":scale,"attempts":tries,
        "events":events,"extent":[min(x for x,y in pts),min(y for x,y in pts),max(x for x,y in pts),max(y for x,y in pts)]},indent=2))
    raise RuntimeError("The viewport drag did not reach the wrist controller")

def main():
    root, output = (Path(arg).resolve() for arg in sys.argv[1:])
    output.mkdir(parents=True, exist_ok=True)
    assert "WGPU_DX12_COMPILER" not in os.environ
    win = ctypes.windll.user32
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    win.EnumWindows.argtypes = [callback, wintypes.LPARAM]
    win.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    win.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    win.IsWindowVisible.argtypes = [wintypes.HWND]
    win.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                        wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    win.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    records = []
    hwnd = None
    binary = root / "3DArtWork.exe"
    scene = Path(os.environ["ARP_WORK"]) / "controls.glb"
    errors = output / "window-stderr.txt"
    with errors.open("wb") as error_log, (output / "window-stdout.txt").open("wb") as message_log:
        start = time.monotonic()
        trace = output / "window-import.jsonl"
        demo_settings=output/"demo-settings.json"
        demo_settings.write_text(json.dumps({"language":"ru","accent":"red"}),encoding="utf-8")
        recovery=Path(os.environ["ARP_WORK"])/"viewport-recovery"
        recovery.mkdir(exist_ok=True)
        env = dict(os.environ, ARTWORK_IMPORT_TRACE=str(trace), POSEFORGE_SETTINGS=str(demo_settings),
                   POSEFORGE_RECOVERY_DIR=str(recovery))
        proc = subprocess.Popen([str(binary), str(scene)], cwd=output, stdout=message_log, stderr=error_log, env=env)
        try:
            while time.monotonic() - start < 70:
                if proc.poll() is not None:
                    raise RuntimeError(f"Exited before window test: {proc.returncode}")
                windows = []
                @callback
                def check(handle, param):
                    pid = wintypes.DWORD()
                    win.GetWindowThreadProcessId(handle, ctypes.byref(pid))
                    if pid.value == proc.pid and win.IsWindowVisible(handle):
                        title = ctypes.create_unicode_buffer(512)
                        win.GetWindowTextW(handle, title, len(title))
                        if "3d artwork" in title.value.lower():
                            windows.append((handle, title.value))
                    return True
                win.EnumWindows(check, 0)
                log = errors.read_bytes().decode("utf-8-sig", errors="replace")
                if windows and ("initialization complete" in log.lower() or "подготовка завершена" in log.lower()):
                    break
                time.sleep(0.25)
            else:
                raise RuntimeError("No visible editor window with completed renderer initialization")
            hwnd, title = windows[0]
            warmed = round(time.monotonic()-start, 3)
            # Give the first frame and its material pipeline time to complete.
            # A stalled render thread would stop processing WM_NULL indefinitely.
            for _ in range(32):
                begin = time.monotonic()
                value = ctypes.c_size_t()
                success = bool(win.SendMessageTimeoutW(hwnd, 0, 0, 0, 2, 650, ctypes.byref(value)))
                records.append({"ok": success, "ms": round((time.monotonic()-begin)*1000, 2)})
                if proc.poll() is not None:
                    raise RuntimeError(f"Window process exited: {proc.returncode}")
                time.sleep(0.25)
            events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
            assert any(e["stage"]=="first_present_after_import" and e["event"]=="end" for e in events), events
            drag_control(win,hwnd,output)
            summary = {"title": title, "renderer_ready_s": warmed, "messages": records}
            (output / "window.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
            assert all(x["ok"] for x in records[-12:]), records
            print("Visible window:", title, "ready", warmed, "s;", sum(x["ok"] for x in records), "of", len(records), "messages received", flush=True)
        finally:
            if hwnd:
                win.PostMessageW(hwnd, 0x0010, 0, 0)
            try:
                proc.wait(timeout=25)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    saved=next(recovery.glob("*.3dart"))
    project=json.loads(saved.read_text(encoding="utf-8-sig"))
    if "project" in project:project=project["project"]
    inputs=[n for n in project["nodes"] if (n.get("blender_rig") or {}).get("input")]
    assert len(inputs)==1 and inputs[0]["name"]=="c_hand_ik.l",[(n["name"],n["id"]) for n in inputs]
    edited=inputs[0]["blender_rig"]["input"]
    assert any(abs(v)>0.001 for v in edited["translation"]),edited
    (output/"recovered-pose.json").write_text(json.dumps({"name":inputs[0]["name"],"input":edited}),encoding="utf-8")


if __name__ == "__main__":
    main()
