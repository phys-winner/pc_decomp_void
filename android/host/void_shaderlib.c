/* VSLB version 1, little endian.
 *
 * Header 64 bytes: magic "VSLB", version, ident/prog/bc/err counts,
 * then file offsets of those tables and of the blob, then blob size,
 * then the family count and family-table offset (both 0 when the library
 * was packed without HLSL).
 * Identity 16 bytes, sorted by key: u64 key, u32 program, u32 flags
 * (flag 1 = recorded compiler error, program indexes the error table).
 * Program 80 bytes: u64 material, ten u32 (glsl, spirv, reflect, swizzle,
 * bytecode offset/length), four f32 fill, u32 stage, u32 flags, two u32 pad.
 * material is the FNV-1a of the bytecode. It is not the family key.
 * Bytecode index 16 bytes, sorted by FNV-1a of the bytes: u64 key, u32 program, u32 size.
 * Error 16 bytes: u32 text offset, u32 text length, u32 hr, u32 pad.
 * Family 16 bytes, sorted by (key, stage): u64 key, u32 program, u32 stage.
 * The row names the first packed program of that family and stage.
 * Offsets are from the start of the file. SPIR-V is 4-byte aligned.
 * GLSL is NUL-terminated and glsl_len includes the NUL.
 */
#include "void_shaderlib.h"
#include "void_shader_image_ref.h"
#include "void_fill_frag.inc"
#include "void_cover_vert.inc"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef __ANDROID__
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#else
#include <stdint.h>
#endif
/* Mark Adler's puff 2.3 (zlib license). One translation unit, no zlib import. */
#include "void_puff.inc"

extern void void_log(const char *fmt, ...);

static int autoload_failed;

static const char builtin_glsl[] =
    "#version 310 es\n"
    "precision highp float;\n"
    "const vec4 void_fill = vec4(0.92156863, 0.79607844, 0.49803922, 1.0);\n"
    "layout(location = 0) out vec4 o;\n"
    "void main() { o = void_fill; }\n";

static const char builtin_vs_glsl[] =
    "#version 310 es\n"
    "const vec4 void_fill = vec4(0.92156863, 0.79607844, 0.49803922, 1.0);\n"
    "void main() { gl_Position = vec4(void_fill.x - void_fill.x, 0.0, 0.0, 1.0); }\n";

static const char cover_vs_glsl[] =
    "#version 300 es\n"
    "void main() {\n"
    "  int id = gl_VertexID % 3;\n"
    "  vec2 p = vec2(-1.0, -1.0);\n"
    "  if (id == 1) p = vec2(3.0, -1.0);\n"
    "  else if (id == 2) p = vec2(-1.0, 3.0);\n"
    "  p.y = -p.y;\n"
    "  gl_Position = vec4(p, 0.0, 1.0);\n"
    "}\n";

static uint8_t builtin_tok[32], cover_tok_vs[32], cover_tok_ps[32];
static void fill_from_glsl(const char *src, float out[4]);
static void ensure_native_standins(void);

static void fill_cover(void_shader_view *out, int pixel)
{
    memset(out, 0, sizeof *out);
    out->spirv_mod = 0xffffffffu;
    out->kind = VOID_SHADER_STANDIN;
    out->stage = pixel ? 1 : 0;
    if (pixel) {
        out->glsl = builtin_glsl;
        out->glsl_len = (uint32_t)sizeof builtin_glsl;
        out->spirv = void_fill_frag_spv;
        out->spirv_words = void_fill_frag_spv_words;
    } else {
        out->glsl = cover_vs_glsl;
        out->glsl_len = (uint32_t)sizeof cover_vs_glsl;
        out->spirv = void_cover_vert_spv;
        out->spirv_words = void_cover_vert_spv_words;
        out->reflect.attribute_count = 0;
    }
#ifndef VOID_ANDROID_APP
    out->bytecode = pixel ? void_cover_ps_bc : void_cover_vs_bc;
    out->bytecode_len = 20;
#else
    ensure_native_standins();
    out->bytecode = pixel ? cover_tok_ps : cover_tok_vs;
    out->bytecode_len = 32;
    out->material = pixel ? VOID_COVER_PS_MATERIAL : VOID_COVER_VS_MATERIAL;
#endif
    out->program = -1;
    fill_from_glsl(builtin_glsl, out->fill);
}

const char *void_shaderlib_glsl_for(const void_shader_view *view, int pixel)
{
    if (view && view->glsl && view->glsl[0] && view->stage == (pixel ? 1 : 0)) return view->glsl;
    return pixel ? builtin_glsl : builtin_vs_glsl;
}

#ifndef VOID_ANDROID_APP
static const uint8_t builtin_bc[] = {0x00, 0x03, 0xFF, 0xFF, 0xFF, 0xFF, 0x00, 0x00};
#endif
#define VOID_BUILTIN_BC_MATERIAL 0xfe33bc0bdc7f92f0ull
static int standin_ready;

static uint8_t *lib_base;
static size_t lib_size;
static int lib_mapped;
static uint8_t *map_base;
static size_t map_size;
static int lib_native;
static uint32_t lib_gen;
static uint32_t lib_gen_serial;
static uint32_t ident_count, prog_count, bc_count, err_count, family_count, mod_count;
static uint32_t ident_off, prog_off, bc_off, err_off, family_off, mod_off;
static uint8_t *tokens;
static uint32_t translated_count;
static uint32_t miss_count;

#define GLSL_SLOTS 48
static struct {
    uint32_t mod;
    uint32_t len;
    uint32_t tick;
    char *data;
} glsl_cache[GLSL_SLOTS];
static uint32_t glsl_tick;

#define SPIRV_SLOTS 48
static struct {
    uint32_t mod;
    uint32_t words;
    uint32_t tick;
    uint32_t *data;
} spirv_cache[SPIRV_SLOTS];
static uint32_t spirv_tick;
static uint32_t decode_allocs;
static uint8_t **ctab_keep;
static uint32_t ctab_keep_n;

uint32_t void_shaderlib_decode_allocs(void) { return decode_allocs; }
void void_shaderlib_reset_decode_allocs(void) { decode_allocs = 0; }
uint32_t void_shaderlib_generation(void) { return lib_gen; }

