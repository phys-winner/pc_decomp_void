/* Drives Sound.dll's native platform entries. Both editions compile this file;
 * VOID_RELEASE selects the Tension names. No generated image is linked. */
#define SOUND_PLATFORM_TEST
#include <assert.h>
#include <setjmp.h>
#include <stdarg.h>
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

static uint32_t bump = 0x10000u;
static uint32_t file_channels, file_rate, file_samples;
static int16_t fill_sample;
static int open_missing;
static jmp_buf trap_jmp;

#include "sound_platform.c"

void void_log(const char *fmt, ...) { (void)fmt; }

int void_sound_event_for_size(uint32_t bytes)
{
    if (bytes == 1000u) return SOUND_EVENT_ABSORB;
    if (bytes == 2000u) return SOUND_EVENT_DAMAGE;
    return -1;
}

static int played[4];
void void_sound_event_played(int event) { if (event >= 0 && event < 4) played[event]++; }
static int forced_event, forced_n;
int void_sound_event_forced(int event) { return event == forced_event ? forced_n : 0; }
static int harvest_blocked;
void void_touch_harvest_begin(void) { harvest_blocked = 0; }
void void_touch_harvest_stop(void) { harvest_blocked = 1; }
int void_touch_harvest_blocked(void) { return harvest_blocked; }

static int reserved(uint32_t at, uint32_t n)
{
    uint32_t end = at + n;
    if (at < 0x68100u && end > 0x68000u) return 1;
    if (at < 0xCD800u && end > 0xCD000u) return 1;
    return 0;
}

uint32_t plat_alloc(uint32_t size)
{
    uint32_t n = size ? (size + 15u) & ~15u : 16u;
    for (;;) {
        if (bump < 0x68100u && bump + n > 0x68000u) { bump = 0x68100u; continue; }
        if (bump < 0xCD800u && bump + n > 0xCD000u) { bump = 0xCD800u; continue; }
        break;
    }
    if ((void)reserved, bump < 0x10000u || bump + n > 0xE0000u) return 0;
    uint32_t at = bump;
    bump += n;
    memset(guest + at, 0, n);
    return at;
}

void plat_free(uint32_t va) { (void)va; }

void plat_trap(const char *why)
{
    (void)why;
    longjmp(trap_jmp, 1);
}

uint32_t plat_call(uint32_t va, int nargs, const uint32_t *args, int stdcall_pops)
{
    (void)nargs;
    (void)stdcall_pops;
    if (va == VA_FILE_OPEN) {
        if (open_missing) longjmp(trap_jmp, 2);
        uint32_t out = args ? args[0] : 0;
        uint32_t info = plat_alloc(64);
        assert(out && info);
        MEM32(out + 0xC) = 0x4000u;
        MEM32(out + 0x60) = 0;
        MEM32(out + 0x50) = info;
        MEM32(info + 4) = file_channels;
        MEM32(info + 8) = file_rate;
        return 0;
    }
    if (va == VA_PCM_TOTAL) return file_samples;
    if (va == VA_DECODE) {
        uint8_t *dest = (uint8_t *)GPTR(g_ecx);
        for (uint32_t i = 0; i + 1u < g_eax; i += 2u) {
            int16_t s = fill_sample;
            memcpy(dest + i, &s, 2);
        }
        return 1;
    }
    if (va == VA_MIXER) {
        uint32_t dest = args ? args[0] : 0;
        uint8_t *p = (uint8_t *)GPTR(dest);
        for (uint32_t i = 0; i + 1u < g_ecx; i += 2u) {
            int16_t s = 1000;
            memcpy(p + i, &s, 2);
        }
        return 0;
    }
    if (va == VA_HEAP_ALLOC) return plat_alloc(g_eax);
    if (va == VA_OPERATOR_NEW) return plat_alloc(args ? args[0] : 0);
    if (va == VA_ARRAY_NEW) return plat_alloc(g_edi);
    if (va == VA_HEAP_FREE || va == VA_THREAD_CTOR || va == VA_THREAD_DTOR || va == VA_EH_VECTOR ||
        va == VA_ELEM_CTOR || va == VA_ELEM_DTOR || va == VA_ELEM_INIT || va == VA_POST_INST ||
        va == VA_FILE_CLOSE || va == VA_NOTIFY_DROP || va == VA_CHAN_FILL || va == VA_CHAN_TAIL)
        return 0;
    if (va == VA_LOCK) {
        if (g_esi) MEM32(g_esi) = 0;
        return 0;
    }
    if (va == VA_BASE_2D || va == VA_BASE_3D) {
        /* The real base ctor writes the hold/FX bit, the loop bit, unit
         * gains, and the embedded status object at +0x2C whose +4 (this+0x30)
         * points back at the instance. DirectSound's buffer at +0x10 stays 0. */
        uint32_t instance = args ? args[0] : 0;
        uint32_t flags = args && nargs > 1 ? args[1] : 0;
        float one = 1.f;
        if (instance) {
            MEM32(instance + 0x10) = 0;
            MEM32(instance + 0x14) = (flags >> 2) & 1u;
            memcpy(GPTR(instance + 0x18), &one, 4);
            memcpy(GPTR(instance + 0x1C), &one, 4);
            MEM8(instance + 0x24) = (uint8_t)(flags & 1u);
            MEM32(instance + 0x30) = instance;
        }
        return instance;
    }
    fprintf(stderr, "unexpected guest call 0x%08X\n", va);
    abort();
}

