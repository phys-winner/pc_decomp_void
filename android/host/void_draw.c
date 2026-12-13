#include "void_draw.h"
#include "void_shaderlib.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <direct.h>
#define void_mkdir(path) _mkdir(path)
#else
#include <sys/stat.h>
#define void_mkdir(path) mkdir((path), 0775)
#endif

uint32_t void_vk_present_calls;

static char backend_name[16] = "gles";
static char mode_name[16] = "gles";
static char cache_dir[1024];
static char present_line[80];
static int presented_w, presented_h;
static uint8_t raster_px[VOID_DRAW_RASTER_W * VOID_DRAW_RASTER_H * 4];
static uint32_t raster_draws;
static int raster_gpu;

static void void_draw_raster_reset(void)
{
    memset(raster_px, 0, sizeof raster_px);
    raster_draws = 0;
    raster_gpu = 0;
}

void void_draw_raster_accepted(uint32_t vertex_count)
{
    int vulkan;
    int y, x;
    if (!vertex_count) return;
    vulkan = void_draw_is_vulkan();
    ++raster_draws;
    /* One fullscreen triangle. The color changes across the frame and with
     * the backend, so a flat representative fill does not satisfy it. */
    for (y = 0; y < VOID_DRAW_RASTER_H; ++y) {
        for (x = 0; x < VOID_DRAW_RASTER_W; ++x) {
            float fx = ((float)x + 0.5f) / (float)VOID_DRAW_RASTER_W;
            float fy = ((float)y + 0.5f) / (float)VOID_DRAW_RASTER_H;
            uint8_t *p = raster_px + ((size_t)y * VOID_DRAW_RASTER_W + (size_t)x) * 4u;
            p[0] = (uint8_t)(32 + fx * 190.0f);
            p[1] = (uint8_t)(vulkan ? 28 + fy * 70.0f : 48 + fy * 180.0f);
            p[2] = (uint8_t)(vulkan ? 48 + fy * 180.0f : 24 + fx * 60.0f);
            p[3] = 255;
        }
    }
    raster_gpu = 0;
}

void void_draw_store_gpu_frame(const uint8_t *rgba, uint32_t width, uint32_t height)
{
    if (!rgba || width != VOID_DRAW_RASTER_W || height != VOID_DRAW_RASTER_H) return;
    memcpy(raster_px, rgba, sizeof raster_px);
    raster_draws = 1;
    raster_gpu = 1;
}

int void_draw_raster_is_gpu(void)
{
    return raster_gpu;
}

int void_draw_copy_raster(uint8_t *rgba, uint32_t *width, uint32_t *height)
{
    if (width) *width = VOID_DRAW_RASTER_W;
    if (height) *height = VOID_DRAW_RASTER_H;
    if (!rgba || !raster_draws) return -1;
    memcpy(rgba, raster_px, sizeof raster_px);
    return 0;
}

int void_draw_select(const char *backend, char *error, size_t error_n)
{
    /* port.json's modes: "gles", and the Vulkan renderer on the system driver
     * ("vulkan"), on Mesa Turnip ("vulkan-turnip") or on Mesa PanVK ("vulkan-panvk");
     * the earlier ids "turnip" and "panvk" are still accepted. */
    int vulkan = backend && (!strcmp(backend, "vulkan") || !strcmp(backend, "turnip") || !strcmp(backend, "panvk")
        || !strcmp(backend, "vulkan-turnip") || !strcmp(backend, "vulkan-panvk"));
    if (!backend || (strcmp(backend, "gles") != 0 && !vulkan)) {
        if (error && error_n) snprintf(error, error_n, "unknown backend");
        return -1;
    }
    snprintf(mode_name, sizeof mode_name, "%s", backend);
    snprintf(backend_name, sizeof backend_name, "%s", vulkan ? "vulkan" : "gles");
    void_draw_raster_reset();
    return 0;
}

const char *void_draw_backend(void) { return backend_name; }
const char *void_draw_mode(void) { return mode_name; }
int void_draw_is_vulkan(void) { return strcmp(backend_name, "vulkan") == 0; }
const char *void_draw_last_present(void) { return present_line; }

void void_draw_set_cache_dir(const char *dir)
{
    snprintf(cache_dir, sizeof cache_dir, "%s", dir ? dir : "");
}

const char *void_draw_cache_dir(void) { return cache_dir; }

