"""Exercise both editions' Sprout recipes through the production shader_service and VSLN."""
import hashlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from test_shader_compile_standin import PROBE, extract
from build_shader_cache import build_tool, hash64, sprout_shaders
from build_shaderlib import parse_request
from build_x86_incremental import compiler_environment

ROOT = Path(__file__).resolve().parents[1]
PINNED = {
    "ef84496e11a83d3a": "784dac3aed88481eb973c2a1be38956150b00ab73dd708fa0f0ad3e790a133c4",
    "52c0843a05cb9a44": "53327c91628aea844a4ac86d24950c5e9bf66d455dca49fedd75ac0e2e0c65f0",
    "8e4066be83c8529e": "8326ec707dcc1c11105a77a994951787fa2420deafd4120d2613b2734a9893d6",
    "60e5291908afd27c": "4ece995b3d17e0a2173bfd9d2fadfa115402a7a91f4e626d9559f179a9a77460",
    "4b14cae12ca3e0ee": "b9aa170006b1a8d637cd3243abd6e0a5409f7bffb208ed9c880d54b6fd776641",
}

MAIN = r"""
int main(int argc, char **argv) {
    assert(argc == 3 && !void_shaderlib_open(argv[1]) && void_shaderlib_native());
    FILE *stream = fopen(argv[2], "rb");
    assert(stream);
    uint64_t key, material;
    uint32_t flags, hdr, size, count = 0;
    while (fread(&key, 8, 1, stream) == 1) {
        assert(fread(&material, 8, 1, stream) && fread(&flags, 4, 1, stream));
        assert(fread(&hdr, 4, 1, stream) && fread(&size, 4, 1, stream));
        assert(size < 16000 && fread(GPTR(64), 1, size, stream) == size);
        strcpy(GPTR(24100), "hdr_enabled");
        const char *profile = flags == 0x8010 ? "ps_2_0" : "ps_3_0";
        sprintf(GPTR(24150), "profile_%s", profile);
        strcpy(GPTR(24200), "profile_ps");
        strcpy(GPTR(24250), "1");
        MEM32(24000)=24100; MEM32(24004)=24250;
        MEM32(24008)=24150; MEM32(24012)=24250;
        MEM32(24016)=24200; MEM32(24020)=24250; MEM32(24024)=0;
        uint32_t out = 0, hr = 1;
        assert(shader_service(64, size, hdr ? 24000 : 24008, 0, "main", profile, flags, &out, &hr) == 1);
        assert(out && !hr && void_shader_token_ok(captured, captured_n));
        void_shader_view view;
        assert(void_shaderlib_find_family(key, 0, 1, &view) && view.kind == VOID_SHADER_HIT);
        assert(view.material == material && view.stage == 1 && view.glsl && view.spirv);
        assert(view.bytecode_len == captured_n && !memcmp(view.bytecode, captured, captured_n));
        if (key == UINT64_C(0xef84496e11a83d3a)) {
            uint32_t decl[16][2];
            assert(void_shaderlib_input_semantics(captured, captured_n, decl) == 4);
            for (unsigned i = 0; i < 4; ++i) assert(decl[i][0] == 5 && decl[i][1] == i+2);
        }
        if (key == UINT64_C(0x8e4066be83c8529e))
            assert(void_shaderlib_input_semantics(captured, captured_n, NULL) == 0);
        ++count;
    }
    assert(feof(stream) && count == 1440 && !void_shaderlib_translated());
    fclose(stream);
    printf("PASS %u exact Sprout requests, compiler materials, r4 input declarations\n", count);
    return 0;
}
"""


def main():
    cc, env, _ = compiler_environment()
    host = ROOT / "android/host"
    library = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "build/shaderlib/void_shaderlib_native.bin"
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        requests, answers = work / "requests", work / "answers"
        requests.mkdir()
        answers.mkdir()
        recipes = [*sprout_shaders(), *sprout_shaders(tension=True)]
        for _, key, data in recipes:
            (requests / (key + ".req")).write_bytes(data)
        subprocess.run([build_tool(), requests, answers], check=True, stdout=subprocess.DEVNULL)
        with (work / "fixtures").open("wb") as stream:
            for _, key, data in recipes:
                func, profile, flags, macros, source = parse_request(data)
                assert func == "main" and profile == ("ps_2_0" if flags == 0x8010 else "ps_3_0")
                code = (answers / (key + ".bin")).read_bytes()
                if key in PINNED:
                    assert hashlib.sha256(code).hexdigest() == PINNED[key]
                stream.write(struct.pack("<QQIII", int(key, 16), hash64(code), flags,
                                         macros.startswith(b"hdr_enabled="), len(source)))
                stream.write(source)
        assert len({k for _, k, _ in recipes}) == 1440
        assert PINNED.keys() <= {k for _, k, _ in recipes}
        body = PROBE.split("int main(int argc, char **argv) {")[0]
        body = body.replace("guest_src[4096]", "guest_src[32768]")
        body = body.replace("#define MEM32(a) 0u", "#define MEM32(a) (*(uint32_t *)GPTR(a))")
        (work / "probe.c").write_text(body + MAIN)
        (work / "production.h").write_text(extract((host / "d3dx9.c").read_text(encoding="utf-8")))
        for release in ([], ["/DVOID_RELEASE"]):
            subprocess.run([cc, "/nologo", "/O2", "/std:c11", *release, "/I" + str(host),
                            "probe.c", host / "void_shaderlib.c", "/Feprobe.exe"], cwd=work, env=env, check=True)
            subprocess.run([work / "probe.exe", library, work / "fixtures"], check=True)


if __name__ == "__main__":
    main()
