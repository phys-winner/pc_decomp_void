"""Drive the Android GLES and Vulkan draw bodies to a filled image.

The sources are compiled with __ANDROID__, so d3d_gl_draw and d3d_vk_draw are
the device functions. GLES runs on the desktop GL driver through EGL, and
Vulkan records into the headless image when there is no ANativeWindow.
"""
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
NDK = Path(os.environ.get("ANDROID_NDK", Path.home() / "AppData/Local/Android/Sdk/ndk/27.2.12479018"))
SYSROOT = NDK / "toolchains/llvm/prebuilt/windows-x86_64/sysroot/usr/include"
NM = NDK / "toolchains/llvm/prebuilt/windows-x86_64/bin/llvm-nm.exe"
ZIG = shutil.which("zig")
SIZE = 128

SOURCES = [
    "d3d9_draw.c",
    "d3d9_vk.c",
    "d3d9_vk_modules.c",
    "d3d9_gl.c",
    "d3d9_ff.c",
    "d3d9_shader.c",
    "shader_warm.c",
    "d3d9_resource.c",
    "void_vk.c",
    "void_draw.c",
    "void_shaderlib.c",
]

WIN_EGL = r"""
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <EGL/egl.h>
#include <stdio.h>

static HWND egl_hwnd;
static HDC egl_dc;
static HGLRC egl_rc;
static int egl_ready;

static int egl_boot(void)
{
    WNDCLASSA wc;
    PIXELFORMATDESCRIPTOR pfd;
    int fmt;
    if (egl_ready) return 1;
    memset(&wc, 0, sizeof wc);
    wc.lpfnWndProc = DefWindowProcA;
    wc.hInstance = GetModuleHandleA(NULL);
    wc.lpszClassName = "void-egl";
    RegisterClassA(&wc);
    egl_hwnd = CreateWindowA("void-egl", "void", WS_POPUP, 0, 0, 16, 16, NULL, NULL, wc.hInstance, NULL);
    if (!egl_hwnd) return 0;
    egl_dc = GetDC(egl_hwnd);
    memset(&pfd, 0, sizeof pfd);
    pfd.nSize = sizeof pfd;
    pfd.nVersion = 1;
    pfd.dwFlags = PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL | PFD_DOUBLEBUFFER;
    pfd.iPixelType = PFD_TYPE_RGBA;
    pfd.cColorBits = 32;
    pfd.cDepthBits = 24;
    pfd.iLayerType = PFD_MAIN_PLANE;
    fmt = ChoosePixelFormat(egl_dc, &pfd);
    if (!fmt || !SetPixelFormat(egl_dc, fmt, &pfd)) return 0;
    egl_rc = wglCreateContext(egl_dc);
    if (!egl_rc || !wglMakeCurrent(egl_dc, egl_rc)) return 0;
    egl_ready = 1;
    return 1;
}

EGLAPI EGLDisplay EGLAPIENTRY eglGetDisplay(EGLNativeDisplayType display)
{
    (void)display;
    return (EGLDisplay)1;
}

EGLAPI EGLBoolean EGLAPIENTRY eglInitialize(EGLDisplay dpy, EGLint *major, EGLint *minor)
{
    (void)dpy;
    if (!egl_boot()) return EGL_FALSE;
    if (major) *major = 1;
    if (minor) *minor = 5;
    return EGL_TRUE;
}

EGLAPI EGLBoolean EGLAPIENTRY eglChooseConfig(EGLDisplay dpy, const EGLint *attrib_list,
    EGLConfig *configs, EGLint config_size, EGLint *num_config)
{
    (void)dpy; (void)attrib_list; (void)config_size;
    if (configs) configs[0] = (EGLConfig)1;
    if (num_config) *num_config = 1;
    return EGL_TRUE;
}

EGLAPI EGLContext EGLAPIENTRY eglCreateContext(EGLDisplay dpy, EGLConfig config,
    EGLContext share, const EGLint *attrib_list)
{
    (void)dpy; (void)config; (void)share; (void)attrib_list;
    return (EGLContext)egl_rc;
}

EGLAPI EGLSurface EGLAPIENTRY eglCreatePbufferSurface(EGLDisplay dpy, EGLConfig config, const EGLint *attrib_list)
{
    (void)dpy; (void)config; (void)attrib_list;
    return (EGLSurface)1;
}

EGLAPI EGLSurface EGLAPIENTRY eglCreateWindowSurface(EGLDisplay dpy, EGLConfig config,
    EGLNativeWindowType win, const EGLint *attrib_list)
{
    (void)dpy; (void)config; (void)win; (void)attrib_list;
    return EGL_NO_SURFACE;
}

EGLAPI EGLBoolean EGLAPIENTRY eglMakeCurrent(EGLDisplay dpy, EGLSurface draw, EGLSurface read, EGLContext ctx)
{
    (void)dpy; (void)draw; (void)read; (void)ctx;
    if (!egl_rc) return EGL_FALSE;
    return wglMakeCurrent(egl_dc, egl_rc) ? EGL_TRUE : EGL_FALSE;
}

EGLAPI EGLBoolean EGLAPIENTRY eglSwapBuffers(EGLDisplay dpy, EGLSurface surface)
{
    (void)dpy; (void)surface;
    return EGL_TRUE;
}

EGLAPI EGLBoolean EGLAPIENTRY eglSwapInterval(EGLDisplay dpy, EGLint interval)
{
    (void)dpy; (void)interval;
    return EGL_TRUE;
}

EGLAPI EGLBoolean EGLAPIENTRY eglQuerySurface(EGLDisplay dpy, EGLSurface surface, EGLint attribute, EGLint *value)
{
    (void)dpy; (void)surface;
    if (!value) return EGL_FALSE;
    if (attribute == EGL_WIDTH) { *value = 16; return EGL_TRUE; }
    if (attribute == EGL_HEIGHT) { *value = 16; return EGL_TRUE; }
    return EGL_FALSE;
}

EGLAPI EGLint EGLAPIENTRY eglGetError(void) { return EGL_SUCCESS; }

EGLAPI __eglMustCastToProperFunctionPointerType EGLAPIENTRY eglGetProcAddress(const char *procname)
{
    PROC p = wglGetProcAddress(procname);
    if (!p) p = GetProcAddress(GetModuleHandleA("opengl32.dll"), procname);
    return (__eglMustCastToProperFunctionPointerType)p;
}

EGLAPI EGLBoolean EGLAPIENTRY eglDestroySurface(EGLDisplay dpy, EGLSurface surface)
{
    (void)dpy; (void)surface;
    return EGL_TRUE;
}

EGLAPI EGLBoolean EGLAPIENTRY eglDestroyContext(EGLDisplay dpy, EGLContext ctx)
{
    (void)dpy; (void)ctx;
    return EGL_TRUE;
}

EGLAPI EGLBoolean EGLAPIENTRY eglTerminate(EGLDisplay dpy)
{
    (void)dpy;
    return EGL_TRUE;
}
"""