int void_shader_token_ok(const void *code, uint32_t size)
{
    uint32_t w0, w1, w2, w7;
    if (!code || size != 32) return 0;
    memcpy(&w0, code, 4);
    memcpy(&w1, (const uint8_t *)code + 4, 4);
    memcpy(&w2, (const uint8_t *)code + 8, 4);
    memcpy(&w7, (const uint8_t *)code + 28, 4);
    return w0 == 0x4B545356u && w1 == 0x0005FFFEu && w2 == 0x31745376u && w7 == 0x0000FFFFu;
}

void void_shader_token_write(uint8_t out[32], uint64_t material, uint32_t program, int stage)
{
    uint32_t w[8];
    w[0] = 0x4B545356u;
    w[1] = 0x0005FFFEu;
    w[2] = 0x31745376u;
    w[3] = (uint32_t)stage;
    w[4] = (uint32_t)material;
    w[5] = (uint32_t)(material >> 32);
    w[6] = program;
    w[7] = 0x0000FFFFu;
    memcpy(out, w, 32);
}

int void_shader_token_read(const void *code, uint32_t size, uint64_t *material, uint32_t *program, int *stage)
{
    uint32_t lo, hi, prog, st;
    if (!void_shader_token_ok(code, size)) return 0;
    memcpy(&st, (const uint8_t *)code + 12, 4);
    memcpy(&lo, (const uint8_t *)code + 16, 4);
    memcpy(&hi, (const uint8_t *)code + 20, 4);
    memcpy(&prog, (const uint8_t *)code + 24, 4);
    if (material) *material = (uint64_t)lo | ((uint64_t)hi << 32);
    if (program) *program = prog;
    if (stage) *stage = (int)st;
    return 1;
}

int void_shaderlib_native(void) { return lib_native; }

static void ensure_native_standins(void)
{
    if (standin_ready) return;
    void_shader_token_write(builtin_tok, VOID_BUILTIN_BC_MATERIAL, 0xffffffffu, 1);
    void_shader_token_write(cover_tok_vs, VOID_COVER_VS_MATERIAL, 0xffffffffu, 0);
    void_shader_token_write(cover_tok_ps, VOID_COVER_PS_MATERIAL, 0xffffffffu, 1);
    standin_ready = 1;
}

int void_shader_is_builtin_bc(const void *code, uint32_t size)
{
    uint64_t mat = 0;
    if (!code || !size) return 0;
    /* The Android representative is a native token. The 8-byte SM3 array
     * stays in desktop fixtures only. */
    if (size == 32 && void_shader_token_read(code, 32, &mat, NULL, NULL))
        return mat == VOID_BUILTIN_BC_MATERIAL;
    if (size != 8) return 0;
#ifndef VOID_ANDROID_APP
    return memcmp(code, builtin_bc, 8) == 0;
#else
    return void_shader_bytecode_key(code, 8) == VOID_BUILTIN_BC_MATERIAL;
#endif
}

static uint32_t prog_stride(void) { return lib_native ? 64u : 80u; }

uint64_t void_shader_fnv(uint64_t hash, const void *data, size_t size)
{
    const uint8_t *p = (const uint8_t *)data;
    for (size_t i = 0; i < size; ++i) hash = (hash ^ p[i]) * UINT64_C(0x100000001b3);
    return hash;
}

uint64_t void_shader_bytecode_key(const void *bytecode, uint32_t size)
{
    return void_shader_fnv(VOID_FNV_OFFSET, bytecode, size);
}

/* Same list and order as SCENE_AXIS in tools/build_shaderlib.py. Lightmap
 * also matches sampleLightmap. hdr_enabled is not in this list. */
static int line_is_scene_axis(const uint8_t *line, size_t n)
{
    static const char *const tokens[] = {
        "TotalLights", "LightDirectionOrPosition", "LightColor", "ShadowTex",
        "tex2Dprojected", "calcFog", "Lightmap", "LightingScale",
        "SRGrow", "SRScale", "BTextureNormalize", "NormalizeWithTexture"
    };
    for (size_t t = 0; t < sizeof tokens / sizeof tokens[0]; ++t) {
        size_t tn = strlen(tokens[t]);
        if (tn > n) continue;
        for (size_t j = 0; j + tn <= n; ++j)
            if (memcmp(line + j, tokens[t], tn) == 0) return 1;
    }
    return 0;
}

uint64_t void_shader_family_key(const char *profile, const char *function,
    const void *source, uint32_t source_len)
{
    if (!profile) profile = "";
    if (!function) function = "";
    uint64_t hash = void_shader_fnv(VOID_FNV_OFFSET, profile, strlen(profile) + 1u);
    hash = void_shader_fnv(hash, function, strlen(function) + 1u);
    const uint8_t *src = source ? (const uint8_t *)source : (const uint8_t *)"";
    if (!source) source_len = 0;
    uint8_t *line = (uint8_t *)malloc((size_t)source_len + 1u);
    if (!line) return hash;
    size_t n = 0;
    int any = 0;
    for (uint32_t i = 0; i < source_len;) {
        uint8_t c = src[i++];
        if (c == '\r') {
            if (i < source_len && src[i] == '\n') ++i;
            c = '\n';
        }
        if (c != '\n') {
            line[n++] = c;
            continue;
        }
        if (!line_is_scene_axis(line, n)) {
            if (any) hash = void_shader_fnv(hash, "\n", 1);
            hash = void_shader_fnv(hash, line, n);
            any = 1;
        }
        n = 0;
    }
    if (!line_is_scene_axis(line, n)) {
        if (any) hash = void_shader_fnv(hash, "\n", 1);
        hash = void_shader_fnv(hash, line, n);
    }
    free(line);
    return hash;
}

static int in_file(uint32_t off, uint32_t len)
{
    if (!lib_base || (size_t)off > lib_size) return 0;
    return (size_t)len <= lib_size - (size_t)off;
}

static int table_fits(uint32_t off, uint32_t count, uint32_t stride)
{
    if (!count) return 1;
    if (!stride || count > lib_size / stride || count > UINT32_MAX / stride) return 0;
    return in_file(off, count * stride);
}

static uint32_t ru32(uint32_t off)
{
    uint32_t v = 0;
    if (in_file(off, 4)) memcpy(&v, lib_base + off, 4);
    return v;
}

