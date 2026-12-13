"""Compile every static and procedural shader shipped in the prepared releases.

Uses the game's Effects/static.xml and the retained tutorial material recipes.
Results use android/host/d3dx9.c's exact key and join the PC compiler corpus
in build/shadercache/results. shaderlib_native.py packages native stages.
"""
import json
import hashlib
import itertools
from pathlib import Path
import struct
import subprocess
from xml.etree import ElementTree as ET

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


def shaders(index_name="research/vfs-index.json"):
    if index_name == "research/vfs-index.json":
        yield from tutorial_shaders()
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
    main()
