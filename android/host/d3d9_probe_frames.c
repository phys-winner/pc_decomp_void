/* Real OpenGL ES and Vulkan frames for the Windows draw probe.
 * The Android build compiles this file down to a typedef. */
#if !defined(__ANDROID__) && defined(VOID_DRAW_PROBE)

#define VK_NO_PROTOTYPES
#include <vulkan/vulkan_core.h>

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <GL/gl.h>

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "d3d9_probe_frames.h"
#include "void_draw.h"

static const uint32_t probe_vert_spv[] = {
    119734787u, 65536u, 0u, 28u, 0u, 131089u, 1u, 196622u,
    0u, 1u, 458767u, 0u, 18u, 1852399981u, 0u, 9u,
    10u, 262215u, 9u, 11u, 42u, 262215u, 10u, 11u,
    0u, 131091u, 1u, 196641u, 2u, 1u, 196630u, 3u,
    32u, 262167u, 4u, 3u, 4u, 262165u, 5u, 32u,
    1u, 131092u, 6u, 262176u, 7u, 1u, 5u, 262176u,
    8u, 3u, 4u, 262203u, 7u, 9u, 1u, 262203u,
    8u, 10u, 3u, 262187u, 5u, 11u, 0u, 262187u,
    5u, 12u, 1u, 262187u, 5u, 13u, 2u, 262187u,
    3u, 14u, 0u, 262187u, 3u, 15u, 1065353216u, 262187u,
    3u, 16u, 1077936128u, 262187u, 3u, 17u, 3212836864u, 327734u,
    1u, 18u, 0u, 2u, 131320u, 19u, 262205u, 5u,
    20u, 9u, 327850u, 6u, 21u, 20u, 11u, 327850u,
    6u, 22u, 20u, 12u, 393385u, 3u, 23u, 22u,
    16u, 17u, 327846u, 6u, 26u, 21u, 22u, 393385u,
    3u, 25u, 26u, 17u, 16u, 458832u, 4u, 27u,
    23u, 25u, 14u, 15u, 196670u, 10u, 27u, 65789u,
    65592u,
};
static const uint32_t probe_vert_spv_words = 137u;

static const uint32_t probe_vk_frag_spv[] = {
    119734787u, 65536u, 0u, 37u, 0u, 131089u, 1u, 196622u,
    0u, 1u, 458767u, 4u, 11u, 1852399981u, 0u, 8u,
    9u, 196624u, 11u, 7u, 262215u, 8u, 11u, 15u,
    262215u, 9u, 30u, 0u, 131091u, 1u, 196641u, 2u,
    1u, 196630u, 3u, 32u, 262167u, 4u, 3u, 4u,
    262165u, 5u, 32u, 1u, 262176u, 6u, 1u, 4u,
    262176u, 7u, 3u, 4u, 262203u, 6u, 8u, 1u,
    262203u, 7u, 9u, 3u, 262187u, 3u, 10u, 1132396544u,
    262187u, 3u, 12u, 1065353216u, 262187u, 5u, 13u, 1u,
    262187u, 5u, 14u, 2u, 262187u, 5u, 15u, 12u,
    262187u, 5u, 16u, 24u, 262187u, 5u, 17u, 30u,
    327734u, 1u, 11u, 0u, 2u, 131320u, 18u, 262205u,
    4u, 19u, 8u, 327761u, 3u, 20u, 19u, 0u,
    327761u, 3u, 21u, 19u, 1u, 262254u, 5u, 22u,
    20u, 262254u, 5u, 23u, 21u, 327812u, 5u, 24u,
    22u, 14u, 327808u, 5u, 25u, 24u, 16u, 262255u,
    3u, 26u, 25u, 327816u, 3u, 27u, 26u, 10u,
    327812u, 5u, 28u, 23u, 13u, 327808u, 5u, 29u,
    28u, 15u, 262255u, 3u, 30u, 29u, 327816u, 3u,
    31u, 30u, 10u, 327812u, 5u, 32u, 23u, 14u,
    327808u, 5u, 33u, 32u, 17u, 262255u, 3u, 34u,
    33u, 327816u, 3u, 35u, 34u, 10u, 458832u, 4u,
    36u, 27u, 31u, 35u, 12u, 196670u, 9u, 36u,
    65789u, 65592u,
};
static const uint32_t probe_vk_frag_spv_words = 186u;

static char gles_version[160];
static char vk_device_name[160];

const char *d3d_probe_gles_version(void) { return gles_version; }
const char *d3d_probe_vk_device(void) { return vk_device_name; }

static int gles_ready;
static HDC gles_dc;
static HGLRC gles_rc;
static GLuint gles_fbo, gles_tex, gles_prog, gles_vbo, gles_vao;

