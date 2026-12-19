"""A miss returns the packed program of the same HLSL family, through pack() and shader_service.

Program 0 is a different body. Identity hits keep their own bytecode. Two missing
variants that differ only by scene-axis lines share one program. An unknown body
returns no buffer and writes a request.
"""
from pathlib import Path
import hashlib
import re
import shutil
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_shaderlib import append_translated, family_key, fnv64, normalize_family_source, pack
from build_x86_incremental import compiler_environment


CALC_A = (
    b"float4 calcColor(float2 uv) : COLOR {\n"
    b"    return tex2D(ColorTex, uv);\n"
    b"}\n"
)
CALC_B = (
    b"float4 calcColor(float2 uv) : COLOR {\n"
    b"    return tex2D(OtherTex, uv) * 2;\n"
    b"}\n"
)
UNKNOWN = (
    b"float4 calcColor(float2 uv) : COLOR {\n"
    b"    return tex2D(ColorTex, uv) + float4(0.2, 0, 0, 0);\n"
    b"}\n"
)
A_LIGHTS = (
    b"float4 calcColor(float2 uv) : COLOR {\n"
    b"    int TotalLights = 3;\n"
    b"    return tex2D(ColorTex, uv);\n"
    b"}\n"
)
A_OTHER = CALC_A + (
    b"float3 LightDirectionOrPosition = float3(0, 1, 0);\n"
    b"float4 LightColor = 1;\n"
    b"float LightingScale = 1;\n"
)
A_CRLF = (
    b"float4 calcColor(float2 uv) : COLOR {\r\n"
    b"    float ShadowTex = 1;\r\n"
    b"    return tex2D(ColorTex, uv);\r\n"
    b"}\r\n"
    b"float4 sampleLightmap0(float2 uv) { return tex2Dprojected(ShadowTex, uv); }\r\n"
    b"float SRGrow = 1;\r\n"
)
B_FOG = CALC_B + b"float4 calcFog(float4 c) { return c; }\nfloat BTextureNormalize = 1;\n"
HDR = CALC_A + b"float hdr_enabled = 1;\n"
ADDED = b"float appended_constant = 1;\n" + CALC_A

SOURCES = {
    "a": CALC_A,
    "a_lights": A_LIGHTS,
    "a_other": A_OTHER,
    "a_crlf": A_CRLF,
    "b": CALC_B,
    "b_fog": B_FOG,
    "hdr": HDR,
    "unknown": UNKNOWN,
    "added": ADDED,
}


def compile_identity(source: bytes, function: str, profile: str, flags: int = 0) -> int:
    """Same bytes shader_service hashes before it looks the variant up."""
    h = fnv64(source)
    h = fnv64(b"\0", h)
    h = fnv64(b"", h)
    h = fnv64(function.encode("utf-8") + b"\0", h)
    h = fnv64(profile.encode("utf-8") + b"\0", h)
    return fnv64(struct.pack("<I", flags), h)


def shader_bytes(tag: int) -> bytes:
    return struct.pack("<IIII", 0xFFFF0300, tag & 0xFFFFFFFF, 0xA11CE5E1, 0x0000FFFF)


