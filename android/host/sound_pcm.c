/* PCM voices mixed on the AAudio thread. No DirectSound object and no COM
 * registration live here. Sound.dll platform entries in sound_platform.c call
 * these ids. A playing stream mixes together with other playing voices. */
#include "sound_pcm.h"
#include <math.h>
#include <string.h>

/* Windows host probes define _WIN32 and skip the mutex. SOUND_PCM_PTHREAD
 * compiles this same lock for those probes. The device build leaves it unset
 * and takes the pthread path because _WIN32 is not defined. */
#if !defined(_WIN32) || defined(SOUND_PCM_PTHREAD)
#include <pthread.h>
static pthread_mutex_t pcm_lock = PTHREAD_MUTEX_INITIALIZER;
#define PCM_LOCK() pthread_mutex_lock(&pcm_lock)
#define PCM_UNLOCK() pthread_mutex_unlock(&pcm_lock)
#else
#define PCM_LOCK() ((void)0)
#define PCM_UNLOCK() ((void)0)
#endif

/* Every loaded sound, playing instance and stream holds one voice, as each held
 * a DirectSound software buffer, which had no count limit. Several locations in
 * one run exceed 256. Loops stop at voice_top / voice_used, not at PCM_MAX. */
#define PCM_MAX 4096u
#define PCM_NOTES 64u
#define PCM_PENDING 64u
#define DSBCAPS_CTRL3D 0x10u

typedef struct pcm_voice {
    int live, playing, looping, stream;
    uint32_t epoch;
    void *pcm;
    uint32_t size, rate, channels, bits, block, frequency, flags;
    int32_t volume, pan;
    uint32_t play_frame, advance_rem, loops;
    float pos[3], min_distance, max_distance;
    uint32_t mode3d;
    uint32_t note_count;
    uint32_t note_offset[PCM_NOTES], note_tag[PCM_NOTES];
} pcm_voice;

static pcm_voice voices[PCM_MAX];
static uint32_t voice_top;   /* one past the highest live voice */
static uint32_t voice_used;  /* one past the highest voice ever opened */
static uint32_t loop_count, notify_count, stop_count, missing_reads;
static int prefer_44100;
static int banks_known, bank_22, bank_44;
static float listener_pos[3];
static float listener_front[3] = {0.f, 0.f, 1.f};
static float listener_top[3] = {0.f, 1.f, 0.f};
static float rolloff = 1.f, distance_factor = 1.f;
static uint32_t pending_off[PCM_PENDING];
static uint32_t pending_n;
static sound_pcm_hook_fn after_render;
static sound_pcm_notify_fn on_notify;

#if defined(__GNUC__)
__attribute__((weak)) void sound_pcm_scan_banks(int *has_22050, int *has_44100)
{
    (void)has_22050; (void)has_44100;
}
#else
void sound_pcm_scan_banks(int *has_22050, int *has_44100)
{
    (void)has_22050; (void)has_44100;
}
#endif

static pcm_voice *voice_of(uint32_t id)
{
    if (!id || id > PCM_MAX) return NULL;
    pcm_voice *v = &voices[id - 1u];
    return v->live ? v : NULL;
}

/* One slot per distinct tag. The count is not capped: the debug offset queue
 * below is. A full take_notify queue must not drop the callback. */
#define PCM_TAG_SLOTS 32u
typedef struct pcm_tag_acc {
    uint32_t tag;
    uint32_t count;
} pcm_tag_acc;

static void queue_note(pcm_voice *v, uint32_t index, pcm_tag_acc *acc, uint32_t *nacc, uint32_t slots)
{
    ++notify_count;
    if (pending_n < PCM_PENDING) pending_off[pending_n++] = v->note_offset[index];
    uint32_t tag = v->note_tag[index];
    if (!tag || !acc || !nacc) return;
    for (uint32_t i = 0; i < *nacc; ++i) {
        if (acc[i].tag == tag) {
            acc[i].count++;
            return;
        }
    }
    if (*nacc < slots) {
        acc[*nacc].tag = tag;
        acc[*nacc].count = 1u;
        (*nacc)++;
    }
}

