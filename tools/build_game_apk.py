"""Package the ARM64 game library into an APK (no Gradle) and optionally install it.

    python tools/build_game_apk.py [--install] [--serial SERIAL]
                                   [--release-only NAME] [--java-only] [--push-lib]
The library comes from tools/build_android.py --shared, packed as an xz
stream per 128 MiB chunk in assets/native (unpacked on the first start by
lib/libvoidxz.so, NativeLibrary.java), with the PE images it was lifted from (assets/lifted, assets/lifted-<release>: Images.java
copies them into the app's files unless /sdcard/TheVoid holds them, as
tools/push_game_data.py puts them); the game's own files are where the
launcher found or unpacked them, the writable profile in that folder's userdata.
--release-only packs one library (void for the 2009 build, or a release
name such as tension); --java-only packs none and no images: the activity
then loads the library pushed into its own files by --push-lib (run-as,
debuggable APK), which keeps iterations on the touch layer to a small install.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import struct
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile
from xml.etree import ElementTree as ET

from build_android import NDK, TOOLCHAIN
from push_game_data import GAMEMODULE_SHA256, LIFTED, sha256
from debug_signer import resolve_debug_signer

ROOT = Path(__file__).resolve().parents[1]
SDK = Path(os.environ.get("ANDROID_SDK", Path.home() / "AppData/Local/Android/Sdk"))
TOOLS = SDK / "build-tools/37.0.0"
ANDROID_JAR = SDK / "platforms/android-37.2/android.jar"
JAVA_HOME = Path(os.environ.get("JAVA_HOME", r"C:\Portable\jdk-24.0.1"))
OUT = ROOT / "build/android-game"
ADB = SDK / "platform-tools/adb.exe"


def launcher_module():
    candidates = [Path(os.environ["PORT_LAUNCHER"])] if os.environ.get("PORT_LAUNCHER") else []
    candidates += [ROOT / "android/launcher", ROOT.parent / "launcher"]
    base = next((p for p in candidates if (p / "tools/launcher.py").is_file()), None)
    if base is None:
        raise SystemExit("Set PORT_LAUNCHER to the shared launcher checkout")
    import importlib.util
    spec = importlib.util.spec_from_file_location("port_launcher", base / "tools/launcher.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def prepare_launcher(out):
    return launcher_module().prepare(ROOT / "android/port.json", ROOT / "android/app/AndroidManifest.xml", out)


def build_probe(out):
    """libportprobe.so: the launcher's check of each Vulkan driver (system, Turnip, PanVK, the
    player's own) in a process of its own, with the formats that driver samples. Built for the
    port's minSdk; the launcher loads it only where a Vulkan mode is offered."""
    if not LAUNCHER_PACKAGE:
        raise SystemExit("the launcher is prepared (compile_ui) before its probe is built")
    return launcher_module().build_probe(out, LAUNCHER_PACKAGE[0], ndk=str(NDK), api=26)


# The app-local Vulkan drivers of port.json's "turnip" and "panvk" modes (android/host/void_vk.c):
# adrenotools with its hooks and libc++_shared, Mesa Turnip, Mesa PanVK. Each library must match its
# SHA-256 in config/vulkan-runtime.json; they are staged in build/vulkan-runtime (or VOID_VULKAN_RUNTIME).
VULKAN_RUNTIME = Path(os.environ.get("VOID_VULKAN_RUNTIME", ROOT / "build/vulkan-runtime"))
VULKAN_COMPONENTS = ("adrenotools", "turnip", "panvk", "libcxx_shared")
# PanVK comes from the one reference build shared by all ports (launcher/drivers/panvk, MANIFEST.json).
PANVK_REFERENCE = Path(os.environ.get("PORT_PANVK_REFERENCE", ROOT.parent / "launcher/drivers/panvk"))


def vulkan_runtime_file(component, name, notice=False):
    if component == "panvk":
        manifest = json.loads((PANVK_REFERENCE / "MANIFEST.json").read_text(encoding="utf-8"))
        return PANVK_REFERENCE / manifest["licence" if notice else "library"]["file"]
    return VULKAN_RUNTIME / "licenses" / name if notice else VULKAN_RUNTIME / name