static uint64_t ru64(uint32_t off)
{
    uint64_t v = 0;
    if (in_file(off, 8)) memcpy(&v, lib_base + off, 8);
    return v;
}

static void fill_from_glsl(const char *src, float out[4])
{
    out[0] = out[1] = out[2] = 0.0f;
    out[3] = 1.0f;
    const char *p = src ? strstr(src, "void_fill = vec4(") : NULL;
    if (!p) return;
    float c[4];
    if (sscanf(p, "void_fill = vec4(%f, %f, %f, %f)", &c[0], &c[1], &c[2], &c[3]) == 4)
        memcpy(out, c, sizeof c);
}

static int decode_reflect(uint32_t off, uint32_t len, void_reflect *reflect)
{
    memset(reflect, 0, sizeof *reflect);
    if (!len) return 1;
    if (!in_file(off, len) || len < 6) return 0;
    const uint8_t *p = lib_base + off;
    const uint8_t *end = p + len;
    uint16_t nu = 0, na = 0, ns = 0;
    memcpy(&nu, p, 2); memcpy(&na, p + 2, 2); memcpy(&ns, p + 4, 2);
    p += 6;
    uint16_t nu_keep = nu > 256 ? 256 : nu;
    uint16_t na_keep = na > 16 ? 16 : na;
    uint16_t ns_keep = ns > 16 ? 16 : ns;
    reflect->uniform_count = nu_keep;
    reflect->attribute_count = na_keep;
    reflect->sampler_count = ns_keep;
    for (uint16_t i = 0; i < nu; ++i) {
        if (p + 16 > end) return 0;
        if (i < nu_keep) {
            memcpy(&reflect->uniforms[i].type, p, 4);
            memcpy(&reflect->uniforms[i].index, p + 4, 4);
            memcpy(&reflect->uniforms[i].array_count, p + 8, 4);
            memcpy(&reflect->uniforms[i].constant, p + 12, 4);
        }
        p += 16;
    }
    for (uint16_t i = 0; i < na; ++i) {
        if (p + 9 > end) return 0;
        uint8_t n = p[8];
        if (p + 9 + n > end || n >= 64) return 0;
        if (i < na_keep) {
            memcpy(&reflect->attributes[i].usage, p, 4);
            memcpy(&reflect->attributes[i].index, p + 4, 4);
            memcpy(reflect->attributes[i].name, p + 9, n);
            reflect->attributes[i].name[n] = 0;
        }
        p += 9 + n;
    }
    for (uint16_t i = 0; i < ns; ++i) {
        if (p + 9 > end) return 0;
        uint8_t n = p[8];
        if (p + 9 + n > end || n >= 64) return 0;
        if (i < ns_keep) {
            memcpy(&reflect->samplers[i].type, p, 4);
            memcpy(&reflect->samplers[i].index, p + 4, 4);
            memcpy(reflect->samplers[i].name, p + 9, n);
            reflect->samplers[i].name[n] = 0;
        }
        p += 9 + n;
    }
    return 1;
}

static uint32_t adler32_bytes(const uint8_t *p, uint32_t n)
{
    uint32_t a = 1, b = 0, i = 0;
    while (i < n) {
        uint32_t block = n - i;
        if (block > 5552u) block = 5552u;
        uint32_t end = i + block;
        for (; i < end; ++i) {
            a += p[i];
            b += a;
        }
        a %= 65521u;
        b %= 65521u;
    }
    return (b << 16) | a;
}

/* RFC 1950 zlib wrapper, then puff. raw <= 1 MiB, stored <= raw+64, output
 * matches the declared size and ends with NUL for GLSL. */
static int inflate_zlib(const uint8_t *stored, uint32_t stored_len, uint8_t *raw, uint32_t raw_len, int need_nul)
{
    unsigned long dest_len, src_len;
    uint32_t expect, got;
    int err;
    if (!stored || stored_len < 8 || !raw || raw_len == 0 || raw_len > (1u << 20) || stored_len > raw_len + 64u)
        return 0;
    if ((stored[0] & 0x0fu) != 8u || (stored[1] & 0x20u) != 0) return 0;
    if (((unsigned)stored[0] * 256u + stored[1]) % 31u != 0) return 0;
    dest_len = raw_len;
    src_len = stored_len - 6u;
    err = puff(raw, &dest_len, stored + 2, &src_len);
    if (err != 0 || dest_len != raw_len || src_len != (unsigned long)(stored_len - 6u)) return 0;
    expect = ((uint32_t)stored[stored_len - 4] << 24) | ((uint32_t)stored[stored_len - 3] << 16) |
        ((uint32_t)stored[stored_len - 2] << 8) | stored[stored_len - 1];
    got = adler32_bytes(raw, raw_len);
    if (got != expect) return 0;
    return !need_nul || raw[raw_len - 1] == 0;
}

static void release_glsl(void)
{
    for (int i = 0; i < GLSL_SLOTS; ++i) {
        free(glsl_cache[i].data);
        glsl_cache[i].data = NULL;
        glsl_cache[i].mod = 0xffffffffu;
        glsl_cache[i].len = 0;
    }
}

static const char *glsl_module(uint32_t index)
{
    uint32_t off, stored, raw, kind, slot, oldest;
    if (index == 0xffffffffu || index >= mod_count) return NULL;
    off = mod_off + index * 16u;
    if (!in_file(off, 16)) return NULL;
    stored = ru32(off + 4);
    raw = ru32(off + 8);
    kind = ru32(off + 12);
    off = ru32(off);
    if (kind != 1u || !stored || !in_file(off, stored)) return NULL;
    if (!raw || raw > (1u << 20) || stored < 8u || stored > raw + 64u) return NULL;
    for (slot = 0; slot < GLSL_SLOTS; ++slot)
        if (glsl_cache[slot].data && glsl_cache[slot].mod == index) {
            glsl_cache[slot].tick = ++glsl_tick;
            return glsl_cache[slot].data;
        }
    oldest = 0;
    for (slot = 1; slot < GLSL_SLOTS; ++slot)
        if (!glsl_cache[slot].data || glsl_cache[slot].tick < glsl_cache[oldest].tick) oldest = slot;
    slot = oldest;
    free(glsl_cache[slot].data);
    glsl_cache[slot].data = (char *)malloc(raw);
    if (!glsl_cache[slot].data) return NULL;
    ++decode_allocs;
    if (!inflate_zlib(lib_base + off, stored, (uint8_t *)glsl_cache[slot].data, raw, 1)) {
        free(glsl_cache[slot].data);
        glsl_cache[slot].data = NULL;
        glsl_cache[slot].mod = 0xffffffffu;
        return NULL;
    }
    glsl_cache[slot].mod = index;
    glsl_cache[slot].len = raw;
    glsl_cache[slot].tick = ++glsl_tick;
    return glsl_cache[slot].data;
}

