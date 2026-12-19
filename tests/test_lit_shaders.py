"""The packed finals: the library has those the game asks for, and the compiler's own rejection of the others."""
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_shader_cache import WORK, lit_shaders, rejected_finals, retained_finals

# Requests a phone logged at location 29 (2009): three lights, linear depth fog, HDR; 3, 2, 1, 0 per pixel.
# The ps_2_0 fallbacks of the first two (e6ac154a5bc7ff6c, ba27b33fcd0b694f) exceed that profile's 64
# arithmetic slots in Microsoft's compiler too; the game asks for a fallback only after ps_3_0 failed.
LOGGED = ("761b51329aaa6125", "a3643677f14fd511", "93fd5de85a1161b2", "99fa28acbbc587d4",
          "384cefdb0ed85fa6", "d23dec3a9afe24b0")


def main():
    keys = {key for _, key, _ in lit_shaders()}
    assert len(keys) == 5 * 2 * (26 * 2 + 15)
    assert not set(LOGGED) - keys, "a logged request is not generated"
    with (ROOT / "build/shaderlib/void_shaderlib_native.bin").open("rb") as library:
        header = library.read(64)
        count, offset = struct.unpack_from("<I", header, 8)[0], struct.unpack_from("<I", header, 24)[0]
        library.seek(offset)
        packed = {key: (row, error) for key, row, error in struct.iter_unpack("<QII", library.read(count * 16))}
        library.seek(struct.unpack_from("<I", header, 36)[0])
        errors = list(struct.iter_unpack("<4I", library.read(struct.unpack_from("<I", header, 20)[0] * 16)))
    rejected = rejected_finals()
    for key, answer in rejected.items():
        row, error = packed[int(key, 16)]
        assert error == 1 and errors[row][2] & 0x80000000, f"{key} must fail as it does on Windows"
        assert b"error X" in answer.read_bytes(), key
    finals = {key for _, key, _ in retained_finals()} - rejected.keys()
    assert all((WORK / "results" / (key + ".bin")).is_file() for key in finals)
    absent = [key for key in finals if packed.get(int(key, 16), (0, 1))[1]]
    assert not absent, f"{len(absent)} packed finals are not in the library, for example {absent[:3]}"
    print(f"PASS: {len(finals)} packed finals are in the library, {len(rejected)} are recorded compiler errors")
    absent = [key for key in keys if int(key, 16) not in packed]
    assert not absent, f"{len(absent)} requests are not in the library, for example {absent[:3]}"
    print(f"PASS: {len(keys)} requests of the lit material are in the library, the {len(LOGGED)} logged ones among them")


if __name__ == "__main__":
    main()
