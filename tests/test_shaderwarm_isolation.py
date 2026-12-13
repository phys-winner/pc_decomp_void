"""Keep an active collector's mode, misses and requests away from render compiles.

The render path links android/host/void_shaderlib.c. An identity hit returns that
program. Two missing pixel shaders whose HLSL families differ return those two
programs, and neither is the first packed program. A body with no family row
returns no buffer. The 20-byte cover is not a successful compile.
"""
from pathlib import Path
import hashlib
import re
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_shaderlib import family_key, fnv64, pack
from build_x86_incremental import compiler_environment


GUEST = b"float4 main() : COLOR { return 1; }"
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
A_LIGHTS = (
    b"float4 calcColor(float2 uv) : COLOR {\n"
    b"    int TotalLights = 3;\n"
    b"    return tex2D(ColorTex, uv);\n"
    b"}\n"
)
B_FOG = CALC_B + b"float4 calcFog(float4 c) { return c; }\n"
FILLER = b"float4 calcColor(float2 uv) : COLOR {\n    return 0.25;\n}\n"
UNKNOWN = (
    b"float4 calcColor(float2 uv) : COLOR {\n"
    b"    return tex2D(ColorTex, uv) + float4(0.2, 0, 0, 0);\n"
    b"}\n"
)
VS_SRC = b"float4 main() : POSITION { return float4(0, 1, 0, 1); }\n"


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


def build_library(out: Path) -> dict:
    """Program 0 is a filler family. A and B are later pixel programs. The guest identity hits its own program."""
    assert family_key("ps_3_0", "main", A_LIGHTS) == family_key("ps_3_0", "main", CALC_A)
    assert family_key("ps_3_0", "main", B_FOG) == family_key("ps_3_0", "main", CALC_B)
    keys = {
        "a": family_key("ps_3_0", "main", CALC_A),
        "b": family_key("ps_3_0", "main", CALC_B),
        "filler": family_key("ps_3_0", "main", FILLER),
        "guest": family_key("ps_3_0", "main", GUEST),
        "unknown": family_key("ps_3_0", "main", UNKNOWN),
        "vs": family_key("vs_3_0", "main", VS_SRC),
        "vs_as_ps": family_key("ps_3_0", "main", VS_SRC),
    }
    assert len(set(keys.values())) == len(keys)
    guest_id = compile_identity(GUEST, "main", "ps_3_0", 0x8410)
    assert guest_id != 0xA11CE5E1
    assert guest_id != compile_identity(GUEST, "main", "ps_3_0", 0)
    picked = []
    for tag in range(1, 64):
        data = shader_bytes(tag)
        picked.append((hashlib.sha256(data).hexdigest(), data))
    picked.sort()
    roles = ("filler", "b", "a", "guest", "vs")
    chosen = {name: picked[i] for i, name in enumerate(roles)}
    bins_dir = out / "bins"
    src_dir = out / "src"
    bins_dir.mkdir(parents=True, exist_ok=True)
    src_dir.mkdir(parents=True, exist_ok=True)
    bins = {}
    paths = {}
    for name in roles:
        sha, data = chosen[name]
        path = bins_dir / f"{sha}.bin"
        path.write_bytes(data)
        bins[sha] = path
        paths[name] = path
    (bins_dir / f"{chosen['vs'][0]}.meta").write_text("stage=0\nok=1\nswizzle=0\n", encoding="utf-8")
    for name, text in (("a_lights", A_LIGHTS), ("b_fog", B_FOG), ("unknown", UNKNOWN), ("vs", VS_SRC)):
        (src_dir / f"{name}.hlsl").write_bytes(text)
    families = {
        chosen["filler"][0]: [("ps_3_0", "main", FILLER)],
        chosen["b"][0]: [("ps_3_0", "main", CALC_B)],
        chosen["a"][0]: [("ps_3_0", "main", CALC_A)],
        chosen["guest"][0]: [("ps_3_0", "main", GUEST)],
        chosen["vs"][0]: [("vs_3_0", "main", VS_SRC)],
    }
    idents = [(guest_id, chosen["guest"][0])]
    library = out / "family.vslb"
    pack(bins, idents, [], library, families)
    blob = library.read_bytes()
    assert blob[:4] == b"VSLB"
    nfamily, family_off = struct.unpack_from("<II", blob, 48)
    blob_off, blob_len = struct.unpack_from("<II", blob, 40)
    prog_off = struct.unpack_from("<I", blob, 28)[0]
    assert nfamily == 5
    assert blob_off + blob_len == len(blob)

    def program_bc(index: int) -> bytes:
        off, length = struct.unpack_from("<II", blob, prog_off + index * 80 + 40)
        return blob[off:off + length]

    def program_stage(index: int) -> int:
        return struct.unpack_from("<I", blob, prog_off + index * 80 + 64)[0]

    for index, name in enumerate(roles):
        assert program_bc(index) == chosen[name][1]
    assert program_stage(0) == 1 and program_stage(4) == 0
    rows = [struct.unpack_from("<QII", blob, family_off + i * 16) for i in range(nfamily)]
    assert rows == sorted(rows, key=lambda row: (row[0], row[2]))
    assert (keys["filler"], 0, 1) in rows
    assert (keys["b"], 1, 1) in rows
    assert (keys["a"], 2, 1) in rows
    assert (keys["guest"], 3, 1) in rows
    assert (keys["vs"], 4, 0) in rows
    assert (keys["unknown"], 0, 1) not in [(row[0], row[2], 1) for row in rows]
    return {"library": library, "src": src_dir, "bc": paths}