/* The lifetime probe defines VOID_SHADER_REUSE_ALLOC so the next decode of
 * the same size is handed the buffer just freed. Shipping builds use malloc. */
#ifdef VOID_SHADER_REUSE_ALLOC
static uint32_t *spirv_reuse_ptr;
static uint32_t spirv_reuse_bytes;
static uint32_t *spirv_alloc(uint32_t bytes)
{
    if (spirv_reuse_ptr && spirv_reuse_bytes == bytes) {
        uint32_t *p = spirv_reuse_ptr;
        spirv_reuse_ptr = NULL;
        spirv_reuse_bytes = 0;
        return p;
    }
    return (uint32_t *)malloc(bytes);
}
static void spirv_release(uint32_t *p, uint32_t bytes)
{
    if (!p) return;
    free(spirv_reuse_ptr);
    spirv_reuse_ptr = p;
    spirv_reuse_bytes = bytes;
}
#else
static uint32_t *spirv_alloc(uint32_t bytes) { return (uint32_t *)malloc(bytes); }
static void spirv_release(uint32_t *p, uint32_t bytes) { (void)bytes; free(p); }
#endif

static void release_spirv(void)
{
    for (int i = 0; i < SPIRV_SLOTS; ++i) {
        spirv_release(spirv_cache[i].data, spirv_cache[i].words * 4u);
        spirv_cache[i].data = NULL;
        spirv_cache[i].mod = 0xffffffffu;
        spirv_cache[i].words = 0;
    }
}

static void release_ctab(void)
{
    uint32_t i;
    if (!ctab_keep) return;
    for (i = 0; i < ctab_keep_n; ++i) free(ctab_keep[i]);
    free(ctab_keep);
    ctab_keep = NULL;
    ctab_keep_n = 0;
}

int void_shaderlib_spirv(uint32_t index, const uint32_t **code, uint32_t *words)
{
    uint32_t rec, off, stored, raw, kind, slot, oldest;
    if (code) *code = NULL;
    if (words) *words = 0;
    if (!lib_base || index == 0xffffffffu || index >= mod_count) return 0;
    rec = mod_off + index * 16u;
    if (!in_file(rec, 16)) return 0;
    off = ru32(rec);
    stored = ru32(rec + 4);
    raw = ru32(rec + 8);
    kind = ru32(rec + 12);
    if (kind != 2u || !stored || !raw || (raw & 3u) || raw < 20u || !in_file(off, stored)) return 0;
    if (raw > (1u << 20) || stored < 8u || (stored != raw && stored > raw + 64u)) return 0;
    if (stored == raw && (off & 3u) == 0) {
        const uint32_t *mapped = (const uint32_t *)(lib_base + off);
        if (mapped[0] == 0x07230203u) {
            if (code) *code = mapped;
            if (words) *words = raw / 4u;
            return 1;
        }
    }
    for (slot = 0; slot < SPIRV_SLOTS; ++slot)
        if (spirv_cache[slot].data && spirv_cache[slot].mod == index) {
            spirv_cache[slot].tick = ++spirv_tick;
            if (code) *code = spirv_cache[slot].data;
            if (words) *words = spirv_cache[slot].words;
            return 1;
        }
    oldest = 0;
    for (slot = 1; slot < SPIRV_SLOTS; ++slot)
        if (!spirv_cache[slot].data || spirv_cache[slot].tick < spirv_cache[oldest].tick) oldest = slot;
    slot = oldest;
    spirv_release(spirv_cache[slot].data, spirv_cache[slot].words * 4u);
    spirv_cache[slot].data = NULL;
    spirv_cache[slot].words = 0;
    spirv_cache[slot].data = spirv_alloc(raw);
    if (!spirv_cache[slot].data) return 0;
    ++decode_allocs;
    if (!inflate_zlib(lib_base + off, stored, (uint8_t *)spirv_cache[slot].data, raw, 0) ||
        spirv_cache[slot].data[0] != 0x07230203u) {
        spirv_release(spirv_cache[slot].data, raw);
        spirv_cache[slot].data = NULL;
        spirv_cache[slot].mod = 0xffffffffu;
        return 0;
    }
    spirv_cache[slot].mod = index;
    spirv_cache[slot].words = raw / 4u;
    spirv_cache[slot].tick = ++spirv_tick;
    if (code) *code = spirv_cache[slot].data;
    if (words) *words = spirv_cache[slot].words;
    return 1;
}

static int module_raw(uint32_t index, uint32_t expect_kind, const uint8_t **data, uint32_t *size)
{
    uint32_t rec, off, stored, raw, kind;
    if (index == 0xffffffffu) { if (data) *data = NULL; if (size) *size = 0; return 1; }
    if (index >= mod_count) return 0;
    rec = mod_off + index * 16u;
    if (!in_file(rec, 16)) return 0;
    off = ru32(rec); stored = ru32(rec + 4); raw = ru32(rec + 8); kind = ru32(rec + 12);
    if (kind != expect_kind || stored != raw || !stored || !in_file(off, stored) || (expect_kind == 2u && (off & 3u)))
        return 0;
    if (data) *data = lib_base + off;
    if (size) *size = raw;
    return 1;
}

