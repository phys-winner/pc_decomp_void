/* Sound.dll's platform boundary. The engine still decodes and mixes. These
 * entries own what used to be a DirectSound device, buffer, listener or
 * notification interface: they keep PCM voices instead. A normal call never
 * creates or dispatches a DirectSound object. DirectSoundCreate8, if an
 * import reaches it, fails with DSERR_NODRIVER.
 */
#ifndef SOUND_PLATFORM_TEST
#include "host.h"
#ifdef VOID_RELEASE
#include "release_overrides.h"
#endif
#include "sound_events.h"
#include "touch_native.h"
#define PLAT_CALL void_call_guest
#define PLAT_ALLOC void_galloc
#define PLAT_FREE void_gfree
#else
#include <stddef.h>
#include <stdint.h>
void void_log(const char *fmt, ...);
uint32_t plat_call(uint32_t va, int nargs, const uint32_t *args, int stdcall);
uint32_t plat_alloc(uint32_t size);
void plat_free(uint32_t va);
void plat_trap(const char *why);
int void_sound_event_for_size(uint32_t bytes);
void void_sound_event_played(int event);
int void_sound_event_forced(int event);
void void_touch_harvest_begin(void);
int void_touch_harvest_blocked(void);
enum { SOUND_EVENT_LAND = 0, SOUND_EVENT_DAMAGE = 1, SOUND_EVENT_ABSORB = 2 };
#define PLAT_CALL plat_call
#define PLAT_ALLOC plat_alloc
#define PLAT_FREE plat_free
#endif

#if defined(SOUND_PLATFORM_TEST) && !defined(SOUND_PLATFORM_TEST_AUDIO)
#define PLAT_ENSURE() ((void)0)  /* standalone guest probes have no device */
#else
#include "void_audio.h"
#define PLAT_ENSURE void_audio_backend_ensure
#endif

#include "sound_platform.h"
#ifndef SOUND_PLATFORM_TEST
void SOUND_MANAGER_DTOR_LIFTED(void);
void SOUND_STREAM_DTOR_LIFTED(void);
void SOUND_INST_3D_DTOR_LIFTED(void);
void SOUND_INST_2D_DTOR_LIFTED(void);
void SOUND_SOURCE_DTOR_LIFTED(void);
void SOUND_SOURCE_2D_DTOR_LIFTED(void);
#endif
#include "sound_pcm.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#if !defined(_WIN32) || defined(SOUND_PLAT_PTHREAD)
#include <errno.h>
#include <pthread.h>
#include <time.h>
static pthread_mutex_t plat_mu = PTHREAD_MUTEX_INITIALIZER;
#define PLAT_LOCK() pthread_mutex_lock(&plat_mu)
#define PLAT_UNLOCK() pthread_mutex_unlock(&plat_mu)
#define ROUTE_SYNC 1
static pthread_mutex_t route_mu = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t route_cv = PTHREAD_COND_INITIALIZER;
#define ROUTE_LOCK() pthread_mutex_lock(&route_mu)
#define ROUTE_UNLOCK() pthread_mutex_unlock(&route_mu)
#else
#define PLAT_LOCK() ((void)0)
#define PLAT_UNLOCK() ((void)0)
#define ROUTE_SYNC 0
#define ROUTE_LOCK() ((void)0)
#define ROUTE_UNLOCK() ((void)0)
#endif

#define PLAT_MAX 4096u  /* one slot per sound, instance and stream; see PCM_MAX */
#define VT_MANAGER 0x140B1884u
#define VT_BASE 0x140B0A20u
#define VT_SOUND 0x140B16ECu
#define VT_2D 0x140B0B3Cu
#define VT_2D_2 0x140B0B58u
#define VT_3D 0x140B0D64u
#define VT_3D_2 0x140B0D80u
#define VT_INST_3D 0x140B0DC4u
#define VT_INST_3D_2 0x140B0E10u
#define VT_INST_2D 0x140B0C3Cu
#define VT_INST_2D_2 0x140B0C7Cu
#define VT_STREAM 0x140B1A64u
#define VT_STREAM_0 0x140B1AACu
#define VT_STREAM_1 0x140B1ABCu
#define VT_SYNC 0x140B19FCu
#define IMPORT_INIT_CS 0x14068008u
#define IMPORT_DEL_CS 0x1406800Cu
#ifdef VOID_RELEASE
#define STREAM_SERIAL 0x140CD41Cu
#else
#define STREAM_SERIAL 0x140CD3FCu
#endif
#define DSERR_NODRIVER 0x88780078u

typedef struct plat_slot {
    int live;
    uint32_t key;
    uint32_t id;
    uint32_t epoch;
    void *pcm;
    int owned;
    uint32_t bytes, rate, channels, bits, flags;
    int event;
    int32_t volume;
    int playing;
    int is_stream;
    float min_d, max_d, pos[3];
} plat_slot;

static plat_slot slots[PLAT_MAX];
static uint32_t slot_top;   /* one past the highest live slot */
static uint32_t slot_mark;  /* live count at the last census line */
static int hook_set;
static float lis_pos[3];
static float lis_front[3] = {0.f, 0.f, 1.f};
static float lis_top[3] = {0.f, 1.f, 0.f};

uint32_t sound_ds_create_attempts;

uint32_t sound_directsound_create8_guard(void)
{
    sound_ds_create_attempts++;
    void_log("[audio] fatal: DirectSoundCreate8 reached; DirectSound is not available");
    return DSERR_NODRIVER;
}

static void ret_n(uint32_t popped) { g_esp += 4u + popped; }

static float load_f(uint32_t addr)
{
    float v = 0.f;
    if (addr) memcpy(&v, GPTR(addr), 4);
    return v;
}

static void store_f(uint32_t addr, float v)
{
    if (addr) memcpy(GPTR(addr), &v, 4);
}

static uint32_t rate_of_flag(uint32_t flag) { return flag ? 44100u : 22050u; }
static uint32_t stream_bytes_for(uint32_t rate) { return 4u * (1600u * rate / 1000u); }
static uint32_t lead_bytes(uint32_t rate) { return 4u * (100u * rate / 1000u); }

static int32_t to_centi(float gain)
{
    if (gain <= 1e-5f) return -10000;
    if (gain >= 0.99999f) return 0;
    return (int32_t)(1000.f * log10f(gain));
}

static void plat_reject(const char *why)
{
#ifdef SOUND_PLATFORM_TEST
    plat_trap(why);
#else
    void_log("[audio] %s", why);
    /* The guest CRT expects a constructed std::exception and ThrowInfo.
     * Keep its temporary and message on the guest stack, as the loaders do. */
    uint32_t saved_sp = g_esp;
    uint32_t len = (uint32_t)strlen(why) + 1u;
    g_esp -= 16u + ((len + 3u) & ~3u);
    uint32_t exception = g_esp, message_ptr = exception + 12u;
    MEM32(message_ptr) = exception + 16u;
    memcpy(GPTR(exception + 16u), why, len);
    g_ecx = exception;
    PLAT_CALL(VA_EXCEPTION_CTOR, 1, &message_ptr, 1);
    uint32_t args[2] = {exception, 0x140B81D8u};
    PLAT_CALL(VA_THROW, 2, args, 1);
    g_esp = saved_sp;
    void_lift_trap(VA_THROW, why);
#endif
}

static plat_slot *find_key(uint32_t key)
{
    if (!key) return NULL;
    for (uint32_t i = 0; i < slot_top; ++i)
        if (slots[i].live && slots[i].key == key) return &slots[i];
    return NULL;
}

