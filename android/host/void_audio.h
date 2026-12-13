/* PCM queue in front of the AAudio callback. Blocking AAudioStream_write is
 * not on this path. Nothing here calls DirectSound. */
#ifndef VOID_AUDIO_H
#define VOID_AUDIO_H

#include <stddef.h>
#include <stdint.h>

#define VOID_AUDIO_RATE 48000

typedef struct void_audio_probe {
    const char *queue;
    uint32_t mixer_entered;
    uint32_t blocking_writes;
    uint32_t queued_frames;
    uint32_t sample_rate;
    int32_t xruns;
} void_audio_probe;

void void_audio_reset(void);
void void_audio_submit(const int16_t *pcm, uint32_t frames);
/* Stereo int16 at `rate` Hz. 0 or VOID_AUDIO_RATE is already the device rate.
 * A silent span is not queued and does not arm the direct path. */
void void_audio_submit_rate(const int16_t *pcm, uint32_t frames, uint32_t rate);
void void_audio_output(const int16_t *frames, uint32_t count);
/* Copies queued PCM into dst. Returns frames taken from the queue. */
uint32_t void_audio_fill(int16_t *dst, uint32_t frames);
/* What the AAudio callback plays. A playing PCM voice fills dst. Otherwise
 * queued PCM is copied and the shortfall is silence. */
uint32_t void_audio_callback_fill(int16_t *dst, uint32_t frames);
int void_audio_direct_live(void);
void void_audio_probe_read(void_audio_probe *out);
uint32_t void_audio_queue_depth(void);
const char *void_audio_queue_name(void);

void void_audio_note_legacy_mixer(void);
void void_audio_note_blocking_write(void);
void void_audio_note_xrun(int32_t count);

/* Opens the device stream once. Empty where there is no audio device. */
void void_audio_backend_ensure(void);

#endif
