"""Mali L0001: fixed-function ESSL 3.10 did not link with effect ESSL 3.00.

The production fixed-function vertex shader is the native library entry
0xF000000000000001. Effect stages are the same library. A strict ES 3.2
linker (Mesa llvmpipe here, Mali on the phone) requires one language version
and matching explicit locations. The old mix is the negative control.
"""
from pathlib import Path
import re
import struct
import subprocess
import zlib

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "build/shaderlib/void_shaderlib_native.bin"
FF_VS = 0xF000000000000001
FF_PS_TC0 = 0xF000000000001004
FILM = 25017
PROG_VS = 11

ALPHA = (
    "uniform int vpAlphaFunc;\nuniform float vpAlphaRef;\n"
    "void void_alpha_test() {\n"
    "\tfloat a = floor(clamp(ps_oC0.a, 0.0, 1.0) * 255.0 + 0.5);\n"
    "\tbool pass = true;\n"
    "\tif (vpAlphaFunc == 1) pass = false;\n"
    "\telse if (vpAlphaFunc == 2) pass = a < vpAlphaRef;\n"
    "\telse if (vpAlphaFunc == 3) pass = a == vpAlphaRef;\n"
    "\telse if (vpAlphaFunc == 4) pass = a <= vpAlphaRef;\n"
    "\telse if (vpAlphaFunc == 5) pass = a > vpAlphaRef;\n"
    "\telse if (vpAlphaFunc == 6) pass = a != vpAlphaRef;\n"
    "\telse if (vpAlphaFunc == 7) pass = a >= vpAlphaRef;\n"
    "\tif (!pass) discard;\n}\n"
)


def wsl(path: Path) -> str:
    path = path.resolve()
    return "/mnt/" + path.drive[0].lower() + path.as_posix()[2:]


def load_library():
    data = LIBRARY.read_bytes()
    if data[:4] != b"VSLN":
        raise SystemExit("native library is not VSLN")
    nident, nprog = struct.unpack_from("<II", data, 8)
    ident_off, prog_off = struct.unpack_from("<II", data, 24)
    nmod, mod_off = struct.unpack_from("<II", data, 56)
    mods = [struct.unpack_from("<IIII", data, mod_off + i * 16) for i in range(nmod)]

    def find(key):
        lo, hi = 0, nident
        while lo < hi:
            mid = (lo + hi) // 2
            got, program, _flags = struct.unpack_from("<QII", data, ident_off + mid * 16)
            if got < key:
                lo = mid + 1
            elif got > key:
                hi = mid
            else:
                return program
        raise SystemExit(f"missing {key:016x}")

    def glsl(program):
        index = struct.unpack_from("<I", data, prog_off + program * 64 + 8)[0]
        at, stored, raw, kind = mods[index]
        if kind != 1:
            raise SystemExit("glsl module kind")
        text = zlib.decompress(data[at:at + stored])
        if len(text) != raw or not text.endswith(b"\0"):
            raise SystemExit("glsl module")
        return text[:-1].decode("utf-8")

    return glsl(find(FF_VS)), glsl(find(FF_PS_TC0)), glsl(FILM), glsl(PROG_VS)


def with_alpha(text: str) -> str:
    if "void void_alpha_test" in text:
        return text
    at = text.find("void main()")
    if at < 0:
        raise SystemExit("pixel shader has no main")
    return text[:at] + ALPHA + text[at:]


def old_contract(text: str) -> str:
    """The pre-fix effect stage: ESSL 3.00 and no explicit locations."""
    text = text.replace("#version 310 es", "#version 300 es", 1)
    return re.sub(r"layout\(location = \d+\) ", "", text)


def main():
    ff_vs, ff_ps, film, prog_vs = load_library()
    if not ff_vs.startswith("#version 310 es\n"):
        raise SystemExit(ff_vs.splitlines()[0])
    if "layout(location = 0) out vec4 io_5_0;" not in ff_vs:
        raise SystemExit("fixed vertex output location missing")
    if "uvec4 state" not in ff_vs or "ps_state" in ff_vs:
        raise SystemExit("fixed vertex state member changed")
    if "uvec4 ps_state" not in ff_ps or re.search(r"\bstate\b", ff_ps):
        raise SystemExit("fixed fragment state still collides")
    if "layout(location = 0) in highp vec4 io_5_0;" not in ff_ps:
        raise SystemExit("fixed fragment input location missing")
    if not film.startswith("#version 310 es\n") or "layout(location = 0) in highp vec4 io_5_0;" not in film:
        raise SystemExit("film pixel shader is not on the 310 es location contract")
    if "layout(location = 0) out highp vec4 io_5_0;" not in prog_vs:
        raise SystemExit("programmable vertex output location missing")
    film = with_alpha(film)
    negative = old_contract(film)
    if "#version 300 es" not in negative or "layout(location" in negative:
        raise SystemExit("negative control was not the old mix")
    out = ROOT / "build/gles-language-test"
    out.mkdir(parents=True, exist_ok=True)
    names = {
        "ff_vs.glsl": ff_vs,
        "ff_ps.glsl": ff_ps,
        "film.glsl": film,
        "prog_vs.glsl": prog_vs,
        "film_old.glsl": negative,
    }
    for name, text in names.items():
        (out / name).write_text(text, encoding="utf-8", newline="\n")
    probe = ROOT / "tests/gles_link_probe.c"
    exe = out / "link_probe"
    built = subprocess.run(
        ["wsl", "-e", "bash", "-lc",
         f"cd {wsl(out)} && gcc -O2 -std=gnu11 -Wall {wsl(probe)} -o link_probe -lEGL -lGLESv2"],
        capture_output=True, text=True)
    if built.returncode:
        raise SystemExit(built.stderr or built.stdout or "gcc failed")
    args = " ".join([
        f"{wsl(out / 'ff_vs.glsl')} {wsl(out / 'film.glsl')} OK",
        f"{wsl(out / 'ff_vs.glsl')} {wsl(out / 'ff_ps.glsl')} OK",
        f"{wsl(out / 'prog_vs.glsl')} {wsl(out / 'ff_ps.glsl')} OK",
        f"{wsl(out / 'prog_vs.glsl')} {wsl(out / 'film.glsl')} OK",
        f"{wsl(out / 'ff_vs.glsl')} {wsl(out / 'film_old.glsl')} FAIL",
    ])
    ran = subprocess.run(
        ["wsl", "-e", "bash", "-lc",
         "EGL_PLATFORM=surfaceless LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe "
         f"{wsl(exe)} {args}"],
        capture_output=True, text=True)
    print(ran.stdout, end="")
    if ran.returncode or "FAIL " in ran.stdout or ran.stdout.count("PASS ") < 5:
        raise SystemExit(ran.stderr or ran.stdout or f"exit {ran.returncode}")
    if "llvmpipe" not in ran.stdout or "OpenGL ES 3.2" not in ran.stdout:
        raise SystemExit("link did not run on llvmpipe ES 3.2")
    print("PASS: production GLES stages link; the old 300 es mix does not")


if __name__ == "__main__":
    main()