static plat_slot *take_slot(uint32_t key)
{
    plat_slot *have = find_key(key);
    if (have) return have;
    for (uint32_t i = 0; i < PLAT_MAX; ++i) if (!slots[i].live) {
        memset(&slots[i], 0, sizeof slots[i]);
        slots[i].live = 1;
        slots[i].key = key;
        slots[i].event = -1;
        slots[i].min_d = 1.f;
        slots[i].max_d = 1e9f;
        if (i >= slot_top) slot_top = i + 1u;
        return &slots[i];
    }
    return NULL;
}

static void sync_playing(void)
{
    PLAT_LOCK();
    for (uint32_t i = 0; i < slot_top; ++i) {
        if (!slots[i].live || !slots[i].id) continue;
        slots[i].playing = sound_pcm_voice_playing(slots[i].id);
    }
    PLAT_UNLOCK();
}

static void ensure_hook(void)
{
    if (hook_set) return;
    sound_pcm_set_hook(sync_playing);
    hook_set = 1;
}

/* Host registration for the sound thread. The AAudio callback only signals
 * this table after the PCM unlock. The poller, on the sound thread, runs the
 * channel refill and the engine mix. No DirectSound buffer is stored. */
#define ROUTE_MAX 32u
typedef struct sound_route {
    int live;
    uint32_t epoch;
    uint32_t receiver;
    uint32_t stream;
    uint32_t thread;
    uint32_t voice_id;
    uint32_t voice_epoch;
    uint32_t count;
    uint32_t offsets[8];
    uint32_t pending;
    uint32_t next_index;
    uint32_t wakes;
    uint32_t notes;
} sound_route;

static sound_route routes[ROUTE_MAX];
static uint32_t route_epoch_gen = 1;
static int route_notify_set;

static uint32_t route_fresh_epoch(void)
{
    uint32_t epoch = ++route_epoch_gen;
    if (!epoch) epoch = route_epoch_gen = 1u;
    if ((epoch & 0xFFFFFFu) == 0u) {
        epoch = ++route_epoch_gen;
        if (!epoch) epoch = route_epoch_gen = 1u;
    }
    return epoch;
}

static sound_route *route_locked(uint32_t receiver)
{
    if (!receiver) return NULL;
    for (uint32_t i = 0; i < ROUTE_MAX; ++i)
        if (routes[i].live && routes[i].receiver == receiver) return &routes[i];
    return NULL;
}

static int route_thread_pending_locked(uint32_t thread)
{
    for (uint32_t i = 0; i < ROUTE_MAX; ++i)
        if (routes[i].live && routes[i].thread == thread && routes[i].pending) return 1;
    return 0;
}

static void route_kick(void)
{
#if ROUTE_SYNC
    ROUTE_LOCK();
    pthread_cond_broadcast(&route_cv);
    ROUTE_UNLOCK();
#endif
}

static void route_signal(uint32_t tag)
{
    if (!tag) return;
    uint32_t slot = tag >> 24;
    uint32_t epoch = tag & 0xFFFFFFu;
    ROUTE_LOCK();
    if (slot < ROUTE_MAX) {
        sound_route *r = &routes[slot];
        if (r->live && (r->epoch & 0xFFFFFFu) == epoch) {
            r->pending++;
            r->notes++;
#if ROUTE_SYNC
            pthread_cond_signal(&route_cv);
#endif
        }
    }
    ROUTE_UNLOCK();
}

static void route_ensure_notify(void)
{
    if (route_notify_set) return;
    sound_pcm_set_notify_fn(route_signal);
    route_notify_set = 1;
}

static uint32_t route_tag(uint32_t receiver)
{
    ROUTE_LOCK();
    sound_route *r = route_locked(receiver);
    uint32_t tag = 0;
    if (r) tag = ((uint32_t)(r - routes) << 24) | (r->epoch & 0xFFFFFFu);
    ROUTE_UNLOCK();
    return tag;
}

static uint32_t route_wakes(uint32_t receiver)
{
    ROUTE_LOCK();
    sound_route *r = route_locked(receiver);
    uint32_t n = r ? r->wakes : 0u;
    ROUTE_UNLOCK();
    return n;
}

static uint32_t route_notes(uint32_t receiver)
{
    ROUTE_LOCK();
    sound_route *r = route_locked(receiver);
    uint32_t n = r ? r->notes : 0u;
    ROUTE_UNLOCK();
    return n;
}

static uint32_t route_pending(uint32_t receiver)
{
    ROUTE_LOCK();
    sound_route *r = route_locked(receiver);
    uint32_t n = r ? r->pending : 0u;
    ROUTE_UNLOCK();
    return n;
}

static int route_copy_offsets(uint32_t receiver, uint32_t *count, uint32_t *out, uint32_t cap)
{
    ROUTE_LOCK();
    sound_route *r = route_locked(receiver);
    int ok = r != NULL;
    uint32_t n = r ? r->count : 0u;
    if (count) *count = n;
    if (out) {
        uint32_t keep = n < cap ? n : cap;
        for (uint32_t i = 0; i < keep; ++i) out[i] = r->offsets[i];
    }
    ROUTE_UNLOCK();
    return ok;
}

static void route_publish(uint32_t receiver, uint32_t thread, uint32_t count,
    uint32_t guest_offs, const uint32_t *host_offs, uint32_t stream)
{
    if (!receiver) return;
    route_ensure_notify();
    uint32_t id = 0, epoch = 0;
    PLAT_LOCK();
    plat_slot *s = find_key(stream);
    if (s) { id = s->id; epoch = s->epoch; }
    PLAT_UNLOCK();
    uint32_t cursor = id ? sound_pcm_voice_cursor(id) : 0u;
    uint32_t copied[8];
    uint32_t n = count > 8u ? 8u : count;
    for (uint32_t i = 0; i < 8u; ++i) copied[i] = 0;
    for (uint32_t i = 0; i < n; ++i) {
        if (host_offs) copied[i] = host_offs[i];
        else if (guest_offs) copied[i] = MEM32(guest_offs + i * 4u);
    }
    /* Next crossing's quarter. A restart past byte 0 must not reuse index 0. */
    uint32_t next = 0;
    if (cursor) {
        for (uint32_t i = 0; i < n; ++i) {
            if (cursor <= copied[i]) { next = i; break; }
        }
    }
    ROUTE_LOCK();
    sound_route *r = route_locked(receiver);
    if (!r) {
        for (uint32_t i = 0; i < ROUTE_MAX; ++i) if (!routes[i].live) { r = &routes[i]; break; }
    }
    if (r) {
        memset(r, 0, sizeof *r);
        r->live = 1;
        r->epoch = route_fresh_epoch();
        r->receiver = receiver;
        r->stream = stream;
        r->thread = thread;
        r->voice_id = id;
        r->voice_epoch = epoch;
        r->count = n;
        r->next_index = next;
        for (uint32_t i = 0; i < 8u; ++i) r->offsets[i] = copied[i];
#if ROUTE_SYNC
        pthread_cond_broadcast(&route_cv);
#endif
    }
    ROUTE_UNLOCK();
}

static void route_drop_stream(uint32_t stream)
{
    if (!stream) return;
    ROUTE_LOCK();
    for (uint32_t i = 0; i < ROUTE_MAX; ++i) {
        sound_route *r = &routes[i];
        if (!r->live || r->stream != stream) continue;
        r->live = 0;
        r->pending = 0;
        r->epoch = route_fresh_epoch();
        r->voice_id = 0;
        r->voice_epoch = 0;
    }
#if ROUTE_SYNC
    pthread_cond_broadcast(&route_cv);
#endif
    ROUTE_UNLOCK();
}

