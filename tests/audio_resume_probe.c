#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdarg.h>
#include <string.h>
#include <stdlib.h>
#include <io.h>
#include "../../android/host/sound_pcm.h"
#define access _access
#define F_OK 0
static const char *test_profile;
static const char *void_data_dir(void) { return test_profile; }

typedef struct { int alive, started, disconnected, xruns, size, cap, burst; } AAudioStream;
typedef int AAudioStreamBuilder;
typedef int32_t aaudio_result_t;
typedef int32_t aaudio_usage_t;
typedef int32_t aaudio_content_type_t;
typedef unsigned useconds_t;
typedef int pthread_mutex_t;
typedef int pthread_t;
#define PTHREAD_MUTEX_INITIALIZER 0
#define AAUDIO_OK 0
#define AAUDIO_FORMAT_PCM_I16 1
#define AAUDIO_PERFORMANCE_MODE_NONE 10
#define AAUDIO_PERFORMANCE_MODE_LOW_LATENCY 12
#define AAUDIO_USAGE_GAME 14
#define AAUDIO_CONTENT_TYPE_MUSIC 2
#define AAUDIO_DIRECTION_OUTPUT 0
#define AAUDIO_STREAM_STATE_STARTED 4
#define AAUDIO_STREAM_STATE_PAUSED 6
#define AAUDIO_CALLBACK_RESULT_CONTINUE 0
#define AAUDIO_ERROR_DISCONNECTED (-899)
typedef int32_t aaudio_data_callback_result_t;
typedef int32_t aaudio_stream_state_t;
typedef aaudio_data_callback_result_t (*aaudio_data_cb)(AAudioStream *, void *, void *, int32_t);
typedef void (*aaudio_err_cb)(AAudioStream *, void *, aaudio_result_t);
static aaudio_data_cb saved_data;
static aaudio_err_cb saved_error;
static _Atomic int audio_paused;
static AAudioStream streams[256];
static int creates, closes, writes, sleeps, locked, builder_fail, open_fail, start_fail, write_error, partial;
static int api28_symbols, usage_lookups, content_lookups, usage_calls, content_calls;
static char last_log[256];
void sound_pcm_probe_read(sound_pcm_probe *out) { memset(out, 0, sizeof *out); }
static void pthread_mutex_lock(pthread_mutex_t *lock) { (void)lock; assert(!locked); locked = 1; }
static void pthread_mutex_unlock(pthread_mutex_t *lock) { (void)lock; assert(locked); locked = 0; }
static void usleep(useconds_t us) { assert(!locked && us >= 10000); ++sleeps; }
static void void_log(const char *fmt, ...) {
    va_list ap; va_start(ap, fmt); vsnprintf(last_log, sizeof last_log, fmt, ap); va_end(ap);
}
static aaudio_result_t AAudio_createStreamBuilder(AAudioStreamBuilder **out) {
    static AAudioStreamBuilder builder;
    assert(locked); if (builder_fail) return -1; *out = &builder; return AAUDIO_OK;
}
#define SETTER(name, expected) static void AAudioStreamBuilder_##name(AAudioStreamBuilder *b, int value) { assert(locked && b && value == expected); }
SETTER(setDirection, AAUDIO_DIRECTION_OUTPUT)
SETTER(setFormat, AAUDIO_FORMAT_PCM_I16)
SETTER(setChannelCount, 2)
SETTER(setSampleRate, 48000)
static int last_mode, wanted_cap;
static void AAudioStreamBuilder_setPerformanceMode(AAudioStreamBuilder *b, int value) {
    assert(locked && b && (value == AAUDIO_PERFORMANCE_MODE_LOW_LATENCY || value == AAUDIO_PERFORMANCE_MODE_NONE));
    last_mode = value;
}
static void AAudioStreamBuilder_setBufferCapacityInFrames(AAudioStreamBuilder *b, int32_t frames) {
    assert(locked && b && frames > 0); wanted_cap = frames;
}
static void AAudioStreamBuilder_setDataCallback(AAudioStreamBuilder *b, aaudio_data_cb cb, void *user) {
    assert(locked && b && cb && !user); saved_data = cb;
}
static void AAudioStreamBuilder_setErrorCallback(AAudioStreamBuilder *b, aaudio_err_cb cb, void *user) {
    assert(locked && b && cb && !user); saved_error = cb;
}
static uint32_t void_audio_callback_fill(int16_t *dst, uint32_t frames) {
    for (uint32_t i = 0; i < frames * 2u; ++i) dst[i] = 123;
    return frames;
}
static void void_audio_note_xrun(int32_t count) { (void)count; }
static const char *void_audio_queue_name(void) { return "native-callback"; }
static void AAudioStreamBuilder_setUsage(AAudioStreamBuilder *b, aaudio_usage_t value) {
    assert(locked && b && value == AAUDIO_USAGE_GAME && (api28_symbols & 1)); ++usage_calls;
}
static void AAudioStreamBuilder_setContentType(AAudioStreamBuilder *b, aaudio_content_type_t value) {
    assert(locked && b && value == AAUDIO_CONTENT_TYPE_MUSIC && (api28_symbols & 2)); ++content_calls;
}
#define RTLD_DEFAULT ((void *)0)
static void *dlsym(void *handle, const char *name) {
    assert(locked && handle == RTLD_DEFAULT);
    if (!strcmp(name, "AAudioStreamBuilder_setUsage")) {
        ++usage_lookups; return api28_symbols & 1 ? (void *)AAudioStreamBuilder_setUsage : NULL;
    }
    assert(!strcmp(name, "AAudioStreamBuilder_setContentType"));
    ++content_lookups; return api28_symbols & 2 ? (void *)AAudioStreamBuilder_setContentType : NULL;
}
static void AAudioStreamBuilder_delete(AAudioStreamBuilder *b) { assert(locked && b); }
static aaudio_result_t AAudioStreamBuilder_openStream(AAudioStreamBuilder *b, AAudioStream **out) {
    assert(locked && b); if (open_fail) return -2;
    assert(creates < 256); *out = &streams[creates++]; (*out)->alive = 1;
    (*out)->burst = 192; (*out)->size = 384; (*out)->cap = wanted_cap; return AAUDIO_OK;
}
static int32_t AAudioStream_getBufferSizeInFrames(AAudioStream *s) { assert(s && s->alive); return s->size; }
static int32_t AAudioStream_getBufferCapacityInFrames(AAudioStream *s) { assert(s && s->alive); return s->cap; }
static int32_t AAudioStream_getFramesPerBurst(AAudioStream *s) { assert(s && s->alive); return s->burst; }
static int32_t AAudioStream_setBufferSizeInFrames(AAudioStream *s, int32_t frames) {
    assert(s && s->alive && frames > 0); s->size = frames < s->cap ? frames : s->cap; return s->size;
}
static aaudio_result_t AAudioStream_requestStart(AAudioStream *s) {
    assert(locked && s->alive);
    if (start_fail || s->disconnected) return -899;
    s->started = 1; return AAUDIO_OK;
}
static aaudio_result_t AAudioStream_requestPause(AAudioStream *s) {
    assert(locked && s->alive); s->started = 0; return AAUDIO_OK;
}
static aaudio_result_t AAudioStream_requestStop(AAudioStream *s) {
    assert(locked && s->alive); s->started = 0; return s->disconnected ? -899 : AAUDIO_OK;
}
static aaudio_result_t AAudioStream_close(AAudioStream *s) {
    assert(locked && s->alive); s->alive = 0; ++closes; return AAUDIO_OK;
}
static int32_t AAudioStream_write(AAudioStream *s, const void *frames, int32_t count, int64_t timeout) {
    (void)s; (void)frames; (void)count; (void)timeout;
    ++writes;
    return -1;
}
static aaudio_stream_state_t AAudioStream_getState(AAudioStream *s) {
    assert(s && s->alive);
    return s->started ? AAUDIO_STREAM_STATE_STARTED : AAUDIO_STREAM_STATE_PAUSED;
}
static int32_t AAudioStream_getXRunCount(AAudioStream *s) { assert(s && s->alive); return s->xruns; }