HARNESS = r"""
#include "d3d9_internal.h"
#include "d3d9_draw.h"
#include "void_draw.h"
#include "void_vk.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <stdarg.h>
#include <pthread.h>

uint32_t g_eax, g_ecx, g_edx, g_esp, g_ebx, g_esi, g_edi, g_ebp;
uint32_t g_flag_k, g_flag_a, g_flag_b, g_flag_cf;
double g_st[8];
int g_fp_top;
uint16_t g_fpu_cw;
uint32_t g_icall_trace[128];
uint32_t g_icall_from[128];
uint32_t g_icall_trace_idx;
uint32_t g_cur_func;
static uint8_t guest_buf[1 << 20];
uint8_t *void_test_guest = guest_buf;
d3d_device *g_d3d_device;

void void_log(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    vprintf(fmt, ap);
    printf("\n");
    va_end(ap);
}

void *void_android_window(void) { return NULL; }
void *void_android_window_current(uint32_t *serial, int wait) { (void)wait; if (serial) *serial = 0; return NULL; }
void void_android_window_ack(uint32_t serial) { (void)serial; }
int32_t ANativeWindow_getWidth(void *window) { (void)window; return 0; }
int32_t ANativeWindow_getHeight(void *window) { (void)window; return 0; }

int void_test_pthread_create(pthread_t *thread, const pthread_attr_t *attr, void *(*start)(void *), void *arg)
{
    (void)thread; (void)attr; (void)start; (void)arg;
    return -1;
}

uint64_t void_monotonic_ns(void) { return 0; }
const char *void_d3dx_packaged_cache_dir(void) { return ""; }
const char *void_data_dir(void) { return ""; }
uint32_t void_hud_state(uint32_t *frame) { if (frame) *frame = 0; return 0; }
void void_hud_present(uint32_t draws) { (void)draws; }

static void identity(float *m)
{
    memset(m, 0, 64);
    m[0] = m[5] = m[10] = m[15] = 1.f;
}

static void prepare(d3d_device *dev, d3d_surface *bb, d3d_format *fmt, d3d_decl *decl)
{
    memset(dev, 0, sizeof *dev);
    memset(bb, 0, sizeof *bb);
    memset(fmt, 0, sizeof *fmt);
    memset(decl, 0, sizeof *decl);
    fmt->internal = GL_RGBA8;
    fmt->render_target = 1;
    fmt->swizzle[0] = GL_RED;
    fmt->swizzle[1] = GL_GREEN;
    fmt->swizzle[2] = GL_BLUE;
    fmt->swizzle[3] = GL_ALPHA;
    bb->fmt = fmt;
    bb->width = bb->height = bb->gw = bb->gh = SIZE_PX;
    bb->usage = D3DUSAGE_RENDERTARGET;
    dev->backbuffer = bb;
    dev->rt[0] = bb;
    dev->fbo_dirty = 1;
    dev->st.viewport[2] = SIZE_PX;
    dev->st.viewport[3] = SIZE_PX;
    dev->st.viewport_z[0] = 0.f;
    dev->st.viewport_z[1] = 1.f;
    dev->st.rs[168] = 0xFu;
    dev->st.rs[22] = 1;
    decl->count = 1;
    decl->elements[0].type = 3;
    decl->elements[0].usage = 0;
    dev->st.decl = decl;
    identity(dev->st.transforms[256]);
    identity(dev->st.transforms[2]);
    identity(dev->st.transforms[3]);
    g_d3d_device = dev;
}

static void clear_texture(GLuint tex)
{
    GLuint fbo = 0;
    glGenFramebuffers(1, &fbo);
    glBindFramebuffer(GL_FRAMEBUFFER, fbo);
    glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, tex, 0);
    glViewport(0, 0, SIZE_PX, SIZE_PX);
    glClearColor(0.f, 0.f, 0.f, 1.f);
    glColorMask(GL_TRUE, GL_TRUE, GL_TRUE, GL_TRUE);
    glClear(GL_COLOR_BUFFER_BIT);
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
    glDeleteFramebuffers(1, &fbo);
}

static int write_ppm(const char *path, const uint8_t *rgba, uint32_t w, uint32_t h)
{
    FILE *f = fopen(path, "wb");
    uint32_t i, n = 0;
    if (!f) return -1;
    fprintf(f, "P6\n%u %u\n255\n", w, h);
    for (i = 0; i < w * h; ++i) {
        fwrite(rgba + i * 4, 1, 3, f);
        if (rgba[i * 4] || rgba[i * 4 + 1] || rgba[i * 4 + 2]) ++n;
    }
    fclose(f);
    return (int)n;
}

static const float VERTS[] = {
    -1.f, -1.f, 0.f, 1.f,
     3.f, -1.f, 0.f, 1.f,
    -1.f,  3.f, 0.f, 1.f,
};

static d3d_shader scene_vs, scene_ps;
static float scene_fill[4];

static int spirv_ok(const void_shader_view *view)
{
    return view->spirv && view->spirv_words > 200 && view->spirv[0] == 0x07230203u;
}

static int glsl_scene_vs(const char *glsl)
{
    if (!glsl) return 0;
    if (!strstr(glsl, "out highp vec4 io_5_0;")) return 0;
    if (!strstr(glsl, "in vec4 vs_v0;")) return 0;
    if (!strstr(glsl, "gl_Position.y = gl_Position.y * vpFlip;")) return 0;
    if (strstr(glsl, "uniform sampler") || strstr(glsl, "void_fill.x - void_fill.x")) return 0;
    return 1;
}

static int glsl_scene_ps(const char *glsl)
{
    const char *in0, *in1;
    if (!glsl || !strstr(glsl, "in highp vec4 io_5_0;")) return 0;
    if (!strstr(glsl, "-ps_c0.w + ps_v0.x") || !strstr(glsl, "ps_oC0.xyz")) return 0;
    if (strstr(glsl, "uniform sampler") || strstr(glsl, "o = void_fill")) return 0;
    in0 = strstr(glsl, "in highp vec4 io_");
    in1 = in0 ? strstr(in0 + 1, "in highp vec4 io_") : NULL;
    return in1 == NULL;
}

static int has_position(const void_shader_view *view)
{
    int a;
    for (a = 0; a < view->reflect.attribute_count; ++a)
        if (view->reflect.attributes[a].usage == 0) return 1;
    return 0;
}

static void take_shader(d3d_shader *dst, const void_shader_view *view, int pixel)
{
    memset(dst, 0, sizeof *dst);
    dst->pixel = pixel;
    dst->spirv = view->spirv;
    dst->spirv_words = view->spirv_words;
    dst->reflect = view->reflect;
    dst->source = (char *)view->glsl;
}

/* The first packed vertex stage that transforms a position into clip space and
 * writes that position out as io_5_0, with the first pixel stage that shades
 * from only that varying. Both are preconverted SPIR-V. */
static int bind_scene(const char *library)
{
    void_shader_view rep, view;
    uint32_t n, i;
    uint64_t vs_mat = 0, ps_mat = 0;
    if (!library || void_shaderlib_open(library) != 0) return 0;
    void_shaderlib_representative(&rep);
    memcpy(scene_fill, rep.fill, sizeof scene_fill);
    n = void_shaderlib_program_count();
    for (i = 0; i < n && (!vs_mat || !ps_mat); ++i) {
        uint64_t material = void_shaderlib_program_material(i);
        if (!material) continue;
        void_shaderlib_find(0xA11CE5E1ull, material, &view);
        if (!spirv_ok(&view)) continue;
        if (!vs_mat && view.stage == 0 && has_position(&view) && glsl_scene_vs(view.glsl))
            vs_mat = material;
        if (!ps_mat && view.stage == 1 && glsl_scene_ps(view.glsl))
            ps_mat = material;
    }
    if (!vs_mat || !ps_mat) return 0;
    void_shaderlib_find(0xA11CE5E1ull, vs_mat, &view);
    if (view.stage != 0 || !spirv_ok(&view)) return 0;
    take_shader(&scene_vs, &view, 0);
    printf("scene_vs_words=%u\n", view.spirv_words);
    printf("scene_vs_stage=%d\n", view.stage);
    void_shaderlib_find(0xA11CE5E1ull, ps_mat, &view);
    if (view.stage != 1 || !spirv_ok(&view)) return 0;
    take_shader(&scene_ps, &view, 1);
    printf("scene_words=%u\n", view.spirv_words);
    printf("scene_stage=%d\n", view.stage);
    return 1;
}

static int draw_triangle(d3d_device *dev, d3d_shader *vs, d3d_shader *ps)
{
    return d3d_draw_selected(dev, vs, ps, 4, 0, 3, 1, 0, 0, 0, 0, VERTS, 16, NULL, 0);
}

int main(int argc, char **argv)
{
    d3d_device dev;
    d3d_surface bb;
    d3d_format fmt;
    d3d_decl decl;
    char err[180];
    char path[512];
    uint32_t g0, v0, pg0, pv0;
    int drew, covered;
    uint8_t *px = NULL;
    uint32_t w = 0, h = 0;
    const char *dir = argc > 1 ? argv[1] : ".";
    err[0] = 0;
    prepare(&dev, &bb, &fmt, &decl);
    if (!bind_scene(argc > 2 ? argv[2] : NULL)) { printf("scene_ready=0\n"); return 1; }
    printf("scene_ready=1\n");
    dev.st.vs_f[0][0] = 1.f;
    dev.st.vs_f[1][1] = 1.f;
    dev.st.vs_f[2][2] = 1.f;
    dev.st.vs_f[3][3] = 1.f;
    dev.st.ps_f[0][0] = 0.85f;
    dev.st.ps_f[0][1] = 0.22f;
    dev.st.ps_f[0][2] = 0.12f;
    dev.st.ps_f[0][3] = 0.f;
    if (void_draw_select("gles", err, sizeof err) != 0) { printf("select_gles=%s\n", err); return 1; }
    if (!d3d_gl_init()) { printf("gles_init=0\n"); return 1; }
    glGenTextures(1, &bb.gl);
    glBindTexture(GL_TEXTURE_2D, bb.gl);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, SIZE_PX, SIZE_PX, 0, GL_RGBA, GL_UNSIGNED_BYTE, NULL);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    clear_texture(bb.gl);
    dev.fbo_dirty = 1;
    g0 = d3d_gl_draw_total();
    v0 = d3d_vk_draw_total();
    pg0 = d3d_gl_present_total();
    pv0 = void_vk_present_calls;
    drew = draw_triangle(&dev, NULL, NULL);
    printf("gles_drew=%d\n", drew);
    printf("gles_gl_delta=%u\n", d3d_gl_draw_total() - g0);
    printf("gles_vk_delta=%u\n", d3d_vk_draw_total() - v0);
    d3d_present_selected(&dev, SIZE_PX, SIZE_PX, dev.frame);
    printf("gles_present_gl=%u\n", d3d_gl_present_total() - pg0);
    printf("gles_present_vk=%u\n", void_vk_present_calls - pv0);
    if (d3d_gl_read_presented(&px, &w, &h) != 0 || !px) { printf("gles_read=0\n"); return 1; }
    snprintf(path, sizeof path, "%s/gles.ppm", dir);
    covered = write_ppm(path, px, w, h);
    printf("gles_wh=%ux%u\n", w, h);
    printf("gles_fill=%.3f\n", w && h ? (double)covered / (double)(w * h) : 0.0);
    free(px);
    err[0] = 0;
    if (void_draw_select("vulkan", err, sizeof err) != 0) { printf("select_vulkan=%s\n", err); return 1; }
    g0 = d3d_gl_draw_total();
    v0 = d3d_vk_draw_total();
    pg0 = d3d_gl_present_total();
    pv0 = void_vk_present_calls;
    drew = draw_triangle(&dev, &scene_vs, &scene_ps);
    printf("vulkan_drew=%d\n", drew);
    printf("vulkan_gl_delta=%u\n", d3d_gl_draw_total() - g0);
    printf("vulkan_vk_delta=%u\n", d3d_vk_draw_total() - v0);
    d3d_present_selected(&dev, SIZE_PX, SIZE_PX, dev.frame);
    printf("vulkan_present_gl=%u\n", d3d_gl_present_total() - pg0);
    printf("vulkan_present_vk=%u\n", void_vk_present_calls - pv0);
    px = (uint8_t *)malloc((size_t)SIZE_PX * SIZE_PX * 4u);
    if (!px || void_vk_read_rgba(px, &w, &h) != 0) { printf("vulkan_read=0\n"); return 1; }
    snprintf(path, sizeof path, "%s/vulkan.ppm", dir);
    covered = write_ppm(path, px, w, h);
    printf("vulkan_wh=%ux%u\n", w, h);
    printf("vulkan_fill=%.3f\n", w && h ? (double)covered / (double)(w * h) : 0.0);
    printf("headless=%d\n", void_vk_is_headless());
    if (w && h) {
        uint32_t cx = w / 2u, cy = h / 2u, at = (cy * w + cx) * 4u;
        int fr = (int)(scene_fill[0] * 255.f + 0.5f);
        int fg = (int)(scene_fill[1] * 255.f + 0.5f);
        int fb = (int)(scene_fill[2] * 255.f + 0.5f);
        int dr = (int)px[at] - fr, dg = (int)px[at + 1] - fg, db = (int)px[at + 2] - fb;
        if (dr < 0) dr = -dr;
        if (dg < 0) dg = -dg;
        if (db < 0) db = -db;
        printf("vulkan_pix=%u,%u,%u\n", px[at], px[at + 1], px[at + 2]);
        printf("vulkan_fill_shader=%d\n", dr <= 2 && dg <= 2 && db <= 2);
        {
            uint32_t samples[4][2] = { {2, 2}, {w - 3, 2}, {2, h - 3}, {w - 3, h - 3} };
            uint8_t first[3];
            int s, flat = 1;
            for (s = 0; s < 4; ++s) {
                uint32_t p = (samples[s][1] * w + samples[s][0]) * 4u;
                if (s == 0) memcpy(first, px + p, 3);
                else if (memcmp(first, px + p, 3) != 0) flat = 0;
            }
            printf("vulkan_flat=%d\n", flat);
        }
    }
    free(px);
    return 0;
}
""".replace("SIZE_PX", str(SIZE))