static int route_take(uint32_t thread, sound_route *out)
{
    ROUTE_LOCK();
    for (uint32_t i = 0; i < ROUTE_MAX; ++i) {
        sound_route *r = &routes[i];
        if (!r->live || r->thread != thread || !r->pending) continue;
        r->pending--;
        *out = *r;
        out->next_index = r->next_index;
        r->next_index++;
        ROUTE_UNLOCK();
        return 1;
    }
    ROUTE_UNLOCK();
    return 0;
}

static void route_count_wake(uint32_t receiver, uint32_t epoch)
{
    ROUTE_LOCK();
    sound_route *r = route_locked(receiver);
    if (r && r->epoch == epoch) r->wakes++;
    ROUTE_UNLOCK();
}

static int route_wait_thread(uint32_t thread, uint32_t timeout_ms)
{
    ROUTE_LOCK();
    int ready = route_thread_pending_locked(thread);
#if ROUTE_SYNC
    if (!ready && timeout_ms) {
        struct timespec ts;
        clock_gettime(CLOCK_REALTIME, &ts);
        ts.tv_sec += (time_t)(timeout_ms / 1000u);
        ts.tv_nsec += (long)(timeout_ms % 1000u) * 1000000L;
        if (ts.tv_nsec >= 1000000000L) {
            ts.tv_sec++;
            ts.tv_nsec -= 1000000000L;
        }
        while (!route_thread_pending_locked(thread)) {
            int rc = pthread_cond_timedwait(&route_cv, &route_mu, &ts);
            if (rc == ETIMEDOUT) break;
        }
        ready = route_thread_pending_locked(thread);
    }
#else
    (void)timeout_ms;
#endif
    ROUTE_UNLOCK();
    return ready;
}

static uint32_t flag_rate_from(uint32_t owner_slot);
void SOUND_CHANNEL_REFILL(void);
void SOUND_OUTPUT_COMMIT(void);

/* One quarter, matching the lifted pump: index N refills quarter (N-2)&3.
 * ecx of the original commit is the locked byte count; this mix length is
 * one quarter, which is what the channel refill was asked to prepare. */
static void route_apply(const sound_route *snap)
{
    uint32_t stream = snap->stream;
    uint32_t index = snap->next_index & 3u;
    if (!stream) return;
    PLAT_LOCK();
    plat_slot *slot = find_key(stream);
    int ok = slot && slot->live && slot->id == snap->voice_id && slot->epoch == snap->voice_epoch;
    PLAT_UNLOCK();
    if (!ok) {
        route_count_wake(snap->receiver, snap->epoch);
        return;
    }
    uint32_t keep_esp = g_esp;
    uint32_t keep_eax = g_eax, keep_ebx = g_ebx, keep_ecx = g_ecx, keep_edx = g_edx;
    uint32_t keep_esi = g_esi, keep_edi = g_edi, keep_ebp = g_ebp;
    if (MEM32(stream + 0x30) != index) {
        MEM32(stream + 0x30) = index;
        uint32_t owner = MEM32(stream + 0x14);
        uint32_t rate = flag_rate_from(owner);
        uint32_t quarter = (1600u * rate) / 1000u;
        if (!quarter && snap->count > 1u) quarter = snap->offsets[1];
        uint32_t phase = (index + 2u) & 3u;
        uint32_t offset = phase * quarter;
        uint32_t nch = MEM32(stream + 0x20);
        uint32_t base = MEM32(stream + 0x24);
        for (uint32_t i = 0; i < nch; ++i) {
            uint32_t channel = base + i * 0x60u;
            if (!channel || MEM32(channel + 0x54) != 0u) continue;
            g_esp = keep_esp - 8u;
            MEM32(g_esp) = 0;
            MEM32(g_esp + 4) = offset;
            g_eax = quarter;
            g_ecx = channel;
            SOUND_CHANNEL_REFILL();
            g_esp = keep_esp;
        }
        g_esp = keep_esp;
        g_eax = stream;
        g_ecx = quarter;
        g_esi = offset;
        SOUND_OUTPUT_COMMIT();
        g_esp = keep_esp;
    }
    g_eax = keep_eax;
    g_ebx = keep_ebx;
    g_ecx = keep_ecx;
    g_edx = keep_edx;
    g_esi = keep_esi;
    g_edi = keep_edi;
    g_ebp = keep_ebp;
    g_esp = keep_esp;
    route_count_wake(snap->receiver, snap->epoch);
}

static void close_key(uint32_t key)
{
    route_drop_stream(key);
    PLAT_LOCK();
    plat_slot *s = find_key(key);
    if (!s) { PLAT_UNLOCK(); return; }
    uint32_t id = s->id;
    void *pcm = s->owned ? s->pcm : NULL;
    s->live = 0;
    s->id = 0;
    s->epoch = 0;
    s->pcm = NULL;
    s->playing = 0;
    while (slot_top && !slots[slot_top - 1u].live) --slot_top;
    PLAT_UNLOCK();
    if (id) sound_pcm_voice_close(id);
    free(pcm);
}

/* Voice census: one line per 64 more live voices than ever before, and one when
 * a voice cannot be bound. */
static void voice_census(int failed)
{
#ifndef SOUND_PLATFORM_TEST
    uint32_t live = 0, inst = 0, streams = 0;
    uint64_t bytes = 0;
    PLAT_LOCK();
    for (uint32_t i = 0; i < slot_top; ++i) {
        if (!slots[i].live) continue;
        uint32_t vt = MEM32(slots[i].key);
        ++live;
        bytes += slots[i].bytes;
        if (slots[i].is_stream) ++streams;
        else if (vt == VT_INST_3D || vt == VT_INST_2D) ++inst;
    }
    int print = failed || live >= slot_mark + 64u;
    if (print && live > slot_mark) slot_mark = live;
    PLAT_UNLOCK();
    if (print) void_log("[audio] voices%s: %u live = %u sounds, %u instances, %u streams, %u KB",
        failed ? " exhausted" : "", live, live - inst - streams, inst, streams, (uint32_t)(bytes >> 10));
#else
    (void)failed;
#endif
}

static int bind_pcm(uint32_t key, void *pcm, uint32_t bytes, uint32_t rate,
    uint32_t channels, uint32_t bits, uint32_t flags, int owned, int event, int is_stream)
{
    uint32_t id = sound_pcm_voice_open(pcm, bytes, rate, channels, bits, flags);
    if (!id) { voice_census(1); return 0; }
    /* The id is not published yet, so this epoch cannot be reused underneath. */
    uint32_t epoch = sound_pcm_voice_epoch(id);
    if (!epoch) {
        sound_pcm_voice_close(id);
        return 0;
    }
    if (is_stream) sound_pcm_mark_stream(id);
    PLAT_LOCK();
    plat_slot *s = take_slot(key);
    if (!s) {
        PLAT_UNLOCK();
        sound_pcm_voice_close(id);
        voice_census(1);
        return 0;
    }
    if (s->id && s->id != id) sound_pcm_voice_close(s->id);
    if (s->owned && s->pcm && s->pcm != pcm) free(s->pcm);
    s->id = id;
    s->epoch = epoch;
    s->pcm = pcm;
    s->owned = owned;
    s->bytes = bytes;
    s->rate = rate;
    s->channels = channels;
    s->bits = bits;
    s->flags = flags;
    s->event = event;
    s->volume = 0;
    s->playing = 0;
    s->is_stream = is_stream;
    PLAT_UNLOCK();
    voice_census(0);
    return 1;
}

static void set_gain(uint32_t key, float gain)
{
    int32_t cb = to_centi(gain);
    PLAT_LOCK();
    plat_slot *s = find_key(key);
    uint32_t id = s ? s->id : 0;
    if (s) s->volume = cb;
    PLAT_UNLOCK();
    if (id) sound_pcm_voice_volume(id, cb);
}

