/* Production sound_platform.c plus sound_pcm.c (linked). The AAudio side is
 * this process's render calls. The retained sound thread is a pthread that
 * waits on the production condition and runs SOUND_NOTIFY_POLL. No second
 * model of the registrar or the pump lives here. */
#define SOUND_PLATFORM_TEST
#include <assert.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint8_t guest[1u << 20];
static uint32_t g_eax, g_ecx, g_edx, g_ebx, g_esi, g_edi, g_ebp, g_esp;
#define ADDR(a) ((uint32_t)(a) & 0xFFFFFu)
#define GPTR(a) (guest + ADDR(a))
#define MEM8(a) (*(uint8_t *)GPTR(a))
#define MEM16(a) (*(uint16_t *)GPTR(a))
#define MEM32(a) (*(uint32_t *)GPTR(a))

#define CHECK(cond) do { if (!(cond)) { fprintf(stderr, "FAIL %d: %s\n", __LINE__, #cond); exit(1); } } while (0)

enum { SERVICE_THREAD = 0xA11u, OTHER_THREAD = 0xB22u };
enum { DECODE_LO = 0x90000u, DECODE_HI = 0xB3000u };

static uint32_t bump = 0x10000u;
static uint32_t alloc_at[512], alloc_sz[512], alloc_n;
static uint32_t free_at[512], free_sz[512], free_n;
static uint32_t decode_calls, mixer_calls;
static pthread_mutex_t guest_mu = PTHREAD_MUTEX_INITIALIZER;
static atomic_int service_run;
static atomic_uint service_polls;
static atomic_int service_esp_bad;
static uint32_t rendered;

#include "sound_platform.c"

#include <time.h>

void void_log(const char *fmt, ...) { (void)fmt; }
int void_sound_event_for_size(uint32_t bytes) { (void)bytes; return -1; }
void void_sound_event_played(int event) { (void)event; }
int void_sound_event_forced(int event) { (void)event; return 0; }
void void_touch_harvest_begin(void) {}
int void_touch_harvest_blocked(void) { return 0; }

static void sleep_ms(unsigned ms)
{
    struct timespec start, now;
    clock_gettime(CLOCK_REALTIME, &start);
    for (;;) {
        clock_gettime(CLOCK_REALTIME, &now);
        int64_t delta = (int64_t)(now.tv_sec - start.tv_sec) * 1000
            + (int64_t)(now.tv_nsec - start.tv_nsec) / 1000000;
        if (delta >= (int64_t)ms) return;
        sched_yield();
    }
}

static int overlaps_reserved(uint32_t at, uint32_t n)
{
    uint32_t end = at + n;
    if (at < 0x68100u && end > 0x68000u) return 1;
    if (at < DECODE_HI && end > DECODE_LO) return 1;
    if (at < 0xCD800u && end > 0xCD000u) return 1;
    return 0;
}

static void remember(uint32_t at, uint32_t n)
{
    if (alloc_n < 512u) {
        alloc_at[alloc_n] = at;
        alloc_sz[alloc_n] = n;
        alloc_n++;
    }
}

uint32_t plat_alloc(uint32_t size)
{
    uint32_t n = size ? (size + 15u) & ~15u : 16u;
    for (uint32_t i = 0; i < free_n; ++i) {
        if (free_sz[i] != n) continue;
        uint32_t at = free_at[i];
        free_at[i] = free_at[free_n - 1u];
        free_sz[i] = free_sz[free_n - 1u];
        free_n--;
        memset(guest + at, 0, n);
        remember(at, n);
        return at;
    }
    for (;;) {
        if (bump < 0x68100u && bump + n > 0x68000u) { bump = 0x68100u; continue; }
        if (bump < DECODE_HI && bump + n > DECODE_LO) { bump = DECODE_HI; continue; }
        if (bump < 0xCD800u && bump + n > 0xCD000u) { bump = 0xCD800u; continue; }
        break;
    }
    if (overlaps_reserved(bump, n) || bump + n > 0xE0000u) {
        fprintf(stderr, "plat_alloc exhausted at %u size %u\n", bump, n);
        return 0;
    }
    uint32_t at = bump;
    bump += n;
    memset(guest + at, 0, n);
    remember(at, n);
    return at;
}

