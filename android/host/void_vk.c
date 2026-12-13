/* Native Vulkan present. Failure is reported and is not routed through GLES. */
#include "void_draw.h"
#include "d3d9_vk.h"
#include "void_shaderlib.h"
#include "void_vk.h"
#include "panvk_identity.h"   /* the shared launcher's native folder (tools/build_android.py) */
#include <android/native_window.h>
#include <dlfcn.h>
#include <sys/system_properties.h>
#include <unistd.h>
#define VOID_PRESENT_SHADER
#include "void_ff_spirv.inc"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

extern void *void_android_window(void);
extern void *void_android_window_current(uint32_t *serial, int wait);
extern void void_android_window_ack(uint32_t serial);
extern void void_log(const char *fmt, ...);
extern const char *void_data_dir(void);
/* The renderer failure policy (android_main.c): records the failure for the launcher and ends the game. */
extern void void_renderer_failed(const char *reason, int device_lost);

/* A lost device ends the game with its renderer failure record (no other renderer is tried). */
static VkResult vk_lost(VkResult result, const char *what)
{
    if (result == VK_ERROR_DEVICE_LOST) {
        char reason[96];
        snprintf(reason, sizeof reason, "%s: VK_ERROR_DEVICE_LOST (-4)", what);
        void_renderer_failed(reason, 1);
    }
    return result;
}

void_vk_functions void_vkfn;

/* ---- the driver ----
 * The system's (libvulkan.so, the Android loader) or an app-local Mesa driver
 * through adrenotools, as the launcher chose: Turnip on Adreno, PanVK on Mali,
 * the APK's library or the player's own (PORT_TURNIP_DRIVER, PORT_PANVK_DRIVER:
 * the same variables the launcher's probe loads its driver from). adrenotools
 * loads the driver into a linker namespace of its own, so its version is the
 * driver's: a phone whose system driver offers Vulkan 1.0 still runs Turnip.
 * A driver that cannot start is an error; nothing falls back to another. */
#define VOID_TURNIP_LIBRARY "libvoidturnip.so"
static int driver_kind = VOID_VK_SYSTEM;
static char native_dir[700];
static char driver_line[1100] = "system";
static uint32_t device_api = VK_API_VERSION_1_0;
static void_vk_caps_t caps;
static uint32_t bound_serial;
static int init_failed;
static char init_error[400];

void void_vk_set_driver(int kind, const char *dir)
{
    driver_kind = kind;
    snprintf(native_dir, sizeof native_dir, "%s", dir ? dir : "");
}

int void_vk_driver_kind(void) { return driver_kind; }
const char *void_vk_driver_label(void) { return driver_line; }

static const char *kind_name(int kind)
{
    return kind == VOID_VK_TURNIP ? "Turnip" : kind == VOID_VK_PANVK ? "PanVK" : "system";
}

static const char *custom_driver(int kind)
{
    const char *path = getenv(kind == VOID_VK_PANVK ? "PORT_PANVK_DRIVER" : "PORT_TURNIP_DRIVER");
    return path && path[0] ? path : NULL;
}

static int mesa_name(const char *name)
{
    static const char *const prefixes[] = { "TU_", "FD_", "IR3_", "PAN_", "PANVK_", "MESA_", "VK_" };
    for (size_t i = 0; i < sizeof prefixes / sizeof *prefixes; ++i)
        if (!strncmp(name, prefixes[i], strlen(prefixes[i]))) return 1;
    return 0;
}

/* <profile>/vulkan.env: NAME=VALUE lines for Mesa's variables (diagnostics). */
static void environment_file(const char *path)
{
    FILE *in = fopen(path, "r");
    if (!in) return;
    char line[512];
    while (fgets(line, sizeof line, in)) {
        line[strcspn(line, "\r\n")] = 0;
        char *value = strchr(line, '=');
        if (line[0] == '#' || !value || value == line) continue;
        *value++ = 0;
        if (!mesa_name(line)) continue;
        setenv(line, value, 1);
        void_log("[vk] %s: %s=%s", path, line, value);
    }
    fclose(in);
}

static void driver_environment(int kind)
{
    /* The launcher's "Fixes for known driver problems" (port.json option gpu_workarounds, on by default). */
    const char *fixes = getenv("PORT_OPTION_GPU_WORKAROUNDS");
    int workarounds = !(fixes && (!strcmp(fixes, "0") || !strcmp(fixes, "false")));
    if (kind == VOID_VK_PANVK && !workarounds) void_log("[vk] driver fixes are off: PanVK presents as the driver chooses");
    if (kind == VOID_VK_PANVK && workarounds) {
        /* PanVK showed corrupted frames without linear gralloc buffers on these two (The Sims 2, Frostpunk). */
        char product[PROP_VALUE_MAX] = "";
        __system_property_get("ro.product.device", product);
        if (!strcmp(product, "TB373FU") || !strcmp(product, "begonia")) {
            setenv("MESA_GRALLOC_LINEAR", "1", 0);
            void_log("[vk] %s: PanVK presents through linear gralloc buffers", product);
        }
    }
    const char *dir = void_draw_cache_dir();
    if (dir && dir[0]) {
        char folder[1200];
        snprintf(folder, sizeof folder, "%s/mesa", dir);
        mkdir(folder, 0700);
        setenv("MESA_SHADER_CACHE_DIR", folder, 0);
    }
    char path[1200];
    snprintf(path, sizeof path, "%s/vulkan.env", void_data_dir());
    environment_file(path);
}

typedef void *(*adrenotools_open_fn)(int, int, const char *, const char *, const char *, const char *, const char *, void **);

static PFN_vkGetInstanceProcAddr open_driver(int kind, char *error, size_t error_n)
{
    if (kind == VOID_VK_SYSTEM) {
        void *vulkan = dlopen("libvulkan.so", RTLD_NOW | RTLD_LOCAL);
        PFN_vkGetInstanceProcAddr get = vulkan ? (PFN_vkGetInstanceProcAddr)dlsym(vulkan, "vkGetInstanceProcAddr") : NULL;
        if (!get) snprintf(error, error_n, "libvulkan.so: %s", vulkan ? "no vkGetInstanceProcAddr" : "not loaded");
        snprintf(driver_line, sizeof driver_line, "system");
        return get;
    }
    const char *label = kind_name(kind);
    if (!native_dir[0]) { snprintf(error, error_n, "%s: no native library folder", label); return NULL; }
    const char *custom = custom_driver(kind);
    if (kind == VOID_VK_PANVK) {
        const char *page = port_panvk_page_size_error(custom == NULL);
        if (page) { snprintf(error, error_n, "%s", page); return NULL; }
    }
    char hooks[720], helper_path[760], folder[720], file[256];
    snprintf(hooks, sizeof hooks, "%s/", native_dir);
    snprintf(helper_path, sizeof helper_path, "%s/libadrenotools.so", native_dir);
    if (custom) {
        const char *slash = strrchr(custom, '/');
        if (custom[0] != '/' || !slash || !slash[1]) { snprintf(error, error_n, "%s: %s is no file path", label, custom); return NULL; }
        snprintf(folder, sizeof folder, "%.*s", (int)(slash - custom + 1), custom);
        snprintf(file, sizeof file, "%s", slash + 1);
        if (access(custom, R_OK)) { snprintf(error, error_n, "%s: %s cannot be read", label, custom); return NULL; }
    } else {
        snprintf(folder, sizeof folder, "%s", hooks);
        snprintf(file, sizeof file, "%s", kind == VOID_VK_PANVK ? PORT_PANVK_DRIVER : VOID_TURNIP_LIBRARY);
    }
    driver_environment(kind);
    /* Custom drivers present through the platform loader's Android WSI. */
    dlopen("libvulkan.so", RTLD_NOW | RTLD_GLOBAL);
    void *helper = dlopen(helper_path, RTLD_NOW | RTLD_LOCAL);
    adrenotools_open_fn open = helper ? (adrenotools_open_fn)dlsym(helper, "adrenotools_open_libvulkan") : NULL;
    if (!open) {
        const char *detail = dlerror();
        snprintf(error, error_n, "%s: %s", label, helper ? "adrenotools_open_libvulkan missing" : (detail ? detail : "libadrenotools.so missing"));
        return NULL;
    }
    /* 1 = ADRENOTOOLS_DRIVER_CUSTOM; no temporary folder, no file redirection, no GPU mapping import. */
    void *driver = open(RTLD_NOW | RTLD_LOCAL, 1, NULL, hooks, folder, file, NULL, NULL);
    PFN_vkGetInstanceProcAddr get = driver ? (PFN_vkGetInstanceProcAddr)dlsym(driver, "vkGetInstanceProcAddr") : NULL;
    if (!get) {
        const char *detail = dlerror();
        snprintf(error, error_n, "%s: adrenotools loaded no driver from %s%s (%s)", label, folder, file, detail ? detail : "no library");
        return NULL;
    }
    snprintf(driver_line, sizeof driver_line, "%s %s%s (%s)", label, folder, file, custom ? "the player's" : "the APK's");
    return get;
}

