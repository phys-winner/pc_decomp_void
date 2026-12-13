"""Absent shadercache, sibling map autoload, and long-lived shader modules.

The lifetime probe links the production module cache and opens a 50-module
native library. The cold probe is a POSIX process: fopen of a missing
shadercache/.. must fail, then production autoload reads the sibling map.
Windows fopen is not that proof. Android cold start stays parent QA.
"""
from pathlib import Path
import hashlib
import os
import shutil
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_android import CLANG, HOST_FLAGS
from build_x86_incremental import compiler_environment
import shaderlib_native as sn

CANONICAL = ROOT / "build/shaderlib/void_shaderlib_native.bin"
CANONICAL_SIZE = 185262464
CANONICAL_SHA = "c1e156fd4302a9c98a5657fc45b2a2bf4d411ac13f143f7dde829e6cfd153e4c"

UNITS = (
    "d3d9_shader.c",
    "d3d9_vk.c",
    "d3d9_ff.c",
    "d3dx9.c",
    "d3dx_ctab.c",
    "void_shaderlib.c",
    "hud.c",
    "shader_warm.c",
    "d3d9_vk_modules.c",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_canonical() -> None:
    if not CANONICAL.is_file():
        raise SystemExit(f"missing {CANONICAL}")
    size = CANONICAL.stat().st_size
    digest = sha256_file(CANONICAL)
    if size != CANONICAL_SIZE or digest != CANONICAL_SHA:
        raise SystemExit(f"canonical library changed: {size} {digest}")


def to_wsl(path: Path) -> str:
    text = path.resolve().as_posix()
    if len(text) > 2 and text[1] == ":":
        return "/mnt/" + text[0].lower() + text[2:]
    return text


def spirv_blob(index: int, salt: int) -> bytes:
    return struct.pack("<6I", 0x07230203, 0x00010000, salt, 8, 0, 0x11110000 + index)


def assert_compressed(path: Path) -> None:
    data = path.read_bytes()
    if data[:4] != b"VSLN":
        raise SystemExit("fixture is not VSLN")
    nmod, mod_off = struct.unpack_from("<II", data, 56)
    decoded = 0
    for index in range(nmod):
        _at, stored, raw, kind = struct.unpack_from("<IIII", data, mod_off + index * 16)
        if kind != sn.KIND_SPIRV:
            continue
        decoded += 1
        # The reader maps a module only when the stored size is the raw size
        # and the bytes start with the SPIR-V magic. Equal size alone is still
        # a zlib decode when the payload is not that magic.
        if stored == raw and data[_at:_at + 4] == b"\x03\x02\x23\x07":
            raise SystemExit(f"SPIR-V module {index} is mapped raw, not a decode")
    if decoded != 50:
        raise SystemExit(f"decoded modules {decoded}")


def build_vsln(dst: Path) -> None:
    last = "no salt worked"
    for salt in range(64):
        modules = sn.Modules()
        ids = []
        try:
            for index in range(50):
                raw = spirv_blob(index, salt)
                stored = sn.compress_spirv(raw)
                if stored == raw or stored[:4] == b"\x03\x02\x23\x07":
                    raise RuntimeError("stored raw")
                ids.append(modules.add(sn.KIND_SPIRV, raw, stored))
            glsl = b"#version 310 es\nvoid main() { gl_Position = vec4(0.0); }\n\0"
            glsl_i = modules.add(sn.KIND_GLSL, glsl)
        except (RuntimeError, SystemExit) as exc:
            last = str(exc)
            continue
        if ids[0] != 0 or len(set(ids)) != 50 or glsl_i != 50:
            last = f"indexes {ids[0]} {glsl_i}"
            continue
        programs = []
        mat_rows = []
        for index, spirv_i in enumerate(ids):
            programs.append({
                "material": index + 1, "stage": 1, "flags": 0, "fill": (0.0, 0.0, 0.0, 1.0),
                "glsl": glsl_i, "spirv": spirv_i, "reflect": sn.NONE,
                "ctab": sn.NONE, "swizzle": sn.NONE,
            })
            mat_rows.append((index + 1, index, 1))
        try:
            sn._write_native(dst, [(0x1111, 0, 0)], programs, mat_rows, [], [], [], modules)
        except SystemExit as exc:
            last = str(exc)
            continue
        assert_compressed(dst)
        return
    raise SystemExit(f"fixture not built: {last}")


def without_shaderlib(env: dict) -> dict:
    cleaned = dict(env)
    cleaned.pop("VOID_SHADERLIB", None)
    return cleaned


def run_lifetime(out: Path, library: Path) -> None:
    compiler, env, _ = compiler_environment()
    exe = out / "module_probe.exe"
    built = subprocess.run(
        [str(compiler), "/nologo", "/O2", "/std:c11", "/W3", "/DVOID_VK_MODULE_TEST",
         "/DVOID_SHADER_REUSE_ALLOC",
         "/I" + str(ROOT / "android/host"),
         str(ROOT / "tests/shader_module_probe.c"),
         str(ROOT / "android/host/d3d9_vk_modules.c"),
         str(ROOT / "android/host/void_shaderlib.c"),
         "/Fo" + str(out) + "\\", "/Fe" + str(exe)],
        cwd=ROOT, env=env, capture_output=True, text=True)
    (out / "module-build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode:
        raise SystemExit(built.stdout + built.stderr)
    ran = subprocess.run([str(exe), str(library)], cwd=ROOT, env=without_shaderlib(env),
                         capture_output=True, text=True)
    (out / "module-run.log").write_text(ran.stdout + ran.stderr, encoding="utf-8")
    sys.stdout.write(ran.stdout)
    if ran.returncode or "PASS shader object lifetime reuse=" not in ran.stdout:
        sys.stderr.write(ran.stderr)
        raise SystemExit(ran.stdout + ran.stderr or f"lifetime exit {ran.returncode}")


def run_cold(out: Path, files: Path, files_bin: Path) -> None:
    root = ROOT.as_posix()
    wsl_root = "/mnt/" + root[0].lower() + root[2:]
    compile_cmd = (
        "gcc -O2 -std=gnu11 -Wall -D__ANDROID__ -D_GNU_SOURCE "
        f"-I{wsl_root}/android/host "
        f"{wsl_root}/tests/shader_cold_probe.c {wsl_root}/android/host/void_shaderlib.c "
        "-o /tmp/shader_cold_probe"
    )
    built = subprocess.run(["wsl", "-e", "bash", "-lc", compile_cmd], capture_output=True, text=True)
    (out / "cold-build.log").write_text(built.stdout + built.stderr, encoding="utf-8")
    if built.returncode:
        sys.stderr.write(built.stdout + built.stderr)
        raise SystemExit(f"POSIX cold compile failed ({built.returncode})")
    wsl_files = to_wsl(files)
    wsl_bin = to_wsl(files_bin)
    run_cmd = f"env -u VOID_SHADERLIB /tmp/shader_cold_probe {wsl_files} {wsl_bin}"
    ran = subprocess.run(["wsl", "-e", "bash", "-lc", run_cmd], capture_output=True, text=True)
    (out / "cold-run.log").write_text(ran.stdout + ran.stderr, encoding="utf-8")
    sys.stdout.write(ran.stdout)
    if ran.returncode or "PASS cold path:" not in ran.stdout:
        sys.stderr.write(ran.stderr)
        raise SystemExit(ran.stdout + ran.stderr or f"cold exit {ran.returncode}")


def compile_api26(out: Path) -> None:
    ff = ROOT / "build/ff-spirv"
    ff_inc = ["-I" + ff.as_posix()] if (ff / "void_ff_spirv.inc").is_file() else []
    editions = {
        "2009": ["-DVOID_ANDROID_APP"],
        "2008": ["-DVOID_ANDROID_APP", "-DVOID_RELEASE", "-Igenerated/tension"],
    }
    logs = []
    failed = []
    for edition, extra in editions.items():
        dest = out / edition
        dest.mkdir(parents=True, exist_ok=True)
        for name in UNITS:
            src = ROOT / "android/host" / name
            obj = dest / (src.stem + ".o")
            flags = list(HOST_FLAGS) + extra
            if name == "d3d9_vk.c":
                flags += ff_inc
            result = subprocess.run(
                [str(CLANG), *flags, "-c", str(src), "-o", str(obj)],
                cwd=ROOT, capture_output=True, text=True)
            logs.append(f"=== {edition} {name} exit {result.returncode}\n{result.stdout}{result.stderr}")
            if result.returncode:
                failed.append(f"{edition} {name}")
                sys.stderr.write(result.stderr)
    (out / "compile.log").write_text("\n".join(logs), encoding="utf-8")
    if failed:
        raise SystemExit("API 26 compile failed: " + ", ".join(failed))
    print(f"PASS: Android API 26 compile, {len(UNITS)} units, editions 2009 and 2008")


def layout(out: Path, library: Path) -> tuple[Path, Path]:
    files = out / "files"
    files_bin = out / "files-bin"
    if files.exists():
        shutil.rmtree(files)
    if files_bin.exists():
        shutil.rmtree(files_bin)
    (files / "shaderwarm").mkdir(parents=True)
    (files / "programcache").mkdir(parents=True)
    files_bin.mkdir(parents=True)
    blob = library.read_bytes()
    packed = files / "packed-lib.bin"
    packed.write_bytes(blob)
    (files_bin / "void_shaderlib.bin").write_bytes(blob)
    # The map names the packed file. A loose void_shaderlib.bin is absent here,
    # so autoload cannot succeed by the bin fallback.
    (files / "void_shaderlib.map").write_text(
        f"offset=0\nlength={len(blob)}\napk={to_wsl(packed)}\n", encoding="ascii")
    (files / "shaderwarm" / "0000000000000001.bin").write_bytes(b"VSW1recipe")
    (files / "shaderpack.bin").write_bytes(b"VSPKpack")
    (files / "programcache" / "0000000000000002.bin").write_bytes(b"PCCHcache")
    return files, files_bin


def main() -> None:
    out = ROOT / "build/shader-cold-lifetime"
    out.mkdir(parents=True, exist_ok=True)
    library = out / "lifetime.vsln"
    build_vsln(library)
    run_lifetime(out, library)
    files, files_bin = layout(out, library)
    run_cold(out, files, files_bin)
    compile_api26(ROOT / "build/session-20261130/shader-api26")
    check_canonical()
    print("PASS: cold path, shader-object lifetime, API 26 compile, canonical library unchanged")


if __name__ == "__main__":
    main()
