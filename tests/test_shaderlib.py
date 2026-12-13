"""Every preconverted identity is answered by the shipped library, without translating bytecode."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_x86_incremental import compiler_environment

PROBE = r"""
#include "void_shaderlib.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
void void_log(const char *fmt, ...) { (void)fmt; }
static int hex_key(const char *name, uint64_t *key) {
    size_t n = strlen(name);
    if (n != 20) return 0;
    char *end = NULL;
    *key = _strtoui64(name, &end, 16);
    return end && end - name == 16;
}
static int read_all(const char *path, uint8_t **out, uint32_t *n) {
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return 0; }
    long sz = ftell(f);
    if (sz < 0 || sz > 16 * 1024 * 1024 || fseek(f, 0, SEEK_SET) != 0) { fclose(f); return 0; }
    uint8_t *buf = (uint8_t *)malloc((size_t)sz + 1u);
    if (!buf || fread(buf, 1, (size_t)sz, f) != (size_t)sz) { free(buf); fclose(f); return 0; }
    fclose(f);
    buf[sz] = 0;
    *out = buf;
    *n = (uint32_t)sz;
    return 1;
}
static int field_eq(const char *text, const char *key, char *buf, size_t cap) {
    size_t klen = strlen(key);
    const char *p = text;
    while (*p) {
        if (strncmp(p, key, klen) == 0 && p[klen] == '=') {
            p += klen + 1;
            size_t i = 0;
            while (p[i] && p[i] != '\n' && p[i] != '\r' && i + 1 < cap) {
                buf[i] = p[i];
                ++i;
            }
            buf[i] = 0;
            return 1;
        }
        const char *nl = strchr(p, '\n');
        if (!nl) break;
        p = nl + 1;
    }
    return 0;
}
static int same_bytes(const void *a, uint32_t na, const void *b, uint32_t nb) {
    return a && b && na == nb && na && memcmp(a, b, na) == 0;
}
int main(int argc, char **argv) {
    if (argc < 3) return 2;
    if (void_shaderlib_open(argv[1]) != 0) {
        printf("open=0\n");
        return 1;
    }
    printf("open=1\n");
    char pattern[MAX_PATH];
    snprintf(pattern, sizeof pattern, "%s\\*", argv[2]);
    WIN32_FIND_DATAA found;
    HANDLE handle = FindFirstFileA(pattern, &found);
    if (handle == INVALID_HANDLE_VALUE) return 1;
    unsigned bins = 0, errs = 0, programs = 0, bad = 0;
    do {
        const char *dot = strrchr(found.cFileName, '.');
        if (!dot) continue;
        uint64_t key = 0;
        if (!hex_key(found.cFileName, &key)) continue;
        void_shader_view view;
        void_shaderlib_find(key, 0, &view);
        if (strcmp(dot, ".bin") == 0) {
            ++bins;
            void_shader_view via_stage;
            void_shaderlib_find_stage(key, 0, &via_stage);
            if (via_stage.kind != VOID_SHADER_HIT) ++bad;
            int placeholder = view.glsl && (strstr(view.glsl, "o = void_fill")
                || strstr(view.glsl, "gl_Position = vec4(void_fill")
                || strstr(view.glsl, "void_fill.x - void_fill.x"));
            int glsl = view.glsl && strstr(view.glsl, "void main") && !placeholder;
            int spirv = view.spirv && view.spirv_words >= 5 && view.spirv[0] == 0x07230203u;
            if (view.kind != VOID_SHADER_HIT || !glsl || !spirv || !view.bytecode || !view.bytecode_len) ++bad;
        } else if (strcmp(dot, ".err") == 0) {
            ++errs;
            if (view.kind != VOID_SHADER_ERROR || !view.error || !view.error[0]) ++bad;
        }
    } while (FindNextFileA(handle, &found));
    FindClose(handle);
    unsigned fill_spirv = 0;
    for (uint32_t i = 0; i < void_shaderlib_program_count(); ++i) {
        programs += void_shaderlib_program_ok(i) ? 1u : 0u;
        fill_spirv += void_shaderlib_program_fill_spirv(i) ? 1u : 0u;
    }
    printf("fill_spirv=%u\n", fill_spirv);
    void_shader_view standin;
    void_shaderlib_find(0x1111111111111111ull, void_shaderlib_program_material(0), &standin);
    uint8_t builtin[8] = {0x00, 0x03, 0xFF, 0xFF, 0xFF, 0xFF, 0x00, 0x00};
    void_shader_view representative;
    void_shaderlib_find_bytecode(builtin, 8, &representative);
    printf("bins=%u\nerrs=%u\nbad=%u\n", bins, errs, bad);
    printf("programs=%u\nprogram_count=%u\n", programs, void_shaderlib_program_count());
    printf("translated=%u\n", void_shaderlib_translated());
    printf("standin=%d\n", standin.kind);
    printf("representative=%d\n", representative.kind);
    void_shader_view staged;
    void_shaderlib_find_stage(0x2222222222222222ull, 0, &staged);
    printf("stage0_kind=%d\n", staged.kind);
    printf("stage0_stage=%d\n", staged.stage);
    printf("stage0_origin=%d\n", staged.bytecode && staged.bytecode_len == 8 && !memcmp(staged.bytecode, builtin, 8));
    printf("stage0_len=%u\n", staged.bytecode_len);
    printf("stage0_spirv=%d\n", staged.spirv && staged.spirv_words >= 5 && staged.spirv[0] == 0x07230203u);
    uint32_t cover_bytes = 0;
    const uint8_t *cover_for_stage = void_shaderlib_cover_bytecode(0, &cover_bytes);
    printf("stage0_cover=%d\n", staged.bytecode && cover_bytes && staged.bytecode_len == cover_bytes &&
        !memcmp(staged.bytecode, cover_for_stage, cover_bytes));
    void_shaderlib_find_stage(0x3333333333333333ull, 1, &staged);
    printf("stage1_kind=%d\n", staged.kind);
    printf("stage1_stage=%d\n", staged.stage);
    printf("stage1_origin=%d\n", staged.bytecode && staged.bytecode_len == 8 && !memcmp(staged.bytecode, builtin, 8));
    printf("stage1_len=%u\n", staged.bytecode_len);
    printf("stage1_spirv=%d\n", staged.spirv && staged.spirv_words >= 5 && staged.spirv[0] == 0x07230203u);
    cover_for_stage = void_shaderlib_cover_bytecode(1, &cover_bytes);
    printf("stage1_cover=%d\n", staged.bytecode && cover_bytes && staged.bytecode_len == cover_bytes &&
        !memcmp(staged.bytecode, cover_for_stage, cover_bytes));
    printf("identities=%u\n", void_shaderlib_identity_count());
    uint32_t cover_n = 0;
    const uint8_t *cover_ps = void_shaderlib_cover_bytecode(1, &cover_n);
    const uint8_t *cover_vs = void_shaderlib_cover_bytecode(0, &cover_n);
    void_shader_view cover;
    void_shaderlib_find_bytecode(cover_ps, cover_n, &cover);
    const char *cover_ps_glsl = void_shaderlib_glsl_for(&cover, 1);
    printf("cover_ps_kind=%d\n", cover.kind);
    printf("cover_ps_stage=%d\n", cover.stage);
    printf("cover_ps_spirv=%d\n", cover.spirv && cover.spirv_words >= 5 && cover.spirv[0] == 0x07230203u);
    printf("cover_ps_fill=%d\n", cover_ps_glsl && strstr(cover_ps_glsl, "void_fill") ? 1 : 0);
    void_shaderlib_find_bytecode(cover_vs, cover_n, &cover);
    const char *cover_vs_glsl = void_shaderlib_glsl_for(&cover, 0);
    printf("cover_vs_kind=%d\n", cover.kind);
    printf("cover_vs_stage=%d\n", cover.stage);
    printf("cover_vs_origin=%d\n", cover_vs_glsl && strstr(cover_vs_glsl, "void_fill.x - void_fill.x") ? 1 : 0);
    printf("cover_vs_full=%d\n", cover_vs_glsl && strstr(cover_vs_glsl, "gl_VertexID") ? 1 : 0);
    unsigned static_bins = 0, static_bad = 0;
    if (argc >= 4) {
        FILE *list = fopen(argv[3], "rb");
        if (!list) return 1;
        char line[1600];
        while (fgets(line, sizeof line, list)) {
            char *tab = strchr(line, '\t');
            char *tab2 = tab ? strchr(tab + 1, '\t') : NULL;
            if (!tab || !tab2) continue;
            *tab = 0;
            *tab2 = 0;
            char *path = tab + 1;
            int draw = atoi(tab2 + 1);
            uint64_t key = _strtoui64(line, NULL, 16);
            void_shader_view view;
            void_shaderlib_find(key, 0, &view);
            FILE *bin = fopen(path, "rb");
            ++static_bins;
            if (!bin) { ++static_bad; continue; }
            if (fseek(bin, 0, SEEK_END) != 0) { fclose(bin); ++static_bad; continue; }
            long sz = ftell(bin);
            if (sz < 8 || sz > 0x400000 || fseek(bin, 0, SEEK_SET) != 0) {
                fclose(bin); ++static_bad; continue;
            }
            uint8_t *bytes = (uint8_t *)malloc((size_t)sz);
            if (!bytes || fread(bytes, 1, (size_t)sz, bin) != (size_t)sz) {
                free(bytes); fclose(bin); ++static_bad; continue;
            }
            fclose(bin);
            int same;
            if (void_shaderlib_native()) {
                uint64_t material = 0;
                uint32_t program = 0;
                int stage = 0;
                uint64_t file_key = void_shader_bytecode_key(bytes, (uint32_t)sz);
                same = view.kind == VOID_SHADER_HIT && void_shader_token_ok(view.bytecode, view.bytecode_len)
                    && void_shader_token_read(view.bytecode, view.bytecode_len, &material, &program, &stage)
                    && material == file_key && view.bytecode_len == 32;
            } else {
                same = view.kind == VOID_SHADER_HIT && view.bytecode &&
                    view.bytecode_len == (uint32_t)sz && memcmp(view.bytecode, bytes, (size_t)sz) == 0;
            }
            void_shader_view by_bc;
            void_shaderlib_find_bytecode(bytes, (uint32_t)sz, &by_bc);
            uint32_t ver = 0;
            memcpy(&ver, bytes, 4);
            int pixel = (ver >> 16) == 0xFFFFu;
            const char *use = void_shaderlib_glsl_for(&by_bc, pixel);
            int tan = !use || strstr(use, "o = void_fill") || strstr(use, "gl_Position = vec4(void_fill")
                || strstr(use, "void_fill.x - void_fill.x");
            int bc_hit = by_bc.kind == VOID_SHADER_HIT;
            int fail = draw == 2 ? (!bc_hit || tan) : (!same || !bc_hit || (draw && tan));
            if (fail) {
                ++static_bad;
                if (static_bad <= 12)
                    printf("static_fail %s same=%d bc=%d tan=%d kind=%d draw=%d\n",
                        line, same, bc_hit, tan, view.kind, draw);
            }
            free(bytes);
        }
        fclose(list);
    }
    printf("static_bins=%u\nstatic_bad=%u\n", static_bins, static_bad);
    printf("families=%u\n", void_shaderlib_family_count());
    int family_bad = 1;
    if (argc >= 5 && void_shaderlib_family_count() > 0) {
        char path[MAX_PATH];
        uint8_t *manifest = NULL;
        uint32_t manifest_len = 0;
        snprintf(path, sizeof path, "%s\\manifest.txt", argv[4]);
        char profile[256], function[256], id_a[32], id_b[32], fam_text[32];
        char stage_text[16], prog_a_text[16], prog_b_text[16], distinct_text[8];
        if (read_all(path, &manifest, &manifest_len)
            && field_eq((char *)manifest, "profile", profile, sizeof profile)
            && field_eq((char *)manifest, "function", function, sizeof function)
            && field_eq((char *)manifest, "stage", stage_text, sizeof stage_text)
            && field_eq((char *)manifest, "identity_a", id_a, sizeof id_a)
            && field_eq((char *)manifest, "identity_b", id_b, sizeof id_b)
            && field_eq((char *)manifest, "program_a", prog_a_text, sizeof prog_a_text)
            && field_eq((char *)manifest, "program_b", prog_b_text, sizeof prog_b_text)
            && field_eq((char *)manifest, "family", fam_text, sizeof fam_text)
            && field_eq((char *)manifest, "distinct", distinct_text, sizeof distinct_text)) {
            int stage = atoi(stage_text);
            int distinct = atoi(distinct_text);
            uint32_t program_a = (uint32_t)strtoul(prog_a_text, NULL, 10);
            uint64_t identity_a = _strtoui64(id_a, NULL, 16);
            uint64_t identity_b = _strtoui64(id_b, NULL, 16);
            uint64_t expect = _strtoui64(fam_text, NULL, 16);
            uint8_t *src_a = NULL, *src_b = NULL;
            uint32_t na = 0, nb = 0;
            snprintf(path, sizeof path, "%s\\a.hlsl", argv[4]);
            int loaded = read_all(path, &src_a, &na);
            snprintf(path, sizeof path, "%s\\b.hlsl", argv[4]);
            loaded = loaded && read_all(path, &src_b, &nb);
            if (loaded && na && nb && expect) {
                uint64_t key_a = void_shader_family_key(profile, function, src_a, na);
                uint64_t key_b = void_shader_family_key(profile, function, src_b, nb);
                const char *extra = "float voidScene = TotalLights;\n";
                uint32_t extra_n = (uint32_t)strlen(extra);
                uint8_t *variant = (uint8_t *)malloc(extra_n + na);
                memcpy(variant, extra, extra_n);
                memcpy(variant + extra_n, src_a, na);
                uint64_t key_v = void_shader_family_key(profile, function, variant, extra_n + na);
                const char *unknown_src = "float voidUnknown = 1;\n";
                uint64_t key_u = void_shader_family_key(profile, function, unknown_src, (uint32_t)strlen(unknown_src));
                void_shader_view standin, hit_a, hit_b, variant_view, unknown_view, via_b, zero;
                int standin_answer = void_shaderlib_find_family(0xF11FA11CE5E10001ull, key_a, stage, &standin);
                int hit_answer = void_shaderlib_find_family(identity_a, key_a, stage, &hit_a);
                void_shaderlib_find(identity_a, 0, &hit_a);
                int via_b_answer = void_shaderlib_find_family(identity_b, key_b, stage, &via_b);
                void_shaderlib_find(identity_b, 0, &hit_b);
                int variant_answer = void_shaderlib_find_family(0xF11FA11CE5E10002ull, key_v, stage, &variant_view);
                int unknown_answer = void_shaderlib_find_family(0xF11FA11CE5E10003ull, key_u, stage, &unknown_view);
                uint32_t cover_n = 0;
                const uint8_t *cover = void_shaderlib_cover_bytecode(stage, &cover_n);
                int origin = standin.bytecode && standin.bytecode_len == 8 &&
                    !memcmp(standin.bytecode, builtin, 8);
                int cover_hit = standin.bytecode && cover && cover_n &&
                    standin.bytecode_len == cover_n && !memcmp(standin.bytecode, cover, cover_n);
                int spirv = standin.spirv && standin.spirv_words >= 5 && standin.spirv[0] == 0x07230203u;
                int same = same_bytes(standin.bytecode, standin.bytecode_len, hit_a.bytecode, hit_a.bytecode_len);
                int other = !same_bytes(standin.bytecode, standin.bytecode_len, hit_b.bytecode, hit_b.bytecode_len);
                int variant_same = key_v == key_a && variant_answer == 1 &&
                    same_bytes(variant_view.bytecode, variant_view.bytecode_len, standin.bytecode, standin.bytecode_len);
                int not_program0 = 1;
                if (program_a != 0) {
                    void_shaderlib_find(0xABCDEF0000000001ull, void_shaderlib_program_material(0), &zero);
                    not_program0 = !same_bytes(standin.bytecode, standin.bytecode_len, zero.bytecode, zero.bytecode_len);
                }
                printf("family_key_match=%d\n", key_a == expect);
                printf("family_b_match=%d\n", key_b == expect);
                printf("family_answer=%d\n", standin_answer);
                printf("family_kind=%d\n", standin.kind);
                printf("family_stage=%d\n", standin.stage);
                printf("family_spirv=%d\n", spirv);
                printf("family_origin=%d\n", origin);
                printf("family_cover=%d\n", cover_hit);
                printf("family_translated=%d\n", standin.translated);
                printf("family_len=%u\n", standin.bytecode_len);
                printf("family_same=%d\n", same && hit_answer == 1 && hit_a.kind == VOID_SHADER_HIT);
                printf("family_hit_kind=%d\n", via_b.kind);
                printf("family_hit_same=%d\n", via_b_answer == 1 && via_b.kind == VOID_SHADER_HIT &&
                    same_bytes(via_b.bytecode, via_b.bytecode_len, hit_b.bytecode, hit_b.bytecode_len));
                printf("family_other=%d\n", other && hit_b.kind == VOID_SHADER_HIT);
                printf("family_variant_same=%d\n", variant_same);
                printf("family_unknown=%d\n", unknown_answer);
                printf("family_unknown_len=%u\n", unknown_view.bytecode_len);
                printf("family_distinct=%d\n", distinct);
                printf("family_program=%u\n", program_a);
                printf("family_not_program0=%d\n", not_program0);
                family_bad = !(key_a == expect && key_b == expect && standin_answer == 1 &&
                    standin.kind == VOID_SHADER_STANDIN && standin.stage == stage && spirv &&
                    !origin && !cover_hit && standin.translated == 0 && standin.bytecode_len > 16 &&
                    same && hit_a.kind == VOID_SHADER_HIT && via_b.kind == VOID_SHADER_HIT &&
                    via_b_answer == 1 && variant_same && unknown_answer == 0 &&
                    unknown_view.bytecode_len == 0 && (!distinct || other) && not_program0);
                free(variant);
            }
            free(src_a);
            free(src_b);
        }
        free(manifest);
    }
    return (bad || static_bad || family_bad) ? 1 : 0;
}
"""


# Bytecode the Polish /go 18 run CreateShader'd straight out of RendererD3D.dll.
EMBEDDED_KEYS = (
    "c294f234bcdafae7", "72ff24ebd721eea8", "0f88561757213dc8", "13d621acdc2f2853",
    "9dcd487e4a256370", "6424dc6c2fae32c9", "ed5d4498efe63042", "03e0bfa2410bef9a",
    "804c22df6cd0a41d",
)
# Scene compiles the same run recorded, plus the shader-db blobs that used to miss.
REQUEST_KEYS = (
    "2a232880c5b0daa9", "2dd1d6663878ec1e", "7321910505a4b81f",
    "7d437a83dbd66893", "89e94eb8202e04fd", "a6326d755a35d678",
)
DATABASE_KEYS = (
    "09b12daa79e35e84", "3d3609e0b446461e", "43abb996b487a5ba", "772332f5d479fb1e",
    "79e0b7890acbb5a3", "804c22df6cd0a41d", "bcd9efa01e5c34e1", "e04cec9d1ee0c529",
)


def static_list(path: Path, scratch: Path) -> int:
    import json
    import struct
    sys.path.insert(0, str(ROOT / "tools"))
    from build_shaderlib import embedded_shader_blobs, fnv64, strip_comments
    manifest = json.loads((ROOT / "build/shadercache/all-static.json").read_text(encoding="utf-8"))
    draw_of = {}
    for name, key in manifest.items():
        draw = 0 if name.endswith(".prc") else 1
        draw_of[key] = max(draw_of.get(key, 0), draw)
    lines = []
    for key, draw in draw_of.items():
        bin_path = ROOT / "build/shadercache/results" / f"{key}.bin"
        lines.append(f"{key}\t{bin_path}\t{draw}\n")
    embedded = embedded_shader_blobs()
    embedded_dir = scratch / "embedded"
    embedded_dir.mkdir(parents=True, exist_ok=True)
    found = 0
    for key_text in EMBEDDED_KEYS:
        key = int(key_text, 16)
        blob = embedded.get(key)
        if blob is None or fnv64(blob) != key:
            raise SystemExit(f"renderer DLL is missing embedded shader {key_text}")
        dest = embedded_dir / f"{key_text}.bin"
        dest.write_bytes(blob)
        lines.append(f"{key_text}\t{dest}\t2\n")
        found += 1
    if found < 8:
        raise SystemExit(f"embedded list has {found} shaders")
    for key_text in DATABASE_KEYS:
        bin_path = ROOT / "build/shaderlib/db-bins" / f"{key_text}.bin"
        if not bin_path.is_file():
            raise SystemExit(f"missing shader-db bin {bin_path.name}")
        lines.append(f"{key_text}\t{bin_path}\t2\n")
    startup = (ROOT / "build/shadercache/results" / "fc55f3ab80b9d89a.bin").read_bytes()
    bare = strip_comments(startup)
    if bare is None or f"{fnv64(bare):016x}" != "8e17b35b5c7de53b":
        raise SystemExit("startup bytecode did not strip to 8e17b35b5c7de53b")
    bare_path = scratch / "8e17b35b5c7de53b.bin"
    bare_path.write_bytes(bare)
    lines.append(f"8e17b35b5c7de53b\t{bare_path}\t2\n")
    for key_text in REQUEST_KEYS:
        bin_path = ROOT / "build/shaderlib/req-bins" / f"{key_text}.bin"
        if not bin_path.is_file():
            raise SystemExit(f"missing compiled request {bin_path.name}")
        code = bin_path.read_bytes()
        version = struct.unpack_from("<I", code, 0)[0]
        if version >> 16 not in (0xFFFE, 0xFFFF):
            raise SystemExit(f"{key_text} is not a shader")
        lines.append(f"{key_text}\t{bin_path}\t1\n")
    path.write_text("".join(lines), encoding="utf-8")
    return len(lines)


def run_once(out: Path, library: Path, pregen: Path, listing: Path, proof: Path) -> str:
    out.mkdir(parents=True, exist_ok=True)
    source = out / "probe.c"
    source.write_text(PROBE, encoding="utf-8")
    compiler, env, _ = compiler_environment()
    exe = out / "probe.exe"
    built = subprocess.run(
        [str(compiler), "/nologo", "/O2", "/std:c11", "/W3", "/I" + str(ROOT / "android/host"),
         str(source), str(ROOT / "android/host/void_shaderlib.c"),
         "/Fo" + str(out) + "\\", "/Fe" + str(exe)],
        cwd=ROOT, env=env, capture_output=True, text=True)
    (out / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode:
        raise RuntimeError(built.stdout + built.stderr)
    ran = subprocess.run(
        [str(exe), str(library), str(pregen), str(listing), str(proof)],
        cwd=ROOT, capture_output=True, text=True)
    text = ran.stdout + ran.stderr
    if ran.returncode:
        raise RuntimeError(text)
    return text


def check(text: str) -> None:
    values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    assert values["open"] == "1"
    assert int(values["bins"]) > 100000
    assert int(values["errs"]) > 1000
    assert values["bad"] == "0"
    assert values["programs"] == values["program_count"]
    assert values["fill_spirv"] == "0"
    assert int(values["program_count"]) > 1000
    assert values["translated"] == "0"
    assert values["standin"] == "0"
    assert values["representative"] == "1"
    # find_stage does not read the family table. An unknown identity stays
    # the representative origin.
    assert values["stage0_kind"] == "0"
    assert values["stage0_stage"] == "1"
    assert values["stage0_origin"] == "1"
    assert values["stage0_cover"] == "0"
    assert values["stage0_spirv"] == "1"
    assert values["stage0_len"] == "8"
    assert values["stage1_kind"] == "0"
    assert values["stage1_stage"] == "1"
    assert values["stage1_origin"] == "1"
    assert values["stage1_cover"] == "0"
    assert values["stage1_spirv"] == "1"
    assert values["stage1_len"] == "8"
    assert values["cover_ps_kind"] == "0"
    assert values["cover_ps_stage"] == "1"
    assert values["cover_ps_spirv"] == "1"
    assert values["cover_ps_fill"] == "1"
    assert values["cover_vs_kind"] == "0"
    assert values["cover_vs_stage"] == "0"
    assert values["cover_vs_origin"] == "0"
    assert values["cover_vs_full"] == "1"
    assert int(values["identities"]) >= int(values["bins"]) + int(values["errs"])
    assert int(values["static_bins"]) >= 600
    assert values["static_bad"] == "0"
    assert int(values["families"]) > 0
    assert values["family_key_match"] == "1"
    assert values["family_b_match"] == "1"
    assert values["family_answer"] == "1"
    assert values["family_kind"] == "0"
    assert values["family_spirv"] == "1"
    assert values["family_origin"] == "0"
    assert values["family_cover"] == "0"
    assert values["family_translated"] == "0"
    assert int(values["family_len"]) > 16
    assert values["family_same"] == "1"
    assert values["family_hit_kind"] == "1"
    assert values["family_hit_same"] == "1"
    assert values["family_variant_same"] == "1"
    assert values["family_unknown"] == "0"
    assert values["family_unknown_len"] == "0"
    assert values["family_not_program0"] == "1"
    if values["family_distinct"] == "1":
        assert values["family_other"] == "1"
    assert values["family_stage"] in ("0", "1")


def main() -> None:
    library = ROOT / "build/shaderlib/void_shaderlib_native.bin"
    pregen = ROOT / "build/shadercache/pregen-results"
    if not library.is_file():
        raise SystemExit(f"missing {library}")
    scratch = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build/shaderlib-test"
    scratch.mkdir(parents=True, exist_ok=True)
    listing = scratch / "static-list.txt"
    listed = static_list(listing, scratch)
    if listed < 600:
        raise SystemExit(f"static list has {listed} identities")
    proof = ROOT / "build/shaderlib/family-proof"
    first = run_once(scratch / "a", library, pregen, listing, proof)
    second = run_once(scratch / "b", library, pregen, listing, proof)
    (scratch / "run1.txt").write_text(first, encoding="utf-8")
    (scratch / "run2.txt").write_text(second, encoding="utf-8")
    check(first)
    check(second)
    assert first == second
    print(first, end="")
    print("PASS: shader library")


if __name__ == "__main__":
    main()