int void_vk_format_sampled(VkFormat f)
{
    extern VkPhysicalDevice void_vk_gpu(void);
    VkPhysicalDevice g = void_vk_gpu();
    if (!g) return 0;
    VkFormatProperties fp;
    vkGetPhysicalDeviceFormatProperties(g, f, &fp);
    const VkFormatFeatureFlags need = VK_FORMAT_FEATURE_SAMPLED_IMAGE_BIT | VK_FORMAT_FEATURE_SAMPLED_IMAGE_FILTER_LINEAR_BIT;
    return (fp.optimalTilingFeatures & need) == need;
}

static VkInstance instance;
static VkPhysicalDevice gpu;
static VkDevice device;
static VkQueue queue;
static VkSurfaceKHR surface;
static VkSwapchainKHR swapchain;
static VkRenderPass pass;
static VkPipelineCache cache;
static VkCommandPool pool;
/* VOID_VK_FRAMES submissions in flight; the names below are the current slot's. */
static VkCommandBuffer cmds[VOID_VK_FRAMES];
static VkSemaphore acquired_of[VOID_VK_FRAMES];
/* One per swapchain image: a present can still hold it after the slot's fence. */
static VkSemaphore *finished_of;
static VkFence fences[VOID_VK_FRAMES];
static uint32_t slot, serial;
#define cmd (cmds[slot])
#define acquired (acquired_of[slot])
#define fence (fences[slot])
static VkImage *images;
static VkImageView *views;
static VkFramebuffer *frames;
static uint32_t image_count, family;
static VkFormat format;
static VkExtent2D extent;
static int ready, cache_written;
static void *bound_window;
static VkDescriptorSetLayout scene_set_layout;
static VkDescriptorPool scene_pool;
static VkDescriptorSet scene_sets[VOID_VK_FRAMES];
#define scene_set (scene_sets[slot])
static VkPipelineLayout scene_layout;
static VkPipeline scene_pipe;
static VkSampler scene_sampler;
static int recording;
static int headless;
static VkDeviceMemory off_memory, read_memory;
static VkBuffer read_buffer;
static void *read_map;
enum { HEADLESS_W = 128, HEADLESS_H = 128 };

static uint32_t memory_type(uint32_t bits, VkMemoryPropertyFlags want);
static int make_headless_target(char *error, size_t error_n);

static int fail(char *error, size_t error_n, const char *why)
{
    if (error && error_n) snprintf(error, error_n, "%s", why);
    return -1;
}

