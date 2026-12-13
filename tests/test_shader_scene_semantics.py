"""Compare the packed SM3 corpus with the original DCL stream through the production guest ABI."""
from pathlib import Path
import mmap
import re
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_x86_incremental import compiler_environment

WARNINGS = """
af7bdafa5cbaa0b0 927f0830fa29bbb3 90369203522ef13d 887028bd492172fe
56dfdef1f2632679 bbcdd18496e7bde5 c1bee531bb99ddb1 52cf4fb8a87beaa0
8dfde7e68a33e3e1 6b0aba70e9acb21f fc6c9dcddb4ef108 26cee283bb2f9b73
8f5853f248638756 171c99cf898884e0 57290172bce8dd7f 3efc9d5c5e37a4b5
d30668eddfefa4ac e072968295c27f9e 364a3a4da05835d2 199173ec80ff2d83
""".split()

# Original prepass and regenerated final SM3 requests from the r3 and r4 replays.
PASSES = """
a4dfbd5487e51cf8 c3662d8472b15923
d38c7f9daed4e572 ae2669a11d4a8b90
16d8e01c6efe1519 006211d6e22d89f5
567f6e01c8299328 390fbd46b9550aef
3faef72fb4177e34 6f4a91743ecfe06d
1a88a96c0c723ab0 2d3215297ebf978d
8321d63092c235a6 0769366e09f71583
447dad2b7a405ab4 5a4e613d283bc663
a54386e4e7e138ed ed665000fa040bc4
62bc7b5aadd5630f 1de3c13590859c9c
49edd51674a29ee0 1c9b2ebef30ae7aa
7a8fe37590f28060 0823bb82ebba9f36
ef84496e11a83d3a 52c0843a05cb9a44
""".split()


def write_sm3_stream(raw_path, path):
    count = 0
    with raw_path.open("rb") as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as raw:
        assert raw[:4] == b"VSLB"
        n, = struct.unpack_from("<I", raw, 12)
        start, = struct.unpack_from("<I", raw, 28)
        with path.open("wb") as stream:
            for i in range(n):
                row = start + i * 80
                offset, size = struct.unpack_from("<II", raw, row + 40)
                if raw[offset:offset + 4] not in (b"\x00\x03\xff\xff", b"\x00\x03\xfe\xff"):
                    continue
                stream.write(raw[row:row + 8])
                stream.write(struct.pack("<II", i, size))
                stream.write(raw[offset:offset + size])
                count += 1
    assert count > 0
    return count


def main():
    directory = ROOT / "build/shaderlib"
    host = ROOT / "android/host"
    source = (host / "d3dx9.c").read_text(encoding="utf-8")
    handler = re.search(r"^WINAPI_EXPORT\(D3DX, D3DXGetShaderInputSemantics, 3\).*?^\}", source, re.M | re.S)
    assert handler
    compiler, env, _ = compiler_environment()
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        (work / "semantics_handler.h").write_text(handler.group(), encoding="utf-8")
        stream = work / "sm3-input.bin"
        count = write_sm3_stream(directory / "void_shaderlib.bin", stream)
        for release in ([], ["/DVOID_RELEASE"]):
            exe = work / "semantics.exe"
            subprocess.run([compiler, "/nologo", "/O2", "/std:c11", *release, "/I" + str(work),
                            "/I" + str(host), ROOT / "tests/shader_scene_semantics_probe.c",
                            host / "void_shaderlib.c", "/Fe" + str(exe)], cwd=work, env=env, check=True)
            subprocess.run([exe, directory / "void_shaderlib_native.bin", stream, str(count),
                            *["-" + key for key in WARNINGS], *["+" + key for key in PASSES]], check=True)


if __name__ == "__main__":
    main()
