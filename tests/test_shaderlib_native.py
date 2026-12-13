"""Native shader-library token, reflection, compression, dedup, and conversion.

The fixture is a tiny VSLB built in this process. It does not read or write
build/shaderlib/void_shaderlib.bin or void_shaderlib_native.bin.
"""
from pathlib import Path
import hashlib
import struct
import subprocess
import sys
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_x86_incremental import compiler_environment
import shaderlib_native as sn

PROBE = r"""
#include "void_shaderlib.h"
#include "void_shader_image_ref.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int void_d3dx_ctab_view(const uint8_t *code, uint32_t code_size, uint8_t *scratch, uint32_t scratch_cap,
    const uint8_t **data, uint32_t *size);
void void_log(const char *fmt, ...) { (void)fmt; }

static int fail(const char *msg) { printf("FAIL %s\n", msg); return 1; }

static int parse_marker(const char *text, uint64_t *key) {
    const char prefix[] = "// void-shader ";
    size_t n = strlen(prefix);
    if (strncmp(text, prefix, n) != 0) return 0;
    uint64_t value = 0;
    for (size_t i = 0; i < 16; ++i) {
        unsigned char c = (unsigned char)text[n + i];
        if (c >= '0' && c <= '9') value = (value << 4) | (c - '0');
        else if (c >= 'a' && c <= 'f') value = (value << 4) | (c - 'a' + 10);
        else return 0;
    }
    *key = value;
    return 1;
}

static uint32_t rd32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }

int main(int argc, char **argv) {
    if (argc < 4) return 2;
    if (void_shaderlib_open(argv[1]) != 0) return fail("open");
    if (!void_shaderlib_native()) return fail("native");
    uint64_t ident = 0, material = 0, ident_b = 0, family = 0, err_ident = 0;
    if (sscanf(argv[2], "%llx %llx %llx %llx %llx",
            (unsigned long long *)&ident, (unsigned long long *)&material,
            (unsigned long long *)&ident_b, (unsigned long long *)&family,
            (unsigned long long *)&err_ident) != 5) return fail("args");

    void_shader_view view;
    if (!void_shaderlib_find(ident, 0, &view) || view.kind != VOID_SHADER_HIT) return fail("hit");
    if (view.bytecode_len != 32 || !void_shader_token_ok(view.bytecode, view.bytecode_len)) return fail("token");
    uint64_t got_mat = 0; uint32_t got_prog = 0; int got_stage = -1;
    if (!void_shader_token_read(view.bytecode, 32, &got_mat, &got_prog, &got_stage)) return fail("read");
    if (got_mat != material || got_prog != 0 || got_stage != 0) return fail("token fields");
    if (view.material != material || view.program != 0 || view.stage != 0) return fail("view");
    if (!view.glsl || strcmp(view.glsl, argv[3]) != 0) return fail("glsl");
    if (!view.spirv || view.spirv_words < 5 || view.spirv[0] != 0x07230203u || view.spirv[1] != 0x00010000u)
        return fail("spirv");
    if (view.reflect.uniform_count != 1 || view.reflect.uniforms[0].index != 3 || view.reflect.uniforms[0].constant != 7)
        return fail("reflect");
    const uint32_t *spirv_a = view.spirv;

    uint8_t scratch[64];
    const uint8_t *ctab = NULL; uint32_t ctab_n = 0;
    if (!void_d3dx_ctab_view(view.bytecode, view.bytecode_len, scratch, sizeof scratch, &ctab, &ctab_n))
        return fail("ctab");
    if (ctab_n != 8 || memcmp(ctab, "\x11\x22\x33\x44\x55\x66\x77\x88", 8) != 0) return fail("ctab bytes");

    char marker[80];
    snprintf(marker, sizeof marker, "// void-shader %016llx\n", (unsigned long long)material);
    uint64_t parsed = 0;
    if (!parse_marker(marker, &parsed) || parsed != material) return fail("marker");
    void_shader_view assembled;
    void_shaderlib_find(0, parsed, &assembled);
    if (assembled.material != parsed || !void_shader_token_ok(assembled.bytecode, assembled.bytecode_len))
        return fail("assemble");
    void_shader_view by_token;
    if (!void_shaderlib_find_bytecode(view.bytecode, view.bytecode_len, &by_token)) return fail("by token");
    if (by_token.kind != VOID_SHADER_HIT || by_token.program != view.program || by_token.spirv != spirv_a)
        return fail("lookup");

    void_shader_view other;
    if (!void_shaderlib_find(ident_b, 0, &other) || other.kind != VOID_SHADER_HIT) return fail("other");
    if (other.spirv != spirv_a) return fail("dedup");
    if (other.stage != 1 || other.program != 1) return fail("other fields");
    const uint8_t *empty = NULL; uint32_t empty_n = 0;
    if (!void_d3dx_ctab_view(other.bytecode, other.bytecode_len, scratch, sizeof scratch, &empty, &empty_n))
        return fail("empty ctab");
    if (empty != scratch || empty_n != 48 || rd32(empty + 8) != 0xFFFF0300u) return fail("ps default");
    if (strcmp((const char *)empty + rd32(empty + 24), "ps_3_0") != 0) return fail("ps target");

    void_shader_view fam;
    if (!void_shaderlib_find_family(0xF00Dull, family, 0, &fam)) return fail("family");
    if (fam.kind != VOID_SHADER_STANDIN || fam.program != 0 || fam.spirv != spirv_a) return fail("family program");

    void_shader_view err;
    if (!void_shaderlib_find(err_ident, 0, &err) || err.kind != VOID_SHADER_ERROR) return fail("error");
    if (!err.error || !strstr(err.error, "boom")) return fail("error text");

    void_shader_view miss;
    void_shaderlib_find_stage(0x1111222233334444ull, 0, &miss);
    if (miss.bytecode_len != 8 || miss.bytecode[0] != 0 || miss.bytecode[1] != 3) return fail("stage miss");

    uint8_t ref[20];
    memset(ref, 0, sizeof ref);
    void_shader_image_ref_write(ref, 0, material);
    void_shader_view via_image;
    if (!void_shaderlib_find_bytecode(ref, sizeof ref, &via_image)) return fail("image ref");
    if (via_image.kind != VOID_SHADER_HIT || via_image.program != 0 || via_image.material != material)
        return fail("image hit");
    if (!void_d3dx_ctab_view(ref, sizeof ref, scratch, sizeof scratch, &ctab, &ctab_n))
        return fail("image ctab");
    if (ctab_n != 8 || memcmp(ctab, "\x11\x22\x33\x44\x55\x66\x77\x88", 8) != 0) return fail("image ctab bytes");
    {
        uint8_t miss_ref[20];
        void_shader_view via_find, wrong_view;
        memset(miss_ref, 0, sizeof miss_ref);
        void_shader_image_ref_write(miss_ref, 1, 0xdeadull);
        if (!void_d3dx_ctab_view(miss_ref, sizeof miss_ref, scratch, sizeof scratch, &ctab, &ctab_n))
            return fail("image miss ctab");
        if (ctab != scratch || ctab_n != 48 || rd32(ctab + 8) != 0xFFFF0300u) return fail("image miss table");
        void_shaderlib_find(0, material, &via_find);
        if (via_find.kind != VOID_SHADER_STANDIN || via_find.material != material || via_find.program != 0)
            return fail("find material is stand-in");
        memset(miss_ref, 0, sizeof miss_ref);
        void_shader_image_ref_write(miss_ref, 1, material);
        void_shaderlib_find_bytecode(miss_ref, sizeof miss_ref, &wrong_view);
        if (wrong_view.kind == VOID_SHADER_HIT && wrong_view.material == material && wrong_view.stage == 0)
            return fail("image stage");
    }

    void_shaderlib_close();
    if (void_shaderlib_open(argv[4]) != 0) return fail("corrupt open");
    void_shader_view bad;
    void_shaderlib_find(ident, 0, &bad);
    if (bad.kind == VOID_SHADER_HIT) return fail("corrupt hit");
    if (bad.glsl && strstr(bad.glsl, "native-fixture")) return fail("corrupt glsl");

    void_shaderlib_close();
    void_shaderlib_reset_decode_allocs();
    if (void_shaderlib_open(argv[5]) != 0) return fail("bounds open");
    void_shaderlib_find(ident, 0, &bad);
    if (bad.kind == VOID_SHADER_HIT) return fail("bounds hit");
    if (void_shaderlib_decode_allocs() != 0) return fail("bounds allocated");
    void_shaderlib_close();
    if (argc < 9) return fail("args files");
    if (void_shaderlib_open(argv[6]) == 0) return fail("wrapped counts opened");
    if (void_shaderlib_open_span(argv[1], 0xfffffffffffffff0ull, 64) == 0) return fail("span overflow opened");
    if (void_shaderlib_open_span(argv[1], 8, 0xffffffffffffffffull) == 0) return fail("span length opened");
    if (void_shaderlib_open(argv[7]) != 0) return fail("evict open");
    {
        const uint32_t *first = NULL, *again = NULL;
        uint32_t words = 0, again_words = 0, lo = 0, hi = 0, lo2 = 0, hi2 = 0;
        uint32_t gen = void_shaderlib_generation();
        uint32_t copy[256];
        if (!void_shaderlib_spirv(0, &first, &words) || !first || words < 5 || words > 256) return fail("evict first");
        memcpy(copy, first, words * 4u);
        void_shader_module_key(gen, 0, NULL, &lo, &hi);
        for (uint32_t mod = 1; mod < 50; ++mod) {
            const uint32_t *code = NULL;
            uint32_t n = 0;
            if (!void_shaderlib_spirv(mod, &code, &n) || !code || code[0] != 0x07230203u) return fail("evict churn");
        }
        if (!void_shaderlib_spirv(0, &again, &again_words)) return fail("evict again");
        if (again_words != words || memcmp(again, copy, words * 4u) != 0) return fail("evict bytes");
        void_shader_module_key(gen, 0, NULL, &lo2, &hi2);
        if (lo != lo2 || hi != hi2 || (hi & 0x80000000u) == 0) return fail("evict key");
        {
            const uint32_t *other = NULL;
            uint32_t other_words = 0;
            if (!void_shaderlib_spirv(49, &other, &other_words) || !other) return fail("evict other");
            if (other_words == words && memcmp(other, copy, words * 4u) == 0) return fail("evict alias");
        }
    }
    void_shaderlib_close();
    if (void_shaderlib_open(argv[8]) != 0) return fail("ctab open");
    {
        void_shader_view vs, ps;
        const uint8_t *table = NULL;
        uint32_t n = 0;
        if (!void_shaderlib_find(0x1111ull, 0, &vs) || vs.kind != VOID_SHADER_HIT) return fail("ctab vs");
        if (!void_d3dx_ctab_view(vs.bytecode, vs.bytecode_len, scratch, sizeof scratch, &table, &n) || n < 12)
            return fail("ctab vs view");
        if (rd32(table + 8) != 0xFFFE0200u) return fail("vs_2_0");
        if (!void_shaderlib_find(0x2222ull, 0, &ps) || ps.kind != VOID_SHADER_HIT) return fail("ctab ps");
        if (!void_d3dx_ctab_view(ps.bytecode, ps.bytecode_len, scratch, sizeof scratch, &table, &n) || n < 12)
            return fail("ctab ps view");
        if (rd32(table + 8) != 0xFFFF0104u) return fail("ps_1_4");
    }
    printf("PASS native token reflect assemble dedup\n");
    return 0;
}
"""