PROBE = r"""
#include "void_shaderlib.h"
#include <direct.h>
#include <io.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#define assert(c) do { if (!(c)) { fprintf(stderr, "failed line %d: %s\n", __LINE__, #c); ExitProcess(3); } } while (0)
#define mkdir(path, mode) _mkdir(path)
#define access _access
#define unlink _unlink
#define F_OK 0
#define VLOG(...) ((void)0)
#define pthread_mutex_t SRWLOCK
#define PTHREAD_MUTEX_INITIALIZER SRWLOCK_INIT
#define pthread_mutex_lock AcquireSRWLockExclusive
#define pthread_mutex_unlock ReleaseSRWLockExclusive
static char guest_src[4096];
#undef GPTR
#define GPTR(a) (guest_src + (uint32_t)(a))
#define MEM32(a) 0u
static char profile_dir[1100];
static char packaged_cache_dir[1024];
static char ring_requests[1100];
static int *ring, handed;
static int void_shader_pregenerating;
enum { SERVICE_NONE, SERVICE_WAITING, SERVICE_ANSWERED, SERVICE_LATE };
static const char *void_data_dir(void) { return profile_dir; }
void void_log(const char *format, ...) { (void)format; }
static uint64_t void_monotonic_ns(void) { return 100000000000ull; }
static int shader_wait_seconds(uint64_t now) { (void)now; return 0; }
static int void_d3dx_async_aborted(void) { return 0; }
static int async_here(void) { return 0; }
static void async_handed(uint64_t h) { (void)h; assert(0); }
static int pending_find(uint64_t h) { (void)h; assert(0); return -1; }
static int pending_state(int i, uint64_t now) { (void)i; (void)now; assert(0); return 0; }
static void pending_drop(int i) { (void)i; assert(0); }
static int service_alive(void) { return 0; }
static int service_post(uint64_t h, uint64_t now) { (void)h; (void)now; assert(0); return 0; }
static void service_wake(uint64_t h) { (void)h; assert(0); }
static void *memmem(const void *s, size_t n, const void *v, size_t m) { (void)s; (void)n; (void)v; (void)m; return NULL; }
static void shader_family_result(uint64_t h, uint64_t f, int missing) { (void)h; (void)f; (void)missing; }
static void shader_missing(uint64_t h, int missing) { (void)h; (void)missing; }
static int cache_answer(uint64_t h, uint32_t *out, uint32_t *hr, int binary) {
    (void)h; (void)out; (void)hr; (void)binary; return 0;
}
static uint8_t *captured;
static uint32_t captured_n;
static uint32_t make_buffer(const void *data, uint32_t size) {
    free(captured);
    captured = (uint8_t *)malloc(size ? size : 1u);
    assert(captured);
    captured_n = size;
    if (data && size) memcpy(captured, data, size);
    return 1;
}
static void void_blocking_begin(void) { assert(0); }
static void void_blocking_end(void) { assert(0); }
static void usleep(unsigned n) { (void)n; assert(0); }
#include "production.h"
static uint8_t *load_file(const char *path, uint32_t *n) {
    FILE *f = fopen(path, "rb");
    assert(f);
    assert(fseek(f, 0, SEEK_END) == 0);
    long sz = ftell(f);
    assert(sz > 0 && sz < 100000);
    assert(fseek(f, 0, SEEK_SET) == 0);
    uint8_t *p = (uint8_t *)malloc((size_t)sz + 1u);
    assert(p && fread(p, 1, (size_t)sz, f) == (size_t)sz);
    fclose(f);
    p[sz] = 0;
    *n = (uint32_t)sz;
    return p;
}
static int same_bytes(const uint8_t *a, uint32_t an, const uint8_t *b, uint32_t bn) {
    return a && b && an == bn && !memcmp(a, b, an);
}
static int is_origin(const uint8_t *p, uint32_t n) {
    static const uint8_t origin[8] = { 0x00, 0x03, 0xFF, 0xFF, 0xFF, 0xFF, 0x00, 0x00 };
    return p && n == sizeof origin && !memcmp(p, origin, sizeof origin);
}
static int is_cover(const uint8_t *p, uint32_t n) {
    uint32_t cn = 0;
    const uint8_t *bytes = void_shaderlib_cover_bytecode(1, &cn);
    return bytes && p && n == cn && !memcmp(p, bytes, n);
}
static int compile_buf(const char *profile, const char *function, uint32_t flags,
    const uint8_t *text, uint32_t n, uint8_t **bytes, uint32_t *size, uint32_t *hr_out) {
    assert(n < sizeof guest_src);
    memset(guest_src, 0, sizeof guest_src);
    memcpy(guest_src, text, n);
    uint32_t buffer = 0, hr = 0;
    int answer = shader_service(0, n, 0, 0, function, profile, flags, &buffer, &hr);
    *hr_out = hr;
    *size = answer != 0 ? captured_n : 0u;
    *bytes = NULL;
    if (answer != 0 && captured_n) {
        *bytes = (uint8_t *)malloc(captured_n);
        assert(*bytes);
        memcpy(*bytes, captured, captured_n);
    }
    return answer;
}
static unsigned request_count(void) {
    char pattern[1200];
    snprintf(pattern, sizeof pattern, "%s\\shadercache\\requests\\*.req", profile_dir);
    WIN32_FIND_DATAA found;
    HANDLE handle = FindFirstFileA(pattern, &found);
    if (handle == INVALID_HANDLE_VALUE) return 0;
    unsigned n = 0;
    do ++n; while (FindNextFileA(handle, &found));
    FindClose(handle);
    return n;
}
static void print_key(const char *name, const uint8_t *text, uint32_t n) {
    uint64_t key = void_shader_family_key("ps_3_0", "main", text, n);
    printf("key_%s=%016llx\n", name, (unsigned long long)key);
}
static void print_bc(const char *name, const uint8_t *p, uint32_t n) {
    printf("%s_bc=", name);
    for (uint32_t i = 0; i < n; ++i) printf("%02x", p[i]);
    printf("\n");
}
static int program_a = -1, program_b = -1, program_lights = -1;
static void lookup(const char *name, const uint8_t *text, uint32_t n,
    const uint8_t *want, uint32_t want_n, const uint8_t *other, uint32_t other_n) {
    uint64_t fam = void_shader_family_key("ps_3_0", "main", text, n);
    void_shader_view view;
    int got = void_shaderlib_find_family(0xA11CE5E1ull, fam, 1, &view);
    int spirv = view.spirv && view.spirv_words >= 5 && view.spirv[0] == 0x07230203u;
    printf("%s_lookup=%d\n", name, got);
    printf("%s_kind=%d\n", name, view.kind);
    printf("%s_stage=%d\n", name, view.stage);
    printf("%s_program=%d\n", name, view.program);
    printf("%s_match=%d\n", name, got == 1 && same_bytes(view.bytecode, view.bytecode_len, want, want_n));
    printf("%s_other=%d\n", name, same_bytes(view.bytecode, view.bytecode_len, other, other_n));
    printf("%s_spirv=%d\n", name, spirv);
    printf("%s_origin=%d\n", name, is_origin(view.bytecode, view.bytecode_len));
    printf("%s_cover=%d\n", name, is_cover(view.bytecode, view.bytecode_len));
    printf("%s_translated=%d\n", name, view.translated);
    print_bc(name, view.bytecode, view.bytecode_len);
    if (!strcmp(name, "direct_other")) program_a = view.program;
    if (!strcmp(name, "direct_fog")) program_b = view.program;
    if (!strcmp(name, "direct_lights")) program_lights = view.program;
}
int main(int argc, char **argv) {
    assert(argc == 7);
    snprintf(profile_dir, sizeof profile_dir, "%s", argv[2]);
    assert(_putenv_s("VOID_SHADERLIB", argv[1]) == 0);
    assert(void_shaderlib_open(argv[1]) == 0);
    uint32_t na = 0, nl = 0, no = 0, nc = 0, nb = 0, nf = 0, nh = 0, nu = 0;
    uint32_t nb_bc = 0, na1 = 0, na2 = 0;
    char path[1200];
    snprintf(path, sizeof path, "%s\\a.hlsl", argv[3]);
    uint8_t *a = load_file(path, &na);
    snprintf(path, sizeof path, "%s\\a_lights.hlsl", argv[3]);
    uint8_t *lights = load_file(path, &nl);
    snprintf(path, sizeof path, "%s\\a_other.hlsl", argv[3]);
    uint8_t *other = load_file(path, &no);
    snprintf(path, sizeof path, "%s\\a_crlf.hlsl", argv[3]);
    uint8_t *crlf = load_file(path, &nc);
    snprintf(path, sizeof path, "%s\\b.hlsl", argv[3]);
    uint8_t *b = load_file(path, &nb);
    snprintf(path, sizeof path, "%s\\b_fog.hlsl", argv[3]);
    uint8_t *fog = load_file(path, &nf);
    snprintf(path, sizeof path, "%s\\hdr.hlsl", argv[3]);
    uint8_t *hdr = load_file(path, &nh);
    snprintf(path, sizeof path, "%s\\unknown.hlsl", argv[3]);
    uint8_t *unknown = load_file(path, &nu);
    uint8_t *bc_b = load_file(argv[4], &nb_bc);
    uint8_t *bc_a1 = load_file(argv[5], &na1);
    uint8_t *bc_a2 = load_file(argv[6], &na2);
    print_key("a", a, na);
    print_key("a_lights", lights, nl);
    print_key("a_other", other, no);
    print_key("a_crlf", crlf, nc);
    print_key("b", b, nb);
    print_key("b_fog", fog, nf);
    print_key("hdr", hdr, nh);
    print_key("unknown", unknown, nu);
    lookup("direct_other", other, no, bc_a1, na1, bc_b, nb_bc);
    lookup("direct_lights", lights, nl, bc_a1, na1, bc_a2, na2);
    lookup("direct_fog", fog, nf, bc_b, nb_bc, bc_a1, na1);
    uint32_t added_n = 0;
    snprintf(path, sizeof path, "%s\\added.hlsl", argv[3]);
    uint8_t *added = load_file(path, &added_n);
    lookup("direct_added", added, added_n, bc_a1, na1, bc_b, nb_bc);
    free(added);
    void_shader_view missed;
    uint64_t unknown_family = void_shader_family_key("ps_3_0", "main", unknown, nu);
    int unknown_got = void_shaderlib_find_family(0xA11CE5E1ull, unknown_family, 1, &missed);
    printf("unknown_lookup=%d\n", unknown_got);
    printf("unknown_lookup_len=%u\n", missed.bytecode_len);
    printf("unknown_lookup_kind=%d\n", missed.kind);
    uint8_t *bytes = NULL, *again = NULL;
    uint32_t size = 0, size2 = 0, hr = 0, hr2 = 0;
    int answer = compile_buf("ps_3_0", "main", 0, a, na, &bytes, &size, &hr);
    int repeat = compile_buf("ps_3_0", "main", 0, a, na, &again, &size2, &hr2);
    printf("hit_a_answer=%d\n", answer);
    printf("hit_a_hr=%u\n", hr);
    printf("hit_a_match=%d\n", answer == 1 && same_bytes(bytes, size, bc_a1, na1));
    printf("hit_a_not_b=%d\n", !same_bytes(bytes, size, bc_b, nb_bc));
    printf("hit_a_origin=%d\n", is_origin(bytes, size));
    printf("hit_a_cover=%d\n", is_cover(bytes, size));
    printf("hit_a_repeat=%d\n", repeat == 1 && same_bytes(bytes, size, again, size2));
    free(bytes); free(again); bytes = again = NULL;
    answer = compile_buf("ps_3_0", "main", 0, lights, nl, &bytes, &size, &hr);
    printf("hit_lights_answer=%d\n", answer);
    printf("hit_lights_hr=%u\n", hr);
    printf("hit_lights_match=%d\n", answer == 1 && same_bytes(bytes, size, bc_a2, na2));
    printf("hit_lights_not_a1=%d\n", !same_bytes(bytes, size, bc_a1, na1));
    printf("hit_lights_not_b=%d\n", !same_bytes(bytes, size, bc_b, nb_bc));
    printf("hit_lights_origin=%d\n", is_origin(bytes, size));
    printf("hit_lights_cover=%d\n", is_cover(bytes, size));
    void_shader_view packed;
    void_shaderlib_find_bytecode(bytes, size, &packed);
    printf("hit_lights_packed=%d\n", packed.kind);
    printf("hit_lights_program=%d\n", packed.program);
    print_bc("hit_lights", bytes, size);
    printf("hit_lights_spirv=%d\n", packed.spirv && packed.spirv_words >= 5 && packed.spirv[0] == 0x07230203u);
    free(bytes); bytes = NULL;
    const uint8_t assembly[] = "ps_3_0\nmov oC0, c0\n";
    answer = compile_buf("asm", "@asm", 0, assembly, sizeof assembly - 1, &bytes, &size, &hr);
    assert(answer == 1 && hr == 0 && same_bytes(bytes, size, bc_b, nb_bc));
    free(bytes); bytes = NULL;
    const char expected_error[] = "fixture compile error\n";
    answer = compile_buf("ps_3_0", "main", 0x4000u, a, na, &bytes, &size, &hr);
    assert(answer == -1 && hr == 0x88760b59u && size == sizeof expected_error);
    assert(!memcmp(bytes, expected_error, size));
    free(bytes); bytes = NULL;
    printf("requests_after_hits=%u\n", request_count());
    answer = compile_buf("ps_3_0", "main", 0, unknown, nu, &bytes, &size, &hr);
    printf("unknown_answer=%d\n", answer);
    printf("unknown_bytes=%u\n", size);
    printf("unknown_hr=%u\n", hr);
    char pattern[1200];
    snprintf(pattern, sizeof pattern, "%s\\shadercache\\requests\\*.req", profile_dir);
    WIN32_FIND_DATAA found;
    HANDLE handle = FindFirstFileA(pattern, &found);
    /* A normal run does not record. VOID_SHADER_DEV / pregen / wait opt in. */
    assert(handle == INVALID_HANDLE_VALUE);
    printf("unknown_req=absent\n");
    free(bytes); bytes = NULL;
    answer = compile_buf("ps_3_0", "main", 0, other, no, &bytes, &size, &hr);
    repeat = compile_buf("ps_3_0", "main", 0, other, no, &again, &size2, &hr2);
    printf("miss_other_answer=%d\n", answer);
    printf("miss_other_hr=%u\n", hr);
    printf("miss_other_match=%d\n", answer == 1 && same_bytes(bytes, size, bc_a1, na1));
    printf("miss_other_not_b=%d\n", !same_bytes(bytes, size, bc_b, nb_bc));
    printf("miss_other_origin=%d\n", is_origin(bytes, size));
    printf("miss_other_cover=%d\n", is_cover(bytes, size));
    printf("miss_other_repeat=%d\n", repeat == 1 && same_bytes(bytes, size, again, size2));
    print_bc("miss_other", bytes, size);
    uint8_t saved_other[64];
    uint32_t saved_other_n = size;
    assert(size && size <= sizeof saved_other);
    memcpy(saved_other, bytes, size);
    free(bytes); free(again); bytes = again = NULL;
    answer = compile_buf("ps_3_0", "main", 0, crlf, nc, &bytes, &size, &hr);
    printf("miss_crlf_answer=%d\n", answer);
    printf("miss_crlf_hr=%u\n", hr);
    printf("miss_crlf_match=%d\n", answer == 1 && same_bytes(bytes, size, bc_a1, na1));
    printf("miss_crlf_not_b=%d\n", !same_bytes(bytes, size, bc_b, nb_bc));
    printf("miss_crlf_origin=%d\n", is_origin(bytes, size));
    printf("miss_crlf_cover=%d\n", is_cover(bytes, size));
    free(bytes); bytes = NULL;
    answer = compile_buf("ps_3_0", "main", 0, fog, nf, &bytes, &size, &hr);
    printf("miss_fog_answer=%d\n", answer);
    printf("miss_fog_hr=%u\n", hr);
    printf("miss_fog_match=%d\n", answer == 1 && same_bytes(bytes, size, bc_b, nb_bc));
    printf("miss_fog_not_a1=%d\n", !same_bytes(bytes, size, bc_a1, na1));
    printf("miss_fog_origin=%d\n", is_origin(bytes, size));
    printf("miss_fog_cover=%d\n", is_cover(bytes, size));
    print_bc("miss_fog", bytes, size);
    assert(size && (size != saved_other_n || memcmp(saved_other, bytes, size) != 0));
    assert(program_a >= 0 && program_b >= 0 && program_a != program_b);
    assert(program_lights == program_a);
    printf("family_a_program=%d\n", program_a);
    printf("family_b_program=%d\n", program_b);
    printf("family_lights_program=%d\n", program_lights);
    printf("family_programs_differ=%d\n", program_a != program_b);
    free(bytes); bytes = NULL;
    answer = compile_buf("ps_3_0", "main", 0x8410u, a, na, &bytes, &size, &hr);
    printf("miss_flags_answer=%d\n", answer);
    printf("miss_flags_hr=%u\n", hr);
    printf("miss_flags_match=%d\n", answer == 1 && same_bytes(bytes, size, bc_a1, na1));
    printf("miss_flags_not_b=%d\n", !same_bytes(bytes, size, bc_b, nb_bc));
    free(bytes); bytes = NULL;
    answer = compile_buf("ps_3_0", "main", 0, hdr, nh, &bytes, &size, &hr);
    printf("hdr_answer=%d\n", answer);
    printf("hdr_bytes=%u\n", size);
    free(bytes); bytes = NULL;
    answer = compile_buf("ps_3_0", "other", 0, a, na, &bytes, &size, &hr);
    printf("fn_answer=%d\n", answer);
    printf("fn_bytes=%u\n", size);
    free(bytes); bytes = NULL;
    answer = compile_buf("vs_3_0", "main", 0, a, na, &bytes, &size, &hr);
    printf("vs_answer=%d\n", answer);
    printf("vs_bytes=%u\n", size);
    assert(_putenv_s("VOID_SHADER_DEV", "") == 0);
    assert(_putenv_s("VOID_SHADER_WAIT", "") == 0);
    uint32_t misses_before = void_shaderlib_miss_count();
    assert(!compile_buf("ps_3_0", "main", 713, unknown, nu, &bytes, &size, &hr));
    assert(!compile_buf("ps_3_0", "main", 713, unknown, nu, &bytes, &size, &hr));
    assert(void_shaderlib_miss_count() == misses_before + 1);
    void_shaderlib_close();
    assert(void_shaderlib_open(argv[1]) == 0);
    misses_before = void_shaderlib_miss_count();
    assert(!compile_buf("ps_3_0", "main", 713, unknown, nu, &bytes, &size, &hr));
    assert(void_shaderlib_miss_count() == misses_before + 1);
    printf("translated=%u\n", void_shaderlib_translated());
    return 0;
}
"""


