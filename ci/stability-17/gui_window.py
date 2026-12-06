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
    def mouse(x,y,kind,buttons):
        point=wintypes.POINT(x,y)
        win.ClientToScreen(hwnd,ctypes.byref(point))
        win.SetCursorPos(point.x,point.y)
        win.PostMessageW(hwnd,kind,buttons,param(x,y))
        time.sleep(.095)
    def shot(name):
        try:
            image=ImageGrab.grab(window=hwnd)
            if image.getbbox():image.save(output/name)
        except Exception as e: print("Window image",e)
    target="c_hand_ik.l"
    shape=data["frames"]["rest"][target]
    pts=[xy(p) for p in shape["points"]]
    tries=[]
    log=output.parent/"gui-requests.jsonl"
    seen=0
    shot("before.png")
    for a,b in shape["edges"]:
        if len(tries)>=10: break
        x=round((pts[a][0]+pts[b][0])*.5)
        y=round((pts[a][1]+pts[b][1])*.5)
        if any((x-i)**2+(y-j)**2<12 for i,j in tries):continue
        tries.append([x,y])
        mouse(x,y,0x0200,0)
        mouse(x,y,0x0201,1)
        for t in (0.25,.5,.75,1.0):mouse(x+round(28*scale*t),y-round(16*scale*t),0x0200,1)
        mouse(x+round(28*scale),y-round(16*scale),0x0202,0)
        limit=time.monotonic()+1.3
        while time.monotonic()<limit:
            events=[json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
            if len(events)>seen:
                seen=len(events)
                if events[-1]["name"]==target and events[-1]["changed_bones"]>0:
                    time.sleep(.8)
                    shot("after.png")
                    info={"controller":target,"client":[width,height],"scale":scale,"attempts":tries,"events":events}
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
        env = dict(os.environ, ARTWORK_IMPORT_TRACE=str(trace))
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
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


if __name__ == "__main__":
    main()