static int load_program(uint32_t index, void_shader_view *out)
{
    if (!lib_base || index >= prog_count) return 0;
    out->program = (int)index;
    if (!lib_native) {
        uint32_t off = prog_off + index * 80u;
        if (!in_file(off, 80)) return 0;
        out->material = ru64(off);
        uint32_t glsl_off = ru32(off + 8), glsl_len = ru32(off + 12);
        uint32_t spirv_off = ru32(off + 16), spirv_len = ru32(off + 20);
        uint32_t reflect_off = ru32(off + 24), reflect_len = ru32(off + 28);
        uint32_t swz_off = ru32(off + 32), swz_len = ru32(off + 36);
        uint32_t bc_at = ru32(off + 40), bc_len = ru32(off + 44);
        if (glsl_len && !in_file(glsl_off, glsl_len)) return 0;
        if (spirv_len && (!in_file(spirv_off, spirv_len) || (spirv_off & 3u) || (spirv_len & 3u))) return 0;
        if (swz_len && !in_file(swz_off, swz_len)) return 0;
        if (bc_len && !in_file(bc_at, bc_len)) return 0;
        out->glsl = glsl_len ? (const char *)(lib_base + glsl_off) : "";
        out->glsl_len = glsl_len;
        out->spirv_mod = 0xffffffffu;
        out->spirv_gen = 0;
        out->spirv = spirv_len ? (const uint32_t *)(lib_base + spirv_off) : NULL;
        out->spirv_words = spirv_len / 4u;
        out->bytecode = bc_len ? lib_base + bc_at : NULL;
        out->bytecode_len = bc_len;
        memcpy(out->fill, lib_base + off + 48, sizeof out->fill);
        out->stage = (int)ru32(off + 64);
        if (!decode_reflect(reflect_off, reflect_len, &out->reflect)) return 0;
        return 1;
    }
    uint32_t off = prog_off + index * 64u;
    const uint8_t *bytes;
    uint32_t size;
    const char *glsl;
    if (!in_file(off, 64)) return 0;
    out->material = ru64(off);
    out->stage = (int)ru32(off + 28);
    memcpy(out->fill, lib_base + off + 36, sizeof out->fill);
    glsl = glsl_module(ru32(off + 8));
    if (!glsl) return 0;
    out->glsl = glsl;
    out->glsl_len = (uint32_t)strlen(glsl) + 1u;
    out->spirv_mod = ru32(off + 12);
    out->spirv_gen = lib_gen;
    if (out->spirv_mod == 0xffffffffu) {
        out->spirv = NULL;
        out->spirv_words = 0;
        return 0;
    }
    if (!void_shaderlib_spirv(out->spirv_mod, &out->spirv, &out->spirv_words)) return 0;
    if (!module_raw(ru32(off + 16), 3u, &bytes, &size)) return 0;
    if (!decode_reflect(bytes ? (uint32_t)(bytes - lib_base) : 0, size, &out->reflect)) return 0;
    /* Validate the optional legacy COLOR variant in the file format. */
    if (!module_raw(ru32(off + 24), 5u, &bytes, &size)) return 0;
    if (!tokens) return 0;
    out->bytecode = tokens + index * 32u;
    out->bytecode_len = 32;
    return 1;
}

int void_shaderlib_ctab(const void *code, uint32_t size, const uint8_t **data, uint32_t *out_size)
{
    uint32_t program, enc, version, stage, major, minor;
    const uint8_t *bytes = NULL;
    uint32_t n = 0;
    uint8_t *copy;
    if (data) *data = NULL;
    if (out_size) *out_size = 0;
    if (!lib_native || !void_shader_token_read(code, size, NULL, &program, NULL)) return 0;
    if (program == 0xffffffffu || program >= prog_count) return 0;
    if (!module_raw(ru32(prog_off + program * 64u + 20u), 4u, &bytes, &n)) return 0;
    if (!n || !bytes) return 0;
    if (n < 12 || bytes[11] != 0x56) {
        if (data) *data = bytes;
        if (out_size) *out_size = n;
        return 1;
    }
    if (ctab_keep && program < ctab_keep_n && ctab_keep[program]) {
        if (data) *data = ctab_keep[program];
        if (out_size) *out_size = n;
        return 1;
    }
    if (!ctab_keep) {
        if ((size_t)prog_count > SIZE_MAX / sizeof *ctab_keep) return 0;
        ctab_keep = (uint8_t **)calloc(prog_count, sizeof *ctab_keep);
        if (!ctab_keep) return 0;
        ctab_keep_n = prog_count;
    }
    copy = (uint8_t *)malloc(n);
    if (!copy) return 0;
    memcpy(copy, bytes, n);
    memcpy(&enc, bytes + 8, 4);
    stage = (enc >> 16) & 0xffu;
    major = (enc >> 8) & 0xffu;
    minor = enc & 0xffu;
    if (stage > 1u) { free(copy); return 0; }
    version = ((stage ? 0xFFFFu : 0xFFFEu) << 16) | (major << 8) | minor;
    memcpy(copy + 8, &version, 4);
    ctab_keep[program] = copy;
    if (data) *data = copy;
    if (out_size) *out_size = n;
    return 1;
}

void void_shaderlib_representative(void_shader_view *out)
{
    memset(out, 0, sizeof *out);
    out->kind = VOID_SHADER_HIT;
    out->translated = 0;
    out->glsl = builtin_glsl;
    out->glsl_len = (uint32_t)sizeof builtin_glsl;
    out->spirv_mod = 0xffffffffu;
    out->spirv = void_fill_frag_spv;
    out->spirv_words = void_fill_frag_spv_words;
#ifndef VOID_ANDROID_APP
    out->bytecode = builtin_bc;
    out->bytecode_len = (uint32_t)sizeof builtin_bc;
#else
    ensure_native_standins();
    out->bytecode = builtin_tok;
    out->bytecode_len = 32;
#endif
    out->stage = 1;
    out->material = VOID_BUILTIN_BC_MATERIAL;
    out->program = -1;
    fill_from_glsl(builtin_glsl, out->fill);
}

static void drop_mapping(uint8_t *base, size_t sz, int mapped)
{
    if (!base) return;
#ifdef __ANDROID__
    if (mapped) munmap(base, sz);
    else
#endif
        free(base);
}

