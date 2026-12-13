/* RendererD3D's reserved vector append: one 12-byte triangle record.
 * Growth and unusual layouts retain the original allocator/exception path. */
#include "host.h"

#ifdef VOID_RELEASE
#include "release_overrides.h"   /* these bodies' twins in another release (tools/lift_release.py) */
#else
#define RENDERER_APPEND12 sub_16082260             /* the 2009 RendererD3D.dll */
#define RENDERER_APPEND12_LIFTED sub_16082260_lifted
#define RENDERER_SCENE_PASS sub_1616AED0
#define RENDERER_SCENE_PASS_LIFTED sub_1616AED0_lifted
#define RENDERER_PASS_BUILD sub_161FCEC0
#define RENDERER_PASS_BUILD_LIFTED sub_161FCEC0_lifted
#define RENDERER_PASS_SPLIT sub_161F8460
#define RENDERER_PASS_SPLIT_LIFTED sub_161F8460_lifted
#define ENGINE_LOG_LINE sub_1110BF90               /* the 2009 Engine.dll */
#define ENGINE_LOG_LINE_LIFTED sub_1110BF90_lifted
#define COMPOSER_CACHE_LOOKUP sub_1622FD40
#define COMPOSER_CACHE_LOOKUP_LIFTED sub_1622FD40_lifted
#define COMPOSER_CACHE_INSERT sub_16230BC0
#define COMPOSER_CACHE_INSERT_LIFTED sub_16230BC0_lifted
#define COMPOSER_CTOR_VA 0x161A20C0u
#define COMPOSER_GENERATOR_VA 0x161A0EB0u
#define COMPOSER_VIEW_GETTER_VA 0x12026040u
#endif



static int renderer_native_enabled = 1;
static int renderer_region_enabled = 1;

void void_renderer_native_enable(int enabled) { renderer_native_enabled = enabled != 0; }
int void_renderer_native_enabled(void) { return renderer_native_enabled; }
void void_renderer_region_enable(int enabled) { renderer_region_enabled = enabled != 0; }
int void_renderer_region_enabled(void) { return renderer_region_enabled; }

int void_renderer_append12(int preserve_ecx)
{
    uint32_t vector = g_eax, stack = g_esp;
    uint32_t scratch = stack - (preserve_ecx ? 4u : 0u);
    if (!renderer_native_enabled || vector < 0x10000u || vector > GUEST_USER_TOP - 16u ||
        stack < 0x10020u + (preserve_ecx ? 4u : 0u) || stack > GUEST_USER_TOP - 8u) return 0;
    uint32_t begin = MEM32(vector + 4), end = MEM32(vector + 8), cap = MEM32(vector + 12);
    uint32_t source = MEM32(stack + 4);
    if (begin < 0x10000u || end < begin || cap < end || cap > GUEST_USER_TOP ||
        cap - begin > 0x7fffffffu || (end - begin) % 12u || (cap - begin) % 12u ||
        cap - end < 12u || source < 0x10000u || source > GUEST_USER_TOP - 12u ||
        (vector < cap && begin < vector + 16u) ||
        (vector < stack + 8u && scratch - 32u < vector + 16u) ||
        (source < stack + 8u && scratch - 32u < source + 12u) ||
        (end < stack + 8u && scratch - 32u < end + 12u)) return 0;

    /* Keep the original argument-byte mutation and scratch stack, including
     * the helper's saved ESI; callers can alias the source within the vector. */
    if (preserve_ecx) MEM32(stack - 4) = g_ecx;
    MEM32(scratch - 4) = g_ebx;
    MEM32(scratch - 8) = g_esi;
    MEM32(scratch - 12) = g_edi;
    MEM8(stack + 4) = 0;
    MEM32(scratch - 16) = source & ~255u;
    MEM32(scratch - 20) = source & ~255u;
    MEM32(scratch - 24) = end;
    MEM32(scratch - 28) = RECOMP_RETADDR;
    MEM32(scratch - 32) = end;
    MEM32(end) = MEM32(source);
    MEM32(end + 4) = MEM32(source + 4);
    MEM32(end + 8) = MEM32(source + 8);
    MEM32(vector + 8) = end + 12u;
    g_eax = end + 12u;
    g_ecx = preserve_ecx ? MEM32(stack - 4) : 0;
    g_edx = source;
    g_esp = stack + 8u;
    g_flag_k = FK_ADD;
    g_flag_a = end;
    g_flag_b = 12;
    g_flag_cf = 0;
    return 1;
}

