#include "void_audio.h"
#include <string.h>

#if !defined(_WIN32)
#include <pthread.h>
static pthread_mutex_t ring_lock = PTHREAD_MUTEX_INITIALIZER;
#define RING_LOCK() pthread_mutex_lock(&ring_lock)
#define RING_UNLOCK() pthread_mutex_unlock(&ring_lock)
#else
#define RING_LOCK() ((void)0)
#define RING_UNLOCK() ((void)0)
#endif

#define RING_CAP (VOID_AUDIO_RATE * 2u)

static int16_t ring[RING_CAP];
static uint32_t ring_read, ring_write, ring_count;
static uint32_t legacy_mixer, blocking_writes;
static int32_t xrun_count;
static int direct_live;
static uint32_t resample_rem, resample_rate;

#if defined(__GNUC__)
__attribute__((weak)) void void_audio_backend_ensure(void) {}
__attribute__((weak)) int void_sound_pcm_render(int16_t *dst, uint32_t frames)
{
    (void)dst; (void)frames; return 0;
}
#else
void void_audio_backend_ensure(void) {}
int void_sound_pcm_render(int16_t *dst, uint32_t frames)
{
    (void)dst; (void)frames; return 0;
}
#endif

void void_audio_reset(void)
{
    RING_LOCK();
    ring_read = ring_write = ring_count = 0;
    legacy_mixer = blocking_writes = 0;
    xrun_count = 0;
    direct_live = 0;
    resample_rem = resample_rate = 0;
    RING_UNLOCK();
}

void void_audio_note_legacy_mixer(void) { ++legacy_mixer; }
void void_audio_note_blocking_write(void) { ++blocking_writes; }
void void_audio_note_xrun(int32_t count) { xrun_count = count; }

void void_audio_submit(const int16_t *pcm, uint32_t frames)
{
    if (!pcm || !frames) return;
    void_audio_backend_ensure();
    RING_LOCK();
    for (uint32_t i = 0; i < frames * 2u; ++i) {
        if (ring_count == RING_CAP) {
            ring_read = (ring_read + 1u) % RING_CAP;
            --ring_count;
        }
        ring[ring_write] = pcm[i];
        ring_write = (ring_write + 1u) % RING_CAP;
        ++ring_count;
    }
    RING_UNLOCK();
}

void void_audio_submit_rate(const int16_t *pcm, uint32_t frames, uint32_t rate)
{
    if (!pcm || !frames) return;
    int live = 0;
    for (uint32_t i = 0; i < frames * 2u; ++i) if (pcm[i]) { live = 1; break; }
    if (!live) return;
    if (!rate || rate == VOID_AUDIO_RATE) {
        direct_live = 1;
        void_audio_submit(pcm, frames);
        return;
    }
    if (rate != resample_rate) { resample_rem = 0; resample_rate = rate; }
    uint64_t span = (uint64_t)frames * VOID_AUDIO_RATE + resample_rem;
    resample_rem = (uint32_t)(span % rate);
    uint32_t out_total = (uint32_t)(span / rate);
    if (!out_total) return;
    direct_live = 1;
    int16_t chunk[256 * 2];
    uint32_t done = 0;
    while (done < out_total) {
        uint32_t n = out_total - done;
        if (n > 256u) n = 256u;
        for (uint32_t i = 0; i < n; ++i) {
            uint64_t at = (uint64_t)(done + i) * rate;
            uint32_t src = (uint32_t)(at / VOID_AUDIO_RATE);
            if (src >= frames) src = frames - 1u;
            uint32_t next = src + 1u < frames ? src + 1u : src;
            int32_t frac = (int32_t)((at % VOID_AUDIO_RATE) * 65536u / VOID_AUDIO_RATE);
            for (int c = 0; c < 2; ++c) {
                int32_t a = pcm[src * 2u + (uint32_t)c];
                int32_t b = pcm[next * 2u + (uint32_t)c];
                chunk[i * 2u + (uint32_t)c] = (int16_t)(a + (((b - a) * frac) >> 16));
            }
        }
        void_audio_submit(chunk, n);
        done += n;
    }
}

void void_audio_output(const int16_t *frames, uint32_t count)
{
    void_audio_submit(frames, count);
}

int void_audio_direct_live(void) { return direct_live; }

uint32_t void_audio_callback_fill(int16_t *dst, uint32_t frames)
{
    if (!dst || !frames) return 0;
    /* Idle (nothing playing) returns 0 and leaves this ring path alone. */
    if (void_sound_pcm_render(dst, frames)) return frames;
    return void_audio_fill(dst, frames);
}

uint32_t void_audio_fill(int16_t *dst, uint32_t frames)
{
    if (!dst || !frames) return 0;
    RING_LOCK();
    uint32_t samples = frames * 2u;
    uint32_t have = ring_count < samples ? ring_count : samples;
    for (uint32_t i = 0; i < have; ++i) {
        dst[i] = ring[ring_read];
        ring_read = (ring_read + 1u) % RING_CAP;
        --ring_count;
    }
    if (have < samples) memset(dst + have, 0, (samples - have) * sizeof(int16_t));
    RING_UNLOCK();
    return have / 2u;
}

uint32_t void_audio_queue_depth(void) { return ring_count / 2u; }
const char *void_audio_queue_name(void) { return "native-callback"; }

void void_audio_probe_read(void_audio_probe *out)
{
    if (!out) return;
    RING_LOCK();
    out->queue = void_audio_queue_name();
    out->mixer_entered = legacy_mixer;
    out->blocking_writes = blocking_writes;
    out->queued_frames = ring_count / 2u;
    out->sample_rate = VOID_AUDIO_RATE;
    out->xruns = xrun_count;
    RING_UNLOCK();
}