def vulkan_drivers():
    """[(file, packaged name)] of the driver libraries and of their notices, checked against the pins."""
    pins = json.loads((ROOT / "config/vulkan-runtime.json").read_text(encoding="utf-8"))
    libraries, licenses = [], []
    for component in VULKAN_COMPONENTS:
        for name, digest in pins[component]["runtime"].items():
            path = vulkan_runtime_file(component, name)
            if not path.is_file() or sha256(path) != digest:
                raise SystemExit(f"{path}: missing or not the pinned {component} library ({digest[:12]}...)")
            libraries.append((path, name))
        for name, digest in pins[component]["licenses"].items():
            path = vulkan_runtime_file(component, name, notice=True)
            if not path.is_file() or sha256(path) != digest:
                raise SystemExit(f"{path}: missing or not the pinned {component} notice")
            licenses.append((path, name))
    return libraries, licenses


LAUNCHER_PACKAGE = []   # the Java package the base's sources were written into (compile_ui)


def compile_ui(out):
    prepared = prepare_launcher(out / "launcher")
    LAUNCHER_PACKAGE[:] = [prepared["package"]]
    (out / "classes").mkdir(parents=True, exist_ok=True)
    (out / "dex").mkdir(exist_ok=True)
    run(TOOLS / "aapt2.exe", "compile", "--dir", ROOT / "android/app/res", "-o", out / "res.zip")
    run(TOOLS / "aapt2.exe", "link", "-I", ANDROID_JAR, "--manifest", prepared["manifest"],
        "-A", prepared["assets"], "-o", out / "base.apk", out / "res.zip")
    sources = sorted((ROOT / "android/app/src").rglob("*.java")) + [Path(p) for p in prepared["sources"]]
    run(JAVA_HOME / "bin/javac.exe", "--release", "8", "-encoding", "UTF-8", "-cp", ANDROID_JAR, "-d", out / "classes", *sources)
    run(JAVA_HOME / "bin/jar.exe", "cf", out / "classes.jar", "-C", out / "classes", ".")
    run(TOOLS / "d8.bat", "--lib", ANDROID_JAR, "--min-api", "26", "--output", out / "dex", out / "classes.jar", shell=False)


def repackage_ui(base, out, keystore, skip_scripts=False):
    """Reuse a signed build's native payloads while rebuilding all Java and resources."""
    if base.resolve() == (out / "the-void.apk").resolve():
        raise SystemExit("--base-apk must be outside the output APK path")
    out.mkdir(parents=True, exist_ok=True)
    compile_ui(out)
    if not skip_scripts:
        run(sys.executable, "-B", ROOT / "tools/patch_scripts.py", "--menus-only")
    with zipfile.ZipFile(base) as previous, zipfile.ZipFile(out / "base.apk") as resources, \
            zipfile.ZipFile(out / "unsigned.apk", "w", zipfile.ZIP_DEFLATED, compresslevel=9) as apk:
        for entry in previous.infolist():
            name = entry.filename
            if (name.startswith(("META-INF/", "assets/overrides/", "assets/launcher/", "res/",
                                 "assets/shadercache/"))
                    or name in ("classes.dex", "AndroidManifest.xml", "resources.arsc",
                                "assets/shaderpack.bin", "assets/shaderpack.txt",
                                "assets/void_shaderlib.bin", "assets/void_shaderlib.txt")):
                continue
            apk.writestr(entry, previous.read(entry))
        native_lib = ROOT / "build/shaderlib/void_shaderlib_native.bin"
        if native_lib.is_file():
            apk.write(native_lib, "assets/void_shaderlib.bin", compress_type=zipfile.ZIP_STORED)
        for entry in resources.infolist():
            apk.writestr(entry, resources.read(entry))
        apk.write(out / "dex/classes.dex", "classes.dex")
        for file in sorted((ROOT / "build/overrides").rglob("*")):
            if file.is_file():
                apk.write(file, "assets/overrides/" + file.relative_to(ROOT / "build/overrides").as_posix())
    run(TOOLS / "zipalign.exe", "-f", "-P", "16", "4", out / "unsigned.apk", out / "aligned.apk")
    result = out / "the-void.apk"
    run(TOOLS / "apksigner.bat", "sign", "--ks", keystore, "--ks-pass", "pass:android", "--key-pass", "pass:android",
        "--out", result, out / "aligned.apk")
    run(TOOLS / "apksigner.bat", "verify", "--verbose", result)
    run(TOOLS / "zipalign.exe", "-c", "-P", "16", "4", result)
    with zipfile.ZipFile(base) as previous, zipfile.ZipFile(result) as apk:
        for name in previous.namelist():
            if name.startswith(("assets/native/", "assets/lifted/", "assets/lifted-tension/", "lib/")):
                assert previous.read(name) == apk.read(name), name
    return result


