"""Sound.dll's output commit reaches the AAudio queue without the DirectSound mixer.

The shipped resample is what the output-commit override calls after the engine
has mixed into the locked buffer. 22050 Hz stereo becomes one second at 48000 Hz.
A short queue after that commit stays silent and does not enter the mixer.
"""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_x86_incremental import compiler_environment

PROBE = r"""
#include "void_audio.h"
#include <stdio.h>
#include <stdlib.h>
int main(void) {
    enum { IN_FRAMES = 22050, OUT_FRAMES = 48000, EXTRA = 64, SAMPLE = 7000 };
    int16_t *pcm = (int16_t *)malloc((size_t)IN_FRAMES * 2u * sizeof(int16_t));
    int16_t *out = (int16_t *)malloc((size_t)(OUT_FRAMES + EXTRA) * 2u * sizeof(int16_t));
    int16_t silence[4] = {0, 0, 0, 0};
    int16_t scratch[16];
    void_audio_probe probe;
    if (!pcm || !out) return 2;
    for (uint32_t i = 0; i < (uint32_t)IN_FRAMES * 2u; ++i) pcm[i] = SAMPLE;

    void_audio_reset();
    void_audio_callback_fill(scratch, 8);
    void_audio_probe_read(&probe);
    printf("pre_mixer=%u\n", probe.mixer_entered);

    void_audio_reset();
    void_audio_submit_rate(silence, 2, 22050);
    void_audio_probe_read(&probe);
    printf("silent_direct=%d\n", void_audio_direct_live());
    printf("silent_depth=%u\n", void_audio_queue_depth());

    void_audio_submit_rate(pcm, IN_FRAMES, 22050);
    uint32_t got = void_audio_callback_fill(out, OUT_FRAMES);
    uint32_t bad = 0;
    for (uint32_t i = 0; i < (uint32_t)OUT_FRAMES * 2u; ++i) if (out[i] != SAMPLE) ++bad;
    uint32_t extra = void_audio_callback_fill(out, EXTRA);
    uint32_t extra_bad = 0;
    for (uint32_t i = 0; i < (uint32_t)EXTRA * 2u; ++i) if (out[i] != 0) ++extra_bad;
    void_audio_probe_read(&probe);
    printf("frames=%u\n", got);
    printf("bad=%u\n", bad);
    printf("extra=%u\n", extra);
    printf("extra_bad=%u\n", extra_bad);
    printf("queue=%s\n", probe.queue);
    printf("mixer=%u\n", probe.mixer_entered);
    printf("blocking=%u\n", probe.blocking_writes);
    printf("rate=%u\n", probe.sample_rate);
    printf("direct=%d\n", void_audio_direct_live());
    printf("depth=%u\n", void_audio_queue_depth());
    free(pcm);
    free(out);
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
         str(source), str(ROOT / "android/host/void_audio.c"),
         "/Fo" + str(out) + "\\", "/Fe" + str(exe)],
        cwd=ROOT, env=env, capture_output=True, text=True)
    (out / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode:
        raise RuntimeError(built.stdout + built.stderr)
    ran = subprocess.run([str(exe)], cwd=ROOT, capture_output=True, text=True)
    text = ran.stdout + ran.stderr
    if ran.returncode:
        raise RuntimeError(text)
    return text


def check(text: str) -> None:
    values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    assert values["pre_mixer"] == "0"
    assert values["silent_direct"] == "0"
    assert values["silent_depth"] == "0"
    assert values["frames"] == "48000"
    assert values["bad"] == "0"
    assert values["extra"] == "0"
    assert values["extra_bad"] == "0"
    assert values["queue"] == "native-callback"
    assert values["mixer"] == "0"
    assert values["blocking"] == "0"
    assert values["rate"] == "48000"
    assert values["direct"] == "1"
    assert values["depth"] == "0"


def main() -> None:
    scratch = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build/sound-commit-test"
    first = run_once(scratch / "a")
    second = run_once(scratch / "b")
    (scratch / "run1.txt").write_text(first, encoding="utf-8")
    (scratch / "run2.txt").write_text(second, encoding="utf-8")
    check(first)
    check(second)
    assert first == second
    print(first, end="")
    print("PASS: sound commit queue")


if __name__ == "__main__":
    main()
