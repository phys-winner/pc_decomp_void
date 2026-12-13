/* Native PCM voices for Sound.dll. The AAudio callback mixes these directly.
 * Nothing in this API creates a DirectSound or COM object. A missing asset is
 * a failed read: this code does not upsample or invent PCM. */
#ifndef VOID_SOUND_PCM_H
#define VOID_SOUND_PCM_H

#include <stdint.h>

#define SOUND_PCM_DEVICE_RATE 48000u

typedef struct sound_pcm_probe {
    const char *backend;
    uint32_t com_objects;
    uint32_t voices;
    uint32_t playing;
    uint32_t streams;
    uint32_t loops;
    uint32_t notifies;
    uint32_t stops;
    uint32_t rate;
    uint32_t cursor;
    uint32_t missing_reads;
    int prefer_44100;
} sound_pcm_probe;

void sound_pcm_reset(void);
void sound_pcm_probe_read(sound_pcm_probe *out);

/* 44100 when the caller asked for it, or when the 22050 bank is gone and the
 * 44100 bank is present. 22050 only when the caller asked for it and those
 * files exist. 0 when the requested files are absent. */
uint32_t sound_pcm_select_rate(uint32_t flag, int has_22050, int has_44100);
/* Remember a directory scan. has_* are nonzero when that bank has entries. */
void sound_pcm_bind_banks(int has_22050, int has_44100);
void sound_pcm_query_banks(int *has_22050, int *has_44100);
/* 1 only when the file is actually present. A miss increments missing_reads
 * and does not create a buffer. */
int sound_pcm_accept_read(uint32_t rate, int file_present);

/* Host pointer to interleaved PCM the caller keeps alive until close.
 * Returns 0 when the buffer cannot be a voice. */
uint32_t sound_pcm_voice_open(void *pcm, uint32_t bytes, uint32_t rate,
    uint32_t channels, uint32_t bits, uint32_t flags);
void sound_pcm_voice_close(uint32_t id);
/* 0 when the id is closed. open bumps this, including when it reuses a slot. */
uint32_t sound_pcm_voice_epoch(uint32_t id);
/* PCM lock is held only around the copy or the clear. 0 when id/epoch is stale. */
int sound_pcm_voice_write(uint32_t id, uint32_t epoch, uint32_t offset,
    const void *src, uint32_t bytes);
int sound_pcm_voice_clear(uint32_t id, uint32_t epoch, uint32_t offset, uint32_t bytes);
/* Returns 1 on transition from stopped to playing. */
int sound_pcm_voice_play(uint32_t id, int looping);
void sound_pcm_voice_stop(uint32_t id);
void sound_pcm_voice_volume(uint32_t id, int32_t centibels);
void sound_pcm_voice_pan(uint32_t id, int32_t pan);
void sound_pcm_voice_frequency(uint32_t id, uint32_t hz);
void sound_pcm_voice_position(uint32_t id, uint32_t bytes);
uint32_t sound_pcm_voice_cursor(uint32_t id);
/* Play cursor plus 100 ms, wrapped, at the buffer's own rate. */
uint32_t sound_pcm_write_cursor(uint32_t id);
int sound_pcm_voice_playing(uint32_t id);
void sound_pcm_mark_stream(uint32_t id);
void sound_pcm_voice_clear_notify(uint32_t id);
void sound_pcm_voice_notify(uint32_t id, uint32_t offset, uint32_t tag);
/* Pops one fired offset. 0 when none are waiting. */
int sound_pcm_take_notify(uint32_t *offset);
void sound_pcm_voice_3d(uint32_t id, float x, float y, float z,
    float min_distance, float max_distance, uint32_t mode);
void sound_pcm_listener_position(float x, float y, float z);
void sound_pcm_listener_orientation(float fx, float fy, float fz, float tx, float ty, float tz);
void sound_pcm_listener_distance(float factor);
void sound_pcm_listener_rolloff(float factor);

typedef void (*sound_pcm_hook_fn)(void);
typedef void (*sound_pcm_notify_fn)(uint32_t tag);
void sound_pcm_set_hook(sound_pcm_hook_fn fn);
void sound_pcm_set_notify_fn(sound_pcm_notify_fn fn);

/* Mixes into dst (stereo int16 at SOUND_PCM_DEVICE_RATE). Returns 1 when any
 * voice is playing, including a silent one. Returns 0 when nothing is playing
 * and leaves dst untouched. A playing stream mixes with the other voices. */
int void_sound_pcm_render(int16_t *dst, uint32_t frames);

/* Optional directory scan. The game provides one; tests keep the empty one. */
void sound_pcm_scan_banks(int *has_22050, int *has_44100);

#endif