PROBE = r'''
#include "void_shaderlib.h"
#include <windows.h>
#include <direct.h>
#include <io.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define assert(c) do { if (!(c)) { fprintf(stderr, "failed line %d: %s\n", __LINE__, #c); fflush(stderr); ExitProcess(3); } } while (0)
#define _Thread_local __declspec(thread)
#define mkdir(path, mode) _mkdir(path)
#define access _access
#define unlink _unlink
#define F_OK 0
#define VLOG(...) ((void)0)
static const char guest_text[] = "float4 main() : COLOR { return 1; }";
static char guest_src[4096];
#undef GPTR
#define GPTR(a) (guest_src + (uint32_t)(a))
#define MEM32(a) 0u
static char profile_dir[1100];
static char packaged_cache_dir[8];
static char ring_requests[1100];
static int ring_value, *ring = &ring_value, handed;
static unsigned device_compiles, status_updates, pending_calls;
static uint64_t compiled_key, collected_key;
static HANDLE collected, resume;
enum { SERVICE_NONE, SERVICE_WAITING, SERVICE_ANSWERED, SERVICE_LATE };
static const char *void_data_dir(void) { return profile_dir; }
void void_log(const char *format, ...) { (void)format; }
static uint64_t void_monotonic_ns(void) { return 100000000000ull; }
static int shader_wait_seconds(uint64_t now) { (void)now; return 0; }
static int void_d3dx_async_aborted(void) { return 0; }
static int async_here(void) { return 0; }
static void async_handed(uint64_t h) { (void)h; assert(0); }
static int pending_find(uint64_t h) { (void)h; ++pending_calls; return -1; }
static int pending_state(int i, uint64_t now) { (void)i; (void)now; assert(0); return 0; }
static void pending_drop(int i) { (void)i; assert(0); }
static int service_alive(void) { return 1; }
static int service_post(uint64_t h, uint64_t now) { (void)h; (void)now; assert(0); return 0; }
static void service_wake(uint64_t h) { (void)h; assert(0); }
static void *memmem(const void *s, size_t n, const void *v, size_t m) { (void)s; (void)n; (void)v; (void)m; return NULL; }
static int expect_missing;
static void shader_family_result(uint64_t h, uint64_t f, int missing) { (void)h; (void)f; assert(missing == expect_missing); ++status_updates; }
static void shader_missing(uint64_t h, int missing) { (void)h; (void)missing; ++status_updates; }
static int cache_answer(uint64_t h, uint32_t *out, uint32_t *hr, int binary) {
    assert(binary); if (h != compiled_key) return 0; *out = 1; *hr = 0; return 1;
}
static int d3dx_device_fill(uint64_t h, uint32_t src, uint32_t len, uint32_t defines, uint32_t include,
    const char *function, const char *profile, uint32_t flags) {
    (void)src; (void)len; (void)defines; (void)include; (void)flags;
    assert(!strcmp(function, "main") && !strcmp(profile, "ps_3_0"));
    ++device_compiles; compiled_key = h; return 1;
}
static uint8_t made[64];
static uint32_t made_n;
static uint32_t make_buffer(const void *data, uint32_t size) {
    made_n = size < sizeof made ? size : (uint32_t)sizeof made;
    memset(made, 0, sizeof made);
    if (data && made_n) memcpy(made, data, made_n);
    return 1;
}
static void void_blocking_begin(void) { assert(0); }
static void void_blocking_end(void) { assert(0); }
static void usleep(unsigned n) { (void)n; assert(0); }
#include "production.h"
static int compile_stage(const char *profile) {
    memset(guest_src, 0, sizeof guest_src);
    memcpy(guest_src, guest_text, sizeof guest_text - 1);
    uint32_t out = 0, hr = 0;
    int answer = shader_service(0, sizeof guest_text - 1, 0, 0, "main", profile, 0x8410, &out, &hr);
    assert(!answer || (out == 1 && hr == 0));
    return answer;
}
static uint8_t *load_file(const char *path, uint32_t *n) {
    FILE *f = fopen(path, "rb");
    assert(f);
    assert(fseek(f, 0, SEEK_END) == 0);
    long sz = ftell(f);
    assert(sz > 0 && sz < 4096);
    assert(fseek(f, 0, SEEK_SET) == 0);
    uint8_t *p = (uint8_t *)malloc((size_t)sz + 1u);
    assert(p && fread(p, 1, (size_t)sz, f) == (size_t)sz);
    fclose(f);
    p[sz] = 0;
    *n = (uint32_t)sz;
    return p;
}
static int same_bytes(const uint8_t *a, uint32_t an, const uint8_t *b, uint32_t bn) {
    return a && b && an == bn && an && !memcmp(a, b, an);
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
static int compile_from(const char *profile, uint32_t flags, const uint8_t *text, uint32_t n) {
    assert(n < sizeof guest_src);
    memset(guest_src, 0, sizeof guest_src);
    memcpy(guest_src, text, n);
    uint32_t out = 0, hr = 0;
    made_n = 0;
    int answer = shader_service(0, n, 0, 0, "main", profile, flags, &out, &hr);
    assert(!answer || (out == 1 && hr == 0));
    if (!answer) assert(made_n == 0);
    return answer;
}
static unsigned request_count(void) {
    char pattern[1200];
    snprintf(pattern, sizeof pattern, "%s/shadercache/requests/*.req", profile_dir);
    WIN32_FIND_DATAA found;
    HANDLE handle = FindFirstFileA(pattern, &found);
    if (handle == INVALID_HANDLE_VALUE) return 0;
    unsigned n = 0;
    do ++n; while (FindNextFileA(handle, &found));
    FindClose(handle);
    return n;
}
static uint64_t private_request(void) {
    char path[1200]; WIN32_FIND_DATAA fd;
    snprintf(path, sizeof path, "%s/shadercache/pregen-requests/*.req", profile_dir);
    HANDLE find = FindFirstFileA(path, &fd); assert(find != INVALID_HANDLE_VALUE);
    uint64_t h = strtoull(fd.cFileName, NULL, 16); assert(h && !FindNextFileA(find, &fd)); FindClose(find);
    snprintf(path, sizeof path, "%s/shadercache/pregen-requests/%016llx.req", profile_dir, (unsigned long long)h);
    FILE *f = fopen(path, "rb"); char header[256] = {0}; assert(f && fread(header, 1, sizeof header - 1, f)); fclose(f);
    assert(strstr(header, "function=main\nprofile=ps_3_0\n") && strstr(header, guest_text));
    snprintf(path, sizeof path, "%s/shadercache/requests/%016llx.req", profile_dir, (unsigned long long)h);
    assert(access(path, F_OK)); return h;
}
static DWORD WINAPI collect(void *unused) {
    (void)unused; assert(!void_shader_pregenerating); void_shader_pregenerating = 1;
    assert(compile_stage("ps_2_0") == 0 && !device_compiles && !status_updates);
    assert(compile_stage("ps_3_0") == 0 && !device_compiles && !status_updates && !pending_calls);
    collected_key = private_request(); SetEvent(collected);
    assert(WaitForSingleObject(resume, 10000) == WAIT_OBJECT_0 && void_shader_pregenerating == 1);
    unsigned before = status_updates, pending_before = pending_calls;
    assert(compile_stage("ps_3_0") == 0 && status_updates == before && pending_calls == pending_before);
    assert(private_request() == collected_key); void_shader_pregenerating = 0; return 0;
}
static void print_bc(const char *name, const uint8_t *p, uint32_t n) {
    printf("%s_bc=", name);
    for (uint32_t i = 0; i < n; ++i) printf("%02x", p[i]);
    printf("\n");
}
static void lookup_family(const char *profile, int stage, const uint8_t *text, uint32_t n,
    void_shader_view *view) {
    uint64_t fam = void_shader_family_key(profile, "main", text, n);
    void_shaderlib_find_family(0xA11CE5E1ull, fam, stage, view);
}
int main(int argc, char **argv) {
    assert(argc == 9);
    snprintf(profile_dir, sizeof profile_dir, "%s", argv[2]);
    assert(_putenv_s("VOID_SHADERLIB", argv[1]) == 0);
    assert(void_shaderlib_open(argv[1]) == 0);
    assert(void_shaderlib_program_count() == 5);
    assert(void_shaderlib_family_count() == 5);
    uint32_t n_fill = 0, n_b = 0, n_a = 0, n_guest = 0, n_vs_bc = 0;
    uint8_t *bc_fill = load_file(argv[4], &n_fill);
    uint8_t *bc_b = load_file(argv[5], &n_b);
    uint8_t *bc_a = load_file(argv[6], &n_a);
    uint8_t *bc_guest = load_file(argv[7], &n_guest);
    uint8_t *bc_vs = load_file(argv[8], &n_vs_bc);
    assert(n_fill == 16 && n_b == 16 && n_a == 16 && n_guest == 16 && n_vs_bc == 16);
    char path[1200];
    uint32_t n_al = 0, n_bf = 0, n_unk = 0, n_vs = 0;
    snprintf(path, sizeof path, "%s/a_lights.hlsl", argv[3]);
    uint8_t *al = load_file(path, &n_al);
    snprintf(path, sizeof path, "%s/b_fog.hlsl", argv[3]);
    uint8_t *bf = load_file(path, &n_bf);
    snprintf(path, sizeof path, "%s/unknown.hlsl", argv[3]);
    uint8_t *unknown = load_file(path, &n_unk);
    snprintf(path, sizeof path, "%s/vs.hlsl", argv[3]);
    uint8_t *vs = load_file(path, &n_vs);
    collected = CreateEventA(NULL, FALSE, FALSE, NULL); resume = CreateEventA(NULL, FALSE, FALSE, NULL);
    assert(collected && resume); HANDLE worker = CreateThread(NULL, 0, collect, NULL, 0, NULL); assert(worker);
    assert(WaitForSingleObject(collected, 10000) == WAIT_OBJECT_0 && !void_shader_pregenerating);
    assert(!miss_recent(collected_key, void_monotonic_ns()));
    assert(compile_stage("ps_3_0") == 1 && device_compiles == 0 && status_updates == 1);
    assert(made_n == n_guest && !memcmp(made, bc_guest, n_guest));
    assert(memcmp(made, bc_fill, n_fill) != 0);
    assert(private_request() == collected_key); SetEvent(resume);
    assert(WaitForSingleObject(worker, 10000) == WAIT_OBJECT_0); DWORD code;
    assert(GetExitCodeThread(worker, &code) && code == 0 && !void_shader_pregenerating);
    CloseHandle(worker); CloseHandle(collected); CloseHandle(resume);
    void_shader_view hit;
    int hit_got = void_shaderlib_find_family(collected_key,
        void_shader_family_key("ps_3_0", "main", guest_text, (uint32_t)(sizeof guest_text - 1)), 1, &hit);
    int guest_hit_match = hit_got == 1 && hit.kind == VOID_SHADER_HIT &&
        same_bytes(hit.bytecode, hit.bytecode_len, bc_guest, n_guest);
    int guest_hit_not_prog0 = !same_bytes(hit.bytecode, hit.bytecode_len, bc_fill, n_fill);
    void_shader_view look_a, look_b, look_unk, look_vs, look_vs_ps;
    lookup_family("ps_3_0", 1, al, n_al, &look_a);
    lookup_family("ps_3_0", 1, bf, n_bf, &look_b);
    lookup_family("ps_3_0", 1, unknown, n_unk, &look_unk);
    lookup_family("vs_3_0", 0, vs, n_vs, &look_vs);
    lookup_family("ps_3_0", 1, vs, n_vs, &look_vs_ps);
    int miss_a_kind = look_a.kind;
    int miss_a_direct = look_a.kind == VOID_SHADER_STANDIN &&
        same_bytes(look_a.bytecode, look_a.bytecode_len, bc_a, n_a) &&
        !same_bytes(look_a.bytecode, look_a.bytecode_len, bc_fill, n_fill) &&
        !same_bytes(look_a.bytecode, look_a.bytecode_len, bc_b, n_b) &&
        !is_origin(look_a.bytecode, look_a.bytecode_len) && !is_cover(look_a.bytecode, look_a.bytecode_len);
    int miss_b_kind = look_b.kind;
    int miss_b_direct = look_b.kind == VOID_SHADER_STANDIN &&
        same_bytes(look_b.bytecode, look_b.bytecode_len, bc_b, n_b) &&
        !same_bytes(look_b.bytecode, look_b.bytecode_len, bc_fill, n_fill) &&
        !same_bytes(look_b.bytecode, look_b.bytecode_len, bc_a, n_a) &&
        !is_origin(look_b.bytecode, look_b.bytecode_len) && !is_cover(look_b.bytecode, look_b.bytecode_len);
    expect_missing = 1;
    int answer = compile_from("ps_3_0", 0, al, n_al);
    int miss_a_match = answer == 1 && same_bytes(made, made_n, bc_a, n_a);
    int miss_a_not_prog0 = !same_bytes(made, made_n, bc_fill, n_fill);
    int miss_a_not_b = !same_bytes(made, made_n, bc_b, n_b);
    int miss_a_origin = is_origin(made, made_n);
    int miss_a_cover = is_cover(made, made_n);
    uint8_t saved_a[64];
    uint32_t saved_a_n = made_n;
    assert(saved_a_n <= sizeof saved_a);
    memcpy(saved_a, made, saved_a_n);
    answer = compile_from("ps_3_0", 0, al, n_al);
    int miss_a_repeat = answer == 1 && made_n == saved_a_n && !memcmp(made, saved_a, saved_a_n);
    answer = compile_from("ps_3_0", 0, bf, n_bf);
    int miss_b_match = answer == 1 && same_bytes(made, made_n, bc_b, n_b);
    int miss_b_not_prog0 = !same_bytes(made, made_n, bc_fill, n_fill);
    int miss_b_not_a = !same_bytes(made, made_n, bc_a, n_a);
    int miss_b_origin = is_origin(made, made_n);
    int miss_b_cover = is_cover(made, made_n);
    uint8_t saved_b[64];
    uint32_t saved_b_n = made_n;
    assert(saved_b_n <= sizeof saved_b);
    memcpy(saved_b, made, saved_b_n);
    int miss_distinct = saved_a_n && saved_b_n && (saved_a_n != saved_b_n || memcmp(saved_a, saved_b, saved_b_n) != 0);
    answer = compile_from("ps_3_0", 0, unknown, n_unk);
    int unknown_answer = answer;
    unsigned unknown_bytes = made_n;
    answer = compile_from("ps_3_0", 0, vs, n_vs);
    int vs_pixel_answer = answer;
    unsigned vs_pixel_bytes = made_n;
    answer = compile_from("vs_3_0", 0, vs, n_vs);
    int vs_standin_match = answer == 1 && same_bytes(made, made_n, bc_vs, n_vs_bc);
    int vs_standin_not_prog0 = !same_bytes(made, made_n, bc_fill, n_fill);
    memset(guest_src, 0, sizeof guest_src);
    memcpy(guest_src, guest_text, sizeof guest_text - 1);
    answer = compile_from("ps_3_0", 0, (const uint8_t *)guest_text, (uint32_t)(sizeof guest_text - 1));
    int guest_flags_standin = answer == 1 && same_bytes(made, made_n, bc_guest, n_guest) &&
        !same_bytes(made, made_n, bc_fill, n_fill);
    char guest_req[1200];
    snprintf(guest_req, sizeof guest_req, "%s/shadercache/requests/%016llx.req", profile_dir, (unsigned long long)collected_key);
    int guest_request_absent = access(guest_req, F_OK) != 0;
    unsigned requests = request_count();
    printf("guest_hit_kind=%d\n", hit.kind);
    printf("guest_hit_program=%d\n", hit.program);
    printf("guest_hit_match=%d\n", guest_hit_match);
    printf("guest_hit_not_prog0=%d\n", guest_hit_not_prog0);
    printf("miss_a_program=%d\n", look_a.program);
    printf("miss_b_program=%d\n", look_b.program);
    printf("unknown_program=%d\n", look_unk.program);
    print_bc("miss_a_direct", look_a.bytecode, look_a.bytecode_len);
    print_bc("miss_b_direct", look_b.bytecode, look_b.bytecode_len);
    print_bc("miss_a", saved_a, saved_a_n);
    print_bc("miss_b", saved_b, saved_b_n);
    printf("miss_a_kind=%d\n", miss_a_kind);
    printf("miss_a_direct=%d\n", miss_a_direct);
    printf("miss_a_match=%d\n", miss_a_match);
    printf("miss_a_not_prog0=%d\n", miss_a_not_prog0);
    printf("miss_a_not_b=%d\n", miss_a_not_b);
    printf("miss_a_origin=%d\n", miss_a_origin);
    printf("miss_a_cover=%d\n", miss_a_cover);
    printf("miss_a_repeat=%d\n", miss_a_repeat);
    printf("miss_b_kind=%d\n", miss_b_kind);
    printf("miss_b_direct=%d\n", miss_b_direct);
    printf("miss_b_match=%d\n", miss_b_match);
    printf("miss_b_not_prog0=%d\n", miss_b_not_prog0);
    printf("miss_b_not_a=%d\n", miss_b_not_a);
    printf("miss_b_origin=%d\n", miss_b_origin);
    printf("miss_b_cover=%d\n", miss_b_cover);
    printf("miss_distinct=%d\n", miss_distinct);
    printf("unknown_answer=%d\n", unknown_answer);
    printf("unknown_bytes=%u\n", unknown_bytes);
    printf("unknown_lookup=%d\n", look_unk.bytecode ? 1 : 0);
    printf("unknown_lookup_len=%u\n", look_unk.bytecode_len);
    printf("vs_pixel_answer=%d\n", vs_pixel_answer);
    printf("vs_pixel_bytes=%u\n", vs_pixel_bytes);
    printf("vs_pixel_lookup_len=%u\n", look_vs_ps.bytecode_len);
    printf("vs_standin_kind=%d\n", look_vs.kind);
    printf("vs_standin_match=%d\n", vs_standin_match && look_vs.kind == VOID_SHADER_STANDIN &&
        same_bytes(look_vs.bytecode, look_vs.bytecode_len, bc_vs, n_vs_bc));
    printf("vs_standin_not_prog0=%d\n", vs_standin_not_prog0);
    printf("guest_flags_standin=%d\n", guest_flags_standin);
    printf("guest_request_absent=%d\n", guest_request_absent);
    printf("requests=%u\n", requests);
    printf("families=%u\n", void_shaderlib_family_count());
    printf("translated=%u\n", void_shaderlib_translated());
    printf("device_compiles=%u\n", device_compiles);
    fflush(stdout);
    assert(guest_hit_match && guest_hit_not_prog0 && hit.kind == VOID_SHADER_HIT);
    assert(miss_a_direct && miss_a_match && miss_a_not_prog0 && miss_a_not_b && miss_a_repeat);
    assert(!miss_a_origin && !miss_a_cover && miss_a_kind == VOID_SHADER_STANDIN);
    assert(miss_b_direct && miss_b_match && miss_b_not_prog0 && miss_b_not_a);
    assert(!miss_b_origin && !miss_b_cover && miss_b_kind == VOID_SHADER_STANDIN);
    assert(miss_distinct);
    assert(look_a.program == 2 && look_b.program == 1 && look_a.program != look_b.program);
    assert(hit.program == 3 && look_unk.program == -1);
    assert(unknown_answer == 0 && unknown_bytes == 0 && look_unk.bytecode_len == 0);
    assert(vs_pixel_answer == 0 && vs_pixel_bytes == 0 && look_vs_ps.bytecode_len == 0);
    assert(vs_standin_match && vs_standin_not_prog0 && look_vs.kind == VOID_SHADER_STANDIN);
    assert(guest_flags_standin && guest_request_absent && requests == 0);
    assert(device_compiles == 0 && void_shaderlib_translated() == 0);
    puts("PASS: collector stays isolated, render hits the packed guest identity, two missing pixel bodies return different family programs, unknown body has no buffer");
    return 0;
}
'''