def fnv64(data: bytes) -> int:
    return sn.fnv64(data)


def sm_with_ctab(payload: bytes, pixel: bool) -> bytes:
    if len(payload) % 4:
        raise SystemExit("ctab payload")
    dwords = 1 + len(payload) // 4
    version = 0xFFFF0300 if pixel else 0xFFFE0300
    comment = (dwords << 16) | 0xFFFE
    return struct.pack("<III", version, comment, 0x42415443) + payload + struct.pack("<I", 0x0000FFFF)


def compile_spirv(ndk_opt: Path) -> bytes:
    glslc = ndk_opt.with_name("glslc.exe")
    val = ndk_opt.with_name("spirv-val.exe")
    with tempfile.TemporaryDirectory() as temp:
        src = Path(temp) / "s.vert"
        spv = Path(temp) / "s.spv"
        src.write_text("#version 450\nvoid main() { gl_Position = vec4(0.0, 0.0, 0.0, 1.0); }\n", encoding="utf-8")
        subprocess.run([str(glslc), "--target-env=vulkan1.0", "-o", str(spv), str(src)], check=True)
        subprocess.run([str(val), "--target-env", "vulkan1.0", str(spv)], check=True)
        return spv.read_bytes()


def build_vslb(path: Path, spirv: bytes, glsl_a: bytes, glsl_b: bytes, code_a: bytes, code_b: bytes, reflect: bytes) -> None:
    ident = [(0x1111, 0, 0), (0x2222, 1, 0), (0x3333, 0, 1)]
    family = [(0xABC, 0, 0)]
    err = b"boom\0"
    nident, nprog, nerr, nfamily = len(ident), 2, 1, len(family)
    ident_off = 64
    prog_off = ident_off + nident * 16
    bc_off = prog_off + nprog * 80
    err_off = bc_off + nprog * 16
    family_off = err_off + nerr * 16
    blob_off = (family_off + nfamily * 16 + 3) & ~3
    blob = bytearray()

    def place(raw: bytes, align: int = 1) -> tuple[int, int]:
        while (blob_off + len(blob)) % align:
            blob.append(0)
        at = blob_off + len(blob)
        blob.extend(raw)
        return at, len(raw)

    glsl_a_at = place(glsl_a)
    glsl_b_at = place(glsl_b)
    spirv_at = place(spirv, 4)
    reflect_at = place(reflect)
    code_a_at = place(code_a)
    code_b_at = place(code_b)
    err_at = place(err)
    programs = []
    for stage, glsl_at, code_at, refl in (
        (0, glsl_a_at, code_a_at, reflect_at),
        (1, glsl_b_at, code_b_at, (0, 0)),
    ):
        code = code_a if stage == 0 else code_b
        programs.append((fnv64(code), glsl_at, spirv_at, refl, code_at, stage))
    out = bytearray(blob_off + len(blob))
    out[0:4] = b"VSLB"
    struct.pack_into("<IIIIIIII", out, 4, 1, nident, nprog, nprog, nerr, ident_off, prog_off, bc_off)
    struct.pack_into("<II", out, 36, err_off, 0)
    struct.pack_into("<II", out, 40, blob_off, len(blob))
    struct.pack_into("<II", out, 48, nfamily, family_off)
    for i, (key, program, flags) in enumerate(ident):
        struct.pack_into("<QII", out, ident_off + i * 16, key, program, flags)
    bc_rows = []
    for i, (material, glsl_at, spirv_at, refl, code_at, stage) in enumerate(programs):
        base = prog_off + i * 80
        struct.pack_into("<Q", out, base, material)
        struct.pack_into("<10I", out, base + 8,
                          glsl_at[0], glsl_at[1], spirv_at[0], spirv_at[1],
                          refl[0], refl[1], 0, 0, code_at[0], code_at[1])
        struct.pack_into("<4f", out, base + 48, 0.0, 0.0, 0.0, 1.0)
        struct.pack_into("<II", out, base + 64, stage, 0)
        bc_rows.append((material, i, code_at[1]))
    bc_rows.sort()
    for i, (key, program, size) in enumerate(bc_rows):
        struct.pack_into("<QII", out, bc_off + i * 16, key, program, size)
    struct.pack_into("<IIII", out, err_off, err_at[0], err_at[1], 0x80004005, 0)
    for i, (key, program, stage) in enumerate(family):
        struct.pack_into("<QII", out, family_off + i * 16, key, program, stage)
    out[blob_off:] = blob
    path.write_bytes(out)


