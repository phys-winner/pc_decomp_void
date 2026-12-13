/* Covering stand-in. Desktop fixtures still recognise the old 20-byte
 * bytecode. Android ships a native token instead: those bytes are SM3. */
#ifndef VOID_COVER_H
#define VOID_COVER_H

#include <stdint.h>
#include <string.h>

#define VOID_COVER_VS_MATERIAL 0x8b39c0fa66caae5cull
#define VOID_COVER_PS_MATERIAL 0xc5e63e338770109aull

#ifndef VOID_ANDROID_APP
static const uint8_t void_cover_vs_bc[20] = {
    0x00, 0x03, 0xFE, 0xFF, 0xFE, 0xFF, 0x02, 0x00, 0x53, 0x54, 0x4E, 0x44,
    0x01, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0x00, 0x00
};
static const uint8_t void_cover_ps_bc[20] = {
    0x00, 0x03, 0xFF, 0xFF, 0xFE, 0xFF, 0x02, 0x00, 0x53, 0x54, 0x4E, 0x44,
    0x02, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0x00, 0x00
};

static inline const uint8_t *void_shaderlib_cover_bytecode(int pixel, uint32_t *size)
{
    if (size) *size = 20;
    return pixel ? void_cover_ps_bc : void_cover_vs_bc;
}

/* 0 vertex, 1 pixel, -1 something else. */
static inline int void_cover_kind(const void *bytecode, uint32_t size)
{
    if (!bytecode || size != 20) return -1;
    if (!memcmp(bytecode, void_cover_vs_bc, 20)) return 0;
    if (!memcmp(bytecode, void_cover_ps_bc, 20)) return 1;
    return -1;
}
#else
static inline const uint8_t *void_shaderlib_cover_bytecode(int pixel, uint32_t *size)
{
    (void)pixel;
    if (size) *size = 0;
    return NULL;
}

static inline int void_cover_kind(const void *bytecode, uint32_t size)
{
    const uint8_t *p = (const uint8_t *)bytecode;
    uint32_t w0, w2, w3, w4, w5, w7;
    uint64_t material;
    if (!p || size != 32) return -1;
    memcpy(&w0, p, 4);
    memcpy(&w2, p + 8, 4);
    memcpy(&w3, p + 12, 4);
    memcpy(&w4, p + 16, 4);
    memcpy(&w5, p + 20, 4);
    memcpy(&w7, p + 28, 4);
    if (w0 != 0x4B545356u || w2 != 0x31745376u || w7 != 0x0000FFFFu) return -1;
    material = (uint64_t)w4 | ((uint64_t)w5 << 32);
    if (material == VOID_COVER_VS_MATERIAL && w3 == 0) return 0;
    if (material == VOID_COVER_PS_MATERIAL && w3 == 1) return 1;
    return -1;
}
#endif

#endif