static void fire_range(pcm_voice *v, uint32_t from, uint32_t to, pcm_tag_acc *acc, uint32_t *nacc, uint32_t slots)
{
    for (uint32_t i = 0; i < v->note_count; ++i) {
        uint32_t off = v->note_offset[i];
        if (off == 0xFFFFFFFFu) continue;
        if (off >= from && off < to) queue_note(v, i, acc, nacc, slots);
    }
}

static int32_t sample_at(const pcm_voice *v, uint32_t frame, uint32_t ch)
{
    uint32_t total = v->block ? v->size / v->block : 0;
    if (!total || !v->pcm) return 0;
    if (v->looping) frame %= total;
    else if (frame >= total) return 0;
    if (ch >= v->channels) ch = 0;
    uint32_t off = frame * v->block + ch * (v->bits / 8u);
    if (off + v->bits / 8u > v->size) return 0;
    const uint8_t *p = (const uint8_t *)v->pcm + off;
    if (v->bits == 16) {
        int16_t s;
        memcpy(&s, p, 2);
        return s;
    }
    return ((int32_t)p[0] - 128) << 8;
}

static int32_t apply_gain(int32_t sample, int32_t scale)
{
    return (int32_t)(((int64_t)sample * scale) >> 16);
}

static void voice_gains(const pcm_voice *v, int32_t *left, int32_t *right)
{
    float vol = v->volume <= -10000 ? 0.f : powf(10.f, (float)v->volume / 2000.f);
    float pan = (float)v->pan / 10000.f;
    float gl = vol * (pan > 0.f ? powf(10.f, -pan * 5.f) : 1.f);
    float gr = vol * (pan < 0.f ? powf(10.f, pan * 5.f) : 1.f);
    if ((v->flags & DSBCAPS_CTRL3D) && v->mode3d != 2u) {
        float d[3], dist = 0.f;
        for (int k = 0; k < 3; ++k) {
            d[k] = v->mode3d == 1u ? v->pos[k] : v->pos[k] - listener_pos[k];
            dist += d[k] * d[k];
        }
        dist = sqrtf(dist) * distance_factor;
        float atten = 1.f;
        if (dist > v->min_distance && v->min_distance > 0.f) {
            float dd = dist > v->max_distance ? v->max_distance : dist;
            atten = v->min_distance / (v->min_distance + rolloff * (dd - v->min_distance));
        }
        float rightv[3] = {
            listener_top[1] * listener_front[2] - listener_top[2] * listener_front[1],
            listener_top[2] * listener_front[0] - listener_top[0] * listener_front[2],
            listener_top[0] * listener_front[1] - listener_top[1] * listener_front[0]};
        float side = 0.f;
        float dist_units = distance_factor > 0.f ? dist / distance_factor : dist;
        if (dist_units > 0.0001f)
            side = (d[0] * rightv[0] + d[1] * rightv[1] + d[2] * rightv[2]) / dist_units;
        gl *= atten * (side > 0.f ? 1.f - 0.5f * side : 1.f);
        gr *= atten * (side < 0.f ? 1.f + 0.5f * side : 1.f);
    }
    *left = gl >= 1.f ? 65536 : gl <= 0.f ? 0 : (int32_t)(gl * 65536.f);
    *right = gr >= 1.f ? 65536 : gr <= 0.f ? 0 : (int32_t)(gr * 65536.f);
}

static void advance_voice(pcm_voice *v, uint32_t frames, pcm_tag_acc *acc, uint32_t *nacc, uint32_t slots)
{
    uint32_t total = v->block ? v->size / v->block : 0;
    uint32_t freq = v->frequency ? v->frequency : v->rate;
    if (!total || !freq || !frames) return;
    uint32_t start = v->play_frame;
    uint64_t num = (uint64_t)frames * freq + v->advance_rem;
    uint32_t consumed = (uint32_t)(num / SOUND_PCM_DEVICE_RATE);
    v->advance_rem = (uint32_t)(num % SOUND_PCM_DEVICE_RATE);
    uint32_t from = start * v->block;
    uint32_t left = consumed * v->block;
    uint32_t pos = from;
    while (left && v->size) {
        uint32_t room = v->size - pos;
        uint32_t step = left < room ? left : room;
        fire_range(v, pos, pos + step, acc, nacc, slots);
        left -= step;
        if (step < room) break;
        if (!v->looping) break;
        pos = 0;
    }
    if (!v->looping && start + consumed >= total) {
        v->playing = 0;
        v->play_frame = 0;
        v->advance_rem = 0;
        ++stop_count;
        for (uint32_t i = 0; i < v->note_count; ++i)
            if (v->note_offset[i] == 0xFFFFFFFFu) queue_note(v, i, acc, nacc, slots);
        return;
    }
    if (v->looping && total) {
        v->loops += (start + consumed) / total;
        loop_count += (start + consumed) / total;
        v->play_frame = (start + consumed) % total;
    } else {
        v->play_frame = start + consumed;
        if (v->play_frame > total) v->play_frame = total;
    }
}

