/* Vulkan shader-module cache. Keyed by module id plus library generation, or
 * by an immortal SPIR-V pointer. The driver copies pCode before create returns. */
#if defined(VOID_VK_MODULE_TEST)
#include "d3d9_vk_modules.h"
#include "void_shaderlib.h"
#include <string.h>
#else
#include "d3d9_vk.h"
#include "d3d9_internal.h"
#include "void_vk.h"
#include "d3d9_vk_modules.h"
#endif

extern void void_log(const char *fmt, ...);

enum { MODULE_MAX = 16384 };

static VkShaderModule modules[MODULE_MAX];
static uint32_t module_lo[MODULE_MAX], module_hi[MODULE_MAX];
static int module_count;

int d3d_vk_shader_module_count(void) { return module_count; }

static void module_log_once(int *flag, const char *fmt, int a, int b)
{
    if (*flag) return;
    *flag = 1;
    void_log(fmt, a, b);
}

void d3d_shader_retain_spirv(d3d_shader *sh, const void_shader_view *view)
{
    if (!sh || !view) return;
    sh->spirv_words = view->spirv_words;
    sh->spirv_mod = view->spirv_mod;
    sh->spirv_gen = view->spirv_gen;
    /* Library bytes live in the decode cache. Keep the module id, not the pointer. */
    sh->spirv = view->spirv_mod == 0xffffffffu ? view->spirv : NULL;
}

void stage_identity(const d3d_shader *sh, uint32_t *lo, uint32_t *hi)
{
    uint32_t mod = sh && sh->spirv_mod != 0xffffffffu ? sh->spirv_mod : 0xffffffffu;
    uint32_t gen = sh ? sh->spirv_gen : 0;
    const void *immortal = (sh && mod == 0xffffffffu) ? sh->spirv : NULL;
    void_shader_module_key(gen, mod, immortal, lo, hi);
}

int resolve_stage(const d3d_shader *sh, const uint32_t **code, uint32_t *words)
{
    if (!sh || !code || !words) return 0;
    if (sh->spirv_mod != 0xffffffffu) {
        if (sh->spirv_gen != void_shaderlib_generation()) return 0;
        return void_shaderlib_spirv(sh->spirv_mod, code, words);
    }
    *code = sh->spirv;
    *words = sh->spirv_words;
    return sh->spirv && sh->spirv_words >= 5;
}

VkShaderModule module_for_shader(const d3d_shader *sh)
{
    uint32_t lo, hi;
    const uint32_t *code = NULL;
    uint32_t words = 0;
    if (!sh) return VK_NULL_HANDLE;
    stage_identity(sh, &lo, &hi);
    if (sh->spirv_mod == 0xffffffffu && d3d_vk_use_fallback(sh->spirv, sh->spirv_words)) return VK_NULL_HANDLE;
    /* Open addressing by stable identity. A decompressed buffer is reused. */
    unsigned slot = (unsigned)((lo ^ (hi * 16777619u)) * 2654435761u) & (MODULE_MAX - 1);
    for (int n = 0; n < MODULE_MAX; ++n) {
        unsigned at = (slot + (unsigned)n) & (MODULE_MAX - 1);
        if (modules[at] && module_lo[at] == lo && module_hi[at] == hi) return modules[at];
        if (modules[at]) continue;
        if (module_count >= MODULE_MAX - 64) break;
        if (!resolve_stage(sh, &code, &words) || !code || words < 5 || code[0] != 0x07230203u) return VK_NULL_HANDLE;
        VkShaderModule mod = VK_NULL_HANDLE;
        /* The driver copies pCode before this returns. The LRU buffer may be reused next. */
        if (void_vk_shader_module(code, words, &mod) != VK_SUCCESS) {
            static int refused;
            if (refused++ < 8) void_log("[vk] shader module refused (%u words)", words);
            return VK_NULL_HANDLE;
        }
        module_lo[at] = lo;
        module_hi[at] = hi;
        modules[at] = mod;
        ++module_count;
        return mod;
    }
    static int full;
    module_log_once(&full, "[vk] shader module table full (%d)", module_count, 0);
    return VK_NULL_HANDLE;
}
