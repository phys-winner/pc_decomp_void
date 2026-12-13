"""Source load passes the file object to the real Vorbis decoder.

The old call put the seekable flag in edx. VA_DECODE adds 8 and ov_read's
first load is [esi+0x58], which is guest 0x61. This probe opens a real Ogg,
runs that helper both ways, and plays the decoded instance.
"""
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_android import CLANG, HOST_FLAGS

PASSES = (
    "PASS old-edx guest 0x61 host 0x2000000061",
    "PASS decoded ",
    "PASS edx-is-file-object",
    "PASS voice plays ",
    "PASS decoder closed voice lived",
    "PASS directsound-absent",
)
CASES = (
    ("ui_body_active_palette_full2#22", "1"),
    ("stiltman_jump_loop_down#22", "0"),
)


def ogg_path(stem):
    found = ROOT / "build/vorbis-callback-pcm" / stem / "input.ogg"
    if not found.is_file():
        raise SystemExit("missing " + str(found))
    return found


def run_probe():
    zig = shutil.which("zig")
    if not zig:
        raise SystemExit("zig is not on PATH")
    out = ROOT / "build/sound-load-decode"
    out.mkdir(parents=True, exist_ok=True)
    # Quoted "host.h" is resolved beside android/host/vorbis_native.c before -I.
    # A same-depth copy keeps the stb relative include and takes the probe host.h.
    shutil.copyfile(ROOT / "android/host/vorbis_native.c", out / "vorbis_native.c")
    for edition, extra in (("2009", []), ("2008", ["-DVOID_RELEASE", "-Igenerated/tension"])):
        exe = out / f"load-decode-{edition}.exe"
        cmd = [
            zig, "cc", "-target", "x86_64-windows-gnu", "-std=gnu11", "-O1", "-Wall", "-Werror",
            "-UNDEBUG", "-Wno-unused-function", "-Wno-unused-variable",
            "-Wno-tautological-compare", "-pthread",
            "-DSOUND_PCM_PTHREAD", "-DSOUND_PLAT_PTHREAD",
            "-I", str(ROOT / "tests/sound_load_shim"),
            "-I", str(ROOT / "android/host"),
            *extra,
            str(ROOT / "tests/sound_load_decode_probe.c"),
            str(ROOT / "tests/sound_load_expect.c"),
            str(out / "vorbis_native.c"),
            str(ROOT / "android/host/sound_pcm.c"),
            "-o", str(exe),
        ]
        built = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        (out / f"build-{edition}.log").write_text(built.stdout + built.stderr, encoding="utf-8")
        if built.returncode:
            raise SystemExit(built.stdout + built.stderr)
        for stem, stereo in CASES:
            ran = subprocess.run([str(exe), str(ogg_path(stem)), stereo], cwd=ROOT,
                                 capture_output=True, text=True)
            (out / f"run-{edition}-{stem}.log").write_text(ran.stdout + ran.stderr, encoding="utf-8")
            sys.stdout.write(ran.stdout)
            sys.stderr.write(ran.stderr)
            if ran.returncode:
                raise SystemExit(f"{edition} {stem} exit {ran.returncode}")
            for line in PASSES:
                if line not in ran.stdout:
                    raise SystemExit(f"{edition} {stem} missing {line}")
            want = "edition=2008" if edition == "2008" else "edition=2009"
            if want not in ran.stdout:
                raise SystemExit(f"{edition} {stem} missing {want}")
    print("PASS load-decode both editions")


def clang_api26():
    probe = ROOT / "build/session-20261130/audio-load-api26"
    if probe.exists():
        shutil.rmtree(probe)
    probe.mkdir(parents=True)
    failed = False
    source = "android/host/sound_platform.c"
    for edition, extra in (("2009", []), ("2008", ["-DVOID_RELEASE", "-Igenerated/tension"])):
        obj = probe / f"{edition}-sound_platform.o"
        show = ["-H"] if edition == "2008" else []
        cmd = [str(CLANG), *HOST_FLAGS, *extra, *show, "-c", source, "-o", str(obj)]
        built = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        log = built.stdout + built.stderr
        (probe / f"{edition}-sound_platform.log").write_text(log, encoding="utf-8")
        if built.returncode:
            failed = True
            raise SystemExit(source + " " + edition + "\n" + log)
        if show and "release_overrides.h" not in log:
            failed = True
            raise SystemExit("2008 sound_platform.c did not include release_overrides.h\n" + log)
    if not failed and probe.exists():
        shutil.rmtree(probe)
    print("PASS api26 clang -c sound_platform.c both editions")


if __name__ == "__main__":
    run_probe()
    clang_api26()