static void begin(void)
{
    g_esp = 0xF0000u;
    g_eax = g_ecx = g_edx = g_ebx = g_esi = g_edi = g_ebp = 0;
}

static uint32_t fbits(float v)
{
    uint32_t u;
    memcpy(&u, &v, 4);
    return u;
}

static float fload(uint32_t addr)
{
    float v;
    memcpy(&v, GPTR(addr), 4);
    return v;
}

static uint32_t call_manager(uint32_t initial, uint32_t *flag_word)
{
    uint32_t self = plat_alloc(0x80);
    uint32_t owner = plat_alloc(0x20);
    assert(self && owner);
    MEM32(owner + 0xC) = initial;
    begin();
    MEM32(g_esp + 4) = self;
    MEM32(g_esp + 8) = owner;
    g_edx = owner + 0xC;
    g_ecx = 0x2222u;
    SOUND_MANAGER_INIT();
    assert(g_eax == self);
    assert(MEM32(self) == 0x140B1884u);
    assert(MEM32(self + 0x10) == 0 && MEM32(self + 0x14) == 0);
    assert(MEM32(self + 4) == owner);
    if (flag_word) *flag_word = owner + 0xC;
    return self;
}

static void dtor_manager(uint32_t self)
{
    begin();
    g_ecx = self;
    SOUND_MANAGER_DTOR();
}

static uint32_t load_sound(uint32_t manager, int stereo, uint32_t samples, int16_t sample)
{
    file_channels = stereo ? 2u : 1u;
    file_rate = 22050u;
    file_samples = samples;
    fill_sample = sample;
    uint32_t self = plat_alloc(0x40);
    uint32_t desc = plat_alloc(0x20);
    assert(self && desc);
    MEM32(desc + 0xC) = plat_alloc(16);
    begin();
    MEM32(g_esp + 4) = self;
    MEM32(g_esp + 8) = manager;
    MEM32(g_esp + 12) = desc;
    if (stereo) SOUND_LOAD_2D();
    else SOUND_LOAD_3D();
    assert(g_eax == self);
    assert(MEM32(self + 0xC) == 0);
    return self;
}

static void play_voice(uint32_t self)
{
    begin();
    g_esi = self;
    SOUND_VOICE_PLAY();
}

static void set_volume(uint32_t self, float gain)
{
    begin();
    g_ecx = self;
    MEM32(g_esp + 4) = fbits(gain);
    SOUND_VOICE_VOLUME();
}

