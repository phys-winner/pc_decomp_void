"""Native PCM voices: rate choice, cursors, loops, notifies, and silence.

Links sound_pcm.c alone. The AAudio callback's idle path stays in
test_native_audio.py and test_sound_commit.py, which do not link this file.
"""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_x86_incremental import compiler_environment

PROBE = r"""
#include "sound_pcm.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int16_t *stereo(uint32_t frames, int16_t value)
{
    int16_t *p = (int16_t *)calloc((size_t)frames * 2u, sizeof(int16_t));
    if (!p) return NULL;
    for (uint32_t i = 0; i < frames * 2u; ++i) p[i] = value;
    return p;
}

static int render(uint32_t id_unused, int16_t *dst, uint32_t frames)
{
    (void)id_unused;
    return void_sound_pcm_render(dst, frames);
}

int main(void)
{
    sound_pcm_probe probe;
    int16_t out[512 * 2];
    uint32_t note = 0;
    /* More voices than the former 256 limit, the last one audible. */
    sound_pcm_reset();
    {
        static int16_t pcm[2000];
        static uint32_t ids[600];
        for (int i = 0; i < 2000; ++i) pcm[i] = 10000;
        for (int i = 0; i < 600; ++i) if (!(ids[i] = sound_pcm_voice_open(pcm, sizeof pcm, 48000, 2, 16, 0))) return 70;
        sound_pcm_probe_read(&probe);
        if (probe.voices != 600) return 71;
        sound_pcm_voice_play(ids[599], 1);
        if (render(0, out, 8) != 1 || !out[0]) return 72;
        for (int i = 0; i < 600; ++i) if (i != 300) sound_pcm_voice_close(ids[i]);
        sound_pcm_probe_read(&probe);
        if (probe.voices != 1 || probe.playing) return 73;
        sound_pcm_voice_play(ids[300], 1);
        if (render(0, out, 8) != 1 || !out[0]) return 74;
        sound_pcm_voice_close(ids[300]);
        if (render(0, out, 8) != 0) return 75;
    }
    sound_pcm_reset();
    for (int i = 0; i < 16; ++i) out[i] = 9;
    if (render(0, out, 8) != 0) return 10;
    if (out[0] != 9 || out[3] != 9) return 11;
    sound_pcm_probe_read(&probe);
    printf("backend=%s\n", probe.backend);
    printf("com=%u\n", probe.com_objects);
    printf("rate=%u\n", probe.rate);
    printf("idle=%u\n", probe.playing);

    printf("sel_22=%u\n", sound_pcm_select_rate(0, 1, 1));
    printf("sel_fallback=%u\n", sound_pcm_select_rate(0, 0, 1));
    printf("sel_44=%u\n", sound_pcm_select_rate(1, 0, 1));
    printf("sel_44_both=%u\n", sound_pcm_select_rate(1, 1, 1));
    printf("sel_missing44=%u\n", sound_pcm_select_rate(1, 1, 0));
    printf("sel_none=%u\n", sound_pcm_select_rate(0, 0, 0));
    if (sound_pcm_accept_read(22050, 0) != 0) return 12;
    if (sound_pcm_accept_read(44100, 1) != 1) return 13;
    sound_pcm_probe_read(&probe);
    printf("missing=%u\n", probe.missing_reads);
    printf("voices_after_miss=%u\n", probe.voices);
    sound_pcm_bind_banks(0, 1);
    sound_pcm_probe_read(&probe);
    printf("prefer=%d\n", probe.prefer_44100);

    int16_t *tone = stereo(1000, 30000);
    uint32_t a = sound_pcm_voice_open(tone, 1000u * 4u, 48000, 2, 16, 0);
    uint32_t b = sound_pcm_voice_open(tone, 1000u * 4u, 48000, 2, 16, 0);
    sound_pcm_voice_play(a, 0);
    sound_pcm_voice_play(b, 0);
    if (!render(0, out, 4)) return 14;
    printf("sum=%d\n", out[0]);
    sound_pcm_voice_volume(a, -10000);
    sound_pcm_voice_volume(b, -10000);
    if (!render(0, out, 4)) return 15;
    printf("silent=%d\n", out[0] | out[1] | out[2] | out[3]);
    printf("silent_play=%d\n", sound_pcm_voice_playing(a));
    sound_pcm_voice_stop(a);
    sound_pcm_voice_stop(b);
    sound_pcm_voice_close(a);
    sound_pcm_voice_close(b);

    int16_t *loop = stereo(100, 1000);
    uint32_t lp = sound_pcm_voice_open(loop, 100u * 4u, 48000, 2, 16, 0);
    sound_pcm_voice_play(lp, 1);
    if (!render(0, out, 250)) return 16;
    sound_pcm_probe_read(&probe);
    printf("loop_cursor=%u\n", sound_pcm_voice_cursor(lp));
    printf("loops=%u\n", probe.loops);
    printf("loop_on=%d\n", sound_pcm_voice_playing(lp));
    sound_pcm_voice_close(lp);

    int16_t *once = stereo(100, 4000);
    uint32_t one = sound_pcm_voice_open(once, 100u * 4u, 48000, 2, 16, 0);
    sound_pcm_voice_notify(one, 0xFFFFFFFFu, 1);
    sound_pcm_voice_play(one, 0);
    if (!render(0, out, 150)) return 17;
    printf("shot_head=%d\n", out[0]);
    printf("shot_tail=%d\n", out[120 * 2]);
    printf("shot_on=%d\n", sound_pcm_voice_playing(one));
    if (render(0, out, 8) != 0) return 18;
    sound_pcm_probe_read(&probe);
    printf("stops=%u\n", probe.stops);
    if (!sound_pcm_take_notify(&note)) return 19;
    printf("stop_note=%u\n", note);
    sound_pcm_voice_close(one);

    int16_t *cross = stereo(200, 50);
    uint32_t cr = sound_pcm_voice_open(cross, 200u * 4u, 48000, 2, 16, 0);
    sound_pcm_voice_notify(cr, 200, 2);
    sound_pcm_voice_play(cr, 1);
    if (!render(0, out, 60)) return 20;
    if (!sound_pcm_take_notify(&note)) return 21;
    printf("cross=%u\n", note);
    printf("cross_cursor=%u\n", sound_pcm_voice_cursor(cr));
    sound_pcm_voice_close(cr);

    int16_t ramp[4] = {0, 0, 1000, -1000};
    uint32_t half = sound_pcm_voice_open(ramp, sizeof ramp, 24000, 2, 16, 0);
    sound_pcm_voice_play(half, 0);
    if (!render(0, out, 2)) return 22;
    printf("lin0=%d\n", out[0]);
    printf("lin1=%d\n", out[2]);
    printf("lin1r=%d\n", out[3]);
    sound_pcm_voice_close(half);

    int16_t *fast = stereo(100, 7);
    uint32_t hz = sound_pcm_voice_open(fast, 100u * 4u, 48000, 2, 16, 0);
    sound_pcm_voice_frequency(hz, 96000);
    sound_pcm_voice_play(hz, 1);
    if (!render(0, out, 10)) return 23;
    printf("fast=%u\n", sound_pcm_voice_cursor(hz));
    sound_pcm_voice_close(hz);

    enum { STREAM_BYTES = 4u * (1600u * 22050u / 1000u) };
    int16_t *stream = stereo(STREAM_BYTES / 4u, 1000);
    int16_t *other = stereo(60000, 20000);
    uint32_t st = sound_pcm_voice_open(stream, STREAM_BYTES, 22050, 2, 16, 0);
    uint32_t ot = sound_pcm_voice_open(other, 60000u * 4u, 48000, 2, 16, 0);
    sound_pcm_mark_stream(st);
    sound_pcm_voice_play(st, 1);
    sound_pcm_voice_play(ot, 1);
    printf("write0=%u\n", sound_pcm_write_cursor(st));
    int16_t *big = (int16_t *)malloc((size_t)48000u * 2u * sizeof(int16_t));
    if (!big || !render(0, big, 48000)) return 24;
    int stream_bad = 0;
    for (uint32_t i = 0; i < 64u; ++i) if (big[i] != 21000) ++stream_bad;
    printf("stream_bad=%d\n", stream_bad);
    printf("play1=%u\n", sound_pcm_voice_cursor(st));
    printf("write1=%u\n", sound_pcm_write_cursor(st));
    printf("other_moved=%u\n", sound_pcm_voice_cursor(ot));
    sound_pcm_voice_stop(st);
    sound_pcm_voice_stop(ot);
    sound_pcm_voice_close(st);
    sound_pcm_voice_close(ot);
    sound_pcm_probe_read(&probe);
    printf("closed=%u\n", probe.voices);
    printf("com_end=%u\n", probe.com_objects);
    if (render(0, out, 4) != 0) return 25;
    free(tone); free(loop); free(once); free(cross); free(fast); free(stream); free(other); free(big);
    printf("ok=1\n");
    return 0;
}
"""


