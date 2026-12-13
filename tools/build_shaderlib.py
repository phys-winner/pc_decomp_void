"""Pack preconverted GLSL ES and SPIR-V for both pinned editions.

Identities are the pregen-results filenames (the engine FNV-1a cache key).
One program is built per unique bytecode. Recorded compiler failures stay
errors. The game never translates bytecode.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_x86_incremental import compiler_environment

PREGEN = ROOT / "build/shadercache/pregen-results"
OUT = ROOT / "build/shaderlib"
UNIQUE = OUT / "unique"
FNV_OFFSET = 0xCBF29CE484222325
FILL_DEFAULT = (0.92156863, 0.79607844, 0.49803922, 1.0)


def fnv64(data: bytes, h: int = FNV_OFFSET) -> int:
    for b in data:
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


# Lines that only move the scene (light count, fog, lightmap). Dropping them
# keeps one family for every variant of the same generated body. hdr_enabled
# stays, so effect 30 and 30h do not share a row. Flags are not part of the key.
# void_shader_family_key in android/host/void_shaderlib.c hashes the same bytes.
SCENE_AXIS = (
    b"TotalLights",
    b"LightDirectionOrPosition",
    b"LightColor",
    b"ShadowTex",
    b"tex2Dprojected",
    b"calcFog",
    b"Lightmap",
    b"LightingScale",
    b"SRGrow",
    b"SRScale",
    b"BTextureNormalize",
    b"NormalizeWithTexture",
)


def normalize_family_source(source: bytes) -> bytes:
    """CRLF and CR become LF. Scene-axis lines are omitted. The rest join on LF."""
    if isinstance(source, str):
        source = source.encode("utf-8")
    text = source.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    kept = [line for line in text.split(b"\n") if not any(tok in line for tok in SCENE_AXIS)]
    return b"\n".join(kept)


def family_key(profile: str, function: str, source: bytes) -> int:
    """FNV-1a of profile, function, and the source with scene-axis lines removed."""
    if isinstance(source, str):
        source = source.encode("utf-8")
    h = fnv64(profile.encode("utf-8") + b"\0")
    h = fnv64(function.encode("utf-8") + b"\0", h)
    return fnv64(normalize_family_source(source), h)


def find_glslc() -> Path:
    """Newest NDK glslc that accepts Vulkan 1.1. ANDROID_NDK_HOME may be an old NDK."""
    roots = []
    for key in ("ANDROID_NDK", "ANDROID_NDK_HOME", "ANDROID_NDK_ROOT"):
        if os.environ.get(key):
            roots.append(Path(os.environ[key]))
    bases = []
    for key in ("ANDROID_SDK_ROOT", "ANDROID_HOME"):
        if os.environ.get(key):
            bases.append(Path(os.environ[key]) / "ndk")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        bases.append(Path(local) / "Android/Sdk/ndk")
    for base in bases:
        if base.is_dir():
            roots.extend(p for p in base.iterdir() if p.is_dir())
    seen = set()
    candidates = []
    for root in roots:
        exe = root / "shader-tools/windows-x86_64/glslc.exe"
        key = str(exe).lower()
        if exe.is_file() and key not in seen:
            seen.add(key)
            candidates.append(exe)
    candidates.sort(key=lambda path: str(path), reverse=True)
    for exe in candidates:
        run = subprocess.run([str(exe), "--help"], capture_output=True, text=True)
        text = (run.stdout or "") + (run.stderr or "")
        if "vulkan1.1" in text and "fauto-bind-uniforms" in text:
            return exe
    raise SystemExit("glslc with Vulkan 1.1 was not found under the Android NDK")


def representative_spirv() -> bytes:
    text = (ROOT / "android/host/void_fill_frag.inc").read_text(encoding="utf-8")
    nums = [int(tok[:-1]) for tok in re.findall(r"\d+u", text)]
    blob = struct.pack("<" + "I" * len(nums), *nums)
    if blob[:4] != b"\x03\x02\x23\x07":
        raise SystemExit("representative SPIR-V magic mismatch")
    return blob


def group(limit: int):
    UNIQUE.mkdir(parents=True, exist_ok=True)
    bins = {}
    idents = []
    errs = []
    bin_keys = set()
    names = os.listdir(PREGEN)
    done = 0
    for name in names:
        path = PREGEN / name
        if name.endswith(".bin"):
            data = path.read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            key = int(name[:-4], 16)
            bin_keys.add(key)
            if sha not in bins:
                dest = UNIQUE / f"{sha}.bin"
                if not dest.exists():
                    try:
                        os.link(path, dest)
                    except OSError:
                        dest.write_bytes(data)
                bins[sha] = dest
            idents.append((key, sha))
            done += 1
            if done % 20000 == 0:
                print(f"grouped {done} unique {len(bins)}", flush=True)
        elif name.endswith(".err"):
            errs.append((int(name[:-4], 16), path))
    errs = [(key, path) for key, path in errs if key not in bin_keys]
    shas = sorted(bins)
    if limit:
        keep = set(shas[:limit])
        bins = {sha: bins[sha] for sha in keep}
        idents = [(key, sha) for key, sha in idents if sha in keep]
        errs = errs[: min(32, len(errs))]
    print(f"bins {done} unique {len(bins)} idents {len(idents)} errs {len(errs)}", flush=True)
    return bins, idents, errs


def build_translator() -> Path:
    """Offline bytecode/listing to GLSL. The assembler profile stays enabled.
    MojoShader is not linked into the game."""
    exe = OUT / "shaderlib_translate.exe"
    src = ROOT / "tools/shaderlib_translate.c"
    from build_android import MOJO_SOURCES, fix_mojo_ps3_semantics
    mojo = ROOT / "reference/mojoshader"
    OUT.mkdir(parents=True, exist_ok=True)
    patched = OUT / "mojoshader_assembler.c"
    patched.write_bytes(fix_mojo_ps3_semantics((mojo / "mojoshader_assembler.c").read_bytes()))
    sources = []
    for name in MOJO_SOURCES:
        sources.append(patched if name == "mojoshader_assembler.c" else mojo / name)
    if exe.exists() and exe.stat().st_mtime >= src.stat().st_mtime and exe.stat().st_mtime >= patched.stat().st_mtime:
        return exe
    compiler, env, _ = compiler_environment()
    disabled = ["HLSL", "ARB1", "ARB1_NV", "METAL", "SPIRV", "GLSPIRV", "GLSL120"]
    command = [str(compiler), "/nologo", "/O2", "/W3", "/std:c11", "/D_CRT_SECURE_NO_WARNINGS",
               "/DMOJOSHADER_FLIP_RENDERTARGET", "/DMOJOSHADER_DEPTH_CLIPPING",
               *["/DSUPPORT_PROFILE_" + name + "=0" for name in disabled],
               "/I" + str(mojo), "/I" + str(ROOT / "android/runtime"),
               str(src), *map(str, sources),
               "/Fo" + str(OUT) + "\\", "/Fe" + str(exe)]
    run = subprocess.run(command, env=env, capture_output=True, text=True)
    (OUT / "translate-build.log").write_text(run.stdout + run.stderr, encoding="utf-8")
    if run.returncode != 0:
        raise SystemExit(run.stdout + run.stderr)
    return exe


def translate(bins: dict):
    list_path = OUT / "unique-list.txt"
    list_path.write_text("".join(str(path) + "\n" for path in bins.values()), encoding="utf-8")
    exe = build_translator()
    run = subprocess.run([str(exe), str(list_path)], capture_output=True, text=True)
    (OUT / "translate.log").write_text(run.stdout + run.stderr, encoding="utf-8")
    print(run.stderr.strip() or run.stdout.strip(), flush=True)
    if run.returncode != 0:
        raise SystemExit("translator failed")


# Every io_<usage>_<index> in the closed library. A name keeps one location in
# both stages. Texcoord 0-15 and color 0-11 are the whole set (28).
_IO_LOCATION = {
    (5, 0): 0, (5, 1): 1, (5, 2): 2, (5, 3): 3, (5, 4): 4, (5, 5): 5, (5, 6): 6, (5, 7): 7,
    (5, 8): 8, (5, 9): 9, (5, 10): 10, (5, 11): 11, (5, 12): 12, (5, 13): 13, (5, 14): 14, (5, 15): 15,
    (10, 0): 16, (10, 1): 17, (10, 2): 18, (10, 3): 19, (10, 4): 20, (10, 5): 21,
    (10, 6): 22, (10, 7): 23, (10, 8): 24, (10, 9): 25, (10, 10): 26, (10, 11): 27,
}


def _io_location(usage: int, index: int) -> int:
    return _IO_LOCATION.get((usage, index), 28 + (usage + index) % 4)


def _fix_address_moves(text: str) -> str:
    """vs_1_x mov into a0 is a float assignment. GLSL ES requires a cast.

    D3D floors that move. The GLES host does the same in d3d9_shader.c.
    """
    out = []
    for line in text.splitlines():
        stripped = line.lstrip(" \t")
        indent = line[:len(line) - len(stripped)]
        match = re.match(r"vs_a0\.([xyzw]+) = (?!int\()(?!ivec)(.+);$", stripped)
        if not match:
            out.append(line)
            continue
        mask, expr = match.group(1), match.group(2).strip()
        if len(mask) == 1:
            out.append(f"{indent}vs_a0.{mask} = int(floor({expr}));")
        else:
            out.append(f"{indent}vs_a0.{mask} = ivec{len(mask)}(floor({expr}));")
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def _fix_pixel_varyings(text: str) -> str:
    """ps_1_x initializes a temp from an io_ varying it never declares.

    GLSL ES also rejects that initializer at global scope. Declare the
    varying and move the copy to the start of main, as d3d9_shader.c does.
    """
    decls = []
    for match in re.finditer(r"(?<![\w])io_(\d+)_(\d+)", text):
        decl = f"in highp vec4 io_{match.group(1)}_{match.group(2)};"
        if decl in text or decl in decls:
            continue
        decls.append(decl)
    moved = []
    body = []
    for line in text.splitlines():
        match = re.match(r"vec4 (ps_[A-Za-z_0-9]+) = io_(\d+)_(\d+);$", line.strip())
        if match:
            body.append(f"vec4 {match.group(1)};")
            moved.append(f"\t{match.group(1)} = io_{match.group(2)}_{match.group(3)};")
        else:
            body.append(line)
    if not decls and not moved:
        return text
    out = []
    inserted = False
    for line in body:
        if not inserted and line.strip().startswith("void main()"):
            out.extend(decls)
            inserted = True
        out.append(line)
    text = "\n".join(out) + "\n"
    if not moved:
        return text
    main = text.find("void main()")
    brace = text.find("{", main)
    if main < 0 or brace < 0:
        return text
    return text[:brace + 1] + "\n" + "\n".join(moved) + text[brace + 1:]


def _es_shader_fixes(text: str, stage: int) -> str:
    if stage == 0:
        return _fix_address_moves(text)
    text = _fix_pixel_varyings(text)
    return text.replace("precision mediump float;", "precision highp float;", 1)


def _vulkan_patches(text: str, stage: int) -> str:
    """The same source fixes the GL path applies at draw time, plus Vulkan depth.

    GL rewrites clip z into [-1, 1]. Vulkan clip z is [0, 1], so that line is
    dropped. vpFlip stays: the draw sets it to -1 and a positive viewport, which
    is Vulkan's top-left framebuffer.
    """
    text = text.replace("\0", "")
    if stage == 0:
        decl = "uniform float vpFlip;"
        flip = "gl_Position.y = gl_Position.y * vpFlip;"
        if decl in text and flip in text and "uniform vec2 vpHalfPixel;" not in text:
            text = text.replace(decl, decl + "\nuniform vec2 vpHalfPixel;", 1)
            text = text.replace(flip, flip + "\n\tgl_Position.xy += vpHalfPixel * gl_Position.w;", 1)
        text = text.replace("gl_Position.z = gl_Position.z * 2.0 - gl_Position.w;", "")
        return text
    main = text.find("void main()")
    if main < 0 or "ps_oC0" not in text or "void void_alpha_test()" in text:
        return text
    alpha = (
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
    text = text[:main] + alpha + text[main:]
    out = []
    i = 0
    depth = 0
    seen_main = False
    while i < len(text):
        if not seen_main and text.startswith("void main()", i):
            seen_main = True
        if seen_main:
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    out.append("\tvoid_alpha_test();\n")
                    out.append(text[i:])
                    return "".join(out)
            if text.startswith("return;", i) and (i == 0 or not text[i - 1].isalnum()):
                out.append("{ void_alpha_test(); return; }")
                i += 7
                continue
        out.append(text[i])
        i += 1
    return "".join(out)


def vulkanize_glsl(text: str, stage: int = 0) -> str:
    """GLSL ES from the offline translator, adjusted so glslc can emit SPIR-V.

    GLES keeps loose uniforms. Vulkan puts each stage's uniforms in its own
    set so a vertex block and a fragment block can be bound together. Samplers
    keep the D3D sampler index as their binding. A trailing NUL is not source.
    Address moves and ps_1_x varyings get the same repairs as the GLES host.
    """
    text = _es_shader_fixes(text, stage)
    text = _vulkan_patches(text, stage)
    if "#version 300 es" in text:
        text = text.replace("#version 300 es", "#version 310 es", 1)
    elif not text.startswith("#version"):
        text = "#version 310 es\n" + text
    text = text.replace("const vec4 void_fill", "const highp vec4 void_fill")
    attr_loc = 0
    lines = text.splitlines()
    loose = []
    body = []
    injected = False
    sampler_line = re.compile(
        r"^uniform\s+(sampler2D|samplerCube|sampler3D|sampler2DShadow)\s+((?:ps|vs)_s(\d+))\s*;\s*$")
    io_line = re.compile(
        r"^(?P<pre>(?:centroid\s+)?)(?P<dir>in|out)\s+(?P<prec>highp\s+|mediump\s+|lowp\s+)?"
        r"(?P<ty>vec4|vec3|vec2|float)\s+io_(?P<u>\d+)_(?P<i>\d+)\s*;\s*$")
    attr_line = re.compile(
        r"^in\s+(?P<prec>highp\s+|mediump\s+|lowp\s+)?vec4\s+(?P<name>vs_\w+)\s*;\s*$")
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#version") and not injected:
            body.append(line)
            body.append("precision highp float;")
            body.append("precision highp int;")
            body.append("precision highp sampler2D;")
            body.append("precision highp sampler3D;")
            body.append("precision highp samplerCube;")
            injected = True
            continue
        sm = sampler_line.match(stripped)
        if sm:
            which, name, index = sm.group(1), sm.group(2), int(sm.group(3))
            dset = 3 if name.startswith("vs_") else 2
            body.append(f"layout(set = {dset}, binding = {index}) uniform {which} {name};")
            continue
        io = io_line.match(stripped)
        if io:
            loc = _io_location(int(io.group("u")), int(io.group("i")))
            prec = io.group("prec") or ""
            body.append(f"layout(location = {loc}) {io.group('pre')}{io.group('dir')} {prec}{io.group('ty')} "
                        f"io_{io.group('u')}_{io.group('i')};")
            continue
        at = attr_line.match(stripped)
        if at and stage == 0:
            prec = at.group("prec") or ""
            body.append(f"layout(location = {attr_loc}) in {prec}vec4 {at.group('name')};")
            attr_loc += 1
            continue
        if (stripped.startswith("uniform ") and "sampler" not in stripped and "image2D" not in stripped
                and not stripped.startswith("layout(")):
            decl = re.sub(r"^uniform\s+", "", stripped)
            if decl and not decl.endswith(";"):
                decl += ";"
            if decl:
                loose.append(decl)
            continue
        body.append(line)
    if loose:
        dset = 0 if stage == 0 else 1
        block = [f"layout(set = {dset}, binding = 0) uniform VoidLoose {{", *loose, "};"]
        at = 1
        while at < len(body) and (body[at].strip().startswith("precision ") or body[at].strip().startswith("#")):
            at += 1
        body[at:at] = block
    return "\n".join(body) + "\n"


def spirv_one(job):
    sha, glsl_path, stage, glslc, fill_path, src_dir = job
    spv = Path(glsl_path).with_suffix(".spv")
    marker = Path(str(spv) + "fail")
    if spv.exists() and spv.stat().st_size >= 20 and not marker.exists():
        return sha, False
    if not Path(glsl_path).exists():
        spv.write_bytes(Path(fill_path).read_bytes())
        marker.write_text("no glsl", encoding="utf-8")
        return sha, True
    text = vulkanize_glsl(Path(glsl_path).read_text(encoding="utf-8", errors="replace"), stage)
    src = Path(src_dir) / f"{sha}.glsl"
    src.write_text(text, encoding="utf-8")
    stage_name = "vert" if stage == 0 else "frag"
    run = subprocess.run([glslc, "--target-env=vulkan1.1", "-std=310es",
                          "-fauto-bind-uniforms", "-fauto-map-locations",
                          "-fshader-stage=" + stage_name, "-o", str(spv), str(src)],
                         capture_output=True, text=True)
    if run.returncode == 0 and spv.exists() and spv.read_bytes()[:4] == b"\x03\x02\x23\x07":
        marker.unlink(missing_ok=True)
        return sha, False
    spv.write_bytes(Path(fill_path).read_bytes())
    marker.write_text((run.stderr or run.stdout or "glslc failed")[:500], encoding="utf-8")
    return sha, True


def read_meta(path: Path):
    stage, ok, swizzle = 1, 0, 0
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("stage="):
                stage = int(line.split("=", 1)[1])
            elif line.startswith("ok="):
                ok = int(line.split("=", 1)[1])
            elif line.startswith("swizzle="):
                swizzle = int(line.split("=", 1)[1])
    return stage, ok, swizzle


def compile_spirv(bins: dict, workers: int):
    glslc = str(find_glslc())
    fill = OUT / "fill.spv"
    fill.write_bytes(representative_spirv())
    src_dir = OUT / "spv-src"
    src_dir.mkdir(parents=True, exist_ok=True)
    jobs = []
    for sha, bin_path in bins.items():
        stage, _ok, _sw = read_meta(bin_path.with_suffix(".meta"))
        jobs.append((sha, str(bin_path.with_suffix(".glsl")), stage, glslc, str(fill), str(src_dir)))
    failed = 0
    done = 0
    with ProcessPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(spirv_one, job) for job in jobs]
        for fut in as_completed(futures):
            _sha, bad = fut.result()
            failed += int(bad)
            done += 1
            if done % 500 == 0 or done == len(jobs):
                print(f"spirv {done}/{len(jobs)} fallback {failed}", flush=True)
    return failed


def nul_text(path: Path, fallback: bytes) -> bytes:
    if path.exists():
        data = path.read_bytes()
    else:
        data = fallback
    if not data.endswith(b"\0"):
        data += b"\0"
    return data


def fill_of(glsl: bytes):
    match = re.search(br"const vec4 void_fill = vec4\(\s*([-\d.eE]+)\s*,\s*([-\d.eE]+)\s*,\s*([-\d.eE]+)\s*,\s*([-\d.eE]+)\s*\)", glsl)
    if not match:
        return FILL_DEFAULT
    return tuple(float(part) for part in match.groups())


def split_err(path: Path):
    data = path.read_bytes()
    hr = 0x80004005
    msg = data
    if data.startswith(b"hr="):
        line, _, rest = data.partition(b"\n")
        try:
            hr = int(line[3:].split()[0], 16)
        except ValueError:
            hr = 0x80004005
        msg = rest
    if not msg.endswith(b"\0"):
        msg += b"\0"
    return hr & 0xFFFFFFFF, msg


def pack(bins: dict, idents, errs, out_path: Path, families=None):
    """Write a VSLB library.

    families maps a bytecode sha to (profile, function, HLSL source) rows.
    The family key is family_key(). The table stores the first packed program
    of each (key, stage), sorted by key then stage. Without HLSL the count at
    header offset 48 stays 0 and a miss has no stand-in row. Bytecode FNV
    stays the material field; it is not the family.
    """
    families = families or {}
    fill_spv = representative_spirv()
    ps_fallback = (
        b"#version 310 es\nprecision highp float;\n"
        b"const vec4 void_fill = vec4(0.92156863, 0.79607844, 0.49803922, 1.0);\n"
        b"layout(location = 0) out vec4 o;\nvoid main() { o = void_fill; }\n\0"
    )
    vs_fallback = (
        b"#version 310 es\n"
        b"const vec4 void_fill = vec4(0.92156863, 0.79607844, 0.49803922, 1.0);\n"
        b"void main() { gl_Position = vec4(void_fill.x - void_fill.x, 0.0, 0.0, 1.0); }\n\0"
    )
    blob = bytearray()

    def add(data: bytes, align: int = 4):
        while len(blob) % align:
            blob.append(0)
        off = len(blob)
        blob.extend(data)
        return off, len(data)

    programs = []
    bc_rows = []
    seen_fnv = {}
    family_first = {}
    collisions = 0
    for index, sha in enumerate(sorted(bins)):
        bin_path = bins[sha]
        tok = bin_path.with_suffix(".tok")
        code = tok.read_bytes() if tok.is_file() and bytecode_valid(tok.read_bytes()) else bin_path.read_bytes()
        stage, _ok, swizzle = read_meta(bin_path.with_suffix(".meta"))
        glsl = nul_text(bin_path.with_suffix(".glsl"), ps_fallback if stage else vs_fallback)
        spirv = bin_path.with_suffix(".spv").read_bytes() if bin_path.with_suffix(".spv").exists() else fill_spv
        flags = 0
        if len(spirv) < 20 or spirv[:4] != b"\x03\x02\x23\x07" or len(spirv) % 4:
            spirv = fill_spv
            flags |= 1
        if (bin_path.with_suffix(".spv").with_name(bin_path.with_suffix(".spv").name + "fail")).exists():
            flags |= 1
            if spirv[:4] != b"\x03\x02\x23\x07":
                spirv = fill_spv
        refl = bin_path.with_suffix(".refl").read_bytes() if bin_path.with_suffix(".refl").exists() else b"\0" * 6
        swz = b""
        swz_path = bin_path.with_suffix(".swz")
        if swizzle and swz_path.exists():
            swz = nul_text(swz_path, b"")
        glsl_off, glsl_len = add(glsl)
        spirv_off, spirv_len = add(spirv)
        refl_off, refl_len = add(refl)
        swz_off, swz_len = add(swz) if swz else (0, 0)
        bc_off, bc_len = add(code)
        material = fnv64(code)
        programs.append((material, glsl_off, glsl_len, spirv_off, spirv_len, refl_off, refl_len,
                         swz_off, swz_len, bc_off, bc_len, fill_of(glsl), stage, flags))
        for spec in families.get(sha, ()):
            profile, function, source = spec
            slot = (family_key(profile, function, source), int(stage))
            if slot not in family_first:
                family_first[slot] = index
        if material in seen_fnv and seen_fnv[material] != len(code):
            collisions += 1
        else:
            seen_fnv[material] = len(code)
            bc_rows.append((material, index, len(code)))
    err_rows = []
    for key, path in errs:
        hr, msg = split_err(path)
        off, length = add(msg)
        err_rows.append((key, off, length, hr))
    programs_sorted_index = {sha: i for i, sha in enumerate(sorted(bins))}
    ident_rows = []
    for key, sha in idents:
        ident_rows.append((key, programs_sorted_index[sha], 0))
    for key, _off, _length, _hr in ((row[0], row[1], row[2], row[3]) for row in err_rows):
        pass
    err_index = {row[0]: i for i, row in enumerate(err_rows)}
    for key, _path in errs:
        ident_rows.append((key, err_index[key], 1))
    ident_rows.sort()
    bc_rows.sort()
    # Drop a bytecode-key collision, keeping the first program.
    compact = []
    previous = None
    for row in bc_rows:
        if previous is not None and row[0] == previous:
            continue
        compact.append(row)
        previous = row[0]
    bc_rows = compact
    family_rows = sorted(((key, program, stage) for (key, stage), program in family_first.items()),
                         key=lambda row: (row[0], row[2]))

    nident, nprog, nbc, nerr = len(ident_rows), len(programs), len(bc_rows), len(err_rows)
    nfamily = len(family_rows)
    ident_off = 64
    prog_off = ident_off + nident * 16
    bc_off = prog_off + nprog * 80
    err_off = bc_off + nbc * 16
    family_off = err_off + nerr * 16
    blob_off = (family_off + nfamily * 16 + 3) & ~3

    def abs_off(off, length):
        return (blob_off + off) if length else 0

    out = bytearray(blob_off)
    out[0:4] = b"VSLB"
    struct.pack_into("<IIIIIIIII", out, 4, 1, nident, nprog, nbc, nerr, ident_off, prog_off, bc_off, err_off)
    struct.pack_into("<II", out, 40, blob_off, len(blob))
    struct.pack_into("<II", out, 48, nfamily, family_off if nfamily else 0)
    for i, (key, program, flags) in enumerate(ident_rows):
        struct.pack_into("<QII", out, ident_off + i * 16, key, program, flags)
    for i, prog in enumerate(programs):
        (material, glsl_off, glsl_len, spirv_off, spirv_len, refl_off, refl_len,
         swz_off, swz_len, code_off, code_len, fill, stage, flags) = prog
        base = prog_off + i * 80
        struct.pack_into("<Q", out, base, material)
        fields = (abs_off(glsl_off, glsl_len), glsl_len, abs_off(spirv_off, spirv_len), spirv_len,
                  abs_off(refl_off, refl_len), refl_len, abs_off(swz_off, swz_len), swz_len,
                  abs_off(code_off, code_len), code_len)
        struct.pack_into("<10I", out, base + 8, *fields)
        struct.pack_into("<4f", out, base + 48, *fill)
        struct.pack_into("<IIII", out, base + 64, stage, flags, 0, 0)
    for i, (key, program, size) in enumerate(bc_rows):
        struct.pack_into("<QII", out, bc_off + i * 16, key, program, size)
    for i, (_key, text_off, text_len, hr) in enumerate(err_rows):
        struct.pack_into("<IIII", out, err_off + i * 16, blob_off + text_off, text_len, hr, 0)
    for i, (key, program, stage) in enumerate(family_rows):
        struct.pack_into("<QII", out, family_off + i * 16, key, program, stage)
    out.extend(b"\0" * (blob_off - len(out)))
    out.extend(blob)
    out_path.write_bytes(out)
    print(f"wrote {out_path} bytes {len(out)} programs {nprog} idents {nident} errs {nerr} "
          f"bytecode {nbc} families {nfamily} fnv_collisions {collisions}", flush=True)


def bytecode_valid(data: bytes) -> bool:
    """Same acceptance as d3dx9.c cache_bytecode_valid. An invalid blob is replaced
    with the representative program even when the identity hits."""
    if len(data) < 8 or len(data) % 4:
        return False
    version = struct.unpack_from("<I", data, 0)[0]
    end = struct.unpack_from("<I", data, len(data) - 4)[0]
    kind = version >> 16
    major = (version >> 8) & 255
    return kind in (0xFFFE, 0xFFFF, 0x5458) and 1 <= major <= 3 and end == 0x0000FFFF


def merge_static(library: Path) -> None:
    """Append all-static.json bytecode to an existing VSLB.

    Pregen identities stay. These fullscreen passes (HDR, fog, downsample) are
    what the backbuffer shows, and they were never in the pregen index.
    A newly appended program is packed with the representative fill SPIR-V.
    patch_fill_spirv replaces that blob with glslc output. Present submits
    the swapchain image the draw recorded.
    """
    manifest_path = ROOT / "build/shadercache/all-static.json"
    results = ROOT / "build/shadercache/results"
    if not library.is_file():
        raise SystemExit(f"missing {library}")
    if not manifest_path.is_file():
        raise SystemExit(f"missing {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    stage = OUT / "static-bins"
    stage.mkdir(parents=True, exist_ok=True)
    bins = {}
    draw_keys = set()
    for name, key in manifest.items():
        if key in bins:
            if not name.endswith(".prc"):
                draw_keys.add(key)
            continue
        src = results / f"{key}.bin"
        if not src.is_file():
            raise SystemExit(f"missing static bytecode {src}")
        dest = stage / f"{key}.bin"
        if not dest.exists() or dest.stat().st_size != src.stat().st_size:
            if dest.exists():
                dest.unlink()
            try:
                os.link(src, dest)
            except OSError:
                dest.write_bytes(src.read_bytes())
        bins[key] = dest
        if not name.endswith(".prc"):
            draw_keys.add(key)
    list_path = OUT / "static-list.txt"
    list_path.write_text("".join(str(bins[key]) + "\n" for key in sorted(bins)), encoding="utf-8")
    exe = build_translator()
    run = subprocess.run([str(exe), str(list_path)], capture_output=True, text=True)
    (OUT / "static-translate.log").write_text(run.stdout + run.stderr, encoding="utf-8")
    print(run.stderr.strip() or run.stdout.strip(), flush=True)
    if run.returncode != 0:
        raise SystemExit("static translator failed")

    translated = 0
    tan_draw = []
    invalid = []
    pieces = []
    for key in sorted(bins):
        path = bins[key]
        code = path.read_bytes()
        if not bytecode_valid(code):
            invalid.append(key)
            continue
        meta_path = path.with_suffix(".meta")
        stage_id, ok, swizzle = read_meta(meta_path)
        version = struct.unpack_from("<I", code, 0)[0]
        kind = version >> 16
        expect = 1 if kind == 0xFFFF else 0
        stage_ok = kind not in (0xFFFE, 0xFFFF) or stage_id == expect
        glsl = nul_text(path.with_suffix(".glsl"), b"")
        text = glsl.decode("utf-8", "replace")
        tan = "o = void_fill" in text or "gl_Position = vec4(void_fill" in text
        if ok and not tan and stage_ok:
            translated += 1
        elif key in draw_keys:
            tan_draw.append(key)
        refl = path.with_suffix(".refl").read_bytes() if path.with_suffix(".refl").exists() else b"\0" * 6
        swz = b""
        if swizzle and path.with_suffix(".swz").exists():
            swz = nul_text(path.with_suffix(".swz"), b"")
        pieces.append((int(key, 16), code, glsl, refl, swz, fill_of(glsl), stage_id, key in draw_keys, ok and not tan))
    print(f"static bins {len(bins)} valid {len(pieces)} translated {translated} "
          f"tan_draw {len(tan_draw)} invalid {len(invalid)}", flush=True)
    if tan_draw:
        raise SystemExit("draw shaders translated to the fill stand-in: " + " ".join(tan_draw[:24]))
    if not pieces:
        raise SystemExit("no static bytecode to merge")

    with library.open("rb") as handle:
        header = handle.read(64)
        if header[:4] != b"VSLB":
            raise SystemExit("library magic")
        version, nident, nprog, nbc, nerr, ident_off, prog_off, bc_off, err_off = struct.unpack_from(
            "<IIIIIIIII", header, 4)
        old_blob_off, blob_len = struct.unpack_from("<II", header, 40)
        if version != 1:
            raise SystemExit(f"library version {version}")
        handle.seek(ident_off)
        ident_blob = handle.read(nident * 16)
        handle.seek(prog_off)
        prog_blob = bytearray(handle.read(nprog * 80))
        handle.seek(bc_off)
        bc_blob = handle.read(nbc * 16)
        handle.seek(err_off)
        err_blob = bytearray(handle.read(nerr * 16))
        file_size = handle.seek(0, 2)
    if file_size < old_blob_off + blob_len:
        raise SystemExit("library blob truncated")
    old_blob_len = file_size - old_blob_off

    idents = [struct.unpack_from("<QII", ident_blob, i * 16) for i in range(nident)]
    bc_rows = [struct.unpack_from("<QII", bc_blob, i * 16) for i in range(nbc)]
    ident_keys = {row[0] for row in idents}
    bc_by_key = {}
    for key, program, size in bc_rows:
        bc_by_key.setdefault(key, (program, size))

    def program_bytes(index):
        off, length = struct.unpack_from("<II", prog_blob, index * 80 + 40)
        with library.open("rb") as handle:
            handle.seek(off)
            return handle.read(length)

    new_idents = []
    fresh = []
    reused = 0
    for key, code, glsl, refl, swz, fill, stage_id, _draw, _ok in pieces:
        if key in ident_keys:
            continue
        material = fnv64(code)
        existing = bc_by_key.get(material)
        if existing and existing[1] == len(code):
            prior = fresh[existing[0] - nprog][1] if existing[0] >= nprog else program_bytes(existing[0])
            if prior == code:
                new_idents.append((key, existing[0], 0))
                ident_keys.add(key)
                reused += 1
                continue
        if existing:
            raise SystemExit(f"bytecode FNV collision on {key:016x}")
        program = nprog + len(fresh)
        fresh.append((material, code, glsl, refl, swz, fill, stage_id))
        bc_by_key[material] = (program, len(code))
        new_idents.append((key, program, 0))
        ident_keys.add(key)
        bc_rows.append((material, program, len(code)))

    # Counts are known; the appended blob starts on a 4-byte boundary so SPIR-V stays aligned.
    fill_spv = representative_spirv()
    new_blob = bytearray()

    def add(data: bytes) -> tuple:
        while len(new_blob) % 4:
            new_blob.append(0)
        off = len(new_blob)
        new_blob.extend(data)
        return off, len(data)

    shared_spv_off, shared_spv_len = add(fill_spv)
    packed_fresh = []
    for material, code, glsl, refl, swz, fill, stage_id in fresh:
        glsl_off, glsl_len = add(glsl)
        refl_off, refl_len = add(refl if refl else b"\0" * 6)
        swz_off, swz_len = add(swz) if swz else (0, 0)
        code_off, code_len = add(code)
        packed_fresh.append((material, glsl_off, glsl_len, shared_spv_off, shared_spv_len,
                             refl_off, refl_len, swz_off, swz_len, code_off, code_len, fill, stage_id))

    idents.extend(new_idents)
    idents.sort()
    bc_rows.sort()
    compact = []
    previous = None
    for row in bc_rows:
        if previous is not None and row[0] == previous:
            continue
        compact.append(row)
        previous = row[0]
    bc_rows = compact
    nident2, nprog2, nbc2 = len(idents), nprog + len(fresh), len(bc_rows)
    ident_at = 64
    prog_at = ident_at + nident2 * 16
    bc_at = prog_at + nprog2 * 80
    err_at = bc_at + nbc2 * 16
    blob_at = (err_at + nerr * 16 + 3) & ~3
    delta = blob_at - old_blob_off
    if delta <= 0:
        raise SystemExit(f"blob delta {delta}")
    # The packed blob length is not a multiple of 4. Pad after it so appended SPIR-V stays aligned.
    pad = (4 - ((blob_at + old_blob_len) % 4)) % 4
    base_new = blob_at + old_blob_len + pad

    for index in range(nprog):
        base = index * 80
        for field in (8, 16, 24, 32, 40):
            off, length = struct.unpack_from("<II", prog_blob, base + field)
            if not length:
                continue
            if off < old_blob_off or off + length > file_size:
                raise SystemExit(f"program {index} offset {off} outside blob")
            struct.pack_into("<I", prog_blob, base + field, off + delta)
    for index in range(nerr):
        off, length = struct.unpack_from("<II", err_blob, index * 16)
        if not length:
            continue
        if off < old_blob_off or off + length > file_size:
            raise SystemExit(f"error {index} offset {off} outside blob")
        struct.pack_into("<I", err_blob, index * 16, off + delta)

    fresh_blob = bytearray()
    for item in packed_fresh:
        (material, glsl_off, glsl_len, spirv_off, spirv_len, refl_off, refl_len,
         swz_off, swz_len, code_off, code_len, fill, stage_id) = item
        record = bytearray(80)
        struct.pack_into("<Q", record, 0, material)
        struct.pack_into("<10I", record, 8,
                         base_new + glsl_off, glsl_len, base_new + spirv_off, spirv_len,
                         base_new + refl_off, refl_len,
                         (base_new + swz_off) if swz_len else 0, swz_len,
                         base_new + code_off, code_len)
        struct.pack_into("<4f", record, 48, *fill)
        struct.pack_into("<IIII", record, 64, stage_id, 1, 0, 0)
        fresh_blob.extend(record)

    out = bytearray(blob_at)
    out[0:4] = b"VSLB"
    struct.pack_into("<IIIIIIIII", out, 4, 1, nident2, nprog2, nbc2, nerr, ident_at, prog_at, bc_at, err_at)
    struct.pack_into("<II", out, 40, blob_at, old_blob_len + pad + len(new_blob))
    for index, (key, program, flags) in enumerate(idents):
        struct.pack_into("<QII", out, ident_at + index * 16, key, program, flags)
    out[prog_at:prog_at + len(prog_blob)] = prog_blob
    out[prog_at + len(prog_blob):prog_at + len(prog_blob) + len(fresh_blob)] = fresh_blob
    for index, (key, program, size) in enumerate(bc_rows):
        struct.pack_into("<QII", out, bc_at + index * 16, key, program, size)
    out[err_at:err_at + len(err_blob)] = err_blob

    merged = library.with_name(library.name + ".merged")
    with library.open("rb") as src, merged.open("wb") as dst:
        dst.write(out)
        src.seek(old_blob_off)
        remaining = old_blob_len
        while remaining:
            chunk = src.read(min(8 << 20, remaining))
            if not chunk:
                raise SystemExit("short library read")
            dst.write(chunk)
            remaining -= len(chunk)
        if pad:
            dst.write(b"\0" * pad)
        dst.write(new_blob)
    verify_merged(library, merged, pieces, nident, nprog)
    merged.replace(library)
    print(f"merged {library} programs {nprog2} idents {nident2} bytecode {nbc2} "
          f"added {len(fresh)} reused {reused} bytes {library.stat().st_size}", flush=True)


def verify_merged(original: Path, merged: Path, pieces, old_idents: int, old_progs: int) -> None:
    data = merged.read_bytes()
    if data[:4] != b"VSLB":
        raise SystemExit("merged magic")
    _version, nident, nprog, nbc, nerr, ident_off, prog_off, bc_off, err_off = struct.unpack_from(
        "<IIIIIIIII", data, 4)
    blob_off, blob_len = struct.unpack_from("<II", data, 40)
    if nident < old_idents or nprog < old_progs:
        raise SystemExit("merged dropped rows")
    if blob_off + blob_len != len(data):
        raise SystemExit(f"merged size {len(data)} blob {blob_off}+{blob_len}")

    def u32(off):
        return struct.unpack_from("<I", data, off)[0]

    def u64(off):
        return struct.unpack_from("<Q", data, off)[0]

    previous = -1
    for index in range(nident):
        key = u64(ident_off + index * 16)
        if key <= previous:
            raise SystemExit(f"ident sort at {index}")
        previous = key
    previous = -1
    for index in range(nbc):
        key = u64(bc_off + index * 16)
        if key <= previous:
            raise SystemExit(f"bytecode sort at {index}")
        previous = key

    def find_ident(key):
        lo, hi = 0, nident
        while lo < hi:
            mid = (lo + hi) // 2
            have = u64(ident_off + mid * 16)
            if have < key:
                lo = mid + 1
            elif have > key:
                hi = mid
            else:
                return mid
        return -1

    want = {key: code for key, code, *_rest in pieces}
    hit = 0
    for key, code in want.items():
        row = find_ident(key)
        if row < 0:
            raise SystemExit(f"missing merged identity {key:016x}")
        program = u32(ident_off + row * 16 + 8)
        flags = u32(ident_off + row * 16 + 12)
        if flags & 1:
            raise SystemExit(f"identity {key:016x} stored as an error")
        bc_at = u32(prog_off + program * 80 + 40)
        bc_len = u32(prog_off + program * 80 + 44)
        if data[bc_at:bc_at + bc_len] != code:
            raise SystemExit(f"identity {key:016x} bytecode mismatch")
        hit += 1
    with original.open("rb") as handle:
        handle.seek(64)
        old_key = struct.unpack("<Q", handle.read(8))[0]
    if find_ident(old_key) < 0:
        raise SystemExit("first pregen identity dropped")
    print(f"verified merged identities {hit} of {len(want)}", flush=True)


def strip_comments(blob: bytes):
    """Bytecode without comment tokens. The game's shader DB stores that form,
    while fxc output keeps the CTAB comment, so the two hashes differ."""
    if len(blob) < 8 or len(blob) % 4:
        return None
    out = bytearray(blob[:4])
    pos = 4
    limit = len(blob)
    while pos + 4 <= limit:
        token = struct.unpack_from("<I", blob, pos)[0]
        if token == 0x0000FFFF:
            out += blob[pos:pos + 4]
            return bytes(out)
        if (token & 0xFFFF) == 0xFFFE:
            pos += 4 + 4 * ((token >> 16) & 0x7FFF)
            continue
        opcode = token & 0xFFFF
        length = (token >> 24) & 0x0F
        if opcode == 0x0051 and not length:
            length = 5
        step = 4 + 4 * length
        if pos + step > limit:
            return None
        out += blob[pos:pos + step]
        pos += step
    return None


def merge_databases(library: Path) -> None:
    """Index the shader bytecode the two games actually CreateShader.

    Pregen identities are the HLSL compile keys. The shipped Void/Cache SQLite
    databases are what the renderer turns into vertex and pixel shaders, and
    most of those blobs are not in the pregen bytecode index, so the draw
    falls back to the representative fill.
    """
    import sqlite3
    caches = sorted((ROOT / "original").glob("*/Void/Cache"))
    if not caches:
        raise SystemExit("no original/*/Void/Cache shader database")
    with library.open("rb") as handle:
        header = handle.read(64)
        if header[:4] != b"VSLB":
            raise SystemExit("library magic")
        version, nident, nprog, nbc, nerr, ident_off, prog_off, bc_off, err_off = struct.unpack_from(
            "<IIIIIIIII", header, 4)
        old_blob_off, blob_len = struct.unpack_from("<II", header, 40)
        if version != 1:
            raise SystemExit(f"library version {version}")
        handle.seek(ident_off)
        ident_blob = handle.read(nident * 16)
        handle.seek(prog_off)
        prog_blob = bytearray(handle.read(nprog * 80))
        handle.seek(bc_off)
        bc_blob = handle.read(nbc * 16)
        handle.seek(err_off)
        err_blob = bytearray(handle.read(nerr * 16))
        file_size = handle.seek(0, 2)
    if file_size < old_blob_off + blob_len:
        raise SystemExit("library blob truncated")
    old_blob_len = file_size - old_blob_off
    bc_rows = [struct.unpack_from("<QII", bc_blob, i * 16) for i in range(nbc)]
    full_keys = {row[0] for row in bc_rows}
    stripped_of = {}
    with library.open("rb") as handle:
        for key, program, size in bc_rows:
            off, length = struct.unpack_from("<II", prog_blob, program * 80 + 40)
            handle.seek(off)
            bare = strip_comments(handle.read(length))
            if not bare:
                continue
            bare_key = fnv64(bare)
            if bare_key != key:
                stripped_of.setdefault(bare_key, (program, len(bare)))
    print(f"library bytecode {len(full_keys)} stripped aliases {len(stripped_of)}", flush=True)

    fresh = {}
    alias_rows = []
    seen_alias = set(full_keys)
    for bare_key, (program, size) in stripped_of.items():
        if bare_key in seen_alias:
            continue
        seen_alias.add(bare_key)
        alias_rows.append((bare_key, program, size))
    for cache in caches:
        for db in sorted(cache.glob("*.db")):
            con = sqlite3.connect(db)
            added = 0
            for (raw,) in con.execute("SELECT data FROM data"):
                if not isinstance(raw, bytes) or not bytecode_valid(raw):
                    continue
                key = fnv64(raw)
                if key in full_keys or key in stripped_of:
                    continue
                if key not in fresh:
                    fresh[key] = raw
                    added += 1
            con.close()
            print(f"{cache.parent.name}/{db.name}: new {added}", flush=True)
    print(f"shader-db bytecode to translate {len(fresh)}", flush=True)

    stage = OUT / "db-bins"
    stage.mkdir(parents=True, exist_ok=True)
    bins = {}
    for key, raw in fresh.items():
        dest = stage / f"{key:016x}.bin"
        if not dest.exists() or dest.stat().st_size != len(raw):
            dest.write_bytes(raw)
        bins[key] = dest
    list_path = OUT / "db-list.txt"
    list_path.write_text("".join(str(bins[key]) + "\n" for key in sorted(bins)), encoding="utf-8")
    if bins:
        exe = build_translator()
        log_path = OUT / "db-translate.log"
        with log_path.open("w", encoding="utf-8") as log:
            run = subprocess.run([str(exe), str(list_path)], stdout=log, stderr=subprocess.STDOUT, text=True)
        print(log_path.read_text(encoding="utf-8", errors="replace")[-400:], flush=True)
        if run.returncode != 0:
            raise SystemExit("shader-db translator failed")

    pieces = []
    skipped = 0
    for key in sorted(bins):
        path = bins[key]
        code = path.read_bytes()
        stage_id, ok, swizzle = read_meta(path.with_suffix(".meta"))
        glsl = nul_text(path.with_suffix(".glsl"), b"")
        text = glsl.decode("utf-8", "replace")
        tan = "o = void_fill" in text or "gl_Position = vec4(void_fill" in text
        version = struct.unpack_from("<I", code, 0)[0] >> 16
        expect = 1 if version == 0xFFFF else 0
        if not ok or tan or (version in (0xFFFE, 0xFFFF) and stage_id != expect):
            skipped += 1
            continue
        refl = path.with_suffix(".refl").read_bytes() if path.with_suffix(".refl").exists() else b"\0" * 6
        swz = nul_text(path.with_suffix(".swz"), b"") if swizzle and path.with_suffix(".swz").exists() else b""
        pieces.append((key, code, glsl, refl, swz, fill_of(glsl), stage_id))
    print(f"shader-db translated {len(pieces)} skipped {skipped}", flush=True)

    new_blob = bytearray()

    def add(data: bytes):
        while len(new_blob) % 4:
            new_blob.append(0)
        off = len(new_blob)
        new_blob.extend(data)
        return off, len(data)

    fill_spv = representative_spirv()
    shared_spv_off, shared_spv_len = add(fill_spv)
    packed = []
    for key, code, glsl, refl, swz, fill, stage_id in pieces:
        glsl_off, glsl_len = add(glsl)
        refl_off, refl_len = add(refl if refl else b"\0" * 6)
        swz_off, swz_len = add(swz) if swz else (0, 0)
        code_off, code_len = add(code)
        program = nprog + len(packed)
        packed.append((key, program, glsl_off, glsl_len, shared_spv_off, shared_spv_len,
                       refl_off, refl_len, swz_off, swz_len, code_off, code_len, fill, stage_id, code))
        bc_rows.append((key, program, len(code)))
        bare = strip_comments(code)
        if bare and bare != code:
            bare_key = fnv64(bare)
            if bare_key not in full_keys and bare_key not in stripped_of:
                bc_rows.append((bare_key, program, len(bare)))
                full_keys.add(bare_key)
        full_keys.add(key)
    bc_rows.extend(alias_rows)
    bc_rows.sort()
    compact = []
    previous = None
    for row in bc_rows:
        if previous is not None and row[0] == previous:
            continue
        compact.append(row)
        previous = row[0]
    bc_rows = compact

    nprog2, nbc2 = nprog + len(packed), len(bc_rows)
    ident_at = 64
    prog_at = ident_at + nident * 16
    bc_at = prog_at + nprog2 * 80
    err_at = bc_at + nbc2 * 16
    blob_at = (err_at + nerr * 16 + 3) & ~3
    delta = blob_at - old_blob_off
    pad = (4 - ((blob_at + old_blob_len) % 4)) % 4
    base_new = blob_at + old_blob_len + pad
    if delta <= 0:
        raise SystemExit(f"blob delta {delta}")
    for index in range(nprog):
        base = index * 80
        for field in (8, 16, 24, 32, 40):
            off, length = struct.unpack_from("<II", prog_blob, base + field)
            if not length:
                continue
            struct.pack_into("<I", prog_blob, base + field, off + delta)
    for index in range(nerr):
        off, length = struct.unpack_from("<II", err_blob, index * 16)
        if length:
            struct.pack_into("<I", err_blob, index * 16, off + delta)
    fresh_blob = bytearray()
    for item in packed:
        (_key, _program, glsl_off, glsl_len, spirv_off, spirv_len, refl_off, refl_len,
         swz_off, swz_len, code_off, code_len, fill, stage_id, code) = item
        record = bytearray(80)
        struct.pack_into("<Q", record, 0, fnv64(code))
        struct.pack_into("<10I", record, 8,
                         base_new + glsl_off, glsl_len, base_new + spirv_off, spirv_len,
                         base_new + refl_off, refl_len,
                         (base_new + swz_off) if swz_len else 0, swz_len,
                         base_new + code_off, code_len)
        struct.pack_into("<4f", record, 48, *fill)
        struct.pack_into("<IIII", record, 64, stage_id, 1, 0, 0)
        fresh_blob.extend(record)

    out = bytearray(blob_at)
    out[0:4] = b"VSLB"
    struct.pack_into("<IIIIIIIII", out, 4, 1, nident, nprog2, nbc2, nerr, ident_at, prog_at, bc_at, err_at)
    struct.pack_into("<II", out, 40, blob_at, old_blob_len + pad + len(new_blob))
    out[ident_at:ident_at + len(ident_blob)] = ident_blob
    out[prog_at:prog_at + len(prog_blob)] = prog_blob
    out[prog_at + len(prog_blob):prog_at + len(prog_blob) + len(fresh_blob)] = fresh_blob
    for index, (key, program, size) in enumerate(bc_rows):
        struct.pack_into("<QII", out, bc_at + index * 16, key, program, size)
    out[err_at:err_at + len(err_blob)] = err_blob
    merged = library.with_name(library.name + ".merged")
    with library.open("rb") as src, merged.open("wb") as dst:
        dst.write(out)
        src.seek(old_blob_off)
        remaining = old_blob_len
        while remaining:
            chunk = src.read(min(8 << 20, remaining))
            if not chunk:
                raise SystemExit("short library read")
            dst.write(chunk)
            remaining -= len(chunk)
        if pad:
            dst.write(b"\0" * pad)
        dst.write(new_blob)
    print(f"wrote {merged} programs {nprog2} bytecode {nbc2} bytes {merged.stat().st_size}", flush=True)
    merged.replace(library)


SHADER_VERSIONS = {
    0xFFFF0101, 0xFFFF0102, 0xFFFF0103, 0xFFFF0104,
    0xFFFF0200, 0xFFFF0201, 0xFFFF0300,
    0xFFFE0101, 0xFFFE0200, 0xFFFE0201, 0xFFFE0300,
}


def shader_host_size(blob: bytes, pos: int):
    """Same walk as d3d_shader_bytecode_size. SM1 instructions carry no length
    nibble, so a zero length steps one dword; the end token stops the walk."""
    p = pos + 4
    for _ in range(1 << 20):
        if p + 4 > len(blob):
            return None
        token = struct.unpack_from("<I", blob, p)[0]
        if token == 0x0000FFFF:
            return p + 4 - pos
        if (token & 0xFFFF) == 0xFFFE:
            p += 4 + 4 * ((token >> 16) & 0x7FFF)
            continue
        opcode = token & 0xFFFF
        length = (token >> 24) & 0x0F
        if opcode == 0x0051 and not length:
            length = 5
        p += 4 + 4 * length
    return None


def embedded_shader_blobs() -> dict:
    """Bytecode the renderer CreateShader's from RendererD3D.dll itself.

    Both pinned editions embed the same nine shaders (the bytecode FNV matches;
    the file offset differs). A content scan keeps a Russian DLL that is not a
    byte copy of the Polish one from being missed.
    """
    found = {}
    dlls = sorted((ROOT / "original").glob("*/bin/win32/RendererD3D.dll"))
    if not dlls:
        raise SystemExit("no original/*/bin/win32/RendererD3D.dll")
    for dll in dlls:
        data = dll.read_bytes()
        for pos in range(0, len(data) - 8, 4):
            version = struct.unpack_from("<I", data, pos)[0]
            if version not in SHADER_VERSIONS:
                continue
            size = shader_host_size(data, pos)
            if not size or size > 8192 or size % 4:
                continue
            blob = data[pos:pos + size]
            if not bytecode_valid(blob):
                continue
            key = fnv64(blob)
            previous = found.get(key)
            if previous is not None and previous != blob:
                raise SystemExit(f"embedded bytecode {key:016x} differs between DLLs")
            found[key] = blob
    if not found or len(found) > 64:
        raise SystemExit(f"embedded shader scan found {len(found)}")
    print(f"embedded shaders {len(found)} from {len(dlls)} renderer DLL(s)", flush=True)
    return found


def piece_from_bin(key: int, path: Path):
    code = path.read_bytes()
    if fnv64(code) != key or not bytecode_valid(code):
        raise SystemExit(f"{path.name} is not the bytecode it is named for")
    stage_id, ok, swizzle = read_meta(path.with_suffix(".meta"))
    glsl = nul_text(path.with_suffix(".glsl"), b"")
    text = glsl.decode("utf-8", "replace")
    tan = "o = void_fill" in text or "gl_Position = vec4(void_fill" in text
    version = struct.unpack_from("<I", code, 0)[0] >> 16
    expect = 1 if version == 0xFFFF else 0
    if not ok or tan or (version in (0xFFFE, 0xFFFF) and stage_id != expect):
        raise SystemExit(f"{path.name} did not translate (ok={ok} tan={tan} stage={stage_id})")
    refl_path = path.with_suffix(".refl")
    refl = refl_path.read_bytes() if refl_path.exists() else b"\0" * 6
    if len(refl) < 6:
        refl = b"\0" * 6
    swz = b""
    if swizzle:
        swz_path = path.with_suffix(".swz")
        if not swz_path.exists():
            raise SystemExit(f"{path.name} needs a swizzle source")
        swz = nul_text(swz_path, b"")
    return (key, code, glsl, refl, swz, fill_of(glsl), stage_id)


def translate_bins(bins: dict, list_name: str, log_name: str) -> None:
    if not bins:
        return
    list_path = OUT / list_name
    list_path.write_text("".join(str(bins[key]) + "\n" for key in sorted(bins)), encoding="utf-8")
    exe = build_translator()
    log_path = OUT / log_name
    with log_path.open("w", encoding="utf-8") as log:
        run = subprocess.run([str(exe), str(list_path)], stdout=log, stderr=subprocess.STDOUT, text=True)
    print(log_path.read_text(encoding="utf-8", errors="replace")[-400:], flush=True)
    if run.returncode != 0:
        raise SystemExit(f"{log_name} translator failed")


def append_translated(library: Path, pieces, extra_idents, extra_errors=(), extra_families=()) -> None:
    """Append translated programs. A VSLN library stays native: no bytecode is stored.
    A VSLB library keeps the historical bytecode append. The first four bytes decide.
    """
    with library.open("rb") as handle:
        magic = handle.read(4)
    if magic == b"VSLN":
        import shaderlib_native
        shaderlib_native.append_native(library, pieces, extra_idents, extra_errors, extra_families)
        return
    if magic != b"VSLB":
        raise SystemExit("library magic")
    # pieces is (bytecode key, code, glsl, refl, swz, fill, stage).
    with library.open("rb") as handle:
        header = handle.read(64)
        if header[:4] != b"VSLB":
            raise SystemExit("library magic")
        version, nident, nprog, nbc, nerr, ident_off, prog_off, bc_off, err_off = struct.unpack_from(
            "<IIIIIIIII", header, 4)
        old_blob_off, blob_len = struct.unpack_from("<II", header, 40)
        nfamily, family_off = struct.unpack_from("<II", header, 48)
        if version != 1:
            raise SystemExit(f"library version {version}")
        handle.seek(ident_off)
        ident_blob = handle.read(nident * 16)
        handle.seek(prog_off)
        prog_blob = bytearray(handle.read(nprog * 80))
        handle.seek(bc_off)
        bc_blob = handle.read(nbc * 16)
        handle.seek(err_off)
        err_blob = bytearray(handle.read(nerr * 16))
        family_blob = b""
        if nfamily:
            if family_off < err_off + len(err_blob) or family_off + nfamily * 16 > old_blob_off:
                raise SystemExit("invalid shader family table")
            handle.seek(family_off)
            family_blob = handle.read(nfamily * 16)
        file_size = handle.seek(0, 2)
    if file_size < old_blob_off + blob_len:
        raise SystemExit("library blob truncated")
    old_blob_len = file_size - old_blob_off
    ident_rows = [struct.unpack_from("<QII", ident_blob, i * 16) for i in range(nident)]
    bc_rows = [struct.unpack_from("<QII", bc_blob, i * 16) for i in range(nbc)]
    ident_keys = {row[0] for row in ident_rows}
    bc_of = {row[0]: row[1] for row in bc_rows}

    def stored_bytecode(program: int) -> bytes:
        off, length = struct.unpack_from("<II", prog_blob, program * 80 + 40)
        with library.open("rb") as handle:
            handle.seek(off)
            return handle.read(length)

    packed = []
    queued = {}
    for key, code, glsl, refl, swz, fill, stage_id in pieces:
        if key in queued:
            if queued[key] != code:
                raise SystemExit(f"bytecode {key:016x} queued twice with different bytes")
            continue
        if key in bc_of:
            have = stored_bytecode(bc_of[key])
            if have != code and strip_comments(have) != code:
                raise SystemExit(f"bytecode {key:016x} collides with a different program")
            continue
        queued[key] = code
        program = nprog + len(packed)
        packed.append((key, program, code, glsl, refl, swz, fill, stage_id))
        bc_of[key] = program
    new_idents = []
    for ident_key, bc_key in extra_idents:
        if ident_key in ident_keys:
            continue
        if bc_key not in bc_of:
            raise SystemExit(f"identity {ident_key:016x} has no bytecode {bc_key:016x}")
        new_idents.append((ident_key, bc_of[bc_key], 0))
        ident_keys.add(ident_key)
    new_errors = []
    for ident_key, path in extra_errors:
        if ident_key in ident_keys:
            continue
        new_idents.append((ident_key, nerr + len(new_errors), 1))
        ident_keys.add(ident_key)
        new_errors.append(split_err(path))
    family_rows = {(key, stage): program for key, program, stage in struct.iter_unpack("<QII", family_blob)}
    existing_families = set(family_rows)
    for key, bc_key, stage in extra_families:
        if bc_key not in bc_of:
            raise SystemExit(f"family {key:016x} has no bytecode {bc_key:016x}")
        slot = (key, stage)
        if slot in existing_families:
            continue
        program = bc_of[bc_key]
        family_rows[slot] = min(family_rows.get(slot, program), program)
    if not packed and not new_idents and len(family_rows) == nfamily:
        print("shader append: nothing new", flush=True)
        return
    nfamily = len(family_rows)
    family_blob = b"".join(struct.pack("<QII", key, program, stage)
                           for (key, stage), program in sorted(family_rows.items()))
    new_code = {}
    for key, program, code, _glsl, _refl, _swz, _fill, _stage in packed:
        new_code[program] = code
        bc_rows.append((key, program, len(code)))
        bare = strip_comments(code)
        if bare and bare != code:
            bare_key = fnv64(bare)
            if bare_key in bc_of:
                owner = bc_of[bare_key]
                have = stored_bytecode(owner) if owner < nprog else new_code[owner]
                bare_have = have if fnv64(have) == bare_key else strip_comments(have)
                if bare_have != bare:
                    raise SystemExit(f"stripped bytecode {bare_key:016x} collides")
            else:
                bc_rows.append((bare_key, program, len(bare)))
                bc_of[bare_key] = program
    ident_rows.extend(new_idents)
    ident_rows.sort()
    bc_rows.sort()
    compact = []
    previous = None
    for row in bc_rows:
        if previous is not None and row[0] == previous:
            continue
        compact.append(row)
        previous = row[0]
    bc_rows = compact
    for index in range(1, len(ident_rows)):
        if ident_rows[index][0] == ident_rows[index - 1][0]:
            raise SystemExit(f"duplicate identity {ident_rows[index][0]:016x}")

    sample_off, sample_len = 0, 0
    for index in range(min(nprog, 64)):
        off, length = struct.unpack_from("<II", prog_blob, index * 80 + 40)
        if length >= 8:
            sample_off, sample_len = off, length
            break
    if sample_len < 8:
        raise SystemExit("library has no bytecode to keep stable")
    with library.open("rb") as handle:
        handle.seek(sample_off)
        sample = handle.read(sample_len)

    nident2, nprog2, nbc2 = len(ident_rows), nprog + len(packed), len(bc_rows)
    nerr2 = nerr + len(new_errors)
    ident_at = 64
    prog_at = ident_at + nident2 * 16
    bc_at = prog_at + nprog2 * 80
    err_at = bc_at + nbc2 * 16
    family_at = err_at + nerr2 * 16
    blob_at = (family_at + len(family_blob) + 3) & ~3
    delta = blob_at - old_blob_off
    pad = (4 - ((blob_at + old_blob_len) % 4)) % 4 if packed or new_errors else 0
    new_blob = bytearray()

    def add(data: bytes):
        while len(new_blob) % 4:
            new_blob.append(0)
        off = len(new_blob)
        new_blob.extend(data)
        return off, len(data)

    if packed:
        fill_spv = representative_spirv()
        shared_spv_off, shared_spv_len = add(fill_spv)
    base_new = blob_at + old_blob_len + pad
    for index in range(nprog):
        base = index * 80
        for field in (8, 16, 24, 32, 40):
            off, length = struct.unpack_from("<II", prog_blob, base + field)
            if not length:
                continue
            struct.pack_into("<I", prog_blob, base + field, off + delta)
    for index in range(nerr):
        off, length = struct.unpack_from("<II", err_blob, index * 16)
        if length:
            struct.pack_into("<I", err_blob, index * 16, off + delta)
    for hr, message in new_errors:
        off, length = add(message)
        err_blob.extend(struct.pack("<4I", base_new + off, length, hr, 0))
    fresh_blob = bytearray()
    for key, _program, code, glsl, refl, swz, fill, stage_id in packed:
        glsl_off, glsl_len = add(glsl)
        refl_off, refl_len = add(refl if refl else b"\0" * 6)
        swz_off, swz_len = add(swz) if swz else (0, 0)
        code_off, code_len = add(code)
        record = bytearray(80)
        struct.pack_into("<Q", record, 0, fnv64(code))
        struct.pack_into("<10I", record, 8,
                         base_new + glsl_off, glsl_len, base_new + shared_spv_off, shared_spv_len,
                         base_new + refl_off, refl_len,
                         (base_new + swz_off) if swz_len else 0, swz_len,
                         base_new + code_off, code_len)
        struct.pack_into("<4f", record, 48, *fill)
        struct.pack_into("<IIII", record, 64, stage_id, 1, 0, 0)
        fresh_blob.extend(record)
        if fnv64(code) != key:
            raise SystemExit(f"packed key {key:016x} does not match its bytecode")

    out = bytearray(blob_at)
    out[0:4] = b"VSLB"
    struct.pack_into("<IIIIIIIII", out, 4, 1, nident2, nprog2, nbc2, nerr2, ident_at, prog_at, bc_at, err_at)
    struct.pack_into("<II", out, 40, blob_at, old_blob_len + pad + len(new_blob))
    struct.pack_into("<II", out, 48, nfamily, family_at if nfamily else 0)
    ident_out = bytearray()
    for key, program, flags in ident_rows:
        ident_out += struct.pack("<QII", key, program, flags)
    out[ident_at:ident_at + len(ident_out)] = ident_out
    out[prog_at:prog_at + len(prog_blob)] = prog_blob
    out[prog_at + len(prog_blob):prog_at + len(prog_blob) + len(fresh_blob)] = fresh_blob
    for index, (key, program, size) in enumerate(bc_rows):
        struct.pack_into("<QII", out, bc_at + index * 16, key, program, size)
    out[err_at:err_at + len(err_blob)] = err_blob
    out[family_at:family_at + len(family_blob)] = family_blob
    merged = library.with_name(library.name + ".merged")
    with library.open("rb") as src, merged.open("wb") as dst:
        dst.write(out)
        src.seek(old_blob_off)
        remaining = old_blob_len
        while remaining:
            chunk = src.read(min(8 << 20, remaining))
            if not chunk:
                raise SystemExit("short library read")
            dst.write(chunk)
            remaining -= len(chunk)
        if pad:
            dst.write(b"\0" * pad)
        dst.write(new_blob)
    print(f"wrote {merged} programs {nprog2} idents {nident2} bytecode {nbc2} errors {nerr2} "
          f"added {len(packed)} identities {len(new_idents)} bytes {merged.stat().st_size}", flush=True)

    def u32(blob, off):
        return struct.unpack_from("<I", blob, off)[0]

    def u64(blob, off):
        return struct.unpack_from("<Q", blob, off)[0]

    merged_bytes = merged.read_bytes()
    if u32(merged_bytes, 40) + u32(merged_bytes, 44) != len(merged_bytes):
        raise SystemExit("merged blob length does not reach the end of the file")
    got = merged_bytes[sample_off + delta:sample_off + delta + sample_len]
    if got != sample:
        raise SystemExit("an existing program moved off its bytecode")
    for key, program, size in bc_rows:
        if program >= nprog:
            off = u32(merged_bytes, prog_at + program * 80 + 40)
            length = u32(merged_bytes, prog_at + program * 80 + 44)
            stored = merged_bytes[off:off + length]
            if fnv64(stored) != key and fnv64(strip_comments(stored) or b"") != key:
                raise SystemExit(f"merged bytecode {key:016x} does not match the program")
            if size not in (len(stored), len(strip_comments(stored) or b"")):
                raise SystemExit(f"merged bytecode {key:016x} size {size}")
    print(f"verified append sample and {len(packed)} new programs", flush=True)
    merged.replace(library)


def merge_extra(library: Path, embedded: bool, requests: str) -> None:
    """Append renderer-embedded bytecode and compiled scene identities."""
    with library.open("rb") as handle:
        header = handle.read(64)
        _version, nident, _nprog, nbc, _nerr, ident_off, _prog_off, bc_off, _err_off = struct.unpack_from(
            "<IIIIIIIII", header, 4)
        handle.seek(ident_off)
        ident_blob = handle.read(nident * 16)
        handle.seek(bc_off)
        bc_blob = handle.read(nbc * 16)
    ident_keys = {struct.unpack_from("<Q", ident_blob, i * 16)[0] for i in range(nident)}
    bc_keys = {struct.unpack_from("<Q", bc_blob, i * 16)[0] for i in range(nbc)}
    pieces = []
    extra_idents = []
    extra_families = []
    if embedded:
        stage = OUT / "embedded-bins"
        stage.mkdir(parents=True, exist_ok=True)
        fresh = {}
        for key, blob in embedded_shader_blobs().items():
            if key in bc_keys:
                continue
            dest = stage / f"{key:016x}.bin"
            if not dest.exists() or dest.read_bytes() != blob:
                dest.write_bytes(blob)
            fresh[key] = dest
        translate_bins(fresh, "embedded-list.txt", "embedded-translate.log")
        for key, dest in sorted(fresh.items()):
            pieces.append(piece_from_bin(key, dest))
    if requests:
        req_dir = Path(requests)
        if not req_dir.is_dir():
            raise SystemExit(f"missing request bins {req_dir}")
        fresh = {}
        for path in sorted(req_dir.glob("*.bin")):
            ident_key = int(path.stem, 16)
            code = path.read_bytes()
            if not bytecode_valid(code):
                raise SystemExit(f"{path.name} is not shader bytecode")
            bc_key = fnv64(code)
            request = path.with_suffix(".req")
            if request.is_file():
                function, profile, flags, macros, source = parse_request(request.read_bytes())
                if request_identity(source, function, profile, flags, macros) != ident_key:
                    raise SystemExit(f"{request.name} does not match its compile identity")
                if not function.startswith("@") and profile.startswith(("vs_", "ps_")):
                    extra_families.append((family_key(profile, function, source), bc_key, int(profile.startswith("ps_"))))
            if ident_key in ident_keys and bc_key in bc_keys:
                continue
            fresh[bc_key] = path
            extra_idents.append((ident_key, bc_key))
        translate_bins(fresh, "request-list.txt", "request-translate.log")
        seen = set()
        for path in sorted(req_dir.glob("*.bin")):
            code = path.read_bytes()
            bc_key = fnv64(code)
            if bc_key in seen or bc_key in bc_keys:
                continue
            seen.add(bc_key)
            # Several identities can share one bytecode. The translator wrote
            # next to the path stored for that bytecode.
            pieces.append(piece_from_bin(bc_key, fresh[bc_key]))
    extra_errors = [(int(path.stem, 16), path) for path in sorted(req_dir.glob("*.err"))] if requests else ()
    append_translated(library, pieces, extra_idents, extra_errors, extra_families)


def _refresh_job(job):
    index, text, stage, glslc, fill = job
    stage_name = "vert" if stage == 0 else "frag"
    src = OUT / "spv-refresh" / f"{index}.glsl"
    spv_path = src.with_suffix(".spv")
    err_path = src.with_suffix(".err")
    try:
        src.write_text(vulkanize_glsl(text, stage), encoding="utf-8")
        run = subprocess.run([glslc, "--target-env=vulkan1.1", "-std=310es",
                              "-fauto-bind-uniforms", "-fauto-map-locations",
                              "-fshader-stage=" + stage_name, "-o", str(spv_path), str(src)],
                             capture_output=True, text=True)
        blob = spv_path.read_bytes() if spv_path.exists() else b""
        if run.returncode == 0 and len(blob) >= 20 and blob[:4] == b"\x03\x02\x23\x07" and len(blob) % 4 == 0:
            err_path.unlink(missing_ok=True)
            src.unlink(missing_ok=True)
            spv_path.unlink(missing_ok=True)
            return index, blob, False, ""
        why = (run.stderr or run.stdout or "glslc failed").strip().splitlines()
        err_path.write_text("\n".join(why[:8]), encoding="utf-8")
    except OSError as exc:
        return index, fill, True, str(exc)
    return index, fill, True, (err_path.read_text(encoding="utf-8") if err_path.exists() else "glslc failed")


def refresh_spirv(library: Path, workers: int, limit: int = 0) -> None:
    """Replace each program's SPIR-V with glslc output from its stored GLSL.

    Identity rows, bytecode, and GLSL stay where they are. A program glslc
    rejects keeps the representative fill and program flag bit 1. This does
    not rebuild the library from the pregen inputs.
    """
    if not library.is_file():
        raise SystemExit(f"missing {library}")
    buf = bytearray(library.read_bytes())
    if buf[:4] != b"VSLB":
        raise SystemExit("library magic")
    version, nident, nprog, nbc, nerr, ident_off, prog_off, bc_off, err_off = struct.unpack_from("<IIIIIIIII", buf, 4)
    blob_off, blob_len = struct.unpack_from("<II", buf, 40)
    if version != 1 or blob_off + blob_len != len(buf):
        raise SystemExit(f"library version {version} or truncated blob")
    fill = representative_spirv()
    glslc = str(find_glslc())
    src_dir = OUT / "spv-refresh"
    src_dir.mkdir(parents=True, exist_ok=True)
    count = nprog if not limit else min(nprog, limit)
    jobs = []
    for index in range(count):
        base = prog_off + index * 80
        glsl_off, glsl_len = struct.unpack_from("<II", buf, base + 8)
        stage = struct.unpack_from("<I", buf, base + 64)[0]
        raw = bytes(buf[glsl_off:glsl_off + glsl_len]).split(b"\0", 1)[0]
        jobs.append((index, raw.decode("utf-8", "replace"), stage, glslc, fill))
    print(f"refresh spirv {count}/{nprog} with {workers} workers", flush=True)
    failed = 0
    done = 0
    results = [None] * count
    reasons = {}
    with ProcessPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(_refresh_job, job) for job in jobs]
        for fut in as_completed(futures):
            index, blob, bad, why = fut.result()
            results[index] = (blob, bad)
            failed += int(bad)
            if bad and len(reasons) < 12:
                reasons[index] = why.splitlines()[0][:180] if why else "failed"
            done += 1
            if done % 500 == 0 or done == count:
                print(f"spirv {done}/{count} fallback {failed}", flush=True)
    if limit and limit < nprog:
        for index, why in sorted(reasons.items()):
            print(f"fail {index}: {why}", flush=True)
        print(f"pilot only, library not rewritten ({failed} fallback)", flush=True)
        return
    extra = bytearray()

    def add(data: bytes):
        while len(extra) % 4:
            extra.append(0)
        off = len(extra)
        extra.extend(data)
        return off

    real = 0
    for index, (blob, bad) in enumerate(results):
        base = prog_off + index * 80
        off = add(blob)
        struct.pack_into("<II", buf, base + 16, len(buf) + off, len(blob))
        struct.pack_into("<I", buf, base + 68, 1 if bad else 0)
        real += int(not bad)
    buf.extend(extra)
    struct.pack_into("<I", buf, 44, len(buf) - blob_off)
    tmp = library.with_suffix(".bin.refresh")
    tmp.write_bytes(buf)
    tmp.replace(library)
    print(f"refreshed {library} bytes {len(buf)} real {real} fallback {failed} idents {nident}", flush=True)
    for index, why in sorted(reasons.items()):
        print(f"fail {index}: {why}", flush=True)


def _disasm_spirv(job):
    index, text, stage_id, glslc = job
    src_dir = OUT / "disasm-fix" / "spv"
    src_dir.mkdir(parents=True, exist_ok=True)
    src = src_dir / f"{index}.glsl"
    spv_path = src.with_suffix(".spv")
    err_path = src.with_suffix(".err")
    src.write_text(vulkanize_glsl(text, stage_id), encoding="utf-8")
    stage_name = "vert" if stage_id == 0 else "frag"
    run = subprocess.run([glslc, "--target-env=vulkan1.1", "-std=310es",
                          "-fauto-bind-uniforms", "-fauto-map-locations",
                          "-fshader-stage=" + stage_name, "-o", str(spv_path), str(src)],
                         capture_output=True, text=True)
    blob = spv_path.read_bytes() if spv_path.exists() else b""
    if run.returncode == 0 and len(blob) >= 20 and blob[:4] == b"\x03\x02\x23\x07" and len(blob) % 4 == 0:
        return index, blob, ""
    why = (run.stderr or run.stdout or "glslc failed").strip().splitlines()
    err_path.write_text("\n".join(why[:12]), encoding="utf-8")
    return index, b"", (why[0][:180] if why else "glslc failed")


def _fxlc_glsl(code: bytes) -> str:
    """Effect literal blob (CTAB/CLIT/FXLC, no GPU instructions). The color is
    the blob's own CLIT doubles, not the representative fill."""
    if len(code) < 16 or len(code) % 4 or struct.unpack_from("<I", code, 0)[0] != 0x54580100:
        return ""
    words = list(struct.unpack_from("<" + "I" * (len(code) // 4), code))
    pos = 1
    literals = []
    clit = struct.unpack("<I", b"CLIT")[0]
    while pos < len(words):
        token = words[pos]
        if token == 0x0000FFFF:
            break
        if (token & 0xFFFF) != 0xFFFE:
            return ""
        length = (token >> 16) & 0x7FFF
        if length < 1 or pos + 1 + length > len(words):
            return ""
        if words[pos + 1] == clit:
            payload = words[pos + 2:pos + 1 + length]
            if not payload:
                return ""
            count = payload[0]
            if count < 4 or 1 + count * 2 > len(payload):
                return ""
            for i in range(4):
                raw = struct.pack("<II", payload[1 + i * 2], payload[1 + i * 2 + 1])
                value = struct.unpack("<d", raw)[0]
                if value != value or abs(value) > 1.0e6:
                    return ""
                literals.append(value)
            break
        pos += 1 + length
    if len(literals) < 4:
        return ""
    comps = ", ".join(f"{value:.8g}" for value in literals)
    return ("#version 310 es\nprecision highp float;\n"
            "layout(location = 0) out vec4 o;\n"
            f"void main() {{ o = vec4({comps}); }}\n")


def _placeholder_prefix(raw: bytes) -> bool:
    text = raw[:500]
    return (b"void_fill.x - void_fill.x" in text or b"o = void_fill" in text
            or b"gl_Position = vec4(void_fill" in text)


def replace_disasm(library: Path, workers: int) -> None:
    """Replace fxc listings that were stored as bytecode and given the origin
    vertex placeholder. Only those programs are rewritten."""
    if not library.is_file():
        raise SystemExit(f"missing {library}")
    stage = OUT / "disasm-fix"
    stage.mkdir(parents=True, exist_ok=True)
    with library.open("rb") as handle:
        header = handle.read(64)
    if header[:4] != b"VSLB":
        raise SystemExit("library magic")
    version, nident, nprog, nbc, nerr, ident_off, prog_off, bc_off, err_off = struct.unpack_from(
        "<IIIIIIIII", header, 4)
    if version != 1:
        raise SystemExit(f"library version {version}")
    listings = []
    fxlc = []
    with library.open("rb") as handle:
        for index in range(nprog):
            handle.seek(prog_off + index * 80 + 8)
            glsl_off, glsl_len = struct.unpack("<II", handle.read(8))
            handle.seek(prog_off + index * 80 + 40)
            code_off, code_len = struct.unpack("<II", handle.read(8))
            handle.seek(glsl_off)
            if not _placeholder_prefix(handle.read(min(glsl_len, 500))):
                continue
            handle.seek(code_off)
            code = handle.read(code_len)
            if code.startswith(b"//"):
                path = stage / f"{index}.asm"
                if not path.exists() or path.read_bytes() != code:
                    path.write_bytes(code)
                listings.append((index, path))
            elif _fxlc_glsl(code):
                fxlc.append(index)
    print(f"disasm listings {len(listings)} effect literals {len(fxlc)}", flush=True)
    if listings:
        list_path = stage / "list.txt"
        list_path.write_text("".join(str(path) + "\n" for _index, path in listings), encoding="utf-8")
        exe = build_translator()
        log_path = stage / "translate.log"
        with log_path.open("w", encoding="utf-8") as log:
            run = subprocess.run([str(exe), str(list_path)], stdout=log, stderr=subprocess.STDOUT, text=True)
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-500:]
        print(tail, flush=True)
        if run.returncode != 0:
            raise SystemExit("disasm translator failed")
    glslc = str(find_glslc())
    jobs = []
    pieces = {}
    failed_asm = 0
    for index, path in listings:
        _stage_id, ok, swizzle = read_meta(path.with_suffix(".meta"))
        glsl = path.with_suffix(".glsl").read_text(encoding="utf-8", errors="replace") if path.with_suffix(".glsl").exists() else ""
        tok = path.with_suffix(".tok")
        code = tok.read_bytes() if tok.is_file() else b""
        if not ok or not bytecode_valid(code) or _placeholder_prefix(glsl.encode("utf-8", "replace")):
            failed_asm += 1
            continue
        refl = path.with_suffix(".refl").read_bytes() if path.with_suffix(".refl").exists() else b"\0" * 6
        swz = path.with_suffix(".swz").read_bytes() if swizzle and path.with_suffix(".swz").exists() else b""
        if glsl and not glsl.endswith("\0"):
            glsl += "\0"
        if swz and not swz.endswith(b"\0"):
            swz += b"\0"
        pieces[index] = {
            "code": code, "glsl": glsl.encode("utf-8"), "refl": refl if len(refl) >= 6 else b"\0" * 6,
            "swz": swz.encode("utf-8") if isinstance(swz, str) else swz, "stage": _stage_id,
            "fill": fill_of(glsl.encode("utf-8")), "replace_code": True,
        }
        jobs.append((index, glsl, _stage_id, glslc))
    for index in fxlc:
        with library.open("rb") as handle:
            handle.seek(prog_off + index * 80 + 40)
            code_off, code_len = struct.unpack("<II", handle.read(8))
            handle.seek(code_off)
            code = handle.read(code_len)
        text = _fxlc_glsl(code)
        if not text:
            continue
        pieces[index] = {
            "code": code, "glsl": (text + "\0").encode("utf-8"), "refl": b"\0" * 6, "swz": b"",
            "stage": 1, "fill": FILL_DEFAULT, "replace_code": False,
        }
        jobs.append((index, text, 1, glslc))
    print(f"translate ok {len(pieces)} asm_failed {failed_asm}", flush=True)
    spirv = {}
    reasons = {}
    with ProcessPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(_disasm_spirv, job) for job in jobs]
        done = 0
        for fut in as_completed(futures):
            index, blob, why = fut.result()
            done += 1
            if blob:
                spirv[index] = blob
            elif len(reasons) < 12:
                reasons[index] = why
            if done % 200 == 0 or done == len(jobs):
                print(f"spirv {done}/{len(jobs)} ok {len(spirv)}", flush=True)
    for index, why in sorted(reasons.items()):
        print(f"spirv fail {index}: {why}", flush=True)
    ready = [index for index in pieces if index in spirv]
    if len(ready) < 1200:
        raise SystemExit(f"only {len(ready)} placeholder programs produced GLSL and SPIR-V")
    print(f"patching {len(ready)} programs into {library.name}", flush=True)
    buf = bytearray(library.read_bytes())
    blob_off = struct.unpack_from("<I", buf, 40)[0]
    extra = bytearray()

    def add(blob: bytes) -> int:
        while (len(buf) + len(extra)) % 4:
            extra.append(0)
        off = len(buf) + len(extra)
        extra.extend(blob)
        return off

    bc_rows = [list(struct.unpack_from("<QII", buf, bc_off + i * 16)) for i in range(nbc)]
    key_owner = {row[0]: row[1] for row in bc_rows}
    row_of = {}
    for at, row in enumerate(bc_rows):
        row_of.setdefault((row[1], row[0]), at)
    accepted = []
    for index in ready:
        piece = pieces[index]
        code = piece["code"]
        base = prog_off + index * 80
        old_off, old_len = struct.unpack_from("<II", buf, base + 40)
        old = bytes(buf[old_off:old_off + old_len])
        old_key = fnv64(old)
        new_key = fnv64(code)
        if piece["replace_code"] and new_key != old_key:
            owner = key_owner.get(new_key)
            same = False
            if owner is not None and owner != index:
                if owner in pieces and pieces[owner]["code"] == code:
                    same = True
                else:
                    owner_off, owner_len = struct.unpack_from("<II", buf, prog_off + owner * 80 + 40)
                    same = bytes(buf[owner_off:owner_off + owner_len]) == code
                if not same:
                    print(f"fnv collision {index} with program {owner}", flush=True)
                    continue
            if not same:
                at = row_of.get((index, old_key))
                if at is None:
                    print(f"missing bytecode row for program {index}", flush=True)
                    continue
                bc_rows[at][0] = new_key
                bc_rows[at][2] = len(code)
                key_owner.pop(old_key, None)
                key_owner[new_key] = index
        accepted.append(index)
    print(f"accepted {len(accepted)}", flush=True)
    for index in accepted:
        piece = pieces[index]
        base = prog_off + index * 80
        glsl_off = add(piece["glsl"])
        spirv_off = add(spirv[index])
        refl_off = add(piece["refl"])
        swz = piece["swz"]
        swz_off = add(swz) if swz else 0
        if piece["replace_code"]:
            code_off = add(piece["code"])
            code_len = len(piece["code"])
            struct.pack_into("<Q", buf, base, fnv64(piece["code"]))
        else:
            code_off, code_len = struct.unpack_from("<II", buf, base + 40)
        struct.pack_into("<II", buf, base + 8, glsl_off, len(piece["glsl"]))
        struct.pack_into("<II", buf, base + 16, spirv_off, len(spirv[index]))
        struct.pack_into("<II", buf, base + 24, refl_off, len(piece["refl"]))
        struct.pack_into("<II", buf, base + 32, swz_off, len(swz))
        struct.pack_into("<II", buf, base + 40, code_off, code_len)
        struct.pack_into("<4f", buf, base + 48, *piece["fill"])
        struct.pack_into("<II", buf, base + 64, piece["stage"], 0)
    order = sorted(range(len(bc_rows)), key=lambda i: bc_rows[i][0])
    packed_rows = [bc_rows[i] for i in order]
    for prev, row in zip(packed_rows, packed_rows[1:]):
        if prev[0] == row[0]:
            raise SystemExit(f"bytecode key collision {prev[0]:016x}")
    for i, row in enumerate(packed_rows):
        struct.pack_into("<QII", buf, bc_off + i * 16, *row)
    buf.extend(extra)
    struct.pack_into("<I", buf, 44, len(buf) - blob_off)
    left = 0
    for index in range(nprog):
        base = prog_off + index * 80
        glsl_off, glsl_len = struct.unpack_from("<II", buf, base + 8)
        if glsl_off + min(glsl_len, 500) > len(buf):
            raise SystemExit(f"program {index} glsl is outside the library")
        if _placeholder_prefix(bytes(buf[glsl_off:glsl_off + min(glsl_len, 500)])):
            left += 1
    if left:
        raise SystemExit(f"{left} programs are still the representative placeholder")
    dest = library.with_name(library.name + ".next")
    dest.write_bytes(buf)
    dest.replace(library)
    print(f"replaced listings in {library} bytes {library.stat().st_size} placeholders {left}", flush=True)


def patch_fill_spirv(library: Path, workers: int) -> None:
    """Replace representative-fill SPIR-V with glslc output for those programs only.

    Appends the new blobs and repoints the program records. The shared fill
    blob stays where it is, so any other record that still names it is unchanged.
    A limited refresh_spirv does not write the library; this does, for the
    fill-SPIR-V set only.
    """
    import mmap
    if not library.is_file():
        raise SystemExit(f"missing {library}")
    fill = representative_spirv()
    glslc = str(find_glslc())
    jobs = []
    spirv_off_of = []
    with library.open("rb") as handle:
        mapped = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            if mapped[:4] != b"VSLB":
                raise SystemExit("library magic")
            version, nident, nprog, nbc, nerr, ident_off, prog_off, bc_off, err_off = struct.unpack_from(
                "<IIIIIIIII", mapped, 4)
            blob_off, blob_len = struct.unpack_from("<II", mapped, 40)
            if version != 1 or blob_off + blob_len != len(mapped):
                raise SystemExit(f"library version {version} or truncated blob")
            for index in range(nprog):
                base = prog_off + index * 80
                glsl_off, glsl_len, spirv_off, spirv_len = struct.unpack_from("<IIII", mapped, base + 8)
                stage = struct.unpack_from("<I", mapped, base + 64)[0]
                spirv_off_of.append((spirv_off, spirv_len))
                if spirv_len != len(fill) or bytes(mapped[spirv_off:spirv_off + spirv_len]) != fill:
                    continue
                raw = bytes(mapped[glsl_off:glsl_off + glsl_len]).split(b"\0", 1)[0]
                if _placeholder_prefix(raw) or b"void main" not in raw:
                    raise SystemExit(f"program {index} has fill SPIR-V and is not a translated shader")
                jobs.append((index, raw.decode("utf-8", "replace"), stage, glslc, fill))
        finally:
            mapped.close()
    print(f"fill spirv programs {len(jobs)} of {nprog}", flush=True)
    if not jobs:
        print("no representative-fill SPIR-V remains on a program record", flush=True)
        return
    results = {}
    with ProcessPoolExecutor(max_workers=max(1, min(workers, len(jobs)))) as pool:
        futures = [pool.submit(_refresh_job, job) for job in jobs]
        for fut in as_completed(futures):
            index, blob, bad, why = fut.result()
            results[index] = (blob, bad, why)
            print(f"spirv {index} bytes {len(blob)} fallback {int(bad)}", flush=True)
    failed = sorted(index for index, (_blob, bad, _why) in results.items() if bad)
    if failed:
        for index in failed:
            print(f"fail {index}: {results[index][2].splitlines()[0][:180]}", flush=True)
        raise SystemExit(f"{len(failed)} fill programs did not compile")
    with library.open("r+b") as handle:
        handle.seek(0, 2)
        end = handle.tell()
        handle.seek(0)
        header = handle.read(64)
        version, nident, nprog, nbc, nerr, ident_off, prog_off, bc_off, err_off = struct.unpack_from(
            "<IIIIIIIII", header, 4)
        blob_off, blob_len = struct.unpack_from("<II", header, 40)
        if blob_off + blob_len != end:
            raise SystemExit("blob length does not match file size")
        extra = bytearray()
        placed = {}

        def add(data: bytes) -> int:
            while (end + len(extra)) % 4:
                extra.append(0)
            off = end + len(extra)
            extra.extend(data)
            return off

        updates = []
        for index, (blob, _bad, _why) in sorted(results.items()):
            if blob[:4] != b"\x03\x02\x23\x07" or len(blob) < 20 or len(blob) % 4 or blob == fill:
                raise SystemExit(f"program {index} produced SPIR-V that is not a replacement")
            off = placed.get(blob)
            if off is None:
                off = add(blob)
                placed[blob] = off
            updates.append((index, off, len(blob)))
        handle.seek(end)
        handle.write(extra)
        new_end = end + len(extra)
        for index, off, length in updates:
            base = prog_off + index * 80
            handle.seek(base + 68)
            flags = struct.unpack("<I", handle.read(4))[0]
            handle.seek(base + 16)
            handle.write(struct.pack("<II", off, length))
            handle.seek(base + 68)
            handle.write(struct.pack("<I", flags & ~1))
        handle.seek(44)
        handle.write(struct.pack("<I", new_end - blob_off))
        handle.flush()
    with library.open("rb") as handle:
        mapped = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            new_blob_len = struct.unpack_from("<I", mapped, 44)[0]
            if struct.unpack_from("<I", mapped, 40)[0] + new_blob_len != len(mapped):
                raise SystemExit("patched blob length does not match the file")
            still = 0
            for index, (old_off, old_len) in enumerate(spirv_off_of):
                base = prog_off + index * 80
                spirv_off, spirv_len = struct.unpack_from("<II", mapped, base + 16)
                if index in results:
                    blob = bytes(mapped[spirv_off:spirv_off + spirv_len])
                    if blob == fill or blob[:4] != b"\x03\x02\x23\x07":
                        raise SystemExit(f"program {index} still has fill SPIR-V")
                    flags = struct.unpack_from("<I", mapped, base + 68)[0]
                    if flags & 1:
                        raise SystemExit(f"program {index} still has the glslc-failure flag")
                    continue
                if (spirv_off, spirv_len) != (old_off, old_len):
                    raise SystemExit(f"program {index} SPIR-V offset changed")
                if spirv_len == len(fill) and bytes(mapped[spirv_off:spirv_off + spirv_len]) == fill:
                    still += 1
            if still:
                raise SystemExit(f"{still} programs still name the fill SPIR-V")
        finally:
            mapped.close()
    print(f"patched {len(updates)} programs, library bytes {library.stat().st_size}", flush=True)


REQUEST_DIRS = (
    ROOT / "build/tension-20261031/shaderwarm-agent/device/requests-union",
    ROOT / "build/shadercache/dynamic-requests",
    ROOT / "build/shadercache/all-requests",
    ROOT / "build/shadercache/ru-ire-requests/requests",
)


def parse_request(data: bytes):
    """The on-disk request written by shader_service: header, macro blob, source."""
    def take_line(at: int):
        end = data.find(b"\n", at)
        if end < 0:
            raise ValueError("truncated request header")
        return data[at:end], end + 1

    at = 0
    text, at = take_line(at)
    if not text.startswith(b"function="):
        raise ValueError("function")
    function = text[9:].decode("ascii")
    text, at = take_line(at)
    if not text.startswith(b"profile="):
        raise ValueError("profile")
    profile = text[8:].decode("ascii")
    text, at = take_line(at)
    if not text.startswith(b"flags="):
        raise ValueError("flags")
    flags = int(text[6:])
    text, at = take_line(at)
    if not text.startswith(b"include="):
        raise ValueError("include")
    text, at = take_line(at)
    if not text.startswith(b"macros="):
        raise ValueError("macros")
    mlen = int(text[7:])
    macros = data[at:at + mlen]
    if len(macros) != mlen:
        raise ValueError("short macros")
    at += mlen
    text, at = take_line(at)
    if not text.startswith(b"source="):
        raise ValueError("source")
    slen = int(text[7:])
    source = data[at:at + slen]
    if len(source) != slen:
        raise ValueError("short source")
    return function, profile, flags, macros, source


def request_identity(source: bytes, function: str, profile: str, flags: int, macros: bytes) -> int:
    """Same FNV-1a shader_service uses for the cache file name."""
    digest = fnv64(source)
    digest = fnv64(b"\0", digest)
    digest = fnv64(macros, digest)
    digest = fnv64(function.encode("ascii") + b"\0", digest)
    digest = fnv64(profile.encode("ascii") + b"\0", digest)
    return fnv64(struct.pack("<I", flags), digest)


def repack_families(library: Path) -> None:
    """Insert a family table into an existing VSLB without rewriting shader bytes.

    Request files supply the HLSL shader_service hashed. Each (family, stage)
    row points at the lowest program index of that family. SPIR-V and bytecode
    stay at the same blob offsets plus the table's shift.
    """
    import mmap

    if not library.is_file():
        raise SystemExit(f"missing {library}")
    with library.open("rb") as handle:
        mapped = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            if mapped[:4] != b"VSLB" or struct.unpack_from("<I", mapped, 4)[0] != 1:
                raise SystemExit("not a version-1 VSLB")
            nident, nprog, nbc, nerr = struct.unpack_from("<IIII", mapped, 8)
            ident_off, prog_off, bc_off, err_off = struct.unpack_from("<IIII", mapped, 24)
            blob_off, blob_len = struct.unpack_from("<II", mapped, 40)
            if blob_off + blob_len != len(mapped):
                raise SystemExit("blob length does not match file size")
            index_end = err_off + nerr * 16
            if index_end != blob_off:
                raise SystemExit(f"index ends at {index_end}, blob starts at {blob_off}")
            if ident_off != 64 or prog_off != ident_off + nident * 16 or bc_off != prog_off + nprog * 80 or err_off != bc_off + nbc * 16:
                raise SystemExit("index tables are not packed against the header")
            existing_families = struct.unpack_from("<I", mapped, 48)[0]
            if existing_families:
                raise SystemExit(f"library already has {existing_families} family rows")
            idents = {}
            for i in range(nident):
                key, program, flags = struct.unpack_from("<QII", mapped, ident_off + i * 16)
                idents[key] = (program, flags)
            stages = [struct.unpack_from("<I", mapped, prog_off + i * 80 + 64)[0] for i in range(nprog)]
            old_spirv = [struct.unpack_from("<II", mapped, prog_off + i * 80 + 16) for i in range(nprog)]
            family_first = {}
            row_request = {}
            other_request = {}
            used = skipped = malformed = mismatch = errors = stage_skip = 0
            seen = 0
            for folder in REQUEST_DIRS:
                if not folder.is_dir():
                    continue
                for name in os.listdir(folder):
                    if not name.endswith(".req"):
                        continue
                    seen += 1
                    path = folder / name
                    try:
                        function, profile, flags, macros, source = parse_request(path.read_bytes())
                        ident = request_identity(source, function, profile, flags, macros)
                    except (ValueError, UnicodeDecodeError):
                        malformed += 1
                        continue
                    if ident != int(name[:-4], 16):
                        mismatch += 1
                        continue
                    row = idents.get(ident)
                    if row is None:
                        skipped += 1
                        continue
                    program, flag = row
                    if flag & 1 or program >= nprog:
                        errors += 1
                        continue
                    stage = 1 if profile.startswith("p") else 0
                    if stages[program] != stage:
                        stage_skip += 1
                        continue
                    slot = (family_key(profile, function, source), stage)
                    item = (ident, program, path, profile, function)
                    previous = family_first.get(slot)
                    if previous is None or program < previous:
                        old = row_request.get(slot)
                        family_first[slot] = program
                        row_request[slot] = item
                        if old is not None and old[1] != program and old[3] == profile and old[4] == function:
                            other_request[slot] = old
                        else:
                            stale = other_request.get(slot)
                            if stale is not None and stale[1] == program:
                                other_request.pop(slot, None)
                    elif program != previous:
                        row = row_request.get(slot)
                        if (row is not None and program != row[1] and slot not in other_request
                                and row[3] == profile and row[4] == function):
                            other_request[slot] = item
                    used += 1
                    if seen % 10000 == 0:
                        print(f"requests {seen} families {len(family_first)}", flush=True)
            if not family_first:
                raise SystemExit("no request matched a packed program")
            rows = sorted(((key, program, stage) for (key, stage), program in family_first.items()),
                          key=lambda row: (row[0], row[2]))
            if any(rows[i][0] == rows[i - 1][0] and rows[i][2] == rows[i - 1][2] for i in range(1, len(rows))):
                raise SystemExit("duplicate family row")
            nfamily = len(rows)
            family_off = index_end
            new_blob_off = (family_off + nfamily * 16 + 3) & ~3
            delta = new_blob_off - blob_off
            print(f"families {nfamily} multi {len(other_request)} used {used} skipped {skipped} "
                  f"malformed {malformed} mismatch {mismatch} errors {errors} stage_skip {stage_skip} "
                  f"delta {delta}", flush=True)

            def spirv_bytes(view, off, length, shift):
                if not length:
                    return b""
                return bytes(view[off + shift:off + shift + length])

            samples = [0, 11, 1977, 21121, 27287, 37523, 45883, 48056, 53651, 54803, 54806]
            before = {}
            for index in samples:
                if index < nprog:
                    off, length = old_spirv[index]
                    before[index] = spirv_bytes(mapped, off, length, 0)

            out_path = library.with_suffix(".bin.repack")
            with out_path.open("wb") as dst:
                header = bytearray(64)
                header[0:4] = b"VSLB"
                struct.pack_into("<IIIIIIIII", header, 4, 1, nident, nprog, nbc, nerr,
                                 ident_off, prog_off, bc_off, err_off)
                struct.pack_into("<II", header, 40, new_blob_off, blob_len)
                struct.pack_into("<II", header, 48, nfamily, family_off)
                dst.write(header)
                dst.write(mapped[ident_off:ident_off + nident * 16])
                for i in range(nprog):
                    record = bytearray(mapped[prog_off + i * 80:prog_off + i * 80 + 80])
                    for field in (8, 16, 24, 32, 40):
                        off, length = struct.unpack_from("<II", record, field)
                        if not length:
                            continue
                        if off < blob_off:
                            raise SystemExit(f"program {i} field {field} offset {off} is outside the blob")
                        struct.pack_into("<I", record, field, off + delta)
                    dst.write(record)
                dst.write(mapped[bc_off:bc_off + nbc * 16])
                for i in range(nerr):
                    record = bytearray(mapped[err_off + i * 16:err_off + i * 16 + 16])
                    off, length = struct.unpack_from("<II", record, 0)
                    if length:
                        if off < blob_off:
                            raise SystemExit(f"error {i} offset {off} is outside the blob")
                        struct.pack_into("<I", record, 0, off + delta)
                    dst.write(record)
                for key, program, stage in rows:
                    dst.write(struct.pack("<QII", key, program, stage))
                dst.write(b"\0" * (new_blob_off - (family_off + nfamily * 16)))
                remaining = blob_len
                at = blob_off
                while remaining:
                    step = min(8 << 20, remaining)
                    dst.write(mapped[at:at + step])
                    at += step
                    remaining -= step
            proof_dir = library.parent / "family-proof"
            proof_dir.mkdir(parents=True, exist_ok=True)
            chosen = None
            for slot, other in other_request.items():
                row = row_request.get(slot)
                if row is None or other[1] == row[1]:
                    continue
                if row[3] != other[3] or row[4] != other[4]:
                    continue
                if family_first[slot] != row[1]:
                    continue
                chosen = (slot, row, other)
                break
            if chosen is None:
                fam, stage = next(iter(row_request))
                left = right = row_request[(fam, stage)]
                distinct = 0
            else:
                (fam, stage), left, right = chosen
                distinct = 1
            if left[1] != family_first[(fam, stage)]:
                raise SystemExit("family proof is not the row program")

            def dump(item, dest):
                _ident, program, path, profile, function = item
                got_function, got_profile, _flags, _macros, source = parse_request(path.read_bytes())
                if got_function != function or got_profile != profile:
                    raise SystemExit(f"request {path.name} header does not match the family row")
                if family_key(profile, function, source) != fam:
                    raise SystemExit(f"request {path.name} left family {fam:016x}")
                mapped_row = idents.get(_ident)
                if mapped_row is None or mapped_row[0] != program:
                    raise SystemExit(f"request {path.name} is not program {program}")
                dest.write_bytes(source)
                return profile, function

            profile_a, function_a = dump(left, proof_dir / "a.hlsl")
            profile_b, function_b = dump(right, proof_dir / "b.hlsl")
            (proof_dir / "manifest.txt").write_text(
                f"profile={profile_a}\nfunction={function_a}\nstage={stage}\n"
                f"identity_a={left[0]:016x}\nidentity_b={right[0]:016x}\n"
                f"program_a={left[1]}\nprogram_b={right[1]}\n"
                f"family={fam:016x}\ndistinct={distinct}\n"
                f"profile_b={profile_b}\nfunction_b={function_b}\n",
                encoding="utf-8")
        finally:
            mapped.close()

    with out_path.open("rb") as handle:
        mapped = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            got_n, got_off = struct.unpack_from("<II", mapped, 48)
            got_blob, got_len = struct.unpack_from("<II", mapped, 40)
            if got_n != nfamily or got_off != family_off:
                raise SystemExit("family header was not written")
            if got_blob + got_len != len(mapped):
                raise SystemExit("repacked blob length does not reach the end of the file")
            if got_n == 0 or any(row[0] == 0 for row in rows):
                raise SystemExit("family keys must be non-zero")
            previous_key = None
            proof_prog = None
            for index, (key, program, stage_id) in enumerate(rows):
                off = family_off + index * 16
                got_key, got_program, got_stage = struct.unpack_from("<QII", mapped, off)
                if (got_key, got_program, got_stage) != (key, program, stage_id):
                    raise SystemExit(f"family row {index} does not match the table that was written")
                if previous_key is not None and (got_key, got_stage) <= previous_key:
                    raise SystemExit("family table is not strictly sorted")
                previous_key = (got_key, got_stage)
                if program >= nprog:
                    raise SystemExit(f"family row {index} program {program} is out of range")
                if (got_key, got_stage) == (fam, stage):
                    proof_prog = got_program
            if proof_prog != left[1]:
                raise SystemExit("family table row does not point at the proof program")
            for index, blob in before.items():
                off, length = struct.unpack_from("<II", mapped, prog_off + index * 80 + 16)
                if bytes(mapped[off:off + length]) != blob:
                    raise SystemExit(f"program {index} SPIR-V changed")
                if length >= 4 and mapped[off:off + 4] != b"\x03\x02\x23\x07":
                    raise SystemExit(f"program {index} SPIR-V lost its magic")
            fill = representative_spirv()
            still = 0
            for index in range(nprog):
                off, length = struct.unpack_from("<II", mapped, prog_off + index * 80 + 16)
                if length == len(fill) and bytes(mapped[off:off + length]) == fill:
                    still += 1
            if still:
                raise SystemExit(f"{still} programs still name the fill SPIR-V")
        finally:
            mapped.close()
    os.replace(out_path, library)
    print(f"repacked {library} bytes {library.stat().st_size} families {nfamily} "
          f"proof {left[0]:016x}/{right[0]:016x} programs {left[1]}/{right[1]}", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 4) - 1))
    parser.add_argument("--skip-spirv", action="store_true")
    parser.add_argument("--merge-static", action="store_true")
    parser.add_argument("--merge-db", action="store_true")
    parser.add_argument("--merge-embedded", action="store_true")
    parser.add_argument("--merge-requests", default="")
    parser.add_argument("--refresh-spirv", action="store_true",
                        help="Recompile stored GLSL to SPIR-V in the existing library")
    parser.add_argument("--patch-fill-spirv", action="store_true",
                        help="Replace representative-fill SPIR-V on program records with glslc output")
    parser.add_argument("--repack-families", action="store_true",
                        help="Insert family rows into the existing library without rewriting SPIR-V")
    parser.add_argument("--replace-disasm", action="store_true",
                        help="Assemble stored fxc listings and replace their placeholder GLSL and SPIR-V")
    args = parser.parse_args()
    if args.replace_disasm:
        replace_disasm(OUT / "void_shaderlib.bin", args.workers)
        return
    if args.patch_fill_spirv:
        patch_fill_spirv(OUT / "void_shaderlib.bin", args.workers)
        return
    if args.repack_families:
        repack_families(OUT / "void_shaderlib.bin")
        return
    if args.refresh_spirv:
        refresh_spirv(OUT / "void_shaderlib.bin", args.workers, args.limit)
        return
    if args.merge_db:
        merge_databases(OUT / "void_shaderlib.bin")
        return
    if args.merge_static:
        merge_static(OUT / "void_shaderlib.bin")
        return
    if args.merge_embedded or args.merge_requests:
        merge_extra(OUT / "void_shaderlib.bin", args.merge_embedded, args.merge_requests)
        return
    if not PREGEN.is_dir():
        raise SystemExit(f"missing {PREGEN}")
    bins, idents, errs = group(args.limit)
    translate(bins)
    if not args.skip_spirv:
        failed = compile_spirv(bins, args.workers)
        print(f"spirv fallback programs {failed}", flush=True)
    suffix = "" if not args.limit else f".limit{args.limit}"
    pack(bins, idents, errs, OUT / f"void_shaderlib{suffix}.bin")


if __name__ == "__main__":
    main()