static void start_key(uint32_t key, int looping, int haptic)
{
    PLAT_LOCK();
    plat_slot *s = find_key(key);
    uint32_t id = s ? s->id : 0;
    int event = s ? s->event : -1;
    int started = id && sound_pcm_voice_play(id, looping);
    if (started) s->playing = 1;
    PLAT_UNLOCK();
    if (!id) return;
    if (started) PLAT_ENSURE();
    if (haptic && event >= 0) {
        void_sound_event_played(event);
        if (event == SOUND_EVENT_ABSORB) void_touch_harvest_begin();
    }
}

static void stop_key(uint32_t key)
{
    PLAT_LOCK();
    plat_slot *s = find_key(key);
    uint32_t id = s ? s->id : 0;
    if (s) s->playing = 0;
    PLAT_UNLOCK();
    if (id) sound_pcm_voice_stop(id);
}

static void play_instance(uint32_t instance)
{
    if (!instance) return;
    set_gain(instance, load_f(instance + 0x18) * load_f(instance + 0x1C));
    if (!MEM32(instance + 0x14))
        start_key(instance, MEM8(instance + 0x24) != 0, 1);
}

int void_sound_event_playing(int event)
{
    if (event == SOUND_EVENT_ABSORB && void_touch_harvest_blocked()) return 0;
    int n = 0;
    PLAT_LOCK();
    for (uint32_t i = 0; i < slot_top; ++i) {
        plat_slot *s = &slots[i];
        if (s->live && s->playing && s->volume > -10000 && s->event == event) ++n;
    }
    PLAT_UNLOCK();
    return n + void_sound_event_forced(event);
}

static uint32_t make_node(void)
{
    uint32_t sz = 0x18u;
    uint32_t node = PLAT_CALL(VA_OPERATOR_NEW, 1, &sz, 0);
    if (!node) return 0;
    MEM32(node) = MEM32(node + 4) = MEM32(node + 8) = 0;
    MEM8(node + 0x15) = 1;
    MEM32(node) = MEM32(node + 4) = MEM32(node + 8) = node;
    return node;
}

static void apply_rate_flag(uint32_t self, uint32_t flag_ptr)
{
    int has22 = 0, has44 = 0;
    sound_pcm_query_banks(&has22, &has44);
    if (MEM32(self + 0xC) == 0u && sound_pcm_select_rate(0, has22, has44) == 44100u) {
        MEM32(self + 0xC) = 1u;
        uint32_t owner = MEM32(self + 4);
        if (flag_ptr && owner && flag_ptr == owner + 0xCu) MEM32(flag_ptr) = 1u;
        void_log("[audio] 22050 Hz bank is absent; using 44100 Hz assets");
    }
}

static void commit_span(uint32_t object, uint32_t bytes, uint32_t offset)
{
    if (!object || !bytes) return;
    /* Snapshot the id under the platform lock and drop it before the mixer.
     * PLAT_CALL can run guest code that closes this voice, and the AAudio
     * callback reads the same bytes under the PCM lock. The pointer itself
     * is not kept across that yield. */
    int mute = MEM32(object + 0x1C) == 0u;
    PLAT_LOCK();
    plat_slot *s = find_key(object);
    uint32_t id = s ? s->id : 0;
    uint32_t epoch = s ? s->epoch : 0;
    PLAT_UNLOCK();
    if (!id || !epoch) return;
    if (mute) {
        sound_pcm_voice_clear(id, epoch, offset, bytes);
        return;
    }
    uint32_t dest = PLAT_ALLOC(bytes);
    if (!dest) plat_reject("output commit allocation failed");
    uint32_t args[2] = {dest, offset};
    uint32_t keep_b = g_ebx, keep_c = g_ecx, keep_a = g_eax;
    g_ebx = object;
    g_ecx = bytes;
    PLAT_CALL(VA_MIXER, 2, args, 1);
    g_ebx = keep_b;
    g_ecx = keep_c;
    g_eax = keep_a;
    sound_pcm_voice_write(id, epoch, offset, GPTR(dest), bytes);
    PLAT_FREE(dest);
}

static void stream_play(uint32_t object)
{
    PLAT_LOCK();
    plat_slot *s = find_key(object);
    uint32_t id = s ? s->id : 0;
    uint32_t bytes = s ? s->bytes : 0;
    PLAT_UNLOCK();
    if (!id) return;
    sound_pcm_voice_stop(id);
    /* A second play must replace the quarter marks. Append would fill the
     * note table and drop the later offsets. */
    sound_pcm_voice_clear_notify(id);
    uint32_t q = bytes / 4u;
    uint32_t owner = MEM32(object + 0x14);
    uint32_t thread = owner ? MEM32(owner + 0x1C) : 0u;
    uint32_t offs[4] = {0, q, q * 2u, q * 3u};
    /* Same three arguments the original play pushes: buffer (possibly 0),
     * count 4, and {0, q, 2q, 3q}. The buffer is not AddRef'd. */
    route_publish(object + 4u, thread, 4u, 0, offs, object);
    uint32_t tag = route_tag(object + 4u);
    if (!tag) return;
    sound_pcm_voice_notify(id, 0, tag);
    sound_pcm_voice_notify(id, q, tag);
    sound_pcm_voice_notify(id, q * 2u, tag);
    sound_pcm_voice_notify(id, q * 3u, tag);
    start_key(object, 1, 0);
}

static uint32_t flag_rate_from(uint32_t owner_slot)
{
    uint32_t flag = 0;
    if (owner_slot) flag = MEM32(owner_slot + 0xC);
    return rate_of_flag(flag);
}

void SOUND_OUTPUT_COMMIT(void)
{
    uint32_t object = g_eax, bytes = g_ecx, offset = g_esi;
    if (bytes) commit_span(object, bytes, offset);
    ret_n(0);
}

void SOUND_MANAGER_INIT(void)
{
    uint32_t keep_b = g_ebx, keep_s = g_esi, keep_d = g_edi, keep_p = g_ebp;
    uint32_t self = MEM32(g_esp + 4);
    uint32_t arg0 = MEM32(g_esp + 8);
    uint32_t flag_ptr = g_edx;
    uint32_t ecx_in = g_ecx;
    ensure_hook();
    MEM32(self) = VT_MANAGER;
    MEM32(self + 4) = arg0;
    MEM32(self + 8) = ecx_in;
    MEM32(self + 0xC) = flag_ptr ? MEM32(flag_ptr) : 0u;
    MEM32(self + 0x10) = 0;
    MEM32(self + 0x14) = 0;
    MEM32(self + 0x18) = 0;
    MEM32(self + 0x1C) = 0;
    MEM32(self + 0x24) = make_node();
    MEM32(self + 0x28) = 0;
    MEM32(self + 0x30) = make_node();
    MEM32(self + 0x34) = 0;
    MEM32(self + 0x3C) = 0;
    MEM32(self + 0x40) = 0;
    MEM32(self + 0x44) = 0;
    apply_rate_flag(self, flag_ptr);
    uint32_t heap_n = stream_bytes_for(rate_of_flag(MEM32(self + 0xC))) * 2u;
    g_eax = heap_n;
    uint32_t heap = PLAT_CALL(VA_HEAP_ALLOC, 0, NULL, 0);
    g_ebx = MEM32(self + 0x18);
    PLAT_CALL(VA_HEAP_FREE, 0, NULL, 0);
    MEM32(self + 0x18) = heap;
    uint32_t sz = 0x98u;
    uint32_t thread = PLAT_CALL(VA_OPERATOR_NEW, 1, &sz, 0);
    if (thread) PLAT_CALL(VA_THREAD_CTOR, 1, &thread, 1);
    uint32_t old_th = MEM32(self + 0x1C);
    MEM32(self + 0x1C) = thread;
    if (old_th) {
        PLAT_CALL(VA_THREAD_DTOR, 1, &old_th, 1);
        g_ebx = old_th;
        PLAT_CALL(VA_HEAP_FREE, 0, NULL, 0);
    }
    g_eax = self;
    g_ebx = keep_b; g_esi = keep_s; g_edi = keep_d; g_ebp = keep_p;
    ret_n(0xCu);
}

