"""Registration, quarter wake, and sustained stream refill.

The executable is tests/sound_stream_notify_probe.c compiled against production
sound_platform.c and sound_pcm.c with the pthread locks on. It is not the
Windows probe that compiles those locks out.
"""
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_android import CLANG, HOST_FLAGS

PASSES = (
    "PASS register-abi",
    "PASS quarter-wake",
    "PASS pause-holds",
    "PASS refill-1.2s",
    "PASS refill-1.6s",
    "PASS sustained-refill",
    "PASS two-streams",
    "PASS restart-notes",
    "PASS stale-epoch",
    "PASS directsound-absent",
)


def pause_returns_before_fill():
    text = (ROOT / "android/host/android_main.c").read_text(encoding="utf-8")
    at = text.find("static aaudio_data_callback_result_t audio_data")
    if at < 0:
        raise SystemExit("audio_data callback is missing")
    body = text[at:text.find("\nstatic void audio_error", at)]
    paused = body.find("audio_paused")
    fill = body.find("void_audio_callback_fill")
    if paused < 0 or fill < 0 or paused > fill:
        raise SystemExit("pause does not return before void_audio_callback_fill")
    window = body[paused:fill]
    if "return AAUDIO_CALLBACK_RESULT_CONTINUE" not in window:
        raise SystemExit("pause path does not return before the mix")


def run_probe():
    zig = shutil.which("zig")
    if not zig:
        raise SystemExit("zig is not on PATH")
    out = ROOT / "build/sound-stream-notify"
    out.mkdir(parents=True, exist_ok=True)
    exe = out / "stream-notify.exe"
    cmd = [
        zig, "cc", "-target", "x86_64-windows-gnu", "-std=gnu11", "-O1", "-Wall", "-Werror",
        "-UNDEBUG", "-Wno-unused-function", "-Wno-unused-variable", "-pthread",
        "-DSOUND_PCM_PTHREAD", "-DSOUND_PLAT_PTHREAD",
        "-I", str(ROOT / "android/host"),
        str(ROOT / "tests/sound_stream_notify_probe.c"),
        str(ROOT / "android/host/sound_pcm.c"),
        "-o", str(exe),
    ]
    built = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    (out / "build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode:
        raise SystemExit(built.stdout + built.stderr)
    ran = subprocess.run([str(exe)], cwd=ROOT, capture_output=True, text=True)
    (out / "run.log").write_text(ran.stdout + ran.stderr, encoding="utf-8")
    sys.stdout.write(ran.stdout)
    sys.stderr.write(ran.stderr)
    if ran.returncode:
        raise SystemExit(f"exit {ran.returncode}")
    for line in PASSES:
        if line not in ran.stdout:
            raise SystemExit(f"missing {line}")
    if "sustained wakes=" not in ran.stdout:
        raise SystemExit("missing sustained census")


def clang_api26():
    probe = ROOT / "build/session-20261130/audio-notify-api26"
    if probe.exists():
        shutil.rmtree(probe)
    probe.mkdir(parents=True)
    sources = ["android/host/sound_platform.c", "android/host/sound_pcm.c"]
    failed = False
    for edition, extra in (("2009", []), ("2008", ["-DVOID_RELEASE", "-Igenerated/tension"])):
        for source in sources:
            obj = probe / f"{edition}-{Path(source).stem}.o"
            show = ["-H"] if edition == "2008" and source.endswith("sound_platform.c") else []
            cmd = [str(CLANG), *HOST_FLAGS, *extra, *show, "-c", source, "-o", str(obj)]
            built = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
            log = built.stdout + built.stderr
            (probe / f"{edition}-{Path(source).stem}.log").write_text(log, encoding="utf-8")
            if built.returncode:
                failed = True
                raise SystemExit(source + " " + edition + "\n" + log)
            if show and "release_overrides.h" not in log:
                failed = True
                raise SystemExit("2008 sound_platform.c did not include release_overrides.h\n" + log)
    if not failed and probe.exists():
        shutil.rmtree(probe)
    print("PASS api26 clang -c both editions")


def main():
    pause_returns_before_fill()
    run_probe()
    clang_api26()
    print("PASS sound stream notify")


if __name__ == "__main__":
    main()