/* Instance functions first (inst NULL: the global ones), then everything from the instance. */
static int load_functions(PFN_vkGetInstanceProcAddr get, VkInstance inst, char *error, size_t error_n)
{
#define VOID_VK_LOAD(name) \
    if (!void_vkfn.name) void_vkfn.name = (PFN_vk##name)get(inst, "vk" #name);
    VOID_VK_CORE_FUNCTIONS(VOID_VK_LOAD)
    if (!headless) {
        VOID_VK_WSI_FUNCTIONS(VOID_VK_LOAD)
    }
#undef VOID_VK_LOAD
    if (!inst) return void_vkfn.CreateInstance ? 0 : fail(error, error_n, "the driver has no vkCreateInstance");
#define VOID_VK_CHECK(name) \
    if (!void_vkfn.name) return fail(error, error_n, "the driver has no vk" #name);
    VOID_VK_CORE_FUNCTIONS(VOID_VK_CHECK)
    if (!headless) {
        VOID_VK_WSI_FUNCTIONS(VOID_VK_CHECK)
    }
#undef VOID_VK_CHECK
    return 0;
}

static int cache_driver(void)
{
    if (cache_written || !cache) return 0;
    size_t bytes = 0;
    if (vkGetPipelineCacheData(device, cache, &bytes, NULL) != VK_SUCCESS || bytes < 16) return 0;
    void *data = malloc(bytes);
    if (!data) return 0;
    int ok = vkGetPipelineCacheData(device, cache, &bytes, data) == VK_SUCCESS;
    if (ok) {
        char path[1200];
        const char *dir = void_draw_cache_dir();
        if (!dir || !dir[0] || void_draw_note_presented("vulkan", extent.width, extent.height) != 0) {
            ok = 0;
        } else {
            snprintf(path, sizeof path, "%s/pipelinecache", dir);
            mkdir(path, 0775);
            snprintf(path, sizeof path, "%s/pipelinecache/driver.vk", dir);
            FILE *f = fopen(path, "wb");
            if (!f) ok = 0;
            else {
                ok = fwrite(data, 1, bytes, f) == bytes;
                fclose(f);
            }
        }
    }
    free(data);
    cache_written = ok;
    return ok ? 0 : -1;
}

static void destroy_swapchain(void)
{
    if (!device) return;
    vkDeviceWaitIdle(device);
    for (uint32_t i = 0; i < image_count; ++i) {
        if (frames) vkDestroyFramebuffer(device, frames[i], NULL);
        if (views) {
            d3d_vk_forget_view((void *)views[i]);
            vkDestroyImageView(device, views[i], NULL);
        }
    }
    if (finished_of)
        for (uint32_t i = 0; i < image_count; ++i)
            if (finished_of[i]) vkDestroySemaphore(device, finished_of[i], NULL);
    free(finished_of);
    finished_of = NULL;
    free(frames); free(views); free(images);
    frames = NULL; views = NULL; images = NULL; image_count = 0;
    if (swapchain) vkDestroySwapchainKHR(device, swapchain, NULL);
    swapchain = VK_NULL_HANDLE;
}

static int make_swapchain(char *error, size_t error_n)
{
    VkSurfaceCapabilitiesKHR caps;
    if (vkGetPhysicalDeviceSurfaceCapabilitiesKHR(gpu, surface, &caps) != VK_SUCCESS)
        return fail(error, error_n, "surface caps");
    uint32_t nfmt = 0;
    vkGetPhysicalDeviceSurfaceFormatsKHR(gpu, surface, &nfmt, NULL);
    if (!nfmt) return fail(error, error_n, "no surface format");
    VkSurfaceFormatKHR *fmts = calloc(nfmt, sizeof *fmts);
    vkGetPhysicalDeviceSurfaceFormatsKHR(gpu, surface, &nfmt, fmts);
    VkColorSpaceKHR space = fmts[0].colorSpace;
    int supported = 0;
    for (uint32_t i = 0; i < nfmt; ++i)
        if (fmts[i].format == format) { space = fmts[i].colorSpace; supported = 1; break; }
    free(fmts);
    if (!supported) return fail(error, error_n, "swapchain format");
    extent = caps.currentExtent;
    if (extent.width == 0xFFFFFFFFu) {
        extent.width = (uint32_t)ANativeWindow_getWidth((ANativeWindow *)bound_window);
        extent.height = (uint32_t)ANativeWindow_getHeight((ANativeWindow *)bound_window);
    }
    if (!extent.width || !extent.height) return fail(error, error_n, "empty surface");
    uint32_t count = caps.minImageCount + 1;
    if (caps.maxImageCount && count > caps.maxImageCount) count = caps.maxImageCount;
    VkCompositeAlphaFlagBitsKHR alpha = VK_COMPOSITE_ALPHA_INHERIT_BIT_KHR;
    if (caps.supportedCompositeAlpha & VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR) alpha = VK_COMPOSITE_ALPHA_OPAQUE_BIT_KHR;
    VkSwapchainCreateInfoKHR info = {0};
    info.sType = VK_STRUCTURE_TYPE_SWAPCHAIN_CREATE_INFO_KHR;
    info.surface = surface;
    info.minImageCount = count;
    info.imageFormat = format;
    info.imageColorSpace = space;
    info.imageExtent = extent;
    info.imageArrayLayers = 1;
    info.imageUsage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT;
    info.imageSharingMode = VK_SHARING_MODE_EXCLUSIVE;
    /* The renderer draws in the window's own orientation; the compositor turns it where the panel differs. */
    info.preTransform = (caps.supportedTransforms & VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR) ?
        VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR : caps.currentTransform;
    info.compositeAlpha = alpha;
    info.presentMode = VK_PRESENT_MODE_FIFO_KHR;
    info.clipped = VK_TRUE;
    if (vkCreateSwapchainKHR(device, &info, NULL, &swapchain) != VK_SUCCESS)
        return fail(error, error_n, "swapchain");
    vkGetSwapchainImagesKHR(device, swapchain, &image_count, NULL);
    images = calloc(image_count, sizeof *images);
    views = calloc(image_count, sizeof *views);
    frames = calloc(image_count, sizeof *frames);
    finished_of = calloc(image_count, sizeof *finished_of);
    if (!images || !views || !frames || !finished_of) return fail(error, error_n, "swapchain arrays");
    VkSemaphoreCreateInfo fin_info = {0};
    fin_info.sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO;
    for (uint32_t i = 0; i < image_count; ++i)
        if (vkCreateSemaphore(device, &fin_info, NULL, &finished_of[i]) != VK_SUCCESS) return fail(error, error_n, "semaphore");
    vkGetSwapchainImagesKHR(device, swapchain, &image_count, images);
    for (uint32_t i = 0; i < image_count; ++i) {
        VkImageViewCreateInfo vi = {0};
        vi.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO;
        vi.image = images[i];
        vi.viewType = VK_IMAGE_VIEW_TYPE_2D;
        vi.format = format;
        vi.subresourceRange.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
        vi.subresourceRange.levelCount = 1;
        vi.subresourceRange.layerCount = 1;
        if (vkCreateImageView(device, &vi, NULL, &views[i]) != VK_SUCCESS) return fail(error, error_n, "image view");
        VkFramebufferCreateInfo fi = {0};
        fi.sType = VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO;
        fi.renderPass = pass;
        fi.attachmentCount = 1;
        fi.pAttachments = &views[i];
        fi.width = extent.width;
        fi.height = extent.height;
        fi.layers = 1;
        if (vkCreateFramebuffer(device, &fi, NULL, &frames[i]) != VK_SUCCESS) return fail(error, error_n, "framebuffer");
    }
    return 0;
}

/* What an app-local driver must be: Mesa Turnip on a Qualcomm GPU, Mesa PanVK
 * on an ARM GPU (the library itself mapped in this process), so that a stand-in
 * (the system driver behind a failed load) is an error and not a silent swap.
 * The player's own Turnip package may be another Adreno driver. */
static const char *driver_mismatch(const VkPhysicalDeviceProperties *props)
{
    if (driver_kind == VOID_VK_TURNIP) {
        if (props->vendorID != 0x5143) return "not a Qualcomm GPU";
        if (!custom_driver(VOID_VK_TURNIP) && !strstr(props->deviceName, "Turnip")) return "the device is not Mesa Turnip";
    } else if (driver_kind == VOID_VK_PANVK) {
        if (props->vendorID != 0x13b5) return "not an ARM GPU";
        const char *custom = custom_driver(VOID_VK_PANVK);
        char path[1100];
        if (custom) snprintf(path, sizeof path, "%s", custom);
        else snprintf(path, sizeof path, "%s/%s", native_dir, PORT_PANVK_DRIVER);
        if (!port_panvk_mapped(path)) return "the PanVK library is not the one in use";
    }
    return NULL;
}

static int has_extension(const VkExtensionProperties *list, uint32_t n, const char *name)
{
    for (uint32_t i = 0; i < n; ++i) if (!strcmp(list[i].extensionName, name)) return 1;
    return 0;
}

static int make_surface(char *error, size_t error_n)
{
    VkAndroidSurfaceCreateInfoKHR si = {0};
    si.sType = VK_STRUCTURE_TYPE_ANDROID_SURFACE_CREATE_INFO_KHR;
    si.window = (ANativeWindow *)bound_window;
    if (vkCreateAndroidSurfaceKHR(instance, &si, NULL, &surface) != VK_SUCCESS) return fail(error, error_n, "android surface");
    return 0;
}

static VKAPI_ATTR VkBool32 VKAPI_CALL validation_message(VkDebugUtilsMessageSeverityFlagBitsEXT severity,
    VkDebugUtilsMessageTypeFlagsEXT types, const VkDebugUtilsMessengerCallbackDataEXT *data, void *unused)
{
    (void)severity; (void)types; (void)unused;
    void_log("[vk validation] %s: %s", data->pMessageIdName ? data->pMessageIdName : "message", data->pMessage);
    return VK_FALSE;
}

static int want_validation_messages(PFN_vkGetInstanceProcAddr get)
{
    char setting[PROP_VALUE_MAX];
    if (driver_kind != VOID_VK_SYSTEM || __system_property_get("debug.void.vk_validation", setting) != 1 || setting[0] != '1')
        return 0;
    PFN_vkEnumerateInstanceExtensionProperties enumerate =
        (PFN_vkEnumerateInstanceExtensionProperties)get(VK_NULL_HANDLE, "vkEnumerateInstanceExtensionProperties");
    uint32_t count = 0;
    if (!enumerate || enumerate(NULL, &count, NULL) != VK_SUCCESS || !count) return 0;
    VkExtensionProperties *extensions = calloc(count, sizeof *extensions);
    if (!extensions) return 0;
    int supported = enumerate(NULL, &count, extensions) == VK_SUCCESS &&
        has_extension(extensions, count, VK_EXT_DEBUG_UTILS_EXTENSION_NAME);
    free(extensions);
    return supported;
}

static int init_once(char *error, size_t error_n)
{
    bound_window = void_android_window_current(&bound_serial, 1);
    /* A window presents through the Android swapchain. Without one, draws
     * still record into an offscreen image so the same d3d_vk_draw runs. */
    headless = !bound_window;
    char why[1400];
    why[0] = 0;
    PFN_vkGetInstanceProcAddr get = open_driver(driver_kind, why, sizeof why);
    if (!get) return fail(error, error_n, why);
    memset(&void_vkfn, 0, sizeof void_vkfn);
    if (load_functions(get, VK_NULL_HANDLE, error, error_n) != 0) return -1;
    /* Vulkan 1.0 has no vkEnumerateInstanceVersion and must refuse a higher
     * apiVersion; the renderer itself uses nothing beyond 1.0. */
    uint32_t loader_api = VK_API_VERSION_1_0;
    PFN_vkEnumerateInstanceVersion version = (PFN_vkEnumerateInstanceVersion)get(VK_NULL_HANDLE, "vkEnumerateInstanceVersion");
    if (version) version(&loader_api);
    const char *ext[3] = {VK_KHR_SURFACE_EXTENSION_NAME, VK_KHR_ANDROID_SURFACE_EXTENSION_NAME};
    uint32_t extension_count = headless ? 0u : 2u;
    int validation = want_validation_messages(get);
    VkDebugUtilsMessengerCreateInfoEXT debug = {0};
    if (validation) {
        ext[extension_count++] = VK_EXT_DEBUG_UTILS_EXTENSION_NAME;
        debug.sType = VK_STRUCTURE_TYPE_DEBUG_UTILS_MESSENGER_CREATE_INFO_EXT;
        debug.messageSeverity = VK_DEBUG_UTILS_MESSAGE_SEVERITY_WARNING_BIT_EXT | VK_DEBUG_UTILS_MESSAGE_SEVERITY_ERROR_BIT_EXT;
        debug.messageType = VK_DEBUG_UTILS_MESSAGE_TYPE_GENERAL_BIT_EXT | VK_DEBUG_UTILS_MESSAGE_TYPE_VALIDATION_BIT_EXT |
            VK_DEBUG_UTILS_MESSAGE_TYPE_PERFORMANCE_BIT_EXT;
        debug.pfnUserCallback = validation_message;
    }
    VkApplicationInfo app = {0};
    app.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
    app.pApplicationName = "void";
    app.apiVersion = loader_api >= VK_API_VERSION_1_1 ? VK_API_VERSION_1_1 : VK_API_VERSION_1_0;
    VkInstanceCreateInfo ii = {0};
    ii.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
    ii.pApplicationInfo = &app;
    ii.enabledExtensionCount = extension_count;
    ii.ppEnabledExtensionNames = ext;
    ii.pNext = validation ? &debug : NULL;
    VkResult made = vkCreateInstance(&ii, NULL, &instance);
    if (made != VK_SUCCESS) {
        snprintf(why, sizeof why, "instance (%d) on %s", (int)made, driver_line);
        return fail(error, error_n, why);
    }
    if (validation) {
        PFN_vkCreateDebugUtilsMessengerEXT create_debug =
            (PFN_vkCreateDebugUtilsMessengerEXT)get(instance, "vkCreateDebugUtilsMessengerEXT");
        VkDebugUtilsMessengerEXT messenger;
        if (create_debug && create_debug(instance, &debug, NULL, &messenger) == VK_SUCCESS)
            void_log("[vk] validation message callback enabled");
    }
    if (load_functions(get, instance, error, error_n) != 0) return -1;
    if (!headless && make_surface(error, error_n) != 0) return -1;
    uint32_t ngpu = 0;
    vkEnumeratePhysicalDevices(instance, &ngpu, NULL);
    if (!ngpu) return fail(error, error_n, "no gpu");
    VkPhysicalDevice *gpus = calloc(ngpu, sizeof *gpus);
    vkEnumeratePhysicalDevices(instance, &ngpu, gpus);
    gpu = gpus[0];
    free(gpus);
    VkPhysicalDeviceProperties props;
    vkGetPhysicalDeviceProperties(gpu, &props);
    device_api = props.apiVersion < app.apiVersion ? props.apiVersion : app.apiVersion;
    void_log("[vk] driver %s: %s, Vulkan %u.%u.%u (instance %u.%u), vendor %04X, driver version %08X",
        driver_line, props.deviceName, VK_VERSION_MAJOR(props.apiVersion), VK_VERSION_MINOR(props.apiVersion),
        VK_VERSION_PATCH(props.apiVersion), VK_VERSION_MAJOR(loader_api), VK_VERSION_MINOR(loader_api),
        props.vendorID, props.driverVersion);
    const char *mismatch = driver_mismatch(&props);
    if (mismatch) {
        snprintf(why, sizeof why, "%s: %s (%s)", kind_name(driver_kind), mismatch, props.deviceName);
        return fail(error, error_n, why);
    }
    uint32_t nfam = 0;
    vkGetPhysicalDeviceQueueFamilyProperties(gpu, &nfam, NULL);
    VkQueueFamilyProperties *fam = calloc(nfam, sizeof *fam);
    vkGetPhysicalDeviceQueueFamilyProperties(gpu, &nfam, fam);
    family = 0xFFFFFFFFu;
    for (uint32_t i = 0; i < nfam; ++i) {
        VkBool32 present = headless ? VK_TRUE : VK_FALSE;
        if (!headless) vkGetPhysicalDeviceSurfaceSupportKHR(gpu, i, surface, &present);
        if ((fam[i].queueFlags & VK_QUEUE_GRAPHICS_BIT) && present) { family = i; break; }
    }
    free(fam);
    if (family == 0xFFFFFFFFu) return fail(error, error_n, "no graphics queue");
    float pri = 1.0f;
    VkDeviceQueueCreateInfo qi = {0};
    qi.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO;
    qi.queueFamilyIndex = family;
    qi.queueCount = 1;
    qi.pQueuePriorities = &pri;
    uint32_t next = 0;
    vkEnumerateDeviceExtensionProperties(gpu, NULL, &next, NULL);
    VkExtensionProperties *exts = calloc(next ? next : 1, sizeof *exts);
    if (next) vkEnumerateDeviceExtensionProperties(gpu, NULL, &next, exts);
    int swap_ext = has_extension(exts, next, VK_KHR_SWAPCHAIN_EXTENSION_NAME);
    free(exts);
    if (!headless && !swap_ext) return fail(error, error_n, "the driver has no VK_KHR_swapchain");
    /* Only what the driver has: anisotropy and its block-texture families.
     * A sampled block format is used by its own format properties either way. */
    VkPhysicalDeviceFeatures have, want;
    vkGetPhysicalDeviceFeatures(gpu, &have);
    memset(&want, 0, sizeof want);
    want.robustBufferAccess = have.robustBufferAccess;
    want.independentBlend = have.independentBlend;
    want.samplerAnisotropy = have.samplerAnisotropy;
    want.textureCompressionBC = have.textureCompressionBC;
    want.textureCompressionETC2 = have.textureCompressionETC2;
    want.textureCompressionASTC_LDR = have.textureCompressionASTC_LDR;
    const char *devext[] = {VK_KHR_SWAPCHAIN_EXTENSION_NAME};
    VkDeviceCreateInfo di = {0};
    di.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO;
    di.queueCreateInfoCount = 1;
    di.pQueueCreateInfos = &qi;
    di.enabledExtensionCount = headless ? 0 : 1;
    di.ppEnabledExtensionNames = headless ? NULL : devext;
    di.pEnabledFeatures = &want;
    made = vkCreateDevice(gpu, &di, NULL, &device);
    if (made != VK_SUCCESS) {
        snprintf(why, sizeof why, "device (%d) on %s", (int)made, props.deviceName);
        return fail(error, error_n, why);
    }
    memset(&caps, 0, sizeof caps);
    caps.api = props.apiVersion;
    caps.independent_blend = want.independentBlend;
    snprintf(caps.device, sizeof caps.device, "%s", props.deviceName);
    caps.max_anisotropy = want.samplerAnisotropy ? props.limits.maxSamplerAnisotropy : 1.0f;
    caps.bc = void_vk_format_sampled(VK_FORMAT_BC1_RGBA_UNORM_BLOCK) && void_vk_format_sampled(VK_FORMAT_BC2_UNORM_BLOCK) &&
        void_vk_format_sampled(VK_FORMAT_BC3_UNORM_BLOCK);
    caps.etc2 = void_vk_format_sampled(VK_FORMAT_ETC2_R8G8B8_UNORM_BLOCK) && void_vk_format_sampled(VK_FORMAT_ETC2_R8G8B8A8_UNORM_BLOCK);
    caps.astc = void_vk_format_sampled(VK_FORMAT_ASTC_4x4_UNORM_BLOCK);
    const char *no_bc = getenv("VOID_NO_S3TC");
    if (no_bc && *no_bc == '1') caps.bc = 0;
    void_log("[vk] block textures: DXT (BC1-3) %s, ETC2 %s, ASTC 4x4 %s, anisotropy %g, SPIR-V %s",
        caps.bc ? "sampled as they are" : "no", caps.etc2 ? "yes" : "no", caps.astc ? "yes" : "no",
        caps.max_anisotropy, device_api >= VK_API_VERSION_1_1 ? "1.3 as packed" : "1.0 header for this Vulkan 1.0 driver");
    vkGetDeviceQueue(device, family, 0, &queue);
    VkAttachmentDescription att = {0};
    att.format = VK_FORMAT_UNDEFINED; /* replaced after the format is known; pass is built after swapchain format */
    (void)att;
    /* Format is chosen with the swapchain. Build the pass after the first format query. */
    if (headless) {
        format = VK_FORMAT_R8G8B8A8_UNORM;
    } else {
        VkSurfaceCapabilitiesKHR caps;
        vkGetPhysicalDeviceSurfaceCapabilitiesKHR(gpu, surface, &caps);
        uint32_t nfmt = 0;
        vkGetPhysicalDeviceSurfaceFormatsKHR(gpu, surface, &nfmt, NULL);
        VkSurfaceFormatKHR *fmts = calloc(nfmt ? nfmt : 1, sizeof *fmts);
        if (nfmt) vkGetPhysicalDeviceSurfaceFormatsKHR(gpu, surface, &nfmt, fmts);
        format = nfmt ? fmts[0].format : VK_FORMAT_R8G8B8A8_UNORM;
        for (uint32_t i = 0; i < nfmt; ++i)
            if (fmts[i].format == VK_FORMAT_R8G8B8A8_UNORM || fmts[i].format == VK_FORMAT_B8G8R8A8_UNORM) { format = fmts[i].format; break; }
        free(fmts);
        (void)caps;
    }
    att.format = format;
    att.samples = VK_SAMPLE_COUNT_1_BIT;
    att.loadOp = VK_ATTACHMENT_LOAD_OP_CLEAR;
    att.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
    att.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    att.finalLayout = headless ? VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL : VK_IMAGE_LAYOUT_PRESENT_SRC_KHR;
    VkAttachmentReference ref = {0, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL};
    VkSubpassDescription sub = {0};
    sub.pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS;
    sub.colorAttachmentCount = 1;
    sub.pColorAttachments = &ref;
    VkRenderPassCreateInfo rpi = {0};
    rpi.sType = VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO;
    rpi.attachmentCount = 1;
    rpi.pAttachments = &att;
    rpi.subpassCount = 1;
    rpi.pSubpasses = &sub;
    VkSubpassDependency readback = {0};
    if (headless) {
        readback.srcSubpass = 0;
        readback.dstSubpass = VK_SUBPASS_EXTERNAL;
        readback.srcStageMask = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT;
        readback.dstStageMask = VK_PIPELINE_STAGE_TRANSFER_BIT;
        readback.srcAccessMask = VK_ACCESS_COLOR_ATTACHMENT_WRITE_BIT;
        readback.dstAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
        rpi.dependencyCount = 1;
        rpi.pDependencies = &readback;
    }
    if (vkCreateRenderPass(device, &rpi, NULL, &pass) != VK_SUCCESS) return fail(error, error_n, "render pass");
    VkPipelineCacheCreateInfo pci = {0};
    pci.sType = VK_STRUCTURE_TYPE_PIPELINE_CACHE_CREATE_INFO;
    if (vkCreatePipelineCache(device, &pci, NULL, &cache) != VK_SUCCESS) return fail(error, error_n, "pipeline cache");
    VkShaderModule vs = VK_NULL_HANDLE, fs = VK_NULL_HANDLE;
    if (void_vk_shader_module(void_present_vs_spv, sizeof void_present_vs_spv / sizeof(uint32_t), &vs) != VK_SUCCESS)
        return fail(error, error_n, "present vertex SPIR-V");
    if (void_vk_shader_module(void_present_ps_spv, sizeof void_present_ps_spv / sizeof(uint32_t), &fs) != VK_SUCCESS)
        return fail(error, error_n, "present fragment SPIR-V");
    VkPipelineShaderStageCreateInfo stages[2] = {0};
    stages[0].sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    stages[0].stage = VK_SHADER_STAGE_VERTEX_BIT;
    stages[0].module = vs;
    stages[0].pName = "main";
    stages[1].sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
    stages[1].stage = VK_SHADER_STAGE_FRAGMENT_BIT;
    stages[1].module = fs;
    stages[1].pName = "main";
    VkPipelineVertexInputStateCreateInfo vin = {0};
    vin.sType = VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO;
    VkPipelineInputAssemblyStateCreateInfo ia = {0};
    ia.sType = VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO;
    ia.topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;
    VkViewport vp = {0};
    VkRect2D sc = {0};
    VkPipelineViewportStateCreateInfo vps = {0};
    vps.sType = VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO;
    vps.viewportCount = 1;
    vps.pViewports = &vp;
    vps.scissorCount = 1;
    vps.pScissors = &sc;
    VkPipelineRasterizationStateCreateInfo rs = {0};
    rs.sType = VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO;
    rs.polygonMode = VK_POLYGON_MODE_FILL;
    rs.cullMode = VK_CULL_MODE_NONE;
    rs.frontFace = VK_FRONT_FACE_COUNTER_CLOCKWISE;
    rs.lineWidth = 1.0f;
    VkPipelineMultisampleStateCreateInfo ms = {0};
    ms.sType = VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO;
    ms.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;
    VkPipelineColorBlendAttachmentState blend = {0};
    blend.colorWriteMask = 0xF;
    VkPipelineColorBlendStateCreateInfo cb = {0};
    cb.sType = VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO;
    cb.attachmentCount = 1;
    cb.pAttachments = &blend;
    VkDynamicState dyn_states[] = {VK_DYNAMIC_STATE_VIEWPORT, VK_DYNAMIC_STATE_SCISSOR};
    VkPipelineDynamicStateCreateInfo dyn = {0};
    dyn.sType = VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO;
    dyn.dynamicStateCount = 2;
    dyn.pDynamicStates = dyn_states;
    VkGraphicsPipelineCreateInfo pi = {0};
    pi.sType = VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO;
    pi.stageCount = 2;
    pi.pStages = stages;
    pi.pVertexInputState = &vin;
    pi.pInputAssemblyState = &ia;
    pi.pViewportState = &vps;
    pi.pRasterizationState = &rs;
    pi.pMultisampleState = &ms;
    pi.pColorBlendState = &cb;
    pi.pDynamicState = &dyn;
    pi.renderPass = pass;
    VkDescriptorSetLayoutBinding binding = {0};
    binding.binding = 0;
    binding.descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
    binding.descriptorCount = 1;
    binding.stageFlags = VK_SHADER_STAGE_FRAGMENT_BIT;
    VkDescriptorSetLayoutCreateInfo dli = {0};
    dli.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO;
    dli.bindingCount = 1;
    dli.pBindings = &binding;
    if (vkCreateDescriptorSetLayout(device, &dli, NULL, &scene_set_layout) != VK_SUCCESS)
        return fail(error, error_n, "scene set layout");
    VkPipelineLayoutCreateInfo sli = {0};
    sli.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO;
    sli.setLayoutCount = 1;
    sli.pSetLayouts = &scene_set_layout;
    if (vkCreatePipelineLayout(device, &sli, NULL, &scene_layout) != VK_SUCCESS)
        return fail(error, error_n, "scene layout");
    pi.layout = scene_layout;
    if (vkCreateGraphicsPipelines(device, cache, 1, &pi, NULL, &scene_pipe) != VK_SUCCESS)
        return fail(error, error_n, "scene pipeline");
    vkDestroyShaderModule(device, vs, NULL);
    vkDestroyShaderModule(device, fs, NULL);
    VkDescriptorPoolSize pool_size = {0};
    pool_size.type = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
    pool_size.descriptorCount = VOID_VK_FRAMES;
    VkDescriptorPoolCreateInfo dpi = {0};
    dpi.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO;
    dpi.maxSets = VOID_VK_FRAMES;
    dpi.poolSizeCount = 1;
    dpi.pPoolSizes = &pool_size;
    if (vkCreateDescriptorPool(device, &dpi, NULL, &scene_pool) != VK_SUCCESS)
        return fail(error, error_n, "scene pool");
    VkDescriptorSetAllocateInfo dai = {0};
    dai.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO;
    dai.descriptorPool = scene_pool;
    VkDescriptorSetLayout scene_layouts[VOID_VK_FRAMES];
    for (int i = 0; i < VOID_VK_FRAMES; ++i) scene_layouts[i] = scene_set_layout;
    dai.descriptorSetCount = VOID_VK_FRAMES;
    dai.pSetLayouts = scene_layouts;
    if (vkAllocateDescriptorSets(device, &dai, scene_sets) != VK_SUCCESS)
        return fail(error, error_n, "scene set");
    VkSamplerCreateInfo sampler_info = {0};
    sampler_info.sType = VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO;
    sampler_info.magFilter = VK_FILTER_LINEAR;
    sampler_info.minFilter = VK_FILTER_LINEAR;
    sampler_info.addressModeU = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
    sampler_info.addressModeV = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
    sampler_info.addressModeW = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
    if (vkCreateSampler(device, &sampler_info, NULL, &scene_sampler) != VK_SUCCESS)
        return fail(error, error_n, "scene sampler");
    VkCommandPoolCreateInfo cpi = {0};
    cpi.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO;
    cpi.queueFamilyIndex = family;
    cpi.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
    if (vkCreateCommandPool(device, &cpi, NULL, &pool) != VK_SUCCESS) return fail(error, error_n, "command pool");
    VkCommandBufferAllocateInfo ai = {0};
    ai.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;
    ai.commandPool = pool;
    ai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
    ai.commandBufferCount = VOID_VK_FRAMES;
    if (vkAllocateCommandBuffers(device, &ai, cmds) != VK_SUCCESS) return fail(error, error_n, "command buffer");
    VkSemaphoreCreateInfo semi = {0};
    semi.sType = VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO;
    for (int i = 0; i < VOID_VK_FRAMES; ++i) {
        vkCreateSemaphore(device, &semi, NULL, &acquired_of[i]);
    }
    VkFenceCreateInfo fci = {0};
    fci.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO;
    fci.flags = VK_FENCE_CREATE_SIGNALED_BIT;
    for (int i = 0; i < VOID_VK_FRAMES; ++i) vkCreateFence(device, &fci, NULL, &fences[i]);
    if (headless) {
        if (make_headless_target(error, error_n) != 0) return -1;
    } else if (make_swapchain(error, error_n) != 0) return -1;
    cache_driver();
    ready = 1;
    return 0;
}

/* One attempt: a driver that failed stays failed, and says why each time. */
static int init(char *error, size_t error_n)
{
    if (ready) return 0;
    if (init_failed) return fail(error, error_n, init_error);
    char why[400];
    why[0] = 0;
    if (init_once(why, sizeof why) == 0) return 0;
    init_failed = 1;
    snprintf(init_error, sizeof init_error, "%s", why[0] ? why : "vulkan init");
    void_log("[vk] the %s driver did not start: %s", kind_name(driver_kind), init_error);
    /* The renderer failure policy: no other driver or renderer is tried; the launcher offers the next one. */
    if (!headless) void_renderer_failed(init_error, 0);
    return fail(error, error_n, init_error);
}

const void_vk_caps_t *void_vk_caps(void)
{
    char err[400];
    if (init(err, sizeof err) != 0) return NULL;
    return &caps;
}

/* glslc wrote the library's modules for Vulkan 1.1 (SPIR-V 1.3). The vertex
 * and fragment stages currently use no instruction newer than SPIR-V 1.0,
 * so a Vulkan 1.0 driver
 * gets the same words under a 1.0 header. */
VkResult void_vk_shader_module(const uint32_t *code, uint32_t words, VkShaderModule *out)
{
    VkShaderModuleCreateInfo sm = {0};
    sm.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO;
    sm.codeSize = (size_t)words * 4u;
    sm.pCode = code;
    if (device_api >= VK_API_VERSION_1_1 || words < 5 || code[1] <= 0x00010000u)
        return vkCreateShaderModule(device, &sm, NULL, out);
    uint32_t *copy = (uint32_t *)malloc((size_t)words * 4u);
    if (!copy) return VK_ERROR_OUT_OF_HOST_MEMORY;
    memcpy(copy, code, (size_t)words * 4u);
    copy[1] = 0x00010000u;
    sm.pCode = copy;
    VkResult r = vkCreateShaderModule(device, &sm, NULL, out);
    free(copy);
    return r;
}

static uint32_t memory_type(uint32_t bits, VkMemoryPropertyFlags want)
{
    VkPhysicalDeviceMemoryProperties props;
    vkGetPhysicalDeviceMemoryProperties(gpu, &props);
    for (uint32_t i = 0; i < props.memoryTypeCount; ++i)
        if ((bits & (1u << i)) && (props.memoryTypes[i].propertyFlags & want) == want)
            return i;
    return 0xFFFFFFFFu;
}

static int make_headless_target(char *error, size_t error_n)
{
    VkImageCreateInfo ii = {0};
    ii.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO;
    ii.imageType = VK_IMAGE_TYPE_2D;
    ii.format = format;
    ii.extent.width = HEADLESS_W;
    ii.extent.height = HEADLESS_H;
    ii.extent.depth = 1;
    ii.mipLevels = 1;
    ii.arrayLayers = 1;
    ii.samples = VK_SAMPLE_COUNT_1_BIT;
    ii.tiling = VK_IMAGE_TILING_OPTIMAL;
    ii.usage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
    ii.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
    VkImage image = VK_NULL_HANDLE;
    if (vkCreateImage(device, &ii, NULL, &image) != VK_SUCCESS) return fail(error, error_n, "offscreen image");
    VkMemoryRequirements req;
    vkGetImageMemoryRequirements(device, image, &req);
    uint32_t mt = memory_type(req.memoryTypeBits, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT);
    if (mt == 0xFFFFFFFFu) mt = memory_type(req.memoryTypeBits, 0);
    if (mt == 0xFFFFFFFFu) return fail(error, error_n, "offscreen memory");
    VkMemoryAllocateInfo mai = {0};
    mai.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
    mai.allocationSize = req.size;
    mai.memoryTypeIndex = mt;
    if (vkAllocateMemory(device, &mai, NULL, &off_memory) != VK_SUCCESS) return fail(error, error_n, "offscreen alloc");
    if (vkBindImageMemory(device, image, off_memory, 0) != VK_SUCCESS) return fail(error, error_n, "offscreen bind");
    VkImageViewCreateInfo vi = {0};
    vi.sType = VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO;
    vi.image = image;
    vi.viewType = VK_IMAGE_VIEW_TYPE_2D;
    vi.format = format;
    vi.subresourceRange.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
    vi.subresourceRange.levelCount = 1;
    vi.subresourceRange.layerCount = 1;
    VkImageView view = VK_NULL_HANDLE;
    if (vkCreateImageView(device, &vi, NULL, &view) != VK_SUCCESS) return fail(error, error_n, "offscreen view");
    VkFramebufferCreateInfo fi = {0};
    fi.sType = VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO;
    fi.renderPass = pass;
    fi.attachmentCount = 1;
    fi.pAttachments = &view;
    fi.width = HEADLESS_W;
    fi.height = HEADLESS_H;
    fi.layers = 1;
    VkFramebuffer fb = VK_NULL_HANDLE;
    if (vkCreateFramebuffer(device, &fi, NULL, &fb) != VK_SUCCESS) return fail(error, error_n, "offscreen framebuffer");
    images = calloc(1, sizeof *images);
    views = calloc(1, sizeof *views);
    frames = calloc(1, sizeof *frames);
    if (!images || !views || !frames) return fail(error, error_n, "offscreen tables");
    images[0] = image;
    views[0] = view;
    frames[0] = fb;
    image_count = 1;
    extent.width = HEADLESS_W;
    extent.height = HEADLESS_H;
    VkBufferCreateInfo bi = {0};
    bi.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO;
    bi.size = (VkDeviceSize)HEADLESS_W * HEADLESS_H * 4u;
    bi.usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT;
    if (vkCreateBuffer(device, &bi, NULL, &read_buffer) != VK_SUCCESS) return fail(error, error_n, "read buffer");
    vkGetBufferMemoryRequirements(device, read_buffer, &req);
    mt = memory_type(req.memoryTypeBits, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
    if (mt == 0xFFFFFFFFu) mt = memory_type(req.memoryTypeBits, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT);
    if (mt == 0xFFFFFFFFu) return fail(error, error_n, "read memory");
    mai.allocationSize = req.size;
    mai.memoryTypeIndex = mt;
    if (vkAllocateMemory(device, &mai, NULL, &read_memory) != VK_SUCCESS) return fail(error, error_n, "read alloc");
    if (vkBindBufferMemory(device, read_buffer, read_memory, 0) != VK_SUCCESS) return fail(error, error_n, "read bind");
    if (vkMapMemory(device, read_memory, 0, bi.size, 0, &read_map) != VK_SUCCESS) return fail(error, error_n, "read map");
    return 0;
}

int void_vk_is_headless(void) { return headless; }

static void copy_for_read(VkCommandBuffer command)
{
    if (!images || !read_buffer) return;
    VkBufferImageCopy region = {0};
    region.imageSubresource.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
    region.imageSubresource.layerCount = 1;
    region.imageExtent.width = extent.width;
    region.imageExtent.height = extent.height;
    region.imageExtent.depth = 1;
    vkCmdCopyImageToBuffer(command, images[0], VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, read_buffer, 1, &region);
}

int void_vk_read_rgba(uint8_t *dst, uint32_t *width, uint32_t *height)
{
    if (!headless || !read_map || !dst) return -1;
    uint32_t w = extent.width, h = extent.height;
    memcpy(dst, read_map, (size_t)w * h * 4u);
    if (width) *width = w;
    if (height) *height = h;
    return 0;
}

int void_vk_boot(char *error, size_t error_n)
{
    return init(error, error_n);
}

VkDevice void_vk_device(void) { return device; }
VkPhysicalDevice void_vk_gpu(void) { return gpu; }
VkQueue void_vk_queue(void) { return queue; }
uint32_t void_vk_family(void) { return family; }
VkPipelineCache void_vk_pipeline_cache(void) { return cache; }
VkCommandBuffer void_vk_cmd(void) { return cmd; }
int void_vk_recording(void) { return recording; }
uint32_t void_vk_slot(void) { return slot; }
uint32_t void_vk_serial(void) { return serial; }
void void_vk_extent(uint32_t *width, uint32_t *height)
{
    if (width) *width = extent.width;
    if (height) *height = extent.height;
}

uint32_t void_vk_memory_type(uint32_t bits, VkMemoryPropertyFlags want)
{
    return memory_type(bits, want);
}

static void update_scene(VkImageView view)
{
    if (!scene_set || !view || !scene_sampler) return;
    VkDescriptorImageInfo image = {0};
    image.sampler = scene_sampler;
    image.imageView = view;
    image.imageLayout = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
    VkWriteDescriptorSet write = {0};
    write.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
    write.dstSet = scene_set;
    write.dstBinding = 0;
    write.descriptorCount = 1;
    write.descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
    write.pImageInfo = &image;
    vkUpdateDescriptorSets(device, 1, &write, 0, NULL);
}

int void_vk_record_scene(uint32_t index, VkImageView view, uint32_t scene_w, uint32_t scene_h)
{
    VkFramebuffer fb = (frames && index < image_count) ? frames[index] : VK_NULL_HANDLE;
    if (!fb || !extent.width || !extent.height) return 0;
    VkRect2D rect = { {0, 0}, extent };
    VkClearValue clear = { .color.float32 = {0.f, 0.f, 0.f, 1.f} };
    VkRenderPassBeginInfo rp = {0};
    rp.sType = VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO;
    rp.renderPass = pass;
    rp.framebuffer = fb;
    rp.renderArea = rect;
    rp.clearValueCount = 1;
    rp.pClearValues = &clear;
    if (view) update_scene(view);
    vkCmdBeginRenderPass(cmd, &rp, VK_SUBPASS_CONTENTS_INLINE);
    if (view && scene_w && scene_h) {
        float x = (float)extent.width / scene_w, y = (float)extent.height / scene_h;
        float scale = x < y ? x : y;
        float w = scene_w * scale, h = scene_h * scale;
        VkViewport vp = { (extent.width - w) * 0.5f, (extent.height - h) * 0.5f, w, h, 0.f, 1.f };
        vkCmdSetViewport(cmd, 0, 1, &vp);
        vkCmdSetScissor(cmd, 0, 1, &rect);
        vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, scene_pipe);
        vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, scene_layout, 0, 1, &scene_set, 0, NULL);
        vkCmdDraw(cmd, 3, 1, 0, 0);
    }
    vkCmdEndRenderPass(cmd);
    if (headless) copy_for_read(cmd);
    return 1;
}

/* Drop a command buffer that never acquired an image. Submit it so the
 * layout transitions it recorded actually happen, and so the fence the next
 * frame waits on is signalled. */
static void flush_recording(void)
{
    if (!recording) return;
    vkResetFences(device, 1, &fence);
    int ended = vkEndCommandBuffer(cmd) == VK_SUCCESS;
    recording = 0;
    VkSubmitInfo submit = {0};
    submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
    submit.commandBufferCount = 1;
    submit.pCommandBuffers = &cmd;
    if (!ended || vk_lost(vkQueueSubmit(queue, 1, &submit, fence), "vkQueueSubmit") != VK_SUCCESS) {
        vkResetCommandBuffer(cmd, 0);
        VkCommandBufferBeginInfo bi = {0};
        bi.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
        if (vkBeginCommandBuffer(cmd, &bi) == VK_SUCCESS && vkEndCommandBuffer(cmd) == VK_SUCCESS)
            vkQueueSubmit(queue, 1, &submit, fence);
    }
}

void void_vk_flush(void)
{
    if (!recording) return;
    flush_recording();
    vk_lost(vkWaitForFences(device, 1, &fence, VK_TRUE, UINT64_MAX), "vkWaitForFences");
}

int void_vk_frame_begin(char *error, size_t error_n)
{
    if (recording) return 0;
    if (init(error, error_n) != 0) return -1;
    /* The fence covers its submission and everything submitted before it on
     * this queue: the other slot's frame may still run on the GPU. */
    slot = (slot + 1) % VOID_VK_FRAMES;
    ++serial;
    vk_lost(vkWaitForFences(device, 1, &fence, VK_TRUE, UINT64_MAX), "vkWaitForFences");
    d3d_vk_frame_reset();
    vkResetCommandBuffer(cmd, 0);
    VkCommandBufferBeginInfo bi = {0};
    bi.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
    bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
    if (vkBeginCommandBuffer(cmd, &bi) != VK_SUCCESS) return fail(error, error_n, "command");
    recording = 1;
    return 0;
}

int void_vk_acquire(uint32_t *index, char *error, size_t error_n)
{
    if (!index) return fail(error, error_n, "acquire");
    if (headless) {
        vkResetFences(device, 1, &fence);
        *index = 0;
        return 0;
    }
    /* Home, the app switcher, the screen turning off: the window is another
     * one (or none) afterwards. The old surface goes with its swapchain; the
     * serial is acknowledged so the activity can let the old window go. */
    uint32_t serial = 0;
    void *now = void_android_window_current(&serial, 0);
    if (serial != bound_serial) {
        destroy_swapchain();
        if (surface) vkDestroySurfaceKHR(instance, surface, NULL);
        surface = VK_NULL_HANDLE;
        bound_window = now;
        bound_serial = serial;
        void_android_window_ack(serial);
        void_log("[vk] %s", now ? "presenting into a new window surface" : "the window is gone: frames wait for the next one");
        if (now && make_surface(error, error_n) != 0) {
            flush_recording();
            return -1;
        }
    }
    if (!surface) {
        flush_recording();
        return fail(error, error_n, "no window");
    }
    if (!swapchain && make_swapchain(error, error_n) != 0) {
        flush_recording();
        return -1;
    }
    uint32_t got = 0;
    VkResult result = vk_lost(vkAcquireNextImageKHR(device, swapchain, UINT64_MAX, acquired, VK_NULL_HANDLE, &got), "vkAcquireNextImageKHR");
    if (result != VK_SUCCESS && result != VK_SUBOPTIMAL_KHR) {
        destroy_swapchain();
        if (make_swapchain(error, error_n) != 0) {
            flush_recording();
            return -1;
        }
        result = vk_lost(vkAcquireNextImageKHR(device, swapchain, UINT64_MAX, acquired, VK_NULL_HANDLE, &got), "vkAcquireNextImageKHR");
    }
    if (result != VK_SUCCESS && result != VK_SUBOPTIMAL_KHR) {
        char why[48];
        snprintf(why, sizeof why, "acquire %d", (int)result);
        flush_recording();
        return fail(error, error_n, why);
    }
    /* Reset only after acquire succeeds. A failure before this leaves the
     * fence signalled, so the next frame's wait cannot deadlock. */
    vkResetFences(device, 1, &fence);
    *index = got;
    return 0;
}

/* Acquire has already signalled `acquired`. A later failure still has to wait
 * that semaphore and present the image, or the next frame waits forever on a
 * fence that was reset and never submitted. */
void void_vk_release_acquired(uint32_t index)
{
    if (headless) {
        if (recording) {
            vkEndCommandBuffer(cmd);
            recording = 0;
        }
        vkResetCommandBuffer(cmd, 0);
        VkCommandBufferBeginInfo bi = {0};
        bi.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
        if (vkBeginCommandBuffer(cmd, &bi) != VK_SUCCESS) return;
        if (vkEndCommandBuffer(cmd) != VK_SUCCESS) return;
        VkSubmitInfo submit = {0};
        submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
        submit.commandBufferCount = 1;
        submit.pCommandBuffers = &cmd;
        vkQueueSubmit(queue, 1, &submit, fence);
        return;
    }
    if (recording) {
        vkEndCommandBuffer(cmd);
        recording = 0;
    }
    vkResetCommandBuffer(cmd, 0);
    VkCommandBufferBeginInfo bi = {0};
    bi.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
    if (vkBeginCommandBuffer(cmd, &bi) != VK_SUCCESS) return;
    if (vkEndCommandBuffer(cmd) != VK_SUCCESS) return;
    VkPipelineStageFlags wait_stage = VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT;
    VkSubmitInfo submit = {0};
    submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
    submit.waitSemaphoreCount = 1;
    submit.pWaitSemaphores = &acquired;
    submit.pWaitDstStageMask = &wait_stage;
    submit.commandBufferCount = 1;
    submit.pCommandBuffers = &cmd;
    submit.signalSemaphoreCount = 1;
    submit.pSignalSemaphores = &finished_of[index];
    if (vkQueueSubmit(queue, 1, &submit, fence) != VK_SUCCESS) return;
    VkPresentInfoKHR present = {0};
    present.sType = VK_STRUCTURE_TYPE_PRESENT_INFO_KHR;
    present.waitSemaphoreCount = 1;
    present.pWaitSemaphores = &finished_of[index];
    present.swapchainCount = 1;
    present.pSwapchains = &swapchain;
    present.pImageIndices = &index;
    vkQueuePresentKHR(queue, &present);
}

int void_vk_submit_present(uint32_t index, char *error, size_t error_n)
{
    recording = 0;
    if (headless) {
        VkSubmitInfo submit = {0};
        submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
        submit.commandBufferCount = 1;
        submit.pCommandBuffers = &cmd;
        if (vkQueueSubmit(queue, 1, &submit, fence) != VK_SUCCESS) return fail(error, error_n, "submit");
        if (vkWaitForFences(device, 1, &fence, VK_TRUE, UINT64_MAX) != VK_SUCCESS) return fail(error, error_n, "wait");
        return 0;
    }
    VkPipelineStageFlags wait = VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT;
    VkSubmitInfo submit = {0};
    submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
    submit.waitSemaphoreCount = 1;
    submit.pWaitSemaphores = &acquired;
    submit.pWaitDstStageMask = &wait;
    submit.commandBufferCount = 1;
    submit.pCommandBuffers = &cmd;
    submit.signalSemaphoreCount = 1;
    submit.pSignalSemaphores = &finished_of[index];
    if (vk_lost(vkQueueSubmit(queue, 1, &submit, fence), "vkQueueSubmit") != VK_SUCCESS) {
        void_vk_release_acquired(index);
        return fail(error, error_n, "submit");
    }
    VkPresentInfoKHR present = {0};
    present.sType = VK_STRUCTURE_TYPE_PRESENT_INFO_KHR;
    present.waitSemaphoreCount = 1;
    present.pWaitSemaphores = &finished_of[index];
    present.swapchainCount = 1;
    present.pSwapchains = &swapchain;
    present.pImageIndices = &index;
    VkResult presented = vk_lost(vkQueuePresentKHR(queue, &present), "vkQueuePresentKHR");
    if (presented == VK_ERROR_OUT_OF_DATE_KHR) {
        destroy_swapchain();
        return 0;
    }
    if (presented != VK_SUCCESS && presented != VK_SUBOPTIMAL_KHR) return fail(error, error_n, "present");
    return 0;
}

int void_vk_present(uint32_t width, uint32_t height, char *error, size_t error_n)
{
    ++void_vk_present_calls;
    if (d3d_vk_present(width, height, error, error_n) != 0) return -1;
    void_draw_note_presented("vulkan", width ? width : extent.width, height ? height : extent.height);
    return 0;
}
