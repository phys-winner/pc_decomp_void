/* 16-byte native image reference. Replaces one embedded SM2/SM3 program
 * inside a staged PE image. It is not shader bytecode and it is not the
 * 32-byte VSTK guest token.
 *
 * Layout, little-endian, no alignment requirement:
 *   u32 magic    'VISR' (0x52534956). Not an SM version, DXBC, CTAB, or VSTK.
 *   u32 stage    0 vertex, 1 pixel.
 *   u64 material FNV-1a of the original bytecode. The same key is a row in
 *                the VSLN material table (u64 material, u32 program, u32 stage).
 * Bytes after these 16, up to the original blob length, are zeros so the
 * replacement does not spill into the next instruction or relocation.
 *
 * Callers read with memcpy. Do not cast an unaligned guest pointer.
 * This header does not embed SM bytecode.
 */
#ifndef VOID_SHADER_IMAGE_REF_H
#define VOID_SHADER_IMAGE_REF_H

#include <stdint.h>
#include <string.h>

#define VOID_SHADER_IMAGE_REF_MAGIC 0x52534956u
#define VOID_SHADER_IMAGE_REF_SIZE 16u

static inline int void_shader_image_ref_read(const void *bytes, uint32_t size,
    uint64_t *material, uint32_t *stage)
{
    uint32_t magic, st;
    uint64_t mat;
    const uint8_t *p;
    if (!bytes || size < VOID_SHADER_IMAGE_REF_SIZE) return 0;
    p = (const uint8_t *)bytes;
    memcpy(&magic, p, 4);
    memcpy(&st, p + 4, 4);
    memcpy(&mat, p + 8, 8);
    if (magic != VOID_SHADER_IMAGE_REF_MAGIC || st > 1u) return 0;
    if (material) *material = mat;
    if (stage) *stage = st;
    return 1;
}

static inline void void_shader_image_ref_write(void *out, uint32_t stage, uint64_t material)
{
    uint8_t *p = (uint8_t *)out;
    uint32_t magic = VOID_SHADER_IMAGE_REF_MAGIC;
    memcpy(p, &magic, 4);
    memcpy(p + 4, &stage, 4);
    memcpy(p + 8, &material, 8);
}

/* rows: count records of 16 bytes, sorted by material ascending.
 * u64 material, u32 program, u32 stage. Returns 1 only when the key exists
 * and the stored stage is the caller's stage. Module payloads are not read.
 */
static inline int void_shader_image_ref_find_material(const void *rows, uint32_t count,
    uint64_t material, uint32_t stage, uint32_t *program)
{
    const uint8_t *base = (const uint8_t *)rows;
    uint32_t lo = 0, hi = count;
    if (stage > 1u) return 0;
    if (!base && count) return 0;
    while (lo < hi) {
        uint32_t mid = lo + (hi - lo) / 2u;
        uint64_t key;
        const uint8_t *row = base + (size_t)mid * 16u;
        memcpy(&key, row, 8);
        if (key < material) lo = mid + 1u;
        else hi = mid;
    }
    if (lo < count) {
        uint64_t key;
        uint32_t prog, st;
        const uint8_t *row = base + (size_t)lo * 16u;
        memcpy(&key, row, 8);
        memcpy(&prog, row + 8, 4);
        memcpy(&st, row + 12, 4);
        if (key == material && st == stage) {
            if (program) *program = prog;
            return 1;
        }
    }
    return 0;
}

#endif
