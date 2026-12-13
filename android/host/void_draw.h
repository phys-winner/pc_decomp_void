/* Native draw backends. A backend that cannot start is reported; nothing
 * silently draws through another backend. */
#ifndef VOID_DRAW_H
#define VOID_DRAW_H

#include <stddef.h>
#include <stdint.h>

int void_draw_select(const char *backend, char *error, size_t error_n);
const char *void_draw_backend(void);
/* The launcher's renderer id as given: gles, vulkan, turnip or panvk. */
const char *void_draw_mode(void);
int void_draw_is_vulkan(void);

/* Headless frame: every pixel comes from the representative program's own
 * bytes (GLSL ES for gles, SPIR-V for vulkan). Returns 0 on a filled image. */
int void_draw_frame(const char *backend, int width, int height, uint8_t *rgba, char *error, size_t error_n);

void void_draw_set_cache_dir(const char *dir);
const char *void_draw_cache_dir(void);
/* Writes the driver-cache file for the active backend. 0 on a non-empty file. */
int void_draw_note_presented(const char *backend, uint32_t width, uint32_t height);
int void_draw_cache_exists(const char *backend);

const char *void_draw_last_present(void);

/* Headless pixels for a draw the selected backend accepted. 96 by 54 RGBA.
 * A copy returns 0. The device build does not call this from Present. */
#define VOID_DRAW_RASTER_W 96
#define VOID_DRAW_RASTER_H 54
void void_draw_raster_accepted(uint32_t vertex_count);
/* RGBA read back from the selected backend's own framebuffer. */
void void_draw_store_gpu_frame(const uint8_t *rgba, uint32_t width, uint32_t height);
int void_draw_raster_is_gpu(void);
int void_draw_copy_raster(uint8_t *rgba, uint32_t *width, uint32_t *height);

/* Device swapchain. 0 when the backend presented, -1 when it could not. */
extern uint32_t void_vk_present_calls;
int void_vk_present(uint32_t width, uint32_t height, char *error, size_t error_n);

#endif