void sound_pcm_reset(void)
{
    PCM_LOCK();
    for (uint32_t i = 0; i < voice_used; ++i) {
        uint32_t next = voices[i].epoch + 1u;
        memset(&voices[i], 0, sizeof voices[i]);
        voices[i].epoch = next ? next : 1u;
    }
    voice_top = 0;
    loop_count = notify_count = stop_count = missing_reads = 0;
    prefer_44100 = 0;
    pending_n = 0;
    listener_pos[0] = listener_pos[1] = listener_pos[2] = 0.f;
    listener_front[0] = 0.f; listener_front[1] = 0.f; listener_front[2] = 1.f;
    listener_top[0] = 0.f; listener_top[1] = 1.f; listener_top[2] = 0.f;
    rolloff = 1.f;
    distance_factor = 1.f;
    PCM_UNLOCK();
}

void sound_pcm_probe_read(sound_pcm_probe *out)
{
    if (!out) return;
    memset(out, 0, sizeof *out);
    PCM_LOCK();
    out->backend = "pcm-voices";
    out->com_objects = 0;
    out->rate = SOUND_PCM_DEVICE_RATE;
    out->loops = loop_count;
    out->notifies = notify_count;
    out->stops = stop_count;
    out->missing_reads = missing_reads;
    out->prefer_44100 = prefer_44100;
    for (uint32_t i = 0; i < voice_top; ++i) {
        if (!voices[i].live) continue;
        ++out->voices;
        if (voices[i].stream) ++out->streams;
        if (!voices[i].playing) continue;
        ++out->playing;
        if (!out->cursor) out->cursor = voices[i].play_frame * voices[i].block;
    }
    PCM_UNLOCK();
}

uint32_t sound_pcm_select_rate(uint32_t flag, int has_22050, int has_44100)
{
    if (flag) return has_44100 ? 44100u : 0u;
    if (has_22050) return 22050u;
    if (has_44100) return 44100u;
    return 0;
}

void sound_pcm_bind_banks(int has_22050, int has_44100)
{
    PCM_LOCK();
    bank_22 = has_22050 ? 1 : 0;
    bank_44 = has_44100 ? 1 : 0;
    banks_known = 1;
    if (!bank_22 && bank_44) prefer_44100 = 1;
    PCM_UNLOCK();
}

void sound_pcm_query_banks(int *has_22050, int *has_44100)
{
    PCM_LOCK();
    int known = banks_known;
    PCM_UNLOCK();
    if (!known) {
        int a = 0, b = 0;
        sound_pcm_scan_banks(&a, &b);
        PCM_LOCK();
        if (!banks_known) {
            bank_22 = a ? 1 : 0;
            bank_44 = b ? 1 : 0;
            banks_known = 1;
            if (!bank_22 && bank_44) prefer_44100 = 1;
        }
        PCM_UNLOCK();
    }
    PCM_LOCK();
    if (has_22050) *has_22050 = bank_22;
    if (has_44100) *has_44100 = bank_44;
    PCM_UNLOCK();
}

int sound_pcm_accept_read(uint32_t rate, int file_present)
{
    if (file_present && (rate == 22050u || rate == 44100u || rate == SOUND_PCM_DEVICE_RATE)) return 1;
    PCM_LOCK();
    if (!file_present) ++missing_reads;
    PCM_UNLOCK();
    return 0;
}

