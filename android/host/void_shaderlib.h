/* Preconverted shader library. Lookups never translate bytecode. */
#ifndef VOID_SHADERLIB_H
#define VOID_SHADERLIB_H

#include <stddef.h>
#include <stdint.h>
#include "void_cover.h"

#define VOID_SHADER_HIT 1
#define VOID_SHADER_STANDIN 0
#define VOID_SHADER_ERROR (-1)

#define VOID_UNIFORM_FLOAT 0
#define VOID_UNIFORM_INT 1
#define VOID_UNIFORM_BOOL 2

#define VOID_FNV_OFFSET 0xCBF29CE484222325ull

typedef struct void_uniform {
    int32_t type;
    int32_t index;
    int32_t array_count;
    int32_t constant;
} void_uniform;

typedef struct void_attribute {
    int32_t usage;
    int32_t index;
    char name[64];
} void_attribute;

typedef struct void_sampler {
    int32_t type;
    int32_t index;
    char name[64];
} void_sampler;

typedef struct void_reflect {
    int32_t uniform_count;
    int32_t attribute_count;
    int32_t sampler_count;
    void_uniform uniforms[256];
    void_attribute attributes[16];
    void_sampler samplers[16];
} void_reflect;

typedef struct void_shader_view {
    int kind;                 /* HIT, STANDIN, or ERROR */
    int absent;               /* neither requested identity nor family exists in the open library */
    int translated;           /* stays 0: this path does not translate */
    uint64_t identity;
    uint64_t material;
    const char *glsl;
    uint32_t glsl_len;
    const uint32_t *spirv;
    uint32_t spirv_words;
    const uint8_t *bytecode;
    uint32_t bytecode_len;
    void_reflect reflect;
    float fill[4];
    int stage;                /* 0 vertex, 1 pixel */
    uint32_t spirv_mod;       /* library module index, or UINT32_MAX when spirv is immortal */
    uint32_t spirv_gen;       /* library generation that owns spirv_mod */
    uint32_t error_hr;
    const char *error;        /* full recorded compiler text, when kind is ERROR */
    uint32_t error_len;       /* includes the trailing NUL when error is set */
    char error_text[160];
    int program;              /* packed program index, or -1 when unset */
} void_shader_view;

/* Sibling of dir's last component. Lexical only: no filesystem, no realpath,
 * "." and ".." in dir are not resolved. Trailing slashes are stripped first.
 * A relative single component yields name. "/shadercache" yields "/name".
 * "C:\\shadercache" yields "C:\\name". "/", "\\", and a drive root ("C:\\"
 * or "C:") fail. name must be one component, not empty, "." or "..".
 * A result that does not fit fails and clears out[0]. 0 on success. */
static inline int void_shader_sibling_path(const char *dir, const char *name, char *out, size_t cap)
{
    size_t nlen = 0, dlen = 0, slash;
    int drive;
    if (out && cap) out[0] = 0;
    if (!dir || !name || !out || !cap) return -1;
    while (name[nlen]) {
        if (name[nlen] == '/' || name[nlen] == '\\') return -1;
        ++nlen;
    }
    if (!nlen || (nlen == 1 && name[0] == '.') || (nlen == 2 && name[0] == '.' && name[1] == '.')) return -1;
    while (dir[dlen]) ++dlen;
    while (dlen && (dir[dlen - 1] == '/' || dir[dlen - 1] == '\\')) --dlen;
    if (!dlen) return -1;
    drive = dlen == 2 && dir[1] == ':' &&
        ((dir[0] >= 'A' && dir[0] <= 'Z') || (dir[0] >= 'a' && dir[0] <= 'z'));
    slash = dlen;
    while (slash && dir[slash - 1] != '/' && dir[slash - 1] != '\\') --slash;
    if (!slash) {
        if (drive) return -1;
        if (nlen + 1 > cap) return -1;
        memcpy(out, name, nlen + 1);
        return 0;
    }
    if (slash > cap || nlen > cap - slash || cap - slash - nlen < 1) return -1;
    memcpy(out, dir, slash);
    memcpy(out + slash, name, nlen + 1);
    return 0;
}

/* Open VOID_SHADERLIB, or the sibling void_shaderlib.map / void_shaderlib.bin
 * of packaged_dir. That directory itself need not exist. 0 when a library is
 * loaded. A failure sticks until a later open() succeeds. */
int void_shaderlib_autoload(const char *packaged_dir);

uint64_t void_shader_fnv(uint64_t hash, const void *data, size_t size);
uint64_t void_shader_bytecode_key(const void *bytecode, uint32_t size);
/* FNV-1a of profile, function, and source. CRLF/CR fold to LF. Whole lines
 * that contain a scene-axis token are omitted (TotalLights, light vectors,
 * Lightmap, calcFog, and the rest of that list). hdr_enabled stays. Flags
 * are not hashed. The same bytes are hashed by tools/build_shaderlib.py. */
uint64_t void_shader_family_key(const char *profile, const char *function,
    const void *source, uint32_t source_len);

/* 0 on a library that passed its header checks. A later lookup still
 * answers from the built-in representative when this was not called.
 * VSLB returns stored bytecode. VSLN returns a 32-byte native token. */