def extract(source: str) -> str:
    fnv = re.search(r"^static uint64_t fnv\(.*?^\}", source, re.M | re.S).group()
    dev_io = re.search(r"^static int shader_dev_io\(.*?^\}", source, re.M | re.S).group()
    valid = re.search(r"^static int cache_bytecode_valid\(.*?^\}", source, re.M | re.S).group()
    misses = source[source.index("#define MISS_SLOTS"):source.index("/* ---- the old compile-service page ----")]
    request = source[source.index("static int write_request"):source.index("static int shader_service")]
    service = re.search(r"^static int shader_service\(.*?^\}", source, re.M | re.S).group()
    assert "void_shaderlib_find_family(h, source_family, profile[0] == 'p', &view)" in service
    assert "void_shader_family_key(profile, function" in service
    assert "void_shaderlib_find_stage(" not in service
    assert "material_same" not in service
    assert "static int void_shaderlib_find_family" not in PROBE
    library = (ROOT / "android/host/void_shaderlib.c").read_text(encoding="utf-8")
    assert "stage_program" not in library
    return fnv + "\n" + dev_io + "\n" + valid + "\n" + misses + "\n" + request + "\n" + service


def build_library(scratch: Path) -> tuple:
    assert normalize_family_source(A_LIGHTS) == CALC_A
    assert normalize_family_source(A_OTHER) == CALC_A
    assert normalize_family_source(A_CRLF) == CALC_A
    assert normalize_family_source(B_FOG) == CALC_B
    assert normalize_family_source(HDR) != CALC_A
    assert normalize_family_source(UNKNOWN) != CALC_A
    family_a = family_key("ps_3_0", "main", CALC_A)
    family_b = family_key("ps_3_0", "main", CALC_B)
    assert family_a == family_key("ps_3_0", "main", A_LIGHTS)
    assert family_a == family_key("ps_3_0", "main", A_OTHER)
    assert family_a == family_key("ps_3_0", "main", A_CRLF)
    assert family_b == family_key("ps_3_0", "main", B_FOG)
    assert family_a != family_b
    assert family_a != family_key("ps_3_0", "main", HDR)
    assert family_a != family_key("ps_3_0", "main", UNKNOWN)
    assert family_a != family_key("ps_3_0", "other", CALC_A)
    assert family_a != family_key("vs_3_0", "main", CALC_A)
    assert compile_identity(CALC_A, "main", "ps_3_0") != compile_identity(A_LIGHTS, "main", "ps_3_0")
    picked = []
    for tag in range(1, 64):
        data = shader_bytes(tag)
        picked.append((hashlib.sha256(data).hexdigest(), data))
    picked.sort()
    (sha_b, bc_b), (sha_a1, bc_a1), (sha_a2, bc_a2) = picked[:3]
    bins_dir = scratch / "bins"
    src_dir = scratch / "src"
    bins_dir.mkdir(parents=True, exist_ok=True)
    src_dir.mkdir(parents=True, exist_ok=True)
    bins = {}
    paths = {}
    for sha, data, name in ((sha_b, bc_b, "b"), (sha_a1, bc_a1, "a1"), (sha_a2, bc_a2, "a2")):
        path = bins_dir / f"{sha}.bin"
        path.write_bytes(data)
        bins[sha] = path
        paths[name] = path
    for name, text in SOURCES.items():
        (src_dir / f"{name}.hlsl").write_bytes(text)
    families = {
        sha_b: [("ps_3_0", "main", CALC_B)],
        sha_a1: [("ps_3_0", "main", CALC_A)],
        sha_a2: [("ps_3_0", "main", A_LIGHTS)],
    }
    idents = [
        (compile_identity(CALC_A, "main", "ps_3_0"), sha_a1),
        (compile_identity(A_LIGHTS, "main", "ps_3_0"), sha_a2),
        (compile_identity(b"ps_3_0\nmov oC0, c0\n", "@asm", "asm"), sha_b),
    ]
    library = scratch / "family.vslb"
    pack(bins, idents, [], library, families)
    error = scratch / "rejected.err"
    error.write_bytes(b"hr=88760b59\nfixture compile error\n")
    error_key = compile_identity(CALC_A, "main", "ps_3_0", 0x4000)
    append_translated(library, (), (), [(error_key, error)])
    family_added = family_key("ps_3_0", "main", ADDED)
    assert family_added not in (family_a, family_b)
    added_families = [(family_added, fnv64(bc_a1), 1), (family_a, fnv64(bc_b), 1)]
    append_translated(library, (), (), (), added_families)
    before_repeat = library.read_bytes()
    append_translated(library, (), (), (), added_families)
    assert library.read_bytes() == before_repeat
    blob = library.read_bytes()
    assert blob[:4] == b"VSLB"
    nfamily, family_off = struct.unpack_from("<II", blob, 48)
    blob_off, blob_len = struct.unpack_from("<II", blob, 40)
    assert nfamily == 3
    assert blob_off + blob_len == len(blob)
    assert family_off + nfamily * 16 <= blob_off
    prog_off = struct.unpack_from("<I", blob, 28)[0]

    def program_bc(index: int) -> bytes:
        off, length = struct.unpack_from("<II", blob, prog_off + index * 80 + 40)
        return blob[off:off + length]

    assert program_bc(0) == bc_b
    assert program_bc(1) == bc_a1
    assert program_bc(2) == bc_a2
    rows = [struct.unpack_from("<QII", blob, family_off + i * 16) for i in range(nfamily)]
    assert rows == sorted(rows, key=lambda row: (row[0], row[2]))
    assert (family_a, 1, 1) in rows
    assert (family_b, 0, 1) in rows
    assert (family_added, 1, 1) in rows
    spirv_off, spirv_len = struct.unpack_from("<II", blob, prog_off + 80 + 16)
    assert spirv_len >= 20 and blob[spirv_off:spirv_off + 4] == b"\x03\x02\x23\x07"
    return library, src_dir, paths["b"], paths["a1"], paths["a2"]


