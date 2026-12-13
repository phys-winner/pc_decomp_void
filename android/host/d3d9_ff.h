#ifndef D3D9_FF_H
#define D3D9_FF_H

#include <stdint.h>

typedef struct d3d_device d3d_device;

enum { D3D_FF_VARYINGS = 0x3ffu, D3D_FF_OTHER_VARYING = 1u << 31 };

/* std140 blocks for android/shaders/ff.vert and ff.frag. */
typedef struct {
    float wvp[16], world_view[16], viewport[4], half_pixel[4];
    float material[16], ambient[4], light_dir[32], light_diffuse[32], tex_matrix[8][16];
    uint32_t texcoord[8][4], state[4];
} d3d_ff_vs_ubo;

typedef struct {
    float tfactor[4];
    uint32_t state[4], color[8][4], alpha[8][4];
} d3d_ff_ps_ubo;

/* Reserved identity keys in the native shader library. Not family rows. */
/* Above every mask bit. OR-ing the base with a mask aliased two masks. */
#define VOID_FF_VS_KEY 0xF000000000000001ull
#define VOID_FF_PS_BASE 0xF000000000001000ull

/* Bits 8 and 9 carry D3DCOLOR BGRA for COLOR0 and COLOR1. GLES ubyte colours
 * are BGRA. Vulkan B8G8R8A8 already returns RGBA, so only the GLES vertex
 * text swizzles when these bits are set. */
static inline uint32_t d3d_ff_vertex_state0(uint32_t inputs, uint32_t bgra)
{
    return inputs | (bgra << 8);
}

/* Nearest prebuilt mask: color bits kept, texcoords expanded to the covering
 * prefix. Bits the library does not have (including non-prefix holes) set
 * *changed. An exact mask is unchanged. */
static inline uint32_t d3d_ff_mask_prebuilt(uint32_t raw, int *changed)
{
    uint32_t known = raw & D3D_FF_VARYINGS;
    uint32_t tex = known >> 2;
    unsigned n = 0, i;
    uint32_t prefix, out;
    for (i = 0; i < 8; ++i)
        if (tex & (1u << i)) n = i + 1u;
    prefix = n ? ((1u << n) - 1u) : 0u;
    out = (known & 3u) | (prefix << 2);
    if (changed) *changed = out != known || (raw & ~D3D_FF_VARYINGS) != 0;
    return out;
}

uint32_t d3d_ff_varying_mask(const char *source, const char *qualifier);
void d3d_ff_attributes(int *attr_count, int *usage, int *index);
int d3d_ff_vk_vertex(d3d_device *d, d3d_ff_vs_ubo *out);
void d3d_ff_vk_pixel(d3d_device *d, uint32_t available, int vertex_shader_set, d3d_ff_ps_ubo *out);
/* Cleared at the start of a draw. 1 when this draw's fragment half came from the library. */
void d3d_ff_clear_library_pixel(void);
int d3d_ff_library_pixel(void);
void d3d_ff_library_samplers(uint32_t *stage_count, uint32_t *cube_mask);

#endif
