#include "port_adpf.h"
/* Dispatch a D3D9 draw or present to the backend void_draw_select chose. */
#include "d3d9_draw.h"
#include "void_draw.h"

#include "frame_times.h"   /* the shared launcher's native folder (tools/build_android.py) */
#include <stdatomic.h>
#include <time.h>

extern void void_log(const char *fmt, ...);
void void_crash_first_present(void);
extern double void_adpf_frame_limit(void);
/* The renderer failure policy (android_main.c; weak stand-ins in d3d9_gl.c). */
void void_renderer_presented(void);
void void_renderer_qa_frame(void);

/* Intervals between presented frames for the launcher's overlay (FpsOverlay
 * reads them through nativeFrameTimes). Collected only once the overlay has
 * asked: with the counter off nothing is recorded. */
static PortFrameTimes presented_frames = PORT_FRAME_TIMES_INIT;
static _Atomic int frames_wanted;

uint64_t void_frame_times(int32_t *out, size_t length)
{
    atomic_store_explicit(&frames_wanted, 1, memory_order_relaxed);
    return port_frame_times(&presented_frames, out, length);
}

static void frame_presented(void)
{
    void_crash_first_present();
    if (!atomic_load_explicit(&frames_wanted, memory_order_relaxed)) return;
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    port_frame_presented(&presented_frames, (uint64_t)now.tv_sec * 1000000000ull + (uint64_t)now.tv_nsec);
}

d3d_shader *d3d_draw_last_vs;
d3d_shader *d3d_draw_last_ps;

int d3d_gl_draw(d3d_device *d, uint32_t primitive, uint32_t start_vertex, uint32_t vertex_count,
    uint32_t prim_count, int indexed, uint32_t base_vertex, uint32_t start_index, uint32_t min_index,
    const void *up_vertices, uint32_t up_stride, const void *up_indices, int up_index32);
void d3d_gl_present(d3d_device *dev);
void d3d_gl_clear(d3d_device *dev, uint32_t count, uint32_t rects, uint32_t flags, uint32_t color,
    float z, uint32_t stencil);
void d3d_gl_blit(d3d_surface *src, const uint32_t *src_rect, d3d_surface *dst, const uint32_t *dst_rect,
    uint32_t filter);
void d3d_gl_fill(d3d_surface *dst, const uint32_t *rect, uint32_t color);

int d3d_draw_selected(d3d_device *d, d3d_shader *vs, d3d_shader *ps, uint32_t primitive,
    uint32_t start_vertex, uint32_t vertex_count, uint32_t prim_count, int indexed,
    uint32_t base_vertex, uint32_t start_index, uint32_t min_index, const void *up_vertices,
    uint32_t up_stride, const void *up_indices, int up_index32)
{
    int drew;
    d3d_draw_last_vs = vs;
    d3d_draw_last_ps = ps;
    if (void_draw_is_vulkan())
        drew = d3d_vk_draw(d, vs, ps, primitive, start_vertex, vertex_count, indexed, base_vertex,
            start_index, up_vertices, up_stride, up_indices, up_index32);
    else
        drew = d3d_gl_draw(d, primitive, start_vertex, vertex_count, prim_count, indexed, base_vertex,
            start_index, min_index, up_vertices, up_stride, up_indices, up_index32);
#ifndef __ANDROID__
#ifndef VOID_DRAW_PROBE
    /* The probe reads the GLES and Vulkan framebuffers instead of this fill. */
    if (drew > 0 && vertex_count)
        void_draw_raster_accepted(vertex_count);
#endif
#endif
    return drew;
}

void d3d_present_selected(d3d_device *d, uint32_t width, uint32_t height, uint32_t frame)
{
    port_adpf_end();
    if (void_draw_is_vulkan()) {
        d3d_note_vulkan_frame(d3d_vk_take_frame_draws());
        char err[180];
        err[0] = 0;
        if (void_vk_present(width, height, err, sizeof err) != 0) {
            if (frame < 4 || frame % 300u == 0)
                void_log("[present] vulkan refused: %s", err[0] ? err : "unknown");
        } else {
            frame_presented();
            void_renderer_presented();
            void_renderer_qa_frame();
            if (frame < 4 || frame % 300u == 0) void_log("[present] vulkan %ux%u", width, height);
        }
    } else {
        d3d_gl_present(d);
        frame_presented();
        if (frame < 4 || frame % 300u == 0)
            void_log("[present] gles %ux%u", width, height);
        static int gles_cache_noted;
        if (!gles_cache_noted)
            gles_cache_noted = void_draw_note_presented("gles", width, height) == 0;
    }
#ifdef __ANDROID__
    port_adpf_begin(void_adpf_frame_limit());
#endif
}

void d3d_clear_selected(d3d_device *d, uint32_t count, uint32_t rects, uint32_t flags, uint32_t color,
    float z, uint32_t stencil)
{
    if (void_draw_is_vulkan()) d3d_vk_clear(d, count, rects, flags, color, z, stencil);
    else d3d_gl_clear(d, count, rects, flags, color, z, stencil);
}

void d3d_blit_selected(d3d_surface *src, const uint32_t *sr, d3d_surface *dst, const uint32_t *dr,
    uint32_t filter)
{
    if (void_draw_is_vulkan()) d3d_vk_blit(src, sr, dst, dr, filter);
    else d3d_gl_blit(src, sr, dst, dr, filter);
}

void d3d_fill_selected(d3d_surface *dst, const uint32_t *rect, uint32_t color)
{
    if (void_draw_is_vulkan()) d3d_vk_fill(dst, rect, color);
    else d3d_gl_fill(dst, rect, color);
}
