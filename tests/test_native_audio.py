"""Shipped PCM queue: samples come back without the DirectSound mixer or a blocking write."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_x86_incremental import compiler_environment

PROBE = r"""
#include "void_audio.h"
#include <stdio.h>
int main(void) {
    int16_t pcm[4] = {1000, -1000, 2000, -2000};
    int16_t out[8];
    void_audio_probe probe;
    void_audio_reset();
    void_audio_submit(pcm, 2);
    uint32_t got = void_audio_fill(out, 4);
    void_audio_probe_read(&probe);
    printf("frames=%u\n", got);
    printf("s0=%d\ns1=%d\ns2=%d\ns3=%d\n", out[0], out[1], out[2], out[3]);
    printf("tail=%d\n", out[4] | out[5] | out[6] | out[7]);
    printf("queue=%s\n", probe.queue);
    printf("mixer=%u\n", probe.mixer_entered);
    printf("blocking=%u\n", probe.blocking_writes);
    printf("rate=%u\n", probe.sample_rate);
    printf("depth=%u\n", void_audio_queue_depth());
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
    assert values["frames"] == "2"
    assert values["s0"] == "1000" and values["s1"] == "-1000"
    assert values["s2"] == "2000" and values["s3"] == "-2000"
    assert values["tail"] == "0"
    assert values["queue"] == "native-callback"
    assert values["mixer"] == "0"
    assert values["blocking"] == "0"
    assert values["rate"] == "48000"
    assert values["depth"] == "0"


def main() -> None:
    scratch = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build/native-audio-test"
    first = run_once(scratch / "a")
    second = run_once(scratch / "b")
    (scratch / "run1.txt").write_text(first, encoding="utf-8")
    (scratch / "run2.txt").write_text(second, encoding="utf-8")
    check(first)
    check(second)
    assert first == second
    print(first, end="")
    print("PASS: native audio queue")


if __name__ == "__main__":
    main()