def check_current(text: str) -> None:
    values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line and line.split("=", 1)[0].isidentifier())
    expect = {
        "guest_hit_kind": "1",
        "guest_hit_match": "1",
        "guest_hit_not_prog0": "1",
        "miss_a_kind": "0",
        "miss_a_direct": "1",
        "miss_a_match": "1",
        "miss_a_not_prog0": "1",
        "miss_a_not_b": "1",
        "miss_a_origin": "0",
        "miss_a_cover": "0",
        "miss_a_repeat": "1",
        "miss_b_kind": "0",
        "miss_b_direct": "1",
        "miss_b_match": "1",
        "miss_b_not_prog0": "1",
        "miss_b_not_a": "1",
        "miss_b_origin": "0",
        "miss_b_cover": "0",
        "miss_distinct": "1",
        "unknown_answer": "0",
        "unknown_bytes": "0",
        "unknown_lookup": "0",
        "unknown_lookup_len": "0",
        "vs_pixel_answer": "0",
        "vs_pixel_bytes": "0",
        "vs_pixel_lookup_len": "0",
        "vs_standin_kind": "0",
        "vs_standin_match": "1",
        "vs_standin_not_prog0": "1",
        "guest_flags_standin": "1",
        "guest_request_absent": "1",
        "requests": "0",
        "families": "5",
        "translated": "0",
        "device_compiles": "0",
        "guest_hit_program": "3",
        "miss_a_program": "2",
        "miss_b_program": "1",
        "unknown_program": "-1",
    }
    for key, want in expect.items():
        assert values[key] == want, (key, values.get(key), want)
    assert values["miss_a_program"] != values["miss_b_program"]
    assert values["miss_a_bc"] == values["miss_a_direct_bc"]
    assert values["miss_b_bc"] == values["miss_b_direct_bc"]
    assert values["miss_a_bc"] != values["miss_b_bc"]
    assert hashlib.sha256(bytes.fromhex(values["miss_a_bc"])).digest() != hashlib.sha256(bytes.fromhex(values["miss_b_bc"])).digest()
    assert "PASS: collector stays isolated" in text