#ifndef SOUND_PLATFORM_TEST
static void finish_dtor(void (*lifted)(void)) { lifted(); }
#define FINISH_DTOR(sym) finish_dtor(sym)
#else
static void finish_dtor(void) { g_esp += 4u; }
#define FINISH_DTOR(sym) finish_dtor()
#endif

void SOUND_MANAGER_DTOR(void)
{
    uint32_t self = g_ecx;
    if (self) {
        MEM32(self + 0x10) = 0;
        MEM32(self + 0x14) = 0;
    }
    FINISH_DTOR(SOUND_MANAGER_DTOR_LIFTED);
}

void SOUND_STREAM_INIT(void)
{
    uint32_t keep_b = g_ebx, keep_s = g_esi, keep_d = g_edi, keep_p = g_ebp;
    uint32_t obj = MEM32(g_esp + 4);
    uint32_t manager = MEM32(g_esp + 8);
    uint32_t count = MEM32(g_esp + 12);
    uint32_t serial = MEM32(STREAM_SERIAL);
    MEM32(obj + 0x10) = serial;
    MEM32(STREAM_SERIAL) = serial + 1u;
    MEM32(obj) = VT_STREAM;
    MEM32(obj + 4) = VT_STREAM_0;
    MEM32(obj + 8) = VT_STREAM_1;
    MEM32(obj + 0xC) = 0;
    MEM32(obj + 0x14) = manager ? MEM32(manager + 4) : 0u;
    MEM32(obj + 0x18) = 0;
    MEM32(obj + 0x1C) = 0;
    MEM32(obj + 0x20) = count;
    MEM32(obj + 0x24) = 0;
    MEM8(obj + 0x28) = 0;
    MEM8(obj + 0x29) = 0;
    MEM32(obj + 0x2C) = 0;
    MEM32(obj + 0x30) = 0;
    store_f(obj + 0x34, 1.f);
    store_f(obj + 0x38, 1.f);
    store_f(obj + 0x3C, 1.f);
    MEM32(obj + 0x40) = VT_SYNC;
    uint32_t cs_import = MEM32(IMPORT_INIT_CS);
    if (cs_import) {
        uint32_t cs = obj + 0x44u;
        PLAT_CALL(cs_import, 1, &cs, 1);
    }
    g_edi = obj + 8u;
    g_ebx = manager;
    PLAT_CALL(VA_POST_INST, 0, NULL, 0);
    uint32_t owner = MEM32(obj + 0x14);
    uint32_t rate = flag_rate_from(owner ? owner : manager);
    uint32_t voice_bytes = stream_bytes_for(rate);
    uint32_t arr_bytes = count > (UINT32_MAX - 4u) / 0x60u ? UINT32_MAX : count * 0x60u + 4u;
    g_edi = arr_bytes;
    uint32_t arr = PLAT_CALL(VA_ARRAY_NEW, 0, NULL, 0);
    if (arr) {
        MEM32(arr) = count;
        uint32_t dest = arr + 4u;
        uint32_t args[5] = {dest, 0x60u, count, VA_ELEM_CTOR, VA_ELEM_DTOR};
        PLAT_CALL(VA_EH_VECTOR, 5, args, 1);
        MEM32(obj + 0x24) = dest;
        for (uint32_t i = 0; i < count; ++i) {
            g_eax = obj;
            g_esi = dest + i * 0x60u;
            PLAT_CALL(VA_ELEM_INIT, 0, NULL, 0);
        }
    }
    void *pcm = calloc(1, voice_bytes ? voice_bytes : 1u);
    if (!pcm || !bind_pcm(obj, pcm, voice_bytes, rate, 2, 16, 0, 1, -1, 1)) {
        free(pcm);
        plat_reject("stream voice");
    }
    g_eax = obj;
    g_ebx = keep_b; g_esi = keep_s; g_edi = keep_d; g_ebp = keep_p;
    ret_n(0xCu);
}

void SOUND_STREAM_DTOR(void)
{
    uint32_t self = g_ecx;
    close_key(self);
    if (self) MEM32(self + 0x18) = 0;
    FINISH_DTOR(SOUND_STREAM_DTOR_LIFTED);
}

void SOUND_STREAM_CURSOR(void)
{
    uint32_t keep_s = g_esi;
    uint32_t object = g_eax;
    uint32_t result = 0;
    if (object && MEM32(object + 0x1C) != 0u) {
        PLAT_LOCK();
        plat_slot *s = find_key(object);
        uint32_t id = s ? s->id : 0;
        PLAT_UNLOCK();
        uint32_t owner = MEM32(object + 0x14);
        uint32_t rate = flag_rate_from(owner);
        uint32_t size = stream_bytes_for(rate);
        if (id && size) {
            uint32_t play = sound_pcm_voice_cursor(id);
            result = (play + lead_bytes(rate)) % size;
        }
    }
    g_eax = result;
    g_esi = keep_s;
    ret_n(0);
}

void SOUND_STREAM_PLAY(void)
{
    uint32_t keep_b = g_ebx, keep_s = g_esi, keep_d = g_edi, keep_p = g_ebp;
    stream_play(g_esi);
    g_ebx = keep_b; g_esi = keep_s; g_edi = keep_d; g_ebp = keep_p;
    ret_n(0);
}

void SOUND_NOTIFY_REGISTER(void)
{
    uint32_t keep_a = g_eax, keep_b = g_ebx, keep_s = g_esi, keep_d = g_edi, keep_p = g_ebp;
    uint32_t receiver = g_ecx;
    uint32_t thread = g_edx;
    uint32_t buffer = MEM32(g_esp + 4);
    uint32_t count = MEM32(g_esp + 8);
    uint32_t offs = MEM32(g_esp + 12);
    (void)buffer;
    uint32_t stream = receiver >= 4u ? receiver - 4u : 0u;
    route_publish(receiver, thread, count, offs, NULL, stream);
    g_eax = keep_a;
    g_ebx = keep_b;
    g_esi = keep_s;
    g_edi = keep_d;
    g_ebp = keep_p;
    ret_n(0xCu);
}

void SOUND_NOTIFY_POLL(void)
{
    sound_pcm_probe pcm;
    sound_pcm_probe_read(&pcm);
    if (pcm.playing) PLAT_ENSURE();
    uint32_t keep_a = g_eax, keep_b = g_ebx, keep_c = g_ecx, keep_x = g_edx;
    uint32_t keep_s = g_esi, keep_d = g_edi, keep_p = g_ebp;
    uint32_t thread = MEM32(g_esp + 4);
    for (;;) {
        sound_route snap;
        if (!route_take(thread, &snap)) break;
        route_apply(&snap);
    }
    g_eax = keep_a;
    g_ebx = keep_b;
    g_ecx = keep_c;
    g_edx = keep_x;
    g_esi = keep_s;
    g_edi = keep_d;
    g_ebp = keep_p;
    ret_n(4u);
}

