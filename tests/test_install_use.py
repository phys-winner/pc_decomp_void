"""Cross-process install lease, and a desktop run of the production helper."""
import os
from pathlib import Path
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
JAVA = Path(os.environ.get("JAVA_HOME", r"C:\Portable\jdk-24.0.1")) / "bin"
SDK = Path(os.environ.get("ANDROID_SDK", str(Path.home() / "AppData/Local/Android/Sdk"))) / "platforms"
OUT = ROOT / "build/session-20261130/game-start-test"
SOURCES = [
    ROOT / "android/app/src/org/thevoid/port/DataCleanup.java",
    ROOT / "android/app/src/org/thevoid/port/InstallUse.java",
    ROOT / "tests/InstallUseProbe.java",
]


def run(cmd, cwd=None):
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit((result.stdout or "") + (result.stderr or "") + f"\nexit {result.returncode}: {cmd[0]}")
    return result


def java(classpath, *args, check=True):
    result = subprocess.run([str(JAVA / "java.exe"), "-ea", "-cp", str(classpath),
                             "org.thevoid.port.InstallUseProbe", *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        raise SystemExit((result.stdout or "") + (result.stderr or "") + f"\nprobe exit {result.returncode}")
    return result


def compile_desktop():
    classes = OUT / "desktop"
    if classes.exists():
        shutil.rmtree(classes)
    classes.mkdir(parents=True)
    run([str(JAVA / "javac.exe"), "--release", "8", "-encoding", "UTF-8", "-d", str(classes),
         *map(str, SOURCES)])
    return classes


def compile_android():
    for name in ("android-26", "android-37.2"):
        jar = SDK / name / "android.jar"
        if not jar.is_file():
            raise SystemExit("missing " + str(jar))
        dest = OUT / name
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        run([str(JAVA / "javac.exe"), "--release", "8", "-encoding", "UTF-8", "-cp", str(jar),
             "-d", str(dest),
             str(ROOT / "android/app/src/org/thevoid/port/DataCleanup.java"),
             str(ROOT / "android/app/src/org/thevoid/port/InstallUse.java")])
        print("compiled InstallUse against " + name)


def wait_file(path, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.is_file():
            return
        time.sleep(0.02)
    raise SystemExit("timed out waiting for " + path.name)


def contend(classpath, holder_root, challenger_cmd):
    ready = holder_root / "ready"
    release = holder_root / "release"
    holder_root.mkdir(parents=True)
    install = holder_root / "game"
    (install / "data").mkdir(parents=True)
    (install / "data" / "info.xml").write_text("<Info/>", encoding="utf-8")
    holder = subprocess.Popen([str(JAVA / "java.exe"), "-cp", str(classpath),
                               "org.thevoid.port.InstallUseProbe", "hold", str(install), str(ready), str(release)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        wait_file(ready)
        challenge = challenger_cmd(install)
        if challenge.returncode != 2:
            raise SystemExit("contention was not Busy:\n" + (challenge.stdout or "") + (challenge.stderr or ""))
        if "in use" not in (challenge.stdout or "").lower():
            raise SystemExit("Busy text was not readable: " + (challenge.stdout or ""))
    finally:
        release.write_text("go", encoding="utf-8")
        stdout, stderr = holder.communicate(timeout=20)
        if holder.returncode != 0:
            raise SystemExit(stdout + stderr)
    opened = java(classpath, "try", str(install))
    if opened.returncode != 0:
        raise SystemExit("lease did not reopen after release\n" + opened.stderr)
    lock = install / "data" / ".port-data-use.lock"
    if not lock.is_file():
        raise SystemExit("lock file was unlinked")


def kill_clears(classpath, work):
    ready = work / "engine-ready"
    install = work / "engine-game"
    (install / "data").mkdir(parents=True)
    (install / "data" / "info.xml").write_text("<Info/>", encoding="utf-8")
    child = subprocess.Popen([str(JAVA / "java.exe"), "-cp", str(classpath),
                              "org.thevoid.port.InstallUseProbe", "engine", str(install), str(ready)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        wait_file(ready)
        blocked = java(classpath, "try", str(install), check=False)
        if blocked.returncode != 2:
            raise SystemExit("engine process did not keep the lease\n" + blocked.stdout + blocked.stderr)
    finally:
        child.kill()
        child.wait(timeout=20)
    deadline = time.time() + 10
    while time.time() < deadline:
        opened = java(classpath, "try", str(install), check=False)
        if opened.returncode == 0:
            print("PASS killed process releases the lease")
            return
        time.sleep(0.05)
    raise SystemExit("lease survived the killed process")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    compile_android()
    classpath = compile_desktop()
    work = OUT / "work"
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    java(classpath, "self", str(work / "self"))
    print("PASS same-process overlap, other install, release, links")
    contend(classpath, work / "parent-holds", lambda install: java(classpath, "try", str(install), check=False))
    print("PASS external challenger sees the holder")

    def child_holds(install):
        ready = install.parent / "child-ready"
        release = install.parent / "child-release"
        child = subprocess.Popen([str(JAVA / "java.exe"), "-cp", str(classpath),
                                  "org.thevoid.port.InstallUseProbe", "hold", str(install), str(ready), str(release)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        wait_file(ready)
        parent = java(classpath, "try", str(install), check=False)
        release.write_text("go", encoding="utf-8")
        stdout, stderr = child.communicate(timeout=20)
        if child.returncode != 0:
            raise SystemExit(stdout + stderr)
        return parent

    other = work / "child-holds" / "game"
    (other / "data").mkdir(parents=True)
    (other / "data" / "info.xml").write_text("<Info/>", encoding="utf-8")
    seen = child_holds(other)
    if seen.returncode != 2 or "in use" not in (seen.stdout or "").lower():
        raise SystemExit("holder in the child was not visible\n" + seen.stdout + seen.stderr)
    print("PASS external holder blocks this process")
    kill_clears(classpath, work / "kill")
    java(classpath, "lifetime", str(work / "lifetime"))
    print("PASS startup lease lifetime")
    kept = released = 0
    for i in range(20):
        seen = java(classpath, "race", str(work / "race" / str(i)))
        text = seen.stdout or ""
        if "PASS lease race kept" in text:
            kept += 1
        elif "PASS lease race released" in text:
            released += 1
        else:
            raise SystemExit("race result was not decided:\n" + text + (seen.stderr or ""))
    print(f"PASS close/keep race (kept={kept} released={released})")
    compile_ui()
    print("PASS test_install_use")


def compile_ui():
    """Every app and launcher source against the API the APK uses. javac only, no dex and no APK.

    android-26.jar has no DisplayCutout, WindowInsetsController, or OnBackInvokedDispatcher.
    The existing UI names those types inside SDK_INT checks, so it cannot be compiled against
    that jar. InstallUse and DataCleanup are compiled against android-26 in compile_android.
    """
    import sys
    sys.path.insert(0, str(ROOT / "tools"))
    from build_game_apk import prepare_launcher
    prepared = prepare_launcher(OUT / "launcher")
    sources = sorted((ROOT / "android/app/src").rglob("*.java")) + [Path(p) for p in prepared["sources"]]
    jar = SDK / "android-37.2" / "android.jar"
    dest = OUT / "ui-android-37.2"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    run([str(JAVA / "javac.exe"), "--release", "8", "-encoding", "UTF-8", "-cp", str(jar),
         "-d", str(dest), *map(str, sources)])
    print("compiled Java UI against android-37.2")


if __name__ == "__main__":
    main()