def run_once(out: Path) -> str:
    out.mkdir(parents=True, exist_ok=True)
    source = out / "probe.c"
    source.write_text(PROBE, encoding="utf-8")
    compiler, env, _ = compiler_environment()
    exe = out / "probe.exe"
    built = subprocess.run(
        [str(compiler), "/nologo", "/O2", "/std:c11", "/W3", "/I" + str(ROOT / "android/host"),
         str(source), str(ROOT / "android/host/sound_pcm.c"),
         "/Fo" + str(out) + "\\", "/Fe" + str(exe)],
        cwd=ROOT, env=env, capture_output=True, text=True)
    (out / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode:
        raise RuntimeError(built.stdout + built.stderr)
    ran = subprocess.run([str(exe)], cwd=ROOT, capture_output=True, text=True)
    text = ran.stdout + ran.stderr
    if ran.returncode:
        raise RuntimeError(text + f"\nexit {ran.returncode}")
    return text


def check(text: str) -> None:
    values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    assert values["backend"] == "pcm-voices"
    assert values["com"] == "0" and values["com_end"] == "0"
    assert values["rate"] == "48000"
    assert values["idle"] == "0"
    assert values["sel_22"] == "22050"
    assert values["sel_fallback"] == "44100"
    assert values["sel_44"] == "44100"
    assert values["sel_44_both"] == "44100"
    assert values["sel_missing44"] == "0"
    assert values["sel_none"] == "0"
    assert values["missing"] == "1"
    assert values["voices_after_miss"] == "0"
    assert values["prefer"] == "1"
    assert values["sum"] == "32767"
    assert values["silent"] == "0" and values["silent_play"] == "1"
    assert values["loop_cursor"] == "200"
    assert values["loops"] == "2"
    assert values["loop_on"] == "1"
    assert values["shot_head"] == "4000"
    assert values["shot_tail"] == "0"
    assert values["shot_on"] == "0"
    assert int(values["stops"]) >= 1
    assert values["stop_note"] == "4294967295"
    assert values["cross"] == "200"
    assert values["cross_cursor"] == "240"
    assert values["lin0"] == "0" and values["lin1"] == "500" and values["lin1r"] == "-500"
    assert values["fast"] == "80"
    assert values["write0"] == "8820"
    assert values["stream_bad"] == "0"
    assert values["play1"] == "88200"
    assert values["write1"] == "97020"
    assert values["other_moved"] == "192000"
    assert values["closed"] == "0"
    assert values["ok"] == "1"


def main() -> None:
    scratch = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build/sound-pcm-test"
    first = run_once(scratch / "a")
    second = run_once(scratch / "b")
    (scratch / "run1.txt").write_text(first, encoding="utf-8")
    (scratch / "run2.txt").write_text(second, encoding="utf-8")
    check(first)
    check(second)
    assert first == second
    print(first, end="")
    print("PASS: pcm voices")


if __name__ == "__main__":
    main()
