"""Run production D3DCOLOR vertex variants and the original COLOR variants on Mesa GLES."""
import mmap
import os
from pathlib import Path
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "build/shaderlib/void_shaderlib_native.bin"
COLOR_PROGRAMS = (44121, 28017, 53829)


def main():
    if os.name == "nt":
        run = subprocess.run(["wsl", "--cd", str(ROOT), "-e", "python3", "-B",
                              "tests/test_gles_bgra_inputs.py"], stdout=subprocess.PIPE)
        sys.stdout.buffer.write(run.stdout)
        run.check_returncode()
        return
    host = ROOT / "android/host"
    out = ROOT / "build/gles-bgra-test"
    out.mkdir(parents=True, exist_ok=True)
    source = (host / "d3d9_shader.c").read_text()
    begin = source.index("static char *vertex_source(")
    end = source.index("static GLuint vertex_variant(", begin)
    (out / "variant.inc").write_text(source[begin:end])
    # The compatibility oracle is the VSLN's original preconverted COLOR stage.
    with LIBRARY.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        assert data[:4] == b"VSLN"
        programs, = struct.unpack_from("<I", data, 28)
        modules, = struct.unpack_from("<I", data, 60)
        for index in COLOR_PROGRAMS:
            module, = struct.unpack_from("<I", data, programs + index * 64 + 24)
            offset, length, raw, kind = struct.unpack_from("<4I", data, modules + module * 16)
            assert kind == 5 and length == raw and data[offset + length - 1] == 0
            (out / f"{index}.glsl").write_bytes(data[offset:offset + length])
    subprocess.run(["gcc", "-O2", "-Wall", "-I", str(out), "-I", str(host),
                    str(ROOT / "tests/gles_bgra_probe.c"), str(host / "void_shaderlib.c"),
                    "-o", "probe", "-lEGL", "-lGLESv2", "-lm"], cwd=out, check=True)
    env = dict(os.environ, EGL_PLATFORM="surfaceless", LIBGL_ALWAYS_SOFTWARE="1",
               GALLIUM_DRIVER="llvmpipe", MESA_SHADER_CACHE_DISABLE="true")
    subprocess.run(["./probe", str(LIBRARY), *map(str, COLOR_PROGRAMS)], cwd=out, env=env, check=True)


if __name__ == "__main__":
    main()
