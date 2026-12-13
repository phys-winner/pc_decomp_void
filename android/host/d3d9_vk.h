/* Vulkan scene records. The selected backend is the only one that draws.
 * Present samples the Vulkan backbuffer; it does not copy a GLES image. */
#ifndef D3D9_VK_H
#define D3D9_VK_H

#include <stddef.h>
#include <stdint.h>

/* A draw with vertices is recorded. A missing stage uses the fixed-function stand-in. */
static inline int d3d_vk_draw_accepted(uint32_t vertex_count)
{
    return vertex_count != 0;
}

static inline int d3d_vk_use_fallback(const uint32_t *spv, uint32_t words)
{
    return !spv || words < 5 || spv[0] != 0x07230203u;
}

/* Guest clear rects are in the same pixel space as the viewport. Empty after
 * the clamp is not recorded. */
static inline int d3d_vk_clip_clear_rect(int x1, int y1, int x2, int y2,
    int vx, int vy, int vx2, int vy2, int *ox1, int *oy1, int *ox2, int *oy2)
{
    if (x1 < vx) x1 = vx;
    if (y1 < vy) y1 = vy;
    if (x2 > vx2) x2 = vx2;
    if (y2 > vy2) y2 = vy2;
    if (ox1) *ox1 = x1;
    if (oy1) *oy1 = y1;
    if (ox2) *ox2 = x2;
    if (oy2) *oy2 = y2;
    return x2 > x1 && y2 > y1;
}

typedef struct d3d_device d3d_device;
typedef struct d3d_surface d3d_surface;
typedef struct d3d_texture d3d_texture;
typedef struct d3d_buffer d3d_buffer;
typedef struct d3d_shader d3d_shader;

void d3d_vk_frame_reset(void);
int d3d_vk_draw(d3d_device *d, d3d_shader *vs, d3d_shader *ps, uint32_t primitive,
    uint32_t start_vertex, uint32_t vertex_count, int indexed, uint32_t base_vertex,
    uint32_t start_index, const void *up_vertices, uint32_t up_stride,
    const void *up_indices, int up_index32);
void d3d_vk_clear(d3d_device *d, uint32_t count, uint32_t rects, uint32_t flags,
    uint32_t color, float z, uint32_t stencil);
void d3d_vk_blit(d3d_surface *src, const uint32_t *sr, d3d_surface *dst, const uint32_t *dr,
    uint32_t filter);
void d3d_vk_fill(d3d_surface *dst, const uint32_t *rect, uint32_t color);
void d3d_vk_upload(d3d_texture *t, uint32_t face, uint32_t level, uint32_t x, uint32_t y,
    uint32_t w, uint32_t h, const void *data, uint32_t pitch, int compressed);
/* A whole level in the texture's block format (BC1-3, ETC2 RGB/RGBA, ASTC 4x4). */
void d3d_vk_upload_blocks(d3d_texture *t, uint32_t face, uint32_t level, const void *blocks, size_t bytes);
/* Levels below 0 filtered from level 0 (not for block formats). */
void d3d_vk_generate_mips(d3d_texture *t);
/* A swapchain view that is about to be destroyed: its framebuffers go first. */
void d3d_vk_forget_view(void *view);
void d3d_vk_forget_surface(d3d_surface *s);
void d3d_vk_forget_texture(d3d_texture *t);
/* A vertex or index buffer that goes away: its Vulkan mirror is retired. */
void d3d_vk_forget_buffer(d3d_buffer *b);
int d3d_vk_present(uint32_t width, uint32_t height, char *error, size_t error_n);
uint32_t d3d_vk_draw_total(void);
uint32_t d3d_vk_take_frame_draws(void);

#endif