RECOMP = r"""
#ifndef RECOMP_TYPES_H
#define RECOMP_TYPES_H
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <math.h>
#define VOID_HIDDEN
#define RECOMP_WEAK
#define RECOMP_MEM_QUAL
typedef struct recomp_ehframe recomp_ehframe_t;
typedef union {
    float f32[4];
    double f64[2];
    uint64_t u64[2];
    uint32_t u32[4];
    int32_t i32[4];
    uint16_t u16[8];
    int16_t i16[8];
    uint8_t u8[16];
} xmm_t;
extern uint32_t g_eax, g_ecx, g_edx, g_esp, g_ebx, g_esi, g_edi, g_ebp;
extern uint32_t g_flag_k, g_flag_a, g_flag_b, g_flag_cf;
extern double g_st[8];
extern int g_fp_top;
extern uint16_t g_fpu_cw;
extern uint8_t *void_test_guest;
#define ICALL_TRACE_SIZE 128
extern uint32_t g_icall_trace[ICALL_TRACE_SIZE];
extern uint32_t g_icall_from[ICALL_TRACE_SIZE];
extern uint32_t g_icall_trace_idx;
extern uint32_t g_cur_func;
/* windows.h defines GPTR as a GlobalAlloc flag. The guest pointer wins. */
#undef GPTR
#undef ADDR
#define ADDR(va) ((void *)(void_test_guest + (uint32_t)(va)))
#define GPTR(va) ADDR(va)
#define MEM32(addr) (*(uint32_t *)ADDR(addr))
#define MEM16(addr) (*(uint16_t *)ADDR(addr))
#define MEM8(addr) (*(uint8_t *)ADDR(addr))
#endif
"""

