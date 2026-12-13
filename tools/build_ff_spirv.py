"""Compile the port's fixed-function shaders before building the native renderer."""
import hashlib
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build/ff-spirv/void_ff_spirv.inc"
SOURCES = ROOT / "android/shaders"
OPTIONS = ("--target-env=vulkan1.0", "-O")


def generate(ndk: Path) -> Path:
    tools = ndk / "shader-tools/windows-x86_64"
    glslc = tools / "glslc.exe"
    vertex, fragment = (SOURCES / f"ff.{stage}" for stage in ("vert", "frag"))
    present_vertex, present_fragment = (SOURCES / f"present.{stage}" for stage in ("vert", "frag"))
    # The vertex shaders in both game libraries supply a prefix of the eight
    # texture coordinates and any of the two colors. The complete fixed vertex
    # half supplies all ten varyings.
    masks = [((1 << coords) - 1) * 4 + colors for coords in range(9) for colors in range(4)]
    with glslc.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256")
    for source in (vertex, fragment, present_vertex, present_fragment, Path(__file__)):
        digest.update(source.read_bytes())
    stamp = f"/* Fixed-function SPIR-V, build {digest.hexdigest()}. */\n"
    if OUT.is_file() and OUT.read_text(encoding="ascii").startswith(stamp):
        return OUT

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT.parent) as temp:
        temp = Path(temp)
        spv = temp / "shader.spv"
        header = temp / OUT.name
        with header.open("w", encoding="ascii", newline="\n") as f:
            f.write(stamp)

            def write_shader(name, src, *defines):
                subprocess.run([glslc, *OPTIONS, *defines, "-o", spv, src], check=True)
                subprocess.run([tools / "spirv-val.exe", "--target-env", "vulkan1.0", spv], check=True)
                code = tuple(word for (word,) in struct.iter_unpack("<I", spv.read_bytes()))
                f.write(f"static const uint32_t {name}[] = {{\n")
                for i in range(0, len(code), 8):
                    f.write("    " + ", ".join(f"0x{word:08x}u" for word in code[i:i + 8]) + ",\n")
                f.write("};\n")

            f.write("#ifdef VOID_PRESENT_SHADER\n")
            write_shader("void_present_vs_spv", present_vertex)
            write_shader("void_present_ps_spv", present_fragment)
            f.write("#else\n")
            write_shader("void_ff_vs_spv", vertex)
            for mask in masks:
                write_shader(f"void_ff_ps_{mask}", fragment, f"-DAVAILABLE={mask}")
            f.write("static const struct { uint32_t mask, words; const uint32_t *code; } void_ff_ps_spv[] = {\n")
            for mask in masks:
                name = f"void_ff_ps_{mask}"
                f.write(f"    {{ {mask}, sizeof {name} / sizeof {name}[0], {name} }},\n")
            f.write("};\n#endif\n")
        header.replace(OUT)
    return OUT


def masks():
    """Nine texcoord prefixes times four color combinations. Not one shader per draw key."""
    return [((1 << coords) - 1) * 4 + colors for coords in range(9) for colors in range(4)]


def _expand_fragment(text: str, mask: int) -> str:
    """Replace the Vulkan sampler and varying macros. GLES ES does not paste tokens."""
    start = text.find("#define SAMPLERS")
    end = text.find("layout(location = 0) out vec4 out_color;")
    if start < 0 or end < 0 or start > end:
        raise SystemExit("fixed-function fragment block was not found")
    samplers = []
    for n in range(8):
        samplers.append(f"layout(binding = {n}) uniform sampler2D tex2d{n};")
        samplers.append(f"layout(binding = {n + 8}) uniform samplerCube texcube{n};")
    cases = "\n".join(
        f"        case {n}: return kind == 1u ? texture(texcube{n}, tc.xyz) : texture(tex2d{n}, tc.xy);"
        for n in range(8))
    varyings = []
    if mask & 1:
        varyings.append("layout(location = 16) in highp vec4 io_10_0;")
    else:
        varyings.append("const highp vec4 io_10_0 = vec4(1.0);")
    if mask & 2:
        varyings.append("layout(location = 17) in highp vec4 io_10_1;")
    else:
        varyings.append("const highp vec4 io_10_1 = vec4(0.0);")
    for n in range(8):
        if mask & (4 << n):
            varyings.append(f"layout(location = {n}) in highp vec4 io_5_{n};")
        else:
            varyings.append(f"const vec4 io_5_{n} = vec4(0.0, 0.0, 0.0, 1.0);")
    block = "\n".join(samplers) + "\n" + (
        "vec4 sample_stage(int stage, uint kind, vec4 tc) {\n"
        "    if (kind > 1u) return vec4(0.0, 0.0, 0.0, 1.0);\n"
        "    switch (stage) {\n"
        f"{cases}\n"
        "    }\n"
        "    return vec4(0.0);\n"
        "}\n"
    ) + "\n".join(varyings) + "\n\n"
    return text[:start] + block + text[end:]


