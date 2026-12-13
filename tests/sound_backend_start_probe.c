/* Keep the old probes' guest allocator/imports. The callback, queue, PCM,
 * platform and stream lifecycle all execute their production implementations. */
#include <pthread.h>
#include "void_audio.h"
#define __INTRODUCED_IN(api)
#include <AAudio.h>
#ifdef VOID_RELEASE
#include "release_overrides.h"
#endif
#ifndef NO_PLAY_HOOK
#define SOUND_PLATFORM_TEST_AUDIO
#endif
#define main unused_platform_suite
#include "sound_platform_probe.c"
#undef main
#include "sound_pcm.c"

enum { FRAMES = 8, CLIP = 32, SAMPLE = 517, KEY = 0x1000, OWNER = 0x2000, THREAD = 0x3000 };
static int16_t samples[CLIP * 2], output[FRAMES * 2];
static int opens, closes, callbacks, ensures, streaming;
static int starts, pauses, pending_pause, reject_restart;
static pthread_t controller;
static _Atomic int audio_paused;
static AAudioStream_dataCallback data_cb;
static AAudioStream_errorCallback error_cb;
struct AAudioStreamStruct { aaudio_stream_state_t state; };
struct AAudioStreamBuilderStruct { int unused; };
static AAudioStream devices[2];
static AAudioStreamBuilder builder;

aaudio_result_t AAudio_createStreamBuilder(AAudioStreamBuilder **out)
{
    assert(pthread_equal(controller, pthread_self()));
    *out = &builder;
    return AAUDIO_OK;
}
#define SETTER(fn, type, expect) void AAudioStreamBuilder_##fn(AAudioStreamBuilder *b, type v) \
    { assert(b == &builder && v == (expect)); }
SETTER(setDirection, aaudio_direction_t, AAUDIO_DIRECTION_OUTPUT)
SETTER(setFormat, aaudio_format_t, AAUDIO_FORMAT_PCM_I16)
SETTER(setChannelCount, int32_t, 2)
SETTER(setSampleRate, int32_t, 48000)
SETTER(setPerformanceMode, aaudio_performance_mode_t, AAUDIO_PERFORMANCE_MODE_LOW_LATENCY)
SETTER(setBufferCapacityInFrames, int32_t, 4096)
void AAudioStreamBuilder_setDataCallback(AAudioStreamBuilder *b, AAudioStream_dataCallback cb, void *u)
{ assert(b == &builder && !u); data_cb = cb; }
void AAudioStreamBuilder_setErrorCallback(AAudioStreamBuilder *b, AAudioStream_errorCallback cb, void *u)
{ assert(b == &builder && !u); error_cb = cb; }
aaudio_result_t AAudioStreamBuilder_delete(AAudioStreamBuilder *b)
{ assert(b == &builder); return AAUDIO_OK; }
aaudio_result_t AAudioStreamBuilder_openStream(AAudioStreamBuilder *b, AAudioStream **out)
{
    assert(b == &builder && opens == closes && opens < 2);
    *out = &devices[opens++];
    return AAUDIO_OK;
}
static void *render(void *device)
{
    assert(!pthread_equal(controller, pthread_self()));
    if (streaming && !callbacks) {
        uint32_t id = find_key(KEY)->id, tag = route_tag(KEY + 4);
        assert(tag && voice_of(id)->note_count == 4);
        for (unsigned i = 0; i < 4; ++i) {
            assert(voice_of(id)->note_offset[i] == i * sizeof(samples) / 4);
            assert(voice_of(id)->note_tag[i] == tag);
        }
    }
    memset(output, 0x7f, sizeof output);
    assert(data_cb(device, NULL, output, FRAMES) == AAUDIO_CALLBACK_RESULT_CONTINUE);
    ++callbacks;
    return NULL;
}
static void tick(AAudioStream *device)
{
    pthread_t callback;
    assert(pthread_create(&callback, NULL, render, device) == 0);
    assert(pthread_join(callback, NULL) == 0);
}
aaudio_result_t AAudioStream_requestStart(AAudioStream *s)
{
    assert(pthread_equal(controller, pthread_self()));
    if (reject_restart && s->state == AAUDIO_STREAM_STATE_PAUSING)
        return AAUDIO_ERROR_INVALID_STATE;
    ++starts;
    s->state = AAUDIO_STREAM_STATE_STARTED;
    tick(s);
    return AAUDIO_OK;
}
aaudio_result_t AAudioStream_requestPause(AAudioStream *s)
{
    assert(pthread_equal(controller, pthread_self()));
    ++pauses;
    s->state = pending_pause ? AAUDIO_STREAM_STATE_PAUSING : AAUDIO_STREAM_STATE_PAUSED;
    return AAUDIO_OK;
}
aaudio_result_t AAudioStream_requestStop(AAudioStream *s)
{ s->state = AAUDIO_STREAM_STATE_STOPPED; return AAUDIO_OK; }
aaudio_result_t AAudioStream_close(AAudioStream *s)
{ assert(pthread_equal(controller, pthread_self()) && s == &devices[closes]); ++closes; return AAUDIO_OK; }
aaudio_stream_state_t AAudioStream_getState(AAudioStream *s) { return s->state; }
int32_t AAudioStream_getXRunCount(AAudioStream *s) { (void)s; return 0; }
int32_t AAudioStream_getBufferSizeInFrames(AAudioStream *s)
{ assert(s == &devices[0] || s == &devices[1]); return 384; }
int32_t AAudioStream_getBufferCapacityInFrames(AAudioStream *s)
{ assert(s == &devices[0] || s == &devices[1]); return 4096; }
int32_t AAudioStream_getFramesPerBurst(AAudioStream *s)
{ assert(s == &devices[0] || s == &devices[1]); return 192; }
#define RTLD_DEFAULT NULL
#define dlsym(handle, name) NULL /* API 26 has neither optional API 28 setter */
#define void_audio_backend_ensure device_ensure
#include "android_backend.inc"
#undef void_audio_backend_ensure