#ifdef RENDERER_APPEND12
void RENDERER_APPEND12_LIFTED(void);
void RENDERER_APPEND12(void) { if (!void_renderer_append12(0)) RENDERER_APPEND12_LIFTED(); }
#endif

/* RendererD3D's scene-render pass (sub_1616AED0, thiscall: ECX the view, its
 * texture first; [ESP+4] the scene, [ESP+8] the scene render, [ESP+0x18]
 * reflected; ret 0x1C). A water mirror ("scene-render" Mirror="1") draws the
 * scene a second time each frame: a quarter of the frame at the lake Ire.
 * With water reflections off (the player's PortReflections 0) its reflected
 * pass goes the way the pass itself goes with the camera behind the mirror:
 * the view's texture filled black (IDirect3DDevice9::ColorFill), the render
 * target untouched. EAX/ECX/EDX and the flags are dead in all three callers. */
static int reflections_off;

void void_renderer_set_reflections(int on)
{
    if (reflections_off != !on) void_log("[renderer] water reflections %s", on ? "on" : "off");
    reflections_off = !on;
}

#ifdef RENDERER_SCENE_PASS
void RENDERER_SCENE_PASS_LIFTED(void);

void RENDERER_SCENE_PASS(void)
{
    uint32_t stack = g_esp, view = g_ecx;
    if (!reflections_off || !void_vm_readable(stack, 32) || !void_vm_readable(view, 4)) { RENDERER_SCENE_PASS_LIFTED(); return; }
    uint32_t scene = MEM32(stack + 4), render = MEM32(stack + 8), reflected = MEM8(stack + 0x18);
    if (!reflected || !void_vm_readable(scene + 56, 4) || !void_vm_readable(render, 4) ||
        !void_vm_readable(MEM32(render) + 48, 4)) { RENDERER_SCENE_PASS_LIFTED(); return; }
    void_regs saved;
    void_regs_save(&saved);
    uint32_t mirror = void_call_guest_this(MEM32(MEM32(render) + 48), render, 0, NULL) & 255u;
    void_regs_load(&saved);
    uint32_t holder = MEM32(scene + 56), texture = MEM32(view);
    if (!mirror || !void_vm_readable(holder + 8, 4) || !void_vm_readable(MEM32(holder + 8) + 24, 4) ||
        !texture || !void_vm_readable(texture, 4)) { RENDERER_SCENE_PASS_LIFTED(); return; }
    uint32_t device = MEM32(MEM32(holder + 8) + 24);
    if (!device || !void_vm_readable(device, 4)) { RENDERER_SCENE_PASS_LIFTED(); return; }
    static uint32_t out;
    if (!out) out = void_galloc(4);
    MEM32(out) = 0;
    uint32_t level[3] = { texture, 0, out };
    void_call_guest(MEM32(MEM32(texture) + 72), 3, level, 1);           /* GetSurfaceLevel(0, &surface) */
    uint32_t surface = MEM32(out);
    if (surface) {
        uint32_t fill[4] = { device, surface, 0, 0 };
        void_call_guest(MEM32(MEM32(device) + 140), 4, fill, 1);        /* ColorFill(surface, NULL, black) */
        void_call_guest(MEM32(MEM32(surface) + 8), 1, &surface, 1);     /* Release */
    }
    void_regs_load(&saved);
    g_esp = stack + 32u;   /* ret 0x1c */
}
#endif