DIRENT = r"""
#pragma once
typedef struct DIR DIR;
struct dirent { char d_name[256]; };
DIR *opendir(const char *name);
struct dirent *readdir(DIR *dir);
int closedir(DIR *dir);
"""

DIRENT_C = r"""
#include "dirent.h"
DIR *opendir(const char *name) { (void)name; return 0; }
struct dirent *readdir(DIR *dir) { (void)dir; return 0; }
int closedir(DIR *dir) { (void)dir; return 0; }
int access(const char *path, int mode) { (void)path; (void)mode; return -1; }
int lstat(const char *path, void *st) { (void)path; (void)st; return -1; }
"""

UNISTD = r"""
#pragma once
#include <stddef.h>
#include <stdio.h>
#include <sys/stat.h>
#ifndef F_OK
#define F_OK 0
#endif
int access(const char *path, int mode);
int lstat(const char *path, struct stat *st);
#include <stdlib.h>
#define _SC_PAGESIZE 1
static inline int setenv(const char *name, const char *value, int overwrite)
{
    return !overwrite && getenv(name) ? 0 : _putenv_s(name, value);
}
static inline long sysconf(int name)
{
    SYSTEM_INFO info;
    if (name != _SC_PAGESIZE) return -1;
    GetSystemInfo(&info);
    return info.dwPageSize;
}
"""