void void_audio_backend_ensure(void)
{
    pthread_mutex_t *locks[] = {&pcm_lock, &plat_mu, &route_mu};
    assert(pthread_equal(controller, pthread_self()));
    for (unsigned i = 0; i < 3; ++i) {
        assert(pthread_mutex_trylock(locks[i]) == 0);
        assert(pthread_mutex_unlock(locks[i]) == 0);
    }
    ++ensures;
    device_ensure();
}

/* Only the Android window, ADPF and game clock are stand-ins. Compile the
 * same two JNI functions that GameActivity calls on the UI thread. */
#define JNIEXPORT
#define JNICALL
typedef void JNIEnv;
typedef void *jobject;
typedef unsigned char jboolean;
typedef int ANativeWindow;
static ANativeWindow *window;
static pthread_mutex_t window_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t window_cond = PTHREAD_COND_INITIALIZER;
static uint32_t window_serial, window_acked;
static int clock_frozen;
static void void_clock_freeze(int on) { clock_frozen = on; }
static void port_adpf_block(unsigned reason, int blocked) { (void)reason; (void)blocked; }
static ANativeWindow *ANativeWindow_fromSurface(JNIEnv *env, jobject s) { (void)env; return s; }
static void ANativeWindow_release(ANativeWindow *w) { assert(w); }
#include "android_activity_lifecycle.h"

static void poll_sound(void)
{
    begin();
    MEM32(g_esp + 4) = THREAD;
    SOUND_NOTIFY_POLL();
}

static void expect_block(int first_frame)
{
    for (unsigned i = 0; i < FRAMES * 2; ++i)
        assert(output[i] == (first_frame < 0 ? 0 : samples[first_frame * 2 + i]));
}

static void lifecycle_resume(uint32_t id)
{
    ANativeWindow initial, restored;
    pending_pause = 1;
    Java_org_thevoid_port_GameActivity_nativeSurface(NULL, NULL, &initial);
    Java_org_thevoid_port_GameActivity_nativePause(NULL, NULL, 1);
    assert(clock_frozen);
    /* Reproduce the phone's last few polls on Home. In the reopen case,
     * the guest is idle for the entire lifecycle, including the first pause. */
    if (!reject_restart)
        for (int i = 0; i < 4; ++i) poll_sound();
    Java_org_thevoid_port_GameActivity_nativeSurface(NULL, NULL, NULL);
    assert(!window);
    /* Advance ten seconds of device callback deadlines without guest work.
     * A paused device dispatches none, even with live voices. */
    for (int frame = 0; frame < 10 * 48000; frame += FRAMES) {
        if (stream->state == AAUDIO_STREAM_STATE_STARTED) tick(stream);
        assert(callbacks == 1);
    }
    assert(sound_pcm_voice_cursor(id) == FRAMES * 4);
    assert(sound_pcm_voice_playing(id));
    Java_org_thevoid_port_GameActivity_nativePause(NULL, NULL, 0);
    Java_org_thevoid_port_GameActivity_nativeSurface(NULL, NULL, &restored);
    assert(!clock_frozen && window == &restored);
    assert(starts == 2 && callbacks == 2 && sound_pcm_voice_cursor(id) == FRAMES * 8);
    expect_block(FRAMES);
    assert(pauses == 1 && sound_pcm_voice_playing(id));
    assert(opens == 1 + reject_restart && closes == reject_restart);
    Java_org_thevoid_port_GameActivity_nativePause(NULL, NULL, 0);
    assert(starts == 2 && callbacks == 2);
    printf("PASS JNI lifecycle: pauses=%d starts=%d opens=%d cursor=%u\n",
           pauses, starts, opens, sound_pcm_voice_cursor(id));
}