uint32_t sound_pcm_voice_open(void *pcm, uint32_t bytes, uint32_t rate,
    uint32_t channels, uint32_t bits, uint32_t flags)
{
    if (!pcm || !bytes || !rate || !channels || (bits != 8 && bits != 16)) return 0;
    uint32_t block = channels * (bits / 8u);
    if (!block || bytes < block) return 0;
    PCM_LOCK();
    uint32_t slot = 0;
    for (uint32_t i = 0; i < PCM_MAX; ++i) if (!voices[i].live) { slot = i + 1u; break; }
    if (!slot) { PCM_UNLOCK(); return 0; }
    if (slot > voice_top) voice_top = slot;
    if (slot > voice_used) voice_used = slot;
    pcm_voice *v = &voices[slot - 1u];
    uint32_t epoch = v->epoch + 1u;
    if (!epoch) epoch = 1u;
    memset(v, 0, sizeof *v);
    v->epoch = epoch;
    v->live = 1;
    v->pcm = pcm;
    v->size = bytes - bytes % block;
    v->rate = rate;
    v->channels = channels;
    v->bits = bits;
    v->block = block;
    v->frequency = rate;
    v->flags = flags;
    v->min_distance = 1.f;
    v->max_distance = 1e9f;
    PCM_UNLOCK();
    return slot;
}

void sound_pcm_voice_close(uint32_t id)
{
    PCM_LOCK();
    if (id && id <= PCM_MAX) {
        voices[id - 1u].live = 0;
        voices[id - 1u].playing = 0;
        voices[id - 1u].pcm = NULL;
        while (voice_top && !voices[voice_top - 1u].live) --voice_top;
    }
    PCM_UNLOCK();
}

uint32_t sound_pcm_voice_epoch(uint32_t id)
{
    if (!id || id > PCM_MAX) return 0;
    PCM_LOCK();
    pcm_voice *v = &voices[id - 1u];
    uint32_t epoch = v->live ? v->epoch : 0u;
    PCM_UNLOCK();
    return epoch;
}

/* The lock covers only the bytes. Callers mix, decode and wait outside it.
 * A closed voice stays dead until open bumps epoch, so a stale id cannot
 * write a buffer that close already dropped or that open reused. */
static int commit_voice(uint32_t id, uint32_t epoch, uint32_t offset,
    const void *src, uint32_t bytes, int clear)
{
    if (!id || id > PCM_MAX || !epoch || !bytes || (!clear && !src)) return 0;
    PCM_LOCK();
    pcm_voice *v = &voices[id - 1u];
    int ok = 0;
    if (v->live && v->epoch == epoch && v->pcm && v->size) {
        uint8_t *dest = (uint8_t *)v->pcm;
        uint32_t at = offset % v->size;
        uint32_t left = bytes;
        uint32_t from = 0;
        while (left) {
            uint32_t room = v->size - at;
            uint32_t step = left < room ? left : room;
            if (clear) memset(dest + at, 0, step);
            else memcpy(dest + at, (const uint8_t *)src + from, step);
            from += step;
            left -= step;
            at = 0;
        }
        ok = 1;
    }
    PCM_UNLOCK();
    return ok;
}

int sound_pcm_voice_write(uint32_t id, uint32_t epoch, uint32_t offset,
    const void *src, uint32_t bytes)
{
    return commit_voice(id, epoch, offset, src, bytes, 0);
}

int sound_pcm_voice_clear(uint32_t id, uint32_t epoch, uint32_t offset, uint32_t bytes)
{
    return commit_voice(id, epoch, offset, NULL, bytes, 1);
}

int sound_pcm_voice_play(uint32_t id, int looping)
{
    PCM_LOCK();
    pcm_voice *v = voice_of(id);
    int started = v && !v->playing;
    if (v) { v->playing = 1; v->looping = looping ? 1 : 0; }
    PCM_UNLOCK();
    return started;
}

void sound_pcm_voice_stop(uint32_t id)
{
    sound_pcm_notify_fn fn = NULL;
    uint32_t tags[PCM_NOTES];
    uint32_t ntags = 0;
    PCM_LOCK();
    pcm_voice *v = voice_of(id);
    if (v && v->playing) {
        v->playing = 0;
        ++stop_count;
        for (uint32_t i = 0; i < v->note_count; ++i) {
            if (v->note_offset[i] != 0xFFFFFFFFu) continue;
            ++notify_count;
            if (pending_n < PCM_PENDING) pending_off[pending_n++] = 0xFFFFFFFFu;
            if (ntags < PCM_NOTES) tags[ntags++] = v->note_tag[i];
        }
        fn = on_notify;
    }
    PCM_UNLOCK();
    if (fn) for (uint32_t i = 0; i < ntags; ++i) if (tags[i]) fn(tags[i]);
}