static void hold_voice(uint32_t obj, int arg)
{
    assert(MEM32(obj + 0x30) == obj);
    begin();
    g_ecx = obj + 0x2Cu;
    MEM8(g_esp + 4) = (uint8_t)arg;
    SOUND_VOICE_HOLD();
}

static uint32_t make_3d(uint32_t manager, uint32_t source, uint32_t flags, float z, float min_d, float max_d)
{
    float pos[3] = {0.f, 0.f, z};
    uint32_t pp = plat_alloc(16);
    uint32_t inst = plat_alloc(0x80);
    assert(pp && inst);
    memcpy(GPTR(pp), pos, 12);
    begin();
    g_ecx = flags;
    g_edx = source;
    MEM32(g_esp + 4) = inst;
    MEM32(g_esp + 8) = manager;
    MEM32(g_esp + 12) = pp;
    MEM32(g_esp + 16) = fbits(min_d);
    MEM32(g_esp + 20) = fbits(max_d);
    SOUND_INST_3D();
    assert(g_eax == inst);
    assert(MEM32(inst + 0x10) == 0);
    return inst;
}

static void dtor_source(uint32_t self)
{
    begin();
    g_ecx = self;
    /* As in the game: each sound class has its own destructor. */
    if (MEM32(self) == VT_2D) SOUND_SOURCE_2D_DTOR();
    else SOUND_SOURCE_DTOR();
    assert(!find_key(self));
}

static void check_flags(void)
{
    uint32_t word = 0;
    sound_pcm_bind_banks(0, 0);
    uint32_t none = call_manager(0, &word);
    assert(MEM32(none + 0xC) == 0 && MEM32(word) == 0);
    dtor_manager(none);

    sound_pcm_bind_banks(1, 1);
    uint32_t both = call_manager(0, &word);
    assert(MEM32(both + 0xC) == 0 && MEM32(word) == 0);
    dtor_manager(both);

    sound_pcm_bind_banks(0, 1);
    uint32_t only = call_manager(0, &word);
    assert(MEM32(only + 0xC) == 1 && MEM32(word) == 1);
    dtor_manager(only);
    assert(sound_ds_create_attempts == 0);
    puts("PASS rate-flag");
}

static void check_haptics(uint32_t manager)
{
    uint32_t absorb_src = load_sound(manager, 0, 500, 4000);
    uint32_t quiet_src = load_sound(manager, 0, 500, 4000);
    uint32_t damage_src = load_sound(manager, 0, 1000, 4000);
    begin();
    g_ecx = absorb_src;
    SOUND_VOICE_DURATION();
    assert(g_eax == 22u);
    uint32_t absorb = make_3d(manager, absorb_src, 0, 0.f, 1.f, 100.f);
    uint32_t quiet = make_3d(manager, quiet_src, 0, 0.f, 1.f, 100.f);
    uint32_t damage = make_3d(manager, damage_src, 0, 0.f, 1.f, 100.f);
    begin();
    g_ecx = absorb + 0x2Cu;
    SOUND_VOICE_STATUS();
    assert(g_eax == 1u);
    assert(void_sound_event_playing(SOUND_EVENT_ABSORB) == 2);
    assert(void_sound_event_playing(SOUND_EVENT_DAMAGE) == 1);
    set_volume(quiet, 1e-6f);
    assert(void_sound_event_playing(SOUND_EVENT_ABSORB) == 1);
    set_volume(absorb, 1e-6f);
    assert(void_sound_event_playing(SOUND_EVENT_ABSORB) == 0);
    set_volume(absorb, 1.f);
    assert(void_sound_event_playing(SOUND_EVENT_ABSORB) == 1);
    hold_voice(absorb, 0);
    assert(void_sound_event_playing(SOUND_EVENT_ABSORB) == 0);
    forced_event = SOUND_EVENT_ABSORB;
    forced_n = 1;
    assert(void_sound_event_playing(SOUND_EVENT_ABSORB) == 1);
    forced_n = 0;
    assert(void_sound_event_playing(SOUND_EVENT_ABSORB) == 0);
    hold_voice(absorb, 1);
    assert(void_sound_event_playing(SOUND_EVENT_ABSORB) == 1);
    void_touch_harvest_stop();
    assert(void_sound_event_playing(SOUND_EVENT_ABSORB) == 0);
    assert(void_sound_event_playing(SOUND_EVENT_DAMAGE) == 1);
    play_voice(damage);
    assert(void_touch_harvest_blocked());
    play_voice(absorb);
    assert(!void_touch_harvest_blocked());
    assert(void_sound_event_playing(SOUND_EVENT_ABSORB) == 1);
    begin();
    g_ecx = absorb;
    SOUND_INST_3D_DTOR();
    begin();
    g_ecx = quiet;
    SOUND_INST_3D_DTOR();
    begin();
    g_ecx = damage;
    SOUND_INST_3D_DTOR();
    dtor_source(absorb_src);
    dtor_source(quiet_src);
    dtor_source(damage_src);
    assert(void_sound_event_playing(SOUND_EVENT_ABSORB) == 0);
    assert(sound_ds_create_attempts == 0);
    puts("PASS haptics: silence, exhaustion, restart, stop, other events, forced event");
}