static int adopt(uint8_t *base, size_t sz, int mapped, uint8_t *mapping, size_t map_len)
{
    int native;
    if (!base || sz < 64) { drop_mapping(mapping ? mapping : base, mapping ? map_len : sz, mapped); return -1; }
    native = memcmp(base, "VSLN", 4) == 0;
    if (!native && memcmp(base, "VSLB", 4) != 0) {
        drop_mapping(mapping ? mapping : base, mapping ? map_len : sz, mapped);
        return -1;
    }
    lib_base = base;
    lib_size = sz;
    lib_mapped = mapped;
    map_base = mapping;
    map_size = map_len;
    lib_native = native;
    if (ru32(4) != (native ? 2u : 1u)) { void_shaderlib_close(); return -1; }
    ident_count = ru32(8);
    prog_count = ru32(12);
    bc_count = ru32(16);
    err_count = ru32(20);
    ident_off = ru32(24);
    prog_off = ru32(28);
    bc_off = ru32(32);
    err_off = ru32(36);
    family_count = ru32(48);
    family_off = ru32(52);
    if (native) {
        mod_count = ru32(56);
        mod_off = ru32(60);
    }
    if (!table_fits(ident_off, ident_count, 16u) || !table_fits(prog_off, prog_count, prog_stride()) ||
        !table_fits(bc_off, bc_count, 16u) || !table_fits(err_off, err_count, 16u) ||
        !table_fits(family_off, family_count, 16u) ||
        (native && !table_fits(mod_off, mod_count, 16u))) {
        void_shaderlib_close();
        return -1;
    }
    if (native && prog_count) {
        uint32_t i;
        if ((size_t)prog_count > SIZE_MAX / 32u) { void_shaderlib_close(); return -1; }
        tokens = (uint8_t *)malloc((size_t)prog_count * 32u);
        if (!tokens) { void_shaderlib_close(); return -1; }
        for (i = 0; i < prog_count; ++i)
            void_shader_token_write(tokens + i * 32u, ru64(prog_off + i * 64u), i, (int)ru32(prog_off + i * 64u + 28u));
    }
    lib_gen = ++lib_gen_serial;
    autoload_failed = 0;
    return 0;
}

int void_shaderlib_open(const char *path)
{
    void_shaderlib_close();
    if (!path || !path[0]) return -1;
    return void_shaderlib_open_span(path, 0, 0);
}

int void_shaderlib_open_span(const char *path, uint64_t offset, uint64_t length)
{
    uint8_t *base = NULL;
    size_t sz = 0;
    void_shaderlib_close();
    if (!path || !path[0]) return -1;
#ifdef __ANDROID__
    /* A private copy of the library is hundreds of megabytes of anonymous
     * memory. On a 3 GB phone that gets the foreground process killed while
     * a location is loading. A read-only mapping stays file-backed. The APK
     * asset is ZIP_STORED, so the map starts on the page that contains the
     * stored entry and the view begins at the entry's own first byte. */
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd >= 0) {
        struct stat st;
        if (fstat(fd, &st) == 0 && st.st_size >= 64) {
            uint64_t file_off = offset;
            uint64_t bytes = length ? length : (uint64_t)st.st_size - file_off;
            long page = sysconf(_SC_PAGESIZE);
            uint64_t align, delta, map_len;
            if (page <= 0) page = 4096;
            if (file_off <= (uint64_t)st.st_size && bytes >= 64 && bytes <= (uint64_t)st.st_size - file_off &&
                bytes <= (uint64_t)SIZE_MAX) {
                align = file_off & ~((uint64_t)page - 1u);
                delta = file_off - align;
                if (bytes > UINT64_MAX - delta) { close(fd); return -1; }
                map_len = bytes + delta;
                if (map_len > (uint64_t)SIZE_MAX) { close(fd); return -1; }
                void *mapped = mmap(NULL, (size_t)map_len, PROT_READ, MAP_PRIVATE, fd, (off_t)align);
                if (mapped != MAP_FAILED) {
                    madvise(mapped, (size_t)map_len, MADV_RANDOM);
                    base = (uint8_t *)mapped + delta;
                    sz = (size_t)bytes;
                    lib_mapped = 1;
                    close(fd);
                    return adopt(base, sz, 1, (uint8_t *)mapped, (size_t)map_len);
                }
            }
        }
        close(fd);
    }
#else
    (void)offset;
    (void)length;
#endif
    {
        FILE *f = fopen(path, "rb");
        long file_sz;
        if (!f) return -1;
        if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return -1; }
        file_sz = ftell(f);
        if (file_sz < 64) { fclose(f); return -1; }
        if (offset > (uint64_t)file_sz) { fclose(f); return -1; }
        if (!length) {
            if ((uint64_t)file_sz - offset < 64) { fclose(f); return -1; }
            length = (uint64_t)file_sz - offset;
        }
        if (length < 64 || length > (uint64_t)file_sz - offset || length > (uint64_t)SIZE_MAX) { fclose(f); return -1; }
        if (fseek(f, (long)offset, SEEK_SET) != 0) { fclose(f); return -1; }
        base = (uint8_t *)malloc((size_t)length);
        if (!base) { fclose(f); return -1; }
        if (fread(base, 1, (size_t)length, f) != (size_t)length) { free(base); fclose(f); return -1; }
        fclose(f);
        sz = (size_t)length;
    }
    return adopt(base, sz, 0, NULL, 0);
}

void void_shaderlib_close(void)
{
    release_glsl();
    release_spirv();
    release_ctab();
    free(tokens);
    tokens = NULL;
    if (lib_base) drop_mapping(map_base ? map_base : lib_base, map_base ? map_size : lib_size, lib_mapped);
    lib_base = NULL;
    lib_size = 0;
    lib_mapped = 0;
    map_base = NULL;
    map_size = 0;
    lib_native = 0;
    lib_gen = 0;
    ident_count = prog_count = bc_count = err_count = family_count = mod_count = 0;
    family_off = mod_off = 0;
}

int void_shaderlib_is_mapped(void) { return lib_mapped; }

static int read_map(const char *map_path, char *apk, size_t apk_cap, uint64_t *offset, uint64_t *length)
{
    FILE *f = fopen(map_path, "rb");
    char line[1200];
    int saw_off = 0, saw_len = 0, saw_path = 0;
    if (!f) return 0;
    apk[0] = 0;
    while (fgets(line, sizeof line, f)) {
        if (!strncmp(line, "offset=", 7)) { *offset = strtoull(line + 7, NULL, 10); saw_off = 1; }
        else if (!strncmp(line, "length=", 7)) { *length = strtoull(line + 7, NULL, 10); saw_len = 1; }
        else if (!strncmp(line, "apk=", 4)) {
            size_t n = strcspn(line + 4, "\r\n");
            if (n >= apk_cap) n = apk_cap - 1;
            memcpy(apk, line + 4, n);
            apk[n] = 0;
            saw_path = apk[0] != 0;
        }
    }
    fclose(f);
    return saw_off && saw_len && saw_path && *length >= 64;
}