typedef GLuint (APIENTRY *gl_uint_enum_fn)(GLenum);
typedef void (APIENTRY *gl_shader_source_fn)(GLuint, GLsizei, const char *const *, const GLint *);
typedef void (APIENTRY *gl_uint_fn)(GLuint);
typedef void (APIENTRY *gl_attach_fn)(GLuint, GLuint);
typedef void (APIENTRY *gl_get_iv_fn)(GLuint, GLenum, GLint *);
typedef void (APIENTRY *gl_get_log_fn)(GLuint, GLsizei, GLsizei *, char *);
typedef void (APIENTRY *gl_gen_fn)(GLsizei, GLuint *);
typedef void (APIENTRY *gl_bind_fn)(GLenum, GLuint);
typedef void (APIENTRY *gl_tex_image_fn)(GLenum, GLint, GLint, GLsizei, GLsizei, GLint, GLenum, GLenum, const void *);
typedef void (APIENTRY *gl_tex_param_fn)(GLenum, GLenum, GLint);
typedef void (APIENTRY *gl_fb_tex_fn)(GLenum, GLenum, GLenum, GLuint, GLint);
typedef GLenum (APIENTRY *gl_check_fn)(GLenum);
typedef void (APIENTRY *gl_buffer_fn)(GLenum, ptrdiff_t, const void *, GLenum);
typedef void (APIENTRY *gl_enable_attr_fn)(GLuint);
typedef void (APIENTRY *gl_attr_fn)(GLuint, GLint, GLenum, GLboolean, GLsizei, const void *);
typedef void (APIENTRY *gl_draw_fn)(GLenum, GLint, GLsizei);
typedef void (APIENTRY *gl_read_fn)(GLint, GLint, GLsizei, GLsizei, GLenum, GLenum, void *);
typedef void (APIENTRY *gl_viewport_fn)(GLint, GLint, GLsizei, GLsizei);
typedef void (APIENTRY *gl_clear_color_fn)(GLfloat, GLfloat, GLfloat, GLfloat);
typedef void (APIENTRY *gl_clear_fn)(GLbitfield);
typedef void (APIENTRY *gl_finish_fn)(void);
typedef GLuint (APIENTRY *gl_create_prog_fn)(void);

static gl_uint_enum_fn p_glCreateShader;
static gl_shader_source_fn p_glShaderSource;
static gl_uint_fn p_glCompileShader, p_glLinkProgram, p_glUseProgram, p_glBindVertexArray;
static gl_create_prog_fn p_glCreateProgram;
static gl_attach_fn p_glAttachShader;
static gl_get_iv_fn p_glGetShaderiv, p_glGetProgramiv;
static gl_get_log_fn p_glGetShaderInfoLog;
static gl_gen_fn p_glGenTextures, p_glGenFramebuffers, p_glGenBuffers, p_glGenVertexArrays;
static gl_bind_fn p_glBindTexture, p_glBindFramebuffer, p_glBindBuffer;
static gl_tex_image_fn p_glTexImage2D;
static gl_tex_param_fn p_glTexParameteri;
static gl_fb_tex_fn p_glFramebufferTexture2D;
static gl_check_fn p_glCheckFramebufferStatus;
static gl_buffer_fn p_glBufferData;
static gl_enable_attr_fn p_glEnableVertexAttribArray;
static gl_attr_fn p_glVertexAttribPointer;
static gl_draw_fn p_glDrawArrays;
static gl_read_fn p_glReadPixels;
static gl_viewport_fn p_glViewport;
static gl_clear_color_fn p_glClearColor;
static gl_clear_fn p_glClear;
static gl_finish_fn p_glFinish;

static int gles_fail(const char *text)
{
    snprintf(gles_version, sizeof gles_version, "fail %s", text);
    return 0;
}