/* RendererD3D's pass builder (sub_161FCEC0; ECX the generation, +40 its
 * flags, +44..+56 the counts of the lights to place; [ESP+4] the strategy,
 * [ESP+8] the effect's ID, a CEffectIDB with its text at +4, [ESP+12] a flag;
 * ret, AL whether it built) splits the effect's lights into passes,
 * generating and compiling the HLSL of each split it tries (sub_161F8460)
 * until one compiles. Both releases cache partial passes even when AL is
 * false, so every build must finish before returning to its caller. */
#if defined(RENDERER_PASS_BUILD) && defined(RENDERER_PASS_SPLIT) && defined(ENGINE_LOG_LINE)
void RENDERER_PASS_BUILD_LIFTED(void);
void RENDERER_PASS_SPLIT_LIFTED(void);
int void_d3dx_async_aborted(void);

void RENDERER_PASS_BUILD(void)
{
    RENDERER_PASS_BUILD_LIFTED();
}

/* Engine's log line (the log's vtable+12, sub_1110BF90; ECX the log, [ESP+4]
 * the text, [ESP+8] the level; ret 8): a build that left its variant to the
 * service fails as if no split compiled, and would log "Error generating
 * shader text" as a fatal error; within such a build nothing is logged. */
void ENGINE_LOG_LINE_LIFTED(void);

void ENGINE_LOG_LINE(void)
{
    if (void_d3dx_async_aborted()) {
        g_esp += 12u;   /* ret 8 */
        return;
    }
    ENGINE_LOG_LINE_LIFTED();
}

/* One split generated and compiled (sub_161F8460, cdecl; ret, AL): within a
 * build that waits for the service, a failure at once. */
void RENDERER_PASS_SPLIT(void)
{
    if (void_d3dx_async_aborted()) {
        g_eax = 0;
        g_esp += 4u;   /* ret */
        return;
    }
    RENDERER_PASS_SPLIT_LIFTED();
}
#endif

#if defined(COMPOSER_CACHE_LOOKUP) && defined(COMPOSER_CACHE_INSERT) && defined(COMPOSER_CTOR_VA) && defined(COMPOSER_GENERATOR_VA) && defined(COMPOSER_VIEW_GETTER_VA)
static _Thread_local uint32_t composer_pending_entry;
typedef struct composer_recovered {
    uint32_t entry;
    struct composer_recovered *next;
} composer_recovered;
static composer_recovered *composer_recovered_list;

/* A recovered entry has the same guest layout used by the composer. Its
 * private owner/view hold the newly generated record, rather than the stale
 * mapped file bytes. Reclaim it after the guest releases its last reference. */
static uint32_t composer_recover_record(uint32_t old, uint32_t data, uint32_t size)
{
    composer_recovered **link = &composer_recovered_list;
    while (*link) {
        composer_recovered *item = *link;
        if (void_vm_readable(item->entry, 16) && !MEM32(item->entry + 12)) {
            *link = item->next;
            void_gfree(item->entry);
            free(item);
        } else link = &item->next;
    }
    if (!size || size > 65536 || !void_vm_readable(data, size) || !void_vm_readable(old, 16)) return 0;
    uint32_t owner = MEM32(old);
    if (!owner || !void_vm_readable(owner, 0x3c)) return 0;
    uint32_t view = MEM32(owner + 0x38);
    if (!view || !void_vm_readable(view, 0x14)) return 0;
    composer_recovered *item = (composer_recovered *)malloc(sizeof *item);
    if (!item) return 0;
    uint32_t copy = void_galloc(16 + 0x3c + 0x14 + size);
    if (!copy) { free(item); return 0; }
    uint32_t owner_copy = copy + 16, view_copy = owner_copy + 0x3c, body = view_copy + 0x14;
    memcpy(GPTR(copy), GPTR(old), 16);
    memcpy(GPTR(owner_copy), GPTR(owner), 0x3c);
    memcpy(GPTR(view_copy), GPTR(view), 0x14);
    memcpy(GPTR(body), GPTR(data), size);
    MEM32(copy) = owner_copy;
    MEM32(copy + 4) = 0;
    MEM32(copy + 12) = 1;
    MEM32(owner_copy + 0x38) = view_copy;
    MEM32(view_copy + 0x10) = body;
    item->entry = copy;
    item->next = composer_recovered_list;
    composer_recovered_list = item;
    return copy;
}
/* CImageComposer consumes a cached stage byte and shader database id without
 * checking either. Treat a zero id as a cache miss so its original builder
 * regenerates the record rather than creating a shader from an empty row. */