int main(int argc, char **argv)
{
    assert(argc == 2);
    streaming = !strcmp(argv[1], "stream");
    int resume = !strcmp(argv[1], "resume");
    controller = pthread_self();
    ensure_hook();
    play_voice(KEY);
    begin();
    g_esi = KEY;
    SOUND_STREAM_PLAY();
    poll_sound();
    assert(!ensures && !opens);
    for (unsigned i = 0; i < CLIP * 2; ++i) samples[i] = SAMPLE + i;
    assert(bind_pcm(KEY, samples, sizeof samples, 48000, 2, 16, 0, 0, -1, streaming));
    uint32_t key = KEY;
    if (streaming) {
        MEM32(KEY + 0x14) = OWNER;
        MEM32(OWNER + 0x1C) = THREAD;
        /* Last channel is draining. The retained poller consumes its final
         * notification after this short ring has played once. */
        uint32_t ch = plat_alloc(0x60);
        MEM32(KEY + 0x1C) = MEM32(KEY + 0x20) = 1;
        MEM32(KEY + 0x24) = ch;
        MEM32(ch + 4) = KEY;
        MEM32(ch + 0x5C) = 1;
        begin();
        g_esi = KEY;
        SOUND_STREAM_PLAY();
    } else if (!strcmp(argv[1], "2d") || !strcmp(argv[1], "3d")) {
        if (!strcmp(argv[1], "3d")) key = make_3d(OWNER, KEY, 0, 0, 1, 100);
        else {
            key = plat_alloc(0x80);
            begin();
            g_edx = KEY;
            MEM32(g_esp + 4) = key;
            MEM32(g_esp + 8) = OWNER;
            SOUND_INST_2D();
        }
    } else {
        MEM32(KEY + 0x14) = 1;
        play_voice(KEY);
        assert(!ensures && !opens);
        MEM32(KEY + 0x14) = 0;
        store_f(KEY + 0x18, 1.f);
        store_f(KEY + 0x1C, 1.f);
        audio_paused = resume;
        play_voice(KEY);
    }
    uint32_t id = find_key(key)->id;
    assert(sound_pcm_voice_playing(id));
#ifdef NO_PLAY_HOOK
    audio_paused = 0;
    poll_sound();
    assert(!opens && !callbacks && !sound_pcm_voice_cursor(id));
#else
    assert(ensures == 1);
    if (resume) {
        assert(!opens && !callbacks && !sound_pcm_voice_cursor(id));
        audio_paused = 0;
        poll_sound();
    }
    assert(opens == 1 && callbacks == 1 && sound_pcm_voice_cursor(id) == FRAMES * 4);
    expect_block(0);
    if (!strcmp(argv[1], "static")) {
        int before = ensures;
        play_voice(key);
        assert(before == ensures && callbacks == 1);
    }
    if (streaming) {
        assert(route_pending(KEY + 4) == 1);
        for (int pos = FRAMES; pos < CLIP; pos += FRAMES) {
            tick(stream);
            expect_block(pos);
        }
        assert(route_pending(KEY + 4) == 4 && !sound_pcm_voice_cursor(id));
        poll_sound();
        assert(!MEM32(KEY + 0x1C));
    } else {
        int pos = FRAMES;
        if (!strcmp(argv[1], "static") || !strcmp(argv[1], "2d")) {
            reject_restart = !strcmp(argv[1], "2d");
            lifecycle_resume(id);
            pos += FRAMES;
        }
        if (resume) {
            audio_paused = 1;
            poll_sound();
            tick(stream);
            expect_block(-1);
            assert(sound_pcm_voice_cursor(id) == FRAMES * 4);
            audio_paused = 0;
            poll_sound();
            expect_block(pos);
            pos += FRAMES;
            assert(sound_pcm_voice_cursor(id) == FRAMES * 8);
            error_cb(stream, NULL, AAUDIO_ERROR_DISCONNECTED);
            tick(stream);
            expect_block(-1);
            assert(opens == 1 && !closes && sound_pcm_voice_cursor(id) == FRAMES * 8);
            poll_sound();
            expect_block(pos);
            pos += FRAMES;
            assert(opens == 2 && closes == 1 && sound_pcm_voice_cursor(id) == FRAMES * 12);
        }
        for (; pos < CLIP; pos += FRAMES) {
            assert(sound_pcm_voice_playing(id));
            tick(stream);
            expect_block(pos);
        }
    }
    assert(!sound_pcm_voice_playing(id));
    tick(stream);
    expect_block(-1);
    int before = ensures;
    poll_sound();
    assert(before == ensures);
    int idle_starts = starts;
    Java_org_thevoid_port_GameActivity_nativePause(NULL, NULL, 1);
    Java_org_thevoid_port_GameActivity_nativePause(NULL, NULL, 0);
    assert(starts == idle_starts);
#endif
    assert(!sound_ds_create_attempts && !void_audio_queue_depth() && !void_audio_direct_live());
    return 0;
}