def gles_text(src: str, *, mask=None, stage="vs") -> str:
    """Constant-driven Vulkan GLSL as GLES 3.00. Samplers stay unbound uniforms
    (texture units). The vertex block is binding 0 and the fragment block is
    binding 1 so they do not share a binding with a sampler. Varyings use
    MojoShader names (io_5_n, io_10_0, io_10_1)."""
    text = src.replace("\r\n", "\n")
    if mask is not None:
        text = text.replace("#version 450\n", f"#version 450\n#define AVAILABLE {mask}\n", 1)
    # binding= on a uniform block is GLSL ES 3.10. The host is GLES 3.2.
    text = text.replace("#version 450\n",
                        "#version 310 es\nprecision highp float;\nprecision highp int;\n"
                        "precision highp sampler2D;\nprecision highp samplerCube;\n", 1)
    text = text.replace("layout(set = 0, binding = 0, std140)", "layout(std140, binding = 0)")
    text = text.replace("layout(set = 1, binding = 0, std140)", "layout(std140, binding = 1)")
    text = re.sub(r"layout\s*\(\s*set\s*=\s*[^)]*\)\s*", "", text)
    text = text.replace("layout(location = 16) out vec4 out_diffuse;", "layout(location = 16) out highp vec4 io_10_0;")
    text = text.replace("layout(location = 17) out vec4 out_specular;", "layout(location = 17) out highp vec4 io_10_1;")
    text = text.replace("layout(location = 16) in vec4 in_diffuse;", "layout(location = 16) in highp vec4 io_10_0;")
    text = text.replace("layout(location = 17) in vec4 in_specular;", "layout(location = 17) in highp vec4 io_10_1;")
    if stage == "vs":
        text = text.replace("out_diffuse", "io_10_0")
        text = text.replace("out_specular", "io_10_1")
        # GLES 3.10 rejects a vertex input array. Eight locations keep the
        # same numbering the Vulkan shader used (4..11). A uint loop increment
        # is rejected as an int add, so that loop counts in int.
        inputs = "\n".join(
            f"layout(location = {4 + i}) in vec4 in_texcoord{i};" for i in range(8))
        helper = (
            "vec4 in_texcoord_at(uint index) {\n"
            "    switch (index) {\n"
            + "".join(f"        case {i}u: return in_texcoord{i};\n" for i in range(8))
            + "        default: return vec4(0.0);\n    }\n}\n")
        text = text.replace("layout(location = 4) in vec4 in_texcoord[8];", inputs + "\n" + helper)
        text = text.replace("in_texcoord[tc.x]", "in_texcoord_at(tc.x)")
        text = text.replace(
            "for (uint i = 0; i < state.z; ++i)",
            "for (int i = 0; i < int(state.z); ++i)")
        # D3DCOLOR is BGRA in GLES. Bits 256 and 512 are uploaded only for that
        # path. Vulkan SPIR-V is the unchanged ff.vert and must not swizzle.
        text = text.replace(
            "io_10_0 = (state.x & 8u) != 0u ? in_diffuse : vec4(1.0);",
            "io_10_0 = (state.x & 8u) != 0u ? (((state.x & 256u) != 0u) ? in_diffuse.bgra : in_diffuse) : vec4(1.0);")
        text = text.replace(
            "io_10_1 = (state.x & 16u) != 0u ? in_specular : vec4(0.0);",
            "io_10_1 = (state.x & 16u) != 0u ? (((state.x & 512u) != 0u) ? in_specular.bgra : in_specular) : vec4(0.0);")
        half = "    gl_Position.xy += half_pixel.xy * gl_Position.w;\n"
        if half not in text:
            raise SystemExit("fixed-function vertex half-pixel line missing")
        text = text.replace(
            half,
            half + "    gl_Position.z = gl_Position.z * 2.0 - gl_Position.w;\n",
            1)
    else:
        text = text.replace("in_diffuse", "io_10_0")
        text = text.replace("in_specular", "io_10_1")
    text = text.replace("#define TEXCOORD(N) layout(location = N) in vec4 tc##N",
                        "#define TEXCOORD(N) layout(location = N) in highp vec4 io_5_##N")
    text = text.replace("#define EMPTY_TC(N) const vec4 tc##N = vec4(0.0, 0.0, 0.0, 1.0)",
                        "#define EMPTY_TC(N) const vec4 io_5_##N = vec4(0.0, 0.0, 0.0, 1.0)")
    text = re.sub(r"\btc([0-7])\b", r"io_5_\1", text)
    if stage != "vs":
        # GLSL ES has no token pasting, and a sampler needs an explicit binding.
        # The binding is the texture unit (2D on 0..7, cube on 8..15).
        text = _expand_fragment(text, 0x3FF if mask is None else mask)
    if stage != "vs":
        # Both blocks declare a member `state` with no instance name, so it is
        # a global uniform. The vertex block is binding 0 and this one is
        # binding 1. A strict linker rejects the mismatched binding.
        text = re.sub(r"\bstate\b", "ps_state", text)
    if "void main" not in text or "layout(set" in text or "##" in text:
        raise SystemExit("fixed-function GLSL ES transform failed")
    if not text.endswith("\n"):
        text += "\n"
    return text


