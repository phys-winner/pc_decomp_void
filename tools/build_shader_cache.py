"""Compile every static and procedural shader shipped in the prepared releases.

Uses the game's Effects/static.xml and the retained tutorial material recipes.
Results use android/host/d3dx9.c's exact key and join the PC compiler corpus
in build/shadercache/results. shaderlib_native.py packages native stages.
"""
import json
import hashlib
import itertools
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
from xml.etree import ElementTree as ET

from shader_layouts import (FINALS, PRELIMINARY, final_source, packed_header, preliminary_header,
                            used_interpolators)
from shader_service import ROOT, WORK, build_tool

TUTORIAL_DIR = ROOT / "config/tutorial-shaders"


def hash64(data):
    key = 0xCBF29CE484222325
    for byte in data:
        key = ((key ^ byte) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return key


def request(source, profile, macros=b"", flags=0):
    key = hash64(source + b"\0" + macros + b"main\0" + profile.encode() + b"\0" + struct.pack("<I", flags))
    header = (f"function=main\nprofile={profile}\nflags={flags}\ninclude=no\nmacros={len(macros)}\n".encode()
              + macros + f"source={len(source)}\n".encode())
    return f"{key:016x}", header + source


def tutorial_shaders():
    """Captured SM3 tutorial variants absent from the static effects list."""
    manifest = json.loads((TUTORIAL_DIR / "manifest.json").read_text(encoding="utf-8"))
    for shader in manifest["shaders"]:
        key, data = request((TUTORIAL_DIR / shader["source"]).read_bytes(), manifest["profile"],
                            manifest["macros"].encode("ascii"), manifest["flags"])
        assert key == shader["key"], "Tutorial shader inputs changed: " + shader["source"]
        yield "tutorial/" + key, key, data


def verify_tutorial_bytecode(results):
    manifest = json.loads((TUTORIAL_DIR / "manifest.json").read_text(encoding="utf-8"))
    for shader in manifest["shaders"]:
        data = (results / (shader["key"] + ".bin")).read_bytes()
        assert hashlib.sha256(data).hexdigest() == shader["bytecode_sha256"], shader["key"]


def sprout_shaders(tension=False):
    """Sprout (tree), effect 17FEF5GKDOIWN. The guest packs its final
    inputs after the preliminary compile. The layouts come from the original
    renderer for each fog mode and active branch of this material graph."""
    layout = json.loads((TUTORIAL_DIR / "sprout-layouts.json").read_text())
    template = "94f8a4fde385f847.hlsl" if tension else "ef84496e11a83d3a.hlsl"
    source = (TUTORIAL_DIR / template).read_bytes()
    common = source[source.index(b"\n#if defined(profile_ps_1_1)"):source.index(b"\nhalf3 calcFog(")]
    main = source[source.index(b"\nhalf4 main("):]
    headers = [("\n".join(lines) + "\n").encode() for lines in layout["headers"]]
    for mode, fog in layout["fog"].items():
        tail = ("\n" + "\n".join(fog["lines"]) + "\n").encode() + main
        switch = (False, True)
        # All eight TotalLights declarations occur in retained renderer output.
        # This unlit graph ignores its value, but it is part of the source hash.
        for enabled, blended, hdr, lights in itertools.product(switch, (False,) if tension else switch,
                                                               switch, range(8)):
            body = common
            if mode == "none":
                body = body.replace(b"half4 FogColor;\n", b"")
            body = body.replace(b"TotalLights = 0;", f"TotalLights = {lights};".encode())
            if blended:
                body = body.replace(b"output24 = input17;", b"output24 = input23;")
            if not enabled:
                if tension:
                    body = body.replace(b"output15 = input14;", b"output15 = input0;")
                else:
                    body = body.replace(b"output25 = input24;", b"output25 = input2;")
            branch = ("blended" if blended else "enabled") if enabled else "disabled"
            final = fog["final"][branch]
            for profile, flags, header in (("ps_3_0", 0x4412, fog["preliminary"]),
                                           ("ps_3_0", 0x8410, final), ("ps_2_0", 0x8010, final)):
                macros = (b"hdr_enabled=1\n" if hdr else b"") + f"profile_{profile}=1\nprofile_ps=1\n".encode()
                key, data = request(headers[header] + body + tail, profile, macros, flags)
                yield "sprout/" + key, key, data


def lit_shaders():
    """The bumped, specular, shadowed material (effect key l/3///3////-/) under up
    to seven lights, of which the nearest three at most are lit per pixel. Its
    preliminary texts were collected, its packed finals were not: the game asked
    for them every frame. The ranges are those of the renderer's pregenerator."""
    layout = json.loads((TUTORIAL_DIR / "sprout-layouts.json").read_text())
    source = (TUTORIAL_DIR / "942fba5f64d7c355.hlsl").read_text(encoding="ascii")
    common = source[source.index("\n\n#if defined(profile_ps_1_1)"):source.index("half3 calcFog(")]
    main = source[source.index("half4 main("):]
    blocks = [common.index(f"{{\nhalf3 dir = normalize(Interpolator3D{n})") for n in (1, 3)]
    blocks.append(common.index("output3 = lit_color"))
    block = common[blocks[0]:blocks[1]]
    tokens = common.index("sampler BTextureNormalize")

    def light(n):
        return (block.replace("Interpolator3D1)", f"Interpolator3D{2 * n + 1})")
                .replace("Interpolator3D2)", f"Interpolator3D{2 * n + 2})").replace("[0]", f"[{n}]"))

    assert "".join(map(light, range(3))) == common[blocks[0]:blocks[2]]
    for mode, fog in layout["fog"].items():
        radial = mode.startswith("radial")
        for hdr, total in itertools.product((False, True), range(8)):
            for lit in range(min(total, 3) + 1):
                first = 2 * lit + 1         # 3D: view, two per light, (fog,) position, view, normal
                head = re.sub(r"(?<=Interpolator3D)[789]",
                              lambda m: str(int(m[0]) - 7 + first + radial), common[:tokens])
                body = common[tokens:blocks[0]] + "".join(map(light, range(lit))) + common[blocks[2]:]
                for name in ("LightDirectionOrPosition", "LightColor"):
                    body = body.replace(f"half4 {name}[3];\n", f"half4 {name}[{lit}];\n" if lit else "")
                body = body.replace("TotalLights = 3;", f"TotalLights = {total};")
                if mode == "none":
                    body = body.replace("half4 FogColor;\n", "")
                lines = "\n".join(fog["lines"])
                used = {(4, 0), (2, 0)}
                if lit:
                    used |= {(2, 1)} | {(3, n) for n in range(first)}
                if radial:
                    lines = lines.replace("3D0", f"3D{first}")
                    used.add((3, first))
                elif mode != "none":
                    used.add((1, 0))
                counts = {4: 2, 3: first + 3 + radial, 2: 2, 1: int(mode.startswith("depth"))}
                text = head + body + lines + "\n\n" + main
                for profile, flags, header in (
                        (*PRELIMINARY, preliminary_header(counts)),
                        *((p, f, packed_header(counts, used, p)) for p, f, _ in FINALS)):
                    if profile == "ps_2_0" and lit > 1:
                        continue        # over the 64 arithmetic slots of ps_2_0: no compiler has it
                    macros = ("hdr_enabled=1\n" if hdr else "") + f"profile_{profile}=1\nprofile_ps=1\n"
                    key, data = request((header + text).encode(), profile, macros.encode(), flags)
                    yield f"lit/{mode}/{'hdr' if hdr else 'ldr'}/{total}/{lit}/{profile}/{flags:x}", key, data


def shaders(index_name="research/vfs-index.json"):
    if index_name == "research/vfs-index.json":
        yield from tutorial_shaders()
    yield from lit_shaders()
    yield from sprout_shaders(tension=index_name == "research/vfs-index.polish.json")
    # RendererD3D generates these before reading Effects/static.xml, even with an empty profile.
    source = (b"struct VS_INPUT {\nfloat4 Position: POSITION;\n};\n\n"
              b"float4x4 FullTransform: register(c0);\n\n"
              b"float4 CalcPosition(const VS_INPUT inp) {\nreturn inp.Position;\n}\n\n"
              b"float4 main(VS_INPUT inp): POSITION {\n{\n}\nreturn mul(CalcPosition(inp), FullTransform);\n}\n")
    for profile in ("vs_2_0", "vs_3_0"):
        macros = f"profile_{profile}=1\nprofile_vs=1\n".encode()
        yield "startup/position/" + profile, *request(source, profile, macros, flags=0x8010)

    index = json.loads((ROOT / index_name).read_text(encoding="utf-8"))
    entries = {entry["name"].lower(): (Path(index["source"]) / container["name"], entry)
               for container in index["containers"] for entry in container["entries"]}

    def read(name):
        path, entry = entries[name.lower()]
        with path.open("rb") as handle:
            handle.seek(entry["offset"])
            source = handle.read(entry["size"])
        assert len(source) == entry["size"], name
        return source

    for stage in ET.fromstring(read("Effects\\static.xml")):
        for shader in stage:
            source = read("Effects\\" + shader.attrib["Filename"])
            profile = shader.attrib["Profile"]
            profiles = [profile]
            if profile.startswith(">"):
                minimum = profile[1:]
                supported = ["ps_2_0", "ps_2_a", "ps_2_b", "ps_3_0"] if stage.tag == "Pixel" else ["vs_1_1", "vs_2_0", "vs_3_0"]
                profiles = supported[supported.index(minimum):]
            macros = b""
            for define in filter(None, shader.get("Defines", "").split(";")):
                name, _, value = define.partition("=")
                macros += f"{name}={value}\n".encode()
            for profile in profiles:
                yield "static/" + shader.tag + "/" + profile, *request(source, profile, macros)

    for name in sorted(entries):
        if not name.endswith(".prc"):
            continue
        source = read(name)
        if not source.startswith(b"DDS "):
            yield name, *request(source, "tx_1_0")


def retained_finals():
    """The packed ps_3_0 of every collected preliminary request. Its answer tells
    which interpolators it reads, which is all that the packing depends on. The
    game asks for a ps_2_0 only when this one fails, so it follows a ps_3_0 that
    the compiler has rejected."""
    answers = {path.stem: path for name in ("pregen-results", "results") for path in (WORK / name).glob("*.bin")}
    for folder in ("all-requests", "dynamic-requests"):
        for path in sorted((WORK / folder).glob("*.req")):
            head, _, text = path.read_bytes().partition(b"\nsource=")
            if b"\nflags=%d\n" % PRELIMINARY[1] not in head or path.stem not in answers:
                continue
            code = answers[path.stem].read_bytes()
            source = text.partition(b"\n")[2].decode("latin-1")
            if code[2:4] != b"\xff\xff" or not source.startswith("struct PS_INPUT {"):
                continue
            macros = re.search(rb"\nmacros=\d+\n(.*)", head + b"\n", re.S)[1]
            used = used_interpolators(source, code)
            for profile, flags, _ in FINALS:
                final = final_source(source, used, profile)
                if profile != PRELIMINARY[0]:
                    macros = macros.replace(PRELIMINARY[0].encode(), profile.encode())
                key, data = request(final.encode("latin-1"), profile, macros, flags)
                yield "packed/" + path.stem, key, data
                if not (WORK / "results" / (key + ".err")).is_file():
                    break


def rejected_finals():
    """The finals that Microsoft's compiler rejects: {key: its answer}. Their
    interpolators need more than the ten registers of ps_3_0. The renderer's pass
    builder (0x161FCEC0) takes the failure as "too many lights for one pass",
    drops a light and leaves it to the next pass, so it must see that failure and
    not a stand-in."""
    results = WORK / "results"
    return {key: results / (key + ".err") for _, key, _ in retained_finals()
            if (results / (key + ".err")).is_file() and not (results / (key + ".bin")).is_file()}


def compile_packed(workers=8):
    """Compile the packed finals alone: they need no game archive."""
    for shaders_of in (lambda: itertools.chain(lit_shaders(), retained_finals()), retained_finals):
        compile_missing({key: data for _, key, data in shaders_of()     # then the ps_2_0 of the rejected
                         if not any((WORK / "results" / (key + end)).is_file() for end in (".bin", ".err"))}, workers)
    print(f"{len(rejected_finals())} packed finals are rejected by the compiler")


def compile_missing(wanted, workers):
    tool = str(build_tool())
    with tempfile.TemporaryDirectory(dir=WORK) as spool:
        folders = [Path(spool) / str(n) for n in range(workers)]
        for folder in folders:
            folder.mkdir()
        for n, (key, data) in enumerate(wanted.items()):
            (folders[n % workers] / (key + ".req")).write_bytes(data)
        runs = [subprocess.Popen([tool, str(folder), str(WORK / "results")], stdout=subprocess.DEVNULL)
                for folder in folders]
        for run in runs:
            run.wait()
    failed = [key for key in wanted if not (WORK / "results" / (key + ".bin")).is_file()]
    print(f"Compiled {len(wanted) - len(failed)} packed finals, {len(failed)} without an answer")


def main():
    requests = WORK / "all-requests"
    results = WORK / "results"
    requests.mkdir(parents=True, exist_ok=True)
    results.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for prefix, index_name in (("", "research/vfs-index.json"), ("tension/", "research/vfs-index.polish.json")):
        if prefix and not (ROOT / index_name).is_file():
            continue
        for name, key, data in shaders(index_name):
            (requests / (key + ".req")).write_bytes(data)
            manifest[prefix + name] = key
    completed = subprocess.run([str(build_tool()), str(requests), str(results)],
                               capture_output=True, text=True, check=True)
    absent = [key for key in manifest.values() if not (results / (key + ".bin")).is_file()]
    if absent:
        raise SystemExit(completed.stdout + completed.stderr + f"\nMissing bytecode: {absent}")
    verify_tutorial_bytecode(results)
    (WORK / "all-static.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    obscura = sorted({hash64((results / (key + ".bin")).read_bytes()) for name, key in manifest.items()
                      if name.startswith("static/CompositeObscure")})
    (ROOT / "android/host/hud_shaders.h").write_text(
        "/* Generated by tools/build_shader_cache.py: the Sisters' obscura compositors. */\n"
        "static const uint64_t obscura_shaders[] = {\n"
        + "".join(f"    UINT64_C(0x{key:016X}),\n" for key in obscura) + "};\n", encoding="ascii")
    print(f"Compiled {len(manifest)} static/procedural variants ({len(set(manifest.values()))} unique); no failures")


if __name__ == "__main__":
    compile_packed() if sys.argv[1:] == ["--packed"] else main()