def run_exe(exe: Path, library: Path, profile: Path, src: Path, bc_b: Path, bc_a1: Path, bc_a2: Path) -> str:
    if profile.exists():
        shutil.rmtree(profile)
    profile.mkdir(parents=True)
    ran = subprocess.run(
        [str(exe), str(library), str(profile), str(src), str(bc_b), str(bc_a1), str(bc_a2)],
        cwd=ROOT, capture_output=True, text=True, timeout=180)
    text = ran.stdout + ran.stderr
    if ran.returncode:
        raise RuntimeError(text)
    return text


def check(text: str) -> None:
    values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    assert values["key_a"] == f"{family_key('ps_3_0', 'main', CALC_A):016x}"
    assert values["key_a"] == values["key_a_lights"] == values["key_a_other"] == values["key_a_crlf"]
    assert values["key_b"] == values["key_b_fog"]
    assert values["key_a"] != values["key_b"]
    assert values["key_a"] != values["key_hdr"]
    assert values["key_a"] != values["key_unknown"]
    assert values["key_b"] == f"{family_key('ps_3_0', 'main', CALC_B):016x}"
    assert values["key_hdr"] == f"{family_key('ps_3_0', 'main', HDR):016x}"
    assert values["key_unknown"] == f"{family_key('ps_3_0', 'main', UNKNOWN):016x}"
    for name in ("direct_other", "direct_lights", "direct_fog", "direct_added"):
        assert values[name + "_lookup"] == "1"
        assert values[name + "_kind"] == "0"
        assert values[name + "_stage"] == "1"
        assert values[name + "_match"] == "1"
        assert values[name + "_other"] == "0"
        assert values[name + "_spirv"] == "1"
        assert values[name + "_origin"] == "0"
        assert values[name + "_cover"] == "0"
        assert values[name + "_translated"] == "0"
    assert values["unknown_lookup"] == "0"
    assert values["unknown_lookup_len"] == "0"
    assert values["hit_a_answer"] == "1" and values["hit_a_hr"] == "0"
    assert values["hit_a_match"] == "1" and values["hit_a_not_b"] == "1"
    assert values["hit_a_origin"] == "0" and values["hit_a_cover"] == "0"
    assert values["hit_a_repeat"] == "1"
    assert values["hit_lights_answer"] == "1" and values["hit_lights_hr"] == "0"
    assert values["hit_lights_match"] == "1"
    assert values["hit_lights_not_a1"] == "1" and values["hit_lights_not_b"] == "1"
    assert values["hit_lights_origin"] == "0" and values["hit_lights_cover"] == "0"
    assert values["hit_lights_packed"] == "1" and values["hit_lights_spirv"] == "1"
    assert values["requests_after_hits"] == "0"
    assert values["unknown_answer"] == "0" and values["unknown_bytes"] == "0"
    assert values["unknown_req"] == "absent"
    assert values["miss_other_answer"] == "1" and values["miss_other_hr"] == "0"
    assert values["miss_other_match"] == "1" and values["miss_other_not_b"] == "1"
    assert values["miss_other_origin"] == "0" and values["miss_other_cover"] == "0"
    assert values["miss_other_repeat"] == "1"
    assert values["miss_crlf_answer"] == "1" and values["miss_crlf_hr"] == "0"
    assert values["miss_crlf_match"] == "1" and values["miss_crlf_not_b"] == "1"
    assert values["miss_crlf_origin"] == "0" and values["miss_crlf_cover"] == "0"
    assert values["miss_fog_answer"] == "1" and values["miss_fog_hr"] == "0"
    assert values["miss_fog_match"] == "1" and values["miss_fog_not_a1"] == "1"
    assert values["miss_fog_origin"] == "0" and values["miss_fog_cover"] == "0"
    assert values["direct_other_program"] == "1" and values["family_a_program"] == "1"
    assert values["direct_fog_program"] == "0" and values["family_b_program"] == "0"
    assert values["direct_lights_program"] == values["family_lights_program"] == "1"
    assert values["hit_lights_program"] == "2"
    assert values["hit_lights_program"] != values["family_a_program"]
    assert values["hit_lights_bc"] != values["miss_other_bc"]
    assert values["family_programs_differ"] == "1"
    assert values["direct_other_program"] != values["direct_fog_program"]
    assert values["direct_other_bc"] == values["miss_other_bc"]
    assert values["direct_fog_bc"] == values["miss_fog_bc"]
    assert values["miss_other_bc"] != values["miss_fog_bc"]
    assert hashlib.sha256(bytes.fromhex(values["miss_other_bc"])).digest() != hashlib.sha256(bytes.fromhex(values["miss_fog_bc"])).digest()
    assert values["miss_flags_answer"] == "1" and values["miss_flags_hr"] == "0"
    assert values["miss_flags_match"] == "1" and values["miss_flags_not_b"] == "1"
    assert values["hdr_answer"] == "0" and values["hdr_bytes"] == "0"
    assert values["fn_answer"] == "0" and values["fn_bytes"] == "0"
    assert values["vs_answer"] == "0" and values["vs_bytes"] == "0"
    assert values["translated"] == "0"