def run(*args, **kwargs):
    result = subprocess.run([str(a) for a in args], capture_output=True, text=True, **kwargs)
    if result.returncode:
        print(result.stdout[-3000:], result.stderr[-3000:])
        raise SystemExit(f"{Path(str(args[0])).name} failed ({result.returncode})")
    return result


XZ_EMBEDDED = ROOT / "reference/xz-embedded"   # dependencies.json (0BSD)
NATIVE_XZ = ROOT / "build/native-xz"


def xz_tool():
    """XZ Utils 5.4+ (the ARM64 branch filter; Python's lzma module lacks it):
    $XZ, the PATH, else Git for Windows' copy."""
    for candidate in (os.environ.get("XZ"), shutil.which("xz"), r"C:\Program Files\Git\mingw64\bin\xz.exe"):
        if candidate and Path(candidate).is_file():
            version = run(candidate, "--robot", "--version").stdout
            number = int(next(line for line in version.splitlines() if line.startswith("XZ_VERSION=")).split("=")[1])
            if number >= 50040002:
                return candidate
    raise SystemExit("xz 5.4 or newer is needed (XZ Utils; Git for Windows has one in mingw64/bin)")


CHUNK = 128 << 20   # NativeLibrary.java / android/unpack/unpack.c take it from assets/native/index.txt


def compress_library(stripped):
    """XZ with ARM64 BCJ and word-aligned LZMA literals (lc=0, lp=2).
    A CHUNK-sized dictionary retains distant repeats; independent streams
    still unpack in parallel, straight into the mapped output dictionary.
    The cache names both the library content and compression profile.
    Returns (path, sha256, sizes)."""
    digest = sha256(stripped)
    out = NATIVE_XZ / f"{stripped.name}.{digest[:16]}.{CHUNK >> 20}m-lp2.xz"
    table = out.with_suffix(".sizes")
    if not (out.is_file() and table.is_file()):
        NATIVE_XZ.mkdir(parents=True, exist_ok=True)
        for old in NATIVE_XZ.glob(f"{stripped.name}.*"):
            old.unlink()
        data = stripped.read_bytes()
        tool = xz_tool()

        def pack(at):
            return subprocess.run([tool, "--stdout", "--arm64", f"--lzma2=preset=9e,dict={CHUNK},lc=0,lp=2,pb=2", "--check=crc32", "--threads=1"],
                                  input=data[at:at + CHUNK], capture_output=True, check=True).stdout

        with ThreadPoolExecutor(max_workers=max(1, (os.cpu_count() or 4) - 2)) as pool:
            streams = list(pool.map(pack, range(0, len(data), CHUNK)))
        part = out.with_suffix(".part")
        part.write_bytes(b"".join(streams))
        table.write_text(",".join(str(len(s)) for s in streams))
        part.replace(out)
    return out, digest, table.read_text()


SHADER_PACK_MAGIC = 0x4B505356   # "VSPK"


def shader_pack(folder):
    """Shader answers as one file: "VSPK", version 1, the entry count, 0; then the
    entries sorted by key, {u64 key, u32 size, u32 kind (0 bytecode, 1 the error
    Windows gives), u64 offset}; then the contents, each distinct one once
    (d3dx9.c reads it; tests/test_apk_package.py checks it)."""
    answers = []
    for f in sorted(Path(folder).glob("*")) if Path(folder).is_dir() else []:
        if f.suffix in (".bin", ".err") and len(f.stem) == 16:
            answers.append((int(f.stem, 16), 0 if f.suffix == ".bin" else 1, f.read_bytes()))
    answers.sort(key=lambda a: a[0])
    keys = [a[0] for a in answers]
    assert len(set(keys)) == len(keys), "a key with both an answer and an error"
    data, where, entries = bytearray(), {}, bytearray()
    header = 16 + 24 * len(answers)
    for key, kind, content in answers:
        at = where.get(content)
        if at is None:
            at = where[content] = header + len(data)
            data += content
            data += b"\0" * (-len(data) % 4)
        entries += struct.pack("<QIIQ", key, len(content), kind, at)
    return struct.pack("<4I", SHADER_PACK_MAGIC, 1, len(answers), 0) + bytes(entries) + bytes(data)