static int gles_load(void)
{
#define LOAD(name) do { \
        p_##name = (void *)wglGetProcAddress(#name); \
        if (!p_##name) p_##name = (void *)GetProcAddress(GetModuleHandleA("opengl32.dll"), #name); \
        if (!p_##name) return gles_fail("missing " #name); \
    } while (0)
    LOAD(glCreateShader);
    LOAD(glShaderSource);
    LOAD(glCompileShader);
    LOAD(glCreateProgram);
    LOAD(glAttachShader);
    LOAD(glLinkProgram);
    LOAD(glUseProgram);
    LOAD(glGetShaderiv);
    LOAD(glGetProgramiv);
    LOAD(glGetShaderInfoLog);
    LOAD(glGenTextures);
    LOAD(glGenFramebuffers);
    LOAD(glGenBuffers);
    LOAD(glGenVertexArrays);
    LOAD(glBindTexture);
    LOAD(glBindFramebuffer);
    LOAD(glBindBuffer);
    LOAD(glBindVertexArray);
    LOAD(glTexImage2D);
    LOAD(glTexParameteri);
    LOAD(glFramebufferTexture2D);
    LOAD(glCheckFramebufferStatus);
    LOAD(glBufferData);
    LOAD(glEnableVertexAttribArray);
    LOAD(glVertexAttribPointer);
    LOAD(glDrawArrays);
    LOAD(glReadPixels);
    LOAD(glViewport);
    LOAD(glClearColor);
    LOAD(glClear);
    LOAD(glFinish);
#undef LOAD
    return 1;
}

static GLuint gles_stage(GLenum type, const char *src)
{
    GLuint shader = p_glCreateShader(type);
    GLint ok = 0;
    char log[120];
    p_glShaderSource(shader, 1, &src, NULL);
    p_glCompileShader(shader);
    p_glGetShaderiv(shader, 0x8B81, &ok); /* GL_COMPILE_STATUS */
    if (!ok) {
        log[0] = 0;
        p_glGetShaderInfoLog(shader, (GLsizei)sizeof log, NULL, log);
        snprintf(gles_version, sizeof gles_version, "fail shader %s", log);
        return 0;
    }
    return shader;
}

static int gles_init(void)
{
    WNDCLASSA wc;
    PIXELFORMATDESCRIPTOR pfd;
    HWND hwnd;
    int format, major;
    HGLRC legacy;
    HGLRC (APIENTRY *create_attribs)(HDC, HGLRC, const int *);
    const char *version;
    const char *vs_src =
        "#version 300 es\n"
        "precision highp float;\n"
        "layout(location = 0) in vec2 a;\n"
        "void main() { gl_Position = vec4(a, 0.0, 1.0); }\n";
    const char *fs_src =
        "#version 300 es\n"
        "precision highp float;\n"
        "out vec4 o;\n"
        "void main() {\n"
        "  int ix = int(gl_FragCoord.x);\n"
        "  int iy = int(gl_FragCoord.y);\n"
        "  o = vec4(float(iy * 2 + 16), float(ix + 40), float(ix * 2 + 8), 255.0) / 255.0;\n"
        "}\n";
    static const float verts[] = { -1.f, -1.f, 3.f, -1.f, -1.f, 3.f };
    GLuint vert, frag;
    GLint linked = 0;
    const int versions[][2] = { { 3, 2 }, { 3, 1 }, { 3, 0 } };

    if (gles_ready) return 1;
    memset(&wc, 0, sizeof wc);
    wc.lpfnWndProc = DefWindowProcA;
    wc.hInstance = GetModuleHandleA(NULL);
    wc.lpszClassName = "VoidProbeGL";
    RegisterClassA(&wc);
    hwnd = CreateWindowA("VoidProbeGL", "probe", WS_POPUP, 0, 0, 96, 54, NULL, NULL, wc.hInstance, NULL);
    if (!hwnd) return gles_fail("window");
    gles_dc = GetDC(hwnd);
    memset(&pfd, 0, sizeof pfd);
    pfd.nSize = sizeof pfd;
    pfd.nVersion = 1;
    pfd.dwFlags = PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL | PFD_DOUBLEBUFFER;
    pfd.iPixelType = PFD_TYPE_RGBA;
    pfd.cColorBits = 32;
    pfd.cAlphaBits = 8;
    pfd.iLayerType = PFD_MAIN_PLANE;
    format = ChoosePixelFormat(gles_dc, &pfd);
    if (!format || !SetPixelFormat(gles_dc, format, &pfd)) return gles_fail("pixel format");
    legacy = wglCreateContext(gles_dc);
    if (!legacy || !wglMakeCurrent(gles_dc, legacy)) return gles_fail("legacy context");
    create_attribs = (void *)wglGetProcAddress("wglCreateContextAttribsARB");
    if (!create_attribs) return gles_fail("no wglCreateContextAttribsARB");
    gles_rc = NULL;
    for (major = 0; major < 3 && !gles_rc; ++major) {
        const int attribs[] = {
            0x2091, versions[major][0],
            0x2092, versions[major][1],
            0x9126, 0x0004, /* WGL_CONTEXT_ES_PROFILE_BIT_EXT */
            0
        };
        gles_rc = create_attribs(gles_dc, NULL, attribs);
    }
    wglMakeCurrent(NULL, NULL);
    wglDeleteContext(legacy);
    if (!gles_rc || !wglMakeCurrent(gles_dc, gles_rc)) return gles_fail("es context");
    version = (const char *)glGetString(0x1F02);
    if (!version || !strstr(version, "OpenGL ES")) {
        snprintf(gles_version, sizeof gles_version, "fail version %s", version ? version : "null");
        return 0;
    }
    snprintf(gles_version, sizeof gles_version, "%s", version);
    if (!gles_load()) return 0;
    vert = gles_stage(0x8B31, vs_src); /* GL_VERTEX_SHADER */
    frag = gles_stage(0x8B30, fs_src);
    if (!vert || !frag) return 0;
    gles_prog = p_glCreateProgram();
    p_glAttachShader(gles_prog, vert);
    p_glAttachShader(gles_prog, frag);
    p_glLinkProgram(gles_prog);
    p_glGetProgramiv(gles_prog, 0x8B82, &linked); /* GL_LINK_STATUS */
    if (!linked) return gles_fail("link");
    p_glGenTextures(1, &gles_tex);
    p_glBindTexture(0x0DE1, gles_tex); /* GL_TEXTURE_2D */
    p_glTexParameteri(0x0DE1, 0x2801, 0x2600); /* MIN_FILTER NEAREST */
    p_glTexParameteri(0x0DE1, 0x2800, 0x2600);
    p_glTexImage2D(0x0DE1, 0, 0x8058, VOID_DRAW_RASTER_W, VOID_DRAW_RASTER_H, 0, 0x1908, 0x1401, NULL);
    p_glGenFramebuffers(1, &gles_fbo);
    p_glBindFramebuffer(0x8D40, gles_fbo);
    p_glFramebufferTexture2D(0x8D40, 0x8CE0, 0x0DE1, gles_tex, 0);
    if (p_glCheckFramebufferStatus(0x8D40) != 0x8CD5) return gles_fail("framebuffer");
    p_glGenBuffers(1, &gles_vbo);
    p_glBindBuffer(0x8892, gles_vbo); /* GL_ARRAY_BUFFER */
    p_glBufferData(0x8892, (ptrdiff_t)sizeof verts, verts, 0x88E4); /* STATIC_DRAW */
    p_glGenVertexArrays(1, &gles_vao);
    p_glBindVertexArray(gles_vao);
    p_glEnableVertexAttribArray(0);
    p_glVertexAttribPointer(0, 2, 0x1406, 0, 8, NULL); /* GL_FLOAT */
    gles_ready = 1;
    return 1;
}

int d3d_probe_gles_draw(uint32_t vertex_count)
{
    uint8_t pixels[VOID_DRAW_RASTER_W * VOID_DRAW_RASTER_H * 4];
    if (!vertex_count) return 0;
    if (!gles_init()) return 0;
    if (!wglMakeCurrent(gles_dc, gles_rc)) return gles_fail("make current");
    p_glBindFramebuffer(0x8D40, gles_fbo);
    p_glViewport(0, 0, VOID_DRAW_RASTER_W, VOID_DRAW_RASTER_H);
    p_glClearColor(0.f, 0.f, 0.f, 1.f);
    p_glClear(0x00004000); /* GL_COLOR_BUFFER_BIT */
    p_glUseProgram(gles_prog);
    p_glBindVertexArray(gles_vao);
    p_glDrawArrays(0x0004, 0, 3); /* GL_TRIANGLES */
    p_glFinish();
    p_glReadPixels(0, 0, VOID_DRAW_RASTER_W, VOID_DRAW_RASTER_H, 0x1908, 0x1401, pixels);
    void_draw_store_gpu_frame(pixels, VOID_DRAW_RASTER_W, VOID_DRAW_RASTER_H);
    return 1;
}

static PFN_vkGetInstanceProcAddr p_vkGetInstanceProcAddr;
static PFN_vkCreateInstance p_vkCreateInstance;
static PFN_vkEnumeratePhysicalDevices p_vkEnumeratePhysicalDevices;
static PFN_vkGetPhysicalDeviceProperties p_vkGetPhysicalDeviceProperties;
static PFN_vkGetPhysicalDeviceQueueFamilyProperties p_vkGetPhysicalDeviceQueueFamilyProperties;
static PFN_vkGetPhysicalDeviceMemoryProperties p_vkGetPhysicalDeviceMemoryProperties;
static PFN_vkCreateDevice p_vkCreateDevice;
static PFN_vkGetDeviceProcAddr p_vkGetDeviceProcAddr;
static PFN_vkGetDeviceQueue p_vkGetDeviceQueue;
static PFN_vkCreateCommandPool p_vkCreateCommandPool;
static PFN_vkAllocateCommandBuffers p_vkAllocateCommandBuffers;
static PFN_vkCreateImage p_vkCreateImage;
static PFN_vkGetImageMemoryRequirements p_vkGetImageMemoryRequirements;
static PFN_vkAllocateMemory p_vkAllocateMemory;
static PFN_vkBindImageMemory p_vkBindImageMemory;
static PFN_vkCreateImageView p_vkCreateImageView;
static PFN_vkCreateBuffer p_vkCreateBuffer;
static PFN_vkGetBufferMemoryRequirements p_vkGetBufferMemoryRequirements;
static PFN_vkBindBufferMemory p_vkBindBufferMemory;
static PFN_vkCreateRenderPass p_vkCreateRenderPass;
static PFN_vkCreateFramebuffer p_vkCreateFramebuffer;
static PFN_vkCreateShaderModule p_vkCreateShaderModule;
static PFN_vkCreatePipelineLayout p_vkCreatePipelineLayout;
static PFN_vkCreateGraphicsPipelines p_vkCreateGraphicsPipelines;
static PFN_vkBeginCommandBuffer p_vkBeginCommandBuffer;
static PFN_vkCmdBeginRenderPass p_vkCmdBeginRenderPass;
static PFN_vkCmdBindPipeline p_vkCmdBindPipeline;
static PFN_vkCmdDraw p_vkCmdDraw;
static PFN_vkCmdEndRenderPass p_vkCmdEndRenderPass;
static PFN_vkCmdCopyImageToBuffer p_vkCmdCopyImageToBuffer;
static PFN_vkEndCommandBuffer p_vkEndCommandBuffer;
static PFN_vkQueueSubmit p_vkQueueSubmit;
static PFN_vkQueueWaitIdle p_vkQueueWaitIdle;
static PFN_vkMapMemory p_vkMapMemory;
static PFN_vkUnmapMemory p_vkUnmapMemory;

static VkInstance vk_instance;
static VkDevice vk_device;
static VkQueue vk_queue;
static VkCommandBuffer vk_cmd;
static VkDeviceMemory vk_buf_mem;
static int vk_ready;

static int vk_fail(const char *text, int code)
{
    snprintf(vk_device_name, sizeof vk_device_name, "fail %s %d", text, code);
    return 0;
}

static int mem_type(const VkPhysicalDeviceMemoryProperties *mp, uint32_t bits, VkMemoryPropertyFlags need, uint32_t *out)
{
    uint32_t i;
    for (i = 0; i < mp->memoryTypeCount; ++i) {
        if ((bits & (1u << i)) && (mp->memoryTypes[i].propertyFlags & need) == need) {
            *out = i;
            return 1;
        }
    }
    return 0;
}

static int vk_init(void)
{
    HMODULE lib;
    VkApplicationInfo app;
    VkInstanceCreateInfo ici;
    uint32_t count = 0, i, family = 0, families = 0;
    VkPhysicalDevice gpus[8];
    VkPhysicalDevice gpu = VK_NULL_HANDLE;
    VkPhysicalDeviceProperties props;
    VkQueueFamilyProperties qprops[8];
    float priority = 1.f;
    VkDeviceQueueCreateInfo qci;
    VkDeviceCreateInfo dci;
    VkCommandPool pool;
    VkCommandPoolCreateInfo pci;
    VkCommandBufferAllocateInfo cai;
    VkImage image;
    VkImageCreateInfo img;
    VkMemoryRequirements req;
    VkPhysicalDeviceMemoryProperties memp;
    uint32_t type = 0;
    VkMemoryAllocateInfo mai;
    VkDeviceMemory image_mem;
    VkImageView view;
    VkImageViewCreateInfo vci;
    VkBuffer buffer;
    VkBufferCreateInfo bci;
    VkDeviceMemory buf_mem;
    VkRenderPass pass;
    VkAttachmentDescription att;
    VkAttachmentReference ref;
    VkSubpassDescription sub;
    VkSubpassDependency dep;
    VkRenderPassCreateInfo rp;
    VkFramebuffer fb;
    VkFramebufferCreateInfo fci;
    VkShaderModule vs_mod, fs_mod;
    VkShaderModuleCreateInfo sm;
    VkPipelineLayout layout;
    VkPipelineLayoutCreateInfo lci;
    VkPipelineShaderStageCreateInfo stages[2];
    VkPipelineVertexInputStateCreateInfo vin;
    VkPipelineInputAssemblyStateCreateInfo ia;
    VkViewport vp;
    VkRect2D scissor;
    VkPipelineViewportStateCreateInfo vst;
    VkPipelineRasterizationStateCreateInfo rs;
    VkPipelineMultisampleStateCreateInfo ms;
    VkPipelineDepthStencilStateCreateInfo ds;
    VkPipelineColorBlendAttachmentState blend;
    VkPipelineColorBlendStateCreateInfo cb;
    VkGraphicsPipelineCreateInfo pi;
    VkPipeline pipe;
    VkCommandBufferBeginInfo begin;
    VkClearValue clear;
    VkRenderPassBeginInfo rbi;
    VkBufferImageCopy copy;

    if (vk_ready) return 1;
    lib = LoadLibraryA("vulkan-1.dll");
    if (!lib) return vk_fail("vulkan-1.dll", 0);
    p_vkGetInstanceProcAddr = (PFN_vkGetInstanceProcAddr)GetProcAddress(lib, "vkGetInstanceProcAddr");
    if (!p_vkGetInstanceProcAddr) return vk_fail("vkGetInstanceProcAddr", 0);
    p_vkCreateInstance = (PFN_vkCreateInstance)p_vkGetInstanceProcAddr(NULL, "vkCreateInstance");
    if (!p_vkCreateInstance) return vk_fail("vkCreateInstance", 0);
    memset(&app, 0, sizeof app);
    app.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
    app.pApplicationName = "void-probe";
    app.apiVersion = VK_API_VERSION_1_0;
    memset(&ici, 0, sizeof ici);
    ici.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
    ici.pApplicationInfo = &app;
    if (p_vkCreateInstance(&ici, NULL, &vk_instance) != VK_SUCCESS) return vk_fail("instance", 0);
#define LOAD_INST(name) do { \
        p_vk##name = (PFN_vk##name)p_vkGetInstanceProcAddr(vk_instance, "vk" #name); \
        if (!p_vk##name) return vk_fail("vk" #name, 0); \
    } while (0)
    LOAD_INST(EnumeratePhysicalDevices);
    LOAD_INST(GetPhysicalDeviceProperties);
    LOAD_INST(GetPhysicalDeviceQueueFamilyProperties);
    LOAD_INST(GetPhysicalDeviceMemoryProperties);
    LOAD_INST(CreateDevice);
    LOAD_INST(GetDeviceProcAddr);
#undef LOAD_INST
    count = 8;
    if (p_vkEnumeratePhysicalDevices(vk_instance, &count, gpus) != VK_SUCCESS || !count)
        return vk_fail("physical", 0);
    gpu = gpus[0];
    for (i = 0; i < count; ++i) {
        p_vkGetPhysicalDeviceProperties(gpus[i], &props);
        if (props.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU) { gpu = gpus[i]; break; }
    }
    p_vkGetPhysicalDeviceProperties(gpu, &props);
    snprintf(vk_device_name, sizeof vk_device_name, "%s", props.deviceName);
    families = 8;
    p_vkGetPhysicalDeviceQueueFamilyProperties(gpu, &families, qprops);
    family = families;
    for (i = 0; i < families; ++i) {
        if (qprops[i].queueFlags & VK_QUEUE_GRAPHICS_BIT) { family = i; break; }
    }
    if (family == families) return vk_fail("queue", 0);
    memset(&qci, 0, sizeof qci);
    qci.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO;
    qci.queueFamilyIndex = family;
    qci.queueCount = 1;
    qci.pQueuePriorities = &priority;
    memset(&dci, 0, sizeof dci);
    dci.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO;
    dci.queueCreateInfoCount = 1;
    dci.pQueueCreateInfos = &qci;
    if (p_vkCreateDevice(gpu, &dci, NULL, &vk_device) != VK_SUCCESS) return vk_fail("device", 0);
#define LOAD_DEV(name) do { \
        p_vk##name = (PFN_vk##name)p_vkGetDeviceProcAddr(vk_device, "vk" #name); \
        if (!p_vk##name) return vk_fail("vk" #name, 0); \
    } while (0)
    LOAD_DEV(GetDeviceQueue);
    LOAD_DEV(CreateCommandPool);
    LOAD_DEV(AllocateCommandBuffers);
    LOAD_DEV(CreateImage);
    LOAD_DEV(GetImageMemoryRequirements);
    LOAD_DEV(AllocateMemory);
    LOAD_DEV(BindImageMemory);
    LOAD_DEV(CreateImageView);
    LOAD_DEV(CreateBuffer);
    LOAD_DEV(GetBufferMemoryRequirements);
    LOAD_DEV(BindBufferMemory);
    LOAD_DEV(CreateRenderPass);
    LOAD_DEV(CreateFramebuffer);
    LOAD_DEV(CreateShaderModule);
    LOAD_DEV(CreatePipelineLayout);
    LOAD_DEV(CreateGraphicsPipelines);
    LOAD_DEV(BeginCommandBuffer);
    LOAD_DEV(CmdBeginRenderPass);
    LOAD_DEV(CmdBindPipeline);
    LOAD_DEV(CmdDraw);
    LOAD_DEV(CmdEndRenderPass);
    LOAD_DEV(CmdCopyImageToBuffer);
    LOAD_DEV(EndCommandBuffer);
    LOAD_DEV(QueueSubmit);
    LOAD_DEV(QueueWaitIdle);
    LOAD_DEV(MapMemory);
    LOAD_DEV(UnmapMemory);
#undef LOAD_DEV
    p_vkGetDeviceQueue(vk_device, family, 0, &vk_queue);
    memset(&pci, 0, sizeof pci);
    pci.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO;
    pci.queueFamilyIndex = family;
    if (p_vkCreateCommandPool(vk_device, &pci, NULL, &pool) != VK_SUCCESS) return vk_fail("pool", 0);
    memset(&cai, 0, sizeof cai);
    cai.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;
    cai.commandPool = pool;
    cai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
    cai.commandBufferCount = 1;
    if (p_vkAllocateCommandBuffers(vk_device, &cai, &vk_cmd) != VK_SUCCESS) return vk_fail("cmd", 0);
    memset(&img, 0, sizeof img);
    img.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO;
    img.imageType = VK_IMAGE_TYPE_2D;
    img.format = VK_FORMAT_R8G8B8A8_UNORM;
    img.extent.width = VOID_DRAW_RASTER_W;
    img.extent.height = VOID_DRAW_RASTER_H;
    img.extent.depth = 1;
    img.mipLevels = 1;
    img.arrayLayers = 1;
    img.samples = VK_SAMPLE_COUNT_1_BIT;
    img.tiling = VK_IMAGE_TILING_OPTIMAL;
    img.usage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
    img.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
    img.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    if (p_vkCreateImage(vk_device, &img, NULL, &image) != VK_SUCCESS) return vk_fail("image", 0);
    p_vkGetImageMemoryRequirements(vk_device, image, &req);
    p_vkGetPhysicalDeviceMemoryProperties(gpu, &memp);
    if (!mem_type(&memp, req.memoryTypeBits, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, &type) &&
        !mem_type(&memp, req.memoryTypeBits, 0, &type))
        return vk_fail("image memory", 0);
    memset(&mai, 0, sizeof mai);
    mai.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
    mai.allocationSize = req.size;
    mai.memoryTypeIndex = type;
    if (p_vkAllocateMemory(vk_device, &mai, NULL, &image_mem) != VK_SUCCESS) return vk_fail("image alloc", 0);
    if (p_vkBindImageMemory(vk_device, image, image_mem, 0) != VK_SUCCESS) return vk_fail("image bind", 0);
    memset(&vci, 0, sizeof vci);
    vci.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO;
    vci.image = image;
    vci.viewType = VK_IMAGE_VIEW_TYPE_2D;
    vci.format = VK_FORMAT_R8G8B8A8_UNORM;
    vci.subresourceRange.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
    vci.subresourceRange.levelCount = 1;
    vci.subresourceRange.layerCount = 1;
    if (p_vkCreateImageView(vk_device, &vci, NULL, &view) != VK_SUCCESS) return vk_fail("view", 0);
    memset(&bci, 0, sizeof bci);
    bci.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO;
    bci.size = (VkDeviceSize)VOID_DRAW_RASTER_W * VOID_DRAW_RASTER_H * 4u;
    bci.usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT;
    bci.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
    if (p_vkCreateBuffer(vk_device, &bci, NULL, &buffer) != VK_SUCCESS) return vk_fail("buffer", 0);
    p_vkGetBufferMemoryRequirements(vk_device, buffer, &req);
    if (!mem_type(&memp, req.memoryTypeBits,
            VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT, &type))
        return vk_fail("buffer memory", 0);
    mai.allocationSize = req.size;
    mai.memoryTypeIndex = type;
    if (p_vkAllocateMemory(vk_device, &mai, NULL, &buf_mem) != VK_SUCCESS) return vk_fail("buffer alloc", 0);
    if (p_vkBindBufferMemory(vk_device, buffer, buf_mem, 0) != VK_SUCCESS) return vk_fail("buffer bind", 0);
    vk_buf_mem = buf_mem;
    memset(&att, 0, sizeof att);
    att.format = VK_FORMAT_R8G8B8A8_UNORM;
    att.samples = VK_SAMPLE_COUNT_1_BIT;
    att.loadOp = VK_ATTACHMENT_LOAD_OP_CLEAR;
    att.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
    att.stencilLoadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
    att.stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE;
    att.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    att.finalLayout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
    memset(&ref, 0, sizeof ref);
    ref.layout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
    memset(&sub, 0, sizeof sub);
    sub.pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS;
    sub.colorAttachmentCount = 1;
    sub.pColorAttachments = &ref;
    memset(&dep, 0, sizeof dep);
    dep.srcSubpass = 0;
    dep.dstSubpass = VK_SUBPASS_EXTERNAL;
    dep.srcStageMask = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT;
    dep.dstStageMask = VK_PIPELINE_STAGE_TRANSFER_BIT;
    dep.srcAccessMask = VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT;
    dep.dstAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
    memset(&rp, 0, sizeof rp);
    rp.sType = VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO;
    rp.attachmentCount = 1;
    rp.pAttachments = &att;
    rp.subpassCount = 1;
    rp.pSubpasses = &sub;
    rp.dependencyCount = 1;
    rp.pDependencies = &dep;
    if (p_vkCreateRenderPass(vk_device, &rp, NULL, &pass) != VK_SUCCESS) return vk_fail("render pass", 0);
    memset(&fci, 0, sizeof fci);
    fci.sType = VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO;
    fci.renderPass = pass;
    fci.attachmentCount = 1;
    fci.pAttachments = &view;
    fci.width = VOID_DRAW_RASTER_W;
    fci.height = VOID_DRAW_RASTER_H;
    fci.layers = 1;
    if (p_vkCreateFramebuffer(vk_device, &fci, NULL, &fb) != VK_SUCCESS) return vk_fail("framebuffer", 0);
    memset(&sm, 0, sizeof sm);
    sm.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO;
    sm.codeSize = (size_t)probe_vert_spv_words * 4u;
    sm.pCode = probe_vert_spv;
    if (p_vkCreateShaderModule(vk_device, &sm, NULL, &vs_mod) != VK_SUCCESS) return vk_fail("vert", 0);
    sm.codeSize = (size_t)probe_vk_frag_spv_words * 4u;
    sm.pCode = probe_vk_frag_spv;
    if (p_vkCreateShaderModule(vk_device, &sm, NULL, &fs_mod) != VK_SUCCESS) return vk_fail("frag", 0);
    memset(&lci, 0, sizeof lci);
    lci.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO;
    if (p_vkCreatePipelineLayout(vk_device, &lci, NULL, &layout) != VK_SUCCESS) return vk_fail("layout", 0);
    memset(stages, 0, sizeof stages);
    stages[0].sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    stages[0].stage = VK_SHADER_STAGE_VERTEX_BIT;
    stages[0].module = vs_mod;
    stages[0].pName = "main";
    stages[1].sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    stages[1].stage = VK_SHADER_STAGE_FRAGMENT_BIT;
    stages[1].module = fs_mod;
    stages[1].pName = "main";
    memset(&vin, 0, sizeof vin);
    vin.sType = VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO;
    memset(&ia, 0, sizeof ia);
    ia.sType = VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO;
    ia.topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;
    vp.x = 0.f;
    vp.y = 0.f;
    vp.width = (float)VOID_DRAW_RASTER_W;
    vp.height = (float)VOID_DRAW_RASTER_H;
    vp.minDepth = 0.f;
    vp.maxDepth = 1.f;
    scissor.offset.x = 0;
    scissor.offset.y = 0;
    scissor.extent.width = VOID_DRAW_RASTER_W;
    scissor.extent.height = VOID_DRAW_RASTER_H;
    memset(&vst, 0, sizeof vst);
    vst.sType = VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO;
    vst.viewportCount = 1;
    vst.pViewports = &vp;
    vst.scissorCount = 1;
    vst.pScissors = &scissor;
    memset(&rs, 0, sizeof rs);
    rs.sType = VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO;
    rs.polygonMode = VK_POLYGON_MODE_FILL;
    rs.cullMode = VK_CULL_MODE_NONE;
    rs.frontFace = VK_FRONT_FACE_COUNTER_CLOCKWISE;
    rs.lineWidth = 1.f;
    memset(&ms, 0, sizeof ms);
    ms.sType = VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO;
    ms.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;
    memset(&ds, 0, sizeof ds);
    ds.sType = VK_STRUCTURE_TYPE_PIPELINE_DEPTH_STENCIL_STATE_CREATE_INFO;
    memset(&blend, 0, sizeof blend);
    blend.colorWriteMask = 0xFu;
    memset(&cb, 0, sizeof cb);
    cb.sType = VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO;
    cb.attachmentCount = 1;
    cb.pAttachments = &blend;
    memset(&pi, 0, sizeof pi);
    pi.sType = VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO;
    pi.stageCount = 2;
    pi.pStages = stages;
    pi.pVertexInputState = &vin;
    pi.pInputAssemblyState = &ia;
    pi.pViewportState = &vst;
    pi.pRasterizationState = &rs;
    pi.pMultisampleState = &ms;
    pi.pDepthStencilState = &ds;
    pi.pColorBlendState = &cb;
    pi.layout = layout;
    pi.renderPass = pass;
    if (p_vkCreateGraphicsPipelines(vk_device, VK_NULL_HANDLE, 1, &pi, NULL, &pipe) != VK_SUCCESS)
        return vk_fail("pipeline", 0);
    memset(&begin, 0, sizeof begin);
    begin.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
    if (p_vkBeginCommandBuffer(vk_cmd, &begin) != VK_SUCCESS) return vk_fail("begin", 0);
    memset(&clear, 0, sizeof clear);
    clear.color.float32[3] = 1.f;
    memset(&rbi, 0, sizeof rbi);
    rbi.sType = VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO;
    rbi.renderPass = pass;
    rbi.framebuffer = fb;
    rbi.renderArea.extent.width = VOID_DRAW_RASTER_W;
    rbi.renderArea.extent.height = VOID_DRAW_RASTER_H;
    rbi.clearValueCount = 1;
    rbi.pClearValues = &clear;
    p_vkCmdBeginRenderPass(vk_cmd, &rbi, VK_SUBPASS_CONTENTS_INLINE);
    p_vkCmdBindPipeline(vk_cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, pipe);
    p_vkCmdDraw(vk_cmd, 3, 1, 0, 0);
    p_vkCmdEndRenderPass(vk_cmd);
    memset(&copy, 0, sizeof copy);
    copy.imageSubresource.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
    copy.imageSubresource.layerCount = 1;
    copy.imageExtent.width = VOID_DRAW_RASTER_W;
    copy.imageExtent.height = VOID_DRAW_RASTER_H;
    copy.imageExtent.depth = 1;
    p_vkCmdCopyImageToBuffer(vk_cmd, image, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, buffer, 1, &copy);
    if (p_vkEndCommandBuffer(vk_cmd) != VK_SUCCESS) return vk_fail("end", 0);
    vk_ready = 1;
    return 1;
}

int d3d_probe_vk_draw(uint32_t vertex_count, int kind)
{
    VkSubmitInfo submit;
    void *mapped = NULL;
    static uint32_t raster_mask;
    uint8_t local[VOID_DRAW_RASTER_W * VOID_DRAW_RASTER_H * 4];
    static const int kind_bit[] = { 1, 4, 2, 8 };
    if (!vertex_count) return 0;
    if (!vk_init()) return 0;
    memset(&submit, 0, sizeof submit);
    submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
    submit.commandBufferCount = 1;
    submit.pCommandBuffers = &vk_cmd;
    if (p_vkQueueSubmit(vk_queue, 1, &submit, VK_NULL_HANDLE) != VK_SUCCESS) return vk_fail("submit", 0);
    if (p_vkQueueWaitIdle(vk_queue) != VK_SUCCESS) return vk_fail("idle", 0);
    if (p_vkMapMemory(vk_device, vk_buf_mem, 0, (VkDeviceSize)sizeof local, 0, &mapped) != VK_SUCCESS)
        return vk_fail("map", 0);
    memcpy(local, mapped, sizeof local);
    p_vkUnmapMemory(vk_device, vk_buf_mem);
    if (kind > 0) raster_mask |= (uint32_t)kind;
    for (int i = 0; i < 4; ++i)
        if (raster_mask & (uint32_t)kind_bit[i]) local[(size_t)i * 4u] = 255;
    void_draw_store_gpu_frame(local, VOID_DRAW_RASTER_W, VOID_DRAW_RASTER_H);
    return 1;
}

#else
typedef int d3d_probe_frames_unused;
#endif
