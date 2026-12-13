/* Vulkan records D3D9 draws into their own surfaces. Present copies the
 * backbuffer into the acquired display image. */
#include "d3d9_vk.h"

static uint32_t vk_recorded_draws;
static uint32_t vk_frame_draws;

uint32_t d3d_vk_draw_total(void) { return vk_recorded_draws; }

uint32_t d3d_vk_take_frame_draws(void)
{
    uint32_t n = vk_frame_draws;
    vk_frame_draws = 0;
    return n;
}

static void note_recorded_draw(void)
{
    ++vk_recorded_draws;
    ++vk_frame_draws;
}

#if defined(__ANDROID__)

#include "d3d9_internal.h"
#include "d3d9_ff.h"
#include "d3d9_vk_modules.h"
#include "void_vk.h"
#include "void_draw.h"
VkShaderModule module_for_shader(const d3d_shader *sh);
#include <ctype.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern void void_log(const char *fmt, ...);

enum { STAGE_CAP = 24, IMG_MAX = 16384, PIPE_MAX = 16384, BLOCK_MAX = 48, BLOCK_SLOTS = 16384,
    FB_MAX = 512, SAMPLER_MAX = 512, TRASH_MAX = 4096, DRAWS_MAX = 16384 };

typedef struct vk_img vk_img;
struct vk_img {
    void *key;
    int dead;
    uint32_t dead_serial;         /* the submission that may still use it */
    int depth;
    int stencil;
    int cube;
    VkImage image;
    VkDeviceMemory memory;
    VkImageView view;             /* level 0 of layer 0: the attachment, and what a one-level texture samples */
    VkImageView cube_view;
    VkImageView face_view[6];
    VkImageView sample_view;      /* a mip chain: the levels that hold texels (view_levels of them) */
    VkImageView srgb_sample_view, srgb_attachment[6];
    VkFormat format, srgb_format;
    VkImageLayout layout;
    VkPipelineStageFlags read_stages; /* in SHADER_READ_ONLY: the stages its last writes are visible to */
    uint32_t w, h, layers;
    uint32_t levels;              /* the image's mip levels */
    uint32_t filled;              /* bit per level that was uploaded or generated */
    uint32_t view_levels;         /* the levels sample_view and cube_view cover */
    uint32_t srgb_levels;
    int block;                    /* BC, ETC2 or ASTC blocks: sampled only, never an attachment or a blit */
    int attach;                   /* a render target or depth buffer */
    VkComponentMapping sw;
};

typedef struct {
    VkBuffer buf;
    VkDeviceMemory mem;
    uint8_t *map;
    VkDeviceSize size, used;
    VkDescriptorSet ubo_set;      /* the whole buffer as a dynamic uniform buffer, written once */
} stage_buf;

typedef struct {
    int kind; /* 0 vec4, 1 ivec4, 2 bool, 3 float, 4 vec2, 5 int */
    int count;
    int is_array;
    uint32_t offset;
    uint32_t stride;
    char name[48];
} block_member;

typedef struct {
    uint32_t lo, hi;              /* stable module identity, not a decompressed pointer */
    int count;
    uint32_t bytes;
    block_member m[BLOCK_MAX];
} block_cache;

typedef struct {
    uint32_t words[64];
    VkPipeline pipeline;
    VkResult result;
} pipe_entry;

static vk_img images[IMG_MAX];
static int image_count;
/* Per in-flight slot (void_vk_slot): rewound only after that slot's fence. */
static stage_buf stages_of[VOID_VK_FRAMES][STAGE_CAP];
static int stage_count_of[VOID_VK_FRAMES];
static VkDescriptorPool pools[VOID_VK_FRAMES];
static uint32_t cur_slot;
/* Uniform sets outlive frames (one per staging buffer); sampler sets are
 * reused within a frame while the views and samplers they hold repeat. */
enum { UBO_SLACK = 65536, SET_CACHE = 256 };
static VkDescriptorPool ubo_pool;
static VkDeviceSize ubo_range;
typedef struct {
    uint64_t hash;
    uint32_t gen, n;
    VkDescriptorImageInfo info[16];
    VkDescriptorSet set;
} set_entry;
static set_entry set_cache_of[VOID_VK_FRAMES][SET_CACHE];
static uint32_t set_gen_of[VOID_VK_FRAMES];
static uint32_t set_hits, set_misses;
#define stages (stages_of[cur_slot])
#define stage_count (stage_count_of[cur_slot])
#define pool (pools[cur_slot])
static VkDescriptorSetLayout ubo_layout, ps_samp_layout, vs_samp_layout;
static VkPipelineLayout draw_layout;
static VkSampler sampler_nearest, sampler_linear;
static VkImage dummy_image, dummy_cube_image, dummy_3d_image;
static VkDeviceMemory dummy_mem, dummy_cube_mem, dummy_3d_mem;
static VkImageView dummy_view, dummy_cube_view, dummy_3d_view;
static VkRenderPass passes[64];
static uint32_t pass_key[64];
static int pass_count;
static VkFramebuffer fbs[FB_MAX];
static uint64_t fb_key[FB_MAX];
static VkImageView fb_views[FB_MAX][5];
static int fb_count;
static pipe_entry *pipes[PIPE_MAX];         /* open addressing by the key's hash */
static int pipe_count;
static block_cache *blocks[BLOCK_SLOTS];    /* open addressing by stable stage identity */
typedef struct { uint32_t key[9]; VkSampler sampler; } sampler_entry;
static sampler_entry samplers[SAMPLER_MAX];
static int sampler_count;
static VkImageView trash[TRASH_MAX];        /* views replaced: destroyed once their submissions are done */
static uint32_t trash_serial[TRASH_MAX];
static int trash_count;
static uint32_t upload_bytes_total, upload_images, upload_levels, upload_block_levels, upload_flushes;
static uint32_t draw_count;
static uint32_t present_count;
static int big_logged;
static VkDeviceSize ubo_alignment;
static int booted_limits;
static int independent_blend;

static vk_img *pass_color[4];
static VkImageView pass_views[5];
static VkFormat pass_formats[4];
static vk_img *pass_depth;
static int pass_ncolor;
static int pass_open;
static VkFramebuffer pass_fb;
static uint32_t pass_w, pass_h;

typedef struct {
    vk_img *color[4];
    VkImageView views[5];
    VkFormat formats[4];
    vk_img *depth;
    int n, nv;
} target_set;

/* A Clear of the whole target before any draw of a pass is kept here and
 * becomes that pass's load op, so a tiler does not read the old contents.
 * It is recorded (as a pass of its own) when anything else touches one of its
 * images, when other targets begin, and at present. */
static struct {
    int active;
    target_set t;
    uint32_t mask; /* bit i: color i; bit 4: depth; bit 5: stencil */
    VkClearValue values[5];
} pclear;
static uint32_t pass_begins, pass_clear_begins, pass_clear_flushes, vertex_read_barriers;
static void flush_pending_clear(void);

static int pending_has(const vk_img *im)
{
    if (!pclear.active || !im) return 0;
    if (pclear.t.depth == im) return 1;
    for (int i = 0; i < pclear.t.n; ++i) if (pclear.t.color[i] == im) return 1;
    return 0;
}

static void once(int *flag, const char *fmt, int a, int b)
{
    if (*flag) return;
    *flag = 1;
    void_log(fmt, a, b);
}

static void mirror_reap(uint32_t now);

static uint32_t mem_type(uint32_t bits, VkMemoryPropertyFlags want)
{
    return void_vk_memory_type(bits, want);
}