# Reserved identity keys. The converter checks these against real identity rows.
# The pixel key is the base plus the mask. A bitwise OR aliases masks that
# already contain bits from a base inside the mask range.
FF_VS_KEY = 0xF000000000000001
FF_PS_BASE = 0xF000000000001000


def library_entries(ndk: Path):
    """(identity, stage, gles_text, spirv_bytes) for the bounded fixed-function set.
    SPIR-V stays the Vulkan modules. GLES text is what the GL fixed path compiles."""
    tools = ndk / "shader-tools/windows-x86_64"
    glslc = tools / "glslc.exe"
    validator = tools / "spirv-val.exe"
    vertex = (SOURCES / "ff.vert").read_text(encoding="utf-8")
    fragment = (SOURCES / "ff.frag").read_text(encoding="utf-8")
    entries = []
    with tempfile.TemporaryDirectory(prefix="ff-lib-") as temp:
        temp = Path(temp)
        spv = temp / "shader.spv"

        def compile_spv(src: Path, *defines) -> bytes:
            subprocess.run([str(glslc), *OPTIONS, *defines, "-o", str(spv), str(src)], check=True)
            subprocess.run([str(validator), "--target-env", "vulkan1.0", str(spv)], check=True)
            return spv.read_bytes()

        vs_src = temp / "ff.vert"
        vs_src.write_text(vertex, encoding="utf-8", newline="\n")
        entries.append((FF_VS_KEY, 0, gles_text(vertex, stage="vs").encode("utf-8") + b"\0", compile_spv(vs_src)))
        ps_src = temp / "ff.frag"
        ps_src.write_text(fragment, encoding="utf-8", newline="\n")
        for mask in masks():
            glsl = gles_text(fragment, mask=mask, stage="ps").encode("utf-8") + b"\0"
            entries.append((FF_PS_BASE + mask, 1, glsl, compile_spv(ps_src, f"-DAVAILABLE={mask}")))
    return entries


if __name__ == "__main__":
    ndk = Path(os.environ.get("ANDROID_NDK", Path.home() / "AppData/Local/Android/Sdk/ndk/27.2.12479018"))
    print(generate(ndk))