/* PRODUCTION */

int main(int argc, char **argv) {
    assert(argc == 3);
    test_profile = argv[1];
    (void)test_profile;
    api28_symbols = atoi(argv[2]);
    assert(api28_symbols >= 0 && api28_symbols <= 3);
    audio_paused = 1;
    void_audio_backend_ensure();
    assert(creates == 0 && writes == 0 && !stream);
    audio_paused = 0;
    void_audio_backend_ensure();
    assert(creates == 1 && writes == 0 && stream && stream->started && saved_data);
    assert(usage_calls == !!(api28_symbols & 1) && content_calls == !!(api28_symbols & 2));
    int16_t *pcm = (int16_t *)calloc(480000u * 2u, sizeof(int16_t));
    assert(pcm);
    assert(saved_data(stream, NULL, pcm, 480000) == AAUDIO_CALLBACK_RESULT_CONTINUE);
    assert(pcm[0] == 123 && pcm[480000 * 2 - 1] == 123);
    assert(strstr(last_log, "peak 123") && strstr(last_log, "native-callback"));
    assert(writes == 0);
    free(pcm);
    AAudioStream *previous = stream;
    audio_paused = 1;
    void_audio_backend_ensure();
    assert(stream == previous && !stream->started && writes == 0);
    audio_paused = 0;
    void_audio_backend_ensure();
    assert(stream == previous && stream->started && creates == 1);
    saved_error(stream, NULL, AAUDIO_ERROR_DISCONNECTED);
    void_audio_backend_ensure();
    assert(stream && stream != previous && stream->started && creates == closes + 1 && writes == 0);
    open_fail = 1;
    saved_error(stream, NULL, AAUDIO_ERROR_DISCONNECTED);
    void_audio_backend_ensure();
    assert(!stream && creates == closes);
    open_fail = 0;
    start_fail = 1;
    void_audio_backend_ensure();
    assert(!stream && creates == closes);
    start_fail = 0;
    builder_fail = 1;
    void_audio_backend_ensure();
    assert(!stream);
    builder_fail = 0;
    void_audio_backend_ensure();
    assert(stream && stream->started && writes == 0 && !locked);
    assert(last_mode == AAUDIO_PERFORMANCE_MODE_LOW_LATENCY && stream->cap == 4096 && stream->size == 384);
    /* Latency tuning: one burst more per new xrun. */
    int16_t *tune = (int16_t *)calloc(480000u * 2u, sizeof(int16_t));
    assert(tune);
    stream->xruns = 1;
    saved_data(stream, NULL, tune, 192);
    assert(stream->size == 576 && strstr(last_log, "buffer 384 -> 576"));
    /* Underruns still growing at capacity: one reopen without low latency. */
    stream->size = stream->cap;
    stream->xruns = 40;
    saved_data(stream, NULL, tune, 480000);
    assert(strstr(last_log, "reopening without low latency"));
    AAudioStream *tight = stream;
    void_audio_backend_ensure();
    assert(stream && stream != tight && !tight->alive && stream->started && !locked);
    assert(last_mode == AAUDIO_PERFORMANCE_MODE_NONE && stream->cap == 9600 && stream->size == 9600);
    stream->xruns = 400;
    saved_data(stream, NULL, tune, 480000);
    assert(!strstr(last_log, "reopening")); /* relaxed once per process */
    free(tune);
    puts("PASS: latency tuning grows by a burst; relaxed reopen at capacity, once");
    fprintf(stderr, "lookups=%d creates=%d closes=%d\n", usage_lookups, creates, closes);
    fflush(stderr);
    assert(usage_lookups == content_lookups && usage_lookups == creates + 1);
    assert(usage_calls == ((api28_symbols & 1) ? usage_lookups : 0));
    assert(content_calls == ((api28_symbols & 2) ? content_lookups : 0));
    printf("PASS: optional API 28 audio attributes, symbol mask %d\n", api28_symbols);
    puts("PASS: native-callback open, pause, disconnect, no blocking write");
    return 0;
}
