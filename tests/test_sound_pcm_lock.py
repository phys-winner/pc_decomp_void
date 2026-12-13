"""Pthread critical sections in the production PCM backend.

The MSVC platform probe defines _WIN32, which compiles the locks out. This
program defines SOUND_PCM_PTHREAD and links android/host/sound_pcm.c.
"""
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    zig = shutil.which("zig")
    if not zig:
        raise SystemExit("zig is not on PATH")
    out = ROOT / "build/sound-pcm-lock"
    out.mkdir(parents=True, exist_ok=True)
    exe = out / "pcm-lock.exe"
    cmd = [
        zig, "cc", "-target", "x86_64-windows-gnu", "-std=gnu11", "-O1", "-Wall", "-Werror", "-UNDEBUG",
        "-Wno-unused-function", "-pthread", "-DSOUND_PCM_PTHREAD",
        "-I", str(ROOT / "android/host"),
        str(ROOT / "tests/sound_pcm_lock_probe.c"),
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
    for line in ("PASS stale-id", "PASS wrap-clear", "PASS pthread-race", "PASS stale-thread", "PASS pcm-lock"):
        if line not in ran.stdout:
            raise SystemExit(f"missing {line}")
    print("PASS sound pcm lock")


if __name__ == "__main__":
    main()