def main() -> None:
    source = (ROOT / "android/host/d3dx9.c").read_text(encoding="utf-8")
    scratch = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build/shader-compile-standin"
    scratch.mkdir(parents=True, exist_ok=True)
    library, src, bc_b, bc_a1, bc_a2 = build_library(scratch)
    (scratch / "production.h").write_text(extract(source), encoding="utf-8")
    probe = scratch / "probe.c"
    probe.write_text(PROBE, encoding="utf-8")
    compiler, env, _ = compiler_environment()
    exe = scratch / "probe.exe"
    built = subprocess.run(
        [str(compiler), "/nologo", "/O2", "/std:c11", "/W3", "/D_CRT_SECURE_NO_WARNINGS",
         "/I" + str(scratch), "/I" + str(ROOT / "android/host"),
         str(probe), str(ROOT / "android/host/void_shaderlib.c"),
         "/Fo" + str(scratch) + "\\", "/Fe" + str(exe)],
        cwd=ROOT, env=env, capture_output=True, text=True)
    (scratch / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode:
        raise RuntimeError(built.stdout + built.stderr)
    first = run_exe(exe, library, scratch / "profile-a", src, bc_b, bc_a1, bc_a2)
    second = run_exe(exe, library, scratch / "profile-b", src, bc_b, bc_a1, bc_a2)
    (scratch / "run1.txt").write_text(first, encoding="utf-8")
    (scratch / "run2.txt").write_text(second, encoding="utf-8")
    check(first)
    check(second)
    assert first == second
    def hash_record(text: str) -> str:
        values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
        lines = []
        for name in ("direct_other", "direct_fog", "direct_lights", "miss_other", "miss_fog"):
            digest = hashlib.sha256(bytes.fromhex(values[name + "_bc"])).hexdigest()
            program = values.get(name + "_program", "")
            lines.append(f"{name}_sha256={digest}")
            if program:
                lines.append(f"{name}_program_recorded={program}")
        lines.append(f"family_a_program={values['family_a_program']}")
        lines.append(f"family_b_program={values['family_b_program']}")
        lines.append(f"family_lights_program={values['family_lights_program']}")
        lines.append(f"hit_lights_program={values['hit_lights_program']}")
        lines.append(f"hit_lights_sha256={hashlib.sha256(bytes.fromhex(values['hit_lights_bc'])).hexdigest()}")
        return "\n".join(lines) + "\n"
    recorded = hash_record(first)
    assert hash_record(second) == recorded
    print(first, end="" if first.endswith("\n") else "\n")
    print(recorded, end="")
    print("PASS: family stand-in returns that family's program, identity hits win, unknown body has no buffer")


if __name__ == "__main__":
    main()