def build_unpacker():
    """libvoidxz.so: XZ Embedded and its JNI entry (android/unpack/unpack.c),
    which unpacks a library from assets/native on the first start."""
    if not (XZ_EMBEDDED / "linux/include/linux/xz.h").is_file():
        raise SystemExit("reference/xz-embedded is missing: tools/fetch_dependencies.ps1")
    out = OUT / "libvoidxz.so"
    xz = XZ_EMBEDDED / "linux/lib/xz"
    run(TOOLCHAIN / "bin/clang.exe", "--target=aarch64-linux-android26", "-O2", "-std=gnu11", "-fPIC", "-shared",
        "-Wall", "-Wextra", "-DXZ_DEC_ARM64", "-DXZ_USE_CRC64", "-DXZ_DEC_SINGLE",
        "-I" + str(XZ_EMBEDDED / "linux/include/linux"), "-I" + str(XZ_EMBEDDED / "userspace"),
        ROOT / "android/unpack/unpack.c", *(xz / name for name in ("xz_crc32.c", "xz_crc64.c", "xz_dec_stream.c",
                                                                  "xz_dec_lzma2.c", "xz_dec_bcj.c")),
        "-Wl,-z,max-page-size=16384", "-Wl,--build-id=sha1", "-Wl,-s", "-pthread", "-landroid", "-llog", "-o", out)
    return out