void sound_pcm_voice_volume(uint32_t id, int32_t centibels)
{
    PCM_LOCK();
    pcm_voice *v = voice_of(id);
    if (v) v->volume = centibels;
    PCM_UNLOCK();
}

void sound_pcm_voice_pan(uint32_t id, int32_t pan)
{
    PCM_LOCK();
    pcm_voice *v = voice_of(id);
    if (v) v->pan = pan;
    PCM_UNLOCK();
}

void sound_pcm_voice_frequency(uint32_t id, uint32_t hz)
{
    PCM_LOCK();
    pcm_voice *v = voice_of(id);
    if (v) v->frequency = hz ? hz : v->rate;
    PCM_UNLOCK();
}

void sound_pcm_voice_position(uint32_t id, uint32_t bytes)
{
    PCM_LOCK();
    pcm_voice *v = voice_of(id);
    if (v && v->block && v->size) {
        uint32_t aligned = (bytes % v->size) / v->block * v->block;
        v->play_frame = aligned / v->block;
        v->advance_rem = 0;
    }
    PCM_UNLOCK();
}

uint32_t sound_pcm_voice_cursor(uint32_t id)
{
    PCM_LOCK();
    pcm_voice *v = voice_of(id);
    uint32_t pos = v && v->block ? v->play_frame * v->block : 0;
    PCM_UNLOCK();
    return pos;
}

uint32_t sound_pcm_write_cursor(uint32_t id)
{
    PCM_LOCK();
    pcm_voice *v = voice_of(id);
    uint32_t pos = 0;
    if (v && v->size && v->block) {
        uint32_t play = v->play_frame * v->block;
        uint32_t ahead = v->block * (100u * v->rate / 1000u);
        pos = (play + ahead) % v->size;
    }
    PCM_UNLOCK();
    return pos;
}

int sound_pcm_voice_playing(uint32_t id)
{
    PCM_LOCK();
    pcm_voice *v = voice_of(id);
    int playing = v && v->playing;
    PCM_UNLOCK();
    return playing;
}

void sound_pcm_mark_stream(uint32_t id)
{
    PCM_LOCK();
    pcm_voice *v = voice_of(id);
    if (v) v->stream = 1;
    PCM_UNLOCK();
}

void sound_pcm_voice_clear_notify(uint32_t id)
{
    PCM_LOCK();
    pcm_voice *v = voice_of(id);
    if (v) v->note_count = 0;
    PCM_UNLOCK();
}

void sound_pcm_voice_notify(uint32_t id, uint32_t offset, uint32_t tag)
{
    PCM_LOCK();
    pcm_voice *v = voice_of(id);
    if (v && v->note_count < PCM_NOTES) {
        v->note_offset[v->note_count] = offset;
        v->note_tag[v->note_count] = tag;
        ++v->note_count;
    }
    PCM_UNLOCK();
}

int sound_pcm_take_notify(uint32_t *offset)
{
    PCM_LOCK();
    if (!pending_n) { PCM_UNLOCK(); return 0; }
    if (offset) *offset = pending_off[0];
    memmove(pending_off, pending_off + 1, (pending_n - 1u) * sizeof pending_off[0]);
    --pending_n;
    PCM_UNLOCK();
    return 1;
}

void sound_pcm_voice_3d(uint32_t id, float x, float y, float z,
    float min_distance, float max_distance, uint32_t mode)
{
    PCM_LOCK();
    pcm_voice *v = voice_of(id);
    if (v) {
        v->pos[0] = x; v->pos[1] = y; v->pos[2] = z;
        if (min_distance > 0.f) v->min_distance = min_distance;
        if (max_distance > 0.f) v->max_distance = max_distance;
        v->mode3d = mode;
    }
    PCM_UNLOCK();
}

void sound_pcm_listener_position(float x, float y, float z)
{
    PCM_LOCK();
    listener_pos[0] = x; listener_pos[1] = y; listener_pos[2] = z;
    PCM_UNLOCK();
}

void sound_pcm_listener_orientation(float fx, float fy, float fz, float tx, float ty, float tz)
{
    PCM_LOCK();
    listener_front[0] = fx; listener_front[1] = fy; listener_front[2] = fz;
    listener_top[0] = tx; listener_top[1] = ty; listener_top[2] = tz;
    PCM_UNLOCK();
}