int void_shaderlib_autoload(const char *packaged_dir)
{
    if (lib_base) return 0;
    if (autoload_failed) return -1;
    const char *env = getenv("VOID_SHADERLIB");
    /* Tests point VOID_SHADERLIB at a VSLB fixture or a VSLN library. */
    if (env && env[0] && void_shaderlib_open(env) == 0) return 0;
    if (packaged_dir && packaged_dir[0]) {
        char path[1200], apk[1100];
        uint64_t offset = 0, length = 0;
        /* files/shadercache is not created. The map and the library are siblings. */
        if (void_shader_sibling_path(packaged_dir, "void_shaderlib.map", path, sizeof path) == 0 &&
            read_map(path, apk, sizeof apk, &offset, &length) &&
            void_shaderlib_open_span(apk, offset, length) == 0 && lib_native) return 0;
        void_shaderlib_close();
        if (void_shader_sibling_path(packaged_dir, "void_shaderlib.bin", path, sizeof path) == 0 &&
            void_shaderlib_open(path) == 0) {
            if (lib_native) return 0;
            void_shaderlib_close();
            void_log("[d3dx] refusing bytecode shader library");
        }
    }
    autoload_failed = 1;
    return -1;
}

static int ident_index(uint64_t key)
{
    uint32_t lo = 0, hi = ident_count;
    while (lo < hi) {
        uint32_t mid = lo + (hi - lo) / 2u;
        uint64_t k = ru64(ident_off + mid * 16u);
        if (k < key) lo = mid + 1u;
        else if (k > key) hi = mid;
        else return (int)mid;
    }
    return -1;
}

static int bc_index(uint64_t key)
{
    uint32_t lo = 0, hi = bc_count;
    while (lo < hi) {
        uint32_t mid = lo + (hi - lo) / 2u;
        uint64_t k = ru64(bc_off + mid * 16u);
        if (k < key) lo = mid + 1u;
        else if (k > key) hi = mid;
        else return (int)mid;
    }
    return -1;
}

int void_shaderlib_image_ref(const void *bytes, uint32_t size, uint64_t *material, uint32_t *program, int *stage)
{
    uint64_t mat = 0;
    uint32_t st = 0, prog = 0;
    if (!void_shader_image_ref_read(bytes, size, &mat, &st)) return 0;
    if (!lib_native || !lib_base) return 0;
    if (!void_shader_image_ref_find_material(lib_base + bc_off, bc_count, mat, st, &prog)) return 0;
    if (prog >= prog_count) return 0;
    if (material) *material = mat;
    if (program) *program = prog;
    if (stage) *stage = (int)st;
    return 1;
}

static int material_program(uint64_t material)
{
    int row;
    if (!material) return -1;
    if (lib_native) {
        row = bc_index(material);
        if (row < 0) return -1;
        return (int)ru32(bc_off + (uint32_t)row * 16u + 8u);
    }
    for (uint32_t i = 0; i < prog_count; ++i)
        if (ru64(prog_off + i * 80u) == material) return (int)i;
    return -1;
}

uint32_t void_shaderlib_input_semantics(const void *token, uint32_t size, uint32_t (*out)[2])
{
    uint64_t material;
    uint32_t program;
    int stage;
    if (!lib_native || !void_shader_token_read(token, size, &material, &program, &stage)) return 0;
    if (program >= prog_count || ru64(prog_off + program * 64u) != material) {
        int found = material_program(material);
        if (found < 0 || (uint32_t)found >= prog_count) return 0;
        program = (uint32_t)found;
    }
    uint32_t row = prog_off + program * 64u;
    if (ru32(row + 28u) != (uint32_t)stage) return 0;
    const uint8_t *bytes;
    uint32_t length;
    void_reflect reflect;
    if (!module_raw(ru32(row + 16u), 3u, &bytes, &length) || !length ||
        !decode_reflect((uint32_t)(bytes - lib_base), length, &reflect)) return 0;
    uint32_t count = 0;
    for (int i = 0; i < reflect.attribute_count; ++i) {
        const void_attribute *attr = &reflect.attributes[i];
        /* MojoShader includes system inputs such as vFace with usage UNKNOWN. */
        if (attr->usage < 0) continue;
        if (out) {
            out[count][0] = (uint32_t)attr->usage;
            out[count][1] = (uint32_t)attr->index;
        }
        ++count;
    }
    return count;
}

/* Binary search of the sorted (family, stage) table. No program scan. */
static int family_program(uint64_t family, int stage)
{
    if (!lib_base || !family_count) return -1;
    uint32_t lo = 0, hi = family_count;
    uint32_t want = (uint32_t)stage;
    while (lo < hi) {
        uint32_t mid = lo + (hi - lo) / 2u;
        uint32_t off = family_off + mid * 16u;
        uint64_t key = ru64(off);
        uint32_t st = ru32(off + 12u);
        if (key < family || (key == family && st < want)) lo = mid + 1u;
        else if (key > family || st > want) hi = mid;
        else return (int)ru32(off + 8u);
    }
    return -1;
}

static void load_error(uint32_t index, void_shader_view *out)
{
    uint32_t off = err_off + index * 16u;
    uint32_t text_off = ru32(off), text_len = ru32(off + 4);
    out->kind = VOID_SHADER_ERROR;
    out->error_hr = ru32(off + 8);
    out->error = NULL;
    out->error_len = 0;
    out->error_text[0] = 0;
    if (text_len && in_file(text_off, text_len)) {
        out->error = (const char *)(lib_base + text_off);
        out->error_len = text_len;
        uint32_t n = text_len;
        if (n >= sizeof out->error_text) n = (uint32_t)sizeof out->error_text - 1u;
        memcpy(out->error_text, lib_base + text_off, n);
        out->error_text[n] = 0;
    }
}