void plat_free(uint32_t va)
{
    if (!va) return;
    for (uint32_t i = 0; i < alloc_n; ++i) {
        if (alloc_at[i] != va) continue;
        if (free_n < 512u) {
            free_at[free_n] = va;
            free_sz[free_n] = alloc_sz[i];
            free_n++;
        }
        alloc_at[i] = alloc_at[alloc_n - 1u];
        alloc_sz[i] = alloc_sz[alloc_n - 1u];
        alloc_n--;
        return;
    }
}

void plat_trap(const char *why)
{
    fprintf(stderr, "plat_trap: %s\n", why ? why : "");
    exit(1);
}

uint32_t plat_call(uint32_t va, int nargs, const uint32_t *args, int stdcall_pops)
{
    (void)nargs;
    (void)stdcall_pops;
    if (va == VA_HEAP_ALLOC) return plat_alloc(g_eax);
    if (va == VA_OPERATOR_NEW) return plat_alloc(args ? args[0] : 0);
    if (va == VA_ARRAY_NEW) return plat_alloc(g_edi);
    if (va == VA_HEAP_FREE || va == VA_THREAD_CTOR || va == VA_THREAD_DTOR || va == VA_EH_VECTOR ||
        va == VA_POST_INST)
        return 0;
    if (va == VA_ELEM_INIT) {
        /* Parent, a nonzero source, and a decode base the refill can add the
         * quarter offset to without leaving the scratch window. */
        MEM32(g_esi + 4) = g_eax;
        MEM32(g_esi + 0x4C) = DECODE_LO;
        MEM32(g_esi + 0x50) = 1u;
        MEM32(g_esi + 0x54) = 0;
        MEM32(g_esi + 0x5C) = 0;
        return 0;
    }
    if (va == VA_DECODE) {
        decode_calls++;
        uint32_t dest = g_ecx;
        uint32_t n = g_eax;
        if (dest < DECODE_LO || n > DECODE_HI - DECODE_LO || dest + n > DECODE_HI) {
            fprintf(stderr, "decode dest 0x%08X bytes %u outside scratch\n", dest, n);
            exit(1);
        }
        return 1;
    }
    if (va == VA_MIXER) {
        mixer_calls++;
        uint32_t dest = args ? args[0] : 0;
        int16_t sample = (int16_t)(1000 + ((g_ebx >> 4) & 0xFFu));
        uint8_t *p = (uint8_t *)GPTR(dest);
        for (uint32_t i = 0; i + 1u < g_ecx; i += 2u) memcpy(p + i, &sample, 2);
        return 0;
    }
    fprintf(stderr, "unexpected guest call 0x%08X\n", va);
    exit(1);
}

static void begin(void)
{
    g_esp = 0xF0000u;
    g_eax = g_ecx = g_edx = g_ebx = g_esi = g_edi = g_ebp = 0;
}

static int16_t canary_of(uint32_t object)
{
    return (int16_t)(1000 + ((object >> 4) & 0xFFu));
}

static int16_t pcm_at(const void *pcm, uint32_t offset)
{
    int16_t s = 0;
    memcpy(&s, (const uint8_t *)pcm + offset, 2);
    return s;
}

static void expect_span(const char *name, const void *pcm, uint32_t off, uint32_t q, int16_t want)
{
    uint32_t at[3] = {off, off + (q / 2u & ~1u), off + q - 2u};
    for (int i = 0; i < 3; ++i) {
        int16_t s = pcm_at(pcm, at[i]);
        if (s != want) {
            fprintf(stderr, "%s quarter %u at %u got %d want %d\n", name, off, at[i], (int)s, (int)want);
            exit(1);
        }
    }
}

static void render_chunk(uint32_t frames)
{
    static int16_t dump[4096 * 2];
    CHECK(frames && frames <= 4096u);
    void_sound_pcm_render(dump, frames);
    rendered += frames;
    sched_yield();
}

