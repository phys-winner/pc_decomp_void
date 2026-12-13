/* GameActivity JNI lifecycle entry points, shared with the host lifecycle probe. */
#include "sound_pcm.h"

JNIEXPORT void JNICALL Java_org_thevoid_port_GameActivity_nativeSurface(JNIEnv *env, jobject self, jobject surface)
{
    port_adpf_block(2, surface == NULL);
    (void)self;
    pthread_mutex_lock(&window_lock);
    ANativeWindow *old = window;
    window = surface ? ANativeWindow_fromSurface(env, surface) : NULL;
    uint32_t serial = ++window_serial;
    pthread_cond_broadcast(&window_cond);
    if (!surface && old) {
        /* Android wants the EGL surface gone before surfaceDestroyed returns;
         * the game thread lets it go at its next present. A game busy
         * loading may not present for a while: do not hold the UI thread
         * long (EGL keeps its own reference to the window meanwhile). */
        struct timespec until;
        clock_gettime(CLOCK_REALTIME, &until);
        until.tv_sec += 1;
        while (window_acked != serial && pthread_cond_timedwait(&window_cond, &window_lock, &until) == 0) {}
    }
    pthread_mutex_unlock(&window_lock);
    if (old) ANativeWindow_release(old);
}

/* onPause/onResume: the game itself waits in its present while it has no
 * surface; the audio stream pauses with the activity and the game's clock
 * stops, so no time passes in the game while it is away. */
JNIEXPORT void JNICALL Java_org_thevoid_port_GameActivity_nativePause(JNIEnv *env, jobject self, jboolean paused)
{
    port_adpf_block(1, paused);
    (void)env; (void)self;
    audio_paused = paused ? 1 : 0;
    void_clock_freeze(paused ? 1 : 0);
    if (paused) {
        void_audio_backend_ensure();
    } else {
        /* A playing voice can outlive both its surface and guest polling. */
        sound_pcm_probe pcm;
        sound_pcm_probe_read(&pcm);
        if (pcm.playing) void_audio_backend_ensure();
    }
}
