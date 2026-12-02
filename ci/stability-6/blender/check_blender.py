"""Exercise the previous and current Windows releases with Blender-authored GLBs."""
import json
import os
from pathlib import Path
import statistics
import struct
import subprocess
import sys
import time


def command(binary, args, timeout=120):
    start = time.perf_counter()
    result = subprocess.run([str(binary), *map(str, args)], capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{binary.name} {args[0]} ({result.returncode}): "
                           + (result.stderr + result.stdout).decode("utf-8", errors="replace")[-1500:])
    return result.stdout.decode("utf-8-sig"), (time.perf_counter() - start) * 1000


def document(path):
    with path.open("rb") as f:
        magic, version, size, n, kind = struct.unpack("<4sIII4s", f.read(20))
        assert (magic, version, size, kind) == (b"glTF", 2, path.stat().st_size, b"JSON")
        return json.loads(f.read(n))


def main():
    root, previous, inputs = (Path(arg).resolve() for arg in sys.argv[1:])
    binary = root / "3DArtWork.exe"
    checks = root / "checks"
    stats = {}
    fixtures = root / "crates" / "io" / "tests" / "fixtures"
    for label, exe in [("before", previous), ("after", binary)]:
        for variant in ["two", "same"]:
            scene = fixtures / f"blender-{variant}-uv.glb"
            out, _ = command(exe, ["--import-report", scene])
            report = json.loads(out)
            (checks / f"blender-{variant}-{label}.json").write_text(out, encoding="utf-8")
            assert report["report"]["textures"] == 2 and not report["report"]["missing_textures"], report
            with_uv_mismatch = variant == "two"
            skipped = "Base color" if label == "before" else "Normal"
            assert any(skipped in w for w in report["report"]["warnings"]) == with_uv_mismatch, report
            if label == "after":
                maps = report["material_maps"][0]
                images = {image["id"]: image for image in report["images"]}
                assert images[maps["base_color"]]["name"] == "Colour patches", maps
                assert (maps["normal"] is None) == with_uv_mismatch, maps
                if maps["normal"] is not None:
                    assert images[maps["normal"]]["name"] == "Flat normal", maps
            roundtrip = checks / f"roundtrip-{label}-{variant}.glb"
            command(exe, ["--export-glb", scene, roundtrip])
            material = document(roundtrip)["materials"][0]
            assert ("baseColorTexture" in material["pbrMetallicRoughness"]) == (label == "after" or not with_uv_mismatch)
            assert ("normalTexture" in material) == (label == "before" or not with_uv_mismatch)
            roundtrip.unlink()

    scene = inputs / "blender-linked.glb"
    linked = document(scene)
    assert len(linked["meshes"]) == 1 and len(linked["nodes"]) == 512
    timings = {"before": [], "after": []}
    for label, exe in [("before", previous), ("after", binary)] * 4:
        stdout, elapsed = command(exe, ["--import-report", scene])
        report = json.loads(stdout)
        assert report["nodes"] == 512 and report["report"]["meshes"] == 1
        timings[label].append(round(elapsed, 2))
    stats["linked"] = {"nodes": 512, "vertices_per_mesh": report["report"]["vertices"],
                       "ms": timings, "median_after_warmup_ms": {k: statistics.median(v[1:]) for k, v in timings.items()}}
    print("Linked Blender scene:", json.dumps(stats["linked"]), flush=True)

    assert "WGPU_DX12_COMPILER" not in os.environ and Path.cwd().resolve() != binary.parent
    renders = {}
    stats["render_ms"] = {}
    for variant in ["two", "same"]:
        name = f"blender-{variant}-after"
        fixture = inputs / "neutral" / f"blender-{variant}-uv.glb"
        png = checks / (name + ".png")
        _, ms = command(binary, ["--render", fixture, png, 256, 256], timeout=60)
        data = png.read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", data[16:24]) == (256, 256)
        renders[name] = "ok"
        stats["render_ms"][name] = round(ms, 2)
        if variant == "two":
            (checks / "blender-texture-test.glb").write_bytes(fixture.read_bytes())
        print("Native DirectX PNG:", name, round(ms), "ms", flush=True)
    stats["renders"] = renders
    (checks / "blender-checks.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8")
    print("Blender material binding and round-trip checks passed.", flush=True)


if __name__ == "__main__":
    main()