static void check_distance(uint32_t manager)
{
    uint32_t source = load_sound(manager, 0, 400, 4000);
    float pos[3];
    uint32_t pp = plat_alloc(16);
    uint32_t inst = make_3d(manager, source, 1u, 0.f, 1.f, 100.f);
    int16_t near_s[2] = {0, 0};
    assert(void_sound_pcm_render(near_s, 1) == 1);
    int near_v = near_s[0] < 0 ? -near_s[0] : near_s[0];
    begin();
    g_ecx = inst;
    SOUND_INST_3D_DTOR();

    uint32_t far = make_3d(manager, source, 1u, 10.f, 1.f, 100.f);
    uint32_t mn = plat_alloc(4), mx = plat_alloc(4), got = plat_alloc(16);
    begin();
    g_ecx = far;
    MEM32(g_esp + 4) = mn;
    MEM32(g_esp + 8) = mx;
    SOUND_3D_GET_DISTANCE();
    assert(fload(mn) == 1.f && fload(mx) == 100.f);
    pos[0] = 0.f; pos[1] = 0.f; pos[2] = 5.f;
    memcpy(GPTR(pp), pos, 12);
    begin();
    g_ecx = far;
    MEM32(g_esp + 4) = pp;
    SOUND_3D_SET_POSITION();
    begin();
    g_ecx = far;
    MEM32(g_esp + 4) = got;
    SOUND_3D_GET_POSITION();
    assert(fload(got) == 0.f && fload(got + 8) == 5.f);
    /* Put it back on the far axis for the level check. */
    pos[2] = 10.f;
    memcpy(GPTR(pp), pos, 12);
    begin();
    g_ecx = far;
    MEM32(g_esp + 4) = pp;
    SOUND_3D_SET_POSITION();
    int16_t far_s[2] = {0, 0};
    assert(void_sound_pcm_render(far_s, 1) == 1);
    int far_v = far_s[0] < 0 ? -far_s[0] : far_s[0];
    assert(near_v > 2000 && far_v > 0 && near_v > far_v * 3);
    begin();
    g_ecx = far;
    SOUND_INST_3D_DTOR();
    dtor_source(source);
    assert(sound_ds_create_attempts == 0);
    puts("PASS distance");
}

static void check_listener(uint32_t manager)
{
    float pos[3] = {1.f, 2.f, 3.f};
    float front[3] = {0.f, 0.f, 1.f};
    float top[3] = {0.f, 1.f, 0.f};
    uint32_t pp = plat_alloc(12), pf = plat_alloc(12), pt = plat_alloc(12), out = plat_alloc(12);
    assert(pp && pf && pt && out);
    memcpy(GPTR(pp), pos, 12);
    memcpy(GPTR(pf), front, 12);
    memcpy(GPTR(pt), top, 12);
    begin();
    g_ecx = manager;
    MEM32(g_esp + 4) = pp;
    MEM32(g_esp + 8) = pf;
    MEM32(g_esp + 12) = pt;
    SOUND_LISTENER_SET();
    begin();
    g_ecx = manager;
    MEM32(g_esp + 4) = out;
    SOUND_LISTENER_GET();
    assert(memcmp(GPTR(out), pos, 12) == 0);
    assert(sound_ds_create_attempts == 0);
    puts("PASS listener");
}

