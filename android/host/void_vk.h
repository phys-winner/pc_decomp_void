/* Device Vulkan objects shared by the swapchain present and the scene recorder. */
#ifndef VOID_VK_H
#define VOID_VK_H

#include <stddef.h>
#include <stdint.h>

#if defined(__ANDROID__)
#include "void_vkfn.h"

/* The driver the launcher chose (port.json modes "vulkan", "turnip", "panvk"). */
enum { VOID_VK_SYSTEM = 0, VOID_VK_TURNIP = 1, VOID_VK_PANVK = 2 };
void void_vk_set_driver(int kind, const char *native_dir);
int void_vk_driver_kind(void);
const char *void_vk_driver_label(void);

/* What the running driver offers the texture path: block families it samples
 * with linear filtering in optimal tiling, its anisotropy limit, its version. */
typedef struct void_vk_caps_t {
    int bc, etc2, astc;
    int independent_blend;
    float max_anisotropy;
    uint32_t api;
    char device[256];
} void_vk_caps_t;
/* Boots the device when it is not running yet. NULL when it cannot start. */
const void_vk_caps_t *void_vk_caps(void);
int void_vk_format_sampled(VkFormat format);
/* Submit what is recorded and wait for it; the next call records anew. */
void void_vk_flush(void);
/* A shader module for this device: SPIR-V 1.3 words become 1.0 on a Vulkan 1.0 driver. */
VkResult void_vk_shader_module(const uint32_t *code, uint32_t words, VkShaderModule *out);

int void_vk_boot(char *error, size_t error_n);
VkDevice void_vk_device(void);
VkPhysicalDevice void_vk_gpu(void);
VkQueue void_vk_queue(void);
uint32_t void_vk_family(void);
VkPipelineCache void_vk_pipeline_cache(void);
VkCommandBuffer void_vk_cmd(void);
int void_vk_recording(void);
/* Submissions in flight. A slot's command buffer, fence, semaphores and the
 * backend's staging and descriptor pool are reused only after its fence. */
#define VOID_VK_FRAMES 2
/* The slot being recorded, and how many submissions have begun (from 1). */
uint32_t void_vk_slot(void);
uint32_t void_vk_serial(void);
/* Wait for the submission that last used the next slot, then begin its command buffer. */
int void_vk_frame_begin(char *error, size_t error_n);
void void_vk_extent(uint32_t *width, uint32_t *height);
int void_vk_record_scene(uint32_t index, VkImageView view, uint32_t scene_w, uint32_t scene_h);
uint32_t void_vk_memory_type(uint32_t bits, VkMemoryPropertyFlags want);
int void_vk_acquire(uint32_t *index, char *error, size_t error_n);
void void_vk_release_acquired(uint32_t index);
int void_vk_submit_present(uint32_t index, char *error, size_t error_n);
/* No ANativeWindow: draw into an offscreen image. A real window still uses the swapchain. */
int void_vk_is_headless(void);
int void_vk_read_rgba(uint8_t *dst, uint32_t *width, uint32_t *height);
#endif

#endif