static void load_source(uint32_t self, uint32_t manager, uint32_t desc, int stereo)
{
    MEM32(self + 4) = VT_SOUND;
    MEM32(self + 8) = manager;
    MEM32(self + 0xC) = 0;
    MEM32(self + 0x10) = 0;
    MEM32(self + 0x14) = desc;
    MEM32(self) = stereo ? VT_2D : VT_3D;
    MEM32(self + 4) = stereo ? VT_2D_2 : VT_3D_2;
    /* 8 bytes of file header plus one OggVorbis_File (0x2D0). The original
     * loader keeps that object on its stack and passes its address in edx.
     * VA_DECODE does esi = edx + 8 before ov_read. out+0xC is the seekable
     * flag the open writes (1), and using it as edx makes ov_read load
     * [9+0x58] at guest 0x61. */
    uint32_t out = PLAT_ALLOC(0x2D8u);
    if (!out) plat_reject("sound open scratch");
    uint32_t name = 0;
    if (desc && MEM32(desc + 0xC)) name = MEM32(desc + 0xC) + 8u;
    g_ecx = manager;
    g_edx = name;
    PLAT_CALL(VA_FILE_OPEN, 1, &out, 1);
    if (MEM32(out + 0xC) == 0u) plat_reject("missing sound file");
    uint32_t info;
    if (MEM32(out + 0x60) >= 3u) info = MEM32(out + 0x50) + 32u * MEM32(out + 0x68);
    else info = MEM32(out + 0x50);
    uint32_t channels = info ? MEM32(info + 4) : 0u;
    uint32_t want = stereo ? 2u : 1u;
    if (channels != want) plat_reject(stereo ? "2D sound must be stereo" : "3D sound must be mono");
    uint32_t rate = rate_of_flag(manager ? MEM32(manager + 0xC) : 0u);
    if (!info || MEM32(info + 8) != rate) plat_reject("sound rate does not match the bank");
    uint32_t vf = out + 8u;
    uint32_t total_args[2] = {vf, 0xFFFFFFFFu};
    uint32_t samples = PLAT_CALL(VA_PCM_TOTAL, 2, total_args, 0);
    uint32_t bytes = samples * (stereo ? 4u : 2u);
    if (!bytes) plat_reject("empty sound");
    uint32_t dest = PLAT_ALLOC(bytes);
    if (!dest) plat_reject("sound decode buffer");
    uint32_t zero = 0;
    g_eax = bytes;
    g_ecx = dest;
    g_edx = out;
    uint32_t decoded = PLAT_CALL(VA_DECODE, 1, &zero, 1);
    if ((decoded & 0xFFu) == 0u) plat_reject("corrupted sound file");
    PLAT_CALL(VA_FILE_CLOSE, 1, &out, 1);
    void *pcm = malloc(bytes);
    if (!pcm) plat_reject("sound copy");
    memcpy(pcm, GPTR(dest), bytes);
    PLAT_FREE(dest);
    PLAT_FREE(out);
    int event = void_sound_event_for_size(bytes);
    uint32_t flags = stereo ? 0u : 0x10u;
    if (!bind_pcm(self, pcm, bytes, rate, want, 16, flags, 1, event, 0)) {
        free(pcm);
        plat_reject("sound voice");
    }
}

void SOUND_LOAD_3D(void)
{
    uint32_t keep_b = g_ebx, keep_s = g_esi, keep_d = g_edi, keep_p = g_ebp;
    uint32_t self = MEM32(g_esp + 4);
    load_source(self, MEM32(g_esp + 8), MEM32(g_esp + 12), 0);
    g_eax = self;
    g_ebx = keep_b; g_esi = keep_s; g_edi = keep_d; g_ebp = keep_p;
    ret_n(0xCu);
}

void SOUND_LOAD_2D(void)
{
    uint32_t keep_b = g_ebx, keep_s = g_esi, keep_d = g_edi, keep_p = g_ebp;
    uint32_t self = MEM32(g_esp + 4);
    load_source(self, MEM32(g_esp + 8), MEM32(g_esp + 12), 1);
    g_eax = self;
    g_ebx = keep_b; g_esi = keep_s; g_edi = keep_d; g_ebp = keep_p;
    ret_n(0xCu);
}

void SOUND_FX_CLONE(void)
{
    uint32_t out = MEM32(g_esp + 8);
    if (out) MEM32(out) = 0;
    g_eax = out;
    ret_n(8u);
}

static int clone_voice(uint32_t dst, uint32_t src, uint32_t extra_flags)
{
    PLAT_LOCK();
    plat_slot *s = find_key(src);
    if (!s || !s->pcm || !s->bytes) { PLAT_UNLOCK(); return 0; }
    uint32_t bytes = s->bytes, rate = s->rate, channels = s->channels, bits = s->bits;
    uint32_t flags = s->flags | extra_flags;
    int event = s->event;
    void *copy = malloc(bytes);
    if (!copy) { PLAT_UNLOCK(); return 0; }
    memcpy(copy, s->pcm, bytes);
    PLAT_UNLOCK();
    if (!bind_pcm(dst, copy, bytes, rate, channels, bits, flags, 1, event, 0)) {
        free(copy);
        return 0;
    }
    return 1;
}

static void call_base(uint32_t base, uint32_t instance, uint32_t flags, uint32_t source)
{
    uint32_t args[2] = {instance, flags};
    g_ecx = flags;
    g_edx = source;
    PLAT_CALL(base, 2, args, 1);
}

static void after_instance(uint32_t instance, uint32_t extra)
{
    g_edi = instance + 4u;
    g_ebx = extra;
    PLAT_CALL(VA_POST_INST, 0, NULL, 0);
}

void SOUND_INST_3D(void)
{
    uint32_t keep_b = g_ebx, keep_s = g_esi, keep_d = g_edi, keep_p = g_ebp;
    uint32_t flags = g_ecx;
    uint32_t source = g_edx;
    uint32_t instance = MEM32(g_esp + 4);
    uint32_t extra = MEM32(g_esp + 8);
    uint32_t pos = MEM32(g_esp + 12);
    float min_d = load_f(g_esp + 16);
    float max_d = load_f(g_esp + 20);
    call_base(VA_BASE_3D, instance, flags, source);
    if (source) MEM32(source + 0x10) += 1u;
    MEM32(instance) = VT_INST_3D;
    MEM32(instance + 4) = VT_INST_3D_2;
    MEM32(instance + 0x38) = source;
    MEM32(instance + 0x10) = 0;
    MEM32(instance + 0x3C) = 0;
    if (!clone_voice(instance, source, 0x10u)) plat_reject("3D instance clone");
    float x = pos ? load_f(pos) : 0.f;
    float y = pos ? load_f(pos + 4) : 0.f;
    float z = pos ? load_f(pos + 8) : 0.f;
    PLAT_LOCK();
    plat_slot *s = find_key(instance);
    uint32_t id = s ? s->id : 0;
    if (s) {
        s->pos[0] = x; s->pos[1] = y; s->pos[2] = z;
        if (min_d > 0.f) s->min_d = min_d;
        if (max_d > 0.f) s->max_d = max_d;
    }
    PLAT_UNLOCK();
    if (id) sound_pcm_voice_3d(id, x, y, z, min_d > 0.f ? min_d : 1.f, max_d > 0.f ? max_d : 1e9f, 0);
    play_instance(instance);
    after_instance(instance, extra);
    g_eax = instance;
    g_ebx = keep_b; g_esi = keep_s; g_edi = keep_d; g_ebp = keep_p;
    ret_n(0x14u);
}

