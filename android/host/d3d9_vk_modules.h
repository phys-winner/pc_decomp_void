/* Shader-module identity shared by the Vulkan recorder and the lifetime test.
 * The test compiles this header's translation unit with VOID_VK_MODULE_TEST
 * and a stub driver. Android uses the real d3d_shader and VkShaderModule. */
#ifndef D3D9_VK_MODULES_H
#define D3D9_VK_MODULES_H

#include <stdint.h>

struct void_shader_view;

#if defined(VOID_VK_MODULE_TEST)
#include "d3d9_vk.h"
struct d3d_shader {
    const uint32_t *spirv;
    uint32_t spirv_words;
    uint32_t spirv_mod;
    uint32_t spirv_gen;
};
typedef uint64_t VkShaderModule;
typedef int VkResult;
#define VK_NULL_HANDLE ((VkShaderModule)0)
#define VK_SUCCESS 0
VkResult void_vk_shader_module(const uint32_t *code, uint32_t words, VkShaderModule *out);
VkShaderModule module_for_shader(const struct d3d_shader *sh);
#else
struct d3d_shader;
#endif

void d3d_shader_retain_spirv(struct d3d_shader *sh, const struct void_shader_view *view);
void stage_identity(const struct d3d_shader *sh, uint32_t *lo, uint32_t *hi);
int resolve_stage(const struct d3d_shader *sh, const uint32_t **code, uint32_t *words);
int d3d_vk_shader_module_count(void);

#endif
