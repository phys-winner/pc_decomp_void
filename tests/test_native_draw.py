"""Headless draw dispatch: Draw* and Present reach only the selected backend."""
from pathlib import Path
import os
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_x86_incremental import compiler_environment

PROBE = r"""
#include "d3d9_draw.h"
#include "d3d9_probe_abi.h"
#include "d3d9_probe_frames.h"
#include "void_draw.h"
#include "void_shaderlib.h"
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static int esp_bad;
static d3d_device device;
static swapchain_t chain;
static int vs_slot, ps_slot;

uint32_t g_esp, g_eax;
uint32_t guest_words[16384];

void void_log(const char *fmt, ...) { (void)fmt; }

void *void_com_host(uint32_t guest)
{
    if (guest == 0x10) return &device;
    if (guest == 0x20) return &chain;
    return NULL;
}

void d3d_ref_set(void **slot, void *object)
{
    if (slot) *slot = object;
}

static void call(void (*fn)(void), uint32_t this_va, uint32_t nargs, const uint32_t *args)
{
    uint32_t before = 0x1000;
    g_esp = before;
    MEM32(g_esp) = 0;
    MEM32(g_esp + 4) = this_va;
    for (uint32_t i = 0; i + 1 < nargs; ++i)
        MEM32(g_esp + 8u + 4u * i) = args ? args[i] : 0;
    fn();
    if (g_eax != 0 || g_esp != before + 4u + 4u * nargs) esp_bad = 1;
}

static void bind(void *vs, void *ps)
{
    device.st.vs = vs;
    device.st.ps = ps;
    device.st.decl = NULL;
}

static int kept(d3d_shader *got, void *expect)
{
    return got == (d3d_shader *)expect;
}

static void draw_entry(const char *backend, const char *name, void (*fn)(void), uint32_t nargs,
    const uint32_t *args)
{
    uint32_t g0 = d3d_gl_draw_total(), v0 = d3d_vk_draw_total();
    call(fn, 0x10, nargs, args);
    printf("%s_%s_gl=%u\n", backend, name, d3d_gl_draw_total() - g0);
    printf("%s_%s_vk=%u\n", backend, name, d3d_vk_draw_total() - v0);
}

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    if (void_shaderlib_open(argv[2]) != 0) {
        printf("lib_open=0\n");
        return 1;
    }
    uint32_t programs = void_shaderlib_program_count();
    uint32_t ok = 0;
    for (uint32_t i = 0; i < programs; ++i)
        ok += void_shaderlib_program_ok(i) ? 1u : 0u;
    printf("lib_open=1\n");
    printf("lib_programs=%u\n", programs);
    printf("lib_ok=%u\n", ok);
    printf("lib_bad=%u\n", programs - ok);
    if (!programs || ok != programs) return 1;
    void_draw_set_cache_dir(argv[1]);
    char error[128];
    if (void_draw_select("dxvk", error, sizeof error) == 0) {
        printf("dxvk_accepted=1\n");
        return 1;
    }
    printf("dxvk_accepted=0\n");
    uint32_t magic[5] = { 0x07230203u, 0, 0, 8, 0 };
    uint32_t bad[5] = { 1u, 0, 0, 8, 0 };
    printf("fallback_null=%d\n", d3d_vk_use_fallback(NULL, 0));
    printf("fallback_short=%d\n", d3d_vk_use_fallback(magic, 4));
    printf("fallback_bad=%d\n", d3d_vk_use_fallback(bad, 5));
    printf("fallback_magic=%d\n", d3d_vk_use_fallback(magic, 5));
    printf("accept0=%d\n", d3d_vk_draw_accepted(0));
    printf("accept3=%d\n", d3d_vk_draw_accepted(3));
    const char *backends[] = { "gles", "vulkan" };
    uint32_t tri[] = { 4, 0, 1 };
    uint32_t indexed[] = { 4, 0, 0, 3, 0, 1 };
    uint32_t up[] = { 4, 1, 0x4000, 12 };
    uint32_t iup[] = { 4, 0, 3, 1, 0x5000, 102, 0x4000, 12 };
    uint32_t zero[] = { 0, 0, 1 };
    uint32_t skip[] = { 4, 0, 0 };
    for (int b = 0; b < 2; ++b) {
        const char *backend = backends[b];
        if (void_draw_select(backend, error, sizeof error) != 0) {
            printf("%s_ok=0\n", backend);
            return 1;
        }
        memset(&device, 0, sizeof device);
        memset(&chain, 0, sizeof chain);
        device.pp[0] = 32;
        device.pp[1] = 24;
        chain.dev = &device;
        uint32_t g0 = d3d_gl_draw_total(), p0 = d3d_gl_present_total(), v0 = d3d_vk_draw_total(), r0 = void_vk_present_calls;
        bind(&vs_slot, &ps_slot);
        draw_entry(backend, "both", dev_DrawPrimitive, 4, tri);
        printf("%s_both_vs=%d\n", backend, kept(d3d_draw_last_vs, &vs_slot));
        printf("%s_both_ps=%d\n", backend, kept(d3d_draw_last_ps, &ps_slot));
        bind(&vs_slot, NULL);
        draw_entry(backend, "vs", dev_DrawIndexedPrimitive, 7, indexed);
        printf("%s_vs_vs=%d\n", backend, kept(d3d_draw_last_vs, &vs_slot));
        printf("%s_vs_ps=%d\n", backend, d3d_draw_last_ps == NULL);
        bind(NULL, &ps_slot);
        device.st.streams[0] = &vs_slot;
        draw_entry(backend, "ps", dev_DrawPrimitiveUP, 5, up);
        printf("%s_ps_vs=%d\n", backend, d3d_draw_last_vs == NULL);
        printf("%s_ps_ps=%d\n", backend, kept(d3d_draw_last_ps, &ps_slot));
        printf("%s_up_cleared=%d\n", backend, device.st.streams[0] == NULL);
        bind(NULL, NULL);
        device.st.streams[0] = &vs_slot;
        device.st.indices = &ps_slot;
        draw_entry(backend, "ff", dev_DrawIndexedPrimitiveUP, 9, iup);
        printf("%s_ff_vs=%d\n", backend, d3d_draw_last_vs == NULL);
        printf("%s_ff_ps=%d\n", backend, d3d_draw_last_ps == NULL);
        printf("%s_iup_cleared=%d\n", backend, device.st.streams[0] == NULL && device.st.indices == NULL);
        d3d_decl decl;
        memset(&decl, 0, sizeof decl);
        decl.count = 1;
        decl.elements[0].usage = 9;
        decl.elements[0].type = 2;
        bind(&vs_slot, &ps_slot);
        device.st.decl = &decl;
        draw_entry(backend, "pos", dev_DrawPrimitive, 4, tri);
        printf("%s_pos_vs=%d\n", backend, d3d_draw_last_vs == NULL);
        printf("%s_pos_ps=%d\n", backend, kept(d3d_draw_last_ps, &ps_slot));
        uint32_t z_g = d3d_gl_draw_total(), z_v = d3d_vk_draw_total();
        bind(NULL, NULL);
        call(dev_DrawPrimitive, 0x10, 4, zero);
        printf("%s_zero_gl=%u\n", backend, d3d_gl_draw_total() - z_g);
        printf("%s_zero_vk=%u\n", backend, d3d_vk_draw_total() - z_v);
        uint32_t s_g = d3d_gl_draw_total(), s_v = d3d_vk_draw_total();
        call(dev_DrawPrimitive, 0x10, 4, skip);
        printf("%s_skip_gl=%u\n", backend, d3d_gl_draw_total() - s_g);
        printf("%s_skip_vk=%u\n", backend, d3d_vk_draw_total() - s_v);
        uint32_t frame = d3d_vk_take_frame_draws();
        printf("%s_frame=%u\n", backend, frame);
        call(dev_Present, 0x10, 5, NULL);
        call(sc_Present, 0x20, 6, NULL);
        printf("%s_gl=%u\n", backend, d3d_gl_draw_total() - g0);
        printf("%s_vk=%u\n", backend, d3d_vk_draw_total() - v0);
        printf("%s_gl_present=%u\n", backend, d3d_gl_present_total() - p0);
        printf("%s_vk_present=%u\n", backend, void_vk_present_calls - r0);
        printf("%s_backend=%s\n", backend, void_draw_backend());
        printf("%s_frame_left=%u\n", backend, d3d_vk_take_frame_draws());
        printf("%s_frame_count=%u\n", backend, device.frame);
        uint8_t pixels[VOID_DRAW_RASTER_W * VOID_DRAW_RASTER_H * 4];
        uint32_t rw = 0, rh = 0;
        int rc = void_draw_copy_raster(pixels, &rw, &rh);
        unsigned covered = 0, rmin = 255, rmax = 0;
        for (unsigned i = 0; rc == 0 && i < rw * rh; ++i) {
            if (pixels[i * 4u + 3u]) ++covered;
            if (pixels[i * 4u] < rmin) rmin = pixels[i * 4u];
            if (pixels[i * 4u] > rmax) rmax = pixels[i * 4u];
        }
        printf("%s_raster=%d\n", backend, rc);
        printf("%s_raster_w=%u\n", backend, rw);
        printf("%s_raster_h=%u\n", backend, rh);
        printf("%s_raster_covered=%u\n", backend, covered);
        printf("%s_fill=%.3f\n", backend, rw && rh ? (double)covered / (double)(rw * rh) : 0.0);
        printf("%s_raster_span=%u\n", backend, rc == 0 ? rmax - rmin : 0u);
        printf("%s_gpu=%d\n", backend, void_draw_raster_is_gpu());
        if (rc == 0) {
            unsigned at = (20u * rw + 10u) * 4u;
            printf("%s_sample=%u,%u,%u,%u\n", backend, pixels[at], pixels[at + 1], pixels[at + 2], pixels[at + 3]);
        }
        if (rc == 0) {
            char path[1200];
            snprintf(path, sizeof path, "%s/%s.ppm", argv[1], backend);
            FILE *img = fopen(path, "wb");
            if (img) {
                fprintf(img, "P6\n%u %u\n255\n", rw, rh);
                for (unsigned i = 0; i < rw * rh; ++i) fwrite(pixels + i * 4u, 1, 3, img);
                fclose(img);
            }
        }
    }
    printf("esp_ok=%d\n", esp_bad ? 0 : 1);
    printf("gles_api=%s\n", d3d_probe_gles_version());
    printf("vulkan_device=%s\n", d3d_probe_vk_device());
    return esp_bad ? 1 : 0;
}
"""