int void_shaderlib_open(const char *path);
/* Map [offset, offset+length) of path. Android maps that range; it does not
 * copy the library into an anonymous buffer. */
int void_shaderlib_open_span(const char *path, uint64_t offset, uint64_t length);
void void_shaderlib_close(void);
/* 1 when the open library is VSLN. Game autoload refuses VSLB. */
int void_shaderlib_native(void);
/* Bumps when a library is adopted. 0 when none is open. */
uint32_t void_shaderlib_generation(void);
/* Decode one SPIR-V module. The pointer is invalidated by a later decode that
 * reuses its cache slot, and by close. UINT32_MAX and a missing module return 0.
 * words is the decoded length. A mapped raw module's pointer stays put. */
int void_shaderlib_spirv(uint32_t module, const uint32_t **code, uint32_t *words);
/* 1 when these 8 bytes are the historical representative token. The Android
 * binary does not contain that bytecode. */
int void_shader_is_builtin_bc(const void *code, uint32_t size);
/* Stable identity for a library module or an immortal SPIR-V pointer.
 * Library keys set the top bit of *hi so they do not alias a user pointer. */
static inline void void_shader_module_key(uint32_t gen, uint32_t mod, const void *immortal,
    uint32_t *lo, uint32_t *hi)
{
    if (mod != 0xffffffffu) {
        if (lo) *lo = mod;
        if (hi) *hi = gen | 0x80000000u;
        return;
    }
    uint64_t bits = (uint64_t)(uintptr_t)immortal;
    if (lo) *lo = (uint32_t)bits;
    if (hi) *hi = (uint32_t)(bits >> 32);
}
/* Decode mallocs. Tests reject an oversize module before this increments. */
uint32_t void_shaderlib_decode_allocs(void);
void void_shaderlib_reset_decode_allocs(void);

/* Guest token, 32 bytes: 'VSTK', a 5-dword comment, 'vSt1', stage, the
 * FNV-1a of the original bytecode, the program index (or UINT32_MAX), END.
 * It is not SM2/SM3 bytecode and it is not stored in the library. */
int void_shader_token_ok(const void *code, uint32_t size);
void void_shader_token_write(uint8_t out[32], uint64_t material, uint32_t program, int stage);
int void_shader_token_read(const void *code, uint32_t size, uint64_t *material, uint32_t *program, int *stage);
/* 16-byte VISR image reference, possibly zero-padded to the original blob.
 * Resolves through the native material table. 0 when it is not a reference
 * or the library has no row for that material and stage. */
int void_shaderlib_image_ref(const void *bytes, uint32_t size, uint64_t *material, uint32_t *program, int *stage);
/* CTAB payload for a native token (bytes after the fourcc). 0 when it has none. */
int void_shaderlib_ctab(const void *code, uint32_t size, const uint8_t **data, uint32_t *out_size);
/* D3DX input usage/index pairs for a VSTK. Output may be NULL for a count query.
 * The reflection format retains at most 16 attributes. */
uint32_t void_shaderlib_input_semantics(const void *token, uint32_t size, uint32_t (*out)[2]);

void void_shaderlib_representative(void_shader_view *out);
/* GLSL ES for this stage. A stand-in whose packed stage is the other one
 * still returns a compilable shader that carries the same fill constant. */
const char *void_shaderlib_glsl_for(const void_shader_view *view, int pixel);

/* identity miss with a material that names a packed program returns that
 * program as a stand-in. material is the FNV-1a of bytecode, not a family.
 * Any other miss returns the representative program. kind ERROR is a packed
 * compiler failure. */
int void_shaderlib_find(uint64_t identity, uint64_t material, void_shader_view *out);
/* Identity hit and packed error match find() and win over the family row.
 * An identity miss returns the family's packed program for this stage when
 * the library has that row (0 vertex, 1 pixel). No row leaves bytecode empty
 * and returns 0. This does not scan programs and does not use file order. */
int void_shaderlib_find_family(uint64_t identity, uint64_t family, int stage, void_shader_view *out);
/* Identity hit and packed error match find(). An identity miss is the
 * representative program. It does not scan the library. */
int void_shaderlib_find_stage(uint64_t identity, int stage, void_shader_view *out);
int void_shaderlib_find_bytecode(const void *bytecode, uint32_t size, void_shader_view *out);

uint32_t void_shaderlib_translated(void);
uint32_t void_shaderlib_miss_count(void);
void void_shaderlib_reset_stats(void);
uint32_t void_shaderlib_identity_count(void);
/* 1 when the library is a read-only file mapping rather than a private copy. */
int void_shaderlib_is_mapped(void);
uint64_t void_shaderlib_identity_at(uint32_t index);
uint32_t void_shaderlib_program_count(void);
uint32_t void_shaderlib_family_count(void);
int void_shaderlib_program_ok(uint32_t index);
/* 1 when this program's SPIR-V is the representative fill blob. */
int void_shaderlib_program_fill_spirv(uint32_t index);
uint64_t void_shaderlib_program_material(uint32_t index);

#endif