static void *service_main(void *arg)
{
    (void)arg;
    while (atomic_load(&service_run)) {
        int ready = route_wait_thread(SERVICE_THREAD, 20);
        if (!atomic_load(&service_run)) break;
        if (!ready) continue;
        pthread_mutex_lock(&guest_mu);
        if (atomic_load(&service_run)) {
            g_esp = 0xF0000u;
            g_eax = g_ebx = g_ecx = g_edx = g_esi = g_edi = g_ebp = 0;
            MEM32(g_esp + 4) = SERVICE_THREAD;
            uint32_t esp0 = g_esp;
            SOUND_NOTIFY_POLL();
            if (g_esp != esp0 + 8u) atomic_store(&service_esp_bad, 1);
            atomic_fetch_add(&service_polls, 1u);
        }
        pthread_mutex_unlock(&guest_mu);
    }
    return NULL;
}

static void wait_drained(uint32_t receiver)
{
    for (int i = 0; i < 4000; ++i) {
        if (route_pending(receiver) == 0u) {
            pthread_mutex_lock(&guest_mu);
            pthread_mutex_unlock(&guest_mu);
            if (route_pending(receiver) == 0u) return;
        }
        sleep_ms(1);
    }
    fprintf(stderr, "drain timeout receiver 0x%08X pending %u polls %u wakes %u\n",
            receiver, route_pending(receiver), atomic_load(&service_polls), route_wakes(receiver));
    exit(1);
}

static uint32_t call_manager(void)
{
    uint32_t self = plat_alloc(0x80);
    uint32_t owner = plat_alloc(0x20);
    CHECK(self && owner);
    MEM32(owner + 0xC) = 0;
    begin();
    MEM32(g_esp + 4) = self;
    MEM32(g_esp + 8) = owner;
    g_edx = owner + 0xC;
    g_ecx = 0x2222u;
    SOUND_MANAGER_INIT();
    CHECK(g_eax == self);
    CHECK(MEM32(self + 4) == owner);
    CHECK(MEM32(self + 0xC) == 0);
    MEM32(owner + 0x1C) = SERVICE_THREAD;
    return self;
}

static uint32_t call_stream(uint32_t manager)
{
    uint32_t stream = plat_alloc(0x80);
    CHECK(stream);
    begin();
    MEM32(g_esp + 4) = stream;
    MEM32(g_esp + 8) = manager;
    MEM32(g_esp + 12) = 1u;
    SOUND_STREAM_INIT();
    CHECK(g_eax == stream);
    CHECK(MEM32(stream + 0x20) == 1u);
    CHECK(MEM32(stream + 0x24) != 0u);
    CHECK(MEM32(stream + 0x30) == 0u);
    MEM32(stream + 0x1C) = 1u;
    plat_slot *slot = find_key(stream);
    CHECK(slot && slot->pcm && slot->bytes == 141120u && slot->rate == 22050u && slot->id);
    return stream;
}

static void play_stream(uint32_t stream)
{
    pthread_mutex_lock(&guest_mu);
    begin();
    g_esi = stream;
    SOUND_STREAM_PLAY();
    pthread_mutex_unlock(&guest_mu);
}

static void check_abi(void)
{
    uint32_t receiver = 0x4100u;
    uint32_t buffer = plat_alloc(16);
    uint32_t vtable = plat_alloc(32);
    uint32_t offs = plat_alloc(16);
    CHECK(buffer && vtable && offs);
    MEM32(vtable) = 0xDEADC0DEu;
    MEM32(vtable + 4) = 0xDEADC0DEu;
    MEM32(vtable + 8) = 0xDEADC0DEu;
    MEM32(buffer) = vtable;
    MEM32(offs) = 11u;
    MEM32(offs + 4) = 22u;
    MEM32(offs + 8) = 33u;
    MEM32(offs + 12) = 44u;
    begin();
    uint32_t esp0 = g_esp;
    g_eax = 0x11111111u;
    g_ebx = 0x22222222u;
    g_ecx = receiver;
    g_edx = OTHER_THREAD;
    g_esi = 0x33333333u;
    g_edi = 0x44444444u;
    g_ebp = 0x55555555u;
    MEM32(g_esp + 4) = buffer;
    MEM32(g_esp + 8) = 4u;
    MEM32(g_esp + 12) = offs;
    SOUND_NOTIFY_REGISTER();
    CHECK(g_esp == esp0 + 16u);
    CHECK(g_eax == 0x11111111u && g_ebx == 0x22222222u);
    CHECK(g_esi == 0x33333333u && g_edi == 0x44444444u && g_ebp == 0x55555555u);
    uint32_t count = 0, got[4] = {0, 0, 0, 0};
    CHECK(route_copy_offsets(receiver, &count, got, 4));
    CHECK(count == 4u);
    CHECK(got[0] == 11u && got[1] == 22u && got[2] == 33u && got[3] == 44u);
    CHECK(sound_ds_create_attempts == 0);

    begin();
    esp0 = g_esp;
    g_eax = 0x11111111u;
    g_ebx = 0x22222222u;
    g_ecx = 0x66666666u;
    g_edx = 0x77777777u;
    g_esi = 0x33333333u;
    g_edi = 0x44444444u;
    g_ebp = 0x55555555u;
    MEM32(g_esp + 4) = OTHER_THREAD;
    SOUND_NOTIFY_POLL();
    CHECK(g_esp == esp0 + 8u);
    CHECK(g_eax == 0x11111111u && g_ebx == 0x22222222u);
    CHECK(g_ecx == 0x66666666u && g_edx == 0x77777777u);
    CHECK(g_esi == 0x33333333u && g_edi == 0x44444444u && g_ebp == 0x55555555u);
    CHECK(sound_ds_create_attempts == 0);
    puts("PASS register-abi");
}