def compile_and_run(out: Path, cache: Path) -> str:
    out.mkdir(parents=True, exist_ok=True)
    source = out / "probe.c"
    source.write_text(PROBE, encoding="utf-8")
    compiler, env, _ = compiler_environment()
    exe = out / "probe.exe"
    host = ROOT / "android/host"
    ndk = Path(os.environ.get("ANDROID_NDK", Path.home() / "AppData/Local/Android/Sdk/ndk/27.2.12479018"))
    include_src = ndk / "toolchains/llvm/prebuilt/windows-x86_64/sysroot/usr/include"
    vulkan_inc = out / "vkinc"
    for folder in ("vulkan", "vk_video"):
        destination = vulkan_inc / folder
        destination.mkdir(parents=True, exist_ok=True)
        for header in (include_src / folder).glob("*.h"):
            shutil.copyfile(header, destination / header.name)
    built = subprocess.run(
        [str(compiler), "/nologo", "/O2", "/std:c11", "/W3",
         "/I" + str(host), "/I" + str(ROOT / "tests"), "/I" + str(vulkan_inc),
         "/DVOID_DRAW_PROBE",
         str(source), str(host / "d3d9_device.c"), str(host / "d3d9_resource.c"),
         str(host / "d3d9_draw.c"),
         str(host / "d3d9_gl.c"), str(host / "d3d9_vk.c"), str(host / "d3d9_probe_frames.c"),
         str(host / "void_draw.c"), str(host / "void_shaderlib.c"),
         "opengl32.lib", "user32.lib", "gdi32.lib",
         "/Fo" + str(out) + "\\", "/Fe" + str(exe)],
        cwd=ROOT, env=env, capture_output=True, text=True)
    (out / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode:
        raise RuntimeError(built.stdout + built.stderr)
    cache.mkdir(parents=True, exist_ok=True)
    library = ROOT / "build/shaderlib/void_shaderlib_native.bin"
    if not library.is_file():
        raise SystemExit(f"missing {library}")
    ran = subprocess.run([str(exe), str(cache), str(library)], cwd=ROOT, capture_output=True, text=True)
    text = ran.stdout + ran.stderr
    if ran.returncode:
        raise RuntimeError(text)
    return text


def check(text: str) -> None:
    values = {}
    for line in text.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value
    assert values["lib_open"] == "1"
    assert values["lib_bad"] == "0"
    assert values["lib_ok"] == values["lib_programs"]
    assert int(values["lib_programs"]) > 50000
    assert values["dxvk_accepted"] == "0"
    assert values["fallback_null"] == "1"
    assert values["fallback_short"] == "1"
    assert values["fallback_bad"] == "1"
    assert values["fallback_magic"] == "0"
    assert values["accept0"] == "0"
    assert values["accept3"] == "1"
    assert values["esp_ok"] == "1"
    for name in ("both", "vs", "ps", "ff", "pos"):
        assert values[f"gles_{name}_gl"] == "1"
        assert values[f"gles_{name}_vk"] == "0"
        assert values[f"vulkan_{name}_gl"] == "0"
        assert values[f"vulkan_{name}_vk"] == "1"
    for backend in ("gles", "vulkan"):
        assert values[f"{backend}_both_vs"] == "1"
        assert values[f"{backend}_both_ps"] == "1"
        assert values[f"{backend}_vs_vs"] == "1"
        assert values[f"{backend}_vs_ps"] == "1"
        assert values[f"{backend}_ps_vs"] == "1"
        assert values[f"{backend}_ps_ps"] == "1"
        assert values[f"{backend}_ff_vs"] == "1"
        assert values[f"{backend}_ff_ps"] == "1"
        assert values[f"{backend}_pos_vs"] == "1"
        assert values[f"{backend}_pos_ps"] == "1"
        assert values[f"{backend}_up_cleared"] == "1"
        assert values[f"{backend}_iup_cleared"] == "1"
        assert values[f"{backend}_skip_gl"] == "0"
        assert values[f"{backend}_skip_vk"] == "0"
        assert values[f"{backend}_frame_count"] == "2"
    assert values["gles_gl"] == "6"
    assert values["gles_vk"] == "0"
    assert values["gles_gl_present"] == "2"
    assert values["gles_vk_present"] == "0"
    assert values["gles_frame"] == "0"
    assert values["gles_zero_gl"] == "1"
    assert values["gles_zero_vk"] == "0"
    assert values["vulkan_gl"] == "0"
    assert values["vulkan_vk"] == "5"
    assert values["vulkan_gl_present"] == "0"
    assert values["vulkan_vk_present"] == "2"
    assert values["vulkan_frame"] == "5"
    assert values["vulkan_zero_gl"] == "0"
    assert values["vulkan_zero_vk"] == "0"
    assert values["vulkan_frame_left"] == "0"
    assert values["gles_frame_left"] == "0"
    assert values["gles_backend"] == "gles"
    assert values["vulkan_backend"] == "vulkan"
    pixels = 96 * 54
    for backend in ("gles", "vulkan"):
        assert values[f"{backend}_raster"] == "0"
        assert values[f"{backend}_raster_w"] == "96"
        assert values[f"{backend}_raster_h"] == "54"
        assert values[f"{backend}_raster_covered"] == str(pixels)
        assert values[f"{backend}_fill"] == "1.000"
        assert int(values[f"{backend}_raster_span"]) > 10
        assert values[f"{backend}_gpu"] == "1"
    assert "OpenGL ES" in values["gles_api"]
    assert values["vulkan_device"] and not values["vulkan_device"].startswith("fail")
    assert values["gles_sample"] == "56,50,28,255"
    assert values["vulkan_sample"] == "44,32,70,255"


def main() -> None:
    scratch = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build/native-draw-test"
    first = compile_and_run(scratch / "a", scratch / "cache-a")
    second = compile_and_run(scratch / "b", scratch / "cache-b")
    (scratch / "run1.txt").write_text(first, encoding="utf-8")
    (scratch / "run2.txt").write_text(second, encoding="utf-8")
    check(first)
    check(second)
    assert first == second
    def image_fill(data: bytes) -> float:
        body = data.split(b"\n255\n", 1)[1]
        count = len(body) // 3
        filled = sum(1 for i in range(count) if body[i * 3] or body[i * 3 + 1] or body[i * 3 + 2])
        return filled / count

    for backend in ("gles", "vulkan"):
        a = (scratch / "cache-a" / f"{backend}.ppm").read_bytes()
        b = (scratch / "cache-b" / f"{backend}.ppm").read_bytes()
        assert a == b and len(a) > 1000
        assert a[0:2] == b"P6"
        assert image_fill(a) == 1.0
        assert image_fill(b) == 1.0

    def rgb(data: bytes, x: int, y: int) -> tuple:
        body = data.split(b"\n255\n", 1)[1]
        i = (y * 96 + x) * 3
        return body[i], body[i + 1], body[i + 2]

    vk = (scratch / "cache-a" / "vulkan.ppm").read_bytes()
    gl = (scratch / "cache-a" / "gles.ppm").read_bytes()
    for x in range(4):
        assert rgb(vk, x, 0)[0] == 255
        assert rgb(gl, x, 0)[0] != 255
        assert rgb((scratch / "cache-b" / "vulkan.ppm").read_bytes(), x, 0)[0] == 255
    assert (scratch / "cache-a" / "gles.ppm").read_bytes() != (scratch / "cache-a" / "vulkan.ppm").read_bytes()
    print(first, end="")
    print("PASS: Draw and Present reach only the selected backend")


if __name__ == "__main__":
    main()
