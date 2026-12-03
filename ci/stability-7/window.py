import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time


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
    scene = root / "crates/io/tests/fixtures/blender-two-uv.glb"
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