NATIVE = r"""
#pragma once
#include <stdint.h>
typedef struct ANativeWindow ANativeWindow;
int32_t ANativeWindow_getWidth(ANativeWindow *window);
int32_t ANativeWindow_getHeight(ANativeWindow *window);
"""


def run(cmd):
    result = subprocess.run(cmd, text=True, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError("$ " + " ".join(cmd) + "\n" + result.stdout + result.stderr)
    return result


def ensure_links(inc: Path) -> None:
    inc.mkdir(parents=True, exist_ok=True)
    (inc / "recomp_types.h").write_text(RECOMP, encoding="utf-8")
    (inc / "dirent.h").write_text(DIRENT, encoding="utf-8")
    (inc / "unistd.h").write_text(UNISTD, encoding="utf-8")
    posix_sys = inc / "sys"
    posix_sys.mkdir(exist_ok=True)
    (posix_sys / "sysmacros.h").write_text(
        "#pragma once\n#define major(dev) ((unsigned int)(dev) >> 8)\n"
        "#define minor(dev) ((unsigned int)(dev) & 255u)\n", encoding="utf-8")
    (posix_sys / "system_properties.h").write_text(
        "#pragma once\n#define PROP_VALUE_MAX 92\n"
        "static inline int __system_property_get(const char *key, char *value) "
        "{ (void)key; *value = 0; return 0; }\n", encoding="utf-8")
    (inc / "dlfcn.h").write_text(
        "#pragma once\n#include <windows.h>\n#include <string.h>\n"
        "#define RTLD_NOW 0\n#define RTLD_LOCAL 0\n#define RTLD_GLOBAL 0\n"
        "static inline void *dlopen(const char *path, int flags) "
        "{ (void)flags; return LoadLibraryA(!strcmp(path, \"libvulkan.so\") ? \"vulkan-1.dll\" : path); }\n"
        "static inline void *dlsym(void *handle, const char *name) "
        "{ return (void *)GetProcAddress((HMODULE)handle, name); }\n"
        "static inline const char *dlerror(void) { return \"Windows DLL load failed\"; }\n", encoding="utf-8")
    android = inc / "android"
    android.mkdir(exist_ok=True)
    (android / "native_window.h").write_text(NATIVE, encoding="utf-8")
    khr = inc / "KHR"
    if khr.is_junction():
        subprocess.run(["cmd", "/c", "rmdir", str(khr)], check=True, capture_output=True)
    khr.mkdir(exist_ok=True)
    real_khr = (SYSROOT / "KHR" / "khrplatform.h").as_posix()
    (khr / "khrplatform.h").write_text(
        "#ifndef VOID_KHR_WRAP\n#define VOID_KHR_WRAP\n"
        "#include \"%s\"\n"
        "#undef KHRONOS_APICALL\n#define KHRONOS_APICALL\n#endif\n" % real_khr,
        encoding="utf-8",
    )
    for name in ("GLES3", "GLES2", "EGL", "vulkan", "vk_video"):
        link = inc / name
        target = SYSROOT / name
        if link.exists():
            continue
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def prototypes(names: set[str]) -> dict[str, tuple[str, str]]:
    found = {}
    pattern = re.compile(
        r"GL_APICALL\s+(.*?)\s*GL_APIENTRY\s+(gl[A-Za-z0-9_]+)\s*\((.*?)\)\s*;",
        re.S,
    )
    for header in ("GLES2/gl2.h", "GLES3/gl3.h", "GLES2/gl2ext.h", "GLES3/gl32.h"):
        text = (SYSROOT / header).read_text(encoding="utf-8", errors="replace")
        for ret, name, args in pattern.findall(text):
            if name in names and name not in found:
                found[name] = (ret.strip(), " ".join(args.split()))
    return found


def split_args(args: str) -> list[str]:
    parts = []
    depth = 0
    current = []
    for ch in args:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def call_name(part: str, index: int) -> str:
    keywords = {
        "const", "unsigned", "signed", "int", "char", "short", "long", "float", "double",
        "void", "struct", "enum", "volatile", "restrict", "GLenum",
    }
    idents = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", part)
    for ident in reversed(idents):
        if ident in keywords or ident.startswith(("GL", "EGL", "KHR")):
            continue
        return ident
    return "a%d" % index


def write_trampolines(path: Path, names: list[str]) -> None:
    specs = prototypes(set(names))
    missing = [name for name in names if name not in specs]
    if missing:
        raise RuntimeError("no GLES prototype for " + ", ".join(missing))
    lines = [
        "#include <GLES3/gl32.h>",
        "#include <GLES2/gl2ext.h>",
        "#define WIN32_LEAN_AND_MEAN",
        "#include <windows.h>",
    ]
    for name in names:
        ret, args = specs[name]
        decl_args = []
        call_args = []
        if args.strip() not in ("", "void"):
            for i, part in enumerate(split_args(args)):
                decl_args.append(part)
                call_args.append(call_name(part, i))
        arg_text = ", ".join(decl_args) if decl_args else "void"
        call_text = ", ".join(call_args)
        lines.append("typedef %s (GL_APIENTRY *p_%s_t)(%s);" % (ret, name, arg_text))
        lines.append("static p_%s_t p_%s;" % (name, name))
        lines.append("GL_APICALL %s GL_APIENTRY %s(%s)" % (ret, name, arg_text))
        lines.append("{")
        lines.append("    if (!p_%s) {" % name)
        lines.append('        p_%s = (p_%s_t)wglGetProcAddress("%s");' % (name, name, name))
        lines.append('        if (!p_%s) p_%s = (p_%s_t)GetProcAddress(GetModuleHandleA("opengl32.dll"), "%s");' % (name, name, name, name))
        lines.append("    }")
        if ret.strip() == "void":
            lines.append("    if (p_%s) p_%s(%s);" % (name, name, call_text))
        else:
            lines.append("    return p_%s(%s);" % (name, call_text))
        lines.append("}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def undefined_symbols(log: str) -> list[str]:
    names = []
    for line in log.splitlines():
        for marker in ("undefined hidden symbol:", "undefined symbol:"):
            if marker in line:
                name = line.split(marker, 1)[1].strip().split()[0]
                if name.startswith("_"):
                    name = name[1:]
                names.append(name)
    return names


def write_stubs(path: Path, symbols: list[str]) -> None:
    lines = ["#include <stddef.h>", "#include <stdint.h>"]
    for name in symbols:
        if not name.replace("_", "").isalnum():
            continue
        lines.append(
            "__attribute__((aligned(16))) void *%s(void *a, void *b, void *c, void *d, void *e, void *f, void *g, void *h)"
            "{ (void)a;(void)b;(void)c;(void)d;(void)e;(void)f;(void)g;(void)h; return 0; }" % name
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build(out: Path) -> Path:
    if not ZIG:
        raise SystemExit("zig is required on PATH")
    sys.path.insert(0, str(ROOT / "tools"))
    from build_android import launcher_native
    from build_ff_spirv import generate

    spirv_header = generate(NDK)
    out.mkdir(parents=True, exist_ok=True)
    inc = out / "inc"
    ensure_links(inc)
    (out / "harness.c").write_text(HARNESS, encoding="utf-8")
    (out / "win_egl.c").write_text(WIN_EGL, encoding="utf-8")
    (out / "dirent_stub.c").write_text(DIRENT_C, encoding="utf-8")
    posix = inc / "win_posix.h"
    posix.write_text(
        "#ifndef VOID_TEST_WIN_POSIX_H\n#define VOID_TEST_WIN_POSIX_H\n"
        "#ifdef _WIN32\n#ifndef WIN32_LEAN_AND_MEAN\n#define WIN32_LEAN_AND_MEAN\n#endif\n"
        "#include <windows.h>\n#include <direct.h>\n#include <sys/stat.h>\n#undef mkdir\n"
        "#define mkdir(path, mode) _mkdir(path)\n#endif\n#endif\n",
        encoding="utf-8",
    )
    zig_base = [
        "-target", "x86_64-windows-gnu", "-std=gnu11", "-O0", "-w",
        "-D__ANDROID__", "-DVOID_ANDROID_APP", "-D_GNU_SOURCE", "-DVOID_KHR_LOCAL", "-DVOID_WIN_GPTR=1",
        "-include", str(posix),
        "-I" + str(inc), "-I" + str(ROOT / "android/host"), "-I" + str(ROOT / "android/runtime"),
        "-I" + launcher_native(), "-I" + str(spirv_header.parent),
    ]
    stamp = out / "flags.txt"
    if stamp.is_file() and stamp.read_text(encoding="utf-8") != " ".join(zig_base):
        for obj in out.glob("*.o"):
            obj.unlink()
    stamp.write_text(" ".join(zig_base), encoding="utf-8")
    units = [("harness.c", out / "harness.c"), ("win_egl.c", out / "win_egl.c"),
             ("dirent_stub.c", out / "dirent_stub.c")]
    units += [(name, ROOT / "android/host" / name) for name in SOURCES]
    objects = []
    for name, source in units:
        obj = out / (Path(name).stem + ".o")
        unit_flags = list(zig_base)
        if Path(name).name == "shader_warm.c":
            unit_flags.append("-Dpthread_create=void_test_pthread_create")
        if Path(name).name == "void_shaderlib.c":
            unit_flags = [flag for flag in unit_flags if flag != "-D__ANDROID__"]
        modified = max(source.stat().st_mtime, spirv_header.stat().st_mtime) if name in {"d3d9_vk.c", "void_vk.c"} else source.stat().st_mtime
        if not obj.is_file() or obj.stat().st_mtime < modified or (
            Path(name).name == "shader_warm.c" and not (out / "shader_warm.pthread").is_file()
        ):
            run([str(ZIG), "cc", *unit_flags, "-c", str(source), "-o", str(obj)])
            if Path(name).name == "shader_warm.c":
                (out / "shader_warm.pthread").write_text("1", encoding="utf-8")
        objects.append(obj)
    exe = out / "android-draw.exe"
    stubs = out / "stubs.c"
    tramp = out / "gles_fwd.c"
    known = []
    gl_names = []
    log = ""
    for _ in range(16):
        extra = []
        if known:
            write_stubs(stubs, known)
            stub_obj = out / "stubs.o"
            run([str(ZIG), "cc", *zig_base, "-c", str(stubs), "-o", str(stub_obj)])
            extra.append(stub_obj)
        if gl_names:
            write_trampolines(tramp, gl_names)
            tramp_obj = out / "gles_fwd.o"
            run([str(ZIG), "cc", *zig_base, "-c", str(tramp), "-o", str(tramp_obj)])
            extra.append(tramp_obj)
        cmd = [str(ZIG), "cc", "-target", "x86_64-windows-gnu", "-o", str(exe),
               *[str(obj) for obj in objects], *[str(obj) for obj in extra],
               "-lopengl32", "-lgdi32", "-luser32", r"C:\Windows\System32\vulkan-1.dll"]
        linked = subprocess.run(cmd, text=True, capture_output=True)
        log = linked.stdout + linked.stderr
        if linked.returncode == 0:
            (out / "link.log").write_text(log, encoding="utf-8")
            return exe
        fresh = [name for name in undefined_symbols(log) if name not in known and name not in gl_names]
        if not fresh:
            (out / "link.log").write_text(log, encoding="utf-8")
            raise RuntimeError(log[-5000:])
        for name in fresh:
            if name.startswith("gl"):
                gl_names.append(name)
            elif name.startswith("vk") or name.startswith("egl") or name.startswith("wgl"):
                (out / "link.log").write_text(log, encoding="utf-8")
                raise RuntimeError("unresolved driver symbol %s\n%s" % (name, log[-3000:]))
            else:
                known.append(name)
    raise RuntimeError(log[-5000:])


def object_report(out: Path) -> str:
    lines = []
    for filename, name in (
        ("d3d9_gl.o", "d3d_gl_draw"),
        ("d3d9_gl.o", "glDrawArrays"),
        ("d3d9_vk.o", "d3d_vk_draw"),
        ("void_vk.o", "void_vk_present"),
        ("d3d9_draw.o", "d3d_draw_selected"),
    ):
        result = subprocess.run([str(NM), str(out / filename)], text=True, capture_output=True)
        kind = "missing"
        for line in result.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[-1] == name and parts[-2] in ("T", "t", "U", "D", "d", "B", "b", "C", "W"):
                kind = parts[-2]
        lines.append("nm_%s_%s=%s" % (filename[:-2], name, kind))
    blob = (out / "android-draw.exe").read_bytes()
    lines.append("bin_dxvk=%d" % (1 if b"dxvk" in blob.lower() else 0))
    lines.append("bin_vk_draws=%d" % (1 if b"[vk] draws " in blob else 0))
    return "\n".join(lines) + "\n"


def image_fill(data: bytes) -> float:
    header, _, body = data.partition(b"\n")
    assert header == b"P6"
    dims, _, body = body.partition(b"\n")
    w, h = dims.split()
    _max, _, body = body.partition(b"\n")
    count = int(w) * int(h)
    assert len(body) == count * 3
    filled = sum(1 for i in range(count) if body[i * 3] or body[i * 3 + 1] or body[i * 3 + 2])
    return filled / count


def check(text: str, report: str, gles: bytes, vulkan: bytes) -> None:
    values = {}
    for line in (report + text).splitlines():
        if "=" in line and not line.startswith("$"):
            key, value = line.split("=", 1)
            values[key] = value
    assert values["gles_drew"] == "1"
    assert values["gles_gl_delta"] == "1"
    assert values["gles_vk_delta"] == "0"
    assert values["gles_present_gl"] == "1"
    assert values["gles_present_vk"] == "0"
    assert values["vulkan_drew"] == "1"
    assert values["vulkan_gl_delta"] == "0"
    assert values["vulkan_vk_delta"] == "1"
    assert values["vulkan_present_gl"] == "0"
    assert values["vulkan_present_vk"] == "1"
    assert values["headless"] == "1"
    assert values["scene_ready"] == "1"
    assert values["scene_vs_stage"] == "0"
    assert values["scene_stage"] == "1"
    assert int(values["scene_vs_words"]) > 200
    assert int(values["scene_words"]) > 200
    assert values["vulkan_fill_shader"] == "0"
    assert values["vulkan_flat"] == "0"
    assert values["vulkan_pix"] != "64,127,191"
    assert values["vulkan_pix"] != "235,203,127"
    assert float(values["gles_fill"]) >= 0.90
    assert float(values["vulkan_fill"]) >= 0.90
    assert image_fill(gles) >= 0.90
    assert image_fill(vulkan) >= 0.90
    assert gles != vulkan
    assert values["nm_d3d9_gl_d3d_gl_draw"] in ("T", "t")
    assert values["nm_d3d9_gl_glDrawArrays"] == "U"
    assert values["nm_d3d9_vk_d3d_vk_draw"] in ("T", "t")
    assert values["nm_void_vk_void_vk_present"] in ("T", "t")
    assert values["nm_d3d9_draw_d3d_draw_selected"] in ("T", "t")
    assert values["bin_dxvk"] == "0"
    assert values["bin_vk_draws"] == "1"


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build" / "android-draw-test"
    exe = build(out)
    report = object_report(out)
    first_dir = out / "run1"
    second_dir = out / "run2"
    first_dir.mkdir(parents=True, exist_ok=True)
    second_dir.mkdir(parents=True, exist_ok=True)
    library = ROOT / "build/shaderlib/void_shaderlib_native.bin"
    if not library.is_file():
        raise SystemExit("missing %s" % library)
    first = subprocess.run([str(exe), str(first_dir), str(library)], text=True, capture_output=True)
    second = subprocess.run([str(exe), str(second_dir), str(library)], text=True, capture_output=True)
    (out / "run1.txt").write_text(report + first.stdout + first.stderr, encoding="utf-8")
    (out / "run2.txt").write_text(report + second.stdout + second.stderr, encoding="utf-8")
    if first.returncode != 0:
        raise SystemExit(first.stdout + first.stderr)
    if second.returncode != 0:
        raise SystemExit(second.stdout + second.stderr)
    if first.stdout != second.stdout:
        raise SystemExit("runs differ")
    gles = (first_dir / "gles.ppm").read_bytes()
    vulkan = (first_dir / "vulkan.ppm").read_bytes()
    assert gles == (second_dir / "gles.ppm").read_bytes()
    assert vulkan == (second_dir / "vulkan.ppm").read_bytes()
    check(first.stdout, report, gles, vulkan)
    print(report + first.stdout, end="")
    print("PASS: shipped GLES and Vulkan draws filled both images")


if __name__ == "__main__":
    main()
