"""Execute the production session logger and compile it for Android API 26."""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_android import CLANG, launcher_native


def run(cmd, **kwargs):
    result = subprocess.run(cmd, capture_output=True, text=True, **kwargs)
    return result


def main():
    out = ROOT / "build" / "async-log-test"
    out.mkdir(parents=True, exist_ok=True)
    root = ROOT.as_posix()
    # WSL mounts the drive; the probe itself only touches /tmp.
    wsl_root = "/mnt/" + root[0].lower() + root[2:]
    launcher = launcher_native()
    wsl_launcher = "/mnt/" + launcher[0].lower() + launcher[2:] if len(launcher) > 2 and launcher[1] == ":" else launcher
    probe = f"{wsl_root}/tests/async_log_probe.c"
    compile_cmd = (
        "gcc -O2 -std=gnu11 -Wall -D__aarch64__ -pthread "
        f"-I{wsl_root}/android/runtime -I{wsl_root}/android/host -I{wsl_launcher} "
        f"{probe} -o /tmp/async_log_probe -lm"
    )
    built = run(["wsl", "-e", "bash", "-lc", compile_cmd])
    (out / "host-build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode != 0:
        sys.stderr.write(built.stdout + built.stderr)
        raise SystemExit(f"host compile failed ({built.returncode})")
    tested = run(["wsl", "-e", "/tmp/async_log_probe"])
    (out / "host-run.log").write_text(tested.stdout + tested.stderr, encoding="utf-8")
    sys.stdout.write(tested.stdout)
    if tested.returncode != 0:
        sys.stderr.write(tested.stderr)
        raise SystemExit(f"host probe failed ({tested.returncode})")

    api = out / "api26"
    linked = run([
        str(CLANG), "--target=aarch64-linux-android26", "-O2", "-std=gnu11", "-Wall",
        "-fPIC", "-pthread",
        "-I" + str(ROOT / "android/runtime"),
        "-I" + str(ROOT / "android/host"),
        "-I" + launcher,
        str(ROOT / "tests/async_log_probe.c"),
        "-lm", "-llog", "-Wl,--no-undefined",
        "-o", str(api),
    ])
    (out / "api26.log").write_text(linked.stdout + linked.stderr, encoding="utf-8")
    if linked.returncode != 0:
        sys.stderr.write(linked.stdout + linked.stderr)
        raise SystemExit(f"API 26 link failed ({linked.returncode})")
    print("PASS: production logger compiles and links for Android API 26")


if __name__ == "__main__":
    main()
