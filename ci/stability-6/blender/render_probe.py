import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def windows_path(path):
    p = str(path.resolve())
    return p if os.name == "nt" else "Z:" + p.replace("/", "\\")


def main():
    exe, fixtures, output = map(Path, sys.argv[1:4])
    output.mkdir(exist_ok=True, parents=True)
    expected = sys.argv[4]
    with exe.open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == expected
    launcher = [] if os.name == "nt" else [os.environ["WINE64"]]
    summary = {}
    cases = [("default", {}, 165), ("raster", {"ARTFORGE_RASTER_PREVIEW": "1"}, 120)]
    if os.name != "nt":
        cases = [("vulkan", {"WGPU_BACKEND": "vulkan", "ARTFORGE_RASTER_PREVIEW": "1"}, 150)]
    for mode, extra, limit in cases:
        for variant in ["two", "same"]:
            name = mode + "-" + variant
            image = output / (name + ".png")
            args = [*launcher, str(exe.resolve()), "--render",
                    windows_path(fixtures / ("blender-" + variant + "-uv.glb")),
                    windows_path(image), "256", "256"]
            start = time.monotonic()
            trace = []
            seen = 0
            err = output / (name + "-stderr.txt")
            timed_out = False
            with err.open("wb") as errors, (output / (name + "-stdout.txt")).open("wb") as messages:
                proc = subprocess.Popen(args, env={**os.environ, **extra}, stdout=messages, stderr=errors)
                while True:
                    state = proc.poll()
                    elapsed = time.monotonic() - start
                    lines = err.read_bytes().decode("utf-8-sig", errors="replace").splitlines()
                    if len(lines) > seen:
                        added = lines[seen:]
                        trace.extend({"second": round(elapsed, 2), "line": line} for line in added)
                        print(name, round(elapsed, 1), *added, sep=" | ", flush=True)
                        seen = len(lines)
                    if state is not None:
                        break
                    if elapsed >= limit:
                        timed_out = True
                        proc.kill()
                        proc.wait(timeout=10)
                        break
                    time.sleep(0.5)
            valid = image.is_file() and image.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
            summary[name] = {"exit": proc.returncode, "seconds": round(time.monotonic()-start, 2),
                             "timeout": timed_out, "png": valid, "trace": trace}
            (output / "report.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            if not valid:
                break
        if any(s["png"] for s in summary.values()):
            break


if __name__ == "__main__":
    main()
