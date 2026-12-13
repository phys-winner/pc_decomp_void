/* Every Vulkan function the renderer calls, resolved from the driver the
 * launcher chose: the system loader (libvulkan.so) or an app-local Mesa
 * driver through adrenotools (void_vk.c, void_vk_open_driver). The source
 * keeps the usual vkName spelling; each name is a pointer in void_vkfn. */
#ifndef VOID_VKFN_H
#define VOID_VKFN_H

#if defined(__ANDROID__)
#ifndef VK_NO_PROTOTYPES
#define VK_NO_PROTOTYPES 1
#endif
#ifndef VK_USE_PLATFORM_ANDROID_KHR
#define VK_USE_PLATFORM_ANDROID_KHR 1
#endif
#include <vulkan/vulkan.h>

#define VOID_VK_WSI_FUNCTIONS(X) \
    X(CreateAndroidSurfaceKHR) X(DestroySurfaceKHR) X(GetPhysicalDeviceSurfaceSupportKHR) \
    X(GetPhysicalDeviceSurfaceCapabilitiesKHR) X(GetPhysicalDeviceSurfaceFormatsKHR) X(CreateSwapchainKHR) \
    X(DestroySwapchainKHR) X(GetSwapchainImagesKHR) X(AcquireNextImageKHR) X(QueuePresentKHR)

#define VOID_VK_CORE_FUNCTIONS(X) \
    X(CreateInstance) X(DestroyInstance) X(EnumeratePhysicalDevices) X(GetPhysicalDeviceProperties) \
    X(GetPhysicalDeviceFeatures) X(GetPhysicalDeviceQueueFamilyProperties) X(GetPhysicalDeviceMemoryProperties) \
    X(GetPhysicalDeviceFormatProperties) X(EnumerateDeviceExtensionProperties) X(CreateDevice) X(DestroyDevice) \
    X(GetDeviceQueue) X(DestroySampler) X(QueueSubmit) \
    X(QueueWaitIdle) X(DeviceWaitIdle) X(AllocateMemory) X(FreeMemory) X(MapMemory) X(UnmapMemory) X(BindBufferMemory) \
    X(BindImageMemory) X(GetBufferMemoryRequirements) X(GetImageMemoryRequirements) X(CreateFence) X(ResetFences) \
    X(WaitForFences) X(CreateSemaphore) X(DestroySemaphore) X(CreateBuffer) X(DestroyBuffer) X(CreateImage) X(DestroyImage) X(CreateImageView) \
    X(DestroyImageView) X(CreateShaderModule) X(DestroyShaderModule) X(CreatePipelineCache) X(GetPipelineCacheData) \
    X(CreateGraphicsPipelines) X(CreatePipelineLayout) X(CreateSampler) X(CreateDescriptorSetLayout) \
    X(CreateDescriptorPool) X(ResetDescriptorPool) X(AllocateDescriptorSets) X(UpdateDescriptorSets) \
    X(CreateFramebuffer) X(DestroyFramebuffer) X(CreateRenderPass) X(CreateCommandPool) X(AllocateCommandBuffers) \
    X(BeginCommandBuffer) X(EndCommandBuffer) X(ResetCommandBuffer) X(CmdBindPipeline) X(CmdSetViewport) \
    X(CmdSetScissor) X(CmdSetDepthBias) X(CmdSetBlendConstants) X(CmdBindDescriptorSets) X(CmdBindIndexBuffer) \
    X(CmdBindVertexBuffers) X(CmdDraw) X(CmdDrawIndexed) X(CmdBlitImage) X(CmdCopyBufferToImage) \
    X(CmdCopyImageToBuffer) X(CmdClearAttachments) X(CmdPipelineBarrier) X(CmdBeginRenderPass) X(CmdEndRenderPass)

typedef struct void_vk_functions {
#define VOID_VK_MEMBER(name) PFN_vk##name name;
    VOID_VK_CORE_FUNCTIONS(VOID_VK_MEMBER)
    VOID_VK_WSI_FUNCTIONS(VOID_VK_MEMBER)
#undef VOID_VK_MEMBER
} void_vk_functions;

extern void_vk_functions void_vkfn;