static void check_stream(uint32_t manager)
{
    sound_pcm_probe probe;
    uint32_t stream = plat_alloc(0x80);
    assert(stream);
    begin();
    MEM32(g_esp + 4) = stream;
    MEM32(g_esp + 8) = manager;
    MEM32(g_esp + 12) = 0;
    SOUND_STREAM_INIT();
    assert(g_eax == stream && MEM32(stream + 0x18) == 0);
    sound_pcm_probe_read(&probe);
    assert(probe.voices == 1 && probe.streams == 1 && probe.playing == 0);
    MEM32(stream + 0x1C) = 1;
    begin();
    g_eax = stream;
    g_ecx = 4096u;
    g_esi = 0;
    SOUND_OUTPUT_COMMIT();
    begin();
    g_eax = stream;
    SOUND_STREAM_CURSOR();
    assert(g_eax == 8820u);
    uint32_t held = g_eax;
    begin();
    g_eax = stream;
    SOUND_STREAM_CURSOR();
    assert(g_eax == held);

    uint32_t music = load_sound(manager, 1, 256, 3000);
    uint32_t music_inst = plat_alloc(0x80);
    assert(music_inst);
    begin();
    g_ecx = 0;
    g_edx = music;
    MEM32(g_esp + 4) = music_inst;
    MEM32(g_esp + 8) = manager;
    SOUND_INST_2D();
    assert(g_eax == music_inst && MEM32(music_inst + 0x10) == 0);
    begin();
    g_esi = stream;
    SOUND_STREAM_PLAY();
    int16_t mix[16];
    assert(void_sound_pcm_render(mix, 8) == 1);
    for (int i = 0; i < 16; ++i) assert(mix[i] == 4000);
    begin();
    g_eax = stream;
    SOUND_STREAM_CURSOR();
    uint32_t moved = g_eax;
    assert(moved > 8820u && moved < 8820u + 400u);
    begin();
    g_eax = stream;
    SOUND_STREAM_CURSOR();
    assert(g_eax == moved);
    begin();
    g_ecx = music_inst;
    SOUND_INST_2D_DTOR();
    dtor_source(music);

    int16_t *big = (int16_t *)calloc(20000u * 2u, sizeof(int16_t));
    assert(big && void_sound_pcm_render(big, 20000) == 1);
    free(big);
    int saw0 = 0, sawq = 0;
    uint32_t off = 99;
    while (sound_pcm_take_notify(&off)) {
        if (off == 0u) saw0 = 1;
        if (off == 35280u) sawq = 1;
    }
    assert(saw0 && sawq);
    begin();
    g_ecx = stream;
    SOUND_STREAM_DTOR();
    sound_pcm_probe_read(&probe);
    assert(probe.voices == 0);
    assert(sound_ds_create_attempts == 0);
    puts("PASS stream-mix");
    puts("PASS cursor-pause");
    puts("PASS notify");
}

