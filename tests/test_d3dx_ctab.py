"""A shader with no CTAB still yields a walkable constant-table blob."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_x86_incremental import compiler_environment

PROBE = r"""
#include <stdio.h>
#include <stdint.h>
#include <string.h>

int void_d3dx_ctab_view(const uint8_t *code, uint32_t code_size, uint8_t *scratch, uint32_t scratch_cap,
    const uint8_t **data, uint32_t *size);
void void_shader_token_write(uint8_t out[32], uint64_t material, uint32_t program, int stage);
void void_log(const char *fmt, ...) { (void)fmt; }

static uint32_t rd32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }
static uint16_t rd16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }

static int fail(const char *msg) { printf("FAIL %s\n", msg); return 1; }

int main(void) {
    uint8_t scratch[128];
    const uint8_t *data = NULL;
    uint32_t size = 0;
    const uint8_t ps[8] = {0x00, 0x03, 0xFF, 0xFF, 0xFF, 0xFF, 0x00, 0x00};
    if (!void_d3dx_ctab_view(ps, 8, scratch, sizeof scratch, &data, &size)) return fail("ps");
    if (data != scratch || size != 48) return fail("ps placement");
    if (rd32(data + 8) != 0xFFFF0300u || rd32(data + 12) != 0) return fail("ps header");
    if (strcmp((const char *)data + rd32(data + 4), "void host") != 0) return fail("creator");
    if (strcmp((const char *)data + rd32(data + 24), "ps_3_0") != 0) return fail("ps target");
    if (memchr(data, 'v', size) && strstr((const char *)data, "void_c")) return fail("ps name");

    const uint8_t vs[8] = {0x00, 0x03, 0xFE, 0xFF, 0xFF, 0xFF, 0x00, 0x00};
    data = NULL; size = 0;
    if (!void_d3dx_ctab_view(vs, 8, scratch, sizeof scratch, &data, &size)) return fail("vs");
    if (rd32(data + 8) != 0xFFFE0300u || rd32(data + 12) != 0) return fail("vs regs");
    if (strcmp((const char *)data + rd32(data + 24), "vs_3_0") != 0) return fail("vs target");

    uint8_t kept[24];
    memset(kept, 0, sizeof kept);
    uint32_t ver = 0xFFFF0300u, comment = 0x0003FFFEu, fourcc = 0x42415443u, end = 0x0000FFFFu;
    memcpy(kept, &ver, 4);
    memcpy(kept + 4, &comment, 4);
    memcpy(kept + 8, &fourcc, 4);
    kept[12] = 0xAB; kept[13] = 0xCD; kept[14] = 0xEF; kept[15] = 0x11;
    kept[16] = 0x22;
    memcpy(kept + 20, &end, 4);
    uint8_t before[128];
    memcpy(before, scratch, sizeof scratch);
    data = NULL; size = 0;
    if (!void_d3dx_ctab_view(kept, 24, scratch, sizeof scratch, &data, &size)) return fail("keep");
    if (data != kept + 12 || size != 8 || data[0] != 0xAB || data[4] != 0x22) return fail("payload");
    if (memcmp(scratch, before, sizeof scratch) != 0) return fail("scratch clobber");
    uint32_t kept_size = size;

    uint8_t token[32];
    void_shader_token_write(token, 0x1234ull, 0xffffffffu, 1);
    data = NULL; size = 0;
    if (!void_d3dx_ctab_view(token, 32, scratch, sizeof scratch, &data, &size)) return fail("token");
    if (data != scratch || size != 48 || rd32(data + 8) != 0xFFFF0300u) return fail("token table");
    if (strcmp((const char *)data + rd32(data + 24), "ps_3_0") != 0) return fail("token target");

    if (void_d3dx_ctab_view(NULL, 8, scratch, sizeof scratch, &data, &size)) return fail("null");
    const uint8_t junk[8] = {1, 2, 3, 4, 5, 6, 7, 8};
    if (void_d3dx_ctab_view(junk, 8, scratch, sizeof scratch, &data, &size)) return fail("junk");
    printf("PASS ps_constants=0 vs_constants=0 kept=%u\n", kept_size);
    return 0;
}
"""


def main():
    out = ROOT / "build" / "d3dx-ctab-test"
    out.mkdir(parents=True, exist_ok=True)
    source = out / "probe.c"
    source.write_text(PROBE, encoding="utf-8")
    compiler, env, _ = compiler_environment()
    exe = out / "probe.exe"
    built = subprocess.run(
        [str(compiler), "/nologo", "/O2", "/std:c11", "/W3",
         "/I" + str(ROOT / "android/host"),
         str(source), str(ROOT / "android/host/d3dx_ctab.c"),
         str(ROOT / "android/host/void_shaderlib.c"),
         "/Fo" + str(out) + "\\", "/Fe" + str(exe)],
        cwd=ROOT, env=env, capture_output=True, text=True)
    (out / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode:
        raise SystemExit(built.stdout + built.stderr)
    ran = subprocess.run([str(exe)], cwd=ROOT, capture_output=True, text=True)
    text = ran.stdout + ran.stderr
    print(text, end="")
    if ran.returncode or "PASS" not in text:
        raise SystemExit(text or f"exit {ran.returncode}")


if __name__ == "__main__":
    main()