#define vkCreateInstance void_vkfn.CreateInstance
#define vkDestroyInstance void_vkfn.DestroyInstance
#define vkEnumeratePhysicalDevices void_vkfn.EnumeratePhysicalDevices
#define vkGetPhysicalDeviceProperties void_vkfn.GetPhysicalDeviceProperties
#define vkGetPhysicalDeviceFeatures void_vkfn.GetPhysicalDeviceFeatures
#define vkGetPhysicalDeviceQueueFamilyProperties void_vkfn.GetPhysicalDeviceQueueFamilyProperties
#define vkGetPhysicalDeviceMemoryProperties void_vkfn.GetPhysicalDeviceMemoryProperties
#define vkGetPhysicalDeviceFormatProperties void_vkfn.GetPhysicalDeviceFormatProperties
#define vkEnumerateDeviceExtensionProperties void_vkfn.EnumerateDeviceExtensionProperties
#define vkCreateDevice void_vkfn.CreateDevice
#define vkDestroyDevice void_vkfn.DestroyDevice
#define vkGetDeviceQueue void_vkfn.GetDeviceQueue
#define vkCreateAndroidSurfaceKHR void_vkfn.CreateAndroidSurfaceKHR
#define vkDestroySurfaceKHR void_vkfn.DestroySurfaceKHR
#define vkDestroySampler void_vkfn.DestroySampler
#define vkGetPhysicalDeviceSurfaceSupportKHR void_vkfn.GetPhysicalDeviceSurfaceSupportKHR
#define vkGetPhysicalDeviceSurfaceCapabilitiesKHR void_vkfn.GetPhysicalDeviceSurfaceCapabilitiesKHR
#define vkGetPhysicalDeviceSurfaceFormatsKHR void_vkfn.GetPhysicalDeviceSurfaceFormatsKHR
#define vkCreateSwapchainKHR void_vkfn.CreateSwapchainKHR
#define vkDestroySwapchainKHR void_vkfn.DestroySwapchainKHR
#define vkGetSwapchainImagesKHR void_vkfn.GetSwapchainImagesKHR
#define vkAcquireNextImageKHR void_vkfn.AcquireNextImageKHR
#define vkQueuePresentKHR void_vkfn.QueuePresentKHR
#define vkQueueSubmit void_vkfn.QueueSubmit
#define vkQueueWaitIdle void_vkfn.QueueWaitIdle
#define vkDeviceWaitIdle void_vkfn.DeviceWaitIdle
#define vkAllocateMemory void_vkfn.AllocateMemory
#define vkFreeMemory void_vkfn.FreeMemory
#define vkMapMemory void_vkfn.MapMemory
#define vkUnmapMemory void_vkfn.UnmapMemory
#define vkBindBufferMemory void_vkfn.BindBufferMemory
#define vkBindImageMemory void_vkfn.BindImageMemory
#define vkGetBufferMemoryRequirements void_vkfn.GetBufferMemoryRequirements
#define vkGetImageMemoryRequirements void_vkfn.GetImageMemoryRequirements
#define vkCreateFence void_vkfn.CreateFence
#define vkResetFences void_vkfn.ResetFences
#define vkWaitForFences void_vkfn.WaitForFences
#define vkCreateSemaphore void_vkfn.CreateSemaphore
#define vkDestroySemaphore void_vkfn.DestroySemaphore
#define vkDestroyBuffer void_vkfn.DestroyBuffer
#define vkCreateBuffer void_vkfn.CreateBuffer
#define vkCreateImage void_vkfn.CreateImage
#define vkDestroyImage void_vkfn.DestroyImage
#define vkCreateImageView void_vkfn.CreateImageView
#define vkDestroyImageView void_vkfn.DestroyImageView
#define vkCreateShaderModule void_vkfn.CreateShaderModule
#define vkDestroyShaderModule void_vkfn.DestroyShaderModule
#define vkCreatePipelineCache void_vkfn.CreatePipelineCache
#define vkGetPipelineCacheData void_vkfn.GetPipelineCacheData
#define vkCreateGraphicsPipelines void_vkfn.CreateGraphicsPipelines
#define vkCreatePipelineLayout void_vkfn.CreatePipelineLayout
#define vkCreateSampler void_vkfn.CreateSampler
#define vkCreateDescriptorSetLayout void_vkfn.CreateDescriptorSetLayout
#define vkCreateDescriptorPool void_vkfn.CreateDescriptorPool
#define vkResetDescriptorPool void_vkfn.ResetDescriptorPool
#define vkAllocateDescriptorSets void_vkfn.AllocateDescriptorSets
#define vkUpdateDescriptorSets void_vkfn.UpdateDescriptorSets
#define vkCreateFramebuffer void_vkfn.CreateFramebuffer
#define vkDestroyFramebuffer void_vkfn.DestroyFramebuffer
#define vkCreateRenderPass void_vkfn.CreateRenderPass
#define vkCreateCommandPool void_vkfn.CreateCommandPool
#define vkAllocateCommandBuffers void_vkfn.AllocateCommandBuffers
#define vkBeginCommandBuffer void_vkfn.BeginCommandBuffer
#define vkEndCommandBuffer void_vkfn.EndCommandBuffer
#define vkResetCommandBuffer void_vkfn.ResetCommandBuffer
#define vkCmdBindPipeline void_vkfn.CmdBindPipeline
#define vkCmdSetViewport void_vkfn.CmdSetViewport
#define vkCmdSetScissor void_vkfn.CmdSetScissor
#define vkCmdSetDepthBias void_vkfn.CmdSetDepthBias
#define vkCmdSetBlendConstants void_vkfn.CmdSetBlendConstants
#define vkCmdBindDescriptorSets void_vkfn.CmdBindDescriptorSets
#define vkCmdBindIndexBuffer void_vkfn.CmdBindIndexBuffer
#define vkCmdBindVertexBuffers void_vkfn.CmdBindVertexBuffers
#define vkCmdDraw void_vkfn.CmdDraw
#define vkCmdDrawIndexed void_vkfn.CmdDrawIndexed
#define vkCmdBlitImage void_vkfn.CmdBlitImage
#define vkCmdCopyBufferToImage void_vkfn.CmdCopyBufferToImage
#define vkCmdCopyImageToBuffer void_vkfn.CmdCopyImageToBuffer
#define vkCmdClearAttachments void_vkfn.CmdClearAttachments
#define vkCmdPipelineBarrier void_vkfn.CmdPipelineBarrier
#define vkCmdBeginRenderPass void_vkfn.CmdBeginRenderPass
#define vkCmdEndRenderPass void_vkfn.CmdEndRenderPass

#endif
#endif