void SOUND_INST_2D(void)
{
    uint32_t keep_b = g_ebx, keep_s = g_esi, keep_d = g_edi, keep_p = g_ebp;
    uint32_t flags = g_ecx;
    uint32_t source = g_edx;
    uint32_t instance = MEM32(g_esp + 4);
    uint32_t extra = MEM32(g_esp + 8);
    call_base(VA_BASE_2D, instance, flags, source);
    if (source) MEM32(source + 0x10) += 1u;
    MEM32(instance) = VT_INST_2D;
    MEM32(instance + 4) = VT_INST_2D_2;
    MEM32(instance + 0x38) = source;
    MEM32(instance + 0x10) = 0;
    if (!clone_voice(instance, source, 0)) plat_reject("2D instance clone");
    play_instance(instance);
    after_instance(instance, extra);
    g_eax = instance;
    g_ebx = keep_b; g_esi = keep_s; g_edi = keep_d; g_ebp = keep_p;
    ret_n(8u);
}

void SOUND_INST_3D_DTOR(void)
{
    uint32_t self = g_ecx;
    close_key(self);
    if (self) {
        MEM32(self + 0x10) = 0;
        MEM32(self + 0x3C) = 0;
    }
    FINISH_DTOR(SOUND_INST_3D_DTOR_LIFTED);
}

void SOUND_INST_2D_DTOR(void)
{
    uint32_t self = g_ecx;
    close_key(self);
    if (self) MEM32(self + 0x10) = 0;
    FINISH_DTOR(SOUND_INST_2D_DTOR_LIFTED);
}

/* CSoundNormalBase is a template: the 3D and the 2D sounds have a destructor
 * each, and both own a voice. */
void SOUND_SOURCE_DTOR(void)
{
    uint32_t self = g_ecx;
    close_key(self);
    if (self) MEM32(self + 0xC) = 0;
    FINISH_DTOR(SOUND_SOURCE_DTOR_LIFTED);
}

void SOUND_SOURCE_2D_DTOR(void)
{
    uint32_t self = g_ecx;
    close_key(self);
    if (self) MEM32(self + 0xC) = 0;
    FINISH_DTOR(SOUND_SOURCE_2D_DTOR_LIFTED);
}

void SOUND_CHANNEL_VOLUME(void)
{
    uint32_t self = g_ecx;
    float arg = load_f(g_esp + 4);
    if (self) store_f(self + 0x34, arg);
    set_gain(self, arg * (self ? load_f(self + 0x38) : 0.f));
    ret_n(4u);
}

void SOUND_CHANNEL_FREQUENCY(void)
{
    uint32_t self = g_ecx;
    float ratio = load_f(g_esp + 4);
    if (self) store_f(self + 0x3C, ratio);
    uint32_t owner = self ? MEM32(self + 0x14) : 0u;
    uint32_t hz = (uint32_t)((float)flag_rate_from(owner) * ratio);
    PLAT_LOCK();
    plat_slot *s = find_key(self);
    uint32_t id = s ? s->id : 0;
    if (!hz && s) hz = s->rate;
    PLAT_UNLOCK();
    if (id) sound_pcm_voice_frequency(id, hz);
    ret_n(4u);
}

void SOUND_VOICE_VOLUME(void)
{
    uint32_t self = g_ecx;
    float arg = load_f(g_esp + 4);
    if (self) store_f(self + 0x18, arg);
    set_gain(self, arg * (self ? load_f(self + 0x1C) : 0.f));
    ret_n(4u);
}

void SOUND_VOICE_PLAY(void)
{
    play_instance(g_esi);
    ret_n(0);
}

void SOUND_VOICE_HOLD(void)
{
    uint32_t self = g_ecx;
    uint8_t arg = MEM8(g_esp + 4);
    uint32_t inner = self ? MEM32(self + 4) : 0u;
    uint32_t count = inner ? MEM32(inner + 0x14) : 0u;
    if (arg) {
        if (count == 0u) { ret_n(4u); return; }
        count--;
        MEM32(inner + 0x14) = count;
        if (count == 0u) start_key(inner, MEM8(inner + 0x24) != 0, 1);
    } else if (count != 0u) {
        MEM32(inner + 0x14) = count + 1u;
    } else if (inner) {
        stop_key(inner);
        MEM32(inner + 0x14) = 1u;
    }
    ret_n(4u);
}

void SOUND_VOICE_SEEK(void)
{
    uint32_t ms = MEM32(g_esp + 4);
    uint32_t inner = g_ecx ? MEM32(g_ecx + 4) : 0u;
    PLAT_LOCK();
    plat_slot *s = find_key(inner);
    uint32_t id = s ? s->id : 0;
    uint32_t rate = s ? s->rate : 0;
    uint32_t block = (s && s->channels && s->bits) ? s->channels * (s->bits / 8u) : 0;
    PLAT_UNLOCK();
    if (id && rate && block) sound_pcm_voice_position(id, (rate * ms / 1000u) * block);
    ret_n(4u);
}

void SOUND_VOICE_FREQUENCY(void)
{
    uint32_t self = g_ecx;
    float ratio = load_f(g_esp + 4);
    if (self) store_f(self + 32u, ratio);
    uint32_t flag = 0;
    uint32_t a = self ? MEM32(self + 8) : 0u;
    if (a) {
        uint32_t b = MEM32(a + 4);
        if (b) flag = MEM32(b + 12);
    }
    PLAT_LOCK();
    plat_slot *s = find_key(self);
    uint32_t id = s ? s->id : 0;
    uint32_t hz = (uint32_t)((float)rate_of_flag(flag) * ratio);
    if (!hz && s) hz = s->rate;
    PLAT_UNLOCK();
    if (id) sound_pcm_voice_frequency(id, hz);
    ret_n(4u);
}

void SOUND_VOICE_DURATION(void)
{
    PLAT_LOCK();
    plat_slot *s = find_key(g_ecx);
    uint32_t bytes = s ? s->bytes : 0;
    uint32_t block = (s && s->channels && s->bits) ? s->channels * (s->bits / 8u) : 0;
    uint32_t rate = s ? s->rate : 0;
    PLAT_UNLOCK();
    uint32_t per = rate * block;
    g_eax = per ? (1000u * bytes) / per : 0u;
    ret_n(0);
}

void SOUND_VOICE_STATUS(void)
{
    uint32_t inner = g_ecx ? MEM32(g_ecx + 4) : 0u;
    uint32_t result = 0;
    if (inner && MEM32(inner + 0x14) == 0u) {
        if (MEM8(inner + 0x24) != 0) result = 1;
        else {
            PLAT_LOCK();
            plat_slot *s = find_key(inner);
            uint32_t id = s ? s->id : 0;
            PLAT_UNLOCK();
            result = (id && sound_pcm_voice_playing(id)) ? 1u : 0u;
        }
    }
    g_eax = result;
    ret_n(0);
}

void SOUND_LISTENER_SET(void)
{
    uint32_t pos = MEM32(g_esp + 4);
    uint32_t front = MEM32(g_esp + 8);
    uint32_t top = MEM32(g_esp + 12);
    float p[3], f[3], t[3];
    if (pos) memcpy(p, GPTR(pos), 12); else memset(p, 0, sizeof p);
    if (front) memcpy(f, GPTR(front), 12); else memset(f, 0, sizeof f);
    if (top) memcpy(t, GPTR(top), 12); else memset(t, 0, sizeof t);
    memcpy(lis_pos, p, sizeof p);
    memcpy(lis_front, f, sizeof f);
    memcpy(lis_top, t, sizeof t);
    sound_pcm_listener_position(p[0], p[1], p[2]);
    sound_pcm_listener_orientation(f[0], f[1], f[2], t[0], t[1], t[2]);
    ret_n(0xCu);
}

void SOUND_LISTENER_GET(void)
{
    uint32_t out = MEM32(g_esp + 4);
    if (out) memcpy(GPTR(out), lis_pos, 12);
    ret_n(4u);
}

