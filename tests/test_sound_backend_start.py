"""First native Play and poll recovery through the production API 26 callback."""
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_android import CLANG


def main():
    source = (ROOT / "android/host/android_main.c").read_text()
    backend = source[source.index("static AAudioStream *stream;"):source.rindex("#endif")]
    ndk = Path(CLANG).parents[1] / "sysroot/usr/include/aaudio"
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "android_backend.inc").write_text(backend)
        exe = Path(tmp) / "backend.exe"
        for edition, flags in (("2009", []), ("2008", ["-DVOID_RELEASE", "-Igenerated/tension"])):
            for negative in (False, True):
                subprocess.run([
                    "zig", "cc", "-target", "x86_64-windows-gnu", "-std=gnu11", "-O1",
                    "-pthread", "-DSOUND_PCM_PTHREAD", "-DSOUND_PLAT_PTHREAD", "-UNDEBUG",
                    "-Iandroid/host", "-I", tmp, "-I", ndk, *flags,
                    *(["-DNO_PLAY_HOOK"] if negative else []),
                    "tests/sound_backend_start_probe.c", "android/host/void_audio.c",
                    "-o", exe,
                ], cwd=ROOT, check=True)
                for case in ("static", "2d", "3d", "stream", "resume"):
                    subprocess.run([exe, case], check=True, timeout=15)
                print(f"PASS {edition} {'disabled-hook control' if negative else 'play and recovery'}")


if __name__ == "__main__":
    main()
