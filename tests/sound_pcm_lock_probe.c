/* Production sound_pcm.c, with its pthread mutex, driven from two threads.
 * The Windows _WIN32 build of this file defines SOUND_PCM_PTHREAD so the
 * real lock is compiled. A copied memcpy would not test that. */
#include "sound_pcm.h"

#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>

#define CHECK(cond) do { if (!(cond)) { fprintf(stderr, "FAIL %d: %s\n", __LINE__, #cond); exit(1); } } while (0)

static int16_t *page(void)
{
    int16_t *p = VirtualAlloc(NULL, 4096, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    CHECK(p);
    return p;
}

static void fill(int16_t *p, uint32_t n, int16_t value)
{
    for (uint32_t i = 0; i < n; ++i) p[i] = value;
}

static void check_stale(void)
{
    int16_t *buf = page();
    int16_t *canary = page();
    fill(buf, 64, 1000);
    fill(canary, 64, 0x5A5A);
    uint32_t id = sound_pcm_voice_open(buf, 128, 48000, 1, 16, 0);
    uint32_t epoch = sound_pcm_voice_epoch(id);
    CHECK(id && epoch);
    sound_pcm_voice_close(id);
    uint32_t again = sound_pcm_voice_open(canary, 128, 48000, 1, 16, 0);
    CHECK(again == id);
    CHECK(sound_pcm_voice_epoch(again) != epoch);
    int16_t src[64];
    fill(src, 64, 1111);
    CHECK(sound_pcm_voice_write(id, epoch, 0, src, 128) == 0);
    for (int i = 0; i < 64; ++i) CHECK(canary[i] == 0x5A5A);
    CHECK(sound_pcm_voice_clear(id, epoch, 0, 128) == 0);
    for (int i = 0; i < 64; ++i) CHECK(canary[i] == 0x5A5A);
    CHECK(sound_pcm_voice_write(again, sound_pcm_voice_epoch(again), 0, src, 128) == 1);
    CHECK(canary[0] == 1111);
    sound_pcm_voice_close(again);
    VirtualFree(buf, 0, MEM_RELEASE);
    VirtualFree(canary, 0, MEM_RELEASE);
    puts("PASS stale-id");
}

static void check_wrap_clear(void)
{
    int16_t buf[8];
    fill(buf, 8, 1);
    uint32_t id = sound_pcm_voice_open(buf, 16, 48000, 1, 16, 0);
    uint32_t epoch = sound_pcm_voice_epoch(id);
    uint8_t src[10] = {2, 3, 4, 5, 6, 7, 8, 9, 10, 11};
    CHECK(sound_pcm_voice_write(id, epoch, 12, src, 10) == 1);
    const uint8_t *raw = (const uint8_t *)buf;
    CHECK(raw[12] == 2 && raw[13] == 3 && raw[14] == 4 && raw[15] == 5);
    CHECK(raw[0] == 6 && raw[1] == 7 && raw[2] == 8 && raw[3] == 9);
    CHECK(raw[4] == 10 && raw[5] == 11);
    CHECK(raw[6] == 1 && raw[7] == 0 && raw[8] == 1 && raw[9] == 0);
    memset(buf, 0xFF, sizeof buf);
    CHECK(sound_pcm_voice_clear(id, epoch, 12, 6) == 1);
    CHECK(raw[12] == 0 && raw[13] == 0 && raw[14] == 0 && raw[15] == 0);
    CHECK(raw[0] == 0 && raw[1] == 0);
    CHECK(raw[2] == 0xFF && raw[11] == 0xFF);
    sound_pcm_voice_close(id);
    puts("PASS wrap-clear");
}

static atomic_int render_stop;
static atomic_int render_bad;
static atomic_int render_saw;

static void *render_loop(void *arg)
{
    (void)arg;
    while (!atomic_load(&render_stop)) {
        int16_t dst[32];
        int on = void_sound_pcm_render(dst, 16);
        if (!on) continue;
        int16_t value = dst[0];
        if (value != 1000 && value != 2000 && value != 0 && value != 3000) {
            atomic_store(&render_bad, value);
            break;
        }
        for (int i = 1; i < 32; ++i) {
            if (dst[i] != value) {
                atomic_store(&render_bad, 1);
                break;
            }
        }
        atomic_store(&render_saw, 1);
    }
    return NULL;
}

static void check_race(void)
{
    int16_t *buf = page();
    fill(buf, 2048, 1000);
    uint32_t id = sound_pcm_voice_open(buf, 4096, 48000, 1, 16, 0);
    uint32_t epoch = sound_pcm_voice_epoch(id);
    sound_pcm_voice_play(id, 1);
    atomic_store(&render_stop, 0);
    atomic_store(&render_bad, 0);
    atomic_store(&render_saw, 0);
    pthread_t render;
    CHECK(pthread_create(&render, NULL, render_loop, NULL) == 0);
    int16_t odd[2048], even[2048];
    fill(odd, 2048, 1000);
    fill(even, 2048, 2000);
    for (int i = 0; i < 4000 && !atomic_load(&render_saw); ++i) {
        int16_t *src = (i & 1) ? odd : even;
        CHECK(sound_pcm_voice_write(id, epoch, 0, src, 4096) == 1);
        if ((i % 40) == 0) CHECK(sound_pcm_voice_clear(id, epoch, 0, 4096) == 1);
        sched_yield();
    }
    CHECK(atomic_load(&render_saw) == 1);
    CHECK(atomic_load(&render_bad) == 0);
    sound_pcm_voice_close(id);
    DWORD old = 0;
    CHECK(VirtualProtect(buf, 4096, PAGE_NOACCESS, &old));
    for (int i = 0; i < 1000; ++i) {
        int16_t dst[8];
        void_sound_pcm_render(dst, 4);
    }
    CHECK(VirtualProtect(buf, 4096, PAGE_READWRITE, &old));
    int16_t junk[16];
    fill(junk, 16, 1111);
    CHECK(sound_pcm_voice_write(id, epoch, 0, junk, 32) == 0);
    fill(buf, 16, 0x5A5A);
    CHECK(sound_pcm_voice_write(id, epoch, 0, junk, 32) == 0);
    for (int i = 0; i < 16; ++i) CHECK(buf[i] == 0x5A5A);

    int16_t *restart = page();
    fill(restart, 2048, 3000);
    uint32_t id2 = sound_pcm_voice_open(restart, 4096, 48000, 1, 16, 0);
    uint32_t epoch2 = sound_pcm_voice_epoch(id2);
    CHECK(epoch2 && epoch2 != epoch);
    CHECK(sound_pcm_voice_write(id, epoch, 0, junk, 32) == 0);
    sound_pcm_voice_play(id2, 1);
    int16_t heard[32];
    CHECK(void_sound_pcm_render(heard, 16) == 1);
    for (int i = 0; i < 32; ++i) CHECK(heard[i] == 3000);
    atomic_store(&render_stop, 1);
    CHECK(pthread_join(render, NULL) == 0);
    CHECK(atomic_load(&render_bad) == 0);
    CHECK(atomic_load(&render_saw) == 1);
    sound_pcm_voice_close(id2);
    int16_t quiet[8] = {9, 9, 9, 9, 9, 9, 9, 9};
    CHECK(void_sound_pcm_render(quiet, 4) == 0);
    CHECK(quiet[0] == 9);
    VirtualFree(buf, 0, MEM_RELEASE);
    VirtualFree(restart, 0, MEM_RELEASE);
    puts("PASS pthread-race");
}

static atomic_int reopened;
static uint32_t stale_id, stale_epoch, reopened_id;
static int16_t *stale_canary;
static int stale_result;

static void *closer(void *arg)
{
    (void)arg;
    sound_pcm_voice_close(stale_id);
    fill(stale_canary, 64, 0x5A5A);
    reopened_id = sound_pcm_voice_open(stale_canary, 128, 48000, 1, 16, 0);
    CHECK(reopened_id);
    atomic_store(&reopened, 1);
    return NULL;
}

static void *stale_writer(void *arg)
{
    (void)arg;
    int16_t junk[64];
    fill(junk, 64, 1111);
    while (!atomic_load(&reopened)) sched_yield();
    stale_result = sound_pcm_voice_write(stale_id, stale_epoch, 0, junk, 128);
    return NULL;
}

static void check_stale_thread(void)
{
    int16_t *buf = page();
    stale_canary = page();
    fill(buf, 64, 50);
    stale_id = sound_pcm_voice_open(buf, 128, 48000, 1, 16, 0);
    stale_epoch = sound_pcm_voice_epoch(stale_id);
    atomic_store(&reopened, 0);
    stale_result = 1;
    pthread_t a, b;
    CHECK(pthread_create(&a, NULL, stale_writer, NULL) == 0);
    CHECK(pthread_create(&b, NULL, closer, NULL) == 0);
    CHECK(pthread_join(a, NULL) == 0);
    CHECK(pthread_join(b, NULL) == 0);
    CHECK(stale_result == 0);
    for (int i = 0; i < 64; ++i) CHECK(stale_canary[i] == 0x5A5A);
    sound_pcm_voice_close(reopened_id);
    VirtualFree(buf, 0, MEM_RELEASE);
    VirtualFree(stale_canary, 0, MEM_RELEASE);
    puts("PASS stale-thread");
}

int main(void)
{
    sound_pcm_reset();
    check_stale();
    check_wrap_clear();
    check_race();
    sound_pcm_reset();
    check_stale_thread();
    puts("PASS pcm-lock");
    return 0;
}
