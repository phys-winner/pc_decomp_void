"""Executable checks for the offline fixed-function GLES text and clear clip.

Compiles the mask and clip helpers, and compiles the prebuilt GLES vertex
text with glslc. The Vulkan shader source stays the unchanged ff.vert.
"""
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_ff_spirv import gles_text
from build_x86_incremental import compiler_environment
import shaderlib_native as sn

SOURCES = ROOT / "android/shaders"
PROBE = r"""
#include "d3d9_ff.h"
#include "d3d9_vk.h"
#include <stdio.h>
int main(void) {
    int changed = 0;
    uint32_t mask;
    int x1, y1, x2, y2;
    if (d3d_ff_vertex_state0(0x1fu, 3u) != (0x1fu | (3u << 8))) return 1;
    if (d3d_ff_vertex_state0(1u, 0u) != 1u) return 1;
    mask = d3d_ff_mask_prebuilt(16u, &changed);
    if (mask != 28u || !changed) return 2;
    mask = d3d_ff_mask_prebuilt(3u | 16u, &changed);
    if (mask != 31u || !changed) return 3;
    mask = d3d_ff_mask_prebuilt(28u, &changed);
    if (mask != 28u || changed) return 4;
    mask = d3d_ff_mask_prebuilt(0x80000000u, &changed);
    if (mask != 0u || !changed) return 5;
    if (!d3d_vk_clip_clear_rect(-10, -4, 100, 90, 0, 0, 64, 48, &x1, &y1, &x2, &y2)) return 6;
    if (x1 != 0 || y1 != 0 || x2 != 64 || y2 != 48) return 7;
    if (d3d_vk_clip_clear_rect(70, 0, 90, 10, 0, 0, 64, 48, &x1, &y1, &x2, &y2)) return 8;
    if (!d3d_vk_clip_clear_rect(10, 10, 20, 20, 0, 0, 64, 48, &x1, &y1, &x2, &y2)) return 9;
    if (x1 != 10 || y1 != 10 || x2 != 20 || y2 != 20) return 10;
    printf("PASS ff mask clip\n");
    return 0;
}
"""


def main() -> None:
    vert = (SOURCES / "ff.vert").read_text(encoding="utf-8")
    frag = (SOURCES / "ff.frag").read_text(encoding="utf-8")
    if "gl_Position.z * 2.0" in vert:
        raise SystemExit("ff.vert was rewritten")
    text = gles_text(vert, stage="vs")
    half = text.find("gl_Position.xy += half_pixel.xy * gl_Position.w;")
    depth = text.find("gl_Position.z = gl_Position.z * 2.0 - gl_Position.w;")
    if half < 0 or depth < half:
        raise SystemExit("depth remap is not after the half-pixel offset")
    if "in_diffuse.bgra" not in text or "256u" not in text or "in_specular.bgra" not in text or "512u" not in text:
        raise SystemExit("GLES BGRA swizzle missing")
    pixel = gles_text(frag, mask=28, stage="ps")
    if "gl_Position.z * 2.0" in pixel or ".bgra" in pixel:
        raise SystemExit("fragment text took a vertex fix")
    opt, val = sn.ndk_tools()
    glslc = opt.with_name("glslc.exe")
    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp)
        vs = temp / "ff.gles.vert"
        ps = temp / "ff.gles.frag"
        vs.write_text(text, encoding="utf-8", newline="\n")
        ps.write_text(pixel, encoding="utf-8", newline="\n")
        for src, stage in ((vs, "vert"), (ps, "frag")):
            out = temp / (stage + ".spv")
            ran = subprocess.run([str(glslc), "--target-env=vulkan1.0", "-std=310es",
                                  "-fshader-stage=" + stage, "-o", str(out), str(src)],
                                 capture_output=True, text=True)
            if ran.returncode:
                raise SystemExit(ran.stderr or ran.stdout or "glslc failed")
            checked = subprocess.run([str(val), "--target-env", "vulkan1.0", str(out)],
                                     capture_output=True, text=True)
            if checked.returncode:
                raise SystemExit(checked.stderr or "spirv-val failed")
    out = ROOT / "build" / "shaderlib-native-test"
    out.mkdir(parents=True, exist_ok=True)
    source = out / "ff_probe.c"
    source.write_text(PROBE, encoding="utf-8")
    compiler, env, _ = compiler_environment()
    exe = out / "ff_probe.exe"
    built = subprocess.run(
        [str(compiler), "/nologo", "/O2", "/std:c11", "/W3", "/I" + str(ROOT / "android/host"),
         str(source), "/Fo" + str(out) + "\\", "/Fe" + str(exe)],
        cwd=ROOT, env=env, capture_output=True, text=True)
    if built.returncode:
        raise SystemExit(built.stdout + built.stderr)
    ran = subprocess.run([str(exe)], cwd=ROOT, capture_output=True, text=True)
    print(ran.stdout, end="")
    if ran.returncode or "PASS" not in ran.stdout:
        raise SystemExit(ran.stderr or f"exit {ran.returncode}")
    print("PASS: offline fixed-function text and clip")


if __name__ == "__main__":
    main()