def patch_program_glsl(native: bytes, program: int, mutate) -> bytes:
    prog_off = struct.unpack_from("<I", native, 28)[0]
    mod_off = struct.unpack_from("<I", native, 60)[0]
    base = prog_off + program * 64
    index = struct.unpack_from("<I", native, base + 8)[0]
    at, stored, raw, kind = struct.unpack_from("<IIII", native, mod_off + index * 16)
    if kind != 1:
        raise SystemExit("program glsl module")
    out = bytearray(native)
    mutate(out, at, stored, raw, mod_off + index * 16)
    return bytes(out)


def check_python(native: Path, code_a: bytes) -> None:
    data = native.read_bytes()
    if data[:4] != b"VSLN" or struct.unpack_from("<I", data, 4)[0] != 2:
        raise SystemExit("native magic")
    if b"DXBC" in data or code_a in data:
        raise SystemExit("bytecode survived conversion")
    nident, nprog, nmat, nerr = struct.unpack_from("<IIII", data, 8)
    if (nident, nprog, nerr) != (3, 2, 1) or struct.unpack_from("<I", data, 48)[0] != 1:
        raise SystemExit(f"counts {nident} {nprog} {nerr}")
    prog_off = struct.unpack_from("<I", data, 28)[0]
    spirv_indexes = []
    glsl_indexes = []
    for i in range(nprog):
        base = prog_off + i * 64
        glsl_i, spirv_i = struct.unpack_from("<II", data, base + 8)
        glsl_indexes.append(glsl_i)
        spirv_indexes.append(spirv_i)
        mod_off = struct.unpack_from("<I", data, 60)[0]
        at, stored, raw, kind = struct.unpack_from("<IIII", data, mod_off + spirv_i * 16)
        blob = data[at:at + stored]
        if stored != raw:
            blob = zlib.decompress(blob)
        if kind != 2 or len(blob) != raw or blob[:4] != b"\x03\x02\x23\x07" or struct.unpack_from("<I", blob, 4)[0] != 0x00010000:
            raise SystemExit("spirv version")
    if spirv_indexes[0] != spirv_indexes[1] or glsl_indexes[0] == glsl_indexes[1]:
        raise SystemExit("dedup indexes")
    # Sorted identity keys and the original program indexes.
    ident_off = struct.unpack_from("<I", data, 24)[0]
    rows = [struct.unpack_from("<QII", data, ident_off + i * 16) for i in range(3)]
    if rows != [(0x1111, 0, 0), (0x2222, 1, 0), (0x3333, 0, 1)]:
        raise SystemExit(f"identities {rows}")