static void check_seek_frequency(uint32_t manager)
{
    uint32_t source = load_sound(manager, 0, 8000, 4000);
    uint32_t inst = make_3d(manager, source, 0, 0.f, 1.f, 100.f);
    sound_pcm_probe probe;
    int16_t *dump = (int16_t *)calloc(480u * 2u, sizeof(int16_t));
    assert(dump);
    begin();
    g_ebx = 0xA5A5A5A5u;
    g_ecx = inst + 0x2Cu;
    MEM32(g_esp + 4) = 100u;
    uint32_t esp0 = g_esp;
    SOUND_VOICE_SEEK();
    assert(g_esp == esp0 + 8u && g_ebx == 0xA5A5A5A5u);
    sound_pcm_probe_read(&probe);
    assert(probe.cursor == 4410u);
    assert(void_sound_pcm_render(dump, 480) == 1);
    sound_pcm_probe_read(&probe);
    assert(probe.cursor == 4850u);

    begin();
    g_ebx = 0xA5A5A5A5u;
    g_ecx = inst;
    MEM32(g_esp + 4) = fbits(2.f);
    esp0 = g_esp;
    SOUND_VOICE_FREQUENCY();
    assert(g_esp == esp0 + 8u && g_ebx == 0xA5A5A5A5u);
    assert(fload(inst + 32u) == 2.f);
    begin();
    g_ecx = inst + 0x2Cu;
    MEM32(g_esp + 4) = 100u;
    esp0 = g_esp;
    SOUND_VOICE_SEEK();
    assert(g_esp == esp0 + 8u);
    sound_pcm_probe_read(&probe);
    assert(probe.cursor == 4410u);
    assert(void_sound_pcm_render(dump, 480) == 1);
    sound_pcm_probe_read(&probe);
    assert(probe.cursor == 5292u);
    free(dump);
    begin();
    g_ecx = inst;
    SOUND_INST_3D_DTOR();
    dtor_source(source);
    sound_pcm_probe_read(&probe);
    assert(probe.voices == 0);
    assert(sound_ds_create_attempts == 0);
    puts("PASS seek-frequency");
}

static void check_missing(uint32_t manager)
{
    sound_pcm_probe before, after;
    sound_pcm_probe_read(&before);
    uint32_t self = plat_alloc(0x40);
    uint32_t desc = plat_alloc(0x20);
    assert(self && desc);
    open_missing = 1;
    if (setjmp(trap_jmp) == 0) {
        begin();
        MEM32(g_esp + 4) = self;
        MEM32(g_esp + 8) = manager;
        MEM32(g_esp + 12) = desc;
        SOUND_LOAD_3D();
        fprintf(stderr, "missing file returned a source\n");
        exit(1);
    }
    open_missing = 0;
    sound_pcm_probe_read(&after);
    assert(after.voices == before.voices);
    assert(sound_ds_create_attempts == 0);
    puts("PASS missing");
}

static void check_channel(uint32_t manager)
{
    uint32_t channel = plat_alloc(0x60);
    assert(channel);
    MEM32(channel + 4) = manager;
    begin();
    MEM32(g_esp + 4) = channel;
    MEM8(g_esp + 8) = 1;
    MEM32(g_esp + 12) = 0;
    SOUND_CHANNEL_RUN();
    assert(sound_ds_create_attempts == 0);
    uint32_t fx = plat_alloc(4);
    begin();
    MEM32(g_esp + 4) = manager;
    MEM32(g_esp + 8) = fx;
    SOUND_FX_CLONE();
    assert(MEM32(fx) == 0 && g_eax == fx);
    puts("PASS channel-fx");
}

int main(void)
{
#ifdef VOID_RELEASE
    puts("edition=2008");
#else
    puts("edition=2009");
#endif
    sound_ds_create_attempts = 0;
    check_flags();
    sound_pcm_bind_banks(1, 1);
    uint32_t word = 0;
    uint32_t manager = call_manager(0, &word);
    assert(MEM32(manager + 0xC) == 0);
    check_haptics(manager);
    check_distance(manager);
    check_listener(manager);
    check_stream(manager);
    check_missing(manager);
    check_channel(manager);
    check_seek_frequency(manager);
    dtor_manager(manager);
    manager = call_manager(0, &word);
    dtor_manager(manager);
    assert(sound_ds_create_attempts == 0);
    uint32_t err = sound_directsound_create8_guard();
    assert(err == 0x88780078u);
    assert(sound_ds_create_attempts == 1);
    puts("PASS lifetime");
    puts("PASS directsound-absent");
    puts("PASS native-audible");
    return 0;
}