void SOUND_3D_GET_DISTANCE(void)
{
    uint32_t self = g_ecx;
    uint32_t min_out = MEM32(g_esp + 4);
    uint32_t max_out = MEM32(g_esp + 8);
    float min_d = 0.f, max_d = 0.f;
    PLAT_LOCK();
    plat_slot *s = find_key(self);
    if (s) { min_d = s->min_d; max_d = s->max_d; }
    PLAT_UNLOCK();
    if (min_out) store_f(min_out, min_d);
    if (max_out) store_f(max_out, max_d);
    ret_n(8u);
}

void SOUND_3D_SET_POSITION(void)
{
    uint32_t self = g_ecx;
    uint32_t pos = MEM32(g_esp + 4);
    float x = pos ? load_f(pos) : 0.f;
    float y = pos ? load_f(pos + 4) : 0.f;
    float z = pos ? load_f(pos + 8) : 0.f;
    PLAT_LOCK();
    plat_slot *s = find_key(self);
    uint32_t id = s ? s->id : 0;
    float min_d = s ? s->min_d : 1.f;
    float max_d = s ? s->max_d : 1e9f;
    if (s) { s->pos[0] = x; s->pos[1] = y; s->pos[2] = z; }
    PLAT_UNLOCK();
    if (id) sound_pcm_voice_3d(id, x, y, z, min_d, max_d, 0);
    ret_n(4u);
}

void SOUND_3D_GET_POSITION(void)
{
    uint32_t out = MEM32(g_esp + 4);
    float p[3] = {0.f, 0.f, 0.f};
    PLAT_LOCK();
    plat_slot *s = find_key(g_ecx);
    if (s) memcpy(p, s->pos, sizeof p);
    PLAT_UNLOCK();
    if (out) memcpy(GPTR(out), p, 12);
    ret_n(4u);
}

void SOUND_CHANNEL_REFILL(void)
{
    uint32_t keep_b = g_ebx, keep_s = g_esi, keep_d = g_edi, keep_p = g_ebp;
    uint32_t count = g_eax;
    uint32_t channel = g_ecx;
    uint32_t base = MEM32(g_esp + 4);
    uint32_t left = channel ? MEM32(channel + 0x5C) : 0u;
    if (left) {
        left--;
        MEM32(channel + 0x5C) = left;
        if (left) {
            uint32_t dest = base + MEM32(channel + 0x4C);
            if (count && dest) memset(GPTR(dest), 0, count);
        } else {
            MEM32(channel + 0x54) = 1u;
            uint32_t stream = MEM32(channel + 4);
            if (stream && MEM32(stream + 0x1C)) MEM32(stream + 0x1C) -= 1u;
            if (stream && MEM32(stream + 0x1C) == 0u) {
                uint32_t owner = MEM32(stream + 0x14);
                g_ecx = owner ? MEM32(owner + 0x1C) : 0u;
                g_edi = stream + 4u;
                PLAT_CALL(VA_NOTIFY_DROP, 0, NULL, 0);
                route_drop_stream(stream);
                stop_key(stream);
            }
        }
    } else if (channel) {
        uint32_t byte = MEM8(channel + 0x58);
        uint32_t dest = base + MEM32(channel + 0x4C);
        g_eax = count;
        g_ecx = dest;
        g_edx = MEM32(channel + 0x50);
        uint32_t decoded = PLAT_CALL(VA_DECODE, 1, &byte, 1);
        if ((decoded & 0xFFu) == 0u) MEM32(channel + 0x5C) = 3u;
    }
    g_ebx = keep_b; g_esi = keep_s; g_edi = keep_d; g_ebp = keep_p;
    ret_n(4u);
}

void SOUND_CHANNEL_RUN(void)
{
    uint32_t keep_b = g_ebx, keep_s = g_esi, keep_d = g_edi, keep_p = g_ebp;
    uint32_t channel = MEM32(g_esp + 4);
    uint8_t kind = MEM8(g_esp + 8);
    uint32_t window = MEM32(g_esp + 12);
    int active = 1;
    if (kind != 0) {
        uint32_t slot = PLAT_ALLOC(4u);
        g_ecx = channel + 8u;
        g_esi = slot;
        PLAT_CALL(VA_LOCK, 0, NULL, 0);
        uint32_t locked = slot ? MEM32(slot) : 0u;
        if (channel) MEM32(channel + 0x28) -= 1u;
        if (locked) {
            uint32_t vt = MEM32(locked);
            uint32_t fn = vt ? MEM32(vt + 0xC) : 0u;
            if (fn) {
                g_ecx = locked;
                PLAT_CALL(fn, 0, NULL, 1);
            }
        }
        PLAT_FREE(slot);
        if (!channel || MEM32(channel + 0x54) == 0u || MEM32(channel + 0x50) == 0u) active = 0;
    } else if (!channel || MEM32(channel + 0x54) != 0u) {
        if (channel) MEM32(channel + 0x54) += 1u;
        active = 0;
    } else if (MEM32(channel + 0x50) == 0u) {
        active = 0;
    }
    if (active && channel) {
        uint32_t stream = MEM32(channel + 4);
        uint32_t owner = stream ? MEM32(stream + 0x14) : 0u;
        uint32_t quarter = 1600u * flag_rate_from(owner) / 1000u;
        uint32_t phase = stream ? MEM32(stream + 0x30) : 0u;
        uint32_t win_lo = phase * quarter;
        uint32_t win_hi = (phase + 3u) * quarter;
        if (kind == 0) {
            MEM32(channel + 0x54) = 1u;
            if (stream && MEM32(stream + 0x1C)) MEM32(stream + 0x1C) -= 1u;
            if (stream && window >= win_lo && window < win_hi) {
                uint32_t span = win_hi - window;
                uint32_t byte = MEM8(channel + 0x58);
                uint32_t frames = span >> 2;
                uint32_t args[2] = {frames, byte};
                g_eax = MEM32(channel + 0x50);
                PLAT_CALL(VA_CHAN_TAIL, 2, args, 1);
                commit_span(stream, span, window);
            }
            MEM32(channel + 0x5C) = 0;
            if (stream && MEM32(stream + 0x1C) == 0u) {
                uint32_t own = MEM32(stream + 0x14);
                g_ecx = own ? MEM32(own + 0x1C) : 0u;
                g_edi = stream + 4u;
                PLAT_CALL(VA_NOTIFY_DROP, 0, NULL, 0);
                route_drop_stream(stream);
                stop_key(stream);
            }
        } else if (stream) {
            uint32_t hold = MEM32(channel + 0x54);
            hold -= 1u;
            MEM32(channel + 0x54) = hold;
            if (hold == 0u) {
                if (MEM32(stream + 0x1C) != 0u) MEM32(stream + 0x1C) += 1u;
                else {
                    MEM32(stream + 0x1C) = 1u;
                    MEM32(stream + 0x30) = 0;
                    PLAT_LOCK();
                    plat_slot *s = find_key(stream);
                    uint32_t id = s ? s->id : 0;
                    PLAT_UNLOCK();
                    if (id) sound_pcm_voice_position(id, 0);
                }
                if (window >= win_lo && window < win_hi) {
                    uint32_t span = win_hi - window;
                    g_esi = channel;
                    g_ebx = window;
                    PLAT_CALL(VA_CHAN_FILL, 1, &span, 1);
                    commit_span(stream, span, window);
                }
                if (MEM32(stream + 0x1C) == 1u) stream_play(stream);
            }
        }
    }
    g_ebx = keep_b; g_esi = keep_s; g_edi = keep_d; g_ebp = keep_p;
    ret_n(0xCu);
}