def check_bounds() -> None:
    try:
        sn._bounds(b"xxxxxx", 0)
        raise SystemExit("raw 0 accepted")
    except RuntimeError:
        pass
    try:
        sn._bounds(b"x" * 80, 10)
        raise SystemExit("stored over raw+64 accepted")
    except RuntimeError:
        pass
    try:
        sn._bounds(b"x" * 5, 10)
        raise SystemExit("short zlib accepted")
    except RuntimeError:
        pass
    try:
        sn.compress_glsl(b"void main()\n")
        raise SystemExit("missing NUL accepted")
    except RuntimeError:
        pass
    raw = b"void main() { gl_Position = vec4(0.0); }\n\0"
    stored = sn.compress_glsl(raw)
    if zlib.decompress(stored) != raw:
        raise SystemExit("zlib roundtrip")
    broken = bytearray(stored)
    broken[min(10, len(broken) - 1)] ^= 0x5A
    try:
        if zlib.decompress(bytes(broken)) == raw:
            raise SystemExit("corruption still decoded")
    except zlib.error:
        pass


def main() -> None:
    check_bounds()
    opt, _val = sn.ndk_tools()
    spirv = compile_spirv(opt)
    glsl_a = b"#version 310 es\nvoid main() { gl_Position = vec4(0.0); } /* native-fixture */\n\0"
    glsl_b = b"#version 310 es\nprecision highp float;\nlayout(location=0) out vec4 o;\nvoid main(){o=vec4(1.0);} /* native-fixture-b */\n\0"
    payload = b"\x11\x22\x33\x44\x55\x66\x77\x88"
    code_a = sm_with_ctab(payload, False)
    code_b = struct.pack("<II", 0xFFFF0300, 0x0000FFFF)
    reflect = struct.pack("<HHH", 1, 0, 0) + struct.pack("<iiii", 0, 3, 1, 7)
    out = ROOT / "build" / "shaderlib-native-test"
    out.mkdir(parents=True, exist_ok=True)
    vslb = out / "tiny.vslb"
    native = out / "tiny.vsln"
    build_vslb(vslb, spirv, glsl_a, glsl_b, code_a, code_b, reflect)
    sn.convert(vslb, native, workers=1, embed_ff=False)
    check_python(native, code_a)
    old_sha = hashlib.sha256(vslb.read_bytes()).hexdigest()

    def flip(buf, at, stored, raw, rec):
        del raw, rec
        if stored < 12:
            raise SystemExit("stored")
        buf[at + 10] ^= 0x5A

    def inflate_raw(buf, at, stored, raw, rec):
        del at, stored, raw
        struct.pack_into("<I", buf, rec + 8, (1 << 20) + 1)

    (out / "corrupt.vsln").write_bytes(patch_program_glsl(native.read_bytes(), 0, flip))
    (out / "bounds.vsln").write_bytes(patch_program_glsl(native.read_bytes(), 0, inflate_raw))

    copied = out / "append.vsln"
    copied.write_bytes(native.read_bytes())
    extra_code = sm_with_ctab(b"\xAB\xCD\xEF\x01", False)
    extra_key = fnv64(extra_code)
    extra_glsl = "#version 310 es\nprecision highp float;\nlayout(location=0) out vec4 o;\nvoid main(){o=vec4(0.2);}\n"
    sn.append_native(
        copied,
        [(extra_key, extra_code, extra_glsl, reflect, b"", (0.0, 0.0, 0.0, 1.0), 1)],
        [(0x4444, extra_key)],
    )
    appended = copied.read_bytes()
    if appended[:4] != b"VSLN" or extra_code in appended or b"DXBC" in appended:
        raise SystemExit("append stored bytecode")
    nident = struct.unpack_from("<I", appended, 8)[0]
    nprog = struct.unpack_from("<I", appended, 12)[0]
    if nident != 4 or nprog != 3:
        raise SystemExit(f"append counts {nident} {nprog}")
    ident_off = struct.unpack_from("<I", appended, 24)[0]
    rows = [struct.unpack_from("<QII", appended, ident_off + i * 16) for i in range(4)]
    if (0x1111, 0, 0) not in rows or (0x4444, 2, 0) not in rows:
        raise SystemExit(f"append identities {rows}")

    source = out / "probe.c"
    source.write_text(PROBE, encoding="utf-8")
    compiler, env, _ = compiler_environment()
    exe = out / "probe.exe"
    built = subprocess.run(
        [str(compiler), "/nologo", "/O2", "/std:c11", "/W3", "/I" + str(ROOT / "android/host"),
         str(source), str(ROOT / "android/host/void_shaderlib.c"), str(ROOT / "android/host/d3dx_ctab.c"),
         "/Fo" + str(out) + "\\", "/Fe" + str(exe)],
        cwd=ROOT, env=env, capture_output=True, text=True)
    (out / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode:
        raise SystemExit(built.stdout + built.stderr)
    wrapped = out / "wrap.vsln"
    wrap = bytearray(128)
    wrap[0:4] = b"VSLN"
    struct.pack_into("<I", wrap, 4, 2)
    struct.pack_into("<I", wrap, 8, 0x10000000)   # ident_count * 16 wraps in uint32
    struct.pack_into("<I", wrap, 12, 0x10000000)
    struct.pack_into("<I", wrap, 16, 0x10000000)
    struct.pack_into("<I", wrap, 24, 64)
    wrapped.write_bytes(wrap)

    evict = out / "evict.vsln"
    modules = sn.Modules()
    spirv_ids = [modules.add(sn.KIND_SPIRV, spirv + struct.pack("<I", 0x11110000 + i)) for i in range(50)]
    glsl_i = modules.add(sn.KIND_GLSL, glsl_a)
    if spirv_ids[0] != 0 or len(set(spirv_ids)) != 50:
        raise SystemExit("evict module indexes")
    programs = []
    mat_rows = []
    for i, spirv_i in enumerate(spirv_ids):
        programs.append({
            "material": i + 1, "stage": 1, "flags": 0, "fill": (0.0, 0.0, 0.0, 1.0),
            "glsl": glsl_i, "spirv": spirv_i, "reflect": sn.NONE, "ctab": sn.NONE, "swizzle": sn.NONE,
        })
        mat_rows.append((i + 1, i, 1))
    sn._write_native(evict, [(0x1111, 0, 0)], programs, mat_rows, [], [], [], modules)

    vs_payload = struct.pack("<IIII", 16, 0, 0xFFFE0200, 0)
    ps_payload = struct.pack("<IIII", 16, 0, 0xFFFF0104, 0)
    ctab_vslb = out / "ctab.vslb"
    ctab_native = out / "ctab.vsln"
    build_vslb(ctab_vslb, spirv, glsl_a, glsl_b, sm_with_ctab(vs_payload, False), sm_with_ctab(ps_payload, True), reflect)
    sn.convert(ctab_vslb, ctab_native, workers=1, embed_ff=False)
    ctab_bytes = ctab_native.read_bytes()
    if b"\x00\x02\xfe\xff" in ctab_bytes or b"\x04\x01\xff\xff" in ctab_bytes or b"DXBC" in ctab_bytes:
        raise SystemExit("ctab version dword survived")

    ran = subprocess.run(
        [str(exe), str(native), f"{0x1111:x} {fnv64(code_a):x} {0x2222:x} {0xABC:x} {0x3333:x}",
         glsl_a[:-1].decode("ascii"), str(out / "corrupt.vsln"), str(out / "bounds.vsln"),
         str(wrapped), str(evict), str(ctab_native)],
        cwd=ROOT, capture_output=True, text=True)
    text = ran.stdout + ran.stderr
    print(text, end="")
    if ran.returncode or "PASS" not in text:
        raise SystemExit(text or f"exit {ran.returncode}")
    if hashlib.sha256(vslb.read_bytes()).hexdigest() != old_sha:
        raise SystemExit("fixture VSLB changed")
    canonical = ROOT / "build/shaderlib/void_shaderlib.bin"
    if canonical.is_file() and canonical.stat().st_size != 1053655624:
        raise SystemExit("canonical VSLB size changed")
    print("PASS: native shader library fixture")


if __name__ == "__main__":
    main()