void COMPOSER_CACHE_LOOKUP_LIFTED(void);
void COMPOSER_CACHE_LOOKUP(void)
{
    uint32_t caller = g_cur_func, stack = g_esp;
    uint32_t out = void_vm_readable(stack, 20) ? MEM32(stack + 8) : 0;
    /* A previous regeneration may have unwound before the insert hook. */
    if (caller == COMPOSER_CTOR_VA && composer_pending_entry) {
        uint32_t stale = composer_pending_entry;
        composer_pending_entry = 0;
        if (void_vm_writable(stale + 12, 4) && MEM32(stale + 12)) --MEM32(stale + 12);
    }
    COMPOSER_CACHE_LOOKUP_LIFTED();
    if (caller != COMPOSER_CTOR_VA || !out || !void_vm_writable(out, 4)) return;
    uint32_t entry = MEM32(out);
    if (!entry || !void_vm_readable(entry, 16)) return;
    uint32_t owner = MEM32(entry), off = MEM32(entry + 4);
    if (!owner || !void_vm_readable(owner, 0x3c)) return;
    uint32_t view = MEM32(owner + 0x38);
    if (!view || !void_vm_readable(view, 0x14)) return;
    uint32_t vt = MEM32(view), base = MEM32(view + 0x10);
    if (!base || !vt || !void_vm_readable(vt, 0x14) || MEM32(vt + 0x10) != COMPOSER_VIEW_GETTER_VA ||
        (uint64_t)base + off + 5 > 0x100000000ull || !void_vm_readable(base + off, 5)) return;
    uint32_t record = base + off;
    if (MEM8(record) > 1 || MEM32(record + 1) != 0 || !MEM32(entry + 12)) return;
    composer_pending_entry = entry;  /* retain the lookup's reference until insertion */
    MEM32(out) = 0;
    static int noted;
    if (!noted++) void_log("[renderer] zero-id image-composer cache entry at %08X: regenerate", off);
}

/* Inserting the regenerated record can report an existing key and leave the
 * result empty. The composer still needs a referenced record for its draw. */
void COMPOSER_CACHE_INSERT_LIFTED(void);
void COMPOSER_CACHE_INSERT(void)
{
    uint32_t caller = g_cur_func, vector = g_eax;
    uint32_t data = 0, size = 0;
    if (caller == COMPOSER_GENERATOR_VA && composer_pending_entry && void_vm_readable(vector, 8)) {
        data = MEM32(vector);
        size = MEM32(vector + 4);
    }
    COMPOSER_CACHE_INSERT_LIFTED();
    if (caller != COMPOSER_GENERATOR_VA || !composer_pending_entry) return;
    uint32_t out = g_eax, entry = composer_pending_entry;
    composer_pending_entry = 0;
    if (out && void_vm_writable(out, 4) && !MEM32(out)) {
        uint32_t recovered = composer_recover_record(entry, data, size);
        if (recovered) {
            MEM32(out) = recovered;
            if (void_vm_writable(entry + 12, 4) && MEM32(entry + 12)) --MEM32(entry + 12);
        } else {
            void_log("[renderer] unable to retain regenerated image-composer record");
            /* Preserve the lifted insertion's NULL failure result. Never
             * publish stale metadata as a successful recovered record. */
            if (void_vm_writable(entry + 12, 4) && MEM32(entry + 12)) --MEM32(entry + 12);
        }
    } else if (void_vm_writable(entry + 12, 4) && MEM32(entry + 12)) {
        --MEM32(entry + 12);
    }
}
#endif