void sound_pcm_listener_distance(float factor)
{
    PCM_LOCK();
    distance_factor = factor;
    PCM_UNLOCK();
}

void sound_pcm_listener_rolloff(float factor)
{
    PCM_LOCK();
    rolloff = factor;
    PCM_UNLOCK();
}

void sound_pcm_set_hook(sound_pcm_hook_fn fn)
{
    PCM_LOCK();
    after_render = fn;
    PCM_UNLOCK();
}

void sound_pcm_set_notify_fn(sound_pcm_notify_fn fn)
{
    PCM_LOCK();
    on_notify = fn;
    PCM_UNLOCK();
}

int void_sound_pcm_render(int16_t *dst, uint32_t frames)
{
    if (!dst || !frames) return 0;
    pcm_tag_acc fired[PCM_TAG_SLOTS];
    uint32_t nfired = 0;
    int active = 0;
    PCM_LOCK();
    for (uint32_t i = 0; i < voice_top; ++i) {
        if (voices[i].live && voices[i].playing) active = 1;
    }
    if (!active) { PCM_UNLOCK(); return 0; }
    memset(dst, 0, (size_t)frames * 2u * sizeof(int16_t));
    for (uint32_t n = 0; n < frames; ) {
        uint32_t chunk = frames - n;
        if (chunk > 128u) chunk = 128u;
        int32_t mix[128 * 2];
        memset(mix, 0, sizeof mix);
        for (uint32_t vi = 0; vi < voice_top; ++vi) {
            pcm_voice *v = &voices[vi];
            if (!v->live || !v->playing) continue;
            int audible = 1;
            int32_t gl = 0, gr = 0;
            if (audible) voice_gains(v, &gl, &gr);
            uint32_t freq = v->frequency ? v->frequency : v->rate;
            uint32_t start = v->play_frame;
            uint32_t rem = v->advance_rem;
            uint32_t total = v->block ? v->size / v->block : 0;
            if (audible && total && freq && (gl || gr)) {
                for (uint32_t i = 0; i < chunk; ++i) {
                    uint64_t at = (uint64_t)i * freq + rem;
                    uint32_t src = start + (uint32_t)(at / SOUND_PCM_DEVICE_RATE);
                    uint32_t frac = (uint32_t)((at % SOUND_PCM_DEVICE_RATE) * 65536u / SOUND_PCM_DEVICE_RATE);
                    if (!v->looping && src >= total) break;
                    uint32_t s0 = v->looping ? src % total : src;
                    uint32_t s1 = s0 + 1u;
                    if (s1 >= total) s1 = v->looping ? 0u : s0;
                    int32_t l = sample_at(v, s0, 0);
                    int32_t ln = sample_at(v, s1, 0);
                    l += (int32_t)(((int64_t)(ln - l) * frac) >> 16);
                    int32_t r = v->channels > 1 ? sample_at(v, s0, 1) : l;
                    if (v->channels > 1) {
                        int32_t rn = sample_at(v, s1, 1);
                        r += (int32_t)(((int64_t)(rn - r) * frac) >> 16);
                    }
                    mix[i * 2u] += apply_gain(l, gl);
                    mix[i * 2u + 1u] += apply_gain(r, gr);
                }
            }
            v->advance_rem = rem;
            v->play_frame = start;
            advance_voice(v, chunk, fired, &nfired, PCM_TAG_SLOTS);
        }
        for (uint32_t i = 0; i < chunk * 2u; ++i) {
            int32_t s = mix[i];
            if (s > 32767) s = 32767;
            if (s < -32768) s = -32768;
            dst[(n + i / 2u) * 2u + (i & 1u)] = (int16_t)s;
        }
        n += chunk;
    }
    sound_pcm_notify_fn fn = on_notify;
    sound_pcm_hook_fn hook = after_render;
    PCM_UNLOCK();
    /* After the PCM unlock. One call per crossing, including when the debug
     * queue has already stopped recording offsets. */
    if (fn) {
        for (uint32_t i = 0; i < nfired; ++i)
            for (uint32_t c = 0; c < fired[i].count; ++c) fn(fired[i].tag);
    }
    if (hook) hook();
    return 1;
}