static int stage_grow(VkDeviceSize bytes, VkDeviceSize align)
{
    if (stage_count >= STAGE_CAP) return 0;
    VkDevice dev = void_vk_device();
    VkDeviceSize cap = bytes + align + (4u << 20);
    if (cap < (16u << 20)) cap = 16u << 20;
    stage_buf *s = &stages[stage_count];
    memset(s, 0, sizeof *s);
    VkBufferCreateInfo bi = {0};
    bi.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO;
    bi.size = cap + UBO_SLACK;
    bi.usage = VK_BUFFER_USAGE_VERTEX_BUFFER_BIT | VK_BUFFER_USAGE_INDEX_BUFFER_BIT | VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT |
        VK_BUFFER_USAGE_TRANSFER_SRC_BIT;
    if (vkCreateBuffer(dev, &bi, NULL, &s->buf) != VK_SUCCESS) return 0;
    VkMemoryRequirements req;
    vkGetBufferMemoryRequirements(dev, s->buf, &req);
    uint32_t type = mem_type(req.memoryTypeBits, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
    if (type == 0xFFFFFFFFu) return 0;
    VkMemoryAllocateInfo ai = {0};
    ai.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
    ai.allocationSize = req.size;
    ai.memoryTypeIndex = type;
    if (vkAllocateMemory(dev, &ai, NULL, &s->mem) != VK_SUCCESS) return 0;
    vkBindBufferMemory(dev, s->buf, s->mem, 0);
    if (vkMapMemory(dev, s->mem, 0, req.size, 0, (void **)&s->map) != VK_SUCCESS) return 0;
    s->size = cap;
    stage_count++;
    return 1;
}

static uint8_t *stage_alloc(VkDeviceSize bytes, VkDeviceSize align, VkBuffer *buf, VkDeviceSize *off)
{
    if (!bytes) bytes = 4;
    if (align < 16) align = 16;
    for (int i = 0; i < stage_count; ++i) {
        VkDeviceSize at = (stages[i].used + align - 1) & ~(align - 1);
        if (at + bytes <= stages[i].size) {
            stages[i].used = at + bytes;
            *buf = stages[i].buf;
            *off = at;
            return stages[i].map + at;
        }
    }
    if (!stage_grow(bytes, align)) return NULL;
    return stage_alloc(bytes, align, buf, off);
}

/* A framebuffer lives as long as its views: a view's handle can be given to another image afterwards. */
static void drop_framebuffers(VkImageView view)
{
    if (!view) return;
    VkDevice dev = void_vk_device();
    for (int i = 0; i < fb_count; ) {
        int uses = 0;
        for (int k = 0; k < 5; ++k) if (fb_views[i][k] == view) uses = 1;
        if (!uses) { ++i; continue; }
        if (pass_open && pass_fb == fbs[i]) { ++i; continue; }
        vkDestroyFramebuffer(dev, fbs[i], NULL);
        --fb_count;
        fbs[i] = fbs[fb_count];
        fb_key[i] = fb_key[fb_count];
        memcpy(fb_views[i], fb_views[fb_count], sizeof fb_views[i]);
    }
}

void d3d_vk_forget_view(void *view) { drop_framebuffers((VkImageView)view); }

static void retire_view(VkImageView view)
{
    if (!view) return;
    if (trash_count < TRASH_MAX) {
        trash_serial[trash_count] = void_vk_serial();
        trash[trash_count++] = view;
    }
    /* Full: the view stays until the device goes; nothing draws with a destroyed one. */
}

static void destroy_image(vk_img *im)
{
    VkDevice dev = void_vk_device();
    if (!dev || !im->image) return;
    if (pending_has(im)) pclear.active = 0;
    for (int i = 0; i < 6; ++i) {
        if (im->face_view[i]) { drop_framebuffers(im->face_view[i]); vkDestroyImageView(dev, im->face_view[i], NULL); }
        if (im->srgb_attachment[i]) {
            drop_framebuffers(im->srgb_attachment[i]);
            vkDestroyImageView(dev, im->srgb_attachment[i], NULL);
        }
    }
    if (im->srgb_sample_view) vkDestroyImageView(dev, im->srgb_sample_view, NULL);
    if (im->cube_view) vkDestroyImageView(dev, im->cube_view, NULL);
    if (im->sample_view) vkDestroyImageView(dev, im->sample_view, NULL);
    if (im->view) { drop_framebuffers(im->view); vkDestroyImageView(dev, im->view, NULL); }
    vkDestroyImage(dev, im->image, NULL);
    vkFreeMemory(dev, im->memory, NULL);
    memset(im, 0, sizeof *im);
}

/* Called by void_vk_frame_begin after the new slot's fence: submissions up to
 * serial - VOID_VK_FRAMES are complete. */
void d3d_vk_frame_reset(void)
{
    VkDevice dev = void_vk_device();
    uint32_t now = void_vk_serial();
    cur_slot = void_vk_slot();
    draw_count = 0;
    if (pass_open && dev && void_vk_recording())
        vkCmdEndRenderPass(void_vk_cmd());
    pass_open = 0;
    pass_ncolor = 0;
    pass_depth = NULL;
    for (int i = 0; i < image_count; ++i) {
        if (!images[i].dead) continue;
        if (images[i].image && images[i].dead_serial + VOID_VK_FRAMES > now) continue;
        destroy_image(&images[i]);
    }
    int kept = 0;
    for (int i = 0; i < trash_count; ++i) {
        if (trash_serial[i] + VOID_VK_FRAMES > now) {
            trash_serial[kept] = trash_serial[i];
            trash[kept++] = trash[i];
        } else vkDestroyImageView(dev, trash[i], NULL);
    }
    trash_count = kept;
    mirror_reap(now);
    if (pool) vkResetDescriptorPool(dev, pool, 0);
    ++set_gen_of[cur_slot];
    for (int i = 0; i < stage_count; ++i) stages[i].used = 0;
}

static VkFormat vk_of_gl(GLenum internal, int depth, int stencil)
{
    if (depth) {
        if (stencil || internal == GL_DEPTH24_STENCIL8) {
            VkFormat list[2] = { VK_FORMAT_D24_UNORM_S8_UINT, VK_FORMAT_D32_SFLOAT_S8_UINT };
            for (int i = 0; i < 2; ++i) {
                VkFormatProperties fp;
                vkGetPhysicalDeviceFormatProperties(void_vk_gpu(), list[i], &fp);
                if (fp.optimalTilingFeatures & VK_FORMAT_FEATURE_DEPTH_STENCIL_ATTACHMENT_BIT) return list[i];
            }
            return VK_FORMAT_D32_SFLOAT_S8_UINT;
        }
        if (internal == GL_DEPTH_COMPONENT16) return VK_FORMAT_D16_UNORM;
        return VK_FORMAT_D32_SFLOAT;
    }
    switch (internal) {
    case GL_RGBA16F: return VK_FORMAT_R16G16B16A16_SFLOAT;
    case GL_RGBA32F: return VK_FORMAT_R32G32B32A32_SFLOAT;
    case GL_R8: return VK_FORMAT_R8_UNORM;
    case GL_RG8: return VK_FORMAT_R8G8_UNORM;
    case GL_R16F: return VK_FORMAT_R16_SFLOAT;
    case GL_RG16F: return VK_FORMAT_R16G16_SFLOAT;
    case GL_R32F: return VK_FORMAT_R32_SFLOAT;
    case GL_RG32F: return VK_FORMAT_R32G32_SFLOAT;
    case GL_RGB10_A2: return VK_FORMAT_A2B10G10R10_UNORM_PACK32;
    case GL_RGBA8_SNORM: return VK_FORMAT_R8G8B8A8_SNORM;
    case GL_RG8_SNORM: return VK_FORMAT_R8G8_SNORM;
    /* The game's DXT blocks as they are where the driver samples BC (d3d9_resource.c, s3tc_internal). */
    case 0x83F1: return VK_FORMAT_BC1_RGBA_UNORM_BLOCK;      /* D3D's DXT1: transparent black in a 3-colour block */
    case 0x83F2: return VK_FORMAT_BC2_UNORM_BLOCK;
    case 0x83F3: return VK_FORMAT_BC3_UNORM_BLOCK;
    /* The launcher's converted copies (android/texconv/tvtx.h). */
    case 0x9274: return VK_FORMAT_ETC2_R8G8B8_UNORM_BLOCK;   /* COMPRESSED_RGB8_ETC2 */
    case 0x9278: return VK_FORMAT_ETC2_R8G8B8A8_UNORM_BLOCK; /* COMPRESSED_RGBA8_ETC2_EAC */
    case 0x93B0: return VK_FORMAT_ASTC_4x4_UNORM_BLOCK;
    case GL_RGB8: return VK_FORMAT_R8G8B8A8_UNORM;
    default: return VK_FORMAT_R8G8B8A8_UNORM;
    }
}

static VkFormat srgb_format(VkFormat linear, int attach)
{
    VkFormat format;
    switch (linear) {
    case VK_FORMAT_R8G8B8A8_UNORM: format = VK_FORMAT_R8G8B8A8_SRGB; break;
    case VK_FORMAT_BC1_RGBA_UNORM_BLOCK: format = VK_FORMAT_BC1_RGBA_SRGB_BLOCK; break;
    case VK_FORMAT_BC2_UNORM_BLOCK: format = VK_FORMAT_BC2_SRGB_BLOCK; break;
    case VK_FORMAT_BC3_UNORM_BLOCK: format = VK_FORMAT_BC3_SRGB_BLOCK; break;
    case VK_FORMAT_ETC2_R8G8B8_UNORM_BLOCK: format = VK_FORMAT_ETC2_R8G8B8_SRGB_BLOCK; break;
    case VK_FORMAT_ETC2_R8G8B8A8_UNORM_BLOCK: format = VK_FORMAT_ETC2_R8G8B8A8_SRGB_BLOCK; break;
    case VK_FORMAT_ASTC_4x4_UNORM_BLOCK: format = VK_FORMAT_ASTC_4x4_SRGB_BLOCK; break;
    default: return VK_FORMAT_UNDEFINED;
    }
    VkFormatProperties fp;
    vkGetPhysicalDeviceFormatProperties(void_vk_gpu(), format, &fp);
    VkFormatFeatureFlags needed = VK_FORMAT_FEATURE_SAMPLED_IMAGE_BIT;
    if (attach) needed |= VK_FORMAT_FEATURE_COLOR_ATTACHMENT_BIT | VK_FORMAT_FEATURE_COLOR_ATTACHMENT_BLEND_BIT;
    return (fp.optimalTilingFeatures & needed) == needed ? format : VK_FORMAT_UNDEFINED;
}

static int block_format(VkFormat f)
{
    return f == VK_FORMAT_BC1_RGBA_UNORM_BLOCK || f == VK_FORMAT_BC2_UNORM_BLOCK || f == VK_FORMAT_BC3_UNORM_BLOCK ||
        f == VK_FORMAT_ETC2_R8G8B8_UNORM_BLOCK || f == VK_FORMAT_ETC2_R8G8B8A8_UNORM_BLOCK || f == VK_FORMAT_ASTC_4x4_UNORM_BLOCK;
}

static VkComponentSwizzle swizzle_one(GLint s)
{
    if (s == GL_RED) return VK_COMPONENT_SWIZZLE_R;
    if (s == GL_GREEN) return VK_COMPONENT_SWIZZLE_G;
    if (s == GL_BLUE) return VK_COMPONENT_SWIZZLE_B;
    if (s == GL_ALPHA) return VK_COMPONENT_SWIZZLE_A;
    if (s == GL_ZERO) return VK_COMPONENT_SWIZZLE_ZERO;
    if (s == GL_ONE) return VK_COMPONENT_SWIZZLE_ONE;
    return VK_COMPONENT_SWIZZLE_IDENTITY;
}

static void sampling_swizzle(const d3d_format *f, uint32_t usage, VkComponentMapping *out)
{
    GLint sw[4] = { GL_RED, GL_GREEN, GL_BLUE, GL_ALPHA };
    if (f) {
        sw[0] = f->swizzle[0]; sw[1] = f->swizzle[1]; sw[2] = f->swizzle[2]; sw[3] = f->swizzle[3];
        if ((usage & D3DUSAGE_RENDERTARGET) && (f->d3d == 21 || f->d3d == 22 || f->d3d == 35)) {
            sw[0] = GL_RED; sw[1] = GL_GREEN; sw[2] = GL_BLUE;
            sw[3] = f->d3d == 22 ? GL_ONE : GL_ALPHA;
        }
    }
    out->r = swizzle_one(sw[0]);
    out->g = swizzle_one(sw[1]);
    out->b = swizzle_one(sw[2]);
    out->a = swizzle_one(sw[3]);
}

static VkImageView make_view_levels(VkImage image, VkFormat format, VkImageViewType type, uint32_t layer, uint32_t layers,
    uint32_t levels, VkComponentMapping sw, int depth, int stencil);

static VkImageView make_view(VkImage image, VkFormat format, VkImageViewType type, uint32_t layer, uint32_t layers,
    VkComponentMapping sw, int depth, int stencil)
{
    return make_view_levels(image, format, type, layer, layers, 1, sw, depth, stencil);
}

static VkImageView make_view_levels(VkImage image, VkFormat format, VkImageViewType type, uint32_t layer, uint32_t layers,
    uint32_t levels, VkComponentMapping sw, int depth, int stencil)
{
    VkImageViewCreateInfo vi = {0};
    vi.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO;
    vi.image = image;
    vi.viewType = type;
    vi.format = format;
    vi.components = sw;
    vi.subresourceRange.aspectMask = depth ? (VK_IMAGE_ASPECT_DEPTH_BIT | (stencil ? VK_IMAGE_ASPECT_STENCIL_BIT : 0)) :
        VK_IMAGE_ASPECT_COLOR_BIT;
    vi.subresourceRange.levelCount = levels ? levels : 1;
    vi.subresourceRange.baseArrayLayer = layer;
    vi.subresourceRange.layerCount = layers;
    VkImageView view = VK_NULL_HANDLE;
    if (vkCreateImageView(void_vk_device(), &vi, NULL, &view) != VK_SUCCESS) return VK_NULL_HANDLE;
    return view;
}

static vk_img *alloc_img(void *key)
{
    for (int i = 0; i < image_count; ++i)
        if (images[i].dead && !images[i].image) return &images[i];
    if (image_count >= IMG_MAX) return NULL;
    return &images[image_count++];
}

__attribute__((unused)) static vk_img *find_img(void *key)
{
    if (!key) return NULL;
    for (int i = 0; i < image_count; ++i)
        if (!images[i].dead && images[i].key == key) return &images[i];
    return NULL;
}

/* attach: a render target or depth buffer. Everything else is only sampled
 * and copied into; a block format is never an attachment (a driver need not
 * offer COLOR_ATTACHMENT for it, and most do not) nor a blit source. */
static vk_img *create_img(void *key, uint32_t w, uint32_t h, uint32_t layers, uint32_t levels, VkFormat format, int depth,
    int stencil, int cube, int attach, VkComponentMapping sw)
{
    if (!w) w = 1;
    if (!h) h = 1;
    if (!layers) layers = 1;
    if (!levels) levels = 1;
    if (levels > 15) levels = 15;
    int block = block_format(format);
    if (block) attach = 0;
    vk_img *im = alloc_img(key);
    if (!im) return NULL;
    memset(im, 0, sizeof *im);
    im->key = key;
    im->w = w;
    im->h = h;
    im->layers = layers;
    im->format = format;
    im->depth = depth;
    im->stencil = stencil;
    im->cube = cube;
    im->levels = levels;
    im->block = block;
    im->attach = attach;
    im->sw = sw;
    im->layout = VK_IMAGE_LAYOUT_UNDEFINED;
    VkImageCreateInfo ii = {0};
    ii.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO;
    ii.imageType = VK_IMAGE_TYPE_2D;
    ii.format = format;
    ii.extent.width = w;
    ii.extent.height = h;
    ii.extent.depth = 1;
    ii.mipLevels = levels;
    ii.arrayLayers = layers;
    ii.samples = VK_SAMPLE_COUNT_1_BIT;
    ii.tiling = VK_IMAGE_TILING_OPTIMAL;
    ii.usage = VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_SAMPLED_BIT;
    if (!block) ii.usage |= VK_IMAGE_USAGE_TRANSFER_SRC_BIT;          /* StretchRect and the mip chain read it */
    if (attach) ii.usage |= depth ? VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT : VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT;
    if (cube) ii.flags = VK_IMAGE_CREATE_CUBE_COMPATIBLE_BIT;
    im->srgb_format = srgb_format(format, attach);
    if (im->srgb_format) ii.flags |= VK_IMAGE_CREATE_MUTABLE_FORMAT_BIT;
    VkDevice dev = void_vk_device();
    VkResult made = vkCreateImage(dev, &ii, NULL, &im->image);
    if (made == VK_ERROR_FORMAT_NOT_SUPPORTED && im->srgb_format) {
        im->srgb_format = VK_FORMAT_UNDEFINED;
        ii.flags &= ~VK_IMAGE_CREATE_MUTABLE_FORMAT_BIT;
        made = vkCreateImage(dev, &ii, NULL, &im->image);
    }
    if (made != VK_SUCCESS) {
        static int refused;
        if (refused++ < 8) void_log("[vk] image %ux%u levels %u format %d usage %X refused (%d)", w, h, levels, (int)format,
            (unsigned)ii.usage, (int)made);
        im->dead = 1;
        im->image = VK_NULL_HANDLE;
        return NULL;
    }
    VkMemoryRequirements req;
    vkGetImageMemoryRequirements(dev, im->image, &req);
    uint32_t type = mem_type(req.memoryTypeBits, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
    if (type == 0xFFFFFFFFu) type = mem_type(req.memoryTypeBits, 0);
    VkMemoryAllocateInfo ai = {0};
    ai.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
    ai.allocationSize = req.size;
    ai.memoryTypeIndex = type;
    if (type == 0xFFFFFFFFu || vkAllocateMemory(dev, &ai, NULL, &im->memory) != VK_SUCCESS ||
        vkBindImageMemory(dev, im->image, im->memory, 0) != VK_SUCCESS) {
        static int oom;
        once(&oom, "[vk] image allocation failed (%u bytes)", (int)req.size, 0);
        im->dead = 1;
        if (im->image) vkDestroyImage(dev, im->image, NULL);
        im->image = VK_NULL_HANDLE;
        return NULL;
    }
    VkComponentMapping id = { VK_COMPONENT_SWIZZLE_IDENTITY, VK_COMPONENT_SWIZZLE_IDENTITY, VK_COMPONENT_SWIZZLE_IDENTITY,
        VK_COMPONENT_SWIZZLE_IDENTITY };
    /* Framebuffer attachments must have identity component mapping. Sampling
     * gets a separate view with the original D3D texture's channels. */
    im->view = make_view(im->image, format, VK_IMAGE_VIEW_TYPE_2D, 0, 1, attach ? id : sw, depth, stencil);
    if (cube) {
        im->cube_view = make_view(im->image, format, VK_IMAGE_VIEW_TYPE_CUBE, 0, 6, sw, 0, 0);
        for (uint32_t face = 0; attach && face < layers && face < 6; ++face)
            im->face_view[face] = make_view(im->image, format, VK_IMAGE_VIEW_TYPE_2D, face, 1, id, 0, 0);
    }
    ++upload_images;
    return im->view ? im : NULL;
}

/* The levels from 0 that hold texels: a level never written is not sampled. */
static uint32_t filled_levels(const vk_img *im)
{
    uint32_t n = 0;
    while (n < im->levels && (im->filled & (1u << n))) ++n;
    return n ? n : 1;
}

/* What a draw samples: every level that holds texels. The views follow the
 * uploads; a replaced view stays until its frame has been submitted. */
static VkImageView sampling_view(vk_img *im, int cube, int srgb)
{
    uint32_t want = filled_levels(im);
    if (srgb && im->srgb_format) {
        if (!im->srgb_sample_view || want != im->srgb_levels) {
            retire_view(im->srgb_sample_view);
            im->srgb_sample_view = make_view_levels(im->image, im->srgb_format,
                cube ? VK_IMAGE_VIEW_TYPE_CUBE : VK_IMAGE_VIEW_TYPE_2D, 0, cube ? 6 : 1, want, im->sw, 0, 0);
            im->srgb_levels = want;
        }
        if (im->srgb_sample_view) return im->srgb_sample_view;
    }
    if (im->levels < 2 && !im->attach) return cube ? im->cube_view : im->view;
    if (want != im->view_levels || (!im->cube && !im->sample_view)) {
        if (im->cube) {
            retire_view(im->cube_view);
            im->cube_view = make_view_levels(im->image, im->format, VK_IMAGE_VIEW_TYPE_CUBE, 0, 6, want, im->sw, 0, 0);
        } else {
            retire_view(im->sample_view);
            im->sample_view = make_view_levels(im->image, im->format, VK_IMAGE_VIEW_TYPE_2D, 0, 1, want, im->sw, im->depth, 0);
        }
        im->view_levels = want;
    }
    if (im->cube) return (cube && im->cube_view) ? im->cube_view : im->view;
    return im->sample_view;
}

static vk_img *image_for_texture(d3d_texture *t)
{
    if (!t || t->rtype == D3DRTYPE_VOLUMETEXTURE) return NULL;
    if (t->vk) return (vk_img *)t->vk;
    vk_img *im = NULL;
    uint32_t w = t->gw ? t->gw : t->width;
    uint32_t h = t->gh ? t->gh : t->height;
    int cube = t->rtype == D3DRTYPE_CUBETEXTURE;
    GLenum internal = t->gl_internal ? t->gl_internal : (t->fmt ? t->fmt->internal : GL_RGBA8);
    int depth = t->fmt && t->fmt->depth;
    VkComponentMapping sw;
    sampling_swizzle(t->fmt, t->usage | (depth ? 0 : (t->usage & D3DUSAGE_RENDERTARGET)), &sw);
    if (!(t->usage & D3DUSAGE_RENDERTARGET) && t->fmt && !depth)
        sampling_swizzle(t->fmt, t->usage, &sw);
    int attach = depth || (t->usage & (D3DUSAGE_RENDERTARGET | D3DUSAGE_DEPTHSTENCIL));
    /* A target keeps one level unless D3D makes its chain itself (AUTOGENMIPMAP: rebuilt after a
     * render, mips_dirty); a texture the game or the loader fills keeps all of its own. */
    uint32_t levels = attach ? ((t->usage & D3DUSAGE_AUTOGENMIPMAP) && !depth ? t->levels : 1u) : t->levels;
    uint32_t most = 1;
    for (uint32_t m = w > h ? w : h; m > 1; m >>= 1) ++most;
    if (levels > most) levels = most;
    VkFormat format = vk_of_gl(internal, depth, t->fmt && t->fmt->stencil);
    if (block_format(format) && !void_vk_format_sampled(format)) {
        static int said;
        once(&said, "[vk] block format %d is not sampled by this driver: a texture %u wide is not drawn", (int)format, (int)w);
        return NULL;
    }
    im = create_img(t, w, h, cube ? 6u : 1u, levels, format, depth, t->fmt && t->fmt->stencil, cube, attach, sw);
    t->vk = im;
    return im;
}

static vk_img *image_for_surface(d3d_surface *s)
{
    if (!s || !s->fmt || !s->fmt->internal) return NULL;
    if (s->container && s->level == 0) return image_for_texture(s->container);
    if (s->container) return NULL;
    if (s->vk) return (vk_img *)s->vk;
    vk_img *im = NULL;
    uint32_t w = 0, h = 0;
    d3d_surface_gl_size(s, &w, &h);
    VkComponentMapping sw;
    uint32_t usage = s->usage | (s->fmt->depth ? 0 : D3DUSAGE_RENDERTARGET);
    sampling_swizzle(s->fmt, usage, &sw);
    im = create_img(s, w, h, 1, 1, vk_of_gl(s->fmt->internal, s->fmt->depth, s->fmt->stencil), s->fmt->depth,
        s->fmt->stencil, 0, 1, sw);
    s->vk = im;
    return im;
}

static VkImageView attachment_view(d3d_surface *s, vk_img *im, int srgb, VkFormat *format)
{
    uint32_t face = im->cube && s->face < 6 ? s->face : 0;
    if (srgb && im->srgb_format) {
        if (!im->srgb_attachment[face]) {
            VkComponentMapping identity = {0};
            im->srgb_attachment[face] = make_view(im->image, im->srgb_format, VK_IMAGE_VIEW_TYPE_2D,
                face, 1, identity, 0, 0);
        }
        if (im->srgb_attachment[face]) {
            *format = im->srgb_format;
            return im->srgb_attachment[face];
        }
    }
    *format = im->format;
    return im->cube ? im->face_view[face] : im->view;
}

static int pass_uses(vk_img *im)
{
    if (!pass_open || !im) return 0;
    if (pass_depth == im) return 1;
    for (int i = 0; i < pass_ncolor; ++i) if (pass_color[i] == im) return 1;
    return 0;
}

static int texture_is_target(const d3d_device *d, const d3d_texture *t)
{
    if (d->ds && d->ds->container == t) return 1;
    for (int i = 0; i < 4; ++i) if (d->rt[i] && d->rt[i]->container == t) return 1;
    return 0;
}

static void end_pass(void);

static void barrier_to(vk_img *im, VkImageLayout want)
{
    if (pending_has(im)) flush_pending_clear();
    if (!im || !im->image || im->layout == want) return;
    end_pass();
    if (im->layout == want) return;
    VkImageAspectFlags aspect = im->depth ? (VK_IMAGE_ASPECT_DEPTH_BIT | (im->stencil ? VK_IMAGE_ASPECT_STENCIL_BIT : 0)) :
        VK_IMAGE_ASPECT_COLOR_BIT;
    VkAccessFlags src = 0, dst = 0;
    VkPipelineStageFlags ss = VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, ds = VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT;
    switch (im->layout) {
    case VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL:
        src = VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT; ss = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT; break;
    case VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL:
        src = VK_ACCESS_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT;
        ss = VK_PIPELINE_STAGE_LATE_FRAGMENT_TESTS_BIT; break;
    case VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL:
        src = VK_ACCESS_SHADER_READ_BIT;
        ss = VK_PIPELINE_STAGE_VERTEX_SHADER_BIT | VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT; break;
    case VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL:
        src = VK_ACCESS_TRANSFER_WRITE_BIT; ss = VK_PIPELINE_STAGE_TRANSFER_BIT; break;
    case VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL:
        src = VK_ACCESS_TRANSFER_READ_BIT; ss = VK_PIPELINE_STAGE_TRANSFER_BIT; break;
    default: break;
    }
    switch (want) {
    case VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL:
        dst = VK_ACCESS_COLOR_ATTACHMENT_READ_BIT | VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT;
        ds = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT; break;
    case VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL:
        dst = VK_ACCESS_DEPTH_STENCIL_ATTACHMENT_READ_BIT | VK_ACCESS_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT;
        ds = VK_PIPELINE_STAGE_EARLY_FRAGMENT_TESTS_BIT | VK_PIPELINE_STAGE_LATE_FRAGMENT_TESTS_BIT; break;
    case VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL:
        /* VK4: the fragment stage only. A vertex stage here would hold the
         * next pass's vertex and tiling work until this pass's fragments end;
         * a vertex texture asks for its stage in barrier_for_sampling. */
        dst = VK_ACCESS_SHADER_READ_BIT;
        ds = VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT; break;
    case VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL:
        dst = VK_ACCESS_TRANSFER_WRITE_BIT; ds = VK_PIPELINE_STAGE_TRANSFER_BIT; break;
    case VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL:
        dst = VK_ACCESS_TRANSFER_READ_BIT; ds = VK_PIPELINE_STAGE_TRANSFER_BIT; break;
    case VK_IMAGE_LAYOUT_PRESENT_SRC_KHR:
        dst = 0; ds = VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT; break;
    default: break;
    }
    VkImageMemoryBarrier b = {0};
    b.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
    b.srcAccessMask = src;
    b.dstAccessMask = dst;
    b.oldLayout = im->layout;
    b.newLayout = want;
    b.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.image = im->image;
    b.subresourceRange.aspectMask = aspect;
    b.subresourceRange.levelCount = im->levels ? im->levels : 1;
    b.subresourceRange.layerCount = im->layers ? im->layers : 1;
    vkCmdPipelineBarrier(void_vk_cmd(), ss, ds, 0, 0, NULL, 0, NULL, 1, &b);
    im->layout = want;
    im->read_stages = want == VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL ? ds : 0;
}

/* Sampled by `stage`: the transition, plus a barrier that makes the last
 * writes visible to a stage the transition did not cover (a vertex texture). */
static void barrier_for_sampling(vk_img *im, VkPipelineStageFlags stage)
{
    barrier_to(im, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL);
    if (!im || !im->image || im->layout != VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL ||
        (im->read_stages & stage) == stage) return;
    end_pass();
    VkImageMemoryBarrier b = {0};
    b.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
    b.srcAccessMask = VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT | VK_ACCESS_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT |
        VK_ACCESS_TRANSFER_WRITE_BIT;
    b.dstAccessMask = VK_ACCESS_SHADER_READ_BIT;
    b.oldLayout = b.newLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
    b.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.image = im->image;
    b.subresourceRange.aspectMask = im->depth ? (VK_IMAGE_ASPECT_DEPTH_BIT | (im->stencil ? VK_IMAGE_ASPECT_STENCIL_BIT : 0)) :
        VK_IMAGE_ASPECT_COLOR_BIT;
    b.subresourceRange.levelCount = im->levels ? im->levels : 1;
    b.subresourceRange.layerCount = im->layers ? im->layers : 1;
    vkCmdPipelineBarrier(void_vk_cmd(), VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT |
        VK_PIPELINE_STAGE_LATE_FRAGMENT_TESTS_BIT | VK_PIPELINE_STAGE_TRANSFER_BIT, stage, 0, 0, NULL, 0, NULL, 1, &b);
    im->read_stages |= stage;
    ++vertex_read_barriers;
}

static void end_pass(void)
{
    if (!pass_open) return;
    vkCmdEndRenderPass(void_vk_cmd());
    pass_open = 0;
    /* The pass's final layouts. Sampling, blits, uploads and present each call
     * barrier_to first, so a target that is only drawn again needs no round trip. */
    for (int i = 0; i < pass_ncolor; ++i) pass_color[i]->layout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
    if (pass_depth) pass_depth->layout = VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL;
    pass_ncolor = 0;
    pass_depth = NULL;
}

static uint32_t pass_signature(VkFormat *colors, int n, VkFormat depth)
{
    uint32_t h = (uint32_t)n * 0x9E3779B9u ^ (uint32_t)depth;
    for (int i = 0; i < n; ++i) h = h * 16777619u ^ (uint32_t)colors[i];
    return h ? h : 1u;
}

static VkRenderPass render_pass(VkFormat *colors, int n, VkFormat depth, uint32_t clear_mask)
{
    uint32_t sig = pass_signature(colors, n, depth) ^ (clear_mask * 0x85EBCA6Bu);
    for (int i = 0; i < pass_count; ++i) if (pass_key[i] == sig) return passes[i];
    if (pass_count >= 64) return VK_NULL_HANDLE;
    VkAttachmentDescription att[5];
    memset(att, 0, sizeof att);
    VkAttachmentReference cref[4];
    memset(cref, 0, sizeof cref);
    int na = 0;
    for (int i = 0; i < n; ++i) {
        att[na].format = colors[i];
        att[na].samples = VK_SAMPLE_COUNT_1_BIT;
        att[na].loadOp = (clear_mask >> i & 1u) ? VK_ATTACHMENT_LOAD_OP_CLEAR : VK_ATTACHMENT_LOAD_OP_LOAD;
        att[na].storeOp = VK_ATTACHMENT_STORE_OP_STORE;
        att[na].stencilLoadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
        att[na].stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE;
        att[na].initialLayout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
        att[na].finalLayout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
        cref[i].attachment = (uint32_t)na;
        cref[i].layout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
        ++na;
    }
    VkAttachmentReference dref = {0};
    int has_depth = depth != VK_FORMAT_UNDEFINED;
    if (has_depth) {
        att[na].format = depth;
        att[na].samples = VK_SAMPLE_COUNT_1_BIT;
        att[na].loadOp = (clear_mask & 16u) ? VK_ATTACHMENT_LOAD_OP_CLEAR : VK_ATTACHMENT_LOAD_OP_LOAD;
        att[na].storeOp = VK_ATTACHMENT_STORE_OP_STORE;
        att[na].stencilLoadOp = (clear_mask & 32u) ? VK_ATTACHMENT_LOAD_OP_CLEAR : VK_ATTACHMENT_LOAD_OP_LOAD;
        att[na].stencilStoreOp = VK_ATTACHMENT_STORE_OP_STORE;
        att[na].initialLayout = VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL;
        att[na].finalLayout = VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL;
        dref.attachment = (uint32_t)na;
        dref.layout = VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL;
        ++na;
    }
    VkSubpassDescription sub = {0};
    sub.pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS;
    sub.colorAttachmentCount = (uint32_t)n;
    sub.pColorAttachments = n ? cref : NULL;
    sub.pDepthStencilAttachment = has_depth ? &dref : NULL;
    VkSubpassDependency dep = {0};
    dep.srcSubpass = VK_SUBPASS_EXTERNAL;
    dep.dstSubpass = 0;
    dep.srcStageMask = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT | VK_PIPELINE_STAGE_LATE_FRAGMENT_TESTS_BIT |
        VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT;
    dep.dstStageMask = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT | VK_PIPELINE_STAGE_EARLY_FRAGMENT_TESTS_BIT;
    dep.srcAccessMask = VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT | VK_ACCESS_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT |
        VK_ACCESS_SHADER_READ_BIT;
    dep.dstAccessMask = VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT | VK_ACCESS_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT;
    VkRenderPassCreateInfo rpi = {0};
    rpi.sType = VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO;
    rpi.attachmentCount = (uint32_t)na;
    rpi.pAttachments = att;
    rpi.subpassCount = 1;
    rpi.pSubpasses = &sub;
    rpi.dependencyCount = 1;
    rpi.pDependencies = &dep;
    VkRenderPass pass = VK_NULL_HANDLE;
    if (vkCreateRenderPass(void_vk_device(), &rpi, NULL, &pass) != VK_SUCCESS) return VK_NULL_HANDLE;
    pass_key[pass_count] = sig;
    passes[pass_count] = pass;
    return passes[pass_count++];
}

static VkFramebuffer framebuffer_for(VkRenderPass pass, VkImageView *views, int n, uint32_t w, uint32_t h)
{
    uint64_t key = ((uint64_t)(uintptr_t)pass << 1) ^ ((uint64_t)w << 32) ^ h;
    for (int i = 0; i < n; ++i) key = key * 1315423911u ^ (uint64_t)(uintptr_t)views[i];
    for (int i = 0; i < fb_count; ++i) if (fb_key[i] == key) return fbs[i];
    if (fb_count >= FB_MAX) {
        static int full;
        once(&full, "[vk] framebuffer table full (%d)", FB_MAX, 0);
        return VK_NULL_HANDLE;
    }
    VkFramebufferCreateInfo fi = {0};
    fi.sType = VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO;
    fi.renderPass = pass;
    fi.attachmentCount = (uint32_t)n;
    fi.pAttachments = views;
    fi.width = w;
    fi.height = h;
    fi.layers = 1;
    VkFramebuffer fb = VK_NULL_HANDLE;
    if (vkCreateFramebuffer(void_vk_device(), &fi, NULL, &fb) != VK_SUCCESS) return VK_NULL_HANDLE;
    fb_key[fb_count] = key;
    fbs[fb_count] = fb;
    memset(fb_views[fb_count], 0, sizeof fb_views[fb_count]);
    for (int i = 0; i < n && i < 5; ++i) fb_views[fb_count][i] = views[i];
    return fbs[fb_count++];
}

static int resolve_targets(d3d_device *d, d3d_surface *fill, target_set *t)
{
    memset(t, 0, sizeof *t);
    for (int i = 0, count = fill ? 1 : 4; i < count; ++i) {
        d3d_surface *s = fill ? fill : d->rt[i];
        if (!s || !s->fmt || !s->fmt->internal || s->fmt->depth) break;
        vk_img *im = image_for_surface(s);
        if (!im || !im->attach) return 0;
        if (s->container && (s->container->usage & D3DUSAGE_AUTOGENMIPMAP) && s->container->levels > 1)
            s->container->mips_dirty = 1;
        t->color[t->n] = im;
        t->views[t->n] = attachment_view(s, im, !fill && t->n == 0 && d->st.rs[194], &t->formats[t->n]);  /* D3DRS_SRGBWRITEENABLE */
        if (!t->views[t->n]) return 0;
        ++t->n;
    }
    if (!t->n) return 0;
    if (!fill && d->ds && d->ds->fmt && d->ds->fmt->depth) {
        vk_img *depth = image_for_surface(d->ds);
        if (depth && (!depth->attach || depth->w != t->color[0]->w || depth->h != t->color[0]->h)) depth = NULL;
        t->depth = depth;
    }
    if (t->depth) t->views[t->n] = t->depth->view;
    t->nv = t->n + (t->depth != NULL);
    return 1;
}

static int same_targets(const target_set *a, const target_set *b)
{
    return a->n == b->n && a->depth == b->depth && a->nv == b->nv && a->color[0]->w == b->color[0]->w &&
        a->color[0]->h == b->color[0]->h && !memcmp(a->views, b->views, (size_t)a->nv * sizeof *a->views);
}

static int pass_matches(const target_set *t)
{
    return pass_open && pass_ncolor == t->n && pass_depth == t->depth && pass_w == t->color[0]->w &&
        pass_h == t->color[0]->h && !memcmp(pass_views, t->views, (size_t)t->nv * sizeof *t->views);
}

static int open_pass(const target_set *t, uint32_t clear_mask, const VkClearValue *values)
{
    end_pass();
    for (int i = 0; i < t->n; ++i) barrier_to(t->color[i], VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL);
    if (t->depth) barrier_to(t->depth, VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL);
    VkFormat formats[4];
    memcpy(formats, t->formats, sizeof formats);
    VkFormat dfmt = t->depth ? t->depth->format : VK_FORMAT_UNDEFINED;
    /* Passes that differ only in load ops are compatible: one framebuffer serves both. */
    VkRenderPass base = render_pass(formats, t->n, dfmt, 0);
    VkRenderPass pass = clear_mask ? render_pass(formats, t->n, dfmt, clear_mask) : base;
    VkFramebuffer fb = base && pass ? framebuffer_for(base, (VkImageView *)t->views, t->nv, t->color[0]->w, t->color[0]->h)
                                    : VK_NULL_HANDLE;
    if (!fb) return 0;
    VkRenderPassBeginInfo rp = {0};
    rp.sType = VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO;
    rp.renderPass = pass;
    rp.framebuffer = fb;
    rp.renderArea.extent.width = t->color[0]->w;
    rp.renderArea.extent.height = t->color[0]->h;
    if (clear_mask) {
        rp.clearValueCount = (uint32_t)t->nv;
        rp.pClearValues = values;
    }
    vkCmdBeginRenderPass(void_vk_cmd(), &rp, VK_SUBPASS_CONTENTS_INLINE);
    ++pass_begins;
    if (clear_mask) ++pass_clear_begins;
    pass_open = 1;
    pass_fb = fb;
    pass_ncolor = t->n;
    pass_depth = t->depth;
    pass_w = t->color[0]->w;
    pass_h = t->color[0]->h;
    memcpy(pass_views, t->views, (size_t)t->nv * sizeof *t->views);
    memcpy(pass_formats, t->formats, (size_t)t->n * sizeof *t->formats);
    for (int i = 0; i < t->n; ++i) pass_color[i] = t->color[i];
    return 1;
}

static void flush_pending_clear(void)
{
    if (!pclear.active) return;
    pclear.active = 0; /* before open_pass: its barriers must not recurse */
    target_set t = pclear.t;
    VkClearValue values[5];
    memcpy(values, pclear.values, sizeof values);
    if (open_pass(&t, pclear.mask, values)) {
        end_pass();
        ++pass_clear_flushes;
    }
}

static int begin_targets(d3d_device *d, d3d_surface *fill)
{
    target_set t;
    if (!resolve_targets(d, fill, &t)) return 0;
    if (!pclear.active && pass_matches(&t)) return 1;
    if (pclear.active) {
        end_pass();
        if (same_targets(&t, &pclear.t)) {
            uint32_t mask = pclear.mask;
            VkClearValue values[5];
            memcpy(values, pclear.values, sizeof values);
            pclear.active = 0;
            return open_pass(&t, mask, values);
        }
        flush_pending_clear();
    }
    return open_pass(&t, 0, NULL);
}

static void rect_to_image(d3d_surface *s, vk_img *im, int x, int y, int w, int h, VkRect2D *r)
{
    float kx = 1.f, ky = 1.f;
    if (s && s->width && s->height && im) {
        kx = (float)im->w / (float)s->width;
        ky = (float)im->h / (float)s->height;
    }
    int x0 = (int)lroundf((float)x * kx), y0 = (int)lroundf((float)y * ky);
    int x1 = (int)lroundf((float)(x + w) * kx), y1 = (int)lroundf((float)(y + h) * ky);
    uint32_t iw = im ? im->w : 1, ih = im ? im->h : 1;
    if (x0 < 0) x0 = 0;
    if (y0 < 0) y0 = 0;
    if (x1 > (int)iw) x1 = (int)iw;
    if (y1 > (int)ih) y1 = (int)ih;
    if (x1 < x0) x1 = x0;
    if (y1 < y0) y1 = y0;
    r->offset.x = x0;
    r->offset.y = y0;
    r->extent.width = (uint32_t)(x1 - x0);
    r->extent.height = (uint32_t)(y1 - y0);
}

static VkDescriptorSet stage_ubo_set(stage_buf *s)
{
    if (s->ubo_set) return s->ubo_set;
    VkDescriptorSetAllocateInfo dai = {0};
    dai.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO;
    dai.descriptorPool = ubo_pool;
    dai.descriptorSetCount = 1;
    dai.pSetLayouts = &ubo_layout;
    if (vkAllocateDescriptorSets(void_vk_device(), &dai, &s->ubo_set) != VK_SUCCESS) {
        static int full;
        once(&full, "[vk] uniform set pool exhausted", 0, 0);
        s->ubo_set = VK_NULL_HANDLE;
        return VK_NULL_HANDLE;
    }
    VkDescriptorBufferInfo bi = { s->buf, 0, ubo_range };
    VkWriteDescriptorSet w = {0};
    w.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
    w.dstSet = s->ubo_set;
    w.descriptorCount = 1;
    w.descriptorType = VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER_DYNAMIC;
    w.pBufferInfo = &bi;
    vkUpdateDescriptorSets(void_vk_device(), 1, &w, 0, NULL);
    return s->ubo_set;
}

/* A set is never rewritten after it was bound: a changed key takes a new one
 * from this slot's pool. Views and samplers live at least until this slot's
 * fence (deferred destruction), and the cache is dropped with the pool. */
static VkDescriptorSet sampler_set(VkDescriptorSetLayout layout, const VkDescriptorImageInfo *info, uint32_t n)
{
    uint64_t h = 1469598103934665603ull ^ n;
    for (uint32_t i = 0; i < n; ++i) {
        h = (h ^ (uint64_t)(uintptr_t)info[i].imageView) * 1099511628211ull;
        h = (h ^ (uint64_t)(uintptr_t)info[i].sampler) * 1099511628211ull;
    }
    h ^= h >> 29;
    uint32_t gen = set_gen_of[cur_slot];
    set_entry *e = &set_cache_of[cur_slot][(h ^ (h >> 17)) & (SET_CACHE - 1)];
    if (e->set && e->gen == gen && e->n == n && e->hash == h && !memcmp(e->info, info, n * sizeof *info)) {
        ++set_hits;
        return e->set;
    }
    VkDescriptorSet set;
    VkDescriptorSetAllocateInfo dai = {0};
    dai.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO;
    dai.descriptorPool = pool;
    dai.descriptorSetCount = 1;
    dai.pSetLayouts = &layout;
    if (vkAllocateDescriptorSets(void_vk_device(), &dai, &set) != VK_SUCCESS) {
        static int full;
        once(&full, "[vk] descriptor pool exhausted", 0, 0);
        return VK_NULL_HANDLE;
    }
    VkWriteDescriptorSet writes[16];
    memset(writes, 0, sizeof writes);
    for (uint32_t i = 0; i < n; ++i) {
        writes[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
        writes[i].dstSet = set;
        writes[i].dstBinding = i;
        writes[i].descriptorCount = 1;
        writes[i].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        writes[i].pImageInfo = &info[i];
    }
    vkUpdateDescriptorSets(void_vk_device(), n, writes, 0, NULL);
    ++set_misses;
    e->hash = h;
    e->gen = gen;
    e->n = n;
    memcpy(e->info, info, n * sizeof *info);
    e->set = set;
    return set;
}

static int ensure_layouts(void)
{
    if (draw_layout) return 1;
    VkDevice dev = void_vk_device();
    VkDescriptorSetLayoutBinding ubo = {0};
    ubo.binding = 0;
    ubo.descriptorType = VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER_DYNAMIC;
    ubo.descriptorCount = 1;
    ubo.stageFlags = VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT;
    VkDescriptorSetLayoutCreateInfo li = {0};
    li.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO;
    li.bindingCount = 1;
    li.pBindings = &ubo;
    if (vkCreateDescriptorSetLayout(dev, &li, NULL, &ubo_layout) != VK_SUCCESS) return 0;
    VkDescriptorSetLayoutBinding samp[16];
    memset(samp, 0, sizeof samp);
    for (int i = 0; i < 16; ++i) {
        samp[i].binding = (uint32_t)i;
        samp[i].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        samp[i].descriptorCount = 1;
        samp[i].stageFlags = VK_SHADER_STAGE_FRAGMENT_BIT;
    }
    li.bindingCount = 16;
    li.pBindings = samp;
    if (vkCreateDescriptorSetLayout(dev, &li, NULL, &ps_samp_layout) != VK_SUCCESS) return 0;
    for (int i = 0; i < 4; ++i) samp[i].stageFlags = VK_SHADER_STAGE_VERTEX_BIT;
    li.bindingCount = 4;
    if (vkCreateDescriptorSetLayout(dev, &li, NULL, &vs_samp_layout) != VK_SUCCESS) return 0;
    VkDescriptorSetLayout sets[4] = { ubo_layout, ubo_layout, ps_samp_layout, vs_samp_layout };
    VkPipelineLayoutCreateInfo pl = {0};
    pl.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO;
    pl.setLayoutCount = 4;
    pl.pSetLayouts = sets;
    if (vkCreatePipelineLayout(dev, &pl, NULL, &draw_layout) != VK_SUCCESS) return 0;
    VkDescriptorPoolSize sizes[2] = {0};
    sizes[0].type = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
    sizes[0].descriptorCount = 20u * DRAWS_MAX;
    sizes[1].type = VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER_DYNAMIC;
    sizes[1].descriptorCount = 2u;
    VkDescriptorPoolCreateInfo dpi = {0};
    dpi.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO;
    dpi.maxSets = 4u * DRAWS_MAX;
    dpi.poolSizeCount = 2;
    dpi.pPoolSizes = sizes;
    for (int i = 0; i < VOID_VK_FRAMES; ++i)
        if (vkCreateDescriptorPool(dev, &dpi, NULL, &pools[i]) != VK_SUCCESS) return 0;
    VkDescriptorPoolSize ubo_size = { VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER_DYNAMIC, (uint32_t)(VOID_VK_FRAMES * STAGE_CAP) };
    dpi.maxSets = (uint32_t)(VOID_VK_FRAMES * STAGE_CAP);
    dpi.poolSizeCount = 1;
    dpi.pPoolSizes = &ubo_size;
    if (vkCreateDescriptorPool(dev, &dpi, NULL, &ubo_pool) != VK_SUCCESS) return 0;
    VkSamplerCreateInfo si = {0};
    si.sType = VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO;
    si.magFilter = VK_FILTER_NEAREST;
    si.minFilter = VK_FILTER_NEAREST;
    si.addressModeU = si.addressModeV = si.addressModeW = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
    si.maxLod = 0.0f;
    if (vkCreateSampler(dev, &si, NULL, &sampler_nearest) != VK_SUCCESS) return 0;
    si.magFilter = VK_FILTER_LINEAR;
    si.minFilter = VK_FILTER_LINEAR;
    if (vkCreateSampler(dev, &si, NULL, &sampler_linear) != VK_SUCCESS) return 0;
    VkPhysicalDeviceProperties props;
    vkGetPhysicalDeviceProperties(void_vk_gpu(), &props);
    const void_vk_caps_t *caps = void_vk_caps();
    independent_blend = caps && caps->independent_blend;
    ubo_alignment = props.limits.minUniformBufferOffsetAlignment;
    if (!ubo_alignment) ubo_alignment = 256;
    ubo_range = props.limits.maxUniformBufferRange;
    if (ubo_range > UBO_SLACK) ubo_range = UBO_SLACK;
    booted_limits = 1;
    return 1;
}

static int make_dummy(VkImage *image, VkDeviceMemory *mem, VkImageView *view, VkImageViewType type, uint32_t layers)
{
    VkImageCreateInfo ii = {0};
    ii.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO;
    ii.imageType = type == VK_IMAGE_VIEW_TYPE_3D ? VK_IMAGE_TYPE_3D : VK_IMAGE_TYPE_2D;
    ii.format = VK_FORMAT_R8G8B8A8_UNORM;
    ii.extent.width = 1;
    ii.extent.height = 1;
    ii.extent.depth = 1;
    ii.mipLevels = 1;
    ii.arrayLayers = layers;
    ii.samples = VK_SAMPLE_COUNT_1_BIT;
    ii.tiling = VK_IMAGE_TILING_OPTIMAL;
    ii.usage = VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_SAMPLED_BIT;
    if (type == VK_IMAGE_VIEW_TYPE_CUBE) ii.flags = VK_IMAGE_CREATE_CUBE_COMPATIBLE_BIT;
    VkDevice dev = void_vk_device();
    if (vkCreateImage(dev, &ii, NULL, image) != VK_SUCCESS) return 0;
    VkMemoryRequirements req;
    vkGetImageMemoryRequirements(dev, *image, &req);
    uint32_t mt = mem_type(req.memoryTypeBits, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
    if (mt == 0xFFFFFFFFu) mt = mem_type(req.memoryTypeBits, 0);
    VkMemoryAllocateInfo ai = {0};
    ai.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
    ai.allocationSize = req.size;
    ai.memoryTypeIndex = mt;
    if (vkAllocateMemory(dev, &ai, NULL, mem) != VK_SUCCESS) return 0;
    vkBindImageMemory(dev, *image, *mem, 0);
    VkComponentMapping id = { VK_COMPONENT_SWIZZLE_IDENTITY, VK_COMPONENT_SWIZZLE_IDENTITY, VK_COMPONENT_SWIZZLE_IDENTITY,
        VK_COMPONENT_SWIZZLE_IDENTITY };
    *view = make_view(*image, VK_FORMAT_R8G8B8A8_UNORM, type, 0, layers, id, 0, 0);
    VkBuffer buf;
    VkDeviceSize off;
    uint8_t *dst = stage_alloc(4u * layers, 16, &buf, &off);
    if (!dst || !*view) return 0;
    for (uint32_t i = 0; i < layers; ++i) { dst[i * 4] = 255; dst[i * 4 + 1] = 255; dst[i * 4 + 2] = 255; dst[i * 4 + 3] = 255; }
    VkImageMemoryBarrier b = {0};
    b.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
    b.oldLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    b.newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
    b.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.image = *image;
    b.subresourceRange.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
    b.subresourceRange.levelCount = 1;
    b.subresourceRange.layerCount = layers;
    b.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
    vkCmdPipelineBarrier(void_vk_cmd(), VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, NULL, 0, NULL, 1, &b);
    VkBufferImageCopy region = {0};
    region.bufferOffset = off;
    region.imageSubresource.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
    region.imageSubresource.layerCount = layers;
    region.imageExtent.width = 1;
    region.imageExtent.height = 1;
    region.imageExtent.depth = 1;
    vkCmdCopyBufferToImage(void_vk_cmd(), buf, *image, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &region);
    b.oldLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
    b.newLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
    b.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
    b.dstAccessMask = VK_ACCESS_SHADER_READ_BIT;
    vkCmdPipelineBarrier(void_vk_cmd(), VK_PIPELINE_STAGE_TRANSFER_BIT,
        VK_PIPELINE_STAGE_VERTEX_SHADER_BIT | VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT, 0, 0, NULL, 0, NULL, 1, &b);
    return 1;
}

static int ensure_dummies(void)
{
    if (dummy_view) return 1;
    end_pass();   /* Clear may have opened a render pass before the first draw. */
    if (!make_dummy(&dummy_image, &dummy_mem, &dummy_view, VK_IMAGE_VIEW_TYPE_2D, 1)) return 0;
    if (!make_dummy(&dummy_cube_image, &dummy_cube_mem, &dummy_cube_view, VK_IMAGE_VIEW_TYPE_CUBE, 6)) return 0;
    if (!make_dummy(&dummy_3d_image, &dummy_3d_mem, &dummy_3d_view, VK_IMAGE_VIEW_TYPE_3D, 1)) return 0;
    return 1;
}

static VkSamplerAddressMode address_mode(uint32_t a)
{
    switch (a) {
    case 2: return VK_SAMPLER_ADDRESS_MODE_MIRRORED_REPEAT;
    case 3: return VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
    case 4: return VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_BORDER;
    case 5: return VK_SAMPLER_ADDRESS_MODE_MIRRORED_REPEAT;      /* MIRRORONCE: closest in core, as the GLES side */
    default: return VK_SAMPLER_ADDRESS_MODE_REPEAT;
    }
}

/* The D3D sampler state of a slot for the texture bound to it: the same key
 * the GLES side makes its sampler objects from (d3d9_gl.c, sampler_for). */
static VkSampler sampler_for_slot(const uint32_t *state, const d3d_texture *t, const vk_img *im)
{
    if (!state || !t || !im) return sampler_linear;
    uint32_t ss[14];
    memcpy(ss, state, sizeof ss);
    int no_filter = t->fmt && (t->fmt->depth || (t->fmt->is_float &&
        t->fmt->gl_bits / (t->fmt->format == GL_RED ? 1 : t->fmt->format == GL_RG ? 2 : 4) >= 32));
    uint32_t levels = im->levels > 1 ? filled_levels(im) : 1;
    if (levels < 2) ss[7] = 0;   /* no mip chain: D3D samples level 0 whatever MIPFILTER says */
    uint32_t key[9] = { ss[1], ss[2], ss[3], ss[4], no_filter ? 1 : ss[5], no_filter ? 1 : ss[6],
        no_filter ? (ss[7] ? 1u : 0u) : ss[7], ss[10], ss[9] > t->lod ? ss[9] : t->lod };
    for (int i = 0; i < sampler_count; ++i)
        if (!memcmp(samplers[i].key, key, sizeof key)) return samplers[i].sampler;
    if (sampler_count >= SAMPLER_MAX) return key[4] >= 2 ? sampler_linear : sampler_nearest;
    uint32_t mag = key[4], min = key[5], mip = key[6];
    VkSamplerCreateInfo si = {0};
    si.sType = VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO;
    si.magFilter = mag >= 2 ? VK_FILTER_LINEAR : VK_FILTER_NEAREST;
    si.minFilter = min >= 2 ? VK_FILTER_LINEAR : VK_FILTER_NEAREST;
    si.mipmapMode = mip >= 2 ? VK_SAMPLER_MIPMAP_MODE_LINEAR : VK_SAMPLER_MIPMAP_MODE_NEAREST;
    si.addressModeU = address_mode(key[0]);
    si.addressModeV = address_mode(key[1]);
    si.addressModeW = address_mode(key[2]);
    /* Vulkan 1.0 has three border colours; the game's are black or white. */
    uint32_t bc = key[3];
    si.borderColor = (bc >> 24) < 128 ? VK_BORDER_COLOR_FLOAT_TRANSPARENT_BLACK :
        ((bc & 0xFF) + ((bc >> 8) & 0xFF) + ((bc >> 16) & 0xFF) >= 384 ? VK_BORDER_COLOR_FLOAT_OPAQUE_WHITE :
        VK_BORDER_COLOR_FLOAT_OPAQUE_BLACK);
    const void_vk_caps_t *caps = void_vk_caps();
    float limit = caps ? caps->max_anisotropy : 1.0f;
    float aniso = (min == 3 || mag == 3) ? (float)(key[7] ? key[7] : 1) : 1.0f;
    if (aniso > limit) aniso = limit;
    if (aniso > 1.0f) { si.anisotropyEnable = VK_TRUE; si.maxAnisotropy = aniso; }
    else si.maxAnisotropy = 1.0f;
    si.minLod = (float)key[8];
    si.maxLod = mip ? 1000.0f : 0.25f;      /* 0.25: level 0 alone, with the min and mag filters as set */
    if (si.maxLod < si.minLod) si.maxLod = si.minLod;
    VkSampler s = VK_NULL_HANDLE;
    if (vkCreateSampler(void_vk_device(), &si, NULL, &s) != VK_SUCCESS) return key[4] >= 2 ? sampler_linear : sampler_nearest;
    memcpy(samplers[sampler_count].key, key, sizeof key);
    samplers[sampler_count++].sampler = s;
    return s;
}

static int parse_block(const char *src, block_cache *out)
{
    out->count = 0;
    out->bytes = 0;
    if (!src) return 0;
    uint32_t off = 0;
    const char *p = src;
    while (out->count < BLOCK_MAX) {
        const char *u = strstr(p, "uniform ");
        if (!u) break;
        p = u + 8;
        while (*p == ' ') ++p;
        if (!strncmp(p, "highp ", 6)) p += 6;
        else if (!strncmp(p, "mediump ", 8)) p += 8;
        else if (!strncmp(p, "lowp ", 5)) p += 5;
        if (!strncmp(p, "sampler", 7)) continue;
        int kind = -1;
        if (!strncmp(p, "ivec4 ", 6)) { kind = 1; p += 6; }
        else if (!strncmp(p, "vec4 ", 5)) { kind = 0; p += 5; }
        else if (!strncmp(p, "vec2 ", 5)) { kind = 4; p += 5; }
        else if (!strncmp(p, "bool ", 5)) { kind = 2; p += 5; }
        else if (!strncmp(p, "float ", 6)) { kind = 3; p += 6; }
        else if (!strncmp(p, "int ", 4)) { kind = 5; p += 4; }
        else continue;
        while (*p == ' ') ++p;
        block_member *m = &out->m[out->count];
        memset(m, 0, sizeof *m);
        int ni = 0;
        while (p[ni] && (isalnum((unsigned char)p[ni]) || p[ni] == '_') && ni < 47) { m->name[ni] = p[ni]; ++ni; }
        m->name[ni] = 0;
        p += ni;
        m->kind = kind;
        m->count = 1;
        m->is_array = *p == '[';
        if (m->is_array) m->count = atoi(p + 1);
        if (m->count < 1) m->count = 1;
        uint32_t align = 4, el = 4;
        if (kind == 0 || kind == 1) { align = 16; el = 16; }
        else if (kind == 4) { align = 8; el = 8; }
        uint32_t stride = el;
        if (m->is_array) {
            if (align < 16) align = 16;
            stride = (el + 15u) & ~15u;
            if (stride < align) stride = align;
        }
        off = (off + align - 1u) & ~(align - 1u);
        m->offset = off;
        m->stride = stride;
        off += stride * (uint32_t)m->count;
        out->count++;
    }
    /* glslc saw the half-pixel member that vulkanize inserts after vpFlip.
     * The stored source does not declare it, so the offset has to be added
     * here or the preconverted vertex stage reads a zero shift. */
    if (out->count < BLOCK_MAX && src && strstr(src, "uniform float vpFlip;") &&
        strstr(src, "gl_Position.y = gl_Position.y * vpFlip;") && !strstr(src, "vpHalfPixel")) {
        int flip = -1;
        for (int i = 0; i < out->count; ++i)
            if (!strcmp(out->m[i].name, "vpFlip")) flip = i;
        if (flip >= 0) {
            block_member *hp = &out->m[out->count];
            memset(hp, 0, sizeof *hp);
            memcpy(hp->name, "vpHalfPixel", 12);
            hp->kind = 4;
            hp->count = 1;
            uint32_t at = (out->m[flip].offset + 4u + 7u) & ~7u;
            hp->offset = at;
            hp->stride = 8;
            out->count++;
            if (at + 8u > off) off = at + 8u;
        }
    }
    out->bytes = (off + 15u) & ~15u;
    return out->count;
}

static block_cache *block_for(const d3d_shader *sh)
{
    uint32_t lo, hi;
    if (!sh) return NULL;
    if (sh->spirv_mod == 0xffffffffu && !sh->spirv) return NULL;
    stage_identity(sh, &lo, &hi);
    unsigned slot = (unsigned)((lo ^ (hi * 16777619u)) * 2654435761u) & (BLOCK_SLOTS - 1);
    for (int n = 0; n < BLOCK_SLOTS; ++n) {
        unsigned at = (slot + (unsigned)n) & (BLOCK_SLOTS - 1);
        block_cache *b = blocks[at];
        if (b && b->lo == lo && b->hi == hi) return b;
        if (b) continue;
        b = (block_cache *)calloc(1, sizeof *b);
        if (!b) return NULL;
        b->lo = lo;
        b->hi = hi;
        parse_block(sh->source, b);
        blocks[at] = b;
        return b;
    }
    return NULL;
}

static void pack_reflect(const d3d_shader *sh, const d3d_state *st, float *of, int *ofn, int32_t *oi, int *oin, int32_t *ob, int *obn)
{
    *ofn = *oin = *obn = 0;
    if (!sh) return;
    const float (*f)[4] = sh->pixel ? st->ps_f : st->vs_f;
    const int32_t (*iv)[4] = sh->pixel ? st->ps_i : st->vs_i;
    const int32_t *bv = sh->pixel ? st->ps_b : st->vs_b;
    int flim = sh->pixel ? 224 : 256;
    for (int i = 0; i < sh->reflect.uniform_count && i < 256; ++i) {
        const void_uniform *u = &sh->reflect.uniforms[i];
        if (u->constant) continue;
        int count = u->array_count ? u->array_count : 1;
        if (u->index < 0 || u->index + count > flim) continue;
        if (u->type == VOID_UNIFORM_FLOAT && *ofn + count <= 256) {
            memcpy(of + *ofn * 4, f[u->index], 16u * (uint32_t)count);
            *ofn += count;
        } else if (u->type == VOID_UNIFORM_INT && *oin + count <= 16) {
            memcpy(oi + *oin * 4, iv[u->index], 16u * (uint32_t)count);
            *oin += count;
        } else if (u->type == VOID_UNIFORM_BOOL && *obn + count <= 16) {
            for (int k = 0; k < count; ++k) ob[(*obn)++] = bv[u->index + k] != 0;
        }
    }
}

static void fill_block(uint8_t *dst, uint32_t bytes, const block_cache *block, const d3d_shader *sh, const d3d_state *st,
    float hx, float hy, int alpha_func, float alpha_ref)
{
    memset(dst, 0, bytes);
    float of[256 * 4];
    int32_t oi[16 * 4], ob[16];
    int ofn = 0, oin = 0, obn = 0;
    pack_reflect(sh, st, of, &ofn, oi, &oin, ob, &obn);
    int used_f = 0, used_i = 0, used_b = 0;
    for (int i = 0; block && i < block->count; ++i) {
        const block_member *m = &block->m[i];
        if (!strcmp(m->name, "vs_uniforms_vec4") || !strcmp(m->name, "ps_uniforms_vec4")) {
            int n = m->count < ofn ? m->count : ofn;
            for (int k = 0; k < n; ++k) memcpy(dst + m->offset + (uint32_t)k * m->stride, of + used_f * 4 + k * 4, 16);
            used_f += m->count;
        } else if (!strcmp(m->name, "vs_uniforms_ivec4") || !strcmp(m->name, "ps_uniforms_ivec4")) {
            int n = m->count < oin ? m->count : oin;
            for (int k = 0; k < n; ++k) memcpy(dst + m->offset + (uint32_t)k * m->stride, oi + used_i * 4 + k * 4, 16);
            used_i += m->count;
        } else if (!strcmp(m->name, "vs_uniforms_bool") || !strcmp(m->name, "ps_uniforms_bool")) {
            int n = m->count < obn ? m->count : obn;
            for (int k = 0; k < n; ++k) {
                uint32_t v = ob[used_b + k] ? 1u : 0u;
                memcpy(dst + m->offset + (uint32_t)k * m->stride, &v, 4);
            }
            used_b += m->count;
        } else if (!strcmp(m->name, "vpFlip")) {
            float flip = -1.f;
            memcpy(dst + m->offset, &flip, 4);
        } else if (!strcmp(m->name, "vpHalfPixel")) {
            float hp[2] = { hx, hy };
            memcpy(dst + m->offset, hp, 8);
        } else if (!strcmp(m->name, "vpAlphaFunc")) {
            memcpy(dst + m->offset, &alpha_func, 4);
        } else if (!strcmp(m->name, "vpAlphaRef")) {
            memcpy(dst + m->offset, &alpha_ref, 4);
        }
    }
}

static const VkFormat attr_formats[] = {
    VK_FORMAT_R32_SFLOAT, VK_FORMAT_R32G32_SFLOAT, VK_FORMAT_R32G32B32_SFLOAT, VK_FORMAT_R32G32B32A32_SFLOAT,
    VK_FORMAT_B8G8R8A8_UNORM, VK_FORMAT_R8G8B8A8_USCALED, VK_FORMAT_R16G16_SSCALED, VK_FORMAT_R16G16B16A16_SSCALED,
    VK_FORMAT_R8G8B8A8_UNORM, VK_FORMAT_R16G16_SNORM, VK_FORMAT_R16G16B16A16_SNORM, VK_FORMAT_R16G16_UNORM,
    VK_FORMAT_R16G16B16A16_UNORM, VK_FORMAT_A2B10G10R10_USCALED_PACK32, VK_FORMAT_A2B10G10R10_SNORM_PACK32,
    VK_FORMAT_R16G16_SFLOAT, VK_FORMAT_R16G16B16A16_SFLOAT
};
static const uint8_t attr_size[] = { 4, 8, 12, 16, 4, 4, 4, 8, 4, 4, 8, 4, 8, 4, 4, 4, 8 };
static VkFormat attr_format(uint8_t type)
{
    /* SPIR-V receives floats. Older drivers do not implement every scaled
     * format, and some also lack native FLOAT3 or BGRA vertex fetch. */
    const uint32_t optional = (1u << 2) | (1u << 4) | (1u << 5) | (1u << 6) |
        (1u << 7) | (1u << 13) | (1u << 14);
    if (!(optional & (1u << type))) return attr_formats[type];
    static VkFormat supported[17];
    if (supported[type] == VK_FORMAT_UNDEFINED) {
        VkFormatProperties fp;
        vkGetPhysicalDeviceFormatProperties(void_vk_gpu(), attr_formats[type], &fp);
        supported[type] = (fp.bufferFeatures & VK_FORMAT_FEATURE_VERTEX_BUFFER_BIT) ?
            attr_formats[type] : VK_FORMAT_R32G32B32A32_SFLOAT;
    }
    return supported[type];
}

static void expand_attribute(uint8_t type, const uint8_t *src, uint8_t *dst)
{
    float out[4] = {0.f, 0.f, 0.f, 1.f};
    switch (type) {
    case 2: memcpy(out, src, 12); break;
    case 4:
        out[0] = src[2] / 255.f; out[1] = src[1] / 255.f;
        out[2] = src[0] / 255.f; out[3] = src[3] / 255.f;
        break;
    case 5:
        for (int i = 0; i < 4; ++i) out[i] = (float)src[i];
        break;
    case 6: case 7:
        for (int i = 0; i < (type == 6 ? 2 : 4); ++i) {
            int16_t value;
            memcpy(&value, src + 2 * i, sizeof value);
            out[i] = (float)value;
        }
        break;
    case 13: case 14: {
        uint32_t packed;
        memcpy(&packed, src, sizeof packed);
        for (int i = 0; i < 4; ++i) {
            int bits = i < 3 ? 10 : 2;
            int value = (int)((packed >> (10 * i)) & ((1u << bits) - 1));
            if (type == 13) out[i] = (float)value;
            else {
                int sign = 1 << (bits - 1);
                if (value & sign) value -= 2 * sign;
                out[i] = fmaxf(-1.f, (float)value / (sign - 1));
            }
        }
        break;
    }
    }
    memcpy(dst, out, sizeof out);
}

static const d3d_vertex_element *find_element(d3d_device *d, int usage, int index)
{
    d3d_decl *decl = (d3d_decl *)d->st.decl;
    if (!decl) return NULL;
    for (int i = 0; i < decl->count; ++i)
        if (decl->elements[i].usage == usage && decl->elements[i].usage_index == index && decl->elements[i].type < 17)
            return &decl->elements[i];
    if (usage == 0)
        for (int i = 0; i < decl->count; ++i)
            if (decl->elements[i].usage == 9 && decl->elements[i].usage_index == index && decl->elements[i].type < 17)
                return &decl->elements[i];
    return NULL;
}

static VkBlendFactor blend_factor(uint32_t b, int alpha)
{
    switch (b) {
    case 1: return VK_BLEND_FACTOR_ZERO;
    case 2: return VK_BLEND_FACTOR_ONE;
    case 3: return alpha ? VK_BLEND_FACTOR_SRC_ALPHA : VK_BLEND_FACTOR_SRC_COLOR;
    case 4: return alpha ? VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA : VK_BLEND_FACTOR_ONE_MINUS_SRC_COLOR;
    case 5: return VK_BLEND_FACTOR_SRC_ALPHA;
    case 6: return VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA;
    case 7: return VK_BLEND_FACTOR_DST_ALPHA;
    case 8: return VK_BLEND_FACTOR_ONE_MINUS_DST_ALPHA;
    case 9: return alpha ? VK_BLEND_FACTOR_DST_ALPHA : VK_BLEND_FACTOR_DST_COLOR;
    case 10: return alpha ? VK_BLEND_FACTOR_ONE_MINUS_DST_ALPHA : VK_BLEND_FACTOR_ONE_MINUS_DST_COLOR;
    case 11: return VK_BLEND_FACTOR_SRC_ALPHA_SATURATE;
    case 14: return alpha ? VK_BLEND_FACTOR_CONSTANT_ALPHA : VK_BLEND_FACTOR_CONSTANT_COLOR;
    case 15: return alpha ? VK_BLEND_FACTOR_ONE_MINUS_CONSTANT_ALPHA : VK_BLEND_FACTOR_ONE_MINUS_CONSTANT_COLOR;
    default: return VK_BLEND_FACTOR_ONE;
    }
}

static VkBlendOp blend_op(uint32_t op)
{
    switch (op) {
    case 2: return VK_BLEND_OP_SUBTRACT;
    case 3: return VK_BLEND_OP_REVERSE_SUBTRACT;
    case 4: return VK_BLEND_OP_MIN;
    case 5: return VK_BLEND_OP_MAX;
    default: return VK_BLEND_OP_ADD;
    }
}

static VkCompareOp cmpop(uint32_t f)
{
    switch (f) {
    case 1: return VK_COMPARE_OP_NEVER;
    case 2: return VK_COMPARE_OP_LESS;
    case 3: return VK_COMPARE_OP_EQUAL;
    case 4: return VK_COMPARE_OP_LESS_OR_EQUAL;
    case 5: return VK_COMPARE_OP_GREATER;
    case 6: return VK_COMPARE_OP_NOT_EQUAL;
    case 7: return VK_COMPARE_OP_GREATER_OR_EQUAL;
    default: return VK_COMPARE_OP_ALWAYS;
    }
}

static VkStencilOp sop(uint32_t op)
{
    switch (op) {
    case 2: return VK_STENCIL_OP_ZERO;
    case 3: return VK_STENCIL_OP_REPLACE;
    case 4: return VK_STENCIL_OP_INCREMENT_AND_CLAMP;
    case 5: return VK_STENCIL_OP_DECREMENT_AND_CLAMP;
    case 6: return VK_STENCIL_OP_INVERT;
    case 7: return VK_STENCIL_OP_INCREMENT_AND_WRAP;
    case 8: return VK_STENCIL_OP_DECREMENT_AND_WRAP;
    default: return VK_STENCIL_OP_KEEP;
    }
}

static VkPrimitiveTopology topo(uint32_t p)
{
    switch (p) {
    case 1: return VK_PRIMITIVE_TOPOLOGY_POINT_LIST;
    case 2: return VK_PRIMITIVE_TOPOLOGY_LINE_LIST;
    case 3: return VK_PRIMITIVE_TOPOLOGY_LINE_STRIP;
    case 5: return VK_PRIMITIVE_TOPOLOGY_TRIANGLE_STRIP;
    case 6: return VK_PRIMITIVE_TOPOLOGY_TRIANGLE_FAN;
    default: return VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;
    }
}

static VkPipeline pipeline_for(const uint32_t *key, uint32_t key_words, const VkGraphicsPipelineCreateInfo *info,
    const d3d_shader *vs, const d3d_shader *ps)
{
    if (key_words > 64) return VK_NULL_HANDLE;
    uint32_t h = 2166136261u;
    for (uint32_t i = 0; i < key_words; ++i) h = (h ^ key[i]) * 16777619u;
    unsigned slot = h & (PIPE_MAX - 1);
    for (int n = 0; n < PIPE_MAX; ++n) {
        unsigned at = (slot + (unsigned)n) & (PIPE_MAX - 1);
        pipe_entry *e = pipes[at];
        if (e) {
            if (e->words[0] != key_words || memcmp(e->words, key, key_words * 4u)) continue;
            if (e->result != VK_ERROR_OUT_OF_HOST_MEMORY && e->result != VK_ERROR_OUT_OF_DEVICE_MEMORY)
                return e->pipeline;
        } else {
            if (pipe_count >= PIPE_MAX - 64) break;
            e = (pipe_entry *)calloc(1, sizeof *e);
            if (!e) return VK_NULL_HANDLE;
            memcpy(e->words, key, key_words * 4u);
            pipes[at] = e;
            ++pipe_count;
        }
        VkResult result = vkCreateGraphicsPipelines(void_vk_device(), void_vk_pipeline_cache(), 1, info, NULL, &e->pipeline);
        if (result != VK_SUCCESS && result != e->result) {
            uint64_t state = void_shader_fnv(VOID_FNV_OFFSET, key + 5, (key_words - 5u) * sizeof *key);
            uint64_t vkey = vs->bytecode ? void_shader_bytecode_key(vs->bytecode, vs->size) : 0;
            uint64_t pkey = ps->bytecode ? void_shader_bytecode_key(ps->bytecode, ps->size) : 0;
            void_log("[vk] pipeline failed: VkResult %d, state %016llx, VS %016llx, PS %016llx, targets %u, depth %u",
                (int)result, (unsigned long long)state, (unsigned long long)vkey, (unsigned long long)pkey, key[15], key[14]);
        }
        e->result = result;
        return result == VK_SUCCESS ? e->pipeline : VK_NULL_HANDLE;
    }
    static int full;
    once(&full, "[vk] pipeline table full (%d)", pipe_count, 0);
    return VK_NULL_HANDLE;
}

static int ff_take_spirv(d3d_shader *sh, uint64_t key)
{
    void_shader_view view;
    memset(&view, 0, sizeof view);
    if (!void_shaderlib_find(key, 0, &view) || view.kind != VOID_SHADER_HIT || view.spirv_words < 5 ||
        (view.spirv_mod == 0xffffffffu && (!view.spirv || view.spirv[0] != 0x07230203u))) {
        static uint64_t seen[40];
        static unsigned n;
        for (unsigned i = 0; i < n; ++i) if (seen[i] == key) return 0;
        if (n < 40) seen[n++] = key;
        void_log("[vk] fixed-function library miss %016llx", (unsigned long long)key);
        return 0;
    }
    d3d_shader_retain_spirv(sh, &view);
    sh->stand_in = 0;
    return 1;
}

static void ff_interface_note(const d3d_shader *shader, uint32_t mask, uint32_t chosen)
{
    static uint64_t logged[128];
    static unsigned count;
    uint64_t key = shader && shader->bytecode ? void_shader_bytecode_key(shader->bytecode, shader->size) : 0;
    key = void_shader_fnv(key, &mask, sizeof mask);
    for (unsigned i = 0; i < count; ++i) if (logged[i] == key) return;
    if (count == sizeof logged / sizeof logged[0]) return;
    logged[count++] = key;
    void_log("[vk] fixed-function varying key %016llx, mask %08x is outside the library; using %08x",
        (unsigned long long)key, mask, chosen);
}

/* VK2: a static vertex or index buffer is read in place from a host-visible
 * mirror of its guest copy, uploaded whole when a writing lock changed it.
 * A mirror that a recorded frame may still read is retired by serial, like
 * images. Dynamic buffers, buffers rewritten often, user-pointer draws and
 * formats that need expanding keep the per-draw staging copy. */
typedef struct vk_mirror {
    VkBuffer buf;
    VkDeviceMemory mem;
    uint8_t *map;
    VkDeviceSize bytes;
    uint32_t gen;                 /* d3d_buffer.writes the copy holds */
    uint32_t used_serial;         /* the last frame that recorded a read */
    uint32_t uploads;
} vk_mirror;
#define MIRROR_UPLOADS 6
#define MIRROR_CAP ((VkDeviceSize)768 << 20)
#define DEAD_MIRRORS 4096
static struct { VkBuffer buf; VkDeviceMemory mem; VkDeviceSize bytes; uint32_t serial; } dead_mirror[DEAD_MIRRORS];
static int dead_mirror_count;
static VkDeviceSize mirror_bytes;
static uint32_t mirror_live, mirror_uploads, direct_draws, staged_draws;

static int mirror_retire(vk_mirror *m)
{
    if (!m->buf) return 1;
    if (dead_mirror_count == DEAD_MIRRORS) return 0;
    dead_mirror[dead_mirror_count].buf = m->buf;
    dead_mirror[dead_mirror_count].mem = m->mem;
    dead_mirror[dead_mirror_count].bytes = m->bytes;
    dead_mirror[dead_mirror_count].serial = void_vk_serial();
    ++dead_mirror_count;
    /* Unmapped now (device reads stay valid); the bytes count until the free. */
    vkUnmapMemory(void_vk_device(), m->mem);
    --mirror_live;
    m->buf = VK_NULL_HANDLE;
    m->mem = VK_NULL_HANDLE;
    m->map = NULL;
    m->bytes = 0;
    return 1;
}

static void mirror_reap(uint32_t now)
{
    VkDevice dev = void_vk_device();
    int kept = 0;
    for (int i = 0; i < dead_mirror_count; ++i) {
        if (dead_mirror[i].serial + VOID_VK_FRAMES > now) { dead_mirror[kept++] = dead_mirror[i]; continue; }
        vkDestroyBuffer(dev, dead_mirror[i].buf, NULL);
        vkFreeMemory(dev, dead_mirror[i].mem, NULL);
        mirror_bytes -= dead_mirror[i].bytes;
    }
    dead_mirror_count = kept;
}

static int mirror_create(vk_mirror *m, uint32_t size)
{
    VkDevice dev = void_vk_device();
    VkBufferCreateInfo bi = {0};
    bi.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO;
    bi.size = size;
    bi.usage = VK_BUFFER_USAGE_VERTEX_BUFFER_BIT | VK_BUFFER_USAGE_INDEX_BUFFER_BIT;
    if (vkCreateBuffer(dev, &bi, NULL, &m->buf) != VK_SUCCESS) { m->buf = VK_NULL_HANDLE; return 0; }
    VkMemoryRequirements req;
    vkGetBufferMemoryRequirements(dev, m->buf, &req);
    uint32_t type = mem_type(req.memoryTypeBits, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
    VkMemoryAllocateInfo ai = {0};
    ai.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
    ai.allocationSize = req.size;
    ai.memoryTypeIndex = type;
    if (type == 0xFFFFFFFFu || vkAllocateMemory(dev, &ai, NULL, &m->mem) != VK_SUCCESS) {
        vkDestroyBuffer(dev, m->buf, NULL);
        m->buf = VK_NULL_HANDLE;
        m->mem = VK_NULL_HANDLE;
        return 0;
    }
    if (vkBindBufferMemory(dev, m->buf, m->mem, 0) != VK_SUCCESS ||
        vkMapMemory(dev, m->mem, 0, req.size, 0, (void **)&m->map) != VK_SUCCESS) {
        vkDestroyBuffer(dev, m->buf, NULL);
        vkFreeMemory(dev, m->mem, NULL);
        m->buf = VK_NULL_HANDLE;
        m->mem = VK_NULL_HANDLE;
        m->map = NULL;
        return 0;
    }
    m->bytes = req.size;
    mirror_bytes += req.size;
    ++mirror_live;
    return 1;
}

/* The buffer's mirror holding its current bytes, or VK_NULL_HANDLE (staging path). */
static VkBuffer buffer_mirror(d3d_buffer *b)
{
    if (!b || !b->shadow || !b->size || b->locks || (b->usage & D3DUSAGE_DYNAMIC)) return VK_NULL_HANDLE;
    vk_mirror *m = (vk_mirror *)b->vk;
    uint32_t now = void_vk_serial();
    if (m && m->buf && m->gen == b->writes) { m->used_serial = now; return m->buf; }
    if (m && m->uploads >= MIRROR_UPLOADS) { mirror_retire(m); return VK_NULL_HANDLE; }
    if (!m) {
        m = (vk_mirror *)calloc(1, sizeof *m);
        if (!m) return VK_NULL_HANDLE;
        b->vk = m;
    }
    /* A frame in flight (or this one) may read the old bytes: a new mirror. */
    if (m->buf && m->used_serial + VOID_VK_FRAMES > now && !mirror_retire(m)) return VK_NULL_HANDLE;
    if (!m->buf && (mirror_bytes + b->size > MIRROR_CAP || !mirror_create(m, b->size))) return VK_NULL_HANDLE;
    memcpy(m->map, GPTR(b->shadow), b->size);
    m->gen = b->writes;
    m->used_serial = now;
    ++m->uploads;
    ++mirror_uploads;
    return m->buf;
}

static void index_ranges_forget(const d3d_buffer *ib);

void d3d_vk_forget_buffer(d3d_buffer *b)
{
    if (!b) return;
    if (b->index) index_ranges_forget(b);
    vk_mirror *m = (vk_mirror *)b->vk;
    if (!m) return;
    if (!mirror_retire(m)) {
        static int logged;
        once(&logged, "[vk] mirror trash full: a buffer mirror is kept until exit (%d, %d)", DEAD_MIRRORS, 0);
    }
    free(m);
    b->vk = NULL;
}

/* Smallest and largest index of a range of a static index buffer, remembered
 * per buffer generation (the scan read every index of every draw). */
typedef struct { const d3d_buffer *ib; uint32_t gen, start, count, lo, hi; } index_range;
static index_range index_ranges[512];

static int index_range_cached(const d3d_buffer *ib, uint32_t start, uint32_t count, uint32_t *lo, uint32_t *hi)
{
    uintptr_t h = (uintptr_t)ib ^ ((uintptr_t)start * 2654435761u) ^ ((uintptr_t)count * 40503u);
    index_range *r = &index_ranges[(h ^ (h >> 9)) & 511u];
    if (r->ib != ib || r->gen != ib->writes || r->start != start || r->count != count) return 0;
    *lo = r->lo;
    *hi = r->hi;
    return 1;
}

static void index_range_store(const d3d_buffer *ib, uint32_t start, uint32_t count, uint32_t lo, uint32_t hi)
{
    uintptr_t h = (uintptr_t)ib ^ ((uintptr_t)start * 2654435761u) ^ ((uintptr_t)count * 40503u);
    index_range *r = &index_ranges[(h ^ (h >> 9)) & 511u];
    r->ib = ib; r->gen = ib->writes; r->start = start; r->count = count; r->lo = lo; r->hi = hi;
}

/* A destroyed buffer's address can come back with another buffer. */
static void index_ranges_forget(const d3d_buffer *ib)
{
    for (int i = 0; i < 512; ++i)
        if (index_ranges[i].ib == ib) index_ranges[i].ib = NULL;
}

int d3d_vk_draw(d3d_device *d, d3d_shader *vs, d3d_shader *ps, uint32_t primitive, uint32_t start_vertex,
    uint32_t vertex_count, int indexed, uint32_t base_vertex, uint32_t start_index, const void *up_vertices,
    uint32_t up_stride, const void *up_indices, int up_index32)
{
    if (!d || !d3d_vk_draw_accepted(vertex_count)) return 0;
    int trace = d3d_trace_active();
    if (trace) {
        uint64_t vkey = vs && vs->bytecode ? void_shader_bytecode_key(vs->bytecode, vs->size) : 0;
        uint64_t pkey = ps && ps->bytecode ? void_shader_bytecode_key(ps->bytecode, ps->size) : 0;
        void_log("[vk trace] draw %u x%u%s VS %016llx PS %016llx RT %u (%s), blend %u/%u/%u, alpha %u/%u/%u, fog %u/%u/%u, sRGB %u/%u, cull %u",
            primitive, vertex_count, indexed ? " indexed" : "", (unsigned long long)vkey, (unsigned long long)pkey,
            d->rt[0] ? d->rt[0]->format : 0, d->rt[0] == d->backbuffer ? "backbuffer" : "offscreen",
            d->st.rs[27], d->st.rs[19], d->st.rs[20], d->st.rs[15], d->st.rs[25], d->st.rs[24],
            d->st.rs[28], d->st.rs[35], d->st.rs[140], d->st.rs[194], d->st.ss[0][11], d->st.rs[22]);
    }
    const d3d_shader *original_vs = vs, *original_ps = ps;
    static d3d_shader ff_vs_shader = { .spirv_mod = 0xffffffffu };
    static d3d_shader ff_ps_shader = { .pixel = 1, .spirv_mod = 0xffffffffu };
    int fb_vs = !vs || vs->stand_in || (vs->spirv_mod == 0xffffffffu && d3d_vk_use_fallback(vs->spirv, vs->spirv_words));
    int fb_ps = !ps || ps->stand_in || (ps->spirv_mod == 0xffffffffu && d3d_vk_use_fallback(ps->spirv, ps->spirv_words));
    d3d_ff_vs_ubo fixed_vertex;
    d3d_ff_ps_ubo fixed_pixel;
stage_setup:
    ; /* a statement, so the declarations below stay C11 */
    uint32_t available = D3D_FF_VARYINGS;
    if (fb_vs && !fb_ps) {
        uint32_t mask = d3d_ff_varying_mask(original_ps->source, "in");
        int changed = 0;
        uint32_t chosen = d3d_ff_mask_prebuilt(mask, &changed);
        if (changed) ff_interface_note(original_ps, mask, chosen);
    }
    if (fb_ps) {
        uint32_t raw = D3D_FF_VARYINGS;
        int changed = 0;
        if (!fb_vs) raw = d3d_ff_varying_mask(original_vs->source, "out");
        available = d3d_ff_mask_prebuilt(raw, &changed);
        if (changed) ff_interface_note(original_vs, raw, available);
        d3d_ff_vk_pixel(d, available, !fb_vs, &fixed_pixel);
        if (!ff_take_spirv(&ff_ps_shader, VOID_FF_PS_BASE + available)) return 0;
        ps = &ff_ps_shader;
    }
    if (fb_vs) {
        if (!d3d_ff_vk_vertex(d, &fixed_vertex)) return 0;
        if (!ff_vs_shader.reflect.attribute_count) {
            int count, usage[16], index[16];
            d3d_ff_attributes(&count, usage, index);
            ff_vs_shader.reflect.attribute_count = count;
            for (int i = 0; i < count; ++i) {
                ff_vs_shader.reflect.attributes[i].usage = usage[i];
                ff_vs_shader.reflect.attributes[i].index = index[i];
            }
        }
        if (!ff_take_spirv(&ff_vs_shader, VOID_FF_VS_KEY)) return 0;
        vs = &ff_vs_shader;
    }
    char err[80];
    if (void_vk_frame_begin(err, sizeof err) != 0) return 0;
    if (!ensure_layouts() || !ensure_dummies() || !begin_targets(d, NULL)) return 0;
    VkShaderModule vm = module_for_shader(vs);
    VkShaderModule pm = module_for_shader(ps);
    if (!vm || !pm) {
        if (!(fb_vs && fb_ps)) {
            fb_vs = fb_ps = 1;
            goto stage_setup;
        }
        return 0;
    }

    uint32_t instances = (d->st.stream_freq[0] & 0x40000000u) ? (d->st.stream_freq[0] & 0x3FFFFFFFu) : 0;
    if (!instances) instances = 1;
    uint32_t min_index = 0, max_index = 0;
    const uint8_t *index_src = NULL;
    int index32 = 0;
    if (indexed) {
        if (up_indices) {
            index_src = (const uint8_t *)up_indices;
            index32 = up_index32;
            base_vertex = 0;
        } else {
            d3d_buffer *ib = (d3d_buffer *)d->st.indices;
            if (!ib || !ib->shadow) return 0;
            uint32_t isz = ib->format == 102 ? 4u : 2u;
            if (((uint64_t)start_index + vertex_count) * isz > ib->size) return 0;
            index_src = (const uint8_t *)GPTR(ib->shadow);
            index32 = ib->format == 102;
        }
        const d3d_buffer *range_ib = up_indices ? NULL : (const d3d_buffer *)d->st.indices;
        /* Locked (bytes not final) or dynamic: scanned every time. */
        if (range_ib && (range_ib->locks || (range_ib->usage & D3DUSAGE_DYNAMIC))) range_ib = NULL;
        if (range_ib && index_range_cached(range_ib, start_index, vertex_count, &min_index, &max_index)) {
            /* remembered */
        } else {
        min_index = 0xFFFFFFFFu;
        for (uint32_t i = 0; i < vertex_count; ++i) {
            uint32_t v;
            if (index32) memcpy(&v, index_src + (size_t)(start_index + i) * 4u, 4);
            else { uint16_t h; memcpy(&h, index_src + (size_t)(start_index + i) * 2u, 2); v = h; }
            if (v < min_index) min_index = v;
            if (v > max_index) max_index = v;
        }
        if (range_ib) index_range_store(range_ib, start_index, vertex_count, min_index, max_index);
        }
        if (min_index > INT32_MAX || max_index - min_index >= (1u << 20)) return 0;
    }

    int attr_n = vs->reflect.attribute_count < 16 ? vs->reflect.attribute_count : 16;
    /* VK2: every per-vertex attribute from a static stream in a natively
     * fetched format, the indices from a static buffer: read in place. */
    VkBuffer direct_buf[16], direct_ib = VK_NULL_HANDLE;
    int direct = !up_vertices && !up_indices;
    if (direct && indexed) {
        direct_ib = buffer_mirror((d3d_buffer *)d->st.indices);
        if (!direct_ib) direct = 0;
    }
    for (int i = 0; direct && i < attr_n; ++i) {
        direct_buf[i] = VK_NULL_HANDLE;
        const d3d_vertex_element *e = find_element(d, vs->reflect.attributes[i].usage, vs->reflect.attributes[i].index);
        if (!e) continue;
        if (e->stream >= 16 || e->type >= 17) { direct = 0; break; }
        if ((d->st.stream_freq[e->stream] & 0x80000000u) && (d->st.stream_freq[0] & 0x40000000u)) continue;
        d3d_buffer *b = (d3d_buffer *)d->st.streams[e->stream];
        VkFormat f = attr_format(e->type);
        uint32_t stride = d->st.stream_stride[e->stream], base = d->st.stream_offset[e->stream];
        if (!b || (e->type != 3 && f == VK_FORMAT_R32G32B32A32_SFLOAT) || !stride || stride > 2048u || (stride & 3u) ||
            ((base + e->offset) & 3u) || e->offset + attr_size[e->type] > stride || base >= b->size) { direct = 0; break; }
        int64_t avail = (int64_t)((b->size - base) / stride), lo, hi;
        if (indexed) {
            lo = (int64_t)(int32_t)base_vertex + min_index;
            hi = (int64_t)(int32_t)base_vertex + max_index + 1;
        } else {
            lo = start_vertex;
            hi = (int64_t)start_vertex + vertex_count;
        }
        if (lo < 0 || hi > avail) { direct = 0; break; }
        direct_buf[i] = buffer_mirror(b);
        if (!direct_buf[i]) direct = 0;
    }
    if (direct) ++direct_draws; else ++staged_draws;
    VkVertexInputBindingDescription binds[16];
    VkVertexInputAttributeDescription attrs[16];
    VkBuffer attr_bufs[16];
    VkDeviceSize attr_offs[16];
    memset(binds, 0, sizeof binds);
    memset(attrs, 0, sizeof attrs);
    uint32_t key[64];
    memset(key, 0, sizeof key);
    key[0] = 40;
    stage_identity(vs, &key[1], &key[2]);
    stage_identity(ps, &key[3], &key[4]);
    key[5] = (uint32_t)topo(primitive);
    key[6] = d->st.rs[22];
    key[7] = d->st.rs[27] | (d->st.rs[19] << 8) | (d->st.rs[20] << 16);
    key[8] = d->st.rs[171] | (d->st.rs[206] << 8) | (d->st.rs[207] << 16);
    key[9] = d->st.rs[208] | (d->st.rs[209] << 16);
    key[10] = d->st.rs[168] | (d->st.rs[190] << 8) | (d->st.rs[191] << 16) | (d->st.rs[192] << 24);
    key[11] = (d->st.rs[7] && pass_depth ? 1u : 0u) | ((d->st.rs[14] ? 1u : 0u) << 1) | (d->st.rs[23] << 8);
    key[12] = pass_depth && d->st.rs[52] && pass_depth->stencil ? 1u : 0u;
    key[13] = (uint32_t)pass_formats[0];
    key[14] = pass_depth ? (uint32_t)pass_depth->format : 0;
    key[15] = (uint32_t)pass_ncolor;

    for (int i = 0; i < attr_n; ++i) {
        int usage = vs->reflect.attributes[i].usage;
        int uindex = vs->reflect.attributes[i].index;
        const d3d_vertex_element *e = find_element(d, usage, uindex);
        uint8_t type = e ? e->type : 3;
        VkFormat format = attr_format(type);
        int expand = type != 3 && format == VK_FORMAT_R32G32B32A32_SFLOAT;
        uint32_t src_bytes = e ? attr_size[type] : 16;
        uint32_t dst_bytes = expand ? 16u : src_bytes;
        int per_instance = e && (d->st.stream_freq[e->stream] & 0x80000000u) && (d->st.stream_freq[0] & 0x40000000u);
        if (direct && e && !per_instance) {
            binds[i].binding = (uint32_t)i;
            binds[i].stride = d->st.stream_stride[e->stream];
            binds[i].inputRate = VK_VERTEX_INPUT_RATE_VERTEX;
            attrs[i].location = (uint32_t)i;
            attrs[i].binding = (uint32_t)i;
            attrs[i].format = format;
            attrs[i].offset = 0;
            attr_bufs[i] = direct_buf[i];
            attr_offs[i] = (VkDeviceSize)d->st.stream_offset[e->stream] + e->offset;
            key[16 + i] = ((uint32_t)format << 16) | (binds[i].stride << 4);
            continue;
        }
        uint32_t first = 0, count = 1;
        const uint8_t *src = NULL;
        uint32_t stride = dst_bytes;
        if (!e) {
            count = 1;
        } else if (per_instance) {
            count = instances;
            stride = d->st.stream_stride[e->stream] ? d->st.stream_stride[e->stream] : src_bytes;
        } else if (!indexed) {
            first = start_vertex;
            count = vertex_count;
            stride = up_vertices && e->stream == 0 ? up_stride : d->st.stream_stride[e->stream];
        } else {
            first = base_vertex + min_index;
            count = max_index - min_index + 1;
            stride = up_vertices && e->stream == 0 ? up_stride : d->st.stream_stride[e->stream];
        }
        if (count > (1u << 20)) return 0;
        if (e) {
            if (up_vertices && e->stream == 0) src = (const uint8_t *)up_vertices;
            else if (e->stream < 16 && d->st.streams[e->stream]) {
                d3d_buffer *b = (d3d_buffer *)d->st.streams[e->stream];
                if (!b->shadow || !stride) return 0;
                if (d->st.stream_offset[e->stream] >= b->size) return 0;
                uint32_t avail = (b->size - d->st.stream_offset[e->stream]) / stride;
                if (first >= avail) return 0;
                if (first + count > avail) count = avail - first;
                src = (const uint8_t *)GPTR(b->shadow + d->st.stream_offset[e->stream]);
            } else {
                return 0;
            }
            if (e->offset + src_bytes > stride) return 0;
        }
        VkBuffer buf;
        VkDeviceSize off;
        uint8_t *dst = stage_alloc((VkDeviceSize)count * dst_bytes + 16u, 16, &buf, &off);
        if (!dst) return 0;
        if (!e) {
            float c[4] = { usage == 10 ? 1.f : 0.f, usage == 10 ? 1.f : 0.f, usage == 10 ? 1.f : 0.f, 1.f };
            memcpy(dst, c, 16);
            dst_bytes = 16;
            count = 1;
            type = 3;
        } else if (expand) {
            for (uint32_t v = 0; v < count; ++v)
                expand_attribute(type, src + (size_t)(first + v) * stride + e->offset, dst + (size_t)v * 16);
        } else {
            for (uint32_t v = 0; v < count; ++v)
                memcpy(dst + (size_t)v * dst_bytes, src + (size_t)(first + v) * stride + e->offset, dst_bytes);
        }
        binds[i].binding = (uint32_t)i;
        binds[i].stride = (!e) ? 0u : dst_bytes;
        binds[i].inputRate = per_instance ? VK_VERTEX_INPUT_RATE_INSTANCE : VK_VERTEX_INPUT_RATE_VERTEX;
        attrs[i].location = (uint32_t)i;
        attrs[i].binding = (uint32_t)i;
        attrs[i].format = format;
        attrs[i].offset = 0;
        attr_bufs[i] = buf;
        attr_offs[i] = off;
        key[16 + i] = ((uint32_t)attrs[i].format << 16) | (binds[i].stride << 4) | (per_instance ? 1u : 0u);
    }

    const uint32_t *rs = d->st.rs;
    uint32_t src_f = rs[19], dst_f = rs[20];
    if (src_f == 12) { src_f = 5; dst_f = 6; }
    else if (src_f == 13) { src_f = 6; dst_f = 5; }
    uint32_t asrc = src_f, adst = dst_f, aop = rs[171];
    if (rs[206]) {
        asrc = rs[207]; adst = rs[208]; aop = rs[209];
        if (asrc == 12) { asrc = 5; adst = 6; }
        else if (asrc == 13) { asrc = 6; adst = 5; }
    }
    VkPipelineShaderStageCreateInfo stages_ci[2];
    memset(stages_ci, 0, sizeof stages_ci);
    stages_ci[0].sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    stages_ci[0].stage = VK_SHADER_STAGE_VERTEX_BIT;
    stages_ci[0].module = vm;
    stages_ci[0].pName = "main";
    stages_ci[1].sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    stages_ci[1].stage = VK_SHADER_STAGE_FRAGMENT_BIT;
    stages_ci[1].module = pm;
    stages_ci[1].pName = "main";
    VkPipelineVertexInputStateCreateInfo vin = {0};
    vin.sType = VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO;
    vin.vertexBindingDescriptionCount = (uint32_t)attr_n;
    vin.pVertexBindingDescriptions = binds;
    vin.vertexAttributeDescriptionCount = (uint32_t)attr_n;
    vin.pVertexAttributeDescriptions = attrs;
    VkPipelineInputAssemblyStateCreateInfo ia = {0};
    ia.sType = VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO;
    ia.topology = topo(primitive);
    VkPipelineViewportStateCreateInfo vp = {0};
    vp.sType = VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO;
    vp.viewportCount = 1;
    vp.scissorCount = 1;
    VkPipelineRasterizationStateCreateInfo rast = {0};
    rast.sType = VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO;
    rast.polygonMode = VK_POLYGON_MODE_FILL;
    rast.cullMode = rs[22] == 1 ? VK_CULL_MODE_NONE : (rs[22] == 2 ? VK_CULL_MODE_FRONT_BIT : VK_CULL_MODE_BACK_BIT);
    /* The GLES target has a bottom-left origin. These Vulkan viewport
     * coordinates have a top-left origin, reversing the front face. */
    rast.frontFace = VK_FRONT_FACE_CLOCKWISE;
    rast.depthBiasEnable = (rs[195] || rs[175]) ? VK_TRUE : VK_FALSE;
    rast.lineWidth = 1.0f;
    VkPipelineMultisampleStateCreateInfo ms = {0};
    ms.sType = VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO;
    ms.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;
    VkPipelineDepthStencilStateCreateInfo ds = {0};
    ds.sType = VK_STRUCTURE_TYPE_PIPELINE_DEPTH_STENCIL_STATE_CREATE_INFO;
    ds.depthTestEnable = (rs[7] && pass_depth) ? VK_TRUE : VK_FALSE;
    ds.depthWriteEnable = (rs[14] && pass_depth) ? VK_TRUE : VK_FALSE;
    ds.depthCompareOp = cmpop(rs[23]);
    int stencil = pass_depth && pass_depth->stencil && rs[52];
    ds.stencilTestEnable = stencil ? VK_TRUE : VK_FALSE;
    ds.front.failOp = sop(rs[53]);
    ds.front.passOp = sop(rs[55]);
    ds.front.depthFailOp = sop(rs[54]);
    ds.front.compareOp = cmpop(rs[56]);
    ds.front.compareMask = rs[58];
    ds.front.writeMask = rs[59];
    ds.front.reference = rs[57];
    ds.back = ds.front;
    if (rs[185]) {
        ds.back.failOp = sop(rs[186]);
        ds.back.depthFailOp = sop(rs[187]);
        ds.back.passOp = sop(rs[188]);
        ds.back.compareOp = cmpop(rs[189]);
    }
    static const int mask_state[4] = { 168, 190, 191, 192 };
    VkPipelineColorBlendAttachmentState blend[4];
    memset(blend, 0, sizeof blend);
    for (int i = 0; i < pass_ncolor; ++i) {
        uint32_t m = rs[mask_state[independent_blend ? i : 0]];
        blend[i].colorWriteMask = m & 0xFu;
        blend[i].blendEnable = rs[27] ? VK_TRUE : VK_FALSE;
        blend[i].srcColorBlendFactor = blend_factor(src_f, 0);
        blend[i].dstColorBlendFactor = blend_factor(dst_f, 0);
        blend[i].colorBlendOp = blend_op(rs[171]);
        blend[i].srcAlphaBlendFactor = blend_factor(asrc, 1);
        blend[i].dstAlphaBlendFactor = blend_factor(adst, 1);
        blend[i].alphaBlendOp = blend_op(aop);
    }
    VkPipelineColorBlendStateCreateInfo cb = {0};
    cb.sType = VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO;
    cb.attachmentCount = (uint32_t)pass_ncolor;
    cb.pAttachments = blend;
    VkDynamicState dyn_states[] = { VK_DYNAMIC_STATE_VIEWPORT, VK_DYNAMIC_STATE_SCISSOR, VK_DYNAMIC_STATE_DEPTH_BIAS,
        VK_DYNAMIC_STATE_BLEND_CONSTANTS };
    VkPipelineDynamicStateCreateInfo dyn = {0};
    dyn.sType = VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO;
    dyn.dynamicStateCount = 4;
    dyn.pDynamicStates = dyn_states;
    for (int i = 1; i < pass_ncolor; ++i) key[31 + i] = (uint32_t)pass_formats[i];
    key[35] = rast.depthBiasEnable;
    if (stencil) {
        key[36] = ds.front.failOp | ds.front.passOp << 4 | ds.front.depthFailOp << 8 | ds.front.compareOp << 12 |
            ds.back.failOp << 16 | ds.back.passOp << 20 | ds.back.depthFailOp << 24 | ds.back.compareOp << 28;
        key[37] = ds.front.compareMask;
        key[38] = ds.front.writeMask;
        key[39] = ds.front.reference;
    }
    VkRenderPass pass = render_pass(pass_formats, pass_ncolor, pass_depth ? pass_depth->format : VK_FORMAT_UNDEFINED, 0);
    VkGraphicsPipelineCreateInfo pi = {0};
    pi.sType = VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO;
    pi.stageCount = 2;
    pi.pStages = stages_ci;
    pi.pVertexInputState = &vin;
    pi.pInputAssemblyState = &ia;
    pi.pViewportState = &vp;
    pi.pRasterizationState = &rast;
    pi.pMultisampleState = &ms;
    pi.pDepthStencilState = &ds;
    pi.pColorBlendState = &cb;
    pi.pDynamicState = &dyn;
    pi.layout = draw_layout;
    pi.renderPass = pass;
    VkPipeline pipe = pipeline_for(key, 40, &pi, vs, ps);
    if (!pipe) {
        if (!(fb_vs && fb_ps)) {
            fb_vs = fb_ps = 1;
            goto stage_setup;
        }
        return 0;
    }

    uint32_t ps_samplers = fb_ps ? (1u << fixed_pixel.state[0]) - 1u : 0;
    for (int i = 0; i < ps->reflect.sampler_count && i < 16; ++i) {
        unsigned slot = (unsigned)ps->reflect.samplers[i].index;
        if (slot < 16) ps_samplers |= 1u << slot;
    }
    if (d3d_hud_draw_state(d, original_ps, ps_samplers, up_vertices, up_stride, start_vertex, vertex_count, indexed))
        return 1;

    float hx = d->st.viewport[2] ? 1.f / (float)d->st.viewport[2] : 0.f;
    float hy = d->st.viewport[3] ? 1.f / (float)d->st.viewport[3] : 0.f;
    int alpha_func = rs[15] ? (int)rs[25] : 8;
    float alpha_ref = (float)(rs[24] & 0xFF);
    block_cache *vsb = block_for(vs), *psb = block_for(ps);
    uint32_t vs_bytes = fb_vs ? sizeof fixed_vertex : (vsb && vsb->bytes ? vsb->bytes : 16u);
    uint32_t ps_bytes = fb_ps ? sizeof fixed_pixel : (psb && psb->bytes ? psb->bytes : 16u);
    VkBuffer ubo_buf;
    VkDeviceSize ubo_off;
    uint8_t *ubo = stage_alloc((VkDeviceSize)vs_bytes + ps_bytes + ubo_alignment * 2u, ubo_alignment, &ubo_buf, &ubo_off);
    if (!ubo) return 0;
    VkDeviceSize vs_off = (ubo_off + ubo_alignment - 1) & ~(ubo_alignment - 1);
    VkDeviceSize ps_off = (vs_off + vs_bytes + ubo_alignment - 1) & ~(ubo_alignment - 1);
    stage_buf *host = NULL;
    for (int i = 0; i < stage_count; ++i) if (stages[i].buf == ubo_buf) host = &stages[i];
    if (!host || !host->map) return 0;
    if (fb_vs) memcpy(host->map + vs_off, &fixed_vertex, sizeof fixed_vertex);
    else fill_block(host->map + vs_off, vs_bytes, vsb, vs, &d->st, hx, hy, alpha_func, alpha_ref);
    if (fb_ps) memcpy(host->map + ps_off, &fixed_pixel, sizeof fixed_pixel);
    else fill_block(host->map + ps_off, ps_bytes, psb, ps, &d->st, hx, hy, alpha_func, alpha_ref);
    (void)ubo;
    if (vs_bytes > ubo_range || ps_bytes > ubo_range) {
        static int big;
        once(&big, "[vk] constant block of %d bytes exceeds the uniform range %d", (int)(vs_bytes > ps_bytes ? vs_bytes : ps_bytes),
            (int)ubo_range);
        return 0;
    }
    VkDescriptorSet sets[4];
    sets[0] = sets[1] = stage_ubo_set(host);
    if (!sets[0]) return 0;
    uint32_t dynamic_offsets[2] = { (uint32_t)vs_off, (uint32_t)ps_off };
    VkDescriptorImageInfo pinfo[16], vinfo[4];
    memset(pinfo, 0, sizeof pinfo);
    memset(vinfo, 0, sizeof vinfo);
    for (int i = 0; i < 16; ++i) {
        int dim = 0, used = 0, slot = i;
        if (fb_ps) {
            slot = i & 7;
            dim = i >= 8;
            used = (unsigned)slot < fixed_pixel.state[0] && fixed_pixel.color[slot][3] == (unsigned)dim;
        } else {
            for (int s = 0; s < ps->reflect.sampler_count && s < 16; ++s)
                if (ps->reflect.samplers[s].index == i) { used = 1; dim = ps->reflect.samplers[s].type; }
        }
        VkImageView view = dim == 1 ? dummy_cube_view : dim == 2 ? dummy_3d_view : dummy_view;
        VkSampler sampler = sampler_linear;
        if (used && d->st.textures[slot]) {
            d3d_texture *t = (d3d_texture *)d->st.textures[slot];
            vk_img *im = image_for_texture(t);
            /* A cube sampled as 2D or the reverse has no view of that type: the stand-in is bound. */
            if (im && !texture_is_target(d, t) && (dim == 1) == (im->cube != 0) && dim != 2) {
                if (t->mips_dirty) d3d_vk_generate_mips(t);
                barrier_to(im, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL);
                VkImageView v = sampling_view(im, dim == 1, d->st.ss[slot][11] != 0);
                if (v) { view = v; sampler = sampler_for_slot(d->st.ss[slot], t, im); }
            }
        }
        pinfo[i].sampler = sampler;
        pinfo[i].imageView = view;
        pinfo[i].imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
    }
    for (int i = 0; i < 4; ++i) {
        int dim = 0, used = 0;
        for (int s = 0; s < vs->reflect.sampler_count && s < 16; ++s)
            if (vs->reflect.samplers[s].index == i) { used = 1; dim = vs->reflect.samplers[s].type; }
        VkImageView view = dim == 1 ? dummy_cube_view : dummy_view;
        VkSampler sampler = sampler_nearest;
        if (used && d->st.textures[16 + i]) {
            d3d_texture *t = (d3d_texture *)d->st.textures[16 + i];
            vk_img *im = image_for_texture(t);
            if (im && !texture_is_target(d, t) && (dim == 1) == (im->cube != 0)) {
                if (t->mips_dirty) d3d_vk_generate_mips(t);
                barrier_for_sampling(im, VK_PIPELINE_STAGE_VERTEX_SHADER_BIT);
                VkImageView v = sampling_view(im, dim == 1, d->st.ss[16 + i][11] != 0);
                if (v) { view = v; sampler = sampler_for_slot(d->st.ss[16 + i], t, im); }
            }
        }
        vinfo[i].sampler = sampler;
        vinfo[i].imageView = view;
        vinfo[i].imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
    }
    /* A layout transition may have closed the pass while preparing descriptors. */
    if (!pass_open && !begin_targets(d, NULL)) return 0;
    sets[2] = sampler_set(ps_samp_layout, pinfo, 16);
    sets[3] = sampler_set(vs_samp_layout, vinfo, 4);
    if (!sets[2] || !sets[3]) return 0;
    vkCmdBindPipeline(void_vk_cmd(), VK_PIPELINE_BIND_POINT_GRAPHICS, pipe);
    vkCmdBindDescriptorSets(void_vk_cmd(), VK_PIPELINE_BIND_POINT_GRAPHICS, draw_layout, 0, 4, sets, 2, dynamic_offsets);
    if (attr_n) vkCmdBindVertexBuffers(void_vk_cmd(), 0, (uint32_t)attr_n, attr_bufs, attr_offs);

    VkRect2D vr;
    rect_to_image(d->rt[0], pass_color[0], (int)d->st.viewport[0], (int)d->st.viewport[1], (int)d->st.viewport[2],
        (int)d->st.viewport[3], &vr);
    if (!vr.extent.width || !vr.extent.height) return 0;
    VkRect2D sc = vr;
    if (rs[174]) {
        VkRect2D sr;
        rect_to_image(d->rt[0], pass_color[0], (int)d->st.scissor[0], (int)d->st.scissor[1], (int)d->st.scissor[2],
            (int)d->st.scissor[3], &sr);
        int x0 = vr.offset.x > sr.offset.x ? vr.offset.x : sr.offset.x;
        int y0 = vr.offset.y > sr.offset.y ? vr.offset.y : sr.offset.y;
        int x1 = vr.offset.x + (int)vr.extent.width;
        int y1 = vr.offset.y + (int)vr.extent.height;
        int sx1 = sr.offset.x + (int)sr.extent.width;
        int sy1 = sr.offset.y + (int)sr.extent.height;
        if (sx1 < x1) x1 = sx1;
        if (sy1 < y1) y1 = sy1;
        if (x1 < x0) x1 = x0;
        if (y1 < y0) y1 = y0;
        sc.offset.x = x0;
        sc.offset.y = y0;
        sc.extent.width = (uint32_t)(x1 - x0);
        sc.extent.height = (uint32_t)(y1 - y0);
    }
    VkViewport viewport = { (float)vr.offset.x, (float)vr.offset.y, (float)vr.extent.width, (float)vr.extent.height,
        d->st.viewport_z[0], d->st.viewport_z[1] };
    vkCmdSetViewport(void_vk_cmd(), 0, 1, &viewport);
    vkCmdSetScissor(void_vk_cmd(), 0, 1, &sc);
    float bias = 0, slope = 0;
    memcpy(&bias, &rs[195], 4);
    memcpy(&slope, &rs[175], 4);
    float scale = (pass_depth && pass_depth->format == VK_FORMAT_D16_UNORM) ? 65535.f : 16777215.f;
    vkCmdSetDepthBias(void_vk_cmd(), bias * scale, 0.f, slope);
    uint32_t bf = rs[193];
    float bc[4] = { ((bf >> 16) & 255) / 255.f, ((bf >> 8) & 255) / 255.f, (bf & 255) / 255.f, (bf >> 24) / 255.f };
    vkCmdSetBlendConstants(void_vk_cmd(), bc);

    if (indexed && direct) {
        vkCmdBindIndexBuffer(void_vk_cmd(), direct_ib, 0, index32 ? VK_INDEX_TYPE_UINT32 : VK_INDEX_TYPE_UINT16);
        vkCmdDrawIndexed(void_vk_cmd(), vertex_count, instances, start_index, (int32_t)base_vertex, 0);
    } else if (direct) {
        vkCmdDraw(void_vk_cmd(), vertex_count, instances, start_vertex, 0);
    } else if (indexed) {
        VkBuffer ibuf;
        VkDeviceSize ioff;
        uint32_t isz = index32 ? 4u : 2u;
        uint8_t *idst = stage_alloc((VkDeviceSize)vertex_count * isz, 16, &ibuf, &ioff);
        if (!idst) return 0;
        memcpy(idst, index_src + (size_t)start_index * isz, (size_t)vertex_count * isz);
        vkCmdBindIndexBuffer(void_vk_cmd(), ibuf, ioff, index32 ? VK_INDEX_TYPE_UINT32 : VK_INDEX_TYPE_UINT16);
        /* The staged range starts at base_vertex + min_index, including UP draws. */
        vkCmdDrawIndexed(void_vk_cmd(), vertex_count, instances, 0, -(int32_t)min_index, 0);
    } else {
        vkCmdDraw(void_vk_cmd(), vertex_count, instances, 0, 0);
    }
    ++draw_count;
    if (trace) void_log("[vk trace] recorded: %ux%u, fixed VS %d PS %d, depth %d", pass_w, pass_h, fb_vs, fb_ps,
        pass_depth != NULL);
    note_recorded_draw();
    return 1;
}

static void clear_image(d3d_device *d, uint32_t count, uint32_t rects, uint32_t flags, uint32_t color, float z, uint32_t stencil)
{
    target_set tg;
    if (!resolve_targets(d, NULL, &tg)) return;
    vk_img *c0 = tg.color[0];
    VkClearAttachment att[5];
    memset(att, 0, sizeof att);
    int na = 0;
    for (int i = 0; (flags & 1u) && i < tg.n; ++i) {
        att[na].aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
        att[na].colorAttachment = (uint32_t)i;
        att[na].clearValue.color.float32[0] = ((color >> 16) & 255) / 255.f;
        att[na].clearValue.color.float32[1] = ((color >> 8) & 255) / 255.f;
        att[na].clearValue.color.float32[2] = (color & 255) / 255.f;
        att[na].clearValue.color.float32[3] = (color >> 24) / 255.f;
        ++na;
    }
    if ((flags & 6u) && tg.depth) {
        att[na].aspectMask = 0;
        if (flags & 2u) att[na].aspectMask |= VK_IMAGE_ASPECT_DEPTH_BIT;
        if ((flags & 4u) && tg.depth->stencil) att[na].aspectMask |= VK_IMAGE_ASPECT_STENCIL_BIT;
        att[na].clearValue.depthStencil.depth = z;
        att[na].clearValue.depthStencil.stencil = stencil;
        if (att[na].aspectMask) ++na;
    }
    if (!na) return;
    VkClearRect cr[16];
    uint32_t nr = 0;
    if (!count || !rects) {
        rect_to_image(d->rt[0], c0, (int)d->st.viewport[0], (int)d->st.viewport[1], (int)d->st.viewport[2],
            (int)d->st.viewport[3], &cr[0].rect);
        if (d->st.rs[174]) {
            VkRect2D sr;
            rect_to_image(d->rt[0], c0, (int)d->st.scissor[0], (int)d->st.scissor[1], (int)d->st.scissor[2],
                (int)d->st.scissor[3], &sr);
            int x0 = cr[0].rect.offset.x > sr.offset.x ? cr[0].rect.offset.x : sr.offset.x;
            int y0 = cr[0].rect.offset.y > sr.offset.y ? cr[0].rect.offset.y : sr.offset.y;
            int x1 = cr[0].rect.offset.x + (int)cr[0].rect.extent.width;
            int y1 = cr[0].rect.offset.y + (int)cr[0].rect.extent.height;
            int sx1 = sr.offset.x + (int)sr.extent.width, sy1 = sr.offset.y + (int)sr.extent.height;
            if (sx1 < x1) x1 = sx1;
            if (sy1 < y1) y1 = sy1;
            cr[0].rect.offset.x = x0;
            cr[0].rect.offset.y = y0;
            cr[0].rect.extent.width = x1 > x0 ? (uint32_t)(x1 - x0) : 0;
            cr[0].rect.extent.height = y1 > y0 ? (uint32_t)(y1 - y0) : 0;
        }
        cr[0].baseArrayLayer = 0;
        cr[0].layerCount = 1;
        if (cr[0].rect.extent.width && cr[0].rect.extent.height) nr = 1;
    } else {
        /* Same pixel box as the GLES clear: viewport, then scissor when it is on. */
        int vx = (int)d->st.viewport[0], vy = (int)d->st.viewport[1];
        int vx2 = vx + (int)d->st.viewport[2], vy2 = vy + (int)d->st.viewport[3];
        if (d->st.rs[174]) {
            int sx = (int)d->st.scissor[0], sy = (int)d->st.scissor[1];
            int sx2 = sx + (int)d->st.scissor[2], sy2 = sy + (int)d->st.scissor[3];
            if (sx > vx) vx = sx;
            if (sy > vy) vy = sy;
            if (sx2 < vx2) vx2 = sx2;
            if (sy2 < vy2) vy2 = sy2;
        }
        for (uint32_t i = 0; i < count && nr < 16; ++i) {
            int x1 = (int)MEM32(rects + 16 * i), y1 = (int)MEM32(rects + 16 * i + 4);
            int x2 = (int)MEM32(rects + 16 * i + 8), y2 = (int)MEM32(rects + 16 * i + 12);
            if (!d3d_vk_clip_clear_rect(x1, y1, x2, y2, vx, vy, vx2, vy2, &x1, &y1, &x2, &y2)) continue;
            rect_to_image(d->rt[0], c0, x1, y1, x2 - x1, y2 - y1, &cr[nr].rect);
            cr[nr].baseArrayLayer = 0;
            cr[nr].layerCount = 1;
            if (cr[nr].rect.extent.width && cr[nr].rect.extent.height) ++nr;
        }
    }
    if (!nr) return;
    int whole = nr == 1 && cr[0].rect.offset.x == 0 && cr[0].rect.offset.y == 0 &&
        cr[0].rect.extent.width == c0->w && cr[0].rect.extent.height == c0->h;
    if (whole && !pass_matches(&tg)) {
        /* A pass on other targets may share an image (depth, an MRT color) with
         * these; draws recorded into it later must not precede the deferred clear. */
        end_pass();
        if (pclear.active && !same_targets(&tg, &pclear.t)) flush_pending_clear();
        if (!pclear.active) {
            memset(&pclear, 0, sizeof pclear);
            pclear.t = tg;
            pclear.active = 1;
        }
        for (int k = 0; k < na; ++k) {
            if (att[k].aspectMask == VK_IMAGE_ASPECT_COLOR_BIT) {
                pclear.mask |= 1u << att[k].colorAttachment;
                pclear.values[att[k].colorAttachment] = att[k].clearValue;
                continue;
            }
            if (att[k].aspectMask & VK_IMAGE_ASPECT_DEPTH_BIT) {
                pclear.mask |= 16u;
                pclear.values[tg.n].depthStencil.depth = z;
            }
            if (att[k].aspectMask & VK_IMAGE_ASPECT_STENCIL_BIT) {
                pclear.mask |= 32u;
                pclear.values[tg.n].depthStencil.stencil = stencil;
            }
        }
        return;
    }
    if (!begin_targets(d, NULL)) return;
    vkCmdClearAttachments(void_vk_cmd(), (uint32_t)na, att, nr, cr);
}

void d3d_vk_clear(d3d_device *d, uint32_t count, uint32_t rects, uint32_t flags, uint32_t color, float z, uint32_t stencil)
{
    if (!d || !void_draw_is_vulkan()) return;
    char err[80];
    if (void_vk_frame_begin(err, sizeof err) != 0) return;
    clear_image(d, count, rects, flags, color, z, stencil);
}

static void image_rect(d3d_surface *s, vk_img *im, const uint32_t *r, int *x0, int *y0, int *x1, int *y1)
{
    GLint g[4];
    d3d_surface_gl_rect(s, r, g);
    *x0 = g[0]; *y0 = g[1]; *x1 = g[2]; *y1 = g[3];
    if (im) {
        if (*x0 < 0) *x0 = 0;
        if (*y0 < 0) *y0 = 0;
        if (*x1 > (int)im->w) *x1 = (int)im->w;
        if (*y1 > (int)im->h) *y1 = (int)im->h;
    }
}

void d3d_vk_blit(d3d_surface *src, const uint32_t *sr, d3d_surface *dst, const uint32_t *dr, uint32_t filter)
{
    if (!src || !dst || !void_draw_is_vulkan()) return;
    if (d3d_trace_active()) void_log("[vk trace] blit %ux%u fmt %u -> %ux%u fmt %u, backbuffer %d/%d",
        src->width, src->height, src->format, dst->width, dst->height, dst->format,
        src == g_d3d_device->backbuffer, dst == g_d3d_device->backbuffer);
    char err[80];
    if (void_vk_frame_begin(err, sizeof err) != 0) return;
    vk_img *si = image_for_surface(src), *di = image_for_surface(dst);
    if (!si || !di || si == di || si->block || di->block) return;
    if (dst->container && dst->level == 0 && (dst->container->usage & D3DUSAGE_AUTOGENMIPMAP) && dst->container->levels > 1)
        dst->container->mips_dirty = 1;
    end_pass();
    barrier_to(si, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL);
    barrier_to(di, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);
    int sx0, sy0, sx1, sy1, dx0, dy0, dx1, dy1;
    image_rect(src, si, sr, &sx0, &sy0, &sx1, &sy1);
    image_rect(dst, di, dr, &dx0, &dy0, &dx1, &dy1);
    if (sx1 <= sx0 || sy1 <= sy0 || dx1 <= dx0 || dy1 <= dy0) return;
    VkImageBlit blit = {0};
    blit.srcSubresource.aspectMask = si->depth ? VK_IMAGE_ASPECT_DEPTH_BIT : VK_IMAGE_ASPECT_COLOR_BIT;
    blit.srcSubresource.baseArrayLayer = (src->container && si->cube) ? src->face : 0;
    blit.srcSubresource.layerCount = 1;
    blit.dstSubresource.aspectMask = di->depth ? VK_IMAGE_ASPECT_DEPTH_BIT : VK_IMAGE_ASPECT_COLOR_BIT;
    blit.dstSubresource.baseArrayLayer = (dst->container && di->cube) ? dst->face : 0;
    blit.dstSubresource.layerCount = 1;
    blit.srcOffsets[0].x = sx0; blit.srcOffsets[0].y = sy0;
    blit.srcOffsets[1].x = sx1; blit.srcOffsets[1].y = sy1; blit.srcOffsets[1].z = 1;
    blit.dstOffsets[0].x = dx0; blit.dstOffsets[0].y = dy0;
    blit.dstOffsets[1].x = dx1; blit.dstOffsets[1].y = dy1; blit.dstOffsets[1].z = 1;
    int rescales = (sx1 - sx0) != (dx1 - dx0) || (sy1 - sy0) != (dy1 - dy0);
    VkFilter vkfilter = (!si->depth && (filter >= 2 || rescales)) ? VK_FILTER_LINEAR : VK_FILTER_NEAREST;
    vkCmdBlitImage(void_vk_cmd(), si->image, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, di->image,
        VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &blit, vkfilter);
    barrier_to(si, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL);
    barrier_to(di, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL);
}

void d3d_vk_fill(d3d_surface *dst, const uint32_t *r, uint32_t color)
{
    if (!dst || !g_d3d_device || !void_draw_is_vulkan()) return;
    char err[80];
    if (void_vk_frame_begin(err, sizeof err) != 0) return;
    if (!begin_targets(g_d3d_device, dst)) return;
    VkClearAttachment att;
    memset(&att, 0, sizeof att);
    att.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
    att.colorAttachment = 0;
    att.clearValue.color.float32[0] = ((color >> 16) & 255) / 255.f;
    att.clearValue.color.float32[1] = ((color >> 8) & 255) / 255.f;
    att.clearValue.color.float32[2] = (color & 255) / 255.f;
    att.clearValue.color.float32[3] = (color >> 24) / 255.f;
    VkClearRect cr;
    memset(&cr, 0, sizeof cr);
    int x0 = r ? (int)r[0] : 0;
    int y0 = r ? (int)r[1] : 0;
    int x1 = r ? (int)r[2] : (int)dst->width;
    int y1 = r ? (int)r[3] : (int)dst->height;
    rect_to_image(dst, pass_color[0], x0, y0, x1 - x0, y1 - y0, &cr.rect);
    cr.baseArrayLayer = 0;
    cr.layerCount = 1;
    if (cr.rect.extent.width && cr.rect.extent.height)
        vkCmdClearAttachments(void_vk_cmd(), 1, &att, 1, &cr);
}

/* Room in the staging buffers for an upload. A loading screen fills many
 * times their size without presenting: what is recorded is submitted and the
 * buffers start again, unless the frame already holds its swapchain image. */
static uint8_t *upload_room(VkDeviceSize bytes, VkBuffer *buf, VkDeviceSize *off)
{
    VkDeviceSize used = 0;
    for (int i = 0; i < stage_count; ++i) used += stages[i].used;
    if (used + bytes > (96u << 20) && !pass_open && void_vk_recording()) {
        void_vk_flush();
        char err[80];
        if (void_vk_frame_begin(err, sizeof err) != 0) return NULL;
        ++upload_flushes;
    }
    uint8_t *dst = stage_alloc(bytes, 16, buf, off);
    if (!dst) {
        static int said;
        once(&said, "[vk] no staging room for a %u KB upload (%d buffers)", (int)(bytes >> 10), stage_count);
    }
    return dst;
}

static void level_size(const vk_img *im, uint32_t level, uint32_t *w, uint32_t *h)
{
    *w = im->w >> level ? im->w >> level : 1;
    *h = im->h >> level ? im->h >> level : 1;
}

/* Tightly packed texels or blocks of one rect of one level, already in the image's format. */
static void copy_to_image(vk_img *im, uint32_t face, uint32_t level, uint32_t x, uint32_t y, uint32_t w, uint32_t h,
    VkBuffer buf, VkDeviceSize off)
{
    end_pass();
    barrier_to(im, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);
    VkBufferImageCopy region = {0};
    region.bufferOffset = off;
    region.imageSubresource.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
    region.imageSubresource.mipLevel = level;
    region.imageSubresource.baseArrayLayer = face;
    region.imageSubresource.layerCount = 1;
    region.imageOffset.x = (int)x;
    region.imageOffset.y = (int)y;
    region.imageExtent.width = w;
    region.imageExtent.height = h;
    region.imageExtent.depth = 1;
    vkCmdCopyBufferToImage(void_vk_cmd(), buf, im->image, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &region);
    barrier_to(im, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL);
    if (face == 0 || im->cube) im->filled |= 1u << level;
    ++upload_levels;
}

void d3d_vk_upload(d3d_texture *t, uint32_t face, uint32_t level, uint32_t x, uint32_t y, uint32_t w, uint32_t h,
    const void *data, uint32_t pitch, int compressed)
{
    if (!t || !data || !w || !h || !void_draw_is_vulkan()) return;
    char err[80];
    if (void_vk_frame_begin(err, sizeof err) != 0) return;
    vk_img *im = image_for_texture(t);
    if (!im || level >= im->levels || face >= im->layers) return;
    if ((compressed != 0) != (im->block != 0)) {
        static int said;
        once(&said, "[vk] an upload (blocks %d) into an image (blocks %d) is skipped", compressed, im->block);
        return;
    }
    uint32_t lw, lh;
    level_size(im, level, &lw, &lh);
    if (x >= lw || y >= lh) return;
    if (x + w > lw) w = lw - x;
    if (y + h > lh) h = lh - y;
    uint32_t bpp = 4;
    if (!compressed && t->fmt && t->fmt->gl_bits) bpp = t->fmt->gl_bits / 8u;
    if (!bpp) bpp = 4;
    int rgb = !compressed && t->fmt && t->fmt->internal == GL_RGB8;
    VkDeviceSize bytes;
    if (compressed) bytes = (VkDeviceSize)pitch * ((h + 3) / 4);
    else bytes = (VkDeviceSize)w * h * (rgb ? 4u : bpp);
    VkBuffer buf;
    VkDeviceSize off;
    uint8_t *dst = upload_room(bytes, &buf, &off);
    if (!dst) return;
    if (rgb) {
        /* Three-byte texels in an RGBA8 image. */
        const uint8_t *src = (const uint8_t *)data;
        for (uint32_t row = 0; row < h; ++row) {
            for (uint32_t col = 0; col < w; ++col) {
                const uint8_t *px = src + (size_t)row * pitch + col * 3u;
                uint8_t *o = dst + ((size_t)row * w + col) * 4u;
                o[0] = px[0]; o[1] = px[1]; o[2] = px[2]; o[3] = 255;
            }
        }
    } else if (!compressed && pitch != w * bpp) {
        const uint8_t *src = (const uint8_t *)data;
        for (uint32_t row = 0; row < h; ++row) memcpy(dst + (size_t)row * w * bpp, src + (size_t)row * pitch, (size_t)w * bpp);
    } else {
        memcpy(dst, data, (size_t)bytes);
    }
    upload_bytes_total += (uint32_t)(bytes >> 10);
    if (compressed) ++upload_block_levels;
    copy_to_image(im, face, level, x, y, w, h, buf, off);
}

/* A whole level's blocks in the image's own block format: the launcher's
 * converted copy (ETC2 RGB/RGBA, ASTC 4x4) or the game's DXT. */
void d3d_vk_upload_blocks(d3d_texture *t, uint32_t face, uint32_t level, const void *blocks, size_t bytes)
{
    if (!t || !blocks || !bytes || !void_draw_is_vulkan()) return;
    char err[80];
    if (void_vk_frame_begin(err, sizeof err) != 0) return;
    vk_img *im = image_for_texture(t);
    if (!im || !im->block || level >= im->levels || face >= im->layers) return;
    uint32_t lw, lh;
    level_size(im, level, &lw, &lh);
    /* 4x4 blocks of 8 bytes (BC1, ETC2 RGB) or 16 (BC2, BC3, ETC2 RGBA, ASTC 4x4). */
    size_t each = (im->format == VK_FORMAT_BC1_RGBA_UNORM_BLOCK || im->format == VK_FORMAT_ETC2_R8G8B8_UNORM_BLOCK) ? 8u : 16u;
    size_t need = (size_t)((lw + 3) / 4) * ((lh + 3) / 4) * each;
    if (bytes != need) {
        static int said;
        once(&said, "[vk] a block level of %d bytes where %d are needed is skipped", (int)bytes, (int)need);
        return;
    }
    VkBuffer buf;
    VkDeviceSize off;
    uint8_t *dst = upload_room(bytes, &buf, &off);
    if (!dst) return;
    memcpy(dst, blocks, bytes);
    upload_bytes_total += (uint32_t)(bytes >> 10);
    ++upload_block_levels;
    copy_to_image(im, face, level, 0, 0, lw, lh, buf, off);
}

static int blit_ok(VkFormat f)
{
    VkFormatProperties fp;
    vkGetPhysicalDeviceFormatProperties(void_vk_gpu(), f, &fp);
    const VkFormatFeatureFlags need = VK_FORMAT_FEATURE_BLIT_SRC_BIT | VK_FORMAT_FEATURE_BLIT_DST_BIT |
        VK_FORMAT_FEATURE_SAMPLED_IMAGE_FILTER_LINEAR_BIT;
    return (fp.optimalTilingFeatures & need) == need;
}

static void level_barrier(vk_img *im, uint32_t level, uint32_t count, VkImageLayout from, VkImageLayout to)
{
    VkImageMemoryBarrier b = {0};
    b.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER;
    b.srcAccessMask = from == VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL ? VK_ACCESS_TRANSFER_WRITE_BIT : VK_ACCESS_TRANSFER_READ_BIT;
    b.dstAccessMask = to == VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL ? VK_ACCESS_TRANSFER_READ_BIT :
        to == VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL ? VK_ACCESS_TRANSFER_WRITE_BIT : VK_ACCESS_SHADER_READ_BIT;
    b.oldLayout = from;
    b.newLayout = to;
    b.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
    b.image = im->image;
    b.subresourceRange.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
    b.subresourceRange.baseMipLevel = level;
    b.subresourceRange.levelCount = count;
    b.subresourceRange.layerCount = im->layers ? im->layers : 1;
    VkPipelineStageFlags after = (to == VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL) ?
        (VK_PIPELINE_STAGE_VERTEX_SHADER_BIT | VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT) : VK_PIPELINE_STAGE_TRANSFER_BIT;
    vkCmdPipelineBarrier(void_vk_cmd(), VK_PIPELINE_STAGE_TRANSFER_BIT, after, 0, 0, NULL, 0, NULL, 1, &b);
}

/* The chain below level 0, each level filtered from the one above: a texture
 * loaded with fewer levels than it was made with, and a target with
 * AUTOGENMIPMAP after a render (the GLES side's mips_dirty rebuild). Block
 * formats keep the levels their file has. */
void d3d_vk_generate_mips(d3d_texture *t)
{
    if (!t || !void_draw_is_vulkan()) return;
    t->mips_dirty = 0;
    vk_img *im = (vk_img *)t->vk;
    if (!im || im->levels < 2 || im->block || im->depth || !(im->filled & 1u || im->attach)) return;
    static VkFormat checked;
    static int checked_ok;
    if (checked != im->format) { checked = im->format; checked_ok = blit_ok(im->format); }
    if (!checked_ok) return;
    char err[80];
    if (void_vk_frame_begin(err, sizeof err) != 0) return;
    end_pass();
    barrier_to(im, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL);
    for (uint32_t l = 1; l < im->levels; ++l) {
        uint32_t sw, sh, dw, dh;
        level_size(im, l - 1, &sw, &sh);
        level_size(im, l, &dw, &dh);
        level_barrier(im, l - 1, 1, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL);
        VkImageBlit blit = {0};
        blit.srcSubresource.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
        blit.srcSubresource.mipLevel = l - 1;
        blit.srcSubresource.layerCount = im->layers ? im->layers : 1;
        blit.dstSubresource.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
        blit.dstSubresource.mipLevel = l;
        blit.dstSubresource.layerCount = im->layers ? im->layers : 1;
        blit.srcOffsets[1].x = (int)sw; blit.srcOffsets[1].y = (int)sh; blit.srcOffsets[1].z = 1;
        blit.dstOffsets[1].x = (int)dw; blit.dstOffsets[1].y = (int)dh; blit.dstOffsets[1].z = 1;
        vkCmdBlitImage(void_vk_cmd(), im->image, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, im->image,
            VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &blit, VK_FILTER_LINEAR);
    }
    level_barrier(im, 0, im->levels - 1, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL);
    level_barrier(im, im->levels - 1, 1, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL);
    im->layout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
    im->read_stages = VK_PIPELINE_STAGE_VERTEX_SHADER_BIT | VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT; /* level_barrier */
    im->filled = (1u << im->levels) - 1u;
}

static void forget_image(vk_img *im)
{
    if (!im) return;
    /* The other targets of a pending clear still need it; destroy_image (frames
     * later, outside a recording command buffer) could only drop it. */
    if (pending_has(im)) flush_pending_clear();
    if (pass_uses(im)) end_pass();
    im->key = NULL;
    im->dead = 1;
    im->dead_serial = void_vk_serial();
}

void d3d_vk_forget_surface(d3d_surface *s) { if (s && s->vk) { forget_image((vk_img *)s->vk); s->vk = NULL; } }
void d3d_vk_forget_texture(d3d_texture *t) { if (t && t->vk) { forget_image((vk_img *)t->vk); t->vk = NULL; } }

int d3d_vk_present(uint32_t width, uint32_t height, char *error, size_t error_n)
{
    (void)width;
    (void)height;
    char err[96];
    if (void_vk_frame_begin(err, sizeof err) != 0) {
        if (error && error_n) snprintf(error, error_n, "%s", err);
        return -1;
    }
    flush_pending_clear();
    end_pass();
    uint32_t swap_index;
    if (void_vk_acquire(&swap_index, err, sizeof err) != 0) {
        if (error && error_n) snprintf(error, error_n, "%s", err);
        return -1;
    }
    uint32_t sw = 0, sh = 0;
    void_vk_extent(&sw, &sh);
    VkCommandBuffer cmdb = void_vk_cmd();
    d3d_surface *backbuffer = g_d3d_device ? g_d3d_device->backbuffer : NULL;
    vk_img *scene = backbuffer ? (vk_img *)backbuffer->vk : NULL;
    VkImageView scene_view = VK_NULL_HANDLE;
    if (scene && scene->layout != VK_IMAGE_LAYOUT_UNDEFINED) {
        barrier_to(scene, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL);
        scene_view = sampling_view(scene, 0, 0);
    }
    if (!void_vk_record_scene(swap_index, scene_view, scene ? scene->w : 0, scene ? scene->h : 0)) {
        void_vk_release_acquired(swap_index);
        if (error && error_n) snprintf(error, error_n, "framebuffer");
        return -1;
    }
    if (vkEndCommandBuffer(cmdb) != VK_SUCCESS) {
        void_vk_release_acquired(swap_index);
        if (error && error_n) snprintf(error, error_n, "command");
        return -1;
    }
    ++present_count;
    if (present_count <= 4 || present_count % 120u == 0 || (draw_count > 50 && !big_logged)) {
        if (draw_count > 50) big_logged = 1;
        void_log("[vk] draws %u spirv %ux%u; images %u, levels uploaded %u (%u of blocks), %u MB, %u upload flushes, "
            "%d modules, %d pipelines, %d samplers, sampler sets reused %u written %u; draws in place %u staged %u, "
            "mirrors %u (%u MB, %u uploads); passes %u, clear-load %u, clear-only %u, vertex-read %u", draw_count, sw, sh, upload_images,
            upload_levels, upload_block_levels, upload_bytes_total >> 10, upload_flushes, d3d_vk_shader_module_count(), pipe_count,
            sampler_count, set_hits, set_misses, direct_draws, staged_draws, mirror_live, (unsigned)(mirror_bytes >> 20),
            mirror_uploads, pass_begins, pass_clear_begins, pass_clear_flushes, vertex_read_barriers);
    }
    if (void_vk_submit_present(swap_index, err, sizeof err) != 0) {
        if (error && error_n) snprintf(error, error_n, "%s", err);
        return -1;
    }
    return 0;
}
#else

#ifdef VOID_DRAW_PROBE
#include "d3d9_probe_frames.h"
#endif

void d3d_vk_frame_reset(void) {}
int d3d_vk_draw(d3d_device *d, d3d_shader *vs, d3d_shader *ps, uint32_t primitive, uint32_t start_vertex,
    uint32_t vertex_count, int indexed, uint32_t base_vertex, uint32_t start_index, const void *up_vertices,
    uint32_t up_stride, const void *up_indices, int up_index32)
{
    (void)d; (void)vs; (void)ps; (void)primitive; (void)start_vertex; (void)indexed;
    (void)base_vertex; (void)start_index; (void)up_vertices; (void)up_stride; (void)up_indices; (void)up_index32;
    if (!d3d_vk_draw_accepted(vertex_count)) return 0;
#ifdef VOID_DRAW_PROBE
    {
        /* A null stage is fixed-function or one-shader. Both still rasterize. */
        int missing_vs = vs == NULL;
        int missing_ps = ps == NULL;
        int kind = 1;
        if (missing_vs && missing_ps) kind = 8;
        else if (missing_vs) kind = 2;
        else if (missing_ps) kind = 4;
        if (!d3d_probe_vk_draw(vertex_count, kind)) return 0;
    }
#endif
    note_recorded_draw();
    return 1;
}
void d3d_vk_clear(d3d_device *d, uint32_t count, uint32_t rects, uint32_t flags, uint32_t color, float z, uint32_t stencil)
{ (void)d; (void)count; (void)rects; (void)flags; (void)color; (void)z; (void)stencil; }
void d3d_vk_blit(d3d_surface *src, const uint32_t *sr, d3d_surface *dst, const uint32_t *dr, uint32_t filter)
{ (void)src; (void)sr; (void)dst; (void)dr; (void)filter; }
void d3d_vk_fill(d3d_surface *dst, const uint32_t *rect, uint32_t color) { (void)dst; (void)rect; (void)color; }
void d3d_vk_upload(d3d_texture *t, uint32_t face, uint32_t level, uint32_t x, uint32_t y, uint32_t w, uint32_t h,
    const void *data, uint32_t pitch, int compressed)
{ (void)t; (void)face; (void)level; (void)x; (void)y; (void)w; (void)h; (void)data; (void)pitch; (void)compressed; }
void d3d_vk_upload_blocks(d3d_texture *t, uint32_t face, uint32_t level, const void *blocks, size_t bytes)
{ (void)t; (void)face; (void)level; (void)blocks; (void)bytes; }
void d3d_vk_generate_mips(d3d_texture *t) { (void)t; }
void d3d_vk_forget_view(void *view) { (void)view; }
void d3d_vk_forget_surface(d3d_surface *s) { (void)s; }
void d3d_vk_forget_texture(d3d_texture *t) { (void)t; }
void d3d_vk_forget_buffer(d3d_buffer *b) { (void)b; }
int d3d_vk_present(uint32_t width, uint32_t height, char *error, size_t error_n)
{ (void)width; (void)height; (void)error; (void)error_n; return -1; }

#endif
