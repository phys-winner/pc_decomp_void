"""Check the full APK, its asset indices and lossless native-library stripping."""
import argparse
import hashlib
from pathlib import Path
import re
import struct
import subprocess
import sys
from xml.etree import ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_game_apk import OUT, TOOLS, run, sha256, xz_tool
from build_shader_cache import shaders


def elf(data):
    assert data[:6] == b"\x7fELF\x02\x01", "expected little-endian ELF64"
    assert struct.unpack_from("<H", data, 18)[0] == 183, "expected AArch64"
    shoff = struct.unpack_from("<Q", data, 40)[0]
    shsize, count, names = struct.unpack_from("<HHH", data, 58)
    headers = [struct.unpack_from("<IIQQQQIIQQ", data, shoff + i * shsize) for i in range(count)]
    table = headers[names]
    strings = data[table[4]:table[4] + table[5]]
    sections = {}
    for h in headers:
        name = strings[h[0]:].split(b"\0", 1)[0].decode()
        sections[name] = (h[1:4], h[5], b"" if h[1] == 8 else data[h[4]:h[4] + h[5]])
    phoff = struct.unpack_from("<Q", data, 32)[0]
    phsize, count = struct.unpack_from("<HH", data, 54)
    for i in range(count):
        p = struct.unpack_from("<IIQQQQQQ", data, phoff + i * phsize)
        assert p[0] != 7, "ELF TLS requires Android 29; APK supports Android 26"
        if p[0] == 1:
            assert p[7] >= 16384 and p[2] % 16384 == p[3] % 16384, "LOAD alignment"
    return sections


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("apk", nargs="?", type=Path, default=OUT / "the-void.apk")
    parser.add_argument("--no-publish", action="store_true")
    parser.add_argument("--base-apk", type=Path, help="verify reused native/shader assets against this signed APK")
    parser.add_argument("--tension-archive", type=Path, default=ROOT / "pub/the-void-2008-polish.zip",
                        help="original Polish Tension ZIP used to verify the two game-file aliases")
    args = parser.parse_args()
    path = args.apk
    baseline = zipfile.ZipFile(args.base_apk) if args.base_apk else None
    if baseline is not None:
        run(TOOLS / "apksigner.bat", "verify", "--verbose", args.base_apk)
    manifest = ET.parse(ROOT / "android/app/AndroidManifest.xml").getroot()
    ns = "{http://schemas.android.com/apk/res/android}"
    version, code = manifest.get(ns + "versionName"), manifest.get(ns + "versionCode")
    assert re.fullmatch(r"0\.\d+(?:\.\d+)?-dev|[1-9]\d*\.\d+(?:\.\d+)?-release", version), "version format"
    assert re.fullmatch(r"[1-9]\d*", code), "positive Android version code"
    badging = run(TOOLS / "aapt2.exe", "dump", "badging", path).stdout
    assert f"versionCode='{code}'" in badging and f"versionName='{version}'" in badging
    assert "minSdkVersion:'26'" in badging
    run(TOOLS / "apksigner.bat", "verify", "--verbose", path)
    run(TOOLS / "zipalign.exe", "-c", "-P", "16", "4", path)
    with zipfile.ZipFile(path) as apk:
        assert apk.testzip() is None, "ZIP checksum failure"
        names = apk.namelist()
        assert len(names) == len(set(names)), "duplicate APK entries"
        banned = [n for n in names if n.startswith("assets/shadercache/") or n in (
            "assets/shaderpack.bin", "assets/shaderpack.txt") or "d3dxcompiler" in n.lower()
            or n.endswith("d3dx9_36.dll") or "dxvk" in n.lower()]
        assert not banned, banned
        if baseline is not None:
            for name in baseline.namelist():
                if name.startswith(("assets/native/", "assets/lifted/", "assets/lifted-tension/", "lib/")):
                    assert apk.read(name) == baseline.read(name), "reused payload differs: " + name
        libraries = {"libvoid.so": "arm64", "libvoid_tension.so": "arm64-tension"}
        assert not any("libvoid_common" in n for n in names), "libvoid_common.so must not be packaged"
        # GLES-only package: no Vulkan probe or app-local driver libraries.
        assert {n for n in names if n.startswith("lib/")} == {
            "lib/arm64-v8a/libvoidxz.so", "lib/arm64-v8a/libtexconv.so"}
        unpacker = apk.read("lib/arm64-v8a/libvoidxz.so")
        dynstr = elf(unpacker)[".dynstr"][2]
        for symbol in (b"Java_org_thevoid_port_NativeLibrary_nativeUnpack\0",
                       b"Java_org_thevoid_port_NativeLibrary_nativeUnpacked\0"):
            assert symbol in dynstr, symbol
        dynstr = elf(apk.read("lib/arm64-v8a/libtexconv.so"))[".dynstr"][2]
        for method in ("Scan", "Convert", "Remove", "Cancel", "Progress", "Message"):
            symbol = b"Java_org_thevoid_port_Textures_native" + method.encode() + b"\0"
            assert symbol in dynstr, symbol
        for encoder in ("astcenc", "etcpak"):
            assert apk.read(f"assets/licenses/{encoder}.txt") == (ROOT / f"reference/{encoder}/LICENSE.txt").read_bytes(), encoder
        for source, asset in (("LICENSE", "GPL-3.0.txt"), ("THIRD_PARTY_NOTICES.md", "THIRD_PARTY_NOTICES.md")):
            assert apk.read("assets/licenses/" + asset) == (ROOT / source).read_bytes(), source
        undefined_sub, defined_sub, decoded_libs = {}, {}, {}
        index, chunks = {}, {}
        for line in apk.read("assets/native/index.txt").decode().splitlines():
            name, size, digest, chunk, packed = line.split()
            index[name] = (int(size), digest)
            chunks[name] = (int(chunk), [int(s) for s in packed.split(",")])
        assert set(index) == set(libraries), "native index"
        assert {n for n in names if n.startswith("assets/native/")} == \
            {"assets/native/index.txt"} | {f"assets/native/{n}.xz" for n in libraries}
        for name, folder in libraries.items():
            info = apk.getinfo(f"assets/native/{name}.xz")
            assert info.compress_type == zipfile.ZIP_STORED, "the xz stream must be stored: " + name
            # Chunks of `chunk` bytes, one stream each, back to back (unpacked on all cores at once).
            chunk, packed = chunks[name]
            assert sum(packed) == info.file_size and len(packed) == -(-index[name][0] // chunk), "chunk table " + name
            # Decode each indexed stream independently, as the phone's workers do.
            payload, offset, decoded = apk.read(info.filename), 0, []
            for part, packed_size in enumerate(packed):
                data = subprocess.run([xz_tool(), "--decompress", "--stdout"],
                                      input=payload[offset:offset + packed_size], capture_output=True, check=True).stdout
                assert len(data) == min(chunk, index[name][0] - part * chunk), "chunk output " + name
                decoded.append(data)
                offset += packed_size
            unpacked = b"".join(decoded)
            decoded_libs[name] = unpacked
            assert (len(unpacked), hashlib.sha256(unpacked).hexdigest()) == index[name], "unpacked " + name
            original = elf((ROOT / "build" / folder / name).read_bytes()) if baseline is None else None
            shipped = elf(unpacked)
            strings = shipped[".dynstr"][2]
            undefined_sub[name], defined_sub[name] = set(), set()
            for symbol in struct.iter_unpack("<IBBHQQ", shipped[".dynsym"][2]):
                symbol_name = strings[symbol[0]:].split(b"\0", 1)[0]
                if symbol_name.startswith(b"sub_"):
                    (defined_sub if symbol[3] else undefined_sub)[name].add(symbol_name)
            for symbol in (b"AAudioStreamBuilder_setUsage", b"AAudioStreamBuilder_setContentType"):
                assert symbol not in shipped[".dynstr"][2], "API 28 audio attributes must load dynamically: " + name
            assert ".symtab" not in shipped and ".strtab" not in shipped, name
            assert not any(s.startswith(".debug") for s in shipped), name
            allocated = lambda sections: {n: s for n, s in sections.items() if s[0][1] & 2}
            if original is not None:
                assert allocated(original) == allocated(shipped), "stripping changed loadable sections: " + name
            tags = dict(struct.iter_unpack("<qQ", shipped[".dynamic"][2]))
            assert 0x60000011 in tags and 0x60000012 in tags, "missing Android packed RELA"
            assert not ({35, 36, 37, 0x6fffe000} & tags.keys()), "RELR needs a newer Android API"
            assert b"libvoid_common.so\0" not in strings, name + " DT_NEEDED libvoid_common.so"
        # Each engine is monolithic. An undefined sub_* is a missing guest function.
        for edition in ("libvoid.so", "libvoid_tension.so"):
            assert not undefined_sub[edition], edition + " imports an undefined guest function"
        # Native library: stored, VSLN, same bytes as the converted build output.
        native_path = ROOT / "build/shaderlib/void_shaderlib_native.bin"
        info = apk.getinfo("assets/void_shaderlib.bin")
        assert info.compress_type == zipfile.ZIP_STORED, "shader library must be stored for mapping"
        assert info.file_size == native_path.stat().st_size
        assert info.file_size < 218_000_000, "ZIP_STORED shader library is larger than the old deflated entry"
        with apk.open(info.filename) as library:
            head = library.read(8)
            assert head[:4] == b"VSLN" and int.from_bytes(head[4:8], "little") == 2
            library.seek(0)
            assert hashlib.file_digest(library, "sha256").digest() == hashlib.file_digest(native_path.open("rb"), "sha256").digest()
        sys.path.insert(0, str(ROOT.parent / "launcher" / "tools"))
        import shader_apk
        issues = shader_apk.check(path, [("assets/void_shaderlib.bin", native_path)])
        assert not issues, issues
        from shaderlib_native import SM_NEEDLES
        from stage_native_shader_images import COVER_PS, COVER_VS, STANDIN_8, scan_sm_bytecode
        library_bytes = apk.read("assets/void_shaderlib.bin")
        for needle in (b"DXBC", STANDIN_8, COVER_VS, COVER_PS, *SM_NEEDLES):
            assert needle not in library_bytes, "shader library still holds " + needle[:4].hex()
        for name in names:
            if not name.startswith("assets/lifted") or name.endswith("index.txt"):
                continue
            if not name.lower().endswith((".dll", ".exe", ".so")):
                continue
            image = apk.read(name)
            report = scan_sm_bytecode(image)
            assert not report["programs"], name + " still has an SM program"
            assert not report["standins"], name + " still has a D3D stand-in"
            assert not report["dxbc"], name + " still has DXBC"
        for edition in ("libvoid.so", "libvoid_tension.so"):
            blob = decoded_libs[edition]
            elf_scan = scan_sm_bytecode(blob, "elf")
            assert elf_scan["container"] == "elf", edition
            assert not elf_scan["programs"], edition + " still has an SM program"
            assert not elf_scan["standins"], edition + " still has a D3D stand-in"
            assert not elf_scan["dxbc"], edition + " still has DXBC"
            for needle in (STANDIN_8, COVER_VS, COVER_PS, b"DXBC"):
                assert needle not in blob, edition + " still contains " + needle[:4].hex()
        assert not any(name.endswith("d3dx9_36.dll") or "d3dxcompiler" in name or "dxvk" in name for name in names)
        checked = 0
        user_folder = b":\\Users\\"
        for folder in ("lifted", "lifted-tension", "shaderwarm"):
            prefix = "assets/" + folder + "/"
            expected = {prefix + "index.txt"}
            for line in apk.read(prefix + "index.txt").decode().splitlines():
                name, size, digest, *alias = line.split()
                target = alias[0] if alias else name
                if folder.startswith("lifted") and alias:
                    if target.startswith("game:"):
                        assert folder == "lifted-tension" and name in ("Game.exe", "GameModule.dll"), line
                        assert target == "game:bin/win32/" + name, line
                        assert prefix + name not in names, "original image still bundled"
                        with zipfile.ZipFile(args.tension_archive) as original:
                            content = original.read(target[5:])
                    else:
                        raise AssertionError("lifted image alias is not a game file: " + line)
                else:
                    content = apk.read(prefix + target)
                assert len(content) == int(size) and hashlib.sha256(content).hexdigest() == digest, name
                assert folder != "shadercache" or user_folder not in content, ("a user folder in a shader answer", name)
                if not (folder.startswith("lifted") and alias):
                    expected.add(prefix + target)
                checked += 1
            assert {n for n in names if n.startswith(prefix)} == expected, folder
        # An empty index still packs every old payload, but no script is patched at run time.
        patched = __import__("json").loads((ROOT / "build/overrides/index.json").read_text(encoding="utf-8"))
        assert len(patched) > 200, f"only {len(patched)} patched scripts are indexed"
        for file in (ROOT / "build/overrides").rglob("*"):
            if file.is_file():
                name = "assets/overrides/" + file.relative_to(ROOT / "build/overrides").as_posix()
                assert apk.read(name) == file.read_bytes(), name
    published = ROOT / "pub" / f"the-void-{version}-{sha256(path)[:8]}.apk"
    if "--no-publish" not in sys.argv:
        assert published.is_file() and sha256(published) == sha256(path), "published APK differs"
    print(f"PASS: {version}/code{code}, signature, ZIP, 16 KB alignment, two engine libraries xz-packed and unpacked "
          f"byte-exact, no common library, the unpacker's JNI, {checked} indexed assets, overrides, SHA-256")


if __name__ == "__main__":
    main()