int void_shaderlib_find(uint64_t identity, uint64_t material, void_shader_view *out)
{
    memset(out, 0, sizeof *out);
    out->program = -1;
    out->identity = identity;
    out->translated = (int)translated_count;
    int row = lib_base ? ident_index(identity) : -1;
    if (row >= 0) {
        uint32_t flags = ru32(ident_off + (uint32_t)row * 16u + 12u);
        uint32_t program = ru32(ident_off + (uint32_t)row * 16u + 8u);
        if (flags & 1u) {
            if (program < err_count) load_error(program, out);
            else out->kind = VOID_SHADER_ERROR;
            out->program = -1;
            return 1;
        }
        if (load_program(program, out)) {
            out->kind = VOID_SHADER_HIT;
            out->identity = identity;
            return 1;
        }
    }
    int same = material_program(material);
    if (same >= 0 && load_program((uint32_t)same, out)) {
        out->kind = VOID_SHADER_STANDIN;
        out->identity = identity;
        ++miss_count;
        return 1;
    }
    void_shaderlib_representative(out);
    out->kind = VOID_SHADER_STANDIN;
    out->identity = identity;
    ++miss_count;
    return 1;
}

int void_shaderlib_find_family(uint64_t identity, uint64_t family, int stage, void_shader_view *out)
{
    memset(out, 0, sizeof *out);
    out->program = -1;
    out->identity = identity;
    out->translated = (int)translated_count;
    int row = lib_base ? ident_index(identity) : -1;
    if (row >= 0) {
        uint32_t flags = ru32(ident_off + (uint32_t)row * 16u + 12u);
        uint32_t program = ru32(ident_off + (uint32_t)row * 16u + 8u);
        if (flags & 1u) {
            if (program < err_count) load_error(program, out);
            else out->kind = VOID_SHADER_ERROR;
            out->program = -1;
            return 1;
        }
        if (load_program(program, out)) {
            out->kind = VOID_SHADER_HIT;
            out->identity = identity;
            return 1;
        }
    }
    int program = family_program(family, stage);
    if (program >= 0 && load_program((uint32_t)program, out) && out->stage == stage &&
        out->bytecode && out->bytecode_len) {
        out->kind = VOID_SHADER_STANDIN;
        out->identity = identity;
        ++miss_count;
        return 1;
    }
    out->kind = VOID_SHADER_STANDIN;
    out->bytecode = NULL;
    out->absent = lib_base && row < 0 && program < 0;
    out->bytecode_len = 0;
    out->program = -1;
    out->identity = identity;
    ++miss_count;
    return 0;
}

int void_shaderlib_find_stage(uint64_t identity, int stage, void_shader_view *out)
{
    (void)stage;
    /* Identity only. A miss stays the representative. There is no scan and
     * no first-of-stage program. Family stand-ins go through find_family. */
    void_shaderlib_find(identity, 0, out);
    return 1;
}

int void_shaderlib_find_bytecode(const void *bytecode, uint32_t size, void_shader_view *out)
{
    memset(out, 0, sizeof *out);
    out->translated = (int)translated_count;
    uint64_t token_material = 0;
    uint32_t token_program = 0;
    uint64_t image_material = 0;
    uint32_t image_program = 0;
    int image_stage = 0;
    if (void_shaderlib_image_ref(bytecode, size, &image_material, &image_program, &image_stage) &&
        load_program(image_program, out) && out->material == image_material && out->stage == image_stage) {
        out->kind = VOID_SHADER_HIT;
        return 1;
    }
    if (void_shader_token_read(bytecode, size, &token_material, &token_program, NULL)) {
        if (token_program != 0xffffffffu && token_program < prog_count &&
            load_program(token_program, out) && out->material == token_material) {
            out->kind = VOID_SHADER_HIT;
            return 1;
        }
        int same = material_program(token_material);
        if (same >= 0 && load_program((uint32_t)same, out)) {
            out->kind = VOID_SHADER_HIT;
            return 1;
        }
    }
    int cover = void_cover_kind(bytecode, size);
    if (cover >= 0) {
        fill_cover(out, cover);
        out->translated = (int)translated_count;
        return 1;
    }
    if (void_shader_is_builtin_bc(bytecode, size)) {
        void_shaderlib_representative(out);
        return 1;
    }
    uint64_t key = void_shader_bytecode_key(bytecode, size);
    int row = lib_base ? bc_index(key) : -1;
    if (row >= 0) {
        uint32_t program = ru32(bc_off + (uint32_t)row * 16u + 8u);
        if (load_program(program, out)) {
            out->kind = VOID_SHADER_HIT;
            return 1;
        }
    }
    void_shaderlib_representative(out);
    out->kind = VOID_SHADER_STANDIN;
    ++miss_count;
    return 1;
}

uint32_t void_shaderlib_translated(void) { return translated_count; }
uint32_t void_shaderlib_miss_count(void) { return miss_count; }
void void_shaderlib_reset_stats(void) { miss_count = 0; }
uint32_t void_shaderlib_identity_count(void) { return ident_count; }

uint64_t void_shaderlib_identity_at(uint32_t index)
{
    if (index >= ident_count) return 0;
    return ru64(ident_off + index * 16u);
}

uint32_t void_shaderlib_program_count(void) { return prog_count; }

uint32_t void_shaderlib_family_count(void) { return family_count; }

uint64_t void_shaderlib_program_material(uint32_t index)
{
    if (index >= prog_count) return 0;
    return ru64(prog_off + index * prog_stride());
}

int void_shaderlib_program_ok(uint32_t index)
{
    void_shader_view view;
    memset(&view, 0, sizeof view);
    if (!load_program(index, &view)) return 0;
    if (!view.glsl || view.glsl_len < 2 || !view.spirv || view.spirv_words < 5) return 0;
    if (view.spirv[0] != 0x07230203u) return 0;
    if (!strstr(view.glsl, "void main")) return 0;
    /* The origin vertex and flat fill fragments are placeholders, not a
     * translated 2008/2009 shader. The fill constant itself is not. */
    if (strstr(view.glsl, "void_fill.x - void_fill.x")) return 0;
    if (strstr(view.glsl, "o = void_fill")) return 0;
    return 1;
}

int void_shaderlib_program_fill_spirv(uint32_t index)
{
    void_shader_view view;
    memset(&view, 0, sizeof view);
    if (!load_program(index, &view) || !view.spirv) return 0;
    if (view.spirv_words != void_fill_frag_spv_words) return 0;
    return memcmp(view.spirv, void_fill_frag_spv, void_fill_frag_spv_words * 4u) == 0;
}