def lifted_images(release):
    """The images a library was lifted from, as tools/push_game_data.py puts
    them on a phone: the 2009 build's (generated/input and its GameModule.dll)
    or a release's (generated/<release>/input)."""
    if release is None:
        files = [ROOT / "generated/input" / name for name in LIFTED + ["GameModule.dll"]
                 if name != "d3dx9_36.dll"]
        if sha256(files[-1]) != GAMEMODULE_SHA256:
            raise SystemExit("generated/input/GameModule.dll is not the lifted build's (tools/push_game_data.py)")
        return "lifted", files
    # IDA sidecars (.i64, .id0, …) sit next to the images. Only the PE modules ship.
    files = sorted(p for p in (ROOT / "generated" / release / "input").iterdir()
                   if p.is_file() and p.suffix.lower() in {".dll", ".exe"} and p.name != "d3dx9_36.dll")
    return f"lifted-{release}", files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--base-apk", type=Path, help="rebuild UI/scripts, preserve this APK's native payloads")
    parser.add_argument("--serial", default=os.environ.get("VOID_SERIAL"))
    parser.add_argument("--skip-native", action="store_true")
    parser.add_argument("--skip-scripts", action="store_true",
                        help="reuse existing build/overrides without running the script patcher")
    parser.add_argument("--no-publish", action="store_true", help="keep the test APK in build; do not copy it to pub")
    parser.add_argument("--global-regs", action="store_true", help="build_android.py upstream mode (see there)")
    parser.add_argument("--volatile-memory", action="store_true", help="build_android.py upstream mode (see there)")
    parser.add_argument("--release-only", help="pack only this library: void (2009 build) or a release name")
    parser.add_argument("--java-only", action="store_true", help="no native library in the APK (see --push-lib)")
    parser.add_argument("--push-lib", action="store_true",
                        help="copy the built libraries into the installed app's files (development)")
    args = parser.parse_args()
    if args.skip_scripts and not any(p.is_file() for p in (ROOT / "build/overrides").rglob("*")):
        parser.error("--skip-scripts requires existing nonempty build/overrides")
    if (args.install or args.push_lib) and not args.serial:
        parser.error("--serial or VOID_SERIAL is required for --install/--push-lib")
    if args.java_only:
        args.skip_native = True
    signer = resolve_debug_signer(JAVA_HOME / "bin/keytool.exe", ROOT)
    keystore = Path(signer["keystore"])
    print("Debug signer certificate SHA-256: " + signer["certificate_sha256"])
    if args.base_apk:
        if not args.no_publish:
            parser.error("--base-apk requires --no-publish")
        apk = repackage_ui(args.base_apk, OUT, keystore, skip_scripts=args.skip_scripts)
        if args.install:
            run(ADB, "-s", args.serial, "install", "-r", apk)
        print(apk)
        return
    modes = [(flag, name) for flag, name, on in (("--global-regs", "globalregs", args.global_regs),
                                                 ("--volatile-memory", "volatilemem", args.volatile_memory)) if on]
    want_2009 = args.release_only in (None, "void")
    if not args.skip_native and want_2009:
        subprocess.run([sys.executable, str(ROOT / "tools/build_android.py"), "--shared", "--jobs", "12",
                        *(flag for flag, _ in modes)], check=True)
    library = ROOT / ("build/arm64-" + "-".join(name for _, name in modes) if modes else "build/arm64") / "libvoid.so"
    # Other releases lifted by tools/lift_release.py (the 2008 Polish "Tension"):
    # each runs its own library, which the activity picks for that release.
    releases, release_names = [], []
    for config in sorted((ROOT / "config/releases").glob("*.json")):
        name = config.stem
        if not (ROOT / "generated" / name / "release.json").is_file():
            continue
        if args.release_only not in (None, name):
            continue
        if not args.skip_native:
            subprocess.run([sys.executable, str(ROOT / "tools/build_android.py"), "--shared", "--jobs", "12",
                            "--release", name], check=True)
        releases.append(ROOT / f"build/arm64-{name}" / f"libvoid_{name}.so")
        release_names.append(name)
    if OUT.exists():
        OUT.resolve().relative_to(ROOT.resolve())
        shutil.rmtree(OUT)
    (OUT / "classes").mkdir(parents=True)
    (OUT / "dex").mkdir()
    # Resources: the launcher's adaptive icon (android/app/res).
    compile_ui(OUT)
    # The port's patched game scripts (tools/patch_scripts.py): the activity
    # installs those made from the running release's originals.
    if not args.skip_scripts:
        run(sys.executable, ROOT / "tools/patch_scripts.py")
    overrides = ROOT / "build/overrides"
    unsigned = OUT / "unsigned.apk"
    shutil.copy(OUT / "base.apk", unsigned)
    with zipfile.ZipFile(unsigned, "a", zipfile.ZIP_DEFLATED, compresslevel=9) as apk:
        apk.write(OUT / "dex/classes.dex", "classes.dex")
        for f in sorted(overrides.rglob("*")):
            if f.is_file():
                apk.write(f, "assets/overrides/" + f.relative_to(overrides).as_posix())
        # Native shader library only (ZIP_STORED so the process can map the APK
        # range). assets/shadercache and assets/shaderpack.bin are not shipped.
        shaderlib = ROOT / "build/shaderlib/void_shaderlib_native.bin"
        if not shaderlib.is_file():
            raise SystemExit("missing build/shaderlib/void_shaderlib_native.bin")
        apk.write(shaderlib, "assets/void_shaderlib.bin", compress_type=zipfile.ZIP_STORED)
        print(f"shader library stored: {shaderlib.stat().st_size / 1e6:.1f} MB")
        recipes = sorted((ROOT / "build/shaderwarm").glob("*.bin"))
        for f in recipes:
            apk.write(f, "assets/shaderwarm/" + f.name)
        apk.writestr("assets/shaderwarm/index.txt", "".join(f"{f.name} {f.stat().st_size} {sha256(f)}\n" for f in recipes))
        # The unpacker of the libraries below (NativeLibrary.java): a few KB.
        apk.write(build_unpacker(), "lib/arm64-v8a/libvoidxz.so")
        # The launcher's texture converter (Textures.java, tools/build_texconv.py): DXT into ETC2/ASTC.
        run(sys.executable, "-B", ROOT / "tools/build_texconv.py")
        texconv = ROOT / "build/arm64-texconv/libtexconv.so"
        stripped_texconv = OUT / "libtexconv.so"
        run(TOOLCHAIN / "bin/llvm-strip.exe", "--strip-unneeded", "-o", stripped_texconv, texconv)
        apk.write(stripped_texconv, "lib/arm64-v8a/libtexconv.so")
        # Its encoders' licenses go with their binary form (Apache-2.0, BSD-3-Clause).
        apk.write(ROOT / "reference/astcenc/LICENSE.txt", "assets/licenses/astcenc.txt")
        apk.write(ROOT / "reference/etcpak/LICENSE.txt", "assets/licenses/etcpak.txt")
        apk.write(ROOT / "LICENSE", "assets/licenses/GPL-3.0.txt")
        apk.write(ROOT / "THIRD_PARTY_NOTICES.md", "assets/licenses/THIRD_PARTY_NOTICES.md")
        if not args.java_only:
            # Keep the build's symbols for diagnostics; only strip APK copies.
            # Exactly two engines. Measurement omitted libvoid_common.so.
            # validate_package rechecks both manifests; a stale manifest fails
            # until the parent remeasures after audio overrides settle.
            from common_lib import validate_package
            engines = {}
            if want_2009:
                engines["2009"] = str(library)
            for name, path in zip(release_names, releases):
                if name == "tension":
                    engines["2008"] = str(path)
            if set(engines) != {"2009", "2008"} and args.release_only is None:
                raise SystemExit("the default package needs the 2009 and 2008 engines")
            validate_package(engines)
            run(sys.executable, "-B", str(ROOT / "tools/stage_native_shader_images.py"),
                "--library", str(shaderlib))
            stripped = []
            for native in ([library] if want_2009 else []) + releases:
                stripped.append(OUT / native.name)
                run(TOOLCHAIN / "bin/llvm-strip.exe", "--strip-unneeded", "-o", stripped[-1], native)
            packed = [compress_library(lib) for lib in stripped]
            index = []
            for lib, (xz, digest, sizes) in zip(stripped, packed):
                apk.write(xz, f"assets/native/{lib.name}.xz", compress_type=zipfile.ZIP_STORED)
                index.append(f"{lib.name} {lib.stat().st_size} {digest} {CHUNK} {sizes}\n")
                print(f"{lib.name}: {lib.stat().st_size / 1e6:.1f} MB, packed {xz.stat().st_size / 1e6:.1f} MB")
                lib.unlink()
            apk.writestr("assets/native/index.txt", "".join(index))
            # Each library's images, so that a phone needs only the game's files.
            image_assets = {}
            tension = json.loads((ROOT / "config/releases/tension.json").read_text())
            originals = {m["name"] + (".exe" if m["name"] == "Game" else ".dll"): m["sha256"]
                         for m in tension["modules"] if m["name"] in ("Game", "GameModule")}
            staged_root = ROOT / "build/session-20261130/native-image-shaders/staged"
            image_sets = []
            if want_2009:
                image_sets.append(lifted_images(None))
            image_sets.extend(lifted_images(n) for n in release_names)
            for folder, sources in image_sets:
                files = []
                for source in sources:
                    staged = staged_root / folder / source.name
                    if not staged.is_file():
                        raise SystemExit(f"missing staged image {staged}")
                    files.append(staged)
                index = []
                for f in files:
                    digest, size = sha256(f), f.stat().st_size
                    reference = ""
                    if folder == "lifted-tension" and f.name in originals and digest == originals[f.name]:
                        reference = "game:bin/win32/" + f.name
                    elif digest in image_assets:
                        reference = "apk:" + image_assets[digest]
                    else:
                        asset = f"{folder}/{f.name}"
                        apk.write(f, "assets/" + asset)
                        image_assets[digest] = asset
                    index.append(f"{f.name} {size} {digest}" + (" " + reference if reference else "") + "\n")
                apk.writestr(f"assets/{folder}/index.txt", "".join(index))
    aligned = OUT / "aligned.apk"
    run(TOOLS / "zipalign.exe", "-f", "-P", "16", "4", unsigned, aligned)   # stored .so entries on 16 KB pages
    apk = OUT / "the-void.apk"
    run(TOOLS / "apksigner.bat", "sign", "--ks", keystore, "--ks-pass", "pass:android", "--key-pass", "pass:android",
        "--out", apk, aligned)
    run(TOOLS / "apksigner.bat", "verify", "--verbose", apk)
    run(TOOLS / "zipalign.exe", "-c", "-P", "16", "4", apk)
    print(f"APK: {apk} ({apk.stat().st_size / 1e6:.1f} MB)")
    if not args.no_publish and not args.java_only and args.release_only is None and not modes:
        version = ET.parse(ROOT / "android/app/AndroidManifest.xml").getroot().get(
            "{http://schemas.android.com/apk/res/android}versionName")
        published = ROOT / "pub" / f"the-void-{version}-{sha256(apk)[:8]}.apk"
        published.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(apk, published)
        print(f"Release: {published}")
    if args.install:
        run(ADB, "-s", args.serial, "install", "-r", "-g", apk)
        print("installed")
        if not args.java_only and not args.push_lib:
            # A full APK runs its own libraries: drop development copies (they would win).
            subprocess.run([str(ADB), "-s", args.serial, "shell", "run-as org.thevoid.port sh -c 'rm -f files/lib*.so'"],
                           capture_output=True)
    if args.push_lib:
        for lib in ([library] if want_2009 else []) + releases:
            run(ADB, "-s", args.serial, "push", lib, f"/data/local/tmp/void/{lib.name}")
            run(ADB, "-s", args.serial, "shell", f"run-as org.thevoid.port sh -c 'mkdir -p files && "
                f"cp /data/local/tmp/void/{lib.name} files/{lib.name}.new && mv files/{lib.name}.new files/{lib.name}'")
            print(f"pushed {lib.name} into the app's files")


if __name__ == "__main__":
    main()