def main():
    out = ROOT / "build/shaderwarm-isolation-test"
    out.mkdir(parents=True, exist_ok=True)
    source = (ROOT / "android/host/d3dx9.c").read_text(encoding="utf-8")
    script = (ROOT / "android/host/script.c").read_text(encoding="utf-8")
    library_c = (ROOT / "android/host/void_shaderlib.c").read_text(encoding="utf-8")
    assert "extern _Thread_local int void_shader_pregenerating;" in script
    assert "stage_program" not in library_c
    assert "static int void_shaderlib_find_family" not in PROBE
    assert "static uint64_t void_shader_family_key" not in PROBE
    assert "serve_hit" not in PROBE
    assert "return size >= 8" not in PROBE
    assert '#include "void_shaderlib.h"' in PROBE
    assert 'static const char guest_text[] = "float4 main() : COLOR { return 1; }";' in PROBE
    assert GUEST.decode("ascii") in PROBE
    flag = re.search(r"^_Thread_local int void_shader_pregenerating;$", source, re.M).group()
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
    production = flag + "\n" + fnv + "\n" + dev_io + "\n" + valid + "\n" + misses + "\n" + request + "\n" + service
    server = source[source.index("int void_d3dx_serve("):source.index("/* The script's `shaderwarm`")]
    assert 'snprintf(requests, sizeof requests, "%s/requests", cache);' in server
    assert "pregen-requests" not in server
    assert server.count("serve_sweep(") == 2
    built_lib = build_library(out)
    (out / "probe.c").write_text(PROBE, encoding="utf-8")
    compiler, env, _ = compiler_environment()
    site = "        write_request(dir, 0, h, function, profile, flags, include, macros, mlen, src, len);\n        return 0;"
    assert production.count(site) == 1
    host_c = ROOT / "android/host/void_shaderlib.c"
    for name in ("current", "global-flag", "shared-miss"):
        header = production
        if name == "global-flag":
            header = header.replace("_Thread_local int void_shader_pregenerating;", "int void_shader_pregenerating;")
        elif name == "shared-miss":
            header = header.replace(site, site.replace("        return 0;", "        miss_note(h, now, 1);\n        return 0;"))
        (out / "production.h").write_text(header, encoding="utf-8")
        exe = out / (name + ".exe")
        build = subprocess.run([str(compiler), "/nologo", "/O2", "/W3", "/std:c11", "/D_CRT_SECURE_NO_WARNINGS",
                                "/I" + str(out), "/I" + str(ROOT / "android/host"),
                                str(out / "probe.c"), str(host_c),
                                "/Fo" + str(out) + "\\", "/Fe" + str(exe)],
                               env=env, capture_output=True, text=True)
        (out / (name + "-build.log")).write_text(build.stdout + build.stderr, encoding="utf-8")
        assert build.returncode == 0, build.stdout + build.stderr
        with tempfile.TemporaryDirectory(prefix="fixtures-", dir=out) as fixtures:
            run = subprocess.run(
                [str(exe), str(built_lib["library"]), fixtures, str(built_lib["src"]),
                 str(built_lib["bc"]["filler"]), str(built_lib["bc"]["b"]), str(built_lib["bc"]["a"]),
                 str(built_lib["bc"]["guest"]), str(built_lib["bc"]["vs"])],
                capture_output=True, text=True, timeout=20)
        (out / (name + "-result.txt")).write_text(run.stdout + run.stderr, encoding="utf-8")
        assert (run.returncode == 0) == (name == "current"), run.stdout + run.stderr
        if name == "current":
            check_current(run.stdout)
            values = dict(line.split("=", 1) for line in run.stdout.splitlines() if "=" in line and line.split("=", 1)[0].isidentifier())
            record = []
            for key in ("miss_a", "miss_b", "miss_a_direct", "miss_b_direct"):
                digest = hashlib.sha256(bytes.fromhex(values[key + "_bc"])).hexdigest()
                record.append(f"{key}_sha256={digest}")
            record.append(f"miss_a_program={values['miss_a_program']}")
            record.append(f"miss_b_program={values['miss_b_program']}")
            record.append(f"guest_hit_program={values['guest_hit_program']}")
            print(run.stdout.strip())
            print("\n".join(record))
        else:
            print("PASS: rejected " + name + " regression")


if __name__ == "__main__":
    main()