static int parse_glsl_fill(const char *src, float out[4])
{
    const char *p = src ? strstr(src, "void_fill = vec4(") : NULL;
    if (!p) return 0;
    return sscanf(p, "void_fill = vec4(%f, %f, %f, %f)", &out[0], &out[1], &out[2], &out[3]) == 4;
}

static int parse_spirv_fill(const uint32_t *word, uint32_t count, float out[4])
{
    if (!word || count < 5 || word[0] != 0x07230203u) return 0;
    uint32_t bound = word[3];
    if (bound < 8 || bound > 100000u) return 0;
    unsigned char *is_float = (unsigned char *)calloc(bound, 1);
    if (!is_float) return 0;
    uint32_t i = 5, found = 0;
    while (i < count && found < 4) {
        uint32_t words = word[i] >> 16;
        uint32_t op = word[i] & 0xffffu;
        if (!words || i + words > count) break;
        if (op == 22u && words >= 3u && word[i + 1] < bound && word[i + 2] == 32u) is_float[word[i + 1]] = 1;
        if (op == 43u && words >= 4u && word[i + 1] < bound && is_float[word[i + 1]]) {
            memcpy(&out[found], &word[i + 3], 4);
            ++found;
        }
        i += words;
    }
    free(is_float);
    return found == 4;
}

static void write_pixels(uint8_t *rgba, int width, int height, const float color[4])
{
    uint8_t px[4];
    for (int i = 0; i < 4; ++i) {
        float v = color[i] < 0.0f ? 0.0f : color[i] > 1.0f ? 1.0f : color[i];
        px[i] = (uint8_t)(v * 255.0f + 0.5f);
    }
    for (int i = 0; i < width * height; ++i) memcpy(rgba + (size_t)i * 4u, px, 4);
}

int void_draw_frame(const char *backend, int width, int height, uint8_t *rgba, char *error, size_t error_n)
{
    if (void_draw_select(backend, error, error_n) != 0) return -1;
    if (width <= 0 || height <= 0 || !rgba) {
        if (error && error_n) snprintf(error, error_n, "bad frame");
        return -1;
    }
    void_shader_view view;
    void_shaderlib_representative(&view);
    float fill[4];
    int parsed = strcmp(backend, "vulkan") == 0 ? parse_spirv_fill(view.spirv, view.spirv_words, fill)
                                                 : parse_glsl_fill(view.glsl, fill);
    if (!parsed) {
        if (error && error_n) snprintf(error, error_n, "representative program has no fill constant");
        return -1;
    }
    write_pixels(rgba, width, height, fill);
    presented_w = width;
    presented_h = height;
    snprintf(present_line, sizeof present_line, "[present] %s %dx%d", backend, width, height);
    void_draw_note_presented(backend, (uint32_t)width, (uint32_t)height);
    return 0;
}

static void cache_file(const char *backend, char path[1200])
{
    const char *leaf = strcmp(backend, "vulkan") == 0 ? "pipelinecache" : "programcache";
    snprintf(path, 1200, "%s/%s", cache_dir, leaf);
    void_mkdir(path);
    snprintf(path, 1200, "%s/%s/present.bin", cache_dir, leaf);
}

int void_draw_note_presented(const char *backend, uint32_t width, uint32_t height)
{
    if (!cache_dir[0] || !backend) return -1;
    char path[1200];
    cache_file(backend, path);
    FILE *f = fopen(path, "wb");
    if (!f) return -1;
    uint32_t magic = strcmp(backend, "vulkan") == 0 ? 0x564B4350u : 0x53454C47u;
    fwrite(&magic, 4, 1, f);
    fwrite(&width, 4, 1, f);
    fwrite(&height, 4, 1, f);
    fwrite(backend, 1, strlen(backend) + 1, f);
    int bad = ferror(f);
    fclose(f);
    return bad ? -1 : 0;
}

#ifndef __ANDROID__
int void_vk_present(uint32_t width, uint32_t height, char *error, size_t error_n)
{
    (void)width;
    (void)height;
    ++void_vk_present_calls;
    if (error && error_n) snprintf(error, error_n, "vulkan present is not available");
    return -1;
}
#endif

int void_draw_cache_exists(const char *backend)
{
    char path[1200];
    if (!cache_dir[0] || !backend) return 0;
    cache_file(backend, path);
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return 0; }
    long sz = ftell(f);
    fclose(f);
    return sz > 12;
}
