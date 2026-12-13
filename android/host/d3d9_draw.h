/* One selected backend draws and presents. The other is not called. */
#ifndef D3D9_DRAW_H
#define D3D9_DRAW_H

#include "d3d9_vk.h"

/* Shaders the last Draw* entry handed to the selector. */
extern d3d_shader *d3d_draw_last_vs;
extern d3d_shader *d3d_draw_last_ps;

/* Guest stdcall entries. The device and swapchain vtables point here. */
void dev_DrawPrimitive(void);
void dev_DrawIndexedPrimitive(void);
void dev_DrawPrimitiveUP(void);
void dev_DrawIndexedPrimitiveUP(void);
void dev_Present(void);
void sc_Present(void);

int d3d_draw_selected(d3d_device *d, d3d_shader *vs, d3d_shader *ps, uint32_t primitive,
    uint32_t start_vertex, uint32_t vertex_count, uint32_t prim_count, int indexed,
    uint32_t base_vertex, uint32_t start_index, uint32_t min_index, const void *up_vertices,
    uint32_t up_stride, const void *up_indices, int up_index32);
void d3d_present_selected(d3d_device *d, uint32_t width, uint32_t height, uint32_t frame);
void d3d_clear_selected(d3d_device *d, uint32_t count, uint32_t rects, uint32_t flags,
    uint32_t color, float z, uint32_t stencil);
void d3d_blit_selected(d3d_surface *src, const uint32_t *sr, d3d_surface *dst, const uint32_t *dr,
    uint32_t filter);
void d3d_fill_selected(d3d_surface *dst, const uint32_t *rect, uint32_t color);
void d3d_note_vulkan_frame(uint32_t draws);
uint32_t d3d_gl_draw_total(void);
uint32_t d3d_gl_present_total(void);

#endif