int main(void)
{
    setvbuf(stdout, NULL, _IOLBF, 0);
    sound_ds_create_attempts = 0;
    check_abi();

    uint32_t manager = call_manager();
    uint32_t stream_a = call_stream(manager);
    uint32_t stream_b = call_stream(manager);
    plat_slot *slot_a = find_key(stream_a);
    plat_slot *slot_b = find_key(stream_b);
    CHECK(slot_a && slot_b);
    uint32_t id_a = slot_a->id, id_b = slot_b->id;
    void *pcm_a = slot_a->pcm, *pcm_b = slot_b->pcm;
    const uint32_t q = 35280u;
    int16_t canary_a = canary_of(stream_a);
    int16_t canary_b = canary_of(stream_b);
    CHECK(canary_a != 0 && canary_b != 0 && canary_a != canary_b);
    CHECK(MEM32(MEM32(manager + 4) + 0x1C) == SERVICE_THREAD);

    uint32_t boffs = plat_alloc(16);
    CHECK(boffs);
    MEM32(boffs) = 0;
    MEM32(boffs + 4) = q;
    MEM32(boffs + 8) = q * 2u;
    MEM32(boffs + 12) = q * 3u;
    begin();
    g_ecx = stream_b + 4u;
    g_edx = SERVICE_THREAD;
    MEM32(g_esp + 4) = 0;
    MEM32(g_esp + 8) = 4u;
    MEM32(g_esp + 12) = boffs;
    SOUND_NOTIFY_REGISTER();
    uint32_t bcount = 0, bgot[4] = {0};
    CHECK(route_copy_offsets(stream_b + 4u, &bcount, bgot, 4));
    CHECK(bcount == 4u && bgot[1] == q && bgot[3] == q * 3u);
    CHECK(sound_ds_create_attempts == 0);

    pthread_t service;
    atomic_store(&service_run, 1);
    CHECK(pthread_create(&service, NULL, service_main, NULL) == 0);

    play_stream(stream_a);
    uint32_t acount = 0, agot[4] = {0};
    CHECK(route_copy_offsets(stream_a + 4u, &acount, agot, 4));
    CHECK(acount == 4u && agot[0] == 0u && agot[1] == q && agot[2] == q * 2u && agot[3] == q * 3u);
    CHECK(route_tag(stream_a + 4u) != 0u);
    CHECK(route_tag(stream_a + 4u) != route_tag(stream_b + 4u));

    render_chunk(8);
    wait_drained(stream_a + 4u);
    CHECK(sound_pcm_voice_cursor(id_a) == 12u);
    CHECK(pcm_at(pcm_a, 0) == 0);
    uint32_t held = sound_pcm_voice_cursor(id_a);
    int16_t held_pcm = pcm_at(pcm_a, 0);
    sleep_ms(40);
    CHECK(sound_pcm_voice_cursor(id_a) == held);
    CHECK(pcm_at(pcm_a, 0) == held_pcm);
    CHECK(sound_pcm_voice_playing(id_a) == 1);
    puts("PASS pause-holds");

    uint32_t guard = 0;
    while (sound_pcm_voice_cursor(id_a) <= q * 3u) {
        sound_pcm_probe mid;
        sound_pcm_probe_read(&mid);
        CHECK(mid.loops == 0u);
        render_chunk(4096);
        CHECK(++guard < 40u);
    }
    wait_drained(stream_a + 4u);
    CHECK(sound_pcm_voice_cursor(id_a) > q * 3u);
    CHECK(sound_pcm_voice_cursor(id_a) < 141120u);
    CHECK(route_wakes(stream_a + 4u) == 4u);
    CHECK(route_wakes(stream_b + 4u) == 0u);
    CHECK(route_notes(stream_b + 4u) == 0u);
    CHECK(decode_calls == 3u && mixer_calls == 3u);
    CHECK(atomic_load(&service_polls) >= 1u);
    CHECK(atomic_load(&service_esp_bad) == 0);
    expect_span("a0", pcm_a, 0, q, canary_a);
    expect_span("aq", pcm_a, q, q, canary_a);
    expect_span("a3", pcm_a, q * 3u, q, canary_a);
    expect_span("a2-old", pcm_a, q * 2u, q, 0);
    expect_span("b-quiet", pcm_b, 0, q, 0);
    CHECK(sound_ds_create_attempts == 0);
    puts("PASS quarter-wake");
    puts("PASS refill-1.2s");

    guard = 0;
    for (;;) {
        sound_pcm_probe mid;
        sound_pcm_probe_read(&mid);
        if (mid.loops >= 1u && sound_pcm_voice_cursor(id_a) > 0u) break;
        render_chunk(4096);
        CHECK(++guard < 20u);
    }
    wait_drained(stream_a + 4u);
    expect_span("a2-new", pcm_a, q * 2u, q, canary_a);
    CHECK(route_wakes(stream_a + 4u) >= 5u);
    CHECK(route_wakes(stream_b + 4u) == 0u);
    CHECK(sound_ds_create_attempts == 0);
    puts("PASS refill-1.6s");

    guard = 0;
    for (;;) {
        sound_pcm_probe mid;
        sound_pcm_probe_read(&mid);
        if (mid.loops >= 40u) break;
        render_chunk(4096);
        if ((++guard & 7u) == 0u) wait_drained(stream_a + 4u);
        CHECK(guard < 2000u);
    }
    wait_drained(stream_a + 4u);
    sound_pcm_probe after;
    sound_pcm_probe_read(&after);
    CHECK(after.loops >= 40u);
    CHECK(rendered >= 40u * 76800u);
    CHECK(route_wakes(stream_a + 4u) > 128u);
    CHECK(route_notes(stream_a + 4u) > 128u);
    CHECK(route_notes(stream_a + 4u) == route_wakes(stream_a + 4u));
    CHECK(after.notifies > 128u);
    CHECK(decode_calls > 128u && mixer_calls > 128u);
    CHECK(decode_calls == mixer_calls);
    CHECK(atomic_load(&service_polls) >= 8u);
    CHECK(atomic_load(&service_esp_bad) == 0);
    CHECK(route_notes(stream_b + 4u) == 0u && route_wakes(stream_b + 4u) == 0u);
    expect_span("a-full0", pcm_a, 0, q, canary_a);
    expect_span("a-full1", pcm_a, q, q, canary_a);
    expect_span("a-full2", pcm_a, q * 2u, q, canary_a);
    expect_span("a-full3", pcm_a, q * 3u, q, canary_a);
    expect_span("b-still0", pcm_b, 0, q, 0);
    expect_span("b-still3", pcm_b, q * 3u, q, 0);
    CHECK(sound_ds_create_attempts == 0);
    printf("sustained wakes=%u notes=%u polls=%u decode=%u mixer=%u notifies=%u loops=%u frames=%u\n",
           route_wakes(stream_a + 4u), route_notes(stream_a + 4u), atomic_load(&service_polls),
           decode_calls, mixer_calls, after.notifies, after.loops, rendered);
    puts("PASS sustained-refill");

    uint32_t drained = 0, off = 0;
    while (sound_pcm_take_notify(&off)) drained++;
    CHECK(drained == 64u);
    CHECK(sound_pcm_take_notify(&off) == 0);
    CHECK(route_notes(stream_a + 4u) > 128u);

    play_stream(stream_b);
    guard = 0;
    while (sound_pcm_voice_cursor(id_b) <= q) {
        render_chunk(4096);
        CHECK(++guard < 30u);
    }
    wait_drained(stream_a + 4u);
    wait_drained(stream_b + 4u);
    CHECK(route_notes(stream_b + 4u) == 2u);
    CHECK(route_wakes(stream_b + 4u) == 2u);
    CHECK(route_notes(stream_a + 4u) > 128u);
    expect_span("b-q3", pcm_b, q * 3u, q, canary_b);
    expect_span("b-q0", pcm_b, 0, q, 0);
    expect_span("a-not-b", pcm_a, q * 3u, q, canary_a);
    CHECK(canary_a != canary_b);
    CHECK(sound_ds_create_attempts == 0);
    puts("PASS two-streams");

    wait_drained(stream_a + 4u);
    pthread_mutex_lock(&guest_mu);
    for (int i = 0; i < 24; ++i) {
        begin();
        g_esi = stream_a;
        SOUND_STREAM_PLAY();
    }
    pthread_mutex_unlock(&guest_mu);
    CHECK(route_notes(stream_a + 4u) == 0u);
    guard = 0;
    while (route_notes(stream_a + 4u) == 0u) {
        render_chunk(4096);
        CHECK(++guard < 30u);
    }
    wait_drained(stream_a + 4u);
    CHECK(route_wakes(stream_a + 4u) >= 1u);
    CHECK(route_notes(stream_a + 4u) >= 1u && route_notes(stream_a + 4u) < 64u);
    sound_pcm_probe_read(&after);
    CHECK(after.notifies > 128u);
    CHECK(sound_ds_create_attempts == 0);
    puts("PASS restart-notes");

    uint32_t stale = route_tag(stream_a + 4u);
    CHECK(stale != 0u);
    atomic_store(&service_run, 0);
    route_kick();
    CHECK(pthread_join(service, NULL) == 0);

    pthread_mutex_lock(&guest_mu);
    begin();
    g_ecx = stream_a;
    SOUND_STREAM_DTOR();
    pthread_mutex_unlock(&guest_mu);
    CHECK(route_tag(stream_a + 4u) == 0u);

    stream_a = call_stream(manager);
    slot_a = find_key(stream_a);
    CHECK(slot_a && slot_a->pcm && slot_a->id);
    id_a = slot_a->id;
    pcm_a = slot_a->pcm;
    CHECK(MEM32(MEM32(manager + 4) + 0x1C) == SERVICE_THREAD);
    play_stream(stream_a);
    uint32_t fresh = route_tag(stream_a + 4u);
    CHECK(fresh != 0u && fresh != stale);
    route_signal(stale);
    CHECK(route_pending(stream_a + 4u) == 0u);
    CHECK(route_notes(stream_a + 4u) == 0u);
    atomic_store(&service_run, 1);
    CHECK(pthread_create(&service, NULL, service_main, NULL) == 0);
    sleep_ms(50);
    route_signal(stale);
    sleep_ms(50);
    CHECK(route_pending(stream_a + 4u) == 0u);
    CHECK(route_notes(stream_a + 4u) == 0u);
    CHECK(pcm_at(pcm_a, 0) == 0);
    CHECK(pcm_at(pcm_a, q) == 0);
    CHECK(sound_pcm_voice_cursor(id_a) == 0u);
    atomic_store(&service_run, 0);
    route_kick();
    CHECK(pthread_join(service, NULL) == 0);
    CHECK(pcm_at(pcm_a, 0) == 0);
    CHECK(sound_ds_create_attempts == 0);
    puts("PASS stale-epoch");

    begin();
    g_ecx = stream_a;
    SOUND_STREAM_DTOR();
    begin();
    g_ecx = stream_b;
    SOUND_STREAM_DTOR();
    begin();
    g_ecx = manager;
    SOUND_MANAGER_DTOR();
    CHECK(sound_ds_create_attempts == 0);
    puts("PASS directsound-absent");
    return 0;
}
